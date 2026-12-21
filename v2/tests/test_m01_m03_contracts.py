"""Unit & async contract tests for M01-M03 deliverables (HX-03, HX-04)."""
from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.inbox_matcher import (
    EmailMessage,
    extract_otp_code,
    extract_verification_link,
    match_otp_email,
)
from app.portal_auth import (
    PortalAuthManager,
    is_storage_state_expired,
    verify_profile_readback,
)
from app.portal_submission import (
    BIG5_BANK_PORTALS,
    get_submission_spec,
    is_honeypot_field,
    run_native_submission,
)
from app.profile import Fact, VerifiedProfile


class _FakeLocator:
    def __init__(self, *, count: int = 0, visible: bool = False, value: str = "", on_click=None) -> None:
        self._count = count
        self._visible = visible
        self._value = value
        self._on_click = on_click
        self.first = self

    async def count(self) -> int:
        return self._count

    async def is_visible(self) -> bool:
        return self._visible

    async def input_value(self) -> str:
        return self._value

    async def click(self) -> None:
        if self._on_click is not None:
            self._on_click()


class _FakePage:
    def __init__(
        self,
        *,
        body_text: str = "",
        post_submit_text: str = "",
        selectors: dict[str, _FakeLocator] | None = None,
        url: str = "https://cibc.wd3.myworkdayjobs.com/en-US/search/job/1/apply/applyManually",
    ) -> None:
        self.url = url
        self._body_text = body_text
        self._post_submit_text = post_submit_text
        self._selectors = selectors or {}
        self._step = 0
        self.clicked: list[str] = []

    def locator(self, selector: str) -> _FakeLocator:
        if selector in self._selectors:
            return self._selectors[selector]
        # Support comma-separated selectors by returning the first match with count > 0.
        for part in [p.strip() for p in selector.split(",")]:
            if part in self._selectors and self._selectors[part]._count > 0:
                return self._selectors[part]
        return _FakeLocator(count=0, visible=False)

    async def evaluate(self, _script: str) -> str:
        return self._body_text


# ---------------------------------------------------------------------------
# HX-03: Unified native portal submission contracts
# ---------------------------------------------------------------------------


def test_submission_specs_cover_all_beta_families() -> None:
    for platform in ("linkedin", "indeed", "glassdoor", "gc_jobs", "ops_careers", "ottawa_careers", "workday"):
        spec = get_submission_spec(platform)
        assert spec is not None, f"missing spec for {platform}"
        assert spec.submit_selectors
        assert spec.confirmation_markers
    for bank in BIG5_BANK_PORTALS:
        spec = get_submission_spec(bank)
        assert spec is not None
        assert spec.platform == "workday"
        assert '[data-automation-id="beecatcher"]' in spec.honeypot_selectors


def test_workday_beecatcher_honeypot_detection() -> None:
    assert is_honeypot_field("workday", automation_id="beecatcher", name="website") is True
    assert is_honeypot_field("cibc", automation_id="beecatcher", name="website") is True
    assert is_honeypot_field("bmo", automation_id="email", name="email") is False
    assert is_honeypot_field("linkedin", automation_id="beecatcher", name="website") is False


def test_native_submission_dry_run_stops_at_submit_and_skips_honeypot() -> None:
    page = _FakePage(
        body_text="Review your application",
        selectors={
            '[data-automation-id="beecatcher"]': _FakeLocator(count=1, visible=True),
            '[data-automation-id="bottom-navigation-next-button"]:has-text("Submit")': _FakeLocator(
                count=1, visible=True
            ),
        },
    )
    outcome = asyncio.run(
        run_native_submission(page, "cibc", mode="dry_run", allow_live_submit=False)
    )
    assert outcome.status == "dry_run_ready"
    assert outcome.submitted is False
    assert outcome.reason == "live_submit_gate_closed"
    assert '[data-automation-id="beecatcher"]' in outcome.honeypot_skipped


def test_native_submission_respects_kill_switch_and_challenge_wall() -> None:
    page = _FakePage(body_text="Please verify you are human before continuing.")
    ks = asyncio.run(
        run_native_submission(
            page, "linkedin", mode="autonomous", allow_live_submit=True, kill_switch_engaged=True
        )
    )
    assert ks.status == "blocked"
    assert ks.reason == "kill_switch_engaged"

    challenge = asyncio.run(
        run_native_submission(page, "linkedin", mode="autonomous", allow_live_submit=True)
    )
    assert challenge.status == "handoff_required"
    assert challenge.submitted is False
    assert "challenge_detected" in challenge.reason


def test_native_submission_walks_wizard_and_confirms_receipt() -> None:
    state = {"phase": "step1"}

    def _to_review() -> None:
        state["phase"] = "review"

    def _to_submit() -> None:
        state["phase"] = "submit"

    def _submit() -> None:
        state["phase"] = "done"

    class _WizardPage(_FakePage):
        def locator(self, selector: str) -> _FakeLocator:
            if state["phase"] == "step1" and selector == 'button[aria-label="Continue to next step"]':
                return _FakeLocator(count=1, visible=True, on_click=_to_review)
            if state["phase"] == "review" and selector == 'button[aria-label="Review your application"]':
                return _FakeLocator(count=1, visible=True, on_click=_to_submit)
            if state["phase"] == "submit" and selector == 'button[aria-label="Submit application"]':
                return _FakeLocator(count=1, visible=True, on_click=_submit)
            return _FakeLocator(count=0, visible=False)

        async def evaluate(self, _script: str) -> str:
            if state["phase"] == "done":
                return "Your application was sent to ExampleCo."
            return "Easy Apply"

    outcome = asyncio.run(
        run_native_submission(_WizardPage(), "linkedin", mode="autonomous", allow_live_submit=True)
    )
    assert outcome.status == "confirmed"
    assert outcome.submitted is True
    assert outcome.steps_walked == 3
    assert outcome.confirmation_text == "your application was sent"


