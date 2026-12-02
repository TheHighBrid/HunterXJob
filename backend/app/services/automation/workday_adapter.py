"""Submit applications through Workday career sites.

Workday requires applicant account creation and uses a multi-step wizard.
This adapter provides a basic implementation but notes that live submission
requires account credentials and may hit CAPTCHA/verification boundaries.

Updated with Phase 2: realistic confirmation detection, retry logic, failure tracking.
"""
from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from app.config import get_settings
from app.services.automation.base import ApplicationAdapter, AutomationResult
from app.services.browser_runtime import BrowserRuntime, get_browser_runtime
from app.services.submission_tracker import (
    SubmissionTracker,
    ConfirmationType,
    ErrorType,
    RetryDecision,
)

logger = logging.getLogger("hunterxjob.automation.workday")

# Workday-specific selectors (data-automation-id is the stable attribute)
_FIRST_NAME_SELECTORS = [
    "input[data-automation-id='firstName']",
    "input[name*='firstName']",
    "input[autocomplete='given-name']",
]
_LAST_NAME_SELECTORS = [
    "input[data-automation-id='lastName']",
    "input[name*='lastName']",
    "input[autocomplete='family-name']",
]
_EMAIL_SELECTORS = [
    "input[data-automation-id='email']",
    "input[name*='email']",
    "input[type='email']",
    "input[autocomplete='email']",
]
_PHONE_SELECTORS = [
    "input[data-automation-id='phone']",
    "input[name*='phone']",
    "input[type='tel']",
    "input[autocomplete='tel']",
]
_RESUME_INPUT_SELECTORS = [
    "input[type='file'][data-automation-id*='resume']",
    "input[type='file'][name*='resume']",
    "input[type='file'][accept*='pdf']",
]
_COVER_LETTER_TEXTAREA_SELECTORS = [
    "textarea[data-automation-id*='coverLetter']",
    "textarea[name*='coverLetter']",
    "textarea[name*='cover_letter']",
]
_SUBMIT_SELECTORS = [
    "button[data-automation-id='submitButton']",
    "button[data-automation-id='applyButton']",
    "button[type='submit']",
    "button:has-text('Submit')",
    "button:has-text('Apply')",
]
_NEXT_BUTTON_SELECTORS = [
    "button[data-automation-id='nextButton']",
    "button:has-text('Next')",
    "button:has-text('Continue')",
]

_SAFE_WORKDAY_COMPONENT = re.compile(r"^[A-Za-z0-9_-]+$")


_FIELD_GROUPS: dict[str, list[str]] = {
    "first_name": _FIRST_NAME_SELECTORS,
    "last_name": _LAST_NAME_SELECTORS,
    "email": _EMAIL_SELECTORS,
    "phone": _PHONE_SELECTORS,
    "resume": _RESUME_INPUT_SELECTORS,
    "cover_letter": _COVER_LETTER_TEXTAREA_SELECTORS,
    "submit": _SUBMIT_SELECTORS,
    "next": _NEXT_BUTTON_SELECTORS,
}


def _scope_entries(page: Any) -> list[tuple[str, Any]]:
    entries: list[tuple[str, Any]] = [("main", page)]
    try:
        frames = list(page.frames)
    except Exception:  # noqa: BLE001
        frames = []
    main_frame = getattr(page, "main_frame", None)
    for index, frame in enumerate(frames):
        if frame is main_frame:
            continue
        frame_url = getattr(frame, "url", "") or ""
        entries.append((f"frame[{index}]", frame))
        if frame_url:
            entries[-1] = (f"frame[{index}] {frame_url}", frame)
    return entries


def _locator_count(scope: Any, selector: str) -> int:
    try:
        return int(scope.locator(selector).count())
    except Exception:  # noqa: BLE001
        return 0


def _matching_selector(scope: Any, selectors: list[str]) -> str | None:
    for selector in selectors:
        if _locator_count(scope, selector) > 0:
            return selector
    return None


