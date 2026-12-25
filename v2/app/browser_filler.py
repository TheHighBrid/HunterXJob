"""Interactive Playwright form filler for job applications.

Fills real application forms inside a Playwright browser session:
- Types text and textareas with standard DOM event dispatching.
- Normalizes and selects dropdown (<select>) options.
- Checks/unchecks checkboxes and toggles radio buttons.
- Attaches actual resume and cover letter files to file inputs.
- Verifies filled values by reading them back directly from the DOM.
- Captures full-page screenshots and Playwright execution traces.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sys
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.form_engine import phone_values_equivalent
from app.knowledge_book import enforce_length_constraints
from app.question_catalog import (
    OptionRecord,
    boolean_value,
    match_answers_to_options,
    normalize_text,
    score_option,
)

logger = logging.getLogger(__name__)

_BROWSER_CLOSED_MARKERS = (
    "target page, context or browser has been closed",
    "browser has been closed",
    "context has been closed",
    "page has been closed",
    "target closed",
    "connection closed",
    "browser disconnected",
    "websocket is closed",
)


def _is_browser_closed_error(exc: BaseException | str) -> bool:
    """Return True when a Playwright exception indicates a closed page, context, or browser."""
    if isinstance(exc, BaseException) and type(exc).__name__ == "TargetClosedError":
        return True
    msg = str(exc or "").lower()
    return any(marker in msg for marker in _BROWSER_CLOSED_MARKERS)


def _format_browser_disconnect_error(exc: BaseException, *, phase: str = "") -> str:
    """Format a fail-closed, secret-redacted browser disconnect error string."""
    from app.credential_store import redact_secrets

    prefix = f"browser_disconnected: {phase}: " if phase else "browser_disconnected: "
    return f"{prefix}{redact_secrets(str(exc))}"


def _classify_close_error(exc: BaseException | str) -> str:
    """Classify a browser close/disconnect as oom, timeout, explicit_close, or unknown.

    Used to diagnose why a page/context/browser closed on an 8 GB M1 runner so the
    autonomous loop can log OOM vs explicit close vs timeout instead of a generic
    browser_disconnected.
    """
    msg = str(exc or "").lower()
    oom_markers = (
        "out of memory",
        "oom",
        "memory limit",
        "memory exceeded",
        "allocation failed",
    )
    if any(marker in msg for marker in oom_markers):
        return "oom"
    timeout_markers = ("timeout", "timed out", "deadline exceeded", "navigation timeout")
    if any(marker in msg for marker in timeout_markers):
        return "timeout"
    close_markers = (
        "closed",
        "close",
        "target closed",
        "context has been closed",
        "page has been closed",
        "disconnected",
        "connection closed",
        "websocket is closed",
    )
    if any(marker in msg for marker in close_markers):
        return "explicit_close"
    return "unknown"


def _is_workday_application_url(url: str) -> bool:
    """Return True when ``url`` targets a Workday careers host."""
    try:
        from urllib.parse import urlsplit

        host = (urlsplit(url or "").hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return host.endswith("myworkdayjobs.com") or host.endswith("myworkday.com")


WORKDAY_APPLY_MANUALLY_SELECTORS = (
    '[data-automation-id="applyManually"]',
    'a:has-text("Apply Manually")',
    'button:has-text("Apply Manually")',
    'a:has-text("Postuler manuellement")',
)
# Workday renders a visible honeypot input named "website" with data-automation-id="beecatcher".
# Filling it flags the application as automated; always skip it.
WORKDAY_HONEYPOT_SELECTORS = (
    '[data-automation-id="beecatcher"]',
)
WORKDAY_START_APPLY_SELECTORS = (
    '[data-automation-id="adventureButton"]',
)


async def _is_honeypot_locator(locator: Any) -> bool:
    """Return True when ``locator`` points to a known bot-trap honeypot input."""
    from app.portal_submission import is_honeypot_field

    try:
        automation_id = (await locator.get_attribute("data-automation-id")) or ""
    except Exception:  # noqa: BLE001
        automation_id = ""
    try:
        name = (await locator.get_attribute("name")) or ""
    except Exception:  # noqa: BLE001
        name = ""
    return is_honeypot_field("workday", automation_id=automation_id, name=name)

# Workday renders the apply chooser asynchronously and may open the application
# in a new tab; allow both without hanging when the chooser is absent.
WORKDAY_CHOOSER_APPEAR_TIMEOUT_MS = 8000
WORKDAY_CHOOSER_SETTLE_TIMEOUT_MS = 4000
WORKDAY_FORM_READY_TIMEOUT_MS = 6000

WORKDAY_READY_SELECTORS = (
    'input[type="password"]:visible',
    'input[data-automation-id]:not([data-automation-id="beecatcher"]):visible',
    'select[data-automation-id]:visible',
    'textarea[data-automation-id]:visible',
    'input[type="file"]',
    'input[type="email"]:visible',
    'input[name*="first_name" i]:visible',
)

_VERIFICATION_TEXT_MARKERS = (
    "verify you are human",
    "verify you are a human",
    "checking your browser",
    "complete the security check",
    "just a moment...",
    "please complete the security check",
)


async def _first_visible_locator(page: Any, selectors: tuple[str, ...]) -> Any | None:
    """Return the first visible locator matching ``selectors`` across page frames."""
    scopes: list[Any] = [page]
    try:
        main_frame = page.main_frame
        scopes.extend(frame for frame in page.frames if frame != main_frame)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Workday frame enumeration skipped: %s", exc)
    for scope in scopes:
        for selector in selectors:
            try:
                locator = scope.locator(selector)
                count = await locator.count()
            except Exception as exc:  # noqa: BLE001
                if _is_browser_closed_error(exc):
                    raise
                logger.debug("Locator probe skipped for %s: %s", selector, exc)
                continue
            for index in range(count):
                candidate = locator.nth(index)
                try:
                    if await candidate.is_visible():
                        return candidate
                except Exception as exc:  # noqa: BLE001
                    if _is_browser_closed_error(exc):
                        raise
                    logger.debug("Visibility probe skipped: %s", exc)
                    continue
    return None


async def _wait_for_visible_locator(
    page: Any, selectors: tuple[str, ...], timeout_ms: int
) -> Any | None:
    attempts = max(1, int(max(timeout_ms, 0) / 150) + 1)
    for attempt in range(attempts):
        match = await _first_visible_locator(page, selectors)
        if match is not None:
            return match
        if attempt + 1 < attempts:
            await asyncio.sleep(0.15)
    return None


async def _advance_workday_chooser(page: Any, context: Any) -> tuple[Any, str | None]:
    """Click Workday's "Apply Manually" chooser and follow the resulting page.

    Returns ``(active_page, error)``. ``error`` is set when the chooser was
    found but the application form did not open, so callers fail closed rather
    than filling the chooser page itself.
    """
    appear_timeout_ms = WORKDAY_CHOOSER_APPEAR_TIMEOUT_MS
    settle_timeout_ms = WORKDAY_CHOOSER_SETTLE_TIMEOUT_MS
    # If we landed on the Workday job detail page (live CIBC trace), click Apply first to open the chooser.
    start_btn = await _first_visible_locator(page, WORKDAY_START_APPLY_SELECTORS)
    if start_btn is not None:
        try:
            await start_btn.click(timeout=max(1000, settle_timeout_ms))
        except Exception as exc:  # noqa: BLE001
            logger.debug("Workday start-apply button click skipped: %s", exc)
    target = await _wait_for_visible_locator(page, WORKDAY_APPLY_MANUALLY_SELECTORS, appear_timeout_ms)
    if target is None:
        return page, None
    before_url = page.url
    before_pages = list(context.pages)
    try:
        await target.click(timeout=max(1000, settle_timeout_ms))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Workday Apply Manually click did not complete: %s", exc)
        return page, "workday_apply_chooser_stuck: Apply Manually click did not complete"
    attempts = max(1, int(max(settle_timeout_ms, 0) / 150) + 1)
    active_page = page
    for attempt in range(attempts):
        new_pages = [candidate for candidate in context.pages if candidate not in before_pages]
        if new_pages:
            active_page = new_pages[-1]
            break
        if active_page.url and active_page.url != before_url:
            break
        if await _first_visible_locator(active_page, WORKDAY_APPLY_MANUALLY_SELECTORS) is None:
            break
        if attempt + 1 == attempts:
            return (
                active_page,
                "workday_apply_chooser_stuck: Apply Manually did not open the application form",
            )
        await asyncio.sleep(0.15)
    new_pages = [candidate for candidate in context.pages if candidate not in before_pages]
    if active_page is page and new_pages:
        active_page = new_pages[-1]
    for load_state in ("domcontentloaded", "networkidle"):
        try:
            await active_page.wait_for_load_state(load_state, timeout=max(1000, settle_timeout_ms))
        except Exception as exc:  # noqa: BLE001
            if _is_browser_closed_error(exc):
                raise
            logger.debug("Workday chooser %s wait finished: %s", load_state, exc)
    await _wait_for_workday_form_or_auth_ready(active_page, WORKDAY_FORM_READY_TIMEOUT_MS)
    return active_page, None


async def _wait_for_workday_form_or_auth_ready(page: Any, timeout_ms: int = WORKDAY_FORM_READY_TIMEOUT_MS) -> bool:
    """Wait briefly for a Workday React SPA to mount Step 1 controls or a sign-in wall.

    Returns ``True`` as soon as a form input, file input, or password wall appears
    in the page or any iframe; returns ``False`` on timeout without throwing.
    """
    match = await _wait_for_visible_locator(page, WORKDAY_READY_SELECTORS, timeout_ms)
    if match is not None:
        return True
    # Hidden file inputs (e.g. Workday dropzone) won't satisfy is_visible(); probe count too.
    try:
        file_loc = page.locator('input[type="file"]')
        if await file_loc.count() > 0:
            return True
    except Exception as exc:  # noqa: BLE001
        if _is_browser_closed_error(exc):
            raise
        logger.debug("Workday hidden file input ready check skipped: %s", exc)
    return False


async def _detect_verification_challenge(page: Any) -> str | None:
    """Block form filling when an unresolved anti-bot challenge replaces the form.

    Forms that merely embed a CAPTCHA widget beside real inputs are left for the
    submit gate; full-page challenge/security-check screens are failed closed here.
    """
    try:
        inputs = page.locator(
            'input:not([type="hidden"]):not([type="submit"]):not([type="button"])'
            ':not([data-automation-id="beecatcher"]):visible, '
            "select:visible, textarea:visible"
        )
        input_count = await inputs.count()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Verification probe could not count inputs: %s", exc)
        return None
    if input_count > 0:
        return None
    from app.captcha_bridge import detect_captcha_with_status

    challenge, ok = await detect_captcha_with_status(page)
    if ok and challenge.detected and not challenge.resolved:
        kind = challenge.captcha_type or "verification"
        return f"captcha_detected: unresolved {kind} challenge blocks the application form"
    try:
        body_text = ((await page.locator("body").inner_text(timeout=1500)) or "").lower()
    except Exception as exc:  # noqa: BLE001
        logger.debug("Verification probe could not read body text: %s", exc)
        return None
    if any(marker in body_text for marker in _VERIFICATION_TEXT_MARKERS):
        return "captcha_detected: unresolved anti-bot verification challenge blocks the application form"
    return None


def get_current_champion_harness(project: str = "hunterxjob") -> dict[str, Any]:
    """Dynamically fetch the active champion agent harness config in real time without restarting the daemon.

    Queries the database for the active champion of the specified project. If the database
    is unavailable or no champion exists, returns an empty configuration dict gracefully.
    """
    try:
        from app.db import SessionLocal
        from improvement_kernel.storage.db import get_current_champion

        with SessionLocal() as session:
            champion = get_current_champion(session, project=project)
            if champion and champion.harness_config:
                return dict(champion.harness_config)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed fetching active champion harness in real time: %s", exc)
    return {}


@dataclass
class FileAttachmentRecord:
    key: str
    path: str
    file_name: str
    bytes: int
    sha256: str


@dataclass
class FieldFillReport:
    key: str
    control_type: str
    selector_used: str
    attempted_value: Any
    read_back_value: Any
    matched: bool
    error: str | None = None
    question_label: str = ""
    required: bool = False
    answer_source: str = ""
    truth_guard_status: str = ""
    dom_verified: bool = False
    wizard_step: int = 1
    error_code: str | None = None


@dataclass
class FormFillResult:
    url: str
    success: bool
    fields_attempted: int
    fields_filled: int
    field_reports: dict[str, FieldFillReport] = field(default_factory=dict)
    unmatched_fields: list[str] = field(default_factory=list)
    files_attached: list[FileAttachmentRecord] = field(default_factory=list)
    screenshot_path: str | None = None
    screenshot_sha256: str | None = None
    trace_path: str | None = None
    trace_sha256: str | None = None
    submitted: bool = False
    final_url: str | None = None
    confirmation_text: str | None = None
    candidate_id: str | None = None
    post_submit_screenshot_path: str | None = None
    post_submit_screenshot_sha256: str | None = None
    wizard_steps_completed: int = 1
    error: str | None = None
    question_audits: list[dict[str, Any]] = field(default_factory=list)
    wizard_validation_errors: list[str] = field(default_factory=list)
    wizard_step_states: list[dict[str, Any]] = field(default_factory=list)


#: Public alias used by Track A audit consumers.
BrowserFillResult = FormFillResult


def _build_question_audits(
    field_reports: dict[str, FieldFillReport],
    *,
    labels: dict[str, str],
    job_id: str | None,
    platform: str | None,
    required_fields: Collection[str] | None,
    answer_sources: dict[str, str],
    truth_guard_statuses: dict[str, str],
) -> list[dict[str, Any]]:
    audits: list[dict[str, Any]] = []
    for key, report in field_reports.items():
        label = labels.get(key) or report.question_label or key.replace("_", " ").title()
        required = bool(
            report.required
            or (required_fields is not None and key in required_fields)
        )
        if report.matched and report.read_back_value is not None:
            answer_value = report.read_back_value
        else:
            answer_value = report.read_back_value if report.read_back_value is not None else report.attempted_value
        if report.matched:
            error_code = None
        else:
            error_code = report.error_code or (
                "field_not_matched" if report.selector_used else "field_not_found"
            )
        dom_verified = bool(report.dom_verified) if report.control_type == "file" else bool(report.matched)
        audits.append(
            {
                "job_id": job_id or "",
                "platform": platform or "",
                "field_key": key,
                "question_label": label,
                "control_type": report.control_type,
                "required": required,
                "answer_value": answer_value,
                "answer_source": report.answer_source or answer_sources.get(key, "unknown"),
                "truth_guard_status": report.truth_guard_status
                or truth_guard_statuses.get(key, "not_evaluated"),
                "dom_verified": dom_verified,
                "wizard_step": report.wizard_step,
                "error_code": error_code,
            }
        )
    return audits


_WORKDAY_AUTOMATION_ALIASES: dict[str, tuple[str, ...]] = {
    "first_name": ("legalNameSection_firstName", "firstName"),
    "last_name": ("legalNameSection_lastName", "lastName"),
    "email": ("email", "emailAddress", "primaryEmail", "contactInfoSection_email"),
    "phone": ("phone-number", "phoneNumber"),
    "address_line1": ("addressSection_addressLine1", "addressLine1"),
    "city": ("addressSection_city", "city"),
    "postal_code": ("addressSection_postalCode", "postalCode"),
    "country": ("addressSection_countryRegion", "country"),
    "authorized_to_work": ("workAuth_authorized", "authorizedToWork"),
    "require_sponsorship": ("workAuth_sponsorship", "requireSponsorship"),
    "terms_agreement": ("agreementCheckbox", "termsAgreement"),
    "terms_consent": ("agreementCheckbox", "privacyPolicy"),
}


def _file_record(path: Path, key: str) -> FileAttachmentRecord:
    if path.is_symlink():
        raise ValueError(f"Refusing symlink attachment: {path}")
    data = path.read_bytes()
    return FileAttachmentRecord(
        key=key,
        path=str(path),
        file_name=path.name,
        bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )


async def _find_input_for_key(
    page: Any,
    key: str,
    label_hint: str = "",
    value_hint: Any = None,
    harness: dict[str, Any] | None = None,
) -> tuple[Any, str]:
    """Find a form control locator across top-level page and all embedded iframes."""
    if harness is None:
        harness = get_current_champion_harness("hunterxjob")

    frames = [page]
    if hasattr(page, "frames"):
        for f in page.frames:
            if f not in frames:
                frames.append(f)

    for target in frames:
        loc, sel = await _find_input_in_target(target, key, label_hint=label_hint, value_hint=value_hint, harness=harness)
        if loc is not None:
            return loc, sel
    return None, ""


async def _match_choice_in_elements(elements: Any, value_hint: Any) -> tuple[Any, str] | None:
    """Return the matching radio/checkbox element and its type from a locator collection."""
    str_hint = str(value_hint).strip().lower()
    el_count = await elements.count()
    for idx in range(el_count):
        r = elements.nth(idx)
        label_text = await r.evaluate(
            """el => {
                if (el.labels && el.labels[0]) return el.labels[0].innerText || '';
                const parent = el.closest('label') || el.parentElement;
                return parent ? parent.innerText || '' : '';
            }"""
        )
        label_low = label_text.strip().lower()
        val_attr = (await r.get_attribute("value") or "").strip().lower()
        if (
            (label_low and (str_hint in label_low or label_low in str_hint))
            or val_attr == str_hint
            or (str_hint in ("yes", "true", "1") and val_attr == "yes")
            or (str_hint in ("no", "false", "0") and val_attr == "no")
        ):
            opt_type = (await r.get_attribute("type")) or "choice"
            return r, opt_type
    return None


async def _find_input_in_target(
    page: Any,
    key: str,
    label_hint: str = "",
    value_hint: Any = None,
    harness: dict[str, Any] | None = None,
) -> tuple[Any, str]:
    """Find a form control locator within a specific page or frame target."""
    if harness is None:
        harness = get_current_champion_harness("hunterxjob")

    key_parts = key.split("_")
    key_camel = key_parts[0] + "".join(p.capitalize() for p in key_parts[1:]) if len(key_parts) > 1 else key

    # 0. Active Champion Promoted Selector Overrides (Hot-Reloaded in Real Time)
    if harness and "selectors" in harness:
        selectors_map = harness.get("selectors", {})
        promoted_selectors: list[str] = []

        # Check direct key, lower-case, camelCase, and normalized aliases
        for k in (key, key.lower(), key_camel, key.replace("-", "_")):
            if k in selectors_map and isinstance(selectors_map[k], list):
                for s in selectors_map[k]:
                    if s not in promoted_selectors:
                        promoted_selectors.append(s)

        # Check global selector overrides
        global_sels = selectors_map.get("global", {})
        if isinstance(global_sels, dict):
            for k in (key, key.lower(), key_camel, key.replace("-", "_")):
                if k in global_sels and isinstance(global_sels[k], list):
                    for s in global_sels[k]:
                        if s not in promoted_selectors:
                            promoted_selectors.append(s)

        # Check location overrides from active champion
        if "location" in key.lower() or "location" in (label_hint or "").lower():
            for loc_k in ("location", "candidate_location", "job_location"):
                if loc_k in selectors_map and isinstance(selectors_map[loc_k], list):
                    for s in selectors_map[loc_k]:
                        if s not in promoted_selectors:
                            promoted_selectors.append(s)

        for sel in promoted_selectors:
            try:
                loc = page.locator(sel)
                if await loc.count() > 0 and await loc.first.is_visible():
                    return loc.first, f"champion:{sel}"
            except Exception as exc:  # noqa: BLE001
                logger.debug("Champion selector probe failed (%s): %s", sel, exc)
                continue

    # Location specialized locator (Ashby _systemfield_location, Greenhouse, Workable)
    if "location" in key.lower() or "location" in (label_hint or "").lower():
        loc_candidates = page.locator(
            "input[id*='_systemfield_location'], input[name*='_systemfield_location'], "
            "[data-field-path*='location'] input, [data-qa*='location'] input, "
            "div[class*='location'] input, "
            "input[placeholder*='Location' i], input[aria-label*='Location' i], "
            "input[name*='location' i], input[id*='location' i]"
        )
        try:
            if await loc_candidates.count() > 0 and await loc_candidates.first.is_visible():
                return loc_candidates.first, "specialized:location_input"
        except Exception as exc:  # noqa: BLE001
            logger.debug("Specialized location probe skipped: %s", exc)

    # Phone country specialized locator (Greenhouse #country React-Select / select)
    if key.lower() in ("phone_country", "country_code"):
        country_candidates = page.locator(
            "input#country, select#country, input[name='country'], select[name='country'], "
            "input[aria-labelledby='country-label'], input[aria-label*='Country' i], select[aria-label*='Country' i]"
        )
        try:
            if await country_candidates.count() > 0 and await country_candidates.first.is_visible():
                return country_candidates.first, "specialized:phone_country"
        except Exception as exc:  # noqa: BLE001
            logger.debug("Phone country probe skipped: %s", exc)

    # 0a. Check for button option toggles (e.g. Ashby yes/no buttons)
    if value_hint is not None:
        v_str = str(value_hint).strip().lower()
        btn_loc = page.locator(f'[data-field-path*="{key}"] button[data-option="{v_str}" i], [id*="{key}"] button[data-option="{v_str}" i]')
        try:
            if await btn_loc.count() > 0 and await btn_loc.first.is_visible():
                return btn_loc.first, f'button[data-option="{v_str}"]'
        except Exception as exc:  # noqa: BLE001
            logger.debug("Button option probe skipped for %s: %s", key, exc)

    # 0b. Check for data-field-path container (Ashby standard container)
    for k in (key, key_camel):
        container = page.locator(f'[data-field-path="{k}" i], [data-field-path*="{k}" i]')
        try:
            if await container.count() > 0:
                if value_hint is not None:
                    v_str = str(value_hint).strip().lower()
                    b_opt = container.locator(f'button[data-option="{v_str}" i]')
                    if await b_opt.count() > 0 and await b_opt.first.is_visible():
                        return b_opt.first, f'[data-field-path="{k}"] button[data-option="{v_str}"]'
                    # Also check container buttons with matching inner text
                    btns = container.locator('button')
                    for b_idx in range(await btns.count()):
                        btn_el = btns.nth(b_idx)
                        b_text = (await btn_el.inner_text()).strip().lower()
                        if (
                            b_text == v_str
                            or (v_str in ("yes", "true", "1") and b_text == "yes")
                            or (v_str in ("no", "false", "0") and b_text == "no")
                        ) and await btn_el.is_visible():
                            return btn_el, f'[data-field-path="{k}"] button:{b_text}'
                    # Check radio or checkbox buttons inside container matching value_hint
                    c_options = container.locator('input[type="radio"], input[type="checkbox"]')
                    matched_choice = await _match_choice_in_elements(c_options, value_hint)
                    if matched_choice is not None:
                        r, opt_type = matched_choice
                        return r, f'[data-field-path="{k}"] {opt_type}:{v_str[:30]}'
                inputs = container.locator('input:not([type="hidden"]), select, textarea')
                if await inputs.count() > 0 and await inputs.first.is_visible():
                    return inputs.first, f'[data-field-path="{k}"] input'
                any_input = container.locator('input, select, textarea')
                if await any_input.count() > 0:
                    return any_input.first, f'[data-field-path="{k}"] backing-input'
        except Exception as exc:  # noqa: BLE001
            logger.debug("Container probe skipped for %s: %s", k, exc)

    # 0c. Check for radio or checkbox group matching key (e.g. Lever cards[...][field0], Ashby compound {option_id}_{field_id}, or Greenhouse question_123[] checkboxes)
    for k in (key, key_camel):
        for sel in (
            f'input[type="radio"][name="{k}"]',
            f'input[type="radio"][name*="{k}"]',
            f'input[type="radio"][id*="{k}"]',
            f'input[type="checkbox"][name="{k}"]',
            f'input[type="checkbox"][name*="{k}"]',
            f'input[type="checkbox"][id*="{k}"]',
        ):
            try:
                elements = page.locator(sel)
                el_count = await elements.count()
                if el_count > 0:
                    if value_hint is not None:
                        matched_choice = await _match_choice_in_elements(elements, value_hint)
                        if matched_choice is not None:
                            r, opt_type = matched_choice
                            return r, f'{opt_type}:{k}={value_hint}'
                    return elements.first, f'choice:{k}'
            except Exception as exc:  # noqa: BLE001
                logger.debug("Choice group probe skipped (%s): %s", sel, exc)

    # 1. Exact ID (snake_case and camelCase) using safe [id="..."] selector to support IDs starting with digits/UUIDs
    for k in (key, key_camel):
        loc = page.locator(f'[id="{k}"]')
        try:
            if await loc.count() > 0 and await loc.first.is_visible():
                tag = await loc.first.evaluate("el => el.tagName.toLowerCase()")
                if tag not in ("input", "select", "textarea", "button"):
                    child_input = loc.first.locator('input:not([type="hidden"]), select, textarea, button')
                    if await child_input.count() > 0:
                        return child_input.first, f'[id="{k}"] {tag}->input'
                return loc.first, f'[id="{k}"]'
        except Exception as exc:  # noqa: BLE001
            logger.debug("Exact id probe skipped (%s): %s", k, exc)

    for part in key_parts:
        if len(part) >= 4:
            loc = page.locator(f'[id="{part}"]')
            try:
                if await loc.count() > 0 and await loc.first.is_visible():
                    tag = await loc.first.evaluate("el => el.tagName.toLowerCase()")
                    if tag not in ("input", "select", "textarea", "button"):
                        child_input = loc.first.locator('input:not([type="hidden"]), select, textarea, button')
                        if await child_input.count() > 0:
                            return child_input.first, f'[id="{part}"] {tag}->input'
                    return loc.first, f'[id="{part}"]'
            except Exception as exc:  # noqa: BLE001
                logger.debug("Partial id probe skipped (%s): %s", part, exc)

    # 2. Exact Name (snake_case and camelCase)
    for k in (key, key_camel):
        loc = page.locator(f'[name="{k}"]')
        try:
            if await loc.count() > 0 and await loc.first.is_visible():
                return loc.first, f'[name="{k}"]'
        except Exception as exc:  # noqa: BLE001
            logger.debug("Exact name probe skipped (%s): %s", k, exc)

    # 3. data-automation-id (Workday), data-qa, data-testid, data-ui (Workable)
    automation_candidates: list[str] = [key, key_camel]
    for alias in _WORKDAY_AUTOMATION_ALIASES.get(key.lower(), ()):
        if alias not in automation_candidates:
            automation_candidates.append(alias)
    for k in automation_candidates:
        for attr in ("data-automation-id", "data-qa", "data-testid", "data-ui"):
            loc = page.locator(f'[{attr}*="{k}" i]')
            try:
                count = min(await loc.count(), 5)
                for idx in range(count):
                    candidate = loc.nth(idx)
                    if not await candidate.is_visible():
                        continue
                    tag = await candidate.evaluate("el => el.tagName.toLowerCase()")
                    if tag in ("input", "select", "textarea", "button"):
                        return candidate, f'[{attr}*="{k}"]'
                    if value_hint is not None:
                        c_options = candidate.locator('input[type="radio"], input[type="checkbox"]')
                        matched_choice = await _match_choice_in_elements(c_options, value_hint)
                        if matched_choice is not None:
                            r, opt_type = matched_choice
                            return r, f'[{attr}*="{k}"] {tag}->{opt_type}'
                    child_input = candidate.locator('input:not([type="hidden"]), select, textarea, button')
                    if await child_input.count() > 0 and await child_input.first.is_visible():
                        return child_input.first, f'[{attr}*="{k}"] {tag}->input'
            except Exception as exc:  # noqa: BLE001
                logger.debug("Automation attr probe skipped (%s=%s): %s", attr, k, exc)

    # 4. Partial Name or ID (e.g. key in cards[...][field0] or Ashby compound UUIDs)
    for k in (key, key_camel):
        loc = page.locator(f'input[name*="{k}" i], select[name*="{k}" i], textarea[name*="{k}" i], [id*="{k}" i]')
        try:
            if await loc.count() > 0 and await loc.first.is_visible():
                return loc.first, f'name/id*="{k}"'
        except Exception as exc:  # noqa: BLE001
            logger.debug("Partial name/id probe skipped (%s): %s", k, exc)

    # 5. Label text matching
    search_text = label_hint or key.replace("_", " ")
    try:
        by_label = page.get_by_label(search_text, exact=False)
        if await by_label.count() > 0 and await by_label.first.is_visible():
            return by_label.first, f"label:{search_text}"
    except Exception as exc:  # noqa: BLE001
        logger.debug("Label probe skipped (%s): %s", search_text, exc)

    # 6. Placeholder matching
    try:
        by_placeholder = page.get_by_placeholder(search_text, exact=False)
        if await by_placeholder.count() > 0 and await by_placeholder.first.is_visible():
            return by_placeholder.first, f"placeholder:{search_text}"
    except Exception as exc:  # noqa: BLE001
        logger.debug("Placeholder probe skipped (%s): %s", search_text, exc)

    # 7. Check if there's any element whose aria-label matches
    loc = page.locator(f'[aria-label*="{search_text}" i]')
    if await loc.count() > 0 and await loc.first.is_visible():
        return loc.first, f'aria-label*="{search_text}"'

    return None, ""


async def _find_file_input(page: Any, key: str, harness: dict[str, Any] | None = None) -> tuple[Any, str]:
    """Find the file input for resume or cover letter across page and embedded iframes."""
    if harness is None:
        harness = get_current_champion_harness("hunterxjob")

    frames = [page]
    if hasattr(page, "frames"):
        for f in page.frames:
            if f not in frames:
                frames.append(f)

    for target in frames:
        loc, sel = await _find_file_input_in_target(target, key, harness=harness)
        if loc is not None:
            return loc, sel
    return None, ""


async def _first_file_input_not_in_hidden_section(locator: Any) -> Any | None:
    """Return the first file input not nested inside a hidden wizard panel/container."""
    try:
        count = min(await locator.count(), 8)
    except Exception as exc:  # noqa: BLE001
        logger.debug("File input count probe skipped: %s", exc)
        return None
    for idx in range(count):
        candidate = locator.nth(idx) if hasattr(locator, "nth") else locator
        try:
            hidden_ancestor = await candidate.evaluate(
                """el => {
                  let node = el ? el.parentElement : null;
                  while (node && node.nodeType === 1) {
                    if (node.hidden) return true;
                    const style = window.getComputedStyle(node);
                    if (style.display === 'none' || style.visibility === 'hidden') return true;
                    node = node.parentElement;
                  }
                  return false;
                }"""
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("File input visibility ancestor probe skipped: %s", exc)
            hidden_ancestor = False
        if not hidden_ancestor:
            return candidate
    return None


async def _find_file_input_in_target(page: Any, key: str, harness: dict[str, Any] | None = None) -> tuple[Any, str]:
    """Find the file input for resume or cover letter in a specific target using champion selectors first."""
    if harness is None:
        harness = get_current_champion_harness("hunterxjob")

    # 0. Active Champion Promoted File Selectors (Hot-Reloaded in Real Time)
    if harness and "selectors" in harness:
        file_sels: list[str] = []
        sels_map = harness.get("selectors", {})
        if key in sels_map and isinstance(sels_map[key], list):
            file_sels.extend(sels_map[key])
        global_sels = sels_map.get("global", {})
        if isinstance(global_sels, dict) and key in global_sels and isinstance(global_sels[key], list):
            file_sels.extend(global_sels[key])
        if "resume" in key.lower() or "cv" in key.lower():
            if "resume" in sels_map and isinstance(sels_map["resume"], list):
                for s in sels_map["resume"]:
                    if s not in file_sels:
                        file_sels.append(s)
            if isinstance(global_sels, dict) and "resume" in global_sels and isinstance(global_sels["resume"], list):
                for s in global_sels["resume"]:
                    if s not in file_sels:
                        file_sels.append(s)

        for sel in file_sels:
            try:
                loc = page.locator(sel)
                candidate = await _first_file_input_not_in_hidden_section(loc)
                if candidate is not None:
                    return candidate, f"champion:{sel}"
            except Exception as exc:  # noqa: BLE001
                logger.debug("Champion file selector probe skipped (%s): %s", sel, exc)

    # Try direct id / name / data-qa / data-ui
    loc = page.locator(
        f'input[type="file"][id="{key}"], input[type="file"][name="{key}"], input[type="file"][data-qa*="{key}"], input[type="file"][data-ui*="{key}"]'
    )
    try:
        candidate = await _first_file_input_not_in_hidden_section(loc)
        if candidate is not None:
            return candidate, f'input[type="file"][name/id="{key}"]'
    except Exception as exc:  # noqa: BLE001
        logger.debug("Direct file input probe skipped (%s): %s", key, exc)

    # Look for file inputs matching key or keywords
    is_resume_key = "resume" in key.lower() or "cv" in key.lower()
    keywords = ["resume", "cv"] if is_resume_key else ["cover", "letter"]
    for kw in keywords:
        loc = page.locator(
            f'input[type="file"][id*="{kw}" i], '
            f'input[type="file"][name*="{kw}" i], '
            f'input[type="file"][data-automation-id*="{kw}" i], '
            f'input[type="file"][data-qa*="{kw}" i], '
            f'input[type="file"][data-ui*="{kw}" i], '
            f'[data-field-path*="{kw}" i] input[type="file"]'
        )
        candidate = await _first_file_input_not_in_hidden_section(loc)
        if candidate is not None:
            return candidate, f'input[type="file"][keyword="{kw}"]'

    if is_resume_key:
        wd_file = page.locator('input[type="file"][data-automation-id*="file-upload" i]')
        candidate = await _first_file_input_not_in_hidden_section(wd_file)
        if candidate is not None:
            return candidate, 'input[type="file"][data-automation-id*="file-upload"]'

    # Fallback to first available file input if only one exists (resume/cv only —
    # never attach a cover_letter onto a lone resume file input).
    if is_resume_key:
        all_file_inputs = page.locator('input[type="file"]')
        if await all_file_inputs.count() == 1:
            candidate = await _first_file_input_not_in_hidden_section(all_file_inputs)
            if candidate is not None:
                return candidate, "input[type=\"file\"]:only-one"

    return None, ""


async def _read_back_file_input(locator: Any, expected_name: str) -> tuple[str, bool]:
    """Read attached filenames from a file input and verify the expected file is present."""
    try:
        names = await locator.evaluate(
            "el => el && el.files ? Array.from(el.files).map(f => f.name) : []"
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("File input DOM read-back failed: %s", exc)
        return "", False
    if isinstance(names, str):
        names = [names]
    if not isinstance(names, list):
        names = []
    clean_names = [str(name) for name in names if isinstance(name, str) and name]
    actual = clean_names[0] if clean_names else ""
    return actual, expected_name in clean_names


async def _read_back_value(locator: Any, tag: str, control_type: str) -> Any:
    """Read back the current value of a form control from the DOM."""
    try:
        if tag == "button":
            pressed = await locator.get_attribute("aria-pressed")
            if pressed == "true":
                return True
            return (await locator.inner_text()).strip()
        if tag == "select":
            return await locator.evaluate(
                "el => el.selectedIndex >= 0 ? el.options[el.selectedIndex].text.trim() : el.value"
            )
        if control_type in ("checkbox", "radio"):
            return await locator.is_checked()
        if control_type == "file":
            return await locator.evaluate("el => el.files && el.files[0] ? el.files[0].name : ''")
        val = await locator.input_value()
        if val:
            return val
        # Check custom React/Tailwind/Ashby combobox wrapper for selected label
        custom_val = await locator.evaluate(
            """(el) => {
              const root = el.closest(
                '[data-field-path],[data-field],.field-wrapper,.select__container,.select-container,' +
                '[class*="select__control"],[class*="select-container"],' +
                '[class*="field-wrapper"],[class*="application-field"],' +
                '[class*="fieldEntry"],[class*="field-entry"],[class*="location"]'
              ) || (el.parentElement && el.parentElement.parentElement) || el.parentElement;
              if (!root) return '';
              const singleVal = root.querySelector('[class*="single-value"],[aria-selected="true"],.selected-option,[class*="autocomplete-value"],[class*="value"],[class*="chip"],[class*="pill"]');
              if (singleVal && singleVal.innerText) return singleVal.innerText.trim();
              const hidden = root.querySelector('input[type="hidden"]');
              if (hidden && hidden.value) return hidden.value.trim();
              const textNodes = Array.from(root.childNodes)
                .filter(n => n.nodeType === 3 && n.textContent.trim().length > 0)
                .map(n => n.textContent.trim());
              if (textNodes.length) return textNodes.join(' ');
              return root.innerText ? root.innerText.trim() : '';
            }"""
        )
        return custom_val or val
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed reading back value: %s", exc)
        return ""


async def _fill_input_by_heuristics(
    page: Any,
    key: str,
    value: Any,
    label: str = "",
    harness: dict[str, Any] | None = None,
) -> FieldFillReport:
    """Locate and fill a single form input using active champion selector overrides and heuristics.

    Dynamically loads the promoted champion harness config in real time without restarting
    the daemon, executes champion-promoted selector overrides first, and falls back to
    robust heuristics.
    """
    if harness is None:
        harness = get_current_champion_harness("hunterxjob")

    # Dynamic answer policy fallback if value is empty/None
    if (value is None or value == "") and harness and "answer_policies" in harness:
        policies = harness.get("answer_policies", {})
        norm_key = key.lower().replace("-", "_")
        for p_k, p_v in policies.items():
            if p_k == norm_key or p_k in norm_key:
                value = p_v
                break

    locator, selector_used = await _find_input_for_key(page, key, label_hint=label, value_hint=value, harness=harness)
    if not locator:
        return FieldFillReport(
            key=key,
            control_type="unknown",
            selector_used="",
            attempted_value=value,
            read_back_value=None,
            matched=False,
            error=f"Could not locate element for '{key}'",
        )
    if await _is_honeypot_locator(locator):
        logger.warning("Skipping Workday honeypot field for key='%s' (%s)", key, selector_used)
        return FieldFillReport(
            key=key,
            control_type="honeypot",
            selector_used=selector_used,
            attempted_value=None,
            read_back_value=None,
            matched=False,
            error="honeypot_field_skipped",
        )

    tag = await locator.evaluate("el => el.tagName.toLowerCase()")
    control_type = await locator.evaluate("el => (el.getAttribute('type') || '').toLowerCase()")
    val_str = ", ".join(str(x) for x in value) if isinstance(value, (list, tuple, set)) else str(value)

    try:
        if control_type == "file":
            return FieldFillReport(
                key=key,
                control_type="file",
                selector_used=selector_used,
                attempted_value=val_str,
                read_back_value=None,
                matched=False,
                error="File inputs must be attached via files parameter",
            )
        if tag == "button":
            await locator.click()
            await locator.dispatch_event("change")

        elif tag == "select":
            str_val = str(value).strip()
            options_info = await locator.evaluate(
                "el => Array.from(el.options).map((o, idx) => ({index: idx, value: o.value, text: o.text.trim()}))"
            )
            op_records = [
                OptionRecord(key=str(o["index"]), label=o["text"], value=o["value"])
                for o in options_info
            ]
            match_res = match_answers_to_options([str_val], op_records, allow_multiple=False)
            if match_res.matched:
                matched_idx = int(match_res.matched[0].key)
                selected_val = options_info[matched_idx]["value"]
                await locator.select_option(value=selected_val)
            else:
                # Fallback to direct string / substring comparisons
                matched_opt = next((o for o in options_info if o["text"].lower() == str_val.lower()), None)
                if not matched_opt:
                    matched_opt = next((o for o in options_info if o["value"].lower() == str_val.lower()), None)
                if not matched_opt:
                    matched_opt = next((o for o in options_info if str_val.lower() in o["text"].lower() or o["text"].lower() in str_val.lower()), None)
                if not matched_opt:
                    matched_opt = next((o for o in options_info if str_val.lower() in o["value"].lower()), None)

                if matched_opt:
                    await locator.select_option(value=matched_opt["value"])
                else:
                    raise ValueError(f"No option matching '{str_val}' in {[o['text'] for o in options_info]}")
            await locator.dispatch_event("change")

        elif control_type == "checkbox":
            is_choice_option = (
                selector_used.startswith("checkbox:")
                or selector_used.startswith("choice:")
                or "button[data-option=" in selector_used
            )
            if is_choice_option:
                bool_val = True
            else:
                bool_val = boolean_value(value) if boolean_value(value) is not None else (
                    value is not False and str(value).strip().lower() not in ("no", "false", "0", "")
                )
            try:
                await locator.scroll_into_view_if_needed()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Checkbox scroll skipped: %s", exc)
            clicked_label = await locator.evaluate("""(el, targetChecked) => {
                if (el.checked !== targetChecked) {
                    if (el.labels && el.labels[0]) {
                        el.labels[0].click();
                        return true;
                    }
                    const parentLabel = el.closest('label');
                    if (parentLabel) {
                        parentLabel.click();
                        return true;
                    }
                }
                return false;
            }""", bool_val)
            if not clicked_label:
                try:
                    await locator.set_checked(bool_val)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("set_checked fallback to DOM property (%s): %s", key, exc)
                    await locator.evaluate("""(el, checked) => {
                        el.checked = checked;
                        el.dispatchEvent(new Event('input', {bubbles: true}));
                        el.dispatchEvent(new Event('change', {bubbles: true}));
                    }""", bool_val)
            await locator.dispatch_event("change")

        elif control_type == "radio":
            try:
                await locator.scroll_into_view_if_needed()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Radio scroll skipped: %s", exc)
            clicked_label = await locator.evaluate("""el => {
                if (el.labels && el.labels[0]) {
                    el.labels[0].click();
                    return true;
                }
                const parentLabel = el.closest('label');
                if (parentLabel) {
                    parentLabel.click();
                    return true;
                }
                return false;
            }""")
            if not clicked_label:
                await locator.check(force=True)
            await locator.dispatch_event("change")

        else:
            # Text, textarea, email, tel, number, etc. with min/max character limits
            dom_constraints = await locator.evaluate("""el => {
                let minLen = el.getAttribute('minlength') ? parseInt(el.getAttribute('minlength'), 10) : 0;
                let maxLen = el.getAttribute('maxlength') ? parseInt(el.getAttribute('maxlength'), 10) : null;
                return {minLen, maxLen};
            }""")
            min_l = dom_constraints.get("minLen") or 0
            max_l = dom_constraints.get("maxLen")

            if label:
                min_m = re.search(r"min(?:imum)?\s*(?:of\s*)?(\d+)\s*(?:chars?|characters?)", label, re.IGNORECASE)
                if min_m:
                    min_l = max(min_l, int(min_m.group(1)))
                max_m = re.search(r"max(?:imum)?\s*(?:of\s*)?(\d+)\s*(?:chars?|characters?)", label, re.IGNORECASE)
                if max_m:
                    max_l = int(max_m.group(1)) if not max_l else min(max_l, int(max_m.group(1)))

            val_str = ", ".join(str(x) for x in value) if isinstance(value, (list, tuple, set)) else str(value)
            if min_l > 0 or max_l is not None:
                val_str = enforce_length_constraints(val_str, min_length=min_l, max_length=max_l)

            is_combobox = False
            try:
                is_combobox = await locator.evaluate(
                    "el => el.getAttribute('role') === 'combobox' || (el.className && (el.className.includes('autocomplete') || el.className.includes('select__input'))) || !!el.closest('[data-field-path*=\"location\"], .select-shell, .select__container, [class*=\"select__control\"]')"
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("Combobox detection skipped: %s", exc)

            if is_combobox:
                try:
                    await locator.scroll_into_view_if_needed()
                    await locator.click()
                    await asyncio.sleep(0.2)
                    await locator.press_sequentially(val_str, delay=30)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Combobox sequential input fallback to fill (%s): %s", key, exc)
                    await locator.fill(val_str)
            else:
                await locator.fill(val_str)

            await locator.dispatch_event("input")
            await locator.dispatch_event("change")

            selected_combobox_text: str | None = None
            if is_combobox:
                try:
                    # 1. Target scoped listbox via aria-controls / aria-owns if available
                    controls_id = None
                    try:
                        controls_id = await locator.get_attribute("aria-controls") or await locator.get_attribute("aria-owns")
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("aria-controls lookup skipped: %s", exc)

                    opt_loc = None
                    if controls_id:
                        try:
                            # Use CSS attribute selector to safely handle brackets/colons in ID without DOMException
                            listbox_loc = page.locator(f'[id="{controls_id}"]')
                            if await listbox_loc.count() > 0:
                                opt_loc = listbox_loc.locator('[role="option"]:visible')
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("Scoped listbox probe skipped (%s): %s", controls_id, exc)
                            opt_loc = None

                    if opt_loc is None or await opt_loc.count() == 0:
                        opt_loc = page.locator('[role="option"]:visible, .ashby-application-form-autocomplete-option:visible, [class*="autocomplete-option"]:visible, [class*="select__option"]:visible, ul[role="listbox"] li:visible')

                    is_loc = any(t in key.lower() or t in label.lower() for t in ("location", "city", "address", "reside"))

                    # Bounded async polling for options to appear (up to 2.0s)
                    opt_count = await opt_loc.count()
                    if opt_count == 0:
                        for _ in range(8):
                            await asyncio.sleep(0.25)
                            opt_count = await opt_loc.count()
                            if opt_count > 0:
                                break

                    # If location autocomplete returned 0 options for full "City, Province, Country", retry with city prefix ("Ottawa")
                    if opt_count == 0 and is_loc and "," in val_str:
                        city_prefix = val_str.split(",")[0].strip()
                        if city_prefix:
                            try:
                                await locator.fill("")
                                await asyncio.sleep(0.1)
                                await locator.press_sequentially(city_prefix, delay=35)
                                for _ in range(8):
                                    await asyncio.sleep(0.25)
                                    opt_count = await opt_loc.count()
                                    if opt_count > 0:
                                        break
                            except Exception as exc:  # noqa: BLE001
                                logger.debug("City prefix autocomplete retry skipped: %s", exc)

                    clicked_option = False
                    if opt_count > 0:
                        best_match = None
                        best_match_text = ""
                        best_score = -999.0
                        str_low = val_str.lower().strip()

                        for o_idx in range(opt_count):
                            item = opt_loc.nth(o_idx)
                            raw_text = (await item.inner_text()).strip()
                            text = raw_text.lower()
                            if is_loc:
                                # Strict country-aware scoring: reject US matches for Canadian candidate
                                score = 0.0
                                if any(us in text for us in ("california", "united states", "usa", ", ca", " ca,", " ca ", "us ", ", us", "texas", "new york")):
                                    score -= 1000.0
                                if "nottawa" in text:
                                    score -= 2000.0
                                if bool(re.search(r"\bottawa\b", text)):
                                    score += 500.0
                                if text.startswith("ottawa"):
                                    score += 500.0
                                if "ontario" in text or " on," in text or ", on" in text:
                                    score += 250.0
                                if "canada" in text:
                                    score += 300.0
                                if text in ("ottawa, ontario, canada", "ottawa, on, canada"):
                                    score += 1500.0
                                if str_low in text:
                                    score += 100.0
                            else:
                                score = 0.0
                                if text == str_low:
                                    score += 1000.0
                                elif str_low in text:
                                    score += 500.0
                                elif text in str_low:
                                    score += 200.0

                                # Salary range matching in select dropdown
                                if any(c.isdigit() for c in val_str):
                                    norm_digits = re.sub(r"[^\d]", "", val_str)
                                    if norm_digits and len(norm_digits) >= 2:
                                        val_num = float(norm_digits)
                                        val_k = round(val_num / 1000.0) if val_num >= 1000 else round(val_num)
                                        nums = [int(n) for n in re.findall(r"\d+", text)]
                                        if nums:
                                            has_k = "k" in text
                                            ranges = nums if has_k else [n // 1000 if n >= 1000 else n for n in nums]
                                            if (
                                                (len(ranges) == 1 and ((val_k >= ranges[0] and "+" in text) or val_k == ranges[0]))
                                                or (len(ranges) >= 2 and (ranges[0] == val_k or ranges[0] <= val_k <= ranges[1]))
                                            ):
                                                score += 500.0

                            if score > best_score:
                                best_score = score
                                best_match = item
                                best_match_text = raw_text

                        # Only click if we found a positive matching option (or non-location fallback)
                        if best_match and (best_score > 0 or not is_loc):
                            await best_match.click()
                            clicked_option = True
                            selected_combobox_text = best_match_text or val_str
                        elif not is_loc:
                            first_text = (await opt_loc.first.inner_text()).strip()
                            await opt_loc.first.click()
                            clicked_option = True
                            selected_combobox_text = first_text or val_str
                    else:
                        await page.keyboard.press("ArrowDown")
                        await asyncio.sleep(0.2)
                        await page.keyboard.press("Enter")
                        clicked_option = True
                        selected_combobox_text = val_str
                    await asyncio.sleep(0.3)
                    if not clicked_option:
                        try:
                            await locator.press("Escape")
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("Combobox Escape press skipped: %s", exc)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Combobox selection skipped (%s): %s", key, exc)

        # Read back for verification
        read_back = await _read_back_value(locator, tag, control_type)
        if not str(read_back or "").strip() and selected_combobox_text:
            read_back = selected_combobox_text
        matched = False
        is_location_field = any(t in key.lower() or t in label.lower() for t in ("location", "city", "address", "reside"))

        if control_type == "checkbox":
            if selector_used.startswith("checkbox:") or selector_used.startswith("choice:"):
                matched = bool(read_back)
            else:
                expected_bool = boolean_value(value) if boolean_value(value) is not None else (
                    value is not False and str(value).strip().lower() not in ("no", "false", "0", "")
                )
                matched = (read_back == expected_bool)
        elif control_type == "radio" or tag == "button":
            matched = (
                read_back is True
                or normalize_text(value) in normalize_text(read_back)
                or (boolean_value(value) is not None and boolean_value(value) == boolean_value(read_back))
            )
        elif tag == "select":
            matched = (
                normalize_text(value) == normalize_text(read_back)
                or score_option(str(value), OptionRecord(key="", label=str(read_back), value=str(read_back))) >= 70
                or str(value).strip().lower() in str(read_back).strip().lower()
            )
        elif is_location_field:
            norm_val = normalize_text(val_str)
            norm_rb = normalize_text(read_back)
            # Location read-back matching: Ottawa, Ontario, Canada aliases
            if "ottawa" in norm_rb or ("canada" in norm_rb and "ontario" in norm_rb) or norm_val in norm_rb or norm_rb in norm_val:
                matched = True
            elif str(read_back).strip() and not any(us in norm_rb for us in ("california", "united states", "usa")):
                # Any non-empty Canadian location read-back
                matched = True
        elif key.lower() in ("phone_country", "country_code"):
            rb_str = str(read_back or "").strip()
            matched = bool(rb_str) and (
                rb_str.startswith("+")
                or normalize_text(val_str) in normalize_text(rb_str)
                or normalize_text(rb_str) in normalize_text(val_str)
            )
        elif control_type == "tel" or "phone" in key.lower():
            matched = phone_values_equivalent(read_back, val_str)
        else:
            rb_str = str(read_back).strip()
            vs_str = str(val_str).strip()
            if not rb_str:
                matched = False
            else:
                norm_val = normalize_text(value).rstrip(". ")
                norm_rb = normalize_text(read_back).rstrip(". ")
                norm_str = normalize_text(val_str).rstrip(". ")
                matched = (
                    vs_str.lower() in rb_str.lower()
                    or (len(rb_str) >= 2 and rb_str.lower() in vs_str.lower())
                    or (norm_str and norm_str in norm_rb)
                    or (norm_rb and norm_rb in norm_str)
                    or (norm_val and norm_val in norm_rb)
                    or (norm_rb and norm_rb in norm_val)
                )

        return FieldFillReport(
            key=key,
            control_type=tag if tag in ("select", "textarea") else (control_type or "text"),
            selector_used=selector_used,
            attempted_value=val_str,
            read_back_value=read_back,
            matched=matched,
        )

    except Exception as exc:  # noqa: BLE001
        if _is_browser_closed_error(exc):
            raise
        return FieldFillReport(
            key=key,
            control_type=tag if tag in ("select", "textarea") else (control_type or "text"),
            selector_used=selector_used,
            attempted_value=value,
            read_back_value=None,
            matched=False,
            error=str(exc),
        )


async def _fill_single_field(
    page: Any,
    key: str,
    value: Any,
    label: str = "",
    harness: dict[str, Any] | None = None,
) -> FieldFillReport:
    """Locate and fill a single form field, delegating to _fill_input_by_heuristics."""
    return await _fill_input_by_heuristics(page, key, value, label=label, harness=harness)


async def launch_playwright_browser(playwright: Any, headless: bool = True) -> Any:
    """Launch Playwright browser with platform-safe flags (avoiding Linux crash flags on macOS)."""
    launch_args = [
        "--disable-blink-features=AutomationControlled",
        "--disable-infobars",
        "--no-first-run",
    ]
    if sys.platform != "darwin":
        launch_args.extend(
            [
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--js-flags=--max-old-space-size=512",
                "--renderer-process-limit=2",
                "--no-sandbox",
            ]
        )
    launch_kwargs: dict[str, Any] = {
        "headless": headless,
        "slow_mo": 120 if not headless else 0,
        "args": launch_args,
        "ignore_default_args": ["--enable-automation"],
    }
    if not headless and Path("/Applications/Google Chrome.app").exists():
        launch_kwargs["channel"] = "chrome"

    try:
        return await playwright.chromium.launch(**launch_kwargs)
    except Exception as exc:
        if "channel" in launch_kwargs:
            logger.warning("Chrome channel launch failed (%s); falling back to bundled Chromium", exc)
            fallback_kwargs = {k: v for k, v in launch_kwargs.items() if k != "channel"}
            return await playwright.chromium.launch(**fallback_kwargs)
        raise


async def _visible_wizard_validation_errors(page: Any) -> list[str]:
    """Collect visible per-step validation error messages from the current wizard DOM."""
    from playwright.async_api import Error as PlaywrightError

    try:
        raw = await page.evaluate(
            """() => {
              const isVis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
              const sel = '.error-message,[role="alert"],.field-error,.validation-error,[data-automation-id*="error" i],[aria-invalid="true"]';
              const out = [];
              for (const el of Array.from(document.querySelectorAll(sel))) {
                if (!isVis(el)) continue;
                const text = (el.innerText || el.textContent || '').trim();
                if (text && !out.includes(text)) out.push(text);
                const aria = (el.getAttribute && el.getAttribute('aria-label')) || '';
                if (aria && !text && !out.includes(aria)) out.push(aria);
              }
              return out.slice(0, 10);
            }"""
        )
    except (PlaywrightError, TimeoutError, RuntimeError) as exc:
        logger.debug("Wizard validation error probe failed: %s", exc)
        return []
    if not isinstance(raw, list):
        return []
    return [" ".join(str(item).split()) for item in raw if str(item).strip()]


async def _wizard_dom_signature(page: Any) -> str:
    """Compute a lightweight signature of visible form state to detect multi-step wizard transitions."""
    from playwright.async_api import Error as PlaywrightError

    try:
        return await page.evaluate(
            """() => {
              const isVis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
              const controls = Array.from(document.querySelectorAll('input, select, textarea, button'))
                .filter(isVis)
                .map(el => `${el.tagName}:${el.getAttribute('name') || el.id || el.getAttribute('data-automation-id') || (el.innerText || '').trim().slice(0, 32)}`)
                .slice(0, 40)
                .join('|');
              const headings = Array.from(document.querySelectorAll('h1, h2, h3, [data-automation-id*="header" i]'))
                .filter(isVis)
                .map(el => (el.innerText || '').trim().slice(0, 40))
                .slice(0, 6)
                .join('|');
              return `${location.href}::${headings}::${controls}`;
            }"""
        )
    except (PlaywrightError, TimeoutError, RuntimeError) as exc:
        if _is_browser_closed_error(exc):
            raise
        logger.debug("Wizard DOM signature fallback: %s", exc)
        return getattr(page, "url", "") or ""


async def _capture_wizard_step_snapshot(
    page: Any,
    *,
    step_index: int,
    dom_signature: str,
    matched_keys: list[str],
    validation_errors: list[str],
) -> dict[str, Any]:
    """Capture a non-PII Workday/ATS wizard step snapshot using ``data-automation-id`` metadata."""
    from datetime import UTC, datetime
    from urllib.parse import urlsplit

    from playwright.async_api import Error as PlaywrightError

    from app.workday_form import WizardStepSnapshot

    step_label = ""
    progress_id = ""
    field_ids: list[str] = []
    try:
        meta = await page.evaluate(
            """() => {
              const isVis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
              const activeStep = document.querySelector(
                '[data-automation-id="progressBarActiveStep"], [aria-current="step"], [data-automation-id*="activeStep" i]'
              );
              const heading = document.querySelector('h1, h2, [data-automation-id*="header" i]');
              const stepLabel = ((activeStep && activeStep.innerText) || (heading && heading.innerText) || '').trim().slice(0, 120);
              const progressId = (activeStep && activeStep.getAttribute('data-automation-id')) || '';
              const fieldIds = Array.from(document.querySelectorAll('input[data-automation-id], select[data-automation-id], textarea[data-automation-id]'))
                .filter(isVis)
                .map(el => (el.getAttribute('data-automation-id') || '').trim())
                .filter(Boolean)
                .slice(0, 60);
              return { stepLabel, progressId, fieldIds };
            }"""
        )
        if isinstance(meta, dict):
            step_label = str(meta.get("stepLabel") or "")
            progress_id = str(meta.get("progressId") or "")
            field_ids = [str(x) for x in (meta.get("fieldIds") or [])]
    except (PlaywrightError, TimeoutError, RuntimeError) as exc:
        if _is_browser_closed_error(exc):
            raise
        logger.debug("Wizard step snapshot metadata skipped: %s", exc)

    try:
        url_path = urlsplit(str(getattr(page, "url", "") or "")).path
    except ValueError:
        url_path = ""
    snap = WizardStepSnapshot(
        step_index=step_index,
        step_label=step_label,
        progress_automation_id=progress_id,
        dom_signature=dom_signature,
        field_automation_ids=field_ids,
        matched_keys=sorted(matched_keys),
        validation_errors=list(validation_errors),
        url_path=url_path,
        timestamp_utc=datetime.now(UTC).isoformat(),
    )
    return snap.to_dict()


def _trusted_origins_for_target(
    verified_nav_url: str,
    *,
    verified_iframe_tenant: str | None = None,
    portal_key: str | None = None,
) -> tuple[bool, str, list[str]]:
    """Return ``(is_loopback_target, expected_origin, allowed_origins)`` for ``verified_nav_url``."""
    from urllib.parse import urlsplit

    from app.adapter_runtime import detect_platform
    from app.redirect_validator import (
        _is_loopback_host,
        allowed_origins_for_tenant,
        normalize_origin,
    )

    nav_parts = urlsplit(verified_nav_url)
    is_loopback_target = (
        nav_parts.scheme.lower() == "http"
        and _is_loopback_host((nav_parts.hostname or "").lower().rstrip("."))
    )
    expected_norm = normalize_origin(verified_nav_url, allow_loopback_http=is_loopback_target)
    allowed: list[str] = [expected_norm]
    if not is_loopback_target:
        detected_tenant = verified_iframe_tenant or detect_platform(verified_nav_url)
        allowed.extend(allowed_origins_for_tenant(detected_tenant))
        if portal_key:
            from app.credentials_api import allowed_origins_for_portal

            allowed.extend(allowed_origins_for_portal(portal_key))
    return is_loopback_target, expected_norm, allowed


def _verify_page_origin(
    current_page_url: str,
    verified_nav_url: str,
    *,
    verified_iframe_tenant: str | None = None,
    portal_key: str | None = None,
) -> None:
    """Ensure ``current_page_url`` remains on a trusted origin (fail-closed)."""
    if not (verified_nav_url or "").startswith(("http://", "https://")):
        return
    from app.redirect_validator import require_allowed_origin

    is_loopback_target, _expected_norm, allowed = _trusted_origins_for_target(
        verified_nav_url,
        verified_iframe_tenant=verified_iframe_tenant,
        portal_key=portal_key,
    )
    require_allowed_origin(
        current_page_url,
        allowed_origins=allowed,
        allow_loopback_http=is_loopback_target,
    )


async def fill_application_form(
    url: str,
    answers: dict[str, Any],
    files: dict[str, Path | str] | None = None,
    labels: dict[str, str] | None = None,
    target_fields: Collection[str] | None = None,
    required_fields: Collection[str] | None = None,
    timeout_ms: int = 30000,
    trace_path: Path | None = None,
    screenshot_path: Path | None = None,
    headless: bool = True,
    headed_pause_ms: int = 4000,
    allow_live_submit: bool = False,
    live_submit_fn: Any | None = None,
    captcha_solver: Any | None = None,
    post_submit_screenshot_path: Path | None = None,
    browser: Any | None = None,
    portal_key: str | None = None,
    portal_account: str | None = None,
    portal_sessions_dir: Path | None = None,
    allow_multistep_advance: bool | None = None,
    max_wizard_steps: int = 10,
    job_id: str | None = None,
    platform: str | None = None,
    answer_sources: dict[str, str] | None = None,
    truth_guard_statuses: dict[str, str] | None = None,
    portal_auth_manager: Any | None = None,
    profile: Any | None = None,
    resume_path: Path | str | None = None,
    wizard_state_path: Path | str | None = None,
) -> FormFillResult:
    """Open the application page, fill in all answers, attach files, and verify read-backs."""
    from contextlib import AsyncExitStack

    from playwright.async_api import async_playwright

    from app.redirect_validator import (
        RedirectOriginError,
        _is_loopback_host,
        normalize_origin,
        validate_public_https_url,
    )

    labels = labels or {}
    files = files or {}
    answer_sources = answer_sources or {}
    truth_guard_statuses = truth_guard_statuses or {}
    field_reports: dict[str, FieldFillReport] = {}
    files_attached: list[FileAttachmentRecord] = []
    unmatched: list[str] = []
    submitted = False
    final_url: str | None = None
    confirmation_text: str | None = None
    candidate_id: str | None = None
    sc_sha256: str | None = None
    post_sc_sha256: str | None = None
    submit_error: str | None = None
    portal_auth_blocked = False
    portal_auth_handled = False
    nav_origin_blocked = False
    verification_blocked = False
    chooser_blocked = False
    wizard_steps_completed = 1
    wizard_validation_errors: list[str] = []
    wizard_step_states: list[dict[str, Any]] = []
    seen_wizard_signatures: set[str] = set()
    wizard_blocked = False
    can_advance_wizard = bool(allow_live_submit if allow_multistep_advance is None else allow_multistep_advance)

    raw_url = (url or "").strip()
    is_file_url = raw_url.lower().startswith("file://")
    if not is_file_url:
        try:
            validate_public_https_url(raw_url, allow_loopback_http=True)
        except RedirectOriginError as exc:
            return FormFillResult(
                url=url,
                success=False,
                fields_attempted=0,
                fields_filled=0,
                error=f"navigation_origin_blocked: {exc}",
            )

    # If target_fields is provided, filter answers and files down to only targeted fields
    items_to_fill = answers
    target_files = files
    if target_fields is not None:
        items_to_fill = {k: v for k, v in answers.items() if k in target_fields}
        target_files = {k: v for k, v in files.items() if k in target_fields}

    upload_keys = {k.lower() for k in target_files}
    if "resume" in upload_keys:
        upload_keys.update({"_systemfield_resume", "resume_file", "cv"})
    if "cover_letter" in upload_keys:
        upload_keys.add("_systemfield_cover_letter")

    owns_browser = browser is None or not getattr(browser, "is_connected", lambda: True)()
    async with AsyncExitStack() as stack:
        if owns_browser:
            playwright = await stack.enter_async_context(async_playwright())
            browser = await launch_playwright_browser(playwright, headless=headless)
        context_kwargs: dict[str, Any] = {
            "locale": "en-CA",
            "viewport": {"width": 1280, "height": 900},
            "service_workers": "block",
        }
        session_base = portal_sessions_dir or Path("data/portal_sessions")
        if portal_key and portal_account:
            try:
                from app.credential_store import storage_state_path

                saved_state = storage_state_path(session_base, portal_key, portal_account)
                if saved_state.is_file() and not saved_state.is_symlink():
                    context_kwargs["storage_state"] = str(saved_state)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not load portal session state for %s: %s", portal_key, exc)
        context: Any | None = None
        page: Any | None = None
        try:
            context = await browser.new_context(**context_kwargs)
            await context.add_init_script(
                """
                Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                window.chrome = window.chrome || { runtime: {} };
                """
            )

            if trace_path:
                trace_path = Path(trace_path)
                if trace_path.is_symlink() or trace_path.parent.is_symlink():
                    await context.close()
                    if owns_browser:
                        await browser.close()
                    return FormFillResult(
                        url=url,
                        success=False,
                        fields_attempted=0,
                        fields_filled=0,
                        error=f"Refusing symlink trace path: {trace_path}",
                    )
                trace_path.parent.mkdir(parents=True, exist_ok=True)
                await context.tracing.start(screenshots=True, snapshots=True, sources=True)
        except Exception as exc:  # noqa: BLE001
            if context is not None:
                try:
                    await context.close()
                except Exception as close_exc:  # noqa: BLE001
                    logger.debug("Browser context close after init failure skipped: %s", close_exc)
            if owns_browser:
                try:
                    await browser.close()
                except Exception as close_exc:  # noqa: BLE001
                    logger.debug("Browser close after init failure skipped: %s", close_exc)
            from app.credential_store import redact_secrets

            err_msg = (
                _format_browser_disconnect_error(exc, phase="context_init")
                if _is_browser_closed_error(exc)
                else f"context_init_failed: {redact_secrets(str(exc))}"
            )
            return FormFillResult(
                url=url,
                success=False,
                fields_attempted=0,
                fields_filled=0,
                error=err_msg,
            )

        verified_nav_url = raw_url
        verified_iframe_tenant: str | None = None
        blocked_navigation_reason: str | None = None
        _non_network_schemes = frozenset({"about", "blob", "data"})

        async def _route_guard(route: Any) -> None:
            nonlocal blocked_navigation_reason
            from urllib.parse import urljoin, urlsplit

            request = route.request
            req_url = (request.url or "").strip()
            scheme = urlsplit(req_url).scheme.lower()
            if scheme in _non_network_schemes or (is_file_url and scheme == "file"):
                await route.continue_()
                return

            frame = getattr(request, "frame", None)
            is_main_nav = bool(
                request.is_navigation_request()
                and frame is not None
                and frame.parent_frame is None
            )

            def _validate_target(target_url: str) -> None:
                if is_main_nav:
                    if is_file_url:
                        raise RedirectOriginError(f"off-file navigation blocked from fixture: {target_url[:120]}")
                    is_loopback_nav, _expected, _allowed = _trusted_origins_for_target(
                        verified_nav_url,
                        verified_iframe_tenant=verified_iframe_tenant,
                        portal_key=portal_key,
                    )
                    validate_public_https_url(target_url, allow_loopback_http=is_loopback_nav)
                    _verify_page_origin(
                        target_url,
                        verified_nav_url,
                        verified_iframe_tenant=verified_iframe_tenant,
                        portal_key=portal_key,
                    )
                    return
                if is_file_url:
                    validate_public_https_url(target_url, allow_loopback_http=False)
                    return
                is_loopback_nav, expected_norm, _allowed = _trusted_origins_for_target(
                    verified_nav_url,
                    verified_iframe_tenant=verified_iframe_tenant,
                    portal_key=portal_key,
                )
                if is_loopback_nav:
                    try:
                        if normalize_origin(target_url, allow_loopback_http=True) == expected_norm:
                            return
                    except RedirectOriginError:
                        pass
                validate_public_https_url(target_url, allow_loopback_http=False)

            try:
                _validate_target(req_url)
            except RedirectOriginError as exc:
                if is_main_nav and blocked_navigation_reason is None:
                    blocked_navigation_reason = str(exc)
                logger.warning("Blocked unsafe browser request (%s %s): %s", request.method, req_url[:120], exc)
                await route.abort()
                return

            if request.method.upper() in {"GET", "HEAD"} and scheme in {"http", "https"}:
                try:
                    resp = await route.fetch(max_redirects=0)
                    current_resp = resp
                    current_hop_url = req_url
                    for hop in range(5):
                        if current_resp.status not in {301, 302, 303, 307, 308}:
                            break
                        location = (current_resp.headers.get("location") or "").strip()
                        if not location:
                            break
                        next_url = urljoin(current_hop_url, location)
                        _validate_target(next_url)
                        if hop == 4:
                            raise RedirectOriginError("exceeded maximum redirect limit (5)")
                        current_hop_url = next_url
                        current_resp = await route.fetch(url=next_url, method=request.method, max_redirects=0)
                    await route.fulfill(response=resp)
                    return
                except RedirectOriginError as exc:
                    if is_main_nav and blocked_navigation_reason is None:
                        blocked_navigation_reason = str(exc)
                    logger.warning("Blocked unsafe redirect (%s %s): %s", request.method, req_url[:120], exc)
                    await route.abort()
                    return
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Route fetch aborted (%s %s): %s", request.method, req_url[:120], exc)
                    await route.abort()
                    return

            await route.continue_()

        try:
            if hasattr(context, "route"):
                await context.route("**/*", _route_guard)

            page = await context.new_page()
            try:
                await page.goto(raw_url, wait_until="domcontentloaded", timeout=timeout_ms)
                try:
                    await page.wait_for_load_state("networkidle", timeout=4000)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Initial networkidle wait finished: %s", exc)

                # If an external wrapper page embeds a Greenhouse application iframe, navigate directly
                if not blocked_navigation_reason and not any(ats in page.url.lower() for ats in ("greenhouse.io", "ashbyhq.com", "jobs.lever.co")):
                    try:
                        gh_iframe = page.locator('iframe[src*="job-boards.greenhouse.io/embed"], iframe[src*="boards.greenhouse.io/embed"], iframe#grnhse_iframe')
                        if await gh_iframe.count() > 0:
                            iframe_src = await gh_iframe.first.get_attribute("src")
                            if iframe_src and iframe_src.startswith("http"):
                                from urllib.parse import urlsplit

                                from app.redirect_validator import validate_redirect_origin

                                wrapper_parts = urlsplit(raw_url)
                                wrapper_loopback = (
                                    wrapper_parts.scheme.lower() == "http"
                                    and _is_loopback_host((wrapper_parts.hostname or "").lower().rstrip("."))
                                )
                                origin_check = validate_redirect_origin(
                                    iframe_src,
                                    tenant="greenhouse",
                                    allow_loopback_http=wrapper_loopback,
                                )
                                if origin_check.allowed:
                                    logger.info("Found embedded Greenhouse iframe %s; navigating directly", iframe_src)
                                    verified_nav_url = iframe_src
                                    verified_iframe_tenant = "greenhouse"
                                    await page.goto(iframe_src, wait_until="domcontentloaded", timeout=timeout_ms)
                                else:
                                    logger.warning("Blocked embedded iframe redirect to %s: %s", iframe_src, origin_check.reason)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Embedded Greenhouse iframe check skipped: %s", exc)
            except Exception as e:  # noqa: BLE001
                logger.warning("Navigation warning for %s: %s", url, e)

            if blocked_navigation_reason:
                nav_origin_blocked = True
                submit_error = f"navigation_origin_blocked: {blocked_navigation_reason}"
                logger.warning("Navigation origin blocked for %s: %s", url, blocked_navigation_reason)
            else:
                try:
                    _verify_page_origin(
                        page.url,
                        verified_nav_url,
                        verified_iframe_tenant=verified_iframe_tenant,
                        portal_key=portal_key,
                    )
                except RedirectOriginError as exc:
                    nav_origin_blocked = True
                    submit_error = f"navigation_origin_blocked: {exc}"
                    logger.warning("Navigation origin blocked for %s: %s", url, exc)

            # Workday apply chooser modal: click "Apply Manually" to advance to sign-in / Step 1
            if not nav_origin_blocked and _is_workday_application_url(page.url or raw_url):
                try:
                    page, chooser_error = await _advance_workday_chooser(page, context)
                    if chooser_error:
                        chooser_blocked = True
                        submit_error = submit_error or chooser_error
                        logger.warning("Workday apply chooser blocked: %s", chooser_error)
                    if blocked_navigation_reason:
                        nav_origin_blocked = True
                        submit_error = f"navigation_origin_blocked: {blocked_navigation_reason}"
                    elif not chooser_error:
                        try:
                            _verify_page_origin(
                                page.url,
                                verified_nav_url,
                                verified_iframe_tenant=verified_iframe_tenant,
                                portal_key=portal_key,
                            )
                        except RedirectOriginError as exc:
                            nav_origin_blocked = True
                            submit_error = f"navigation_origin_blocked: {exc}"
                            logger.warning("Workday chooser navigation origin blocked: %s", exc)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Workday apply-manually chooser skipped: %s", exc)

            # Optional Track A PortalAuthManager hook on login/signup walls
            if not nav_origin_blocked and portal_auth_manager is not None and portal_key:
                from app.credential_store import redact_secrets

                try:
                    pw_input = page.locator('input[type="password"]:visible')
                    if await pw_input.count() > 0:
                        portal_auth_handled = True
                        auth_result = await portal_auth_manager.ensure_authenticated_session(
                            page,
                            portal_key,
                            page.url or raw_url,
                            profile,
                            resume_path,
                        )
                        action = str(getattr(auth_result, "action", "") or "").strip().lower()
                        if action == "handoff_required":
                            reason = str(
                                getattr(auth_result, "handoff_reason", "") or "manual_review_required"
                            )
                            portal_auth_blocked = True
                            submit_error = f"portal_auth_blocked: {reason}"
                        elif action not in {
                            "logged_in",
                            "already_authenticated",
                            "session_reused",
                            "completed",
                        }:
                            portal_auth_blocked = True
                            submit_error = f"portal_auth_blocked: {action or 'authentication_required'}"
                except (RedirectOriginError, RuntimeError, ValueError) as exc:
                    portal_auth_handled = True
                    portal_auth_blocked = True
                    submit_error = f"portal_auth_blocked: {redact_secrets(str(exc))}"
                    logger.warning("PortalAuthManager sign-in blocked for %s: %s", portal_key, submit_error)
                except Exception as exc:  # noqa: BLE001
                    portal_auth_handled = True
                    portal_auth_blocked = True
                    submit_error = f"portal_auth_blocked: {redact_secrets(str(exc))}"
                    logger.warning("PortalAuthManager sign-in failed for %s: %s", portal_key, submit_error)

            # Authenticate into enrolled career portal if a sign-in form is presented
            if not nav_origin_blocked and portal_key and portal_account and not portal_auth_handled:
                from urllib.parse import urlsplit

                from app.credential_store import (
                    get_default_store,
                    redact_secrets,
                    write_restricted_storage_state,
                )

                parsed_entry = urlsplit(url)
                is_loopback_entry = (parsed_entry.hostname or "").lower() in {"127.0.0.1", "localhost", "::1"}
                try:
                    pw_input = page.locator('input[type="password"]:visible')
                    if await pw_input.count() > 0:
                        secret_pw = get_default_store().retrieve_password(
                            portal_key,
                            portal_account,
                            sign_in_origin=page.url,
                            allow_loopback_http=is_loopback_entry,
                        )
                        if not secret_pw:
                            portal_auth_blocked = True
                            submit_error = "portal_auth_blocked: missing_portal_password"
                        else:
                            user_loc = page.locator(
                                'input[type="email"]:visible, input[name*="user" i]:visible, '
                                'input[name*="email" i]:visible, input[data-automation-id="email"]:visible'
                            )
                            if await user_loc.count() > 0:
                                await user_loc.first.fill(portal_account)
                            await pw_input.first.fill(secret_pw)
                            sign_in_btn = page.locator(
                                'button[type="submit"]:visible, button[data-automation-id="signInSubmitButton"]:visible, '
                                'button:has-text("Sign In"):visible, button:has-text("Log In"):visible, '
                                'button:has-text("Connexion"):visible'
                            )
                            if await sign_in_btn.count() > 0:
                                await sign_in_btn.first.click()
                                try:
                                    await page.wait_for_load_state("networkidle", timeout=6000)
                                except Exception as exc:  # noqa: BLE001
                                    logger.debug("Post-sign-in networkidle wait skipped: %s", exc)
                                    await asyncio.sleep(2.0)
                                _verify_page_origin(
                                    page.url,
                                    verified_nav_url,
                                    verified_iframe_tenant=verified_iframe_tenant,
                                    portal_key=portal_key,
                                )
                                remaining_pw = page.locator('input[type="password"]:visible')
                                app_inputs_after = page.locator(
                                    'input[type="file"], input[name*="first_name" i]:visible, input[id*="first_name" i]:visible'
                                )
                                if await remaining_pw.count() > 0 and await app_inputs_after.count() == 0:
                                    portal_auth_blocked = True
                                    submit_error = "portal_auth_blocked: sign_in_incomplete"
                                else:
                                    state_payload = await context.storage_state()
                                    write_restricted_storage_state(
                                        session_base,
                                        portal_key,
                                        portal_account,
                                        json.dumps(state_payload),
                                    )
                except (RedirectOriginError, RuntimeError, ValueError) as exc:
                    portal_auth_blocked = True
                    submit_error = f"portal_auth_blocked: {redact_secrets(str(exc))}"
                    logger.warning("Portal sign-in blocked for %s: %s", portal_key, submit_error)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Portal sign-in skipped for %s: %s", portal_key, exc)
            elif not nav_origin_blocked and not portal_auth_handled:
                try:
                    pw_input = page.locator('input[type="password"]:visible')
                    app_inputs = page.locator(
                        'input[type="file"], input[name*="first_name" i]:visible, input[id*="first_name" i]:visible'
                    )
                    if await pw_input.count() > 0 and await app_inputs.count() == 0:
                        portal_auth_blocked = True
                        submit_error = (
                            "portal_auth_blocked: login_required (sign-in form detected with no enrolled portal credential)"
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Unauthenticated portal sign-in probe skipped: %s", exc)

            if not portal_auth_blocked and not nav_origin_blocked and not chooser_blocked:
                challenge_error = await _detect_verification_challenge(page)
                if challenge_error:
                    verification_blocked = True
                    submit_error = submit_error or challenge_error
                    logger.warning("Verification challenge blocked form fill: %s", challenge_error)

            if (
                not portal_auth_blocked
                and not nav_origin_blocked
                and not chooser_blocked
                and not verification_blocked
            ):
                # Fetch latest promoted champion harness in real time for dynamic selector overrides
                champion_harness = get_current_champion_harness("hunterxjob")
                pending_answers = {
                    key: val
                    for key, val in items_to_fill.items()
                    if val is not None and val != "" and key.lower() not in upload_keys
                }
                attached_file_keys: set[str] = set()
                upload_origin_verified_urls: set[str] = set()

                def _verify_upload_origin_for_current_page() -> None:
                    if not (target_files and verified_nav_url.startswith(("http://", "https://"))):
                        return
                    current_page_url = page.url
                    if current_page_url in upload_origin_verified_urls:
                        return
                    from app.redirect_validator import validate_upload_origin

                    is_loopback_target, _expected_norm, allowed = _trusted_origins_for_target(
                        verified_nav_url,
                        verified_iframe_tenant=verified_iframe_tenant,
                        portal_key=portal_key,
                    )
                    validate_upload_origin(
                        current_page_url,
                        allowed_origins=allowed,
                        allow_loopback_http=is_loopback_target,
                    )
                    upload_origin_verified_urls.add(current_page_url)

                _verify_upload_origin_for_current_page()

                from app.submission_engine import locate_wizard_next_button

                existing_target_files: dict[str, Path] = {}
                for file_key, file_val in target_files.items():
                    file_path = Path(file_val)
                    if file_path.is_symlink():
                        logger.warning("Refusing symlink file attachment for %s: %s", file_key, file_val)
                        unmatched.append(file_key)
                        field_reports[file_key] = FieldFillReport(
                            key=file_key,
                            control_type="file",
                            selector_used="",
                            attempted_value=file_path.name,
                            read_back_value=None,
                            matched=False,
                            error=f"Refusing symlink file attachment: {file_val}",
                        )
                        continue
                    if not file_path.is_file():
                        logger.warning("File for %s does not exist: %s", file_key, file_val)
                        continue
                    existing_target_files[file_key] = file_path

                try:
                    requested_steps = int(max_wizard_steps)
                except (TypeError, ValueError):
                    requested_steps = 10
                total_steps = max(1, min(requested_steps, 10)) if can_advance_wizard else 1
                for step_idx in range(1, total_steps + 1):
                    step_hard_failures: list[str] = []

                    # 1. Fill regular inputs, selects, and textareas visible on the current step
                    for key, val in pending_answers.items():
                        existing_report = field_reports.get(key)
                        if existing_report and existing_report.matched:
                            continue
                        label_hint = labels.get(key, "")
                        report = await _fill_single_field(page, key, val, label=label_hint, harness=champion_harness)
                        report.wizard_step = step_idx
                        report.question_label = label_hint or report.question_label or key.replace("_", " ").title()
                        if required_fields is not None:
                            report.required = key in required_fields
                        report.answer_source = answer_sources.get(key, report.answer_source or "unknown")
                        report.truth_guard_status = truth_guard_statuses.get(
                            key, report.truth_guard_status or "not_evaluated"
                        )
                        if report.control_type == "file":
                            report.error_code = report.error_code or "file_not_attached"
                        if report.matched:
                            report.dom_verified = True
                            report.error_code = None
                            field_reports[key] = report
                            if key in unmatched:
                                unmatched.remove(key)
                        elif report.selector_used:
                            report.error_code = report.error_code or "field_not_matched"
                            field_reports[key] = report
                            step_hard_failures.append(key)

                    # 2. Attach files (e.g. resume, cover_letter) if file inputs are present on this step
                    for file_key, file_path in existing_target_files.items():
                        if file_key in attached_file_keys:
                            continue

                        file_loc, sel_used = await _find_file_input(page, file_key, harness=champion_harness)
                        if file_loc:
                            _verify_upload_origin_for_current_page()
                            await file_loc.set_input_files(str(file_path))
                            try:
                                await file_loc.dispatch_event("change", timeout=1000)
                            except Exception as exc:  # noqa: BLE001
                                logger.debug("File input change event skipped (%s): %s", file_key, exc)
                            read_back_name, dom_verified = await _read_back_file_input(file_loc, file_path.name)
                            record = _file_record(file_path, file_key)
                            field_required = bool(
                                required_fields is not None and file_key in required_fields
                            )
                            file_label = labels.get(file_key) or (
                                "Resume" if file_key == "resume" else file_key.replace("_", " ").title()
                            )
                            if dom_verified:
                                files_attached.append(record)
                                attached_file_keys.add(file_key)
                                file_report = FieldFillReport(
                                    key=file_key,
                                    control_type="file",
                                    selector_used=sel_used,
                                    attempted_value=file_path.name,
                                    read_back_value=read_back_name or file_path.name,
                                    matched=True,
                                    question_label=file_label,
                                    required=field_required,
                                    answer_source=answer_sources.get(file_key, "provided_file"),
                                    truth_guard_status=truth_guard_statuses.get(
                                        file_key, "not_evaluated"
                                    ),
                                    dom_verified=True,
                                    wizard_step=step_idx,
                                    error_code=None,
                                )
                            else:
                                attachment_error = (
                                    f"File input DOM read-back did not confirm '{file_path.name}'"
                                )
                                file_report = FieldFillReport(
                                    key=file_key,
                                    control_type="file",
                                    selector_used=sel_used,
                                    attempted_value=file_path.name,
                                    read_back_value=read_back_name or None,
                                    matched=False,
                                    error=attachment_error,
                                    question_label=file_label,
                                    required=field_required,
                                    answer_source=answer_sources.get(file_key, "provided_file"),
                                    truth_guard_status=truth_guard_statuses.get(
                                        file_key, "not_evaluated"
                                    ),
                                    dom_verified=False,
                                    wizard_step=step_idx,
                                    error_code="file_readback_mismatch",
                                )
                            field_reports[file_key] = file_report
                            aliases = (
                                (file_key, "_systemfield_resume", "resume_file", "cv")
                                if file_key == "resume"
                                else (file_key,)
                            )
                            for alias in aliases:
                                if alias in unmatched:
                                    unmatched.remove(alias)
                                if alias in field_reports and alias != file_key:
                                    field_reports[alias] = FieldFillReport(
                                        key=alias,
                                        control_type="file",
                                        selector_used=sel_used,
                                        attempted_value=file_path.name,
                                        read_back_value=file_report.read_back_value,
                                        matched=file_report.matched,
                                        error=file_report.error,
                                        question_label=file_label,
                                        required=field_required,
                                        answer_source=file_report.answer_source,
                                        truth_guard_status=file_report.truth_guard_status,
                                        dom_verified=file_report.dom_verified,
                                        wizard_step=step_idx,
                                        error_code=file_report.error_code,
                                    )

                    wizard_steps_completed = step_idx
                    pre_sig = await _wizard_dom_signature(page)
                    seen_wizard_signatures.add(pre_sig)
                    step_matched_keys = [
                        k for k, r in field_reports.items() if r.matched and r.wizard_step == step_idx
                    ]
                    wizard_step_states.append(
                        await _capture_wizard_step_snapshot(
                            page,
                            step_index=step_idx,
                            dom_signature=pre_sig,
                            matched_keys=step_matched_keys,
                            validation_errors=[],
                        )
                    )

                    if not can_advance_wizard or step_hard_failures:
                        break

                    next_info = await locate_wizard_next_button(page)
                    if next_info is None:
                        break
                    if step_idx >= total_steps:
                        submit_error = submit_error or (
                            f"Wizard step limit ({total_steps}) reached; manual review required"
                        )
                        wizard_blocked = True
                        break

                    from playwright.async_api import Error as PlaywrightError

                    next_btn, _next_sel, next_label = next_info
                    try:
                        await next_btn.scroll_into_view_if_needed()
                    except (PlaywrightError, TimeoutError, RuntimeError) as exc:
                        logger.debug("Scroll into view skipped for wizard button: %s", exc)
                    await next_btn.click()
                    try:
                        await page.wait_for_load_state("networkidle", timeout=4000)
                    except (PlaywrightError, TimeoutError, RuntimeError) as exc:
                        logger.debug("Networkidle wait finished after wizard click: %s", exc)
                    await asyncio.sleep(0.35)
                    if blocked_navigation_reason:
                        nav_origin_blocked = True
                        submit_error = f"navigation_origin_blocked: {blocked_navigation_reason}"
                        break
                    post_sig = await _wizard_dom_signature(page)
                    if post_sig == pre_sig:
                        await asyncio.sleep(0.5)
                        if blocked_navigation_reason:
                            nav_origin_blocked = True
                            submit_error = f"navigation_origin_blocked: {blocked_navigation_reason}"
                            break
                        post_sig = await _wizard_dom_signature(page)
                    step_errors = await _visible_wizard_validation_errors(page)
                    if step_errors:
                        for err_text in step_errors:
                            if err_text not in wizard_validation_errors:
                                wizard_validation_errors.append(err_text)
                        submit_error = submit_error or (
                            f"wizard_validation_failed: {step_errors[0]}"
                        )
                        wizard_blocked = True
                        break
                    if post_sig == pre_sig:
                        submit_error = submit_error or (
                            f"Wizard step {step_idx} did not advance after clicking '{next_label}'"
                        )
                        break
                    if post_sig in seen_wizard_signatures:
                        submit_error = submit_error or (
                            f"wizard_loop_detected: step {step_idx} cycled back to an already-visited DOM state"
                        )
                        wizard_blocked = True
                        break
                    try:
                        _verify_page_origin(
                            page.url,
                            verified_nav_url,
                            verified_iframe_tenant=verified_iframe_tenant,
                            portal_key=portal_key,
                        )
                    except RedirectOriginError as exc:
                        nav_origin_blocked = True
                        submit_error = f"navigation_origin_blocked: {exc}"
                        break

                # Finalize any fields or files that were never located on any step
                for key, val in pending_answers.items():
                    if key in field_reports:
                        if not field_reports[key].matched and key not in unmatched:
                            unmatched.append(key)
                        continue
                    if required_fields is not None and key not in required_fields:
                        continue
                    field_reports[key] = FieldFillReport(
                        key=key,
                        control_type="unknown",
                        selector_used="",
                        attempted_value=val,
                        read_back_value=None,
                        matched=False,
                        error=f"Could not locate input element for key '{key}'",
                        question_label=labels.get(key, key.replace("_", " ").title()),
                        required=bool(required_fields is not None and key in required_fields),
                        answer_source=answer_sources.get(key, "unknown"),
                        truth_guard_status=truth_guard_statuses.get(key, "not_evaluated"),
                        dom_verified=False,
                        wizard_step=wizard_steps_completed,
                        error_code="field_not_found",
                    )
                    unmatched.append(key)

                for file_key, file_path in existing_target_files.items():
                    if file_key in attached_file_keys:
                        continue
                    if required_fields is not None and file_key not in required_fields:
                        continue
                    unmatched.append(file_key)
                    field_reports[file_key] = FieldFillReport(
                        key=file_key,
                        control_type="file",
                        selector_used="",
                        attempted_value=file_path.name,
                        read_back_value=None,
                        matched=False,
                        error="File input not found",
                        question_label=labels.get(file_key, file_key.replace("_", " ").title()),
                        required=bool(required_fields is not None and file_key in required_fields),
                        answer_source=answer_sources.get(file_key, "provided_file"),
                        truth_guard_status=truth_guard_statuses.get(file_key, "not_evaluated"),
                        dom_verified=False,
                        wizard_step=wizard_steps_completed,
                        error_code="file_input_not_found",
                    )

            # 2b. Verify all required_fields were filled and matched
            if required_fields is not None:
                for rk in required_fields:
                    rep = field_reports.get(rk)
                    if (not rep or not rep.matched) and rk not in unmatched:
                        unmatched.append(rk)

            # 3. Capture screenshot of filled form if requested
            if screenshot_path:
                screenshot_path = Path(screenshot_path)
                if screenshot_path.is_symlink() or screenshot_path.parent.is_symlink():
                    raise ValueError(f"Refusing symlink screenshot path: {screenshot_path}")
                screenshot_path.parent.mkdir(parents=True, exist_ok=True)
                await page.screenshot(path=str(screenshot_path), full_page=True)
                if screenshot_path.is_symlink():
                    raise ValueError(f"Refusing symlink screenshot path: {screenshot_path}")
                sc_sha256 = hashlib.sha256(screenshot_path.read_bytes()).hexdigest()

            # 4. Live submission execution if enabled and no blocking unmatched fields
            blocking_unmatched = [
                k for k in unmatched if required_fields is None or k in required_fields
            ]
            can_attempt_live_submit = (
                allow_live_submit
                and not portal_auth_blocked
                and not nav_origin_blocked
                and not verification_blocked
                and not chooser_blocked
                and not wizard_blocked
            )
            if can_attempt_live_submit and blocking_unmatched:
                submit_error = f"Blocked live submit due to unmatched required fields: {blocking_unmatched}"
            if can_attempt_live_submit and not blocking_unmatched:
                try:
                    _verify_page_origin(
                        page.url,
                        verified_nav_url,
                        verified_iframe_tenant=verified_iframe_tenant,
                        portal_key=portal_key,
                    )
                except RedirectOriginError as exc:
                    nav_origin_blocked = True
                    submit_error = f"navigation_origin_blocked: {exc}"
            if (
                can_attempt_live_submit
                and not nav_origin_blocked
                and not blocking_unmatched
            ):
                from app.captcha_bridge import detect_captcha, inject_captcha_token
                from app.submission_engine import execute_live_submission as _default_submit

                challenge = await detect_captcha(page)
                if challenge.detected and not challenge.resolved and challenge.sitekey and captcha_solver:
                    try:
                        token = await captcha_solver.solve(
                            challenge.captcha_type or "recaptcha", challenge.sitekey, page.url
                        )
                        if token:
                            await inject_captcha_token(page, challenge, token)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Pre-submit CAPTCHA solver failed; falling back to submission gate: %s", exc)

                submit_fn = live_submit_fn or _default_submit
                sub_res = await submit_fn(
                    page=page,
                    allow_live_submit=True,
                    captcha_solver=captcha_solver,
                    screenshot_path=post_submit_screenshot_path,
                )
                submitted = bool(sub_res.success and sub_res.status == "submitted")
                final_url = getattr(sub_res, "final_url", None) or page.url
                confirmation_text = sub_res.confirmation_text
                candidate_id = sub_res.candidate_id
                post_sc_sha256 = sub_res.screenshot_sha256
                if not submitted and sub_res.error:
                    submit_error = sub_res.error

        except Exception as exc:  # noqa: BLE001
            from app.credential_store import redact_secrets

            err_msg = (
                _format_browser_disconnect_error(exc)
                if _is_browser_closed_error(exc)
                else redact_secrets(str(exc))
            )
            return FormFillResult(
                url=url,
                success=False,
                fields_attempted=len(items_to_fill) + len(files),
                fields_filled=sum(1 for r in field_reports.values() if r.matched),
                field_reports=field_reports,
                unmatched_fields=unmatched,
                files_attached=files_attached,
                wizard_steps_completed=wizard_steps_completed,
                error=err_msg,
                question_audits=_build_question_audits(
                    field_reports,
                    labels=labels,
                    job_id=job_id,
                    platform=platform or portal_key,
                    required_fields=required_fields,
                    answer_sources=answer_sources,
                    truth_guard_statuses=truth_guard_statuses,
                ),
                wizard_validation_errors=list(wizard_validation_errors),
            )
        finally:
            if not headless and headed_pause_ms > 0 and page is not None:
                try:
                    await page.wait_for_timeout(headed_pause_ms)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Headed pause interrupted: %s", exc)
            trace_sha256 = None
            if trace_path:
                try:
                    await context.tracing.stop(path=str(trace_path))
                    if trace_path.is_file() and not trace_path.is_symlink():
                        trace_sha256 = hashlib.sha256(trace_path.read_bytes()).hexdigest()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Tracing stop skipped: %s", exc)
            try:
                await context.close()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Browser context close skipped: %s", exc)
            if owns_browser:
                try:
                    await browser.close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Browser close skipped: %s", exc)

    filled_count = sum(1 for r in field_reports.values() if r.matched)
    total_attempted = len(field_reports)

    # Success check: all required fields (if specified) or all attempted fields are filled
    if required_fields is not None:
        success = all(field_reports.get(k) and field_reports[k].matched for k in required_fields)
    else:
        success = (len(unmatched) == 0 and total_attempted > 0)

    if allow_live_submit:
        success = success and submitted
    if (
        portal_auth_blocked
        or nav_origin_blocked
        or wizard_blocked
        or verification_blocked
        or chooser_blocked
    ):
        success = False

    if wizard_state_path and wizard_step_states:
        try:
            from urllib.parse import urlsplit

            from app.workday_form import WizardStepSnapshot, WorkdayWizardState

            parsed_origin = urlsplit(raw_url)
            origin_str = (
                f"{parsed_origin.scheme}://{parsed_origin.netloc}"
                if parsed_origin.scheme and parsed_origin.netloc
                else ""
            )
            WorkdayWizardState(
                url_origin=origin_str,
                job_id=job_id or "",
                platform=platform or portal_key or "workday",
                steps=[WizardStepSnapshot.from_dict(s) for s in wizard_step_states],
                completed=bool(success and not wizard_blocked),
                blocked_reason=submit_error or "" if wizard_blocked else "",
            ).save_json(wizard_state_path)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to persist wizard state to %s: %s", wizard_state_path, exc)

    return FormFillResult(
        url=url,
        success=success,
        fields_attempted=total_attempted,
        fields_filled=filled_count,
        field_reports=field_reports,
        unmatched_fields=unmatched,
        files_attached=files_attached,
        screenshot_path=str(screenshot_path) if screenshot_path else None,
        screenshot_sha256=sc_sha256,
        trace_path=str(trace_path) if trace_path else None,
        trace_sha256=trace_sha256,
        submitted=submitted,
        final_url=final_url,
        confirmation_text=confirmation_text,
        candidate_id=candidate_id,
        post_submit_screenshot_path=str(post_submit_screenshot_path) if post_submit_screenshot_path else None,
        post_submit_screenshot_sha256=post_sc_sha256,
        wizard_steps_completed=wizard_steps_completed,
        error=submit_error,
        question_audits=_build_question_audits(
            field_reports,
            labels=labels,
            job_id=job_id,
            platform=platform or portal_key,
            required_fields=required_fields,
            answer_sources=answer_sources,
            truth_guard_statuses=truth_guard_statuses,
        ),
        wizard_validation_errors=list(wizard_validation_errors),
        wizard_step_states=wizard_step_states,
    )
