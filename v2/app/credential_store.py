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
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime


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

    def __init__(self, keychain: str | None = None):
        self.keychain = keychain  # None = default keychain
        self._refs: dict[tuple[str, str], CredentialReference] = {}

    def _security(self, *args: str) -> subprocess.CompletedProcess:
        """Run the `security` CLI (macOS Keychain)."""
        cmd = ["security"]
        if self.keychain:
            cmd += ["-k", self.keychain]
        cmd += list(args)
        return subprocess.run(cmd, capture_output=True, text=True)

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

    def store_password(
        self,
        service: str,
        account: str,
        password: str,
        *,
        portal: str | None = None,
        sign_in_origin: str | None = None,
        expires_at: str | None = None,
    ) -> CredentialReference:
        """Store a password in the keychain. Returns an opaque reference.

        The password itself is never written to disk outside the keychain.
        """
        svc = self._validate_token("service", service)
        acct = self._validate_token("account", account)
        if not password:
            raise ValueError("password must not be empty")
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
            raise RuntimeError(f"failed to store credential in keychain: {result.stderr.strip()}")

        ref = CredentialReference(
            service=svc,
            account=acct,
            keychain_item=item,
            created_at=datetime.now(UTC).isoformat(),
            expires_at=expires_at,
            portal=portal,
            sign_in_origin=sign_in_origin,
        )
        self._refs[(svc, acct)] = ref
        return ref

    def retrieve_password(
        self,
        service: str,
        account: str,
        *,
        sign_in_origin: str | None = None,
    ) -> str | None:
        """Retrieve a password from the keychain just-in-time.

        Only call this in explicitly permitted password flows, and only
        after validating the sign-in origin matches the stored reference.
        """
        svc = self._validate_token("service", service)
        acct = self._validate_token("account", account)
        item = self._item_name(svc, acct)
        ref = self._load_reference(svc, acct)
        if ref and ref.sign_in_origin:
            if not sign_in_origin or ref.sign_in_origin != sign_in_origin:
                raise RuntimeError(
                    f"sign-in origin {sign_in_origin} does not match stored reference {ref.sign_in_origin}"
                )
        if ref and ref.expires_at:
            exp = datetime.fromisoformat(ref.expires_at)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
            if exp <= datetime.now(UTC):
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

    def _load_reference(self, service: str, account: str) -> CredentialReference | None:
        """Load the opaque reference for a credential."""
        return self._refs.get((service, account))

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
    "CredentialReference",
    "CredentialStore",
    "get_default_store",
]
