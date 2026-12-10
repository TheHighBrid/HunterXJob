"""Accounts & Portals credential enrollment API for HunterXJob v2.

Stores actual passwords exclusively in macOS Keychain via ``app.credential_store``.
Only non-secret reference metadata is persisted in ``data/credentials_index.json``
(chmod 0o600). Passwords are never logged or returned by any endpoint.
"""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.adapter_capability import get_capability
from app.api_schemas import CredentialDeleteOut, CredentialRecordOut, PortalInfoOut
from app.credential_store import (
    clear_session_state,
    get_default_store,
    redact_secrets,
    storage_state_path,
)
from app.portal_mappings import ALL_PORTAL_MAPPINGS, get_portal_mapping
from app.redirect_validator import (
    RedirectOriginError,
    allowed_origins_for_tenant,
    normalize_origin,
    validate_public_https_url,
    validate_redirect_origin,
)
from app.security import require_api_key

router = APIRouter(
    prefix="/api/credentials",
    tags=["credentials"],
    dependencies=[Depends(require_api_key)],
)

DEFAULT_INDEX_PATH = Path("data/credentials_index.json")
DEFAULT_SESSIONS_DIR = Path("data/portal_sessions")


class CredentialEnrollIn(BaseModel):
    portal: str
    account: str
    password: str
    sign_in_origin: str | None = None
    expires_at: str | None = None


def _index_path() -> Path:
    return Path(os.environ.get("HUNTERX_CREDENTIALS_INDEX", str(DEFAULT_INDEX_PATH)))


def _sessions_dir() -> Path:
    return Path(os.environ.get("HUNTERX_PORTAL_SESSIONS_DIR", str(DEFAULT_SESSIONS_DIR)))


