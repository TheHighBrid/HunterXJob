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
from app.evidence import (
    CONFIRMATION_MARKERS,
    evidence_is_sufficient,
    has_negative_confirmation_signal,
    is_confirmation_url,
)

logger = logging.getLogger(__name__)

_HARD_MAX_POLL_TICKS = 660  # 5.5 minutes ceiling at 0.5s per tick


def _activate_macos_browser_window() -> None:
    """Best-effort activation of an installed Chrome/Chromium window on macOS."""
    if sys.platform != "darwin":
        return
    for bundle, app_name in (
        (Path("/Applications/Google Chrome.app"), "Google Chrome"),
        (Path("/Applications/Chromium.app"), "Chromium"),
    ):
        try:
            if not bundle.exists():
                continue
            subprocess.run(  # noqa: S603  # nosec B603
                ["/usr/bin/osascript", "-e", f'tell application "{app_name}" to activate'],
                check=False,
                timeout=2,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("Browser window activation skipped for %s: %s", app_name, exc)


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


def _base_url_without_fragment(url: str | None) -> str:
    return (url or "").split("#", 1)[0]


async def _read_body_text(page: Any) -> str:
    try:
        return await page.evaluate("() => document.body ? document.body.innerText : ''") or ""
    except Exception as exc:  # noqa: BLE001
        logger.debug("Body snapshot skipped: %s", exc)
        return ""


async def _reclick_submit_if_visible(page: Any, submit_loc: Any) -> Any:
    """Re-click the final submit button, re-locating it if the DOM re-rendered."""
    target = submit_loc
    try:
        if not await target.is_visible():
            located = await locate_final_submit_button(page)
            if not located:
                return None
            target = located[0]
        await target.scroll_into_view_if_needed()
        await target.hover()
        await asyncio.sleep(0.3)
        await target.click()
        return target
    except Exception as exc:  # noqa: BLE001
        logger.debug("Submit retry click skipped: %s", exc)
        return None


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

    # 1. Live submission safety gate (fail closed before paid CAPTCHA solving or DOM mutation)
    if not allow_live_submit:
        return SubmissionResult(
            status="dry_run_prevented",
            success=False,
            final_url=current_url,
            error="Live submission is locked (allow_live_submit=False)",
        )

    # 2. Check CAPTCHA status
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
        initial_base_url = _base_url_without_fragment(initial_url)
        initial_body_text = await _read_body_text(page)
        initial_lower = initial_body_text.lower()
        initial_markers = {marker for marker in CONFIRMATION_MARKERS if marker in initial_lower}
        _, initial_candidate_id = extract_confirmation_evidence(initial_body_text, initial_url)

        def _evaluate_post_submit(current_body: str, current_url: str) -> tuple[bool, str | None, str | None]:
            conf_text, cand_id = extract_confirmation_evidence(current_body, current_url)
            lower_cur = current_body.lower()
            url_changed = _base_url_without_fragment(current_url) != initial_base_url
            url_confirmed = url_changed and is_confirmation_url(current_url)
            new_markers = [m for m in CONFIRMATION_MARKERS if m in lower_cur and m not in initial_markers]
            new_cand_id = (
                cand_id
                if (cand_id and (cand_id != initial_candidate_id or url_changed))
                else None
            )
            if has_negative_confirmation_signal(lower_cur) and not url_confirmed and not new_cand_id:
                return False, None, None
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
            body_text = await _read_body_text(page)
            sufficient, confirmation_text, candidate_id = _evaluate_post_submit(body_text, final_url)
            if sufficient:
                break

            if await is_captcha_challenge_visible(page):
                captcha_detected = True
                # Dynamically keep at least 30s remaining as long as the user is actively solving the challenge
                max_ticks = min(_HARD_MAX_POLL_TICKS, max(max_ticks, tick + 60))
                if not captcha_popup_notified:
                    captcha_popup_notified = True
                    max_ticks = min(_HARD_MAX_POLL_TICKS, max(max_ticks, tick + 600))  # Allow up to 5 minutes total
                    try:
                        await page.bring_to_front()
                        _activate_macos_browser_window()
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
                # CAPTCHA modal just closed; verify submission did not already complete before re-clicking
                captcha_resolved = True
                captcha_popup_notified = False
                max_ticks = min(_HARD_MAX_POLL_TICKS, max(max_ticks, tick + 30))
                await asyncio.sleep(1.0)
                final_url = page.url
                body_text = await _read_body_text(page)
                sufficient, confirmation_text, candidate_id = _evaluate_post_submit(body_text, final_url)
                if sufficient:
                    break
                retried = await _reclick_submit_if_visible(page, submit_loc)
                if retried is not None:
                    submit_loc = retried

            # If Ashby shows "flagged as possible spam" or Lever shows "error verifying your application",
            # wait 3.5s, re-check that confirmation hasn't arrived, and click Submit again.
            body_lower = body_text.lower()
            if (
                ("flagged as possible spam" in body_lower or "submit your application again" in body_lower or "error verifying your application" in body_lower)
                and spam_retries < 2
            ):
                spam_retries += 1
                await asyncio.sleep(3.5)
                final_url = page.url
                body_text = await _read_body_text(page)
                sufficient, confirmation_text, candidate_id = _evaluate_post_submit(body_text, final_url)
                if sufficient:
                    break
                retried = await _reclick_submit_if_visible(page, submit_loc)
                if retried is not None:
                    submit_loc = retried
                max_ticks = min(_HARD_MAX_POLL_TICKS, max(max_ticks, tick + 30))

        # Check sufficiency against post-submit delta before optional screenshot capture
        sufficient, confirmation_text, candidate_id = _evaluate_post_submit(body_text, final_url)

        # 5. Capture post-submission screenshot proof (never downgrade a completed submit on screenshot error)
        sc_sha256 = None
        saved_screenshot_path: str | None = None
        if screenshot_path:
            sc_target = Path(screenshot_path)
            try:
                if sc_target.is_symlink():
                    raise ValueError(f"Refusing symlink screenshot path: {sc_target}")
                sc_target.parent.mkdir(parents=True, exist_ok=True)
                await page.screenshot(path=str(sc_target), full_page=True)
                sc_sha256 = hashlib.sha256(sc_target.read_bytes()).hexdigest()
                saved_screenshot_path = str(sc_target)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Post-submit screenshot capture skipped: %s", exc)

        trace_sha256 = None
        saved_trace_path: str | None = None
        if trace_path:
            trace_file = Path(trace_path)
            if trace_file.is_file() and not trace_file.is_symlink():
                trace_sha256 = hashlib.sha256(trace_file.read_bytes()).hexdigest()
                saved_trace_path = str(trace_file)

        status = "submitted" if sufficient else "submission_uncertain"

        return SubmissionResult(
            status=status,
            success=sufficient,
            final_url=final_url,
            confirmation_text=confirmation_text or ("Submission completed" if sufficient else None),
            candidate_id=candidate_id,
            captcha_detected=captcha_detected,
            captcha_resolved=captcha_resolved,
            screenshot_path=saved_screenshot_path,
            screenshot_sha256=sc_sha256,
            trace_path=saved_trace_path,
            trace_sha256=trace_sha256,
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
