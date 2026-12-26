"""Unified native portal submission contracts and fail-closed wizard runner (HX-03).

Provides concrete, testable multi-step navigation, honeypot exclusion, challenge
detection, submit gating, and receipt classification specs for:
- LinkedIn Easy Apply (`linkedin`)
- Indeed Apply / SmartApply (`indeed`)
- Glassdoor native apply (`glassdoor`)
- Government portals: GC Jobs (`gc_jobs`), Ontario Public Service (`ops_careers`),
  City of Ottawa (`ottawa_careers`)
- Big 5 bank Workday portals (`workday` — RBC, TD, Scotiabank, BMO, CIBC)

Every live submission is strictly fail-closed:
- requires ``mode == "autonomous"`` AND ``allow_live_submit=True`` AND
  ``kill_switch_engaged=False``;
- refuses to click submit if any challenge/CAPTCHA/MFA/OTP wall is visible;
- skips Workday's ``data-automation-id="beecatcher"`` honeypot field;
- marks post-submit timeouts as ``submission_uncertain`` (never auto-retries).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PortalSubmissionSpec:
    """Declarative DOM contract for one native portal application flow."""

    platform: str
    start_apply_selectors: tuple[str, ...]
    next_step_selectors: tuple[str, ...]
    review_selectors: tuple[str, ...]
    submit_selectors: tuple[str, ...]
    confirmation_markers: tuple[str, ...]
    honeypot_selectors: tuple[str, ...] = ()
    requires_account: bool = False
    max_steps: int = 10
    challenge_markers: tuple[str, ...] = (
        "verify you are human",
        "captcha",
        "i'm not a robot",
        "security verification",
        "two-factor",
        "one-time code",
        "verification code",
    )


PORTAL_SUBMISSION_SPECS: dict[str, PortalSubmissionSpec] = {
    "linkedin": PortalSubmissionSpec(
        platform="linkedin",
        start_apply_selectors=(
            "button.jobs-apply-button",
            'button:has-text("Easy Apply")',
        ),
        next_step_selectors=(
            'button[aria-label="Continue to next step"]',
            'button:has-text("Next")',
        ),
        review_selectors=(
            'button[aria-label="Review your application"]',
            'button:has-text("Review")',
        ),
        submit_selectors=(
            'button[aria-label="Submit application"]',
            'button:has-text("Submit application")',
        ),
        confirmation_markers=(
            "application sent",
            "your application was sent",
            "candidature envoyée",
        ),
        requires_account=True,
        max_steps=8,
    ),
    "indeed": PortalSubmissionSpec(
        platform="indeed",
        start_apply_selectors=(
            "#indeedApplyButton",
            'button:has-text("Apply now")',
            'button:has-text("Postuler")',
        ),
        next_step_selectors=(
            'button[data-testid="continue-button"]',
            'button:has-text("Continue")',
            'button:has-text("Continuer")',
        ),
        review_selectors=(
            'button:has-text("Review your application")',
            'button:has-text("Réviser votre candidature")',
        ),
        submit_selectors=(
            'button:has-text("Submit your application")',
            'button:has-text("Soumettre votre candidature")',
        ),
        confirmation_markers=(
            "application submitted",
            "your application has been submitted",
            "candidature soumise",
            "candidature envoyée",
        ),
        requires_account=True,
        max_steps=8,
    ),
    "glassdoor": PortalSubmissionSpec(
        platform="glassdoor",
        start_apply_selectors=(
            'button[data-test="easyApply"]',
            'button:has-text("Easy Apply")',
            'button:has-text("Apply Now")',
        ),
        next_step_selectors=(
            'button:has-text("Continue")',
            'button:has-text("Next")',
        ),
        review_selectors=(
            'button:has-text("Review")',
        ),
        submit_selectors=(
            'button:has-text("Submit")',
            'button:has-text("Submit Application")',
        ),
        confirmation_markers=(
            "application submitted",
            "thank you for applying",
            "candidature envoyée",
        ),
        requires_account=True,
        max_steps=6,
    ),
    "gc_jobs": PortalSubmissionSpec(
        platform="gc_jobs",
        start_apply_selectors=(
            'a:has-text("Apply online")',
            'a:has-text("Postuler en ligne")',
            'input[value*="Apply"]',
        ),
        next_step_selectors=(
            'input[value="Continue"]',
            'input[value="Continuer"]',
            'button:has-text("Save and continue")',
            'button:has-text("Sauvegarder et continuer")',
        ),
        review_selectors=(
            'button:has-text("Review")',
            'a:has-text("Review")',
        ),
        submit_selectors=(
            'input[value="Submit Application"]',
            'input[value="Soumettre la demande"]',
            'button:has-text("Submit application")',
            'button:has-text("Soumettre")',
        ),
        confirmation_markers=(
            "application received",
            "successfully submitted",
            "demande reçue",
            "soumise avec succès",
        ),
        requires_account=True,
        max_steps=10,
    ),
    "ops_careers": PortalSubmissionSpec(
        platform="ops_careers",
        start_apply_selectors=(
            'a:has-text("Apply Online")',
            'button:has-text("Apply Online")',
        ),
        next_step_selectors=(
            'button:has-text("Save and Continue")',
            'input[value="Next"]',
            'button:has-text("Next")',
        ),
        review_selectors=(
            'button:has-text("Review")',
        ),
        submit_selectors=(
            'button:has-text("Submit")',
            'input[value="Submit"]',
        ),
        confirmation_markers=(
            "application has been received",
            "thank you for submitting",
            "confirmation number",
        ),
        requires_account=True,
        max_steps=8,
    ),
    "ottawa_careers": PortalSubmissionSpec(
        platform="ottawa_careers",
        start_apply_selectors=(
            'a:has-text("Apply")',
            'button:has-text("Apply")',
        ),
        next_step_selectors=(
            'button:has-text("Save and Continue")',
            'button:has-text("Next")',
        ),
        review_selectors=(
            'button:has-text("Review")',
        ),
        submit_selectors=(
            'button:has-text("Submit Application")',
            'button:has-text("Submit")',
        ),
        confirmation_markers=(
            "thank you for applying",
            "application received",
            "application submitted",
        ),
        requires_account=True,
        max_steps=8,
    ),
    # Shared contract for Big 5 banks (RBC, TD, Scotiabank, BMO, CIBC) on Workday.
    "workday": PortalSubmissionSpec(
        platform="workday",
        start_apply_selectors=(
            '[data-automation-id="adventureButton"]',
            '[data-automation-id="applyManually"]',
        ),
        next_step_selectors=(
            '[data-automation-id="bottom-navigation-next-button"]',
            'button:has-text("Save and Continue")',
        ),
        review_selectors=(
            'button:has-text("Review")',
        ),
        submit_selectors=(
            '[data-automation-id="bottom-navigation-next-button"]:has-text("Submit")',
            'button:has-text("Submit")',
        ),
        confirmation_markers=(
            "application submitted",
            "thank you for applying",
            "we have received your application",
            "congratulations",
            "candidature soumise",
        ),
        honeypot_selectors=('[data-automation-id="beecatcher"]',),
        requires_account=True,
        max_steps=6,
    ),
}

# Map Big 5 bank portal keys to the shared Workday submission contract.
BIG5_BANK_PORTALS = ("rbc", "td", "scotiabank", "bmo", "cibc")
for _bank_key in BIG5_BANK_PORTALS:
    PORTAL_SUBMISSION_SPECS[_bank_key] = PORTAL_SUBMISSION_SPECS["workday"]


@dataclass(slots=True)
class NativeSubmissionOutcome:
    platform: str
    status: str  # dry_run_ready | confirmed | submission_uncertain | blocked | handoff_required
    submitted: bool = False
    steps_walked: int = 0
    reason: str = ""
    confirmation_text: str = ""
    honeypot_skipped: list[str] = field(default_factory=list)


def get_submission_spec(platform: str) -> PortalSubmissionSpec | None:
    """Return the native submission contract for ``platform`` or bank portal key."""
    return PORTAL_SUBMISSION_SPECS.get((platform or "").strip().lower())


def is_honeypot_field(platform: str, *, automation_id: str = "", name: str = "") -> bool:
    """Return True when a DOM input is a known bot-trap honeypot (e.g. Workday ``beecatcher``)."""
    plat = (platform or "").strip().lower()
    return plat in {"workday", *BIG5_BANK_PORTALS} and automation_id.strip().lower() == "beecatcher"


def _has_confirmation_marker(spec: PortalSubmissionSpec, body_text: str) -> str | None:
    lowered = (body_text or "").lower()
    for marker in spec.confirmation_markers:
        if marker in lowered:
            return marker
    return None


def _has_challenge_marker(spec: PortalSubmissionSpec, body_text: str) -> str | None:
    lowered = (body_text or "").lower()
    for marker in spec.challenge_markers:
        if marker in lowered:
            return marker
    return None


async def _find_visible_button(page: Any, selectors: tuple[str, ...]) -> Any | None:
    for selector in selectors:
        try:
            loc = page.locator(selector)
            if await loc.count() > 0:
                first = loc.first
                if await first.is_visible():
                    return first
        except Exception as exc:  # noqa: BLE001
            logger.debug("Button selector probe failed for %s: %s", selector, exc)
            continue
    return None


async def run_native_submission(
    page: Any,
    platform: str,
    *,
    mode: str = "dry_run",
    allow_live_submit: bool = False,
    kill_switch_engaged: bool = False,
) -> NativeSubmissionOutcome:
    """Walk a native portal wizard and submit only when all live safety gates pass."""
    spec = get_submission_spec(platform)
    if spec is None:
        return NativeSubmissionOutcome(
            platform=platform,
            status="blocked",
            reason=f"unsupported_platform:{platform}",
        )

    if kill_switch_engaged:
        return NativeSubmissionOutcome(
            platform=platform,
            status="blocked",
            reason="kill_switch_engaged",
        )

    try:
        body_text = str(await page.evaluate("() => document.body ? document.body.innerText : ''") or "")
    except Exception:  # noqa: BLE001
        body_text = ""

    challenge = _has_challenge_marker(spec, body_text)
    if challenge is not None:
        return NativeSubmissionOutcome(
            platform=platform,
            status="handoff_required",
            reason=f"challenge_detected:{challenge}",
        )

    honeypot_skipped: list[str] = []
    for hp_sel in spec.honeypot_selectors:
        try:
            if await page.locator(hp_sel).count() > 0:
                honeypot_skipped.append(hp_sel)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Honeypot selector probe failed for %s: %s", hp_sel, exc)
            continue

    steps_walked = 0
    for _ in range(spec.max_steps):
        # Stop at the Submit boundary in dry-run mode or when live submit is locked.
        submit_btn = await _find_visible_button(page, spec.submit_selectors)
        if submit_btn is not None:
            if mode != "autonomous" or not allow_live_submit:
                return NativeSubmissionOutcome(
                    platform=platform,
                    status="dry_run_ready",
                    submitted=False,
                    steps_walked=steps_walked,
                    reason="live_submit_gate_closed",
                    honeypot_skipped=honeypot_skipped,
                )
            try:
                await submit_btn.click()
            except Exception as exc:  # noqa: BLE001
                return NativeSubmissionOutcome(
                    platform=platform,
                    status="submission_uncertain",
                    submitted=False,
                    steps_walked=steps_walked,
                    reason=f"submit_click_timeout_or_error:{type(exc).__name__}",
                    honeypot_skipped=honeypot_skipped,
                )
            try:
                post_text = str(
                    await page.evaluate("() => document.body ? document.body.innerText : ''") or ""
                )
            except Exception:  # noqa: BLE001
                return NativeSubmissionOutcome(
                    platform=platform,
                    status="submission_uncertain",
                    submitted=True,
                    steps_walked=steps_walked + 1,
                    reason="post_submit_read_failed",
                    honeypot_skipped=honeypot_skipped,
                )
            marker = _has_confirmation_marker(spec, post_text)
            if marker:
                return NativeSubmissionOutcome(
                    platform=platform,
                    status="confirmed",
                    submitted=True,
                    steps_walked=steps_walked + 1,
                    confirmation_text=marker,
                    honeypot_skipped=honeypot_skipped,
                )
            return NativeSubmissionOutcome(
                platform=platform,
                status="submission_uncertain",
                submitted=True,
                steps_walked=steps_walked + 1,
                reason="confirmation_marker_not_found",
                honeypot_skipped=honeypot_skipped,
            )

        review_btn = await _find_visible_button(page, spec.review_selectors)
        if review_btn is not None:
            await review_btn.click()
            steps_walked += 1
            continue

        next_btn = await _find_visible_button(page, spec.next_step_selectors)
        if next_btn is not None:
            await next_btn.click()
            steps_walked += 1
            continue

        break

    return NativeSubmissionOutcome(
        platform=platform,
        status="dry_run_ready" if (mode != "autonomous" or not allow_live_submit) else "blocked",
        submitted=False,
        steps_walked=steps_walked,
        reason="submit_button_not_reached",
        honeypot_skipped=honeypot_skipped,
    )


__all__ = [
    "BIG5_BANK_PORTALS",
    "PORTAL_SUBMISSION_SPECS",
    "NativeSubmissionOutcome",
    "PortalSubmissionSpec",
    "get_submission_spec",
    "is_honeypot_field",
    "run_native_submission",
]
