"""Submission confirmation, failure tracking, and retry logic for automation adapters.

Provides:
- Realistic confirmation detection (multiple signal types)
- Persistent failure logging with transient/blocker classification
- Bounded retries with exponential backoff and auto-recovering cooldowns
- Selector/alias caching across restarts
- Duplicate application prevention
"""
from __future__ import annotations

import json
import logging
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AdapterSelectorCache,
    Application,
    FailureLog,
    JobPosting,
    SubmissionConfirmation,
)

logger = logging.getLogger(__name__)


class ConfirmationType(str, Enum):
    """Types of submission confirmation signals."""
    MESSAGE = "message"           # Confirmation text on page
    REFERENCE_ID = "reference_id"  # Application reference/tracking ID
    REDIRECT = "redirect"         # Redirect to thank-you/confirmation page
    DOM_TRANSITION = "dom_transition"  # DOM change indicating submission
    HTTP_SUCCESS = "http_success" # Clean 2xx response + DOM confirmation


class ErrorType(str, Enum):
    """Classification of error types for retry logic."""
    TIMEOUT = "timeout"
    NETWORK = "network"
    RATE_LIMIT = "429"           # HTTP 429 Too Many Requests
    CLOSED = "closed"            # Job posting closed/expired
    EXPIRED_SESSION = "expired_session"
    MFA = "mfa"                  # Multi-factor authentication required
    CAPTCHA = "captcha"          # CAPTCHA/anti-bot challenge
    SELECTOR = "selector"        # Selector/field not found
    UNKNOWN = "unknown"


# Transient errors that warrant retry with backoff
TRANSIENT_ERRORS = {
    ErrorType.TIMEOUT,
    ErrorType.NETWORK,
    ErrorType.RATE_LIMIT,
}

# Blocker errors that should NOT retry (or very limited)
BLOCKER_ERRORS = {
    ErrorType.CLOSED,
    ErrorType.EXPIRED_SESSION,
    ErrorType.MFA,
    ErrorType.CAPTCHA,
}

# Selector errors - retry a few times but then escalate
SELECTOR_ERRORS = {ErrorType.SELECTOR}


@dataclass
class ConfirmationResult:
    """Result of submission confirmation check."""
    confirmed: bool
    confirmation_type: ConfirmationType | None = None
    confirmation_text: str | None = None
    reference_id: str | None = None
    redirect_url: str | None = None
    evidence: dict[str, Any] | None = None


@dataclass
class RetryDecision:
    """Decision on whether and how to retry."""
    should_retry: bool
    delay_seconds: float = 0.0
    reason: str = ""
    is_transient: bool = False


