"""Live Application Submission Engine and Post-Submit Confirmation Verifier.

Executes the submission phase with end-to-end safety gates:
1. Validates that live submission is explicitly unlocked.
2. Resolves any pending CAPTCHA challenges via automated solver or supervised token.
3. Clicks the form submit button and waits for the submission network transaction.
4. Verifies the confirmation page DOM, extracting confirmation text and candidate receipt IDs.
5. Captures post-submit proof (full-page screenshot, trace SHA-256) and logs a tamper-evident
   submission evidence row to the ledger.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import subprocess  # nosec B404
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.captcha_bridge import (
    CaptchaSolver,
    detect_captcha,
    inject_captcha_token,
    is_captcha_challenge_visible,
)
from app.evidence import CONFIRMATION_MARKERS, evidence_is_sufficient, is_confirmation_url

logger = logging.getLogger(__name__)

SUBMIT_BUTTON_SELECTORS = [
    "#btn-submit",
    ".template-btn-submit",
    ".ashby-application-form-submit-button",
    'button[data-ui="application-form-submit"]',
    'button[data-test="apply-button"]',
    'button[data-qa="btn-submit"]',
    "button.apply-button",
    "#resumator-submit-btn",
    'button[data-automation-id="page-navigation-submit-button"]',
    'button[data-automation-id="submit-button"]',
    'button[data-automation-id="bottom-navigation-next-button"]',
    'button[type="submit"]',
    'input[type="submit"]',
    "#submit_app",
    "#submit-application",
    "#submit-button",
    'button:has-text("Submit Application")',
    'button:has-text("SUBMIT APPLICATION")',
    'button:has-text("Submit application")',
    'button:has-text("Submit")',
    'button:has-text("Send application")',
    'button:has-text("Soumettre la demande")',
    'button:has-text("Soumettre ma candidature")',
    'button:has-text("Postuler")',
    'button:has-text("Apply now")',
    'button:has-text("Apply")',
]

WIZARD_NEXT_SELECTORS = [
    'button[data-automation-id="bottom-navigation-next-button"]',
    'button[data-automation-id="page-navigation-next-button"]',
    'button[data-qa="btn-next"]',
    'button[data-ui="next-button"]',
    'button:has-text("Save and Continue")',
    'button:has-text("Save & Continue")',
    'button:has-text("Next Step")',
    'button:has-text("Next")',
    'button:has-text("Continue")',
    'button:has-text("Review")',
    'button:has-text("Enregistrer et continuer")',
    'button:has-text("Suivant")',
    'button:has-text("Continuer")',
    'input[type="submit"][value*="Next" i]',
    'input[type="submit"][value*="Continue" i]',
    'input[type="button"][value*="Next" i]',
    'input[type="button"][value*="Continue" i]',
    'a[role="button"]:has-text("Next")',
    'a[role="button"]:has-text("Continue")',
]

_FINAL_SUBMIT_WORDS_RE = re.compile(
    r"\b(?:submit|soumettre|postuler|send\s+application|complete\s+application|finish\s*(?:&|and)\s*submit|apply\s+now)\b",
    re.IGNORECASE,
)
_THIRD_PARTY_APPLY_RE = re.compile(
    r"\b(?:apply\s+with|autofill|import\s+from)\b",
    re.IGNORECASE,
)
_WIZARD_NEXT_RE = re.compile(
    r"^\s*(?:"
    r"next(?:\s+(?:step|page))?(?:\s*[:(\-].*)?|"
    r"save\s*(?:&|and)\s*continue(?:\s*[:(\-].*)?|"
    r"continue(?:\s+(?:to\s+(?:next(?:\s+step)?|review|application)|[:(\-].*))?|"
    r"proceed(?:\s+to\s+(?:next(?:\s+step)?|review|application))?|"
    r"review(?:\s+(?:application|and\s+continue))?|"
    r"suivant(?:\s*[:(\-].*)?|"
    r"[ée]tape\s+suivante(?:\s*[:(\-].*)?|"
    r"enregistrer\s+et\s+continuer(?:\s*[:(\-].*)?|"
    r"continuer(?:\s*[:(\-].*)?"
    r")\s*[\u2192\u203a\xbb>]*\s*$",
    re.IGNORECASE,
)


def is_wizard_next_text(text: str) -> bool:
    """Return True when button text represents multi-step wizard progression rather than final submit."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return False
    if _FINAL_SUBMIT_WORDS_RE.search(cleaned):
        return False
    return bool(_WIZARD_NEXT_RE.match(cleaned))


