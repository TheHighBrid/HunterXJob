"""Track A WP-A1: PortalAuthManager tests (offline, fake Playwright page)."""

from __future__ import annotations

import asyncio
import json
import re
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.credential_store import CredentialStore, storage_state_path, write_restricted_storage_state
from app.portal_auth import (
    PortalAuthManager,
    PortalAuthResult,
    allowed_origins_for_portal,
)

# ------------------------------------------------------------------ fake DOM


class FakeElement:
    def __init__(self, page: FakePage, data: dict | None) -> None:
        self.page = page
        self.data = data

    async def fill(self, value: str) -> None:
        if self.data is None:
            raise RuntimeError("no element")
        self.page.record("fill", self.label, str(value))
        if self.page.fail_fill_on and self.page.fail_fill_on(self.data, str(value)):
            raise RuntimeError(f"failed filling value {value}")
        self.data["value"] = str(value)
        self.data["text"] = ""

    async def click(self) -> None:
        if self.data is None:
            raise RuntimeError("no element")
        self.page.record("click", self.label)
        if self.page.on_click is not None:
            self.page.on_click(self.data, self.page)

    async def input_value(self) -> str:
        if self.data is None:
            return ""
        return str(self.data.get("value", ""))

    async def is_visible(self) -> bool:
        return bool(self.data and self.data.get("visible", True))

    async def evaluate(self, script: str, arg: object = None) -> object:
        if self.data is None:
            return ""
        if "files" in script:
            files = self.data.get("files") or []
            return files[0] if files else ""
        return self.data.get("value", "")

    async def get_attribute(self, name: str) -> str | None:
        if self.data is None:
            return None
        if name in self.data.get("attrs", {}):
            return self.data["attrs"][name]
        return self.data.get(name)

    async def scroll_into_view_if_needed(self) -> None:
        return None

    async def dispatch_event(self, *_args, **_kwargs) -> None:
        return None

    async def set_input_files(self, path: str) -> None:
        if self.data is None:
            raise RuntimeError("no element")
        self.page.record("set_input_files", self.label, Path(path).name)
        self.data["files"] = [Path(path).name]

    @property
    def label(self) -> str:
        if not self.data:
            return ""
        attrs = self.data.get("attrs", {})
        return str(
            attrs.get("data-automation-id")
            or attrs.get("name")
            or attrs.get("id")
            or attrs.get("type")
            or self.data.get("text")
            or ""
        )


class FakeLocator:
    def __init__(self, page: FakePage, elements: list[dict]) -> None:
        self.page = page
        self._elements = elements

    async def count(self) -> int:
        return len(self._elements)

    @property
    def first(self) -> FakeElement:
        return FakeElement(self.page, self._elements[0] if self._elements else None)

    def nth(self, index: int) -> FakeElement:
        return FakeElement(self.page, self._elements[index] if index < len(self._elements) else None)

    async def is_visible(self) -> bool:
        return bool(self._elements and self._elements[0].get("visible", True))


_SELECTOR_ATTR_RE = re.compile(
    r"""\[\s*([a-zA-Z0-9_-]+)\s*(\*?=)\s*(?:"([^"]*)"|'([^']*)'|([^\]]+))(?:\s+([iI]))?\s*\]"""
)
_HAS_TEXT_RE = re.compile(r""":has-text\(\s*["']([^"']+)["']\s*\)""")


def _matches_simple(element: dict, selector: str) -> bool:
    sel = selector.strip()
    if not sel:
        return False
    visible_only = ":visible" in sel
    if visible_only and not element.get("visible", True):
        return False
    sel = sel.replace(":visible", "")
    tag_match = re.match(r"^([a-zA-Z][a-zA-Z0-9_-]*)", sel)
    if tag_match:
        wanted_tag = tag_match.group(1).lower()
        if element.get("tag", "").lower() != wanted_tag:
            return False
        sel = sel[len(tag_match.group(1)):]
    for text_match in _HAS_TEXT_RE.findall(sel):
        if text_match.lower() not in str(element.get("text", "")).lower():
            return False
    sel = _HAS_TEXT_RE.sub("", sel)
    attrs = element.get("attrs", {})
    for m in _SELECTOR_ATTR_RE.finditer(sel):
        attr_name = m.group(1).lower()
        op = m.group(2)
        value = m.group(3) if m.group(3) is not None else (m.group(4) if m.group(4) is not None else m.group(5))
        value = (value or "").strip()
        actual = attrs.get(attr_name)
        if actual is None and attr_name == "type":
            actual = element.get("type")
        if actual is None:
            return False
        actual_s = str(actual)
        if op == "=":
            if actual_s.lower() != value.lower():
                return False
        else:
            if value.lower() not in actual_s.lower():
                return False
    return True


