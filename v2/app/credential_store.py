"""Phase 4: Credential onboarding via macOS Keychain / OS credential store.

Onboards candidate accounts locally using unique passwords in macOS Keychain
or the OS credential store. Prefers portal-supported tokens where offered or
a dedicated local browser profile with owner sign-in and MFA.

In explicitly permitted password flows, a separate local worker may retrieve
the credential just in time from the OS store and use it only on the verified
sign-in origin. Opaque credential references are stored in config.

Browser state is treated as a secret: restricted file access, separate profiles
by portal and account, support for expiry, sign-out and revocation.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess  # nosec B404
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.redirect_validator import (
    RedirectOriginError,
    normalize_origin,
    require_allowed_origin,
    validate_redirect_chain,
)

REDACTED_MARKER = "[REDACTED]"

_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "passcode",
    "secret",
    "token",
    "api_key",
    "apikey",
    "cookie",
    "authorization",
    "storage_state",
    "session_id",
    "mfa",
    "otp",
    "credential",
)

_URL_USERINFO_RE = re.compile(r"(https?://)([^/\s:@]+:[^/\s@]+@)", re.IGNORECASE)
_BEARER_RE = re.compile(r"\b(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_HEADER_SECRET_RE = re.compile(
    r"(?im)^(\s*(?:authorization|x-api-key|cookie|set-cookie)\s*:\s*)(.+)$"
)
_SAFE_SLUG_RE = re.compile(r"[^a-z0-9._-]+")


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Scrub embedded credentials, auth headers, bearer tokens, and known secrets."""
    if not text:
        return text
    cleaned = _URL_USERINFO_RE.sub(rf"\1{REDACTED_MARKER}@", text)
    cleaned = _BEARER_RE.sub(rf"\1{REDACTED_MARKER}", cleaned)
    cleaned = _HEADER_SECRET_RE.sub(rf"\1{REDACTED_MARKER}", cleaned)
    for secret in sorted({s for s in extra_secrets if s and len(s) >= 4}, key=len, reverse=True):
        cleaned = cleaned.replace(secret, REDACTED_MARKER)
    return cleaned


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(token in lowered for token in _SENSITIVE_KEY_TOKENS)


def redact_mapping(value: Any, extra_secrets: Iterable[str] = ()) -> Any:
    """Recursively redact sensitive keys and secret substrings in mappings/lists."""
    secrets = tuple(s for s in extra_secrets if s and len(s) >= 4)
    if isinstance(value, dict):
        return {
            k: (REDACTED_MARKER if _is_sensitive_key(str(k)) else redact_mapping(v, secrets))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_mapping(item, secrets) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_mapping(item, secrets) for item in value)
    if isinstance(value, str):
        return redact_secrets(value, secrets)
    return value


def _safe_slug(value: str, label: str) -> str:
    cleaned = (value or "").strip().lower()
    if not cleaned or any(ord(ch) < 32 for ch in cleaned) or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise ValueError(f"invalid {label}")
    slug = _SAFE_SLUG_RE.sub("_", cleaned).strip("._-")
    if not slug:
        raise ValueError(f"invalid {label}")
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:8]
    return f"{slug[:40]}-{digest}"


def isolated_profile_dir(base_dir: Path, portal: str, account: str) -> Path:
    """Return an isolated ``0o700`` browser profile directory for ``(portal, account)``."""
    portal_slug = _safe_slug(portal, "portal")
    account_slug = _safe_slug(account, "account")
    if base_dir.is_symlink():
        raise ValueError("isolated profile base directory cannot be a symlink")
    resolved_base = base_dir.resolve()
    resolved_base.mkdir(parents=True, exist_ok=True)
    os.chmod(resolved_base, stat.S_IRWXU)  # nosec: owner-only directory for browser profile isolation
    portal_dir = resolved_base / portal_slug
    if portal_dir.is_symlink():
        raise ValueError("isolated profile directory cannot be a symlink")
    portal_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(portal_dir, stat.S_IRWXU)  # nosec: owner-only directory for browser profile isolation
    raw_profile_dir = portal_dir / account_slug
    if raw_profile_dir.is_symlink():
        raise ValueError("isolated profile directory cannot be a symlink")
    profile_dir = raw_profile_dir.resolve()
    if not profile_dir.is_relative_to(resolved_base):
        raise ValueError("isolated profile path escaped base directory")
    profile_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(profile_dir, stat.S_IRWXU)  # nosec: owner-only directory for browser profile isolation
    return profile_dir


def storage_state_path(base_dir: Path, portal: str, account: str) -> Path:
    """Return the restricted ``storage_state.json`` path inside an isolated profile."""
    return isolated_profile_dir(base_dir, portal, account) / "storage_state.json"