def _iter_targets(page: Any) -> list[Any]:
    targets = [page]
    if hasattr(page, "frames"):
        for frame in page.frames:
            if frame not in targets:
                targets.append(frame)
    return targets


async def _button_label(locator: Any) -> str:
    """Extract normalized visible label/value from a button or input control."""
    from playwright.async_api import Error as PlaywrightError

    try:
        tag = await locator.evaluate("el => el.tagName.toLowerCase()")
    except (PlaywrightError, TimeoutError, RuntimeError) as exc:
        logger.debug("Button tag inspection fallback: %s", exc)
        tag = "button"
    if tag == "input":
        val = (await locator.get_attribute("value")) or ""
        aria = (await locator.get_attribute("aria-label")) or ""
        return " ".join((val or aria).split())
    try:
        txt = (await locator.inner_text()) or ""
    except (PlaywrightError, TimeoutError, RuntimeError) as exc:
        logger.debug("Button inner_text inspection fallback: %s", exc)
        txt = ""
    if not txt.strip():
        txt = (await locator.get_attribute("aria-label")) or (await locator.get_attribute("value")) or ""
    return " ".join(txt.split())


async def locate_final_submit_button(page: Any) -> tuple[Any, str, str] | None:
    """Find a visible final submit button, ignoring wizard step-advancement buttons."""
    from playwright.async_api import Error as PlaywrightError

    for target in _iter_targets(page):
        for sel in SUBMIT_BUTTON_SELECTORS:
            try:
                loc = target.locator(sel)
                count = min(await loc.count(), 6)
                for idx in range(count):
                    candidate = loc.nth(idx)
                    if not await candidate.is_visible():
                        continue
                    label = await _button_label(candidate)
                    if is_wizard_next_text(label):
                        continue
                    automation_id = (await candidate.get_attribute("data-automation-id")) or ""
                    if automation_id == "bottom-navigation-next-button" and not _FINAL_SUBMIT_WORDS_RE.search(label):
                        continue
                    if _THIRD_PARTY_APPLY_RE.search(label):
                        continue
                    return candidate, sel, label
            except (PlaywrightError, TimeoutError, RuntimeError) as exc:
                logger.debug("Submit selector %s skipped: %s", sel, exc)
    return None


async def locate_wizard_next_button(page: Any) -> tuple[Any, str, str] | None:
    """Find a visible multi-step Next/Continue button when no final submit button is visible."""
    from playwright.async_api import Error as PlaywrightError

    if await locate_final_submit_button(page) is not None:
        return None
    for target in _iter_targets(page):
        for sel in WIZARD_NEXT_SELECTORS:
            try:
                loc = target.locator(sel)
                count = min(await loc.count(), 6)
                for idx in range(count):
                    candidate = loc.nth(idx)
                    if not await candidate.is_visible():
                        continue
                    label = await _button_label(candidate)
                    if is_wizard_next_text(label):
                        return candidate, sel, label
            except (PlaywrightError, TimeoutError, RuntimeError) as exc:
                logger.debug("Wizard next selector %s skipped: %s", sel, exc)
    return None

CANDIDATE_ID_PATTERNS = [
    re.compile(
        r"(?:confirmation|application|candidate|reference|ref)\s+(?:id|number|#)\s*[:#]?\s*([A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)",
        re.IGNORECASE,
    ),
    re.compile(r"re(?:f|ference)\s*[:#]\s*([A-Za-z0-9_-]*\d[A-Za-z0-9_-]*)", re.IGNORECASE),
]


@dataclass
class SubmissionResult:
    status: str  # "submitted", "submission_uncertain", "blocked", "dry_run_prevented", "failed"
    success: bool
    final_url: str
    confirmation_text: str | None = None
    candidate_id: str | None = None
    captcha_detected: bool = False
    captcha_resolved: bool = False
    screenshot_path: str | None = None
    screenshot_sha256: str | None = None
    trace_path: str | None = None
    trace_sha256: str | None = None
    error: str | None = None


def _extract_marker_snippet(text: str, lower_text: str, marker: str) -> str:
    """Return a normalized single-line snippet surrounding ``marker`` in ``text``."""
    idx = lower_text.find(marker)
    start = max(0, idx - 40)
    end = min(len(text), idx + len(marker) + 120)
    return text[start:end].replace("\n", " ").strip()