def load_credential_index(path: Path | None = None) -> dict[str, dict[str, Any]]:
    target = path or _index_path()
    if target.is_symlink() or not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def save_credential_index(data: dict[str, dict[str, Any]], path: Path | None = None) -> Path:
    target = path or _index_path()
    if target.is_symlink():
        raise ValueError("credential index path cannot be a symlink")
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(target, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
    finally:
        os.chmod(target, 0o600)
    return target


def find_enrolled_credential(
    portal: str,
    *,
    index_path: Path | None = None,
) -> dict[str, Any] | None:
    """Return the first enrolled non-secret credential record for a portal key."""
    norm = (portal or "").strip().lower()
    if not norm:
        return None
    index = load_credential_index(index_path)
    for entry in index.values():
        if str(entry.get("portal", "")).lower() == norm:
            return entry
    return None


def _decorate_record(entry: dict[str, Any]) -> dict[str, Any]:
    portal = str(entry.get("portal", ""))
    account = str(entry.get("account", ""))
    has_session = False
    if portal and account:
        try:
            has_session = storage_state_path(_sessions_dir(), portal, account).is_file()
        except (OSError, ValueError):
            has_session = False
    return {
        "portal": portal,
        "account": account,
        "keychain_item": entry.get("keychain_item"),
        "sign_in_origin": entry.get("sign_in_origin"),
        "created_at": entry.get("created_at"),
        "expires_at": entry.get("expires_at"),
        "has_session_state": has_session,
    }


@router.get("/portals", response_model=list[PortalInfoOut])
def list_supported_portals() -> list[dict[str, Any]]:
    """List supported Canadian bank, fintech, and government portals with enrollment status."""
    index = load_credential_index()
    enrolled_by_portal: dict[str, list[str]] = {}
    for entry in index.values():
        p = str(entry.get("portal", "")).lower()
        enrolled_by_portal.setdefault(p, []).append(str(entry.get("account", "")))

    return [
        {
            "portal_key": key,
            "portal_name": m.portal_name,
            "portal_url": m.portal_url,
            "ats_platform": m.ats_platform,
            "requires_auth": m.requires_auth,
            "enrolled_accounts": enrolled_by_portal.get(key, []),
            "enrolled": bool(enrolled_by_portal.get(key)),
            "notes": m.notes,
        }
        for key, m in ALL_PORTAL_MAPPINGS.items()
    ]


@router.get("", response_model=list[CredentialRecordOut])
def list_enrolled_credentials() -> list[dict[str, Any]]:
    """List enrolled credential references (metadata only; never returns passwords)."""
    index = load_credential_index()
    return [_decorate_record(entry) for entry in index.values()]


def _has_unsafe_identifier_chars(value: str) -> bool:
    return any(ord(ch) < 32 for ch in value) or "/" in value or "\\" in value or ".." in value


def allowed_origins_for_portal(portal: str) -> tuple[str, ...]:
    """Return canonical allowed sign-in origins for a known portal or tenant."""
    norm = (portal or "").strip().lower()
    candidates: list[str] = list(allowed_origins_for_tenant(norm))
    mapping = get_portal_mapping(norm)
    if mapping is not None:
        if mapping.portal_url:
            candidates.append(mapping.portal_url)
        if mapping.ats_platform == "workday":
            tenant = str(mapping.ats_config.get("tenant") or "").strip().lower()
            if tenant:
                candidates.append(f"https://{tenant}.myworkdayjobs.com")
                for idx in range(1, 6):
                    candidates.append(f"https://{tenant}.wd{idx}.myworkdayjobs.com")
    normalized: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        try:
            origin = normalize_origin(candidate)
        except RedirectOriginError:
            continue
        if origin not in seen:
            seen.add(origin)
            normalized.append(origin)
    return tuple(normalized)


@router.post("", response_model=CredentialRecordOut)
def enroll_credential(payload: CredentialEnrollIn) -> dict[str, Any]:
    """Enroll or update a portal account in macOS Keychain."""
    portal = payload.portal.strip().lower()
    account = payload.account.strip()
    if not portal or not account or not payload.password:
        raise HTTPException(400, "portal, account, and password are required")
    if _has_unsafe_identifier_chars(portal) or _has_unsafe_identifier_chars(account):
        raise HTTPException(400, "invalid portal or account identifier")

    mapping = get_portal_mapping(portal)
    cap = get_capability(portal)
    tenant_origins = allowed_origins_for_tenant(portal)
    portal_origins = allowed_origins_for_portal(portal)
    origin = (
        payload.sign_in_origin
        or (mapping.portal_url if mapping else None)
        or (cap.official_entry_url if cap else None)
    )
    if not origin:
        raise HTTPException(400, "sign_in_origin is required for unmapped portals")

    if portal_origins:
        check = validate_redirect_origin(origin, allowed_origins=portal_origins)
        if not check.allowed:
            raise HTTPException(400, f"failed to store credential: {check.reason}")
    else:
        try:
            validate_public_https_url(origin)
        except RedirectOriginError as exc:
            raise HTTPException(400, f"failed to store credential: {exc}") from exc

    tenant_portal = portal if tenant_origins else None
    store = get_default_store()
    try:
        ref = store.store_password(
            service=portal,
            account=account,
            password=payload.password,
            portal=tenant_portal,
            sign_in_origin=origin,
            expires_at=payload.expires_at,
        )
    except (ValueError, RedirectOriginError, RuntimeError) as exc:
        raise HTTPException(
            400,
            f"failed to store credential: {redact_secrets(str(exc), (payload.password,))}",
        ) from exc

    index = load_credential_index()
    record_key = f"{portal}:{account}"
    entry: dict[str, Any] = {
        "portal": portal,
        "account": account,
        "keychain_item": ref.keychain_item,
        "sign_in_origin": ref.sign_in_origin,
        "created_at": ref.created_at or datetime.now(UTC).isoformat(),
        "expires_at": ref.expires_at,
    }
    if tenant_portal:
        entry["tenant_portal"] = tenant_portal
    index[record_key] = entry
    save_credential_index(index)
    return _decorate_record(entry)


@router.delete("/{portal}/{account}", response_model=CredentialDeleteOut)
def delete_enrolled_credential(portal: str, account: str) -> dict[str, Any]:
    """Delete a portal credential from macOS Keychain and clear its browser session."""
    norm_portal = portal.strip().lower()
    norm_account = account.strip()
    if not norm_portal or not norm_account:
        raise HTTPException(400, "portal and account are required")
    if _has_unsafe_identifier_chars(norm_portal) or _has_unsafe_identifier_chars(norm_account):
        raise HTTPException(400, "invalid portal or account identifier")
    store = get_default_store()
    try:
        keychain_deleted = store.delete_credential(norm_portal, norm_account)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    session_cleared = False
    try:
        session_cleared = clear_session_state(_sessions_dir(), norm_portal, norm_account)
    except (OSError, ValueError):
        session_cleared = False

    index = load_credential_index()
    removed = index.pop(f"{norm_portal}:{norm_account}", None)
    if removed is not None:
        save_credential_index(index)

    if removed is None and not keychain_deleted:
        raise HTTPException(404, f"no enrolled credential for {norm_portal}/{norm_account}")

    return {
        "deleted": True,
        "portal": norm_portal,
        "account": norm_account,
        "keychain_deleted": keychain_deleted,
        "session_cleared": session_cleared,
    }