class FakeContext:
    def __init__(self, page: FakePage) -> None:
        self.page = page

    async def storage_state(self) -> dict:
        return {"cookies": [{"name": "session", "value": "opaque"}], "origins": []}


class FakePage:
    def __init__(self, url: str, elements: list[dict] | None = None, *, body_text: str = "") -> None:
        self.url = url
        self.elements: list[dict] = elements or []
        self.body_text = body_text
        self.events: list[tuple] = []
        self.filled: list[tuple[str, str]] = []
        self.context = FakeContext(self)
        self.on_click = None
        self.fail_fill_on = None

    def record(self, kind: str, *args) -> None:
        self.events.append((kind, *args))
        if kind == "fill":
            self.filled.append((args[0], args[1]))

    def locator(self, selector: str) -> FakeLocator:
        parts = [p.strip() for p in selector.split(",") if p.strip()]
        matched: list[dict] = []
        for part in parts:
            for element in self.elements:
                if element not in matched and _matches_simple(element, part):
                    matched.append(element)
        return FakeLocator(self, matched)

    async def evaluate(self, script: str, arg: object = None) -> object:
        if "innerText" in script or "body" in script:
            text = self.body_text
            for element in self.elements:
                if element.get("tag") in ("h1", "h2", "p", "div", "label", "span") and element.get("text"):
                    text += "\n" + str(element.get("text"))
            return text
        return ""

    async def wait_for_load_state(self, *_args, **_kwargs) -> None:
        return None

    async def content(self) -> str:
        return await self.evaluate("() => document.body.innerText")


def el(
    tag: str,
    *,
    visible: bool = True,
    text: str = "",
    value: str = "",
    files: list[str] | None = None,
    **attrs: str,
) -> dict:
    safe_attrs = {k.replace("_", "-"): v for k, v in attrs.items()}
    if "data_automation_id" in attrs:
        safe_attrs["data-automation-id"] = attrs["data_automation_id"]
    if "type" in safe_attrs and tag == "input":
        pass
    return {
        "tag": tag,
        "visible": visible,
        "text": text,
        "value": value,
        "files": files or [],
        "attrs": safe_attrs,
        "type": safe_attrs.get("type"),
    }


def _profile():
    from app.profile import Fact, VerifiedProfile

    return VerifiedProfile(
        [
            Fact("contact:first_name", "contact", {"field": "first_name", "value": "Avery"}),
            Fact("contact:last_name", "contact", {"field": "last_name", "value": "Quinn"}),
            Fact("contact:email", "contact", {"field": "email", "value": "avery.quinn@example.com"}),
            Fact("contact:phone", "contact", {"field": "phone", "value": "+1 613 555 0142"}),
            Fact("contact:city", "contact", {"field": "city", "value": "Ottawa"}),
        ]
    )