def _resume_selector(scope: Any) -> str | None:
    selector = _matching_selector(scope, _RESUME_INPUT_SELECTORS)
    if selector:
        return selector
    if _locator_count(scope, "input[type='file']") == 1:
        return "input[type='file']"
    return None


def _find_form_scope(page: Any) -> tuple[str, Any] | None:
    for name, scope in _scope_entries(page):
        if _matching_selector(scope, _EMAIL_SELECTORS) and _resume_selector(scope):
            return name, scope
    return None


def _wait_for_form(page: Any, timeout_ms: int = 5_000) -> tuple[str, Any] | None:
    attempts = max(1, timeout_ms // 250)
    for _ in range(attempts):
        resolved = _find_form_scope(page)
        if resolved:
            return resolved
        try:
            page.wait_for_timeout(250)
        except Exception:  # noqa: BLE001
            break
    return _find_form_scope(page)


def _try_fill(scope: Any, selectors: list[str], value: str) -> str | None:
    for selector in selectors:
        try:
            locator = scope.locator(selector).first
            if locator.count() > 0:
                locator.fill(value)
                return selector
        except Exception:  # noqa: BLE001
            continue
    return None


def _try_set_input_files(scope: Any, file_path: str) -> str | None:
    selectors = list(_RESUME_INPUT_SELECTORS)
    if _locator_count(scope, "input[type='file']") == 1:
        selectors.append("input[type='file']")
    for selector in selectors:
        try:
            locator = scope.locator(selector).first
            if locator.count() > 0:
                locator.set_input_files(file_path)
                return selector
        except Exception:  # noqa: BLE001
            continue
    return None


def _try_click(scope: Any, selectors: list[str]) -> str | None:
    for selector in selectors:
        try:
            locator = scope.locator(selector).first
            if locator.count() > 0:
                locator.click()
                return selector
        except Exception:  # noqa: BLE001
            continue
    return None


def _workday_candidate_urls(job_posting: Any) -> list[str]:
    # Workday URLs are tenant-specific and complex
    url = getattr(job_posting, "url", "") or ""
    if url and "myworkdayjobs.com" in url:
        return [url]
    return []


def _resolve_form_scope(
    page: Any, job_posting: Any, diagnostics: dict[str, Any]
) -> tuple[str, Any] | None:
    resolved = _wait_for_form(page, timeout_ms=2_500)
    if resolved:
        diagnostics["resolution_steps"].append({"action": "form_found_on_initial_page"})
        return resolved

    current_url = str(getattr(page, "url", "") or "")
    for candidate in _workday_candidate_urls(job_posting):
        if candidate.rstrip("/") == current_url.rstrip("/"):
            continue
        diagnostics["candidate_urls_tried"].append(candidate)
        try:
            page.goto(candidate, wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001
            diagnostics["resolution_steps"].append(
                {"action": "candidate_navigation_failed", "target": candidate, "error": str(exc)}
            )
            continue

        resolved = _wait_for_form(page, timeout_ms=10_000)
        if resolved:
            diagnostics["resolution_steps"].append(
                {"action": "form_found_on_workday_candidate", "target": candidate}
            )
            return resolved
    return None


def _field_inventory(page: Any) -> list[dict[str, Any]]:
    inventory: list[dict[str, Any]] = []
    for scope_name, scope in _scope_entries(page):
        fields: dict[str, list[str]] = {}
        for field_name, selectors in _FIELD_GROUPS.items():
            matches = [selector for selector in selectors if _locator_count(scope, selector) > 0]
            if matches:
                fields[field_name] = matches
        generic_file_count = _locator_count(scope, "input[type='file']")
        inventory.append(
            {
                "scope": scope_name,
                "url": str(getattr(scope, "url", "") or ""),
                "fields": fields,
                "generic_file_inputs": generic_file_count,
            }
        )
    return inventory


def _page_text(page: Any) -> str:
    chunks: list[str] = []
    for _, scope in _scope_entries(page):
        try:
            chunks.append(scope.content() or "")
        except Exception:  # noqa: BLE001
            continue
    return "\n".join(chunks).lower()


def _page_urls(page: Any) -> list[str]:
    urls: list[str] = []
    for _, scope in _scope_entries(page):
        url = str(getattr(scope, "url", "") or "")
        if url and url not in urls:
            urls.append(url)
    return urls


def _write_diagnostics(metadata_path: str | None, diagnostics: dict[str, Any]) -> None:
    if not metadata_path:
        return
    path = Path(metadata_path)
    try:
        payload: dict[str, Any] = {}
        if path.exists():
            payload = json.loads(path.read_text(encoding="utf-8"))
        payload["adapter_diagnostics"] = diagnostics
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not append Workday diagnostics to metadata: %s", exc)


class WorkdayAdapter(ApplicationAdapter):
    """Workday adapter.

    Note: Workday requires applicant account creation per tenant and has a
    multi-step wizard. Live submission is not fully certified due to:
    - Mandatory account creation and email verification
    - CAPTCHA on account creation
    - Multi-step wizard navigation
    - Tenant-specific custom fields

    This adapter provides dry-run support and basic form filling.
    For live submission, owner must provide credentials and handle MFA.
    """
    enabled = True

    def __init__(
        self,
        headless: bool = True,
        timeout_ms: int = 60_000,  # Longer timeout for multi-step
        dry_run: bool = True,  # Default to dry-run for Workday
        browser_runtime: BrowserRuntime | None = None,
        db_session: Any = None,
    ):
        settings = get_settings()
        self.browser_runtime = browser_runtime or get_browser_runtime(settings)
        self.timeout_ms = timeout_ms
        # Force dry-run for Workday unless explicitly overridden
        self.dry_run = bool(dry_run or not settings.ALLOW_LIVE_SUBMISSION)
        self.db = db_session
        self.tracker = SubmissionTracker(db_session) if db_session else None
        self.platform = "workday"

    def submit(
        self,
        application,
        job_posting,
        resume_pdf_path: str,
        cover_letter: str,
        contact_email: str | None = None,
    ) -> AutomationResult:
        apply_url = getattr(job_posting, "url", "") or ""
        if not apply_url:
            return AutomationResult("failed", "job posting has no application URL")

        if self.tracker:
            requisition_id = getattr(job_posting, "external_id", None)
            if self.tracker.is_duplicate(job_posting.company, requisition_id, apply_url):
                logger.info(f"Duplicate application detected for {job_posting.company} / {requisition_id}")
                return AutomationResult("blocked", "duplicate application already submitted")

        application_key = str(getattr(application, "id", "workday-application"))
        diagnostics: dict[str, Any] = {
            "initial_url": apply_url,
            "candidate_urls_tried": [],
            "resolution_steps": [],
            "filled_fields": {},
            "retries": [],
            "wizard_steps": [],
        }

        # Workday defaults to dry-run due to complexity
        if self.dry_run:
            max_attempts = 1
        else:
            max_attempts = 2

        for attempt in range(1, max_attempts + 1):
            try:
                with self.browser_runtime.application_page(application_key) as page:
                    page.set_default_timeout(self.timeout_ms)
                    page.goto(apply_url, wait_until="domcontentloaded")
                    diagnostics["initial_landed_url"] = str(getattr(page, "url", "") or "")

                    resolved = _resolve_form_scope(page, job_posting, diagnostics)
                    diagnostics["final_url"] = str(getattr(page, "url", "") or "")
                    try:
                        diagnostics["page_title"] = page.title()
                    except Exception:  # noqa: BLE001
                        diagnostics["page_title"] = ""
                    diagnostics["frame_urls"] = _page_urls(page)
                    diagnostics["field_inventory"] = _field_inventory(page)

                    if resolved is None:
                        page_text = _page_text(page)
                        if any(keyword in page_text for keyword in ["captcha", "unusual traffic", "verify you are human"]):
                            result = AutomationResult("blocked", "CAPTCHA/anti-bot wall detected")
                        elif any(keyword in page_text for keyword in ["closed", "expired", "no longer accepting"]):
                            result = AutomationResult("blocked", "job posting closed/expired")
                        elif "sign in" in page_text or "create account" in page_text or "login" in page_text:
                            result = AutomationResult(
                                "needs_review",
                                "Workday requires account creation/login - provide credentials for live submission",
                            )
                        else:
                            result = AutomationResult(
                                "needs_review",
                                "could not resolve a Workday form with email and resume fields",
                            )
                    else:
                        scope_name, form_scope = resolved
                        diagnostics["selected_scope"] = scope_name
                        result = self._complete_form(
                            page,
                            form_scope,
                            application,
                            resume_pdf_path,
                            cover_letter,
                            contact_email,
                            diagnostics,
                        )

                        if result.status == "submitted" and self.tracker:
                            confirmation_result = self.tracker.check_confirmation(page, application.id)
                            if confirmation_result.confirmed:
                                self.tracker.record_confirmation(application, job_posting, confirmation_result)
                                self._mark_related_failures_resolved(job_posting.company)
                            else:
                                result = AutomationResult(
                                    "needs_review",
                                    f"form submitted but no confirmation detected (attempt {attempt})",
                                )

                    if self.tracker and result.status in ("submitted", "needs_review"):
                        self._cache_successful_selectors(diagnostics.get("filled_fields", {}))

            except Exception as exc:  # noqa: BLE001
                diagnostics["exception"] = str(exc)
                result = AutomationResult("failed", f"Workday submission error: {exc}")

                if self.tracker and attempt < max_attempts:
                    failure, decision = self.tracker.record_failure(
                        platform=self.platform,
                        error=exc,
                        page=None,
                    )
                    diagnostics["retries"].append({
                        "attempt": attempt,
                        "error": str(exc),
                        "decision": decision.reason,
                        "delay": decision.delay_seconds,
                    })
                    if decision.should_retry:
                        logger.info(f"Retrying Workday submission: {decision.reason}")
                        time.sleep(decision.delay_seconds)
                        continue
                    else:
                        logger.warning(f"Workday submission failed permanently: {decision.reason}")
                        break

            break

        result.evidence.update(self.browser_runtime.artifacts_for(application_key))
        _write_diagnostics(result.evidence.get("metadata"), diagnostics)
        return result

    def _complete_form(
        self,
        page: Any,
        form_scope: Any,
        application: Any,
        resume_pdf_path: str,
        cover_letter: str,
        contact_email: str | None,
        diagnostics: dict[str, Any],
    ) -> AutomationResult:
        profile = getattr(application, "profile", None) or {}
        full_name = (profile.get("full_name") if isinstance(profile, dict) else "") or ""
        first_name, _, last_name = full_name.partition(" ")
        email = contact_email or (
            profile.get("email") if isinstance(profile, dict) else ""
        ) or ""
        phone = (profile.get("phone") if isinstance(profile, dict) else "") or ""

        if not email:
            return AutomationResult("needs_review", "profile email is missing")

        if self.tracker:
            cached_email = self.tracker.get_cached_selector(self.platform, "email")
            if cached_email:
                try:
                    form_scope.locator(cached_email).first.fill(email)
                    diagnostics["filled_fields"]["email"] = cached_email
                except Exception:
                    pass
            else:
                email_selector = _try_fill(form_scope, _EMAIL_SELECTORS, email)
                if email_selector:
                    diagnostics["filled_fields"]["email"] = email_selector
                    self.tracker.cache_selector(self.platform, "email", email_selector, success=True)
        else:
            email_selector = _try_fill(form_scope, _EMAIL_SELECTORS, email)
            if email_selector:
                diagnostics["filled_fields"]["email"] = email_selector

        if not diagnostics["filled_fields"].get("email"):
            return AutomationResult(
                "needs_review", "could not fill email field on resolved Workday form"
            )

        field_mapping = {
            "first_name": (first_name, _FIRST_NAME_SELECTORS),
            "last_name": (last_name, _LAST_NAME_SELECTORS),
            "phone": (phone, _PHONE_SELECTORS),
        }

        for field_key, (value, selectors) in field_mapping.items():
            if value:
                if self.tracker:
                    cached = self.tracker.get_cached_selector(self.platform, field_key)
                    if cached:
                        try:
                            form_scope.locator(cached).first.fill(value)
                            diagnostics["filled_fields"][field_key] = cached
                            continue
                        except Exception:
                            pass
                selector = _try_fill(form_scope, selectors, value)
                if selector:
                    diagnostics["filled_fields"][field_key] = selector
                    if self.tracker:
                        self.tracker.cache_selector(self.platform, field_key, selector, success=True)

        if self.tracker:
            cached_resume = self.tracker.get_cached_selector(self.platform, "resume")
            if cached_resume:
                try:
                    form_scope.locator(cached_resume).first.set_input_files(resume_pdf_path)
                    diagnostics["filled_fields"]["resume"] = cached_resume
                except Exception:
                    pass
            else:
                resume_selector = _try_set_input_files(form_scope, resume_pdf_path)
                if resume_selector:
                    diagnostics["filled_fields"]["resume"] = resume_selector
                    self.tracker.cache_selector(self.platform, "resume", resume_selector, success=True)
        else:
            resume_selector = _try_set_input_files(form_scope, resume_pdf_path)
            if resume_selector:
                diagnostics["filled_fields"]["resume"] = resume_selector

        if not diagnostics["filled_fields"].get("resume"):
            return AutomationResult(
                "needs_review", "could not fill resume upload on resolved Workday form"
            )

        if cover_letter:
            selector = _try_fill(form_scope, _COVER_LETTER_TEXTAREA_SELECTORS, cover_letter)
            if selector:
                diagnostics["filled_fields"]["cover_letter"] = selector

        # Navigate through wizard steps
        for step in range(5):  # Max 5 wizard steps
            next_selector = _try_click(form_scope, _NEXT_BUTTON_SELECTORS)
            if next_selector:
                diagnostics["wizard_steps"].append(f"step_{step+1}: clicked_next")
                try:
                    page.wait_for_timeout(2_000)
                except Exception:  # noqa: BLE001
                    pass
                # Re-resolve form scope for new step
                resolved = _find_form_scope(page)
                if resolved:
                    _, form_scope = resolved
                else:
                    break
            else:
                break

        if self.dry_run:
            return AutomationResult("needs_review", "dry-run mode: Workday form filled (multi-step wizard) but not submitted")

        # Try to submit
        if self.tracker:
            cached_submit = self.tracker.get_cached_selector(self.platform, "submit")
            if cached_submit:
                try:
                    form_scope.locator(cached_submit).first.click()
                    diagnostics["filled_fields"]["submit"] = cached_submit
                except Exception:
                    pass
            else:
                submit_selector = _try_click(form_scope, _SUBMIT_SELECTORS)
                if submit_selector:
                    diagnostics["filled_fields"]["submit"] = submit_selector
                    self.tracker.cache_selector(self.platform, "submit", submit_selector, success=True)
        else:
            submit_selector = _try_click(form_scope, _SUBMIT_SELECTORS)
            if submit_selector:
                diagnostics["filled_fields"]["submit"] = submit_selector

        if not diagnostics["filled_fields"].get("submit"):
            return AutomationResult(
                "needs_review", "could not locate submit button on Workday form"
            )

        try:
            page.wait_for_timeout(3_000)
        except Exception:  # noqa: BLE001
            pass

        return AutomationResult("submitted", f"form submitted via {getattr(page, 'url', '')}")

    def _cache_successful_selectors(self, filled_fields: dict[str, str]) -> None:
        if not self.tracker:
            return
        for field_key, selector in filled_fields.items():
            self.tracker.cache_selector(self.platform, field_key, selector, success=True)

    def _mark_related_failures_resolved(self, employer: str) -> None:
        if not self.tracker or not self.tracker.db:
            return
        from sqlalchemy import select
        from app.models import FailureLog
        stmt = select(FailureLog).where(
            FailureLog.platform == self.platform,
            FailureLog.error_message.ilike(f"%{employer}%"),
            FailureLog.resolved_at.is_(None),
        )
        failures = self.tracker.db.execute(stmt).scalars().all()
        for failure in failures:
            self.tracker.mark_failure_resolved(failure)