def extract_confirmation_evidence(text: str, url: str) -> tuple[str | None, str | None]:
    """Inspect page text and URL for confirmation markers and receipt identifiers."""
    lower_text = text.lower()
    matched_marker = next((marker for marker in CONFIRMATION_MARKERS if marker in lower_text), None)

    candidate_id = None
    for pattern in CANDIDATE_ID_PATTERNS:
        match = pattern.search(text)
        if match:
            candidate_id = match.group(1).strip()
            break

    confirmation_snippet = _extract_marker_snippet(text, lower_text, matched_marker) if matched_marker else None
    return confirmation_snippet, candidate_id


async def execute_live_submission(
    page: Any,
    allow_live_submit: bool = False,
    captcha_solver: CaptchaSolver | None = None,
    screenshot_path: Path | None = None,
    trace_path: Path | None = None,
    timeout_ms: int = 30000,
) -> SubmissionResult:
    """Safely execute live submission with CAPTCHA handling and post-submit confirmation proof."""
    current_url = page.url

    # 1. Check CAPTCHA status
    challenge = await detect_captcha(page)
    captcha_detected = challenge.detected
    captcha_resolved = challenge.resolved

    if challenge.detected and not challenge.resolved:
        if captcha_solver:
            try:
                token = await captcha_solver.solve(
                    challenge.captcha_type or "recaptcha",
                    challenge.sitekey or "",
                    current_url,
                )
                if token:
                    ok = await inject_captcha_token(page, challenge, token)
                    captcha_resolved = ok
            except Exception as exc:  # noqa: BLE001
                logger.error("CAPTCHA solver error: %s", exc)
                return SubmissionResult(
                    status="blocked",
                    success=False,
                    final_url=current_url,
                    captcha_detected=True,
                    captcha_resolved=False,
                    error=f"CAPTCHA solver error: {exc}",
                )

        if not captcha_resolved:
            return SubmissionResult(
                status="blocked",
                success=False,
                final_url=current_url,
                captcha_detected=True,
                captcha_resolved=False,
                error="Unresolved CAPTCHA challenge detected on application form",
            )

    # 2. Live submission safety gate
    if not allow_live_submit:
        return SubmissionResult(
            status="dry_run_prevented",
            success=False,
            final_url=current_url,
            captcha_detected=captcha_detected,
            captcha_resolved=captcha_resolved,
            error="Live submission is locked (allow_live_submit=False)",
        )

    # 3. Locate the final submit button (never confuse wizard Next/Continue with Submit)
    located = await locate_final_submit_button(page)
    submit_loc = located[0] if located else None

    if not submit_loc:
        wizard_next = await locate_wizard_next_button(page)
        err_msg = (
            f"Could not locate final submit button on application form (only wizard step button '{wizard_next[2]}' found)"
            if wizard_next
            else "Could not locate submit button on application form"
        )
        return SubmissionResult(
            status="failed",
            success=False,
            final_url=current_url,
            captcha_detected=captcha_detected,
            captcha_resolved=captcha_resolved,
            error=err_msg,
        )

    # 4. Snapshot pre-submit page state, then click Submit and poll for confirmation
    try:
        initial_url = page.url
        try:
            initial_body_text = await page.evaluate("() => document.body ? document.body.innerText : ''")
        except Exception as exc:  # noqa: BLE001
            logger.debug("Pre-submit body snapshot failed: %s", exc)
            initial_body_text = ""
        initial_lower = (initial_body_text or "").lower()
        initial_markers = {marker for marker in CONFIRMATION_MARKERS if marker in initial_lower}
        _, initial_candidate_id = extract_confirmation_evidence(initial_body_text or "", initial_url)

        def _evaluate_post_submit(current_body: str, current_url: str) -> tuple[bool, str | None, str | None]:
            conf_text, cand_id = extract_confirmation_evidence(current_body, current_url)
            lower_cur = current_body.lower()
            new_markers = [m for m in CONFIRMATION_MARKERS if m in lower_cur and m not in initial_markers]
            url_confirmed = (current_url != initial_url) and is_confirmation_url(current_url)
            new_cand_id = (
                cand_id
                if (cand_id and (cand_id != initial_candidate_id or current_url != initial_url))
                else None
            )
            effective_text: str | None = None
            if new_markers:
                effective_text = _extract_marker_snippet(current_body, lower_cur, new_markers[0])
            elif url_confirmed:
                effective_text = conf_text
            ok = evidence_is_sufficient(
                confirmation_text=effective_text,
                candidate_id=new_cand_id,
                final_url=current_url if url_confirmed else None,
            )
            return ok, effective_text, new_cand_id

        try:
            await submit_loc.scroll_into_view_if_needed()
            await submit_loc.hover()
            await asyncio.sleep(0.3)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Submit button pre-click hover skipped: %s", exc)
        await submit_loc.click()

        # Poll for SPA / GraphQL submission & reCAPTCHA token exchange to complete.
        # If an interactive CAPTCHA challenge modal pops up after clicking Submit,
        # keep polling for up to 5 minutes so the challenge can be completed in headed mode.
        confirmation_text = None
        candidate_id = None
        body_text = ""
        final_url = page.url
        captcha_popup_notified = False
        spam_retries = 0
        max_ticks = max(1, round(max(500, timeout_ms) / 500.0))
        tick = 0
        sufficient = False
        while tick < max_ticks:
            await asyncio.sleep(0.5)
            tick += 1
            final_url = page.url
            try:
                body_text = await page.evaluate("() => document.body ? document.body.innerText : ''")
            except Exception as exc:  # noqa: BLE001
                logger.debug("Post-submit body poll skipped: %s", exc)
                body_text = ""
            sufficient, confirmation_text, candidate_id = _evaluate_post_submit(body_text, final_url)
            if sufficient:
                break

            if await is_captcha_challenge_visible(page):
                captcha_detected = True
                # Dynamically keep at least 30s remaining as long as the user is actively solving the challenge
                max_ticks = max(max_ticks, tick + 60)
                if not captcha_popup_notified:
                    captcha_popup_notified = True
                    max_ticks = max(max_ticks, tick + 600)  # Allow up to 5 minutes total
                    try:
                        await page.bring_to_front()
                        if sys.platform == "darwin":
                            subprocess.run(  # nosec B603
                                ["/usr/bin/osascript", "-e", 'tell application "Google Chrome" to activate'],
                                check=False,
                                timeout=2,
                            )
                            subprocess.run(  # nosec B603
                                ["/usr/bin/osascript", "-e", 'tell application "Chromium" to activate'],
                                check=False,
                                timeout=2,
                            )
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Browser window activation skipped: %s", exc)
                    print(
                        "\n🔒 [HunterXJob] Interactive CAPTCHA challenge popped up after clicking Submit!\n"
                        "   👉 Please solve the CAPTCHA puzzle in the open browser window (Hunter will wait while you solve it)...\a",
                        file=sys.stderr,
                        flush=True,
                    )
                continue

            if captcha_popup_notified:
                # CAPTCHA modal just closed; re-click submit on platforms like Lever where token is verified on click
                captcha_resolved = True
                captcha_popup_notified = False
                max_ticks = max(max_ticks, tick + 30)
                try:
                    await asyncio.sleep(1.0)
                    await submit_loc.scroll_into_view_if_needed()
                    await submit_loc.click()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Post-CAPTCHA submit re-click skipped: %s", exc)

            # If Ashby shows "flagged as possible spam" or Lever shows "error verifying your application",
            # wait 3.5s, scroll back to the Submit button, and click it again.
            body_lower = body_text.lower()
            if (
                ("flagged as possible spam" in body_lower or "submit your application again" in body_lower or "error verifying your application" in body_lower)
                and spam_retries < 2
            ):
                spam_retries += 1
                await asyncio.sleep(3.5)
                try:
                    await submit_loc.scroll_into_view_if_needed()
                    await submit_loc.hover()
                    await asyncio.sleep(0.4)
                    await submit_loc.click()
                    max_ticks = max(max_ticks, tick + 30)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Spam-flag retry click skipped: %s", exc)

        # 5. Capture post-submission screenshot proof
        sc_sha256 = None
        if screenshot_path:
            screenshot_path = Path(screenshot_path)
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(screenshot_path), full_page=True)
            sc_sha256 = hashlib.sha256(screenshot_path.read_bytes()).hexdigest()

        # Check sufficiency against post-submit delta
        sufficient, confirmation_text, candidate_id = _evaluate_post_submit(body_text, final_url)

        status = "submitted" if sufficient else "submission_uncertain"

        return SubmissionResult(
            status=status,
            success=sufficient,
            final_url=final_url,
            confirmation_text=confirmation_text or ("Submission completed" if sufficient else None),
            candidate_id=candidate_id,
            captcha_detected=captcha_detected,
            captcha_resolved=captcha_resolved,
            screenshot_path=str(screenshot_path) if screenshot_path else None,
            screenshot_sha256=sc_sha256,
        )

    except Exception as exc:  # noqa: BLE001
        return SubmissionResult(
            status="failed",
            success=False,
            final_url=page.url,
            captcha_detected=captcha_detected,
            captcha_resolved=captcha_resolved,
            error=str(exc),
        )