def _fake_store(tmp_path: Path) -> tuple[CredentialStore, dict, list[tuple], Path]:
    index_file = tmp_path / "credentials_index.json"
    keychain: dict[tuple[str, str], str] = {}
    events: list[tuple] = []

    def fake_security(*args):
        cmd = args[0]
        if cmd == "add-generic-password":
            svc = args[args.index("-s") + 1]
            acct = args[args.index("-a") + 1]
            pw = args[args.index("-w") + 1]
            keychain[(svc, acct)] = pw
            events.append(("keychain_store", svc, acct))
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd == "find-generic-password":
            svc = args[args.index("-s") + 1]
            acct = args[args.index("-a") + 1]
            if (svc, acct) in keychain:
                return SimpleNamespace(returncode=0, stdout=f"{keychain[(svc, acct)]}\n", stderr="")
            return SimpleNamespace(returncode=44, stdout="", stderr="item not found")
        if cmd == "delete-generic-password":
            svc = args[args.index("-s") + 1]
            acct = args[args.index("-a") + 1] if "-a" in args else None
            if acct is None:
                removed = [key for key in list(keychain) if key[0] == svc]
                existed = bool(removed)
                for key in removed:
                    keychain.pop(key, None)
            else:
                existed = (svc, acct) in keychain
                keychain.pop((svc, acct), None)
            events.append(("keychain_delete", svc))
            return SimpleNamespace(returncode=0 if existed else 44, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unsupported")

    store = CredentialStore(index_path=index_file)
    store._security = fake_security  # type: ignore[method-assign]
    return store, keychain, events, index_file


def _write_index(index_file: Path, portal: str, account: str, origin: str) -> None:
    index_file.write_text(
        json.dumps(
            {
                f"{portal}:{account}": {
                    "portal": portal,
                    "account": account,
                    "keychain_item": f"hunterxjob.{portal}.{account}",
                    "sign_in_origin": origin,
                }
            }
        ),
        encoding="utf-8",
    )


# ------------------------------------------------------------------ tests


def test_portal_auth_result_fields_and_defaults():
    result = PortalAuthResult(portal_key="rbc", action="reused_session")
    assert result.credential_ref_id is None
    assert result.storage_state_path is None
    assert result.handoff_reason is None
    assert result.profile_completed is False
    assert result.resume_uploaded is False


def test_allowed_origins_for_portal_covers_banks_gov_and_boards():
    rbc = allowed_origins_for_portal("rbc")
    assert "https://jobs.rbc.com" in rbc
    assert "https://rbc.wd3.myworkdayjobs.com" in rbc
    assert "https://rbc.myworkdayjobs.com" in rbc

    assert "https://jobs.rbc.com" in allowed_origins_for_portal("  RBC ")
    assert "https://jobs.gc.ca" in allowed_origins_for_portal("gc_jobs")
    assert "https://ca.indeed.com" in allowed_origins_for_portal("indeed")
    assert "https://www.linkedin.com" in allowed_origins_for_portal("linkedin")
    assert "https://www.glassdoor.ca" in allowed_origins_for_portal("glassdoor")
    assert allowed_origins_for_portal("unknown_portal") == ()


def test_origin_mismatch_fails_closed_before_typing_credentials(tmp_path):
    store, _keychain, _events, index_file = _fake_store(tmp_path)
    _write_index(index_file, "rbc", "avery.quinn@example.com", "https://rbc.wd3.myworkdayjobs.com")
    page = FakePage(
        "https://evil.example/login",
        [
            el("input", type="email", name="email", id="email"),
            el("input", type="password", name="password", id="password"),
            el("button", type="submit", text="Sign In"),
        ],
    )
    manager = PortalAuthManager(store=store, sessions_dir=tmp_path / "sessions")
    result = asyncio.run(
        manager.ensure_authenticated_session(
            page,
            "rbc",
            "https://evil.example/login",
            _profile(),
            tmp_path / "resume.pdf",
        )
    )
    assert result.action == "handoff_required"
    assert result.handoff_reason == "origin_not_allowed"
    assert result.credential_ref_id is None
    assert page.filled == []
    assert not list((tmp_path / "sessions").rglob("storage_state.json")) if (tmp_path / "sessions").exists() else True


def test_existing_storage_state_is_reused(tmp_path):
    sessions_dir = tmp_path / "sessions"
    state_file = write_restricted_storage_state(
        sessions_dir, "rbc", "avery.quinn@example.com", json.dumps({"cookies": []})
    )
    store, _keychain, _events, _index = _fake_store(tmp_path)
    page = FakePage("https://rbc.wd3.myworkdayjobs.com/RBC")
    manager = PortalAuthManager(store=store, sessions_dir=sessions_dir)
    result = asyncio.run(
        manager.ensure_authenticated_session(
            page,
            "rbc",
            "https://rbc.wd3.myworkdayjobs.com/RBC",
            _profile(),
            tmp_path / "resume.pdf",
        )
    )
    assert result.action == "reused_session"
    assert result.storage_state_path == str(state_file)
    assert result.handoff_reason is None
    assert result.profile_completed is False
    assert result.resume_uploaded is False
    assert page.filled == []


def test_jit_login_workday_fills_secret_saves_0600_state_and_profile(tmp_path):
    store, keychain, _events, index_file = _fake_store(tmp_path)
    secret = "SyntheticPortalPass!7788"  # noqa: S105  # nosec B105
    origin = "https://rbc.wd3.myworkdayjobs.com"
    store.store_password("rbc", "avery.quinn@example.com", secret, sign_in_origin=origin)
    _write_index(index_file, "rbc", "avery.quinn@example.com", origin)
    keychain.clear()  # force retrieval from a fresh keychain through fake_security? re-add below
    keychain[("hunterxjob.rbc.avery.quinn@example.com", "avery.quinn@example.com")] = secret
    resume = tmp_path / "avery_quinn_cv.pdf"
    resume.write_bytes(b"%PDF-1.4 resume")

    page = FakePage(
        f"{origin}/RBC/login",
        [
            el("input", type="email", data_automation_id="email", name="email"),
            el("input", type="password", data_automation_id="password", name="password"),
            el("button", type="submit", data_automation_id="signInSubmitButton", text="Sign In"),
        ],
    )

    def after_click(_btn, p: FakePage) -> None:
        p.url = f"{origin}/RBC/profile"
        p.elements = [
            el("input", type="text", name="first_name", id="first_name"),
            el("input", type="text", name="last_name", id="last_name"),
            el("input", type="email", name="email", id="email"),
            el("input", type="tel", name="phone", id="phone"),
            el("input", type="text", name="city", id="city"),
            el("input", type="file", name="resume", id="resume"),
        ]

    page.on_click = after_click
    manager = PortalAuthManager(store=store, sessions_dir=tmp_path / "sessions")
    result = asyncio.run(
        manager.ensure_authenticated_session(
            page,
            "rbc",
            f"{origin}/RBC/login",
            _profile(),
            resume,
        )
    )
    assert result.action == "logged_in"
    assert result.handoff_reason is None
    assert result.credential_ref_id
    assert result.profile_completed is True
    assert result.resume_uploaded is True
    filled_values = dict(page.filled)
    assert filled_values["email"] == "avery.quinn@example.com"
    assert filled_values["password"] == secret
    assert filled_values.get("first_name") == "Avery"
    assert filled_values.get("phone") == "+1 613 555 0142"
    state_path = storage_state_path(tmp_path / "sessions", "rbc", "avery.quinn@example.com")
    assert state_path.is_file()
    assert stat.S_IMODE(state_path.stat().st_mode) == 0o600
    assert json.loads(state_path.read_text(encoding="utf-8"))["cookies"]
    assert result.storage_state_path == str(state_path)
    assert secret not in repr(result)
    assert secret not in str(result)
    assert secret not in state_path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("body", "elements", "expected"),
    [
        ("Please verify you are human", [], "captcha_detected"),
        ("Two-factor authentication required", [], "mfa_required"),
        ("Enter the verification code sent to your phone", [], "otp_required"),
        ("Verify your identity to continue", [], "identity_verification_required"),
        ("Check your email to verify your email address", [], "email_verification_required"),
        ("", [el("input", type="text", autocomplete="one-time-code", name="code")], "otp_required"),
    ],
)
def test_auth_handoff_on_verification_otp_mfa_captcha(tmp_path, body, elements, expected):
    store, _keychain, _events, index_file = _fake_store(tmp_path)
    secret = "SyntheticPortalPass!7788"  # noqa: S105  # nosec B105
    origin = "https://rbc.wd3.myworkdayjobs.com"
    _write_index(index_file, "rbc", "avery.quinn@example.com", origin)
    store._refs[("rbc", "avery.quinn@example.com")] = SimpleNamespace(
        service="rbc",
        account="avery.quinn@example.com",
        keychain_item="hunterxjob.rbc.avery.quinn@example.com",
        created_at="2026-01-01T00:00:00+00:00",
        expires_at=None,
        portal=None,
        sign_in_origin=origin,
    )
    page = FakePage(
        f"{origin}/RBC/login",
        [el("input", type="password", name="password"), *elements],
        body_text=body,
    )
    manager = PortalAuthManager(store=store, sessions_dir=tmp_path / "sessions")
    result = asyncio.run(
        manager.ensure_authenticated_session(
            page, "rbc", f"{origin}/RBC/login", _profile(), tmp_path / "resume.pdf"
        )
    )
    assert result.action == "handoff_required"
    assert result.handoff_reason == expected
    assert page.filled == []
    assert not storage_state_path(tmp_path / "sessions", "rbc", "avery.quinn@example.com").exists()
    assert secret not in repr(result)


