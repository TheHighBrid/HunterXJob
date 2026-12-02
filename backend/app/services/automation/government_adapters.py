"""Government & Public Sector portal adapters for Ottawa-Gatineau NCR.

These portals have custom application forms. This module provides
configurable adapters that use portal-specific selectors.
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
from app.services.portal_mappings import PortalMapping, get_portal_mapping
from app.services.submission_tracker import (
    SubmissionTracker,
    ConfirmationType,
    ErrorType,
    RetryDecision,
)

logger = logging.getLogger("hunterxjob.automation.government")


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


def _resume_selector(scope: Any, selectors: list[str]) -> str | None:
    selector = _matching_selector(scope, selectors)
    if selector:
        return selector
    if _locator_count(scope, "input[type='file']") == 1:
        return "input[type='file']"
    return None


def _find_form_scope(page: Any, email_selectors: list[str], resume_selectors: list[str]) -> tuple[str, Any] | None:
    for name, scope in _scope_entries(page):
        if _matching_selector(scope, email_selectors) and _resume_selector(scope, resume_selectors):
            return name, scope
    return None


def _wait_for_form(page: Any, email_selectors: list[str], resume_selectors: list[str], timeout_ms: int = 5_000) -> tuple[str, Any] | None:
    attempts = max(1, timeout_ms // 250)
    for _ in range(attempts):
        resolved = _find_form_scope(page, email_selectors, resume_selectors)
        if resolved:
            return resolved
        try:
            page.wait_for_timeout(250)
        except Exception:  # noqa: BLE001
            break
    return _find_form_scope(page, email_selectors, resume_selectors)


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


def _try_set_input_files(scope: Any, file_path: str, selectors: list[str]) -> str | None:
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


def _field_inventory(page: Any, field_groups: dict[str, list[str]]) -> list[dict[str, Any]]:
    inventory: list[dict[str, Any]] = []
    for scope_name, scope in _scope_entries(page):
        fields: dict[str, list[str]] = {}
        for field_name, selectors in field_groups.items():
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
        logger.warning("could not append diagnostics to metadata: %s", exc)


class GovernmentPortalAdapter(ApplicationAdapter):
    """Generic adapter for government/public sector portals.

    Each portal has its own selectors configured via PortalMapping.
    Supports bilingual (EN/FR) forms and attestation questions.
    """

    enabled = True

    def __init__(
        self,
        portal_key: str,
        headless: bool = True,
        timeout_ms: int = 60_000,
        dry_run: bool = True,
        browser_runtime: BrowserRuntime | None = None,
        db_session: Any = None,
    ):
        self.portal_key = portal_key
        self.portal_mapping = get_portal_mapping(portal_key)
        if not self.portal_mapping:
            raise ValueError(f"Unknown portal: {portal_key}")

        settings = get_settings()
        self.browser_runtime = browser_runtime or get_browser_runtime(settings)
        self.timeout_ms = timeout_ms
        self.dry_run = bool(dry_run or not settings.ALLOW_LIVE_SUBMISSION)
        self.db = db_session
        self.tracker = SubmissionTracker(db_session) if db_session else None
        self.platform = f"government:{portal_key}"

        # Portal-specific selectors (from mapping or defaults)
        self.selectors = self._load_selectors()

    def _load_selectors(self) -> dict[str, list[str]]:
        """Load selectors from portal mapping or use defaults."""
        # Default selectors that work for many government portals
        defaults = {
            "first_name": [
                "input[name*='firstName']",
                "input[name*='first_name']",
                "input[id*='firstName']",
                "input[autocomplete='given-name']",
            ],
            "last_name": [
                "input[name*='lastName']",
                "input[name*='last_name']",
                "input[id*='lastName']",
                "input[autocomplete='family-name']",
            ],
            "email": [
                "input[name*='email']",
                "input[type='email']",
                "input[autocomplete='email']",
            ],
            "phone": [
                "input[name*='phone']",
                "input[type='tel']",
                "input[autocomplete='tel']",
            ],
            "resume": [
                "input[type='file'][name*='resume']",
                "input[type='file'][name*='cv']",
                "input[type='file'][accept*='pdf']",
                "input[type='file']",
            ],
            "cover_letter": [
                "textarea[name*='cover']",
                "textarea[name*='letter']",
                "textarea[name*='message']",
            ],
            "submit": [
                "button[type='submit']",
                "input[type='submit']",
                "button:has-text('Submit')",
                "button:has-text('Apply')",
                "button:has-text('Soumettre')",
                "button:has-text('Envoyer')",
            ],
            "next": [
                "button:has-text('Next')",
                "button:has-text('Continue')",
                "button:has-text('Suivant')",
            ],
        }

        # Override with portal-specific selectors if provided
        if self.portal_mapping and self.portal_mapping.ats_config.get("selectors"):
            custom = self.portal_mapping.ats_config["selectors"]
            for key, value in custom.items():
                if isinstance(value, list):
                    defaults[key] = value

        return defaults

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

        application_key = str(getattr(application, "id", f"government-{self.portal_key}"))
        diagnostics: dict[str, Any] = {
            "initial_url": apply_url,
            "portal": self.portal_key,
            "resolution_steps": [],
            "filled_fields": {},
            "retries": [],
            "wizard_steps": [],
        }

        max_attempts = 2 if not self.dry_run else 1
        for attempt in range(1, max_attempts + 1):
            try:
                with self.browser_runtime.application_page(application_key) as page:
                    page.set_default_timeout(self.timeout_ms)
                    page.goto(apply_url, wait_until="domcontentloaded")
                    diagnostics["initial_landed_url"] = str(getattr(page, "url", "") or "")

                    # Find form
                    resolved = _wait_for_form(
                        page,
                        self.selectors.get("email", []),
                        self.selectors.get("resume", []),
                        timeout_ms=5_000,
                    )
                    diagnostics["final_url"] = str(getattr(page, "url", "") or "")
                    try:
                        diagnostics["page_title"] = page.title()
                    except Exception:  # noqa: BLE001
                        diagnostics["page_title"] = ""
                    diagnostics["frame_urls"] = _page_urls(page)
                    diagnostics["field_inventory"] = _field_inventory(page, self.selectors)

                    if resolved is None:
                        page_text = _page_text(page)
                        if any(keyword in page_text for keyword in ["captcha", "unusual traffic", "verify you are human"]):
                            result = AutomationResult("blocked", "CAPTCHA/anti-bot wall detected")
                        elif any(keyword in page_text for keyword in ["closed", "expired", "no longer accepting"]):
                            result = AutomationResult("blocked", "job posting closed/expired")
                        elif any(keyword in page_text for keyword in ["sign in", "create account", "login", "connexion", "compte"]):
                            result = AutomationResult(
                                "needs_review",
                                f"{self.portal_mapping.portal_name} requires account creation/login",
                            )
                        else:
                            result = AutomationResult(
                                "needs_review",
                                f"could not resolve {self.portal_mapping.portal_name} form",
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
                result = AutomationResult("failed", f"{self.portal_mapping.portal_name} submission error: {exc}")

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
                        logger.info(f"Retrying {self.portal_mapping.portal_name} submission: {decision.reason}")
                        time.sleep(decision.delay_seconds)
                        continue
                    else:
                        logger.warning(f"{self.portal_mapping.portal_name} submission failed permanently: {decision.reason}")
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
                email_selector = _try_fill(form_scope, self.selectors.get("email", []), email)
                if email_selector:
                    diagnostics["filled_fields"]["email"] = email_selector
                    self.tracker.cache_selector(self.platform, "email", email_selector, success=True)
        else:
            email_selector = _try_fill(form_scope, self.selectors.get("email", []), email)
            if email_selector:
                diagnostics["filled_fields"]["email"] = email_selector

        if not diagnostics["filled_fields"].get("email"):
            return AutomationResult(
                "needs_review", f"could not fill email field on {self.portal_mapping.portal_name} form"
            )

        field_mapping = {
            "first_name": (first_name, self.selectors.get("first_name", [])),
            "last_name": (last_name, self.selectors.get("last_name", [])),
            "phone": (phone, self.selectors.get("phone", [])),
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
                resume_selector = _try_set_input_files(form_scope, resume_pdf_path, self.selectors.get("resume", []))
                if resume_selector:
                    diagnostics["filled_fields"]["resume"] = resume_selector
                    self.tracker.cache_selector(self.platform, "resume", resume_selector, success=True)
        else:
            resume_selector = _try_set_input_files(form_scope, resume_pdf_path, self.selectors.get("resume", []))
            if resume_selector:
                diagnostics["filled_fields"]["resume"] = resume_selector

        if not diagnostics["filled_fields"].get("resume"):
            return AutomationResult(
                "needs_review", f"could not fill resume upload on {self.portal_mapping.portal_name} form"
            )

        if cover_letter:
            selector = _try_fill(form_scope, self.selectors.get("cover_letter", []), cover_letter)
            if selector:
                diagnostics["filled_fields"]["cover_letter"] = selector

        # Handle multi-step wizard
        for step in range(5):
            next_selector = _try_click(form_scope, self.selectors.get("next", []))
            if next_selector:
                diagnostics["wizard_steps"].append(f"step_{step+1}: clicked_next")
                try:
                    page.wait_for_timeout(2_000)
                except Exception:  # noqa: BLE001
                    pass
                resolved = _find_form_scope(
                    page,
                    self.selectors.get("email", []),
                    self.selectors.get("resume", []),
                )
                if resolved:
                    _, form_scope = resolved
                else:
                    break
            else:
                break

        if self.dry_run:
            return AutomationResult("needs_review", f"dry-run mode: {self.portal_mapping.portal_name} form filled but not submitted")

        if self.tracker:
            cached_submit = self.tracker.get_cached_selector(self.platform, "submit")
            if cached_submit:
                try:
                    form_scope.locator(cached_submit).first.click()
                    diagnostics["filled_fields"]["submit"] = cached_submit
                except Exception:
                    pass
            else:
                submit_selector = _try_click(form_scope, self.selectors.get("submit", []))
                if submit_selector:
                    diagnostics["filled_fields"]["submit"] = submit_selector
                    self.tracker.cache_selector(self.platform, "submit", submit_selector, success=True)
        else:
            submit_selector = _try_click(form_scope, self.selectors.get("submit", []))
            if submit_selector:
                diagnostics["filled_fields"]["submit"] = submit_selector

        if not diagnostics["filled_fields"].get("submit"):
            return AutomationResult(
                "needs_review", f"could not locate submit button on {self.portal_mapping.portal_name} form"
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


# Convenience factory functions for specific portals
def create_gc_jobs_adapter(**kwargs) -> GovernmentPortalAdapter:
    return GovernmentPortalAdapter("gc_jobs", **kwargs)


def create_cra_adapter(**kwargs) -> GovernmentPortalAdapter:
    return GovernmentPortalAdapter("cra", **kwargs)


def create_city_ottawa_adapter(**kwargs) -> GovernmentPortalAdapter:
    return GovernmentPortalAdapter("city_ottawa", **kwargs)


def create_ops_careers_adapter(**kwargs) -> GovernmentPortalAdapter:
    return GovernmentPortalAdapter("ops_careers", **kwargs)


def create_gatineau_careers_adapter(**kwargs) -> GovernmentPortalAdapter:
    return GovernmentPortalAdapter("gatineau_careers", **kwargs)


def create_quebec_emploi_adapter(**kwargs) -> GovernmentPortalAdapter:
    return GovernmentPortalAdapter("quebec_emploi", **kwargs)


def create_bank_of_canada_adapter(**kwargs) -> GovernmentPortalAdapter:
    return GovernmentPortalAdapter("bank_of_canada", **kwargs)