"""Track A WP-A1: just-in-time portal authentication and profile bootstrap.

The manager is deliberately fail-closed:

* the target origin must match an allowlisted origin for the portal;
* CAPTCHA, MFA, OTP, identity and email verification walls always return a
  structured ``handoff_required`` result and are never bypassed;
* passwords are retrieved just in time from ``CredentialStore`` only after the
  origin has been validated, and generated account passwords are persisted
  before the signup form is submitted;
* secrets never appear in results, errors, or persisted browser state.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.credential_store import (
    CredentialStore,
    redact_secrets,
    storage_state_path,
    write_restricted_storage_state,
)
from app.portal_mappings import get_portal_mapping
from app.profile import VerifiedProfile
from app.redirect_validator import (
    RedirectOriginError,
    allowed_origins_for_tenant,
    normalize_origin,
    validate_redirect_origin,
    validate_upload_origin,
)

DEFAULT_SESSIONS_DIR = Path("data/portal_sessions")

logger = logging.getLogger(__name__)

# Well-known boards/sources that are not tenants in TENANT_CAPABILITIES.
_EXTRA_PORTAL_ORIGINS: dict[str, tuple[str, ...]] = {
    "indeed": ("https://ca.indeed.com", "https://www.indeed.com"),
    "linkedin": ("https://www.linkedin.com",),
    "glassdoor": ("https://www.glassdoor.ca", "https://www.glassdoor.com"),
}

_PASSWORD_ALPHABET = (
    string.ascii_letters + string.digits + "!@#$%^&*-_=+"
)


@dataclass(slots=True)
class PortalAuthResult:
    portal_key: str
    action: str
    credential_ref_id: str | None = None
    storage_state_path: str | None = None
    handoff_reason: str | None = None
    profile_completed: bool = False
    resume_uploaded: bool = False


class _PortalAuthFillError(RuntimeError):
    """Sanitized fill failure that never carries the attempted value."""


def _normalize_portal_key(portal_key: str) -> str:
    return (portal_key or "").strip().lower()


def allowed_origins_for_portal(portal: str) -> tuple[str, ...]:
    """Return canonical allowed origins for a portal, board, or tenant."""
    norm = _normalize_portal_key(portal)
    if not norm:
        return ()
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
    candidates.extend(_EXTRA_PORTAL_ORIGINS.get(norm, ()))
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


def _generate_password() -> str:
    """Generate a CSPRNG password with mixed character classes."""
    while True:
        candidate = "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(28))
        classes_ok = (
            any(ch.islower() for ch in candidate)
            and any(ch.isupper() for ch in candidate)
            and any(ch.isdigit() for ch in candidate)
            and any(not ch.isalnum() for ch in candidate)
        )
        if classes_ok and len(set(candidate)) >= 8:
            return candidate


def _index_path_for(store: CredentialStore) -> Path:
    if store.index_path is not None:
        return Path(store.index_path)
    env_path = os.environ.get("HUNTERX_CREDENTIALS_INDEX", "").strip()
    if env_path:
        return Path(env_path)
    return CredentialStore.DEFAULT_INDEX_PATH


def _load_index(store: CredentialStore) -> dict[str, Any]:
    path = _index_path_for(store)
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_index(store: CredentialStore, data: dict[str, Any]) -> None:
    path = _index_path_for(store)
    if path.is_symlink():
        raise ValueError("credential index path cannot be a symlink")
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, sort_keys=True)
    finally:
        os.chmod(path, 0o600)


def _index_entry_for_portal(store: CredentialStore, portal_key: str) -> dict[str, Any] | None:
    index = _load_index(store)
    for key, entry in index.items():
        if not isinstance(entry, dict):
            continue
        if str(entry.get("portal", "")).strip().lower() == portal_key:
            return entry
        if str(key).split(":", 1)[0].strip().lower() == portal_key:
            return entry
    return None


def _safe_ref_id(store: CredentialStore, portal_key: str, account: str, ref: Any = None) -> str:
    if ref is not None:
        try:
            return store.hash_credential_ref(ref)
        except Exception:
            logger.debug("credential ref hashing failed for portal %s", portal_key, exc_info=True)
    return hashlib.sha256(f"{portal_key}:{account}".encode()).hexdigest()[:32]


class PortalAuthManager:
    """Ensure a browser page has an authenticated, profile-complete session."""

    def __init__(
        self,
        *,
        store: CredentialStore | None = None,
        sessions_dir: Path | None = None,
    ) -> None:
        self.store = store or CredentialStore()
        if sessions_dir is not None:
            self.sessions_dir = Path(sessions_dir)
        else:
            env_dir = os.environ.get("HUNTERX_PORTAL_SESSIONS_DIR", "").strip()
            self.sessions_dir = Path(env_dir) if env_dir else DEFAULT_SESSIONS_DIR

    async def ensure_authenticated_session(
        self,
        page: Any,
        portal_key: str,
        target_url: str,
        profile: VerifiedProfile,
        resume_path: Path | str | None,
    ) -> PortalAuthResult:
        portal = _normalize_portal_key(portal_key)
        origins = allowed_origins_for_portal(portal)
        if not origins:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="origin_not_allowed",
            )

        if not self._origin_allowed(target_url, origins):
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="origin_not_allowed",
            )
        current_url = str(getattr(page, "url", "") or "")
        if current_url and current_url != "about:blank" and not self._origin_allowed(current_url, origins):
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="origin_not_allowed",
            )

        on_signup = await self._is_signup_page(page)
        if on_signup:
            return await self._handle_signup(page, portal, origins, profile, resume_path)
        return await self._handle_login(page, portal, origins, profile, resume_path)

    # ---------------------------------------------------------------- session helpers

    @staticmethod
    def _origin_allowed(url: str, origins: tuple[str, ...]) -> bool:
        result = validate_redirect_origin(url, allowed_origins=origins, allow_loopback_http=False)
        return result.allowed

    def _candidate_accounts(self, portal: str, profile: VerifiedProfile) -> list[str]:
        accounts: list[str] = []
        entry = _index_entry_for_portal(self.store, portal)
        if entry and str(entry.get("account") or "").strip():
            accounts.append(str(entry["account"]).strip())
        refs = getattr(self.store, "_refs", None)
        if isinstance(refs, dict):
            for (service, account), _ref in refs.items():
                if (
                    str(service).strip().lower() == portal
                    and str(account).strip()
                    and str(account).strip() not in accounts
                ):
                    accounts.append(str(account).strip())
        email = str(profile.contact.get("email") or "").strip()
        if email and email not in accounts:
            accounts.append(email)
        return accounts

    def _existing_state(self, portal: str, account: str) -> Path | None:
        try:
            state_path = storage_state_path(self.sessions_dir, portal, account)
        except (OSError, ValueError):
            return None
        if state_path.is_symlink() or not state_path.is_file():
            return None
        return state_path

    @staticmethod
    async def _page_text(page: Any) -> str:
        try:
            text = await page.evaluate("() => document.body.innerText")
            return str(text or "")
        except Exception:  # noqa: BLE001
            return ""

    async def _detect_challenge(self, page: Any) -> str | None:
        text = (await self._page_text(page)).lower()
        captcha_markers = (
            "captcha",
            "verify you are human",
            "i'm not a robot",
            "i am not a robot",
            "are you human",
        )
        if any(marker in text for marker in captcha_markers):
            return "captcha_detected"
        mfa_markers = (
            "two-factor",
            "two factor",
            "multi-factor",
            "multifactor",
            "authenticator app",
            "mfa required",
        )
        if any(marker in text for marker in mfa_markers):
            return "mfa_required"
        otp_markers = (
            "verification code",
            "one-time code",
            "enter the code",
            "6-digit code",
            "six-digit code",
        )
        has_otp_input = False
        try:
            otp_loc = page.locator(
                'input[autocomplete="one-time-code"], input[name="code"], input[name*="otp"]'
            )
            if await otp_loc.count() > 0 and await otp_loc.first.is_visible():
                has_otp_input = True
        except Exception:  # noqa: BLE001
            has_otp_input = False
        if has_otp_input or any(marker in text for marker in otp_markers):
            return "otp_required"
        if any(
            marker in text
            for marker in (
                "verify your identity",
                "identity verification",
                "confirm your identity",
                "government-issued id",
                "upload your id",
            )
        ):
            return "identity_verification_required"
        if any(
            marker in text
            for marker in (
                "verify your email",
                "confirm your email",
                "email verification",
                "check your inbox",
            )
        ):
            return "email_verification_required"
        return None

    async def _is_signup_page(self, page: Any) -> bool:
        url = str(getattr(page, "url", "") or "").lower()
        if any(token in url for token in ("/signup", "/sign-up", "/register", "/join")):
            return True
        try:
            confirm = page.locator(
                'input[data-automation-id="verifyPassword"], '
                'input[name="confirm_password"], input[name*="confirm"], '
                'input[id*="confirm"]'
            )
            if await confirm.count() > 0 and await confirm.first.is_visible():
                return True
        except Exception:
            logger.debug("signup confirm-password probe failed", exc_info=True)
        try:
            btn = page.locator(
                'button[data-automation-id="createAccountSubmitButton"], '
                'button:has-text("Create account"), button:has-text("Create Account"), '
                'button:has-text("Sign up"), button:has-text("Register")'
            )
            if await btn.count() > 0 and await btn.first.is_visible():
                return True
        except Exception:
            logger.debug("signup submit-button probe failed", exc_info=True)
        return False

    @staticmethod
    async def _fill(page: Any, selector: str, value: str, *, secret: bool = False) -> bool:
        try:
            loc = page.locator(selector)
            if await loc.count() == 0:
                return False
            first = loc.first
            if not await first.is_visible():
                return False
            await first.fill(value)
            return True
        except Exception as exc:
            if secret:
                # Never propagate the attempted value or library error text.
                redacted = redact_secrets(str(exc), (value,))
                if value and value in redacted:  # pragma: no cover - defense in depth
                    redacted = "[REDACTED]"
                raise _PortalAuthFillError(f"fill_failed: {redacted}") from None
            raise

    async def _click_submit(self, page: Any) -> None:
        selector = (
            'button[data-automation-id="signInSubmitButton"], '
            'input[data-automation-id="signInSubmitButton"], '
            'button[data-automation-id="createAccountSubmitButton"], '
            'button[type="submit"], input[type="submit"], '
            'button:has-text("Create account"), button:has-text("Create Account"), '
            'button:has-text("Sign up"), button:has-text("Sign In"), '
            'button:has-text("Sign in"), button:has-text("Log in"), '
            'button:has-text("Login")'
        )
        loc = page.locator(selector)
        if await loc.count() > 0:
            await loc.first.click()
            return
        raise _PortalAuthFillError("submit_control_missing")

    async def _fill_profile_contact(
        self,
        page: Any,
        profile: VerifiedProfile,
        resume_path: Path | str | None,
        origins: tuple[str, ...],
    ) -> tuple[bool, bool]:
        contact = profile.contact
        first_name = contact.get("first_name") or ""
        fields = [
            ("first_name", first_name, 'input[name="first_name"], input[id="first_name"]'),
            ("last_name", contact.get("last_name") or "", 'input[name="last_name"], input[id="last_name"]'),
            ("email", contact.get("email") or "", 'input[data-automation-id="email"], input[type="email"], input[name="email"], input[id="email"]'),
            ("phone", contact.get("phone") or "", 'input[type="tel"], input[name="phone"], input[id="phone"]'),
            (
                "city",
                contact.get("city") or contact.get("location") or "",
                'input[name="city"], input[id="city"], input[name="location"], input[id="location"]',
            ),
        ]
        filled_profile = False
        for name, value, selector in fields:
            if not value:
                continue
            try:
                if await self._fill(page, selector, value) and name in ("first_name", "last_name", "phone", "city"):
                    filled_profile = True
            except _PortalAuthFillError:
                raise
            except Exception:
                logger.debug("profile contact field %s fill failed", name, exc_info=True)
        resume_uploaded = await self._upload_resume(page, resume_path, origins)
        return filled_profile, resume_uploaded

    async def _upload_resume(
        self,
        page: Any,
        resume_path: Path | str | None,
        origins: tuple[str, ...],
    ) -> bool:
        if not resume_path:
            return False
        path = Path(resume_path)
        if not path.is_file():
            return False
        page_url = str(getattr(page, "url", "") or "")
        try:
            validate_upload_origin(page_url, allowed_origins=origins, allow_loopback_http=False)
        except RedirectOriginError:
            return False
        try:
            loc = page.locator(
                'input[type="file"][name="resume"], input[type="file"][id*="resume"], '
                'input[type="file"][name*="resume"], input[type="file"][name*="cv"], '
                'input[type="file"]'
            )
            if await loc.count() == 0:
                return False
            first = loc.first
            if not await first.is_visible():
                return False
            await first.set_input_files(str(path.resolve()))
            return True
        except Exception:  # noqa: BLE001
            return False

    async def _challenge_or_none(self, page: Any, portal: str) -> PortalAuthResult | None:
        reason = await self._detect_challenge(page)
        if reason:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason=reason,
            )
        return None

    async def _save_state(self, page: Any, portal: str, account: str) -> str:
        state = await page.context.storage_state()
        payload = state if isinstance(state, str) else json.dumps(state)
        path = write_restricted_storage_state(self.sessions_dir, portal, account, payload)
        return str(path)

    # ------------------------------------------------------------------ login flow

    async def _handle_login(
        self,
        page: Any,
        portal: str,
        origins: tuple[str, ...],
        profile: VerifiedProfile,
        resume_path: Path | str | None,
    ) -> PortalAuthResult:
        accounts = self._candidate_accounts(portal, profile)
        for account in accounts:
            state_path = self._existing_state(portal, account)
            if state_path is not None:
                return PortalAuthResult(
                    portal_key=portal,
                    action="reused_session",
                    storage_state_path=str(state_path),
                )

        challenge = await self._challenge_or_none(page, portal)
        if challenge is not None:
            return challenge

        account = accounts[0] if accounts else ""
        if not account:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="credentials_missing",
            )

        password_locator = page.locator('input[type="password"]')
        try:
            login_form_present = (
                await password_locator.count() > 0 and await password_locator.first.is_visible()
            )
        except Exception:  # noqa: BLE001
            login_form_present = False
        if not login_form_present:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="login_form_not_found",
            )

        current_url = str(getattr(page, "url", "") or "")
        try:
            origin = normalize_origin(current_url)
        except RedirectOriginError:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="origin_not_allowed",
            )

        try:
            secret = self.store.retrieve_password(
                portal,
                account,
                sign_in_origin=origin,
            )
        except Exception:  # noqa: BLE001
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="credentials_missing",
            )
        if not secret:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="credentials_missing",
            )

        try:
            if not await self._fill(
                page,
                'input[data-automation-id="email"], input[type="email"], '
                'input[name="email"], input[id="email"], input[name="username"]',
                account,
            ):
                await self._fill(
                    page,
                    'input[type="text"], input:not([type])',
                    account,
                )
            await self._fill(
                page,
                'input[data-automation-id="password"], input[type="password"]',
                secret,
                secret=True,
            )
            await self._click_submit(page)
        except _PortalAuthFillError:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="portal_auth_error",
            )

        challenge = await self._challenge_or_none(page, portal)
        if challenge is not None:
            return challenge

        post_url = str(getattr(page, "url", "") or "")
        if post_url and post_url != "about:blank" and not self._origin_allowed(post_url, origins):
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="origin_not_allowed",
            )

        try:
            still_password = page.locator('input[type="password"]')
            if await still_password.count() > 0 and await still_password.first.is_visible():
                return PortalAuthResult(
                    portal_key=portal,
                    action="handoff_required",
                    handoff_reason="sign_in_incomplete",
                )
        except Exception:
            logger.debug("post-login password probe failed", exc_info=True)

        try:
            profile_completed, resume_uploaded = await self._fill_profile_contact(
                page, profile, resume_path, origins
            )
            state_path = await self._save_state(page, portal, account)
        except Exception as exc:  # noqa: BLE001
            from app.browser_filler import _classify_close_error, _is_browser_closed_error

            reason = "browser_disconnected" if _is_browser_closed_error(exc) else "portal_auth_error"
            logger.warning(
                "Portal auth page/context closed for portal %s: reason=%s close=%s",
                portal,
                reason,
                _classify_close_error(exc),
            )
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason=reason,
            )

        ref = None
        try:
            ref = self.store._load_reference(portal, account)
        except Exception:  # noqa: BLE001
            ref = None
        return PortalAuthResult(
            portal_key=portal,
            action="logged_in",
            credential_ref_id=_safe_ref_id(self.store, portal, account, ref),
            storage_state_path=state_path,
            profile_completed=profile_completed,
            resume_uploaded=resume_uploaded,
        )

    # ----------------------------------------------------------------- signup flow

    async def _handle_signup(
        self,
        page: Any,
        portal: str,
        origins: tuple[str, ...],
        profile: VerifiedProfile,
        resume_path: Path | str | None,
    ) -> PortalAuthResult:
        challenge = await self._challenge_or_none(page, portal)
        if challenge is not None:
            return challenge

        account = str(profile.contact.get("email") or "").strip()
        if not account:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="profile_email_missing",
            )

        current_url = str(getattr(page, "url", "") or "")
        try:
            origin = normalize_origin(current_url)
        except RedirectOriginError:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="origin_not_allowed",
            )
        if origin not in origins:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="origin_not_allowed",
            )

        generated_password = _generate_password()
        try:
            profile_completed, resume_uploaded = await self._fill_profile_contact(
                page, profile, resume_path, origins
            )
            await self._fill(
                page,
                'input[data-automation-id="password"], input[name="password"], input[id="password"], input[type="password"]',
                generated_password,
                secret=True,
            )
            await self._fill(
                page,
                'input[data-automation-id="verifyPassword"], '
                'input[name="confirm_password"], input[id="confirm_password"], '
                'input[name*="confirm"], input[id*="confirm"], input[autocomplete="new-password"]',
                generated_password,
                secret=True,
            )
        except _PortalAuthFillError:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="portal_auth_error",
            )
        except Exception as exc:  # noqa: BLE001
            from app.browser_filler import _classify_close_error, _is_browser_closed_error

            reason = "browser_disconnected" if _is_browser_closed_error(exc) else "portal_auth_error"
            logger.warning(
                "Portal auth page/context closed for portal %s: reason=%s close=%s",
                portal,
                reason,
                _classify_close_error(exc),
            )
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason=reason,
            )

        # Persist the generated credential before submitting the signup form.
        try:
            tenant_origins = allowed_origins_for_tenant(portal)
            ref = self.store.store_password(
                service=portal,
                account=account,
                password=generated_password,
                portal=portal if tenant_origins else None,
                sign_in_origin=origin,
            )
            index = _load_index(self.store)
            entry: dict[str, Any] = {
                "portal": portal,
                "account": account,
                "keychain_item": ref.keychain_item,
                "sign_in_origin": ref.sign_in_origin,
                "created_at": ref.created_at,
            }
            if ref.expires_at:
                entry["expires_at"] = ref.expires_at
            if ref.portal:
                entry["tenant_portal"] = ref.portal
            index[f"{portal}:{account}"] = entry
            _save_index(self.store, index)
        except Exception as exc:  # noqa: BLE001
            message = redact_secrets(str(exc), (generated_password,))
            if generated_password in message:  # pragma: no cover - defense in depth
                message = "[REDACTED]"
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="portal_auth_error",
            )

        try:
            await self._click_submit(page)
        except _PortalAuthFillError:
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="portal_auth_error",
            )

        challenge = await self._challenge_or_none(page, portal)
        if challenge is not None:
            return challenge

        post_url = str(getattr(page, "url", "") or "")
        if post_url and post_url != "about:blank" and not self._origin_allowed(post_url, origins):
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason="origin_not_allowed",
            )

        try:
            post_profile, post_resume = await self._fill_profile_contact(
                page, profile, resume_path, origins
            )
            profile_completed = profile_completed or post_profile
            resume_uploaded = resume_uploaded or post_resume
            state_path = await self._save_state(page, portal, account)
        except Exception as exc:  # noqa: BLE001
            from app.browser_filler import _classify_close_error, _is_browser_closed_error

            reason = "browser_disconnected" if _is_browser_closed_error(exc) else "portal_auth_error"
            logger.warning(
                "Portal auth page/context closed for portal %s: reason=%s close=%s",
                portal,
                reason,
                _classify_close_error(exc),
            )
            return PortalAuthResult(
                portal_key=portal,
                action="handoff_required",
                handoff_reason=reason,
            )

        return PortalAuthResult(
            portal_key=portal,
            action="account_created",
            credential_ref_id=_safe_ref_id(self.store, portal, account, ref),
            storage_state_path=state_path,
            profile_completed=profile_completed,
            resume_uploaded=resume_uploaded,
        )


def is_storage_state_expired(state_path: Path | str, *, now_ts: float | None = None) -> bool:
    """Return True when a Playwright ``storage_state.json`` is missing, unreadable, or has expired session cookies."""
    import time

    path = Path(state_path)
    if path.is_symlink() or not path.is_file():
        return True
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return True
    if not isinstance(payload, dict):
        return True
    cookies = payload.get("cookies")
    if not isinstance(cookies, list) or not cookies:
        return True
    ts = time.time() if now_ts is None else float(now_ts)
    dated_cookies = [
        float(c["expires"])
        for c in cookies
        if isinstance(c, dict) and isinstance(c.get("expires"), (int, float)) and c["expires"] > 0
    ]
    if not dated_cookies:
        # Session-only cookies without explicit expiry are treated as reusable until portal challenges.
        return False
    return all(exp <= ts for exp in dated_cookies)


async def verify_profile_readback(
    page: Any,
    profile: VerifiedProfile,
    *,
    expected_resume_name: str | None = None,
) -> dict[str, Any]:
    """Read back saved profile fields and uploaded resume name in a fresh session (HX-04 / M03)."""
    contact = profile.contact
    selectors: dict[str, tuple[str, str]] = {
        "first_name": (
            str(contact.get("first_name") or "").strip(),
            'input[data-automation-id="legalNameSection_firstName"], input[name="first_name"], input[id="first_name"]',
        ),
        "last_name": (
            str(contact.get("last_name") or "").strip(),
            'input[data-automation-id="legalNameSection_lastName"], input[name="last_name"], input[id="last_name"]',
        ),
        "email": (
            str(contact.get("email") or "").strip(),
            'input[data-automation-id="email"], input[type="email"], input[name="email"], input[id="email"]',
        ),
        "phone": (
            str(contact.get("phone") or "").strip(),
            'input[data-automation-id="phone-number"], input[type="tel"], input[name="phone"], input[id="phone"]',
        ),
        "city": (
            str(contact.get("city") or contact.get("location") or "").strip(),
            'input[data-automation-id="addressSection_city"], input[name="city"], input[id="city"], input[name="location"], input[id="location"]',
        ),
    }
    matched: list[str] = []
    mismatched: list[str] = []
    missing: list[str] = []

    for field_name, (expected, selector) in selectors.items():
        if not expected:
            continue
        try:
            loc = page.locator(selector)
            if await loc.count() == 0:
                missing.append(field_name)
                continue
            actual = str(await loc.first.input_value() or "").strip()
            if not actual:
                missing.append(field_name)
            elif field_name == "phone":
                exp_digits = "".join(ch for ch in expected if ch.isdigit())
                act_digits = "".join(ch for ch in actual if ch.isdigit())
                if exp_digits and act_digits and exp_digits[-10:] == act_digits[-10:]:
                    matched.append(field_name)
                else:
                    mismatched.append(field_name)
            elif actual.lower() == expected.lower():
                matched.append(field_name)
            else:
                mismatched.append(field_name)
        except Exception:  # noqa: BLE001
            missing.append(field_name)

    resume_verified: bool | None = None
    if expected_resume_name:
        try:
            body_text = str(await page.evaluate("() => document.body ? document.body.innerText : ''") or "")
            resume_verified = expected_resume_name.lower() in body_text.lower()
        except Exception:  # noqa: BLE001
            resume_verified = False

    verified = (not mismatched) and bool(matched) and (resume_verified is not False)
    return {
        "verified": verified,
        "matched_fields": matched,
        "mismatched_fields": mismatched,
        "missing_fields": missing,
        "resume_verified": resume_verified,
    }


__all__ = [
    "PortalAuthManager",
    "PortalAuthResult",
    "allowed_origins_for_portal",
    "is_storage_state_expired",
    "verify_profile_readback",
]