def test_login_wall_without_stored_credential_hands_off(tmp_path):
    store, _keychain, _events, _index = _fake_store(tmp_path)
    origin = "https://rbc.wd3.myworkdayjobs.com"
    page = FakePage(
        f"{origin}/RBC/login",
        [
            el("input", type="email", name="email"),
            el("input", type="password", name="password"),
            el("button", type="submit", text="Sign In"),
        ],
    )
    manager = PortalAuthManager(store=store, sessions_dir=tmp_path / "sessions")
    result = asyncio.run(
        manager.ensure_authenticated_session(
            page, "rbc", f"{origin}/RBC/login", _profile(), tmp_path / "resume.pdf"
        )
    )
    assert result.action == "handoff_required"
    assert result.handoff_reason == "credentials_missing"
    assert result.credential_ref_id is None
    assert page.filled == []


def test_account_creation_persists_csprng_credential_before_submit_and_completes_profile(tmp_path):
    store, keychain, store_events, index_file = _fake_store(tmp_path)
    resume = tmp_path / "avery_quinn_cv.pdf"
    resume.write_bytes(b"%PDF-1.4 resume")
    origin = "https://www.linkedin.com"
    page = FakePage(
        f"{origin}/signup",
        [
            el("input", type="text", name="first_name", id="first_name"),
            el("input", type="text", name="last_name", id="last_name"),
            el("input", type="email", name="email", id="email"),
            el("input", type="tel", name="phone", id="phone"),
            el("input", type="text", name="city", id="city"),
            el("input", type="password", name="password", id="password"),
            el("input", type="password", name="confirm_password", id="confirm_password"),
            el("input", type="file", name="resume", id="resume"),
            el("button", type="submit", text="Create account"),
        ],
    )

    def after_submit(_btn, p: FakePage) -> None:
        p.events.append(("form_submit",))
        p.url = f"{origin}/feed"
        p.elements = [el("p", text="Welcome to your account")]

    page.on_click = after_submit
    # Keep page and keychain event logs in one ordered timeline.
    page.events = store_events
    manager = PortalAuthManager(store=store, sessions_dir=tmp_path / "sessions")
    result = asyncio.run(
        manager.ensure_authenticated_session(
            page,
            "linkedin",
            f"{origin}/signup",
            _profile(),
            resume,
        )
    )
    assert result.action == "account_created"
    assert result.handoff_reason is None
    assert result.credential_ref_id
    assert result.profile_completed is True
    assert result.resume_uploaded is True
    assert result.storage_state_path
    filled_values = dict(page.filled)
    assert filled_values["first_name"] == "Avery"
    assert filled_values["last_name"] == "Quinn"
    assert filled_values["email"] == "avery.quinn@example.com"
    assert filled_values["phone"] == "+1 613 555 0142"
    assert filled_values["city"] == "Ottawa"
    generated = filled_values["password"]
    assert filled_values["confirm_password"] == generated
    assert len(generated) >= 24
    assert len(set(generated)) >= 8
    assert len(keychain) == 1
    stored_password = next(iter(keychain.values()))
    assert stored_password == generated

    kinds = [event[0] for event in page.events]
    assert kinds.index("keychain_store") < kinds.index("form_submit")
    assert kinds.count("keychain_store") == 1

    assert stat.S_IMODE(index_file.stat().st_mode) == 0o600
    index_data = json.loads(index_file.read_text(encoding="utf-8"))
    entry = index_data["linkedin:avery.quinn@example.com"]
    assert entry["portal"] == "linkedin"
    assert entry["account"] == "avery.quinn@example.com"
    assert entry["sign_in_origin"] == origin
    assert generated not in index_file.read_text(encoding="utf-8")
    state_path = storage_state_path(tmp_path / "sessions", "linkedin", "avery.quinn@example.com")
    assert state_path.is_file()
    assert stat.S_IMODE(state_path.stat().st_mode) == 0o600
    assert generated not in state_path.read_text(encoding="utf-8")
    assert generated not in repr(result)
    assert generated not in str(result)


