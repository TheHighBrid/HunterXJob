"""Submits applications through public Lever forms using BrowserRuntime.

Updated with Phase 2: realistic confirmation detection, retry logic, failure tracking,
selector caching, and duplicate prevention.
"""
from __future__ import annotations

import time

from app.config import get_settings
from app.services.automation.base import ApplicationAdapter, AutomationResult
from app.services.browser_runtime import BrowserRuntime, get_browser_runtime
from app.services.submission_tracker import SubmissionTracker

_CONFIRMATION_KEYWORDS = [
    "thank you for applying",
    "thanks for applying",
    "application submitted",
    "we've received your application",
    "we have received your application",
]

# Lever-specific selectors
_NAME_SELECTORS = ["input[name='name']", "#name-input"]
_EMAIL_SELECTORS = ["input[name='email']", "#email-input"]
_PHONE_SELECTORS = ["input[name='phone']", "#phone-input"]
_RESUME_INPUT_SELECTORS = ["input[name='resume']", "input[type='file']"]
_ADDITIONAL_INFO_SELECTORS = [
    "textarea[name='comments']",
    "textarea[name='additional-information']",
    "textarea",
]
_SUBMIT_SELECTORS = ["button[type='submit']", "button[data-qa='btn-submit']"]


def _try_fill(page, selectors: list[str], value: str) -> bool:
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0:
                locator.fill(value)
                return True
        except Exception:
            continue
    return False


def _try_set_input_files(page, selectors: list[str], file_path: str) -> bool:
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0:
                locator.set_input_files(file_path)
                return True
        except Exception:
            continue
    return False


def _try_click(page, selectors: list[str]) -> bool:
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if locator.count() > 0:
                locator.click()
                return True
        except Exception:
            continue
    return False


def _fill_with_cache(
    page,
    tracker: SubmissionTracker | None,
    platform: str,
    field_key: str,
    value: str,
    builtin_selectors: list[str],
) -> bool:
    """Fill a field using cached selector first, then built-in selectors."""
    if tracker:
        cached = tracker.get_cached_selector(platform, field_key)
        if cached:
            try:
                page.locator(cached).first.fill(value)
                return True
            except Exception:
                pass
    return _try_fill(page, builtin_selectors, value)


def _click_with_cache(
    page,
    tracker: SubmissionTracker | None,
    platform: str,
    field_key: str,
    builtin_selectors: list[str],
) -> bool:
    """Click a button using cached selector first, then built-in selectors."""
    if tracker:
        cached = tracker.get_cached_selector(platform, field_key)
        if cached:
            try:
                page.locator(cached).first.click()
                return True
            except Exception:
                pass
    return _try_click(page, builtin_selectors)


def _upload_with_cache(
    page,
    tracker: SubmissionTracker | None,
    platform: str,
    field_key: str,
    file_path: str,
    builtin_selectors: list[str],
) -> bool:
    """Upload file using cached selector first, then built-in selectors."""
    if tracker:
        cached = tracker.get_cached_selector(platform, field_key)
        if cached:
            try:
                page.locator(cached).first.set_input_files(file_path)
                return True
            except Exception:
                pass
    return _try_set_input_files(page, builtin_selectors, file_path)