class SubmissionTracker:
    """Tracks submissions, confirmations, failures, and retries."""

    # Module-level constants accessible to class
    CAPTCHA_KEYWORDS = ["captcha", "unusual traffic", "verify you are human"]

    # Retry configuration
    BASE_DELAY_SECONDS = 5.0
    MAX_DELAY_SECONDS = 300.0  # 5 minutes
    MAX_RETRIES_TRANSIENT = 5
    MAX_RETRIES_SELECTOR = 3
    MAX_RETRIES_BLOCKER = 1
    COOLDOWN_MULTIPLIER = 2.0

    # Confirmation keywords (expanded for realism)
    CONFIRMATION_KEYWORDS = [
        "thank you for applying",
        "thanks for applying",
        "application submitted",
        "application received",
        "successfully submitted",
        "your application has been submitted",
        "we have received your application",
        "application confirmation",
        "confirmation number",
        "reference number",
        "requisition id",
        "track your application",
        "application status",
        "thank you for your interest",
        "we'll be in touch",
        "next steps",
    ]

    BLOCK_KEYWORDS = [
        "captcha",
        "unusual traffic",
        "verify you are human",
        "blocked",
        "access denied",
    ]

    CLOSED_KEYWORDS = [
        "position has been filled",
        "no longer accepting applications",
        "job posting has expired",
        "requisition closed",
        "this position is closed",
    ]

    def __init__(self, db: Session):
        self.db = db

    # ------------------------------------------------------------------ Confirmation

    def check_confirmation(self, page, application_id: str) -> ConfirmationResult:
        """Check for submission confirmation using multiple signal types.

        Returns ConfirmationResult with confirmed=True if any signal is detected.
        """
        evidence: dict[str, Any] = {}

        # 1. Check page content for confirmation messages
        page_text = (page.content() or "").lower()
        evidence["page_text_sample"] = page_text[:2000]

        for keyword in self.CONFIRMATION_KEYWORDS:
            if keyword in page_text:
                # Try to extract reference ID if present
                reference_id = self._extract_reference_id(page_text)
                return ConfirmationResult(
                    confirmed=True,
                    confirmation_type=ConfirmationType.MESSAGE,
                    confirmation_text=f"Found confirmation keyword: '{keyword}'",
                    reference_id=reference_id,
                    evidence=evidence,
                )

        # 2. Check URL for redirect to confirmation/thank-you page
        current_url = str(getattr(page, "url", "") or "").lower()
        if any(term in current_url for term in ["thank", "confirm", "success", "submitted", "receipt", "track"]):
            return ConfirmationResult(
                confirmed=True,
                confirmation_type=ConfirmationType.REDIRECT,
                redirect_url=current_url,
                evidence=evidence,
            )

        # 3. Check for reference ID elements on page
        reference_id = self._find_reference_id_element(page)
        if reference_id:
            return ConfirmationResult(
                confirmed=True,
                confirmation_type=ConfirmationType.REFERENCE_ID,
                reference_id=reference_id,
                evidence=evidence,
            )

        # 4. Check for DOM transition indicators (form removed, success div shown)
        dom_confirmed = self._check_dom_transition(page)
        if dom_confirmed:
            return ConfirmationResult(
                confirmed=True,
                confirmation_type=ConfirmationType.DOM_TRANSITION,
                confirmation_text="DOM transition detected (form hidden/success shown)",
                evidence=evidence,
            )

        # 5. Check for block/closed signals
        if any(keyword in page_text for keyword in self.BLOCK_KEYWORDS):
            return ConfirmationResult(
                confirmed=False,
                evidence={**evidence, "blocked": True, "reason": "CAPTCHA/anti-bot detected"},
            )

        if any(keyword in page_text for keyword in self.CLOSED_KEYWORDS):
            return ConfirmationResult(
                confirmed=False,
                evidence={**evidence, "closed": True, "reason": "Posting closed/expired"},
            )

        return ConfirmationResult(
            confirmed=False,
            evidence=evidence,
        )

    def _extract_reference_id(self, text: str) -> str | None:
        """Extract reference/confirmation ID from text."""
        import re
        patterns = [
            r"(?:reference|confirmation|requisition|tracking)[\s:#]*([A-Z0-9\-]{6,})",
            r"(?:id|number)[\s:#]*([A-Z0-9]{8,})",
            r"\b([A-Z]{2,4}\-\d{6,})\b",  # REQ-123456
            r"\b(ref|REF)[\s:#\-]*([A-Z0-9\-]{4,})\b",  # ref-12345 or REF:12345
        ]
        for pattern in patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                # For ref pattern, return the full match
                if pattern.startswith(r"\b(ref|REF)"):
                    return match.group(0).upper()
                # For reference/confirmation/requisition/tracking pattern, return group 1
                if pattern.startswith(r"(?:reference"):
                    return match.group(1).upper()
                return match.group(1).upper()
        return None

    def _find_reference_id_element(self, page) -> str | None:
        """Find reference ID in page elements."""
        selectors = [
            "[data-confirmation-id]",
            "[data-reference-id]",
            ".confirmation-number",
            ".reference-id",
            ".application-id",
            "#confirmation-id",
            "#reference-id",
            "span:has-text('Reference')",
            "div:has-text('Confirmation')",
        ]
        for selector in selectors:
            try:
                loc = page.locator(selector).first
                if loc.count() > 0:
                    text = loc.inner_text()
                    if text and len(text.strip()) > 3:
                        return text.strip()
            except Exception:
                continue
        return None

    def _check_dom_transition(self, page) -> bool:
        """Check for DOM changes indicating successful submission."""
        try:
            # Form should be hidden or removed
            form_count = page.locator("form").count()
            # Success message container should be visible
            success_selectors = [
                ".success-message",
                ".confirmation-message",
                ".application-success",
                "[data-testid='success']",
                "div:has-text('submitted')",
                "div:has-text('received')",
            ]
            for selector in success_selectors:
                if page.locator(selector).count() > 0:
                    return True
            # If form is gone and we have content, likely submitted
            if form_count == 0 and len(page_text := (page.content() or "")) > 500:
                return True
        except Exception:
            pass
        return False

    def record_confirmation(
        self,
        application: Application,
        job_posting: JobPosting,
        result: ConfirmationResult,
    ) -> SubmissionConfirmation:
        """Record a confirmed submission with evidence."""
        # Extract requisition ID from job posting or confirmation
        requisition_id = getattr(job_posting, "external_id", None)
        if not requisition_id and result.reference_id:
            requisition_id = result.reference_id

        confirmation = SubmissionConfirmation(
            application_id=application.id,
            job_posting_id=job_posting.id,
            employer=job_posting.company,
            requisition_id=requisition_id,
            normalized_url=job_posting.url,
            confirmation_type=result.confirmation_type.value if result.confirmation_type else "unknown",
            confirmation_text=result.confirmation_text,
            reference_id=result.reference_id,
            redirect_url=result.redirect_url,
            raw_evidence_json=json.dumps(result.evidence or {}),
        )
        self.db.add(confirmation)
        self.db.commit()
        self.db.refresh(confirmation)

        # Update application status if it's a real ORM object (has _sa_instance_state)
        if hasattr(application, '_sa_instance_state'):
            application.status = "applied"
            application.submitted_at = datetime.utcnow()
            self.db.add(application)
            self.db.commit()

        logger.info(f"Recorded confirmation for application {application.id}: {result.confirmation_type}")
        return confirmation

    def is_duplicate(self, employer: str, requisition_id: str | None, normalized_url: str) -> bool:
        """Check if application already submitted for this employer+requisition."""
        if requisition_id:
            existing = self.db.execute(
                select(SubmissionConfirmation).where(
                    SubmissionConfirmation.employer.ilike(employer),
                    SubmissionConfirmation.requisition_id == requisition_id,
                )
            ).scalars().first()
        else:
            existing = self.db.execute(
                select(SubmissionConfirmation).where(
                    SubmissionConfirmation.employer.ilike(employer),
                    SubmissionConfirmation.normalized_url == normalized_url,
                )
            ).scalars().first()
        return existing is not None

    # ------------------------------------------------------------------ Failure Tracking & Retry

    def classify_error(self, error: Exception | str, page=None) -> ErrorType:
        """Classify error into type for retry logic."""
        error_text = str(error).lower()

        if page:
            page_text = (page.content() or "").lower()
        else:
            page_text = ""

        # Check for specific blocker signals first
        if any(kw in page_text for kw in self.CAPTCHA_KEYWORDS):
            return ErrorType.CAPTCHA
        if "captcha" in error_text or "unusual traffic" in page_text:
            return ErrorType.CAPTCHA

        if "mfa" in error_text or "multi-factor" in error_text or "two-factor" in error_text:
            return ErrorType.MFA

        if "session expired" in error_text or "login required" in error_text or "unauthorized" in error_text:
            return ErrorType.EXPIRED_SESSION

        if "closed" in page_text or "expired" in page_text or "no longer accepting" in page_text:
            return ErrorType.CLOSED

        if "timeout" in error_text or "timed out" in error_text:
            return ErrorType.TIMEOUT

        if "429" in error_text or "too many requests" in error_text or "rate limit" in error_text:
            return ErrorType.RATE_LIMIT

        if "network" in error_text or "connection" in error_text or "dns" in error_text:
            return ErrorType.NETWORK

        if "selector" in error_text or "element not found" in error_text or "no such element" in error_text:
            return ErrorType.SELECTOR

        return ErrorType.UNKNOWN

    def get_or_create_failure_log(
        self,
        platform: str,
        error_type: ErrorType,
        selector_or_field: str | None,
        error_message: str,
    ) -> FailureLog:
        """Get existing failure log or create new one."""
        stmt = select(FailureLog).where(
            FailureLog.platform == platform,
            FailureLog.error_type == error_type.value,
            FailureLog.selector_or_field == (selector_or_field or ""),
        )
        existing = self.db.execute(stmt).scalars().first()

        if existing:
            existing.error_message = error_message
            existing.last_attempt_at = datetime.utcnow()
            existing.retry_count += 1
            self.db.add(existing)
            self.db.commit()
            self.db.refresh(existing)
            return existing

        # Determine if transient
        is_transient = error_type in TRANSIENT_ERRORS

        # Set max retries based on error type
        if error_type in TRANSIENT_ERRORS:
            max_retries = self.MAX_RETRIES_TRANSIENT
        elif error_type in SELECTOR_ERRORS:
            max_retries = self.MAX_RETRIES_SELECTOR
        else:
            max_retries = self.MAX_RETRIES_BLOCKER

        failure = FailureLog(
            platform=platform,
            error_type=error_type.value,
            selector_or_field=selector_or_field,
            error_message=error_message,
            is_transient=is_transient,
            max_retries=max_retries,
            retry_count=1,
        )
        self.db.add(failure)
        self.db.commit()
        self.db.refresh(failure)
        return failure

    def should_retry(self, failure: FailureLog) -> RetryDecision:
        """Decide whether to retry based on failure history."""
        # Already resolved
        if failure.resolved_at:
            return RetryDecision(should_retry=False, reason="Already resolved")

        # In cooldown
        if failure.is_in_cooldown:
            return RetryDecision(
                should_retry=False,
                reason=f"In cooldown until {failure.cooldown_until}",
            )

        # Exceeded max retries
        if failure.retry_count > failure.max_retries:
            return RetryDecision(
                should_retry=False,
                reason=f"Max retries ({failure.max_retries}) exceeded",
            )

        # Calculate delay with exponential backoff + jitter
        base_delay = self.BASE_DELAY_SECONDS * (self.COOLDOWN_MULTIPLIER ** (failure.retry_count - 1))
        delay = min(base_delay + random.uniform(0, base_delay * 0.1), self.MAX_DELAY_SECONDS)

        # Set cooldown
        failure.cooldown_until = datetime.utcnow() + timedelta(seconds=delay)
        self.db.add(failure)
        self.db.commit()

        return RetryDecision(
            should_retry=True,
            delay_seconds=delay,
            reason=f"Retry {failure.retry_count}/{failure.max_retries} after {delay:.1f}s",
            is_transient=failure.is_transient,
        )

    def mark_failure_resolved(self, failure: FailureLog) -> None:
        """Mark a failure as resolved (e.g., after successful submission)."""
        failure.resolved_at = datetime.utcnow()
        self.db.add(failure)
        self.db.commit()

    def record_failure(
        self,
        platform: str,
        error: Exception | str,
        selector_or_field: str | None = None,
        page=None,
    ) -> tuple[FailureLog, RetryDecision]:
        """Record a failure and get retry decision."""
        error_type = self.classify_error(error, page)
        failure = self.get_or_create_failure_log(
            platform=platform,
            error_type=error_type,
            selector_or_field=selector_or_field,
            error_message=str(error),
        )
        decision = self.should_retry(failure)
        return failure, decision

    # ------------------------------------------------------------------ Selector Cache

    def get_cached_selector(self, platform: str, selector_key: str) -> str | None:
        """Get a cached selector that has proven to work."""
        stmt = select(AdapterSelectorCache).where(
            AdapterSelectorCache.platform == platform,
            AdapterSelectorCache.selector_key == selector_key,
        ).order_by(AdapterSelectorCache.confidence.desc(), AdapterSelectorCache.success_count.desc())

        result = self.db.execute(stmt).scalars().first()
        if result and result.confidence >= 0.6:
            result.last_used_at = datetime.utcnow()
            self.db.add(result)
            self.db.commit()
            return result.selector_value
        return None

    def cache_selector(
        self,
        platform: str,
        selector_key: str,
        selector_value: str,
        field_type: str = "input",
        success: bool = True,
    ) -> None:
        """Cache a selector, updating success/failure counts."""
        stmt = select(AdapterSelectorCache).where(
            AdapterSelectorCache.platform == platform,
            AdapterSelectorCache.selector_key == selector_key,
            AdapterSelectorCache.selector_value == selector_value,
        )
        existing = self.db.execute(stmt).scalars().first()

        if existing:
            if success:
                existing.success_count += 1
            else:
                existing.failure_count += 1
            # Update confidence based on success rate
            total = existing.success_count + existing.failure_count
            existing.confidence = existing.success_count / total if total > 0 else 0.5
            existing.last_used_at = datetime.utcnow()
            self.db.add(existing)
        else:
            cache = AdapterSelectorCache(
                platform=platform,
                selector_key=selector_key,
                selector_value=selector_value,
                field_type=field_type,
                confidence=1.0 if success else 0.3,
                success_count=1 if success else 0,
                failure_count=0 if success else 1,
            )
            self.db.add(cache)
        self.db.commit()

    def get_common_selectors(self, selector_key: str) -> list[str]:
        """Get selectors that work across platforms (from 'common' namespace)."""
        stmt = select(AdapterSelectorCache).where(
            AdapterSelectorCache.platform == "common",
            AdapterSelectorCache.selector_key == selector_key,
        ).order_by(AdapterSelectorCache.confidence.desc())
        results = self.db.execute(stmt).scalars().all()
        return [r.selector_value for r in results if r.confidence >= 0.7]

    def seed_common_selectors(self) -> None:
        """Seed common EN/FR/boolean selectors that work across platforms."""
        common_selectors = {
            "email": [
                "input[type='email']",
                "input[name*='email']",
                "input[autocomplete='email']",
            ],
            "first_name": [
                "input[name*='first_name']",
                "input[name*='firstName']",
                "input[autocomplete='given-name']",
            ],
            "last_name": [
                "input[name*='last_name']",
                "input[name*='lastName']",
                "input[autocomplete='family-name']",
            ],
            "phone": [
                "input[type='tel']",
                "input[name*='phone']",
                "input[autocomplete='tel']",
            ],
            "resume": [
                "input[type='file'][name*='resume']",
                "input[type='file'][name*='cv']",
                "input[type='file'][accept*='pdf']",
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
                "button:has-text('Envoyer')",
                "button:has-text('Soumettre')",
            ],
            "yes": [
                "input[value='Yes']",
                "input[value='Oui']",
                "option[value='true']",
                "option[value='yes']",
            ],
            "no": [
                "input[value='No']",
                "input[value='Non']",
                "option[value='false']",
                "option[value='no']",
            ],
        }

        for key, selectors in common_selectors.items():
            for sel in selectors:
                # Only add if not exists
                stmt = select(AdapterSelectorCache).where(
                    AdapterSelectorCache.platform == "common",
                    AdapterSelectorCache.selector_key == key,
                    AdapterSelectorCache.selector_value == sel,
                )
                if not self.db.execute(stmt).scalars().first():
                    cache = AdapterSelectorCache(
                        platform="common",
                        selector_key=key,
                        selector_value=sel,
                        field_type="input" if "input" in sel else ("textarea" if "textarea" in sel else "button"),
                        confidence=0.8,
                    )
                    self.db.add(cache)
        self.db.commit()


# Backward compatibility
CAPTCHA_KEYWORDS = ["captcha", "unusual traffic", "verify you are human"]


def create_submission_tracker(db: Session) -> SubmissionTracker:
    """Factory function for creating a SubmissionTracker."""
    return SubmissionTracker(db)