def test_signup_fill_failure_never_leaks_generated_password(tmp_path):
    store, _keychain, _events, _index = _fake_store(tmp_path)
    origin = "https://www.linkedin.com"
    page = FakePage(
        f"{origin}/signup",
        [
            el("input", type="text", name="first_name", id="first_name"),
            el("input", type="email", name="email", id="email"),
            el("input", type="password", name="password", id="password"),
            el("button", type="submit", text="Create account"),
        ],
    )
    attempted: list[str] = []
    page.fail_fill_on = lambda data, value: (data.get("attrs", {}).get("name") == "password" and (attempted.append(value) or True))
    manager = PortalAuthManager(store=store, sessions_dir=tmp_path / "sessions")
    result = asyncio.run(
        manager.ensure_authenticated_session(
            page, "linkedin", f"{origin}/signup", _profile(), tmp_path / "resume.pdf"
        )
    )
    assert attempted
    generated = attempted[0]
    assert result.action == "handoff_required"
    assert result.handoff_reason is not None
    assert result.handoff_reason.startswith("portal_auth_error")
    assert generated not in repr(result)
    assert generated not in str(result)


def test_ref_hash_failure_does_not_log_credential_data(caplog):
    from app.portal_auth import _safe_ref_id

    class FailingStore:
        def hash_credential_ref(self, ref):
            raise ValueError("private test account information")

    with caplog.at_level("DEBUG"):
        identifier = _safe_ref_id(FailingStore(), "test-portal", "private-account", object())
    assert re.fullmatch(r"[a-f0-9]{32}", identifier)
    assert "private test account information" not in caplog.text
    assert "private-account" not in caplog.text
    assert "using fallback identifier" in caplog.text