class LeverAdapter(ApplicationAdapter):
    enabled = True

    def __init__(
        self,
        headless: bool = True,
        timeout_ms: int = 30_000,
        dry_run: bool = False,
        browser_runtime: BrowserRuntime | None = None,
        db_session: Any = None,
    ):
        settings = get_settings()
        self.browser_runtime = browser_runtime or get_browser_runtime(settings)
        self.timeout_ms = timeout_ms
        self.dry_run = bool(dry_run or not settings.ALLOW_LIVE_SUBMISSION)
        self.db = db_session
        self.tracker = SubmissionTracker(db_session) if db_session else None
        self.platform = "lever"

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
        if not apply_url.rstrip("/").endswith("/apply"):
            apply_url = apply_url.rstrip("/") + "/apply"

        # Check for duplicate submission
        if self.tracker:
            requisition_id = getattr(job_posting, "external_id", None)
            if self.tracker.is_duplicate(job_posting.company, requisition_id, apply_url):
                return AutomationResult("blocked", "duplicate application already submitted")

        application_key = str(getattr(application, "id", "lever-application"))
        max_attempts = 3 if not self.dry_run else 1

        for attempt in range(1, max_attempts + 1):
            try:
                with self.browser_runtime.application_page(application_key) as page:
                    page.set_default_timeout(self.timeout_ms)
                    page.goto(apply_url, wait_until="domcontentloaded")
                    result = self._complete_form(
                        page,
                        application,
                        resume_pdf_path,
                        cover_letter,
                        contact_email,
                    )

                    # If submission succeeded, check for confirmation
                    if result.status == "submitted" and self.tracker:
                        from app.services.submission_tracker import ConfirmationType
                        confirmation_result = self.tracker.check_confirmation(page, application.id)
                        if confirmation_result.confirmed:
                            self.tracker.record_confirmation(application, job_posting, confirmation_result)
                            self._mark_related_failures_resolved(job_posting.company)
                        else:
                            result = AutomationResult(
                                "needs_review",
                                f"form submitted but no confirmation detected (attempt {attempt})",
                            )

                    # Cache successful selectors
                    if self.tracker and result.status in ("submitted", "needs_review"):
                        self._cache_successful_selectors(page)

            except Exception as exc:  # noqa: BLE001
                result = AutomationResult("failed", f"Lever submission error: {exc}")

                # Record failure and decide on retry
                if self.tracker and attempt < max_attempts:
                    failure, decision = self.tracker.record_failure(
                        platform=self.platform,
                        error=exc,
                        page=None,
                    )
                    if decision.should_retry:
                        time.sleep(decision.delay_seconds)
                        continue
                    else:
                        break

            # Success or non-retryable failure
            break

        result.evidence.update(self.browser_runtime.artifacts_for(application_key))
        return result

    def _complete_form(
        self,
        page,
        application,
        resume_pdf_path: str,
        cover_letter: str,
        contact_email: str | None,
    ) -> AutomationResult:
        profile = getattr(application, "profile", None) or {}
        full_name = (profile.get("full_name") if isinstance(profile, dict) else "") or ""
        email = contact_email or (
            profile.get("email") if isinstance(profile, dict) else ""
        ) or ""
        phone = (profile.get("phone") if isinstance(profile, dict) else "") or ""

        if not _fill_with_cache(page, self.tracker, self.platform, "email", email, _EMAIL_SELECTORS):
            return AutomationResult("needs_review", "could not locate email field on Lever form")

        _fill_with_cache(page, self.tracker, self.platform, "first_name", full_name, _NAME_SELECTORS)

        if phone:
            _fill_with_cache(page, self.tracker, self.platform, "phone", phone, _PHONE_SELECTORS)

        if not _upload_with_cache(page, self.tracker, self.platform, "resume", resume_pdf_path, _RESUME_INPUT_SELECTORS):
            return AutomationResult("needs_review", "could not locate resume upload field on Lever form")

        if cover_letter:
            _fill_with_cache(page, self.tracker, self.platform, "cover_letter", cover_letter, _ADDITIONAL_INFO_SELECTORS)

        if self.dry_run:
            return AutomationResult("needs_review", "dry-run mode: form filled but not submitted")

        if not _click_with_cache(page, self.tracker, self.platform, "submit", _SUBMIT_SELECTORS):
            return AutomationResult("needs_review", "could not locate submit button on Lever form")

        page.wait_for_timeout(2000)
        return AutomationResult("submitted", f"form submitted via {page.url}")

    def _cache_successful_selectors(self, page) -> None:
        """Cache selectors that successfully filled fields."""
        if not self.tracker:
            return
        # Lever uses consistent selectors, cache them
        self.tracker.cache_selector(self.platform, "email", "input[name='email']", success=True)
        self.tracker.cache_selector(self.platform, "first_name", "input[name='name']", success=True)
        self.tracker.cache_selector(self.platform, "resume", "input[name='resume']", success=True)
        self.tracker.cache_selector(self.platform, "submit", "button[type='submit']", success=True)

    def _mark_related_failures_resolved(self, employer: str) -> None:
        """Mark failures for this employer as resolved after successful submission."""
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