def write_restricted_storage_state(base_dir: Path, portal: str, account: str, payload: str) -> Path:
    """Persist Playwright browser storage state with strict ``0o600`` owner-only access."""
    state_path = storage_state_path(base_dir, portal, account)
    if state_path.is_symlink():
        raise ValueError("storage state path cannot be a symlink")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(state_path, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
    finally:
        os.chmod(state_path, 0o600)
    return state_path


def clear_session_state(base_dir: Path, portal: str, account: str) -> bool:
    """Remove isolated browser state on sign-out or credential revocation."""
    portal_slug = _safe_slug(portal, "portal")
    account_slug = _safe_slug(account, "account")
    if base_dir.is_symlink():
        return False
    resolved_base = base_dir.resolve()
    portal_dir = resolved_base / portal_slug
    raw_profile_dir = portal_dir / account_slug
    if portal_dir.is_symlink() or raw_profile_dir.is_symlink():
        return False
    profile_dir = raw_profile_dir.resolve()
    if not profile_dir.is_relative_to(resolved_base) or not profile_dir.exists():
        return False
    shutil.rmtree(profile_dir)
    return True


@dataclass(slots=True)
class CredentialReference:
    """Opaque reference to a credential stored in the OS keychain.

    Never contains the actual password, MFA secret, cookie, or browser storage.
    """

    service: str          # e.g. "hunterxjob.ashby", "hunterxjob.lever"
    account: str          # e.g. "candidate@example.com"
    keychain_item: str    # identifier in the OS keychain
    created_at: str       # ISO-8601
    expires_at: str | None = None
    portal: str | None = None
    sign_in_origin: str | None = None  # verified origin where credential may be used


class CredentialStore:
    """Interface to the OS credential store (macOS Keychain via `security` CLI).

    Credentials are stored as keychain items; only opaque references are kept
    in config. The actual password/MFA material never touches the workspace.
    """

    SERVICE_PREFIX = "hunterxjob"
    DEFAULT_INDEX_PATH = Path("data/credentials_index.json")

    def __init__(self, keychain: str | None = None, index_path: Path | None = None):
        self.keychain = keychain  # None = default keychain
        self.index_path = index_path
        self._refs: dict[tuple[str, str], CredentialReference] = {}

    def _resolve_index_path(self) -> Path:
        if self.index_path is not None:
            return self.index_path
        env_path = os.environ.get("HUNTERX_CREDENTIALS_INDEX", "").strip()
        if env_path:
            return Path(env_path)
        return self.DEFAULT_INDEX_PATH

    def _security(self, *args: str) -> subprocess.CompletedProcess[str]:
        """Run the `security` CLI (macOS Keychain)."""
        cmd = ["security"]
        if self.keychain:
            cmd += ["-k", self.keychain]
        cmd += list(args)
        return subprocess.run(cmd, capture_output=True, text=True, shell=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit

    @staticmethod
    def _validate_token(label: str, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned or any(ord(ch) < 32 for ch in cleaned):
            raise ValueError(f"invalid {label}")
        return cleaned

    def _item_name(self, service: str, account: str) -> str:
        svc = self._validate_token("service", service)
        acct = self._validate_token("account", account)
        return f"{self.SERVICE_PREFIX}.{svc}.{acct}"

    @staticmethod
    def is_expired(ref: CredentialReference, *, now: datetime | None = None) -> bool:
        if not ref.expires_at:
            return False
        exp = datetime.fromisoformat(ref.expires_at)
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        return exp <= (now or datetime.now(UTC))

    def store_password(
        self,
        service: str,
        account: str,
        password: str,
        *,
        portal: str | None = None,
        sign_in_origin: str | None = None,
        expires_at: str | None = None,
        allow_loopback_http: bool = False,
    ) -> CredentialReference:
        """Store a password in the keychain. Returns an opaque reference.

        The password itself is never written to disk outside the keychain.
        """
        svc = self._validate_token("service", service)
        acct = self._validate_token("account", account)
        if not password:
            raise ValueError("password must not be empty")
        if expires_at is not None:
            datetime.fromisoformat(expires_at)
        normalized_origin: str | None = None
        if sign_in_origin is not None:
            normalized_origin = (
                require_allowed_origin(
                    sign_in_origin,
                    tenant=portal,
                    allow_loopback_http=allow_loopback_http,
                )
                if portal is not None
                else normalize_origin(sign_in_origin, allow_loopback_http=allow_loopback_http)
            )
        item = self._item_name(svc, acct)
        # Delete any existing item with the same name (idempotent).
        self._security("delete-generic-password", "-s", item)  # may fail if not present
        result = self._security(
            "add-generic-password",
            "-s", item,
            "-a", acct,
            "-w", password,
        )
        if result.returncode != 0:
            err = redact_secrets(result.stderr.strip(), (password,))
            raise RuntimeError(f"failed to store credential in keychain: {err}")

        ref = CredentialReference(
            service=svc,
            account=acct,
            keychain_item=item,
            created_at=datetime.now(UTC).isoformat(),
            expires_at=expires_at,
            portal=portal,
            sign_in_origin=normalized_origin,
        )
        self._refs[(svc, acct)] = ref
        return ref

    def retrieve_password(
        self,
        service: str,
        account: str,
        *,
        sign_in_origin: str | None = None,
        redirect_chain: Iterable[str] | None = None,
        allow_loopback_http: bool = False,
    ) -> str | None:
        """Retrieve a password from the keychain just-in-time.

        Only call this in explicitly permitted password flows, and only
        after validating the sign-in origin (and any redirect chain) matches
        the stored reference and tenant capability allowlist.
        """
        svc = self._validate_token("service", service)
        acct = self._validate_token("account", account)
        item = self._item_name(svc, acct)
        ref = self._load_reference(svc, acct)
        if ref and ref.sign_in_origin:
            if not sign_in_origin:
                raise RuntimeError(
                    f"sign-in origin {sign_in_origin} does not match stored reference {ref.sign_in_origin}"
                )
            try:
                actual_origin = normalize_origin(
                    sign_in_origin,
                    allow_loopback_http=allow_loopback_http,
                )
            except RedirectOriginError as exc:
                raise RuntimeError(f"invalid sign-in origin {sign_in_origin}: {exc}") from exc
            if actual_origin != ref.sign_in_origin:
                raise RuntimeError(
                    f"sign-in origin {actual_origin} does not match stored reference {ref.sign_in_origin}"
                )
            if ref.portal:
                require_allowed_origin(
                    actual_origin,
                    tenant=ref.portal,
                    allow_loopback_http=allow_loopback_http,
                )
        if redirect_chain is not None:
            expected = ref.sign_in_origin if ref else None
            portal = ref.portal if ref else None
            validate_redirect_chain(
                redirect_chain,
                tenant=portal,
                expected_origin=expected,
                allow_loopback_http=allow_loopback_http,
            )
        if ref and self.is_expired(ref):
            raise RuntimeError(f"credential reference expired at {ref.expires_at}")
        result = self._security(
            "find-generic-password",
            "-s", item,
            "-a", acct,
            "-w",
        )
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    def delete_credential(self, service: str, account: str) -> bool:
        """Revoke/delete a credential from the keychain."""
        svc = self._validate_token("service", service)
        acct = self._validate_token("account", account)
        item = self._item_name(svc, acct)
        self._refs.pop((svc, acct), None)
        result = self._security("delete-generic-password", "-s", item, "-a", acct)
        return result.returncode == 0

    def revoke_expired(self, *, now: datetime | None = None) -> list[tuple[str, str]]:
        """Revoke all expired credentials tracked by this store."""
        expired = [
            key for key, ref in self._refs.items() if self.is_expired(ref, now=now)
        ]
        revoked: list[tuple[str, str]] = []
        for svc, acct in expired:
            self.delete_credential(svc, acct)
            revoked.append((svc, acct))
        return revoked

    def _load_reference(self, service: str, account: str) -> CredentialReference | None:
        """Load the opaque reference from memory or the persisted credential index."""
        cached = self._refs.get((service, account))
        if cached is not None:
            return cached

        idx_path = self._resolve_index_path()
        if idx_path.is_symlink() or not idx_path.is_file():
            return None
        try:
            raw = json.loads(idx_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, ValueError):
            return None
        if not isinstance(raw, dict):
            return None

        entry = raw.get(f"{service.lower()}:{account}")
        if not isinstance(entry, dict):
            for candidate in raw.values():
                if (
                    isinstance(candidate, dict)
                    and str(candidate.get("portal", "")).lower() == service.lower()
                    and str(candidate.get("account", "")) == account
                ):
                    entry = candidate
                    break
        if not isinstance(entry, dict):
            return None

        return CredentialReference(
            service=service,
            account=account,
            keychain_item=str(entry.get("keychain_item") or self._item_name(service, account)),
            created_at=str(entry.get("created_at") or ""),
            expires_at=entry.get("expires_at"),
            portal=entry.get("tenant_portal"),
            sign_in_origin=entry.get("sign_in_origin"),
        )

    def list_credentials(self) -> list[CredentialReference]:
        """List all tracked opaque credential references (never actual passwords)."""
        return list(self._refs.values())

    def hash_credential_ref(self, ref: CredentialReference) -> str:
        """Return an opaque hash of a credential reference for config storage."""
        data = f"{ref.service}:{ref.account}:{ref.keychain_item}"
        return hashlib.sha256(data.encode("utf-8")).hexdigest()[:32]


# --- Singleton instance ---

_default_store: CredentialStore | None = None


def get_default_store() -> CredentialStore:
    """Return the default credential store (macOS Keychain)."""
    global _default_store
    if _default_store is None:
        _default_store = CredentialStore()
    return _default_store


__all__ = [
    "REDACTED_MARKER",
    "CredentialReference",
    "CredentialStore",
    "clear_session_state",
    "get_default_store",
    "isolated_profile_dir",
    "redact_mapping",
    "redact_secrets",
    "storage_state_path",
    "write_restricted_storage_state",
]