def test_native_submission_marks_missing_receipt_as_uncertain() -> None:
    page = _FakePage(
        body_text="Processing...",
        selectors={
            'button:has-text("Submit your application")': _FakeLocator(count=1, visible=True),
        },
    )
    outcome = asyncio.run(
        run_native_submission(page, "indeed", mode="autonomous", allow_live_submit=True)
    )
    assert outcome.status == "submission_uncertain"
    assert outcome.submitted is True
    assert outcome.reason == "confirmation_marker_not_found"


# ---------------------------------------------------------------------------
# HX-04: Session expiry, Workday signup detection, profile read-back
# ---------------------------------------------------------------------------


def test_storage_state_expiry_checks(tmp_path: Path) -> None:
    now = time.time()
    missing = tmp_path / "missing.json"
    assert is_storage_state_expired(missing, now_ts=now) is True

    expired = tmp_path / "expired.json"
    expired.write_text(json.dumps({"cookies": [{"name": "sid", "expires": now - 10}]}), encoding="utf-8")
    assert is_storage_state_expired(expired, now_ts=now) is True

    valid = tmp_path / "valid.json"
    valid.write_text(json.dumps({"cookies": [{"name": "sid", "expires": now + 3600}]}), encoding="utf-8")
    assert is_storage_state_expired(valid, now_ts=now) is False

    session_only = tmp_path / "session.json"
    session_only.write_text(json.dumps({"cookies": [{"name": "sid", "expires": -1}]}), encoding="utf-8")
    assert is_storage_state_expired(session_only, now_ts=now) is False


def test_portal_auth_detects_live_workday_signup_controls() -> None:
    page = _FakePage(
        selectors={
            'input[data-automation-id="verifyPassword"]': _FakeLocator(count=1, visible=True),
        }
    )
    mgr = PortalAuthManager.__new__(PortalAuthManager)
    assert asyncio.run(mgr._is_signup_page(page)) is True


def test_profile_readback_verifies_fields_and_resume() -> None:
    profile = VerifiedProfile(
        facts=[
            Fact(key=k, category="contact", data={"field": k, "value": v})
            for k, v in {
                "first_name": "Alex",
                "last_name": "Taylor",
                "email": "alex@example.com",
                "phone": "613-555-0100",
                "city": "Ottawa",
            }.items()
        ]
    )
    page = _FakePage(
        body_text="Uploaded resume: tailored_resume.pdf",
        selectors={
            'input[data-automation-id="legalNameSection_firstName"]': _FakeLocator(count=1, visible=True, value="Alex"),
            'input[data-automation-id="legalNameSection_lastName"]': _FakeLocator(count=1, visible=True, value="Taylor"),
            'input[data-automation-id="email"]': _FakeLocator(count=1, visible=True, value="alex@example.com"),
            'input[data-automation-id="phone-number"]': _FakeLocator(count=1, visible=True, value="(613) 555-0100"),
            'input[data-automation-id="addressSection_city"]': _FakeLocator(count=1, visible=True, value="Ottawa"),
        },
    )
    report = asyncio.run(
        verify_profile_readback(page, profile, expected_resume_name="tailored_resume.pdf")
    )
    assert report["verified"] is True
    assert set(report["matched_fields"]) == {"first_name", "last_name", "email", "phone", "city"}
    assert report["mismatched_fields"] == []
    assert report["resume_verified"] is True


# ---------------------------------------------------------------------------
# HX-04: Automated OTP / email verification parser
# ---------------------------------------------------------------------------


def test_extract_otp_code_and_verification_link() -> None:
    assert extract_otp_code("Your verification code", "Enter 482910 to sign in.") == "482910"
    assert extract_otp_code("Code de vérification", "Votre code de vérification est 739104.") == "739104"
    assert extract_otp_code("Invoice #2026", "Thank you for your payment on 2026-12-21.") is None

    body = "Confirm your email here: https://cibc.wd3.myworkdayjobs.com/verify?token=abc123"
    assert (
        extract_verification_link(body, allowed_domains=("myworkdayjobs.com",))
        == "https://cibc.wd3.myworkdayjobs.com/verify?token=abc123"
    )
    assert extract_verification_link(body, allowed_domains=("evil.example",)) is None


def test_match_otp_email_filters_domain_staleness_and_used_codes() -> None:
    now = datetime.now(UTC)
    msgs = [
        EmailMessage(
            sender="noreply@evil.example",
            recipient="alex@example.com",
            subject="Verification code",
            body="Code: 999999",
            date=now,
        ),
        EmailMessage(
            sender="noreply@myworkdayjobs.com",
            recipient="alex@example.com",
            subject="Verification code",
            body="Your verification code is 111111",
            date=now - timedelta(minutes=30),
        ),
        EmailMessage(
            sender="noreply@myworkdayjobs.com",
            recipient="alex@example.com",
            subject="Verification code",
            body="Your verification code is 222222",
            date=now - timedelta(seconds=10),
        ),
        EmailMessage(
            sender="noreply@myworkdayjobs.com",
            recipient="alex@example.com",
            subject="Verification code",
            body="Your verification code is 333333",
            date=now - timedelta(seconds=5),
        ),
    ]
    code, link = match_otp_email(
        msgs,
        portal_domain="myworkdayjobs.com",
        requested_after=now - timedelta(minutes=2),
        used_codes={"333333"},
    )
    assert code == "222222"
    assert link is None
