"""Failure Taxonomy and Root-Cause Diagnostic Intelligence.

Provides structured diagnostic classification for HunterXJob execution issues:
- Classifies errors across standardized failure categories.
- Scrubs PII, candidate facts, credentials, and sensitive tokens from diagnostics.
- Identifies whether an issue requires human intervention or is recurring.
- Purely observational: Never triggers automatic retries or mutates state.
"""
from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


class FailureCategory(str, Enum):
    ATS_IDENTIFICATION_FAILURE = "ats_identification_failure"
    NAVIGATION_FAILURE = "navigation_failure"
    PAGE_LOADING_TIMEOUT = "page_loading_timeout"
    MISSING_OR_CHANGED_SELECTOR = "missing_or_changed_selector"
    DYNAMIC_FIELD_FAILURE = "dynamic_field_failure"
    VALIDATION_FAILURE = "validation_failure"
    AUTHENTICATION_REQUIREMENT = "authentication_requirement"
    CAPTCHA_CHALLENGE = "captcha_challenge"
    FILE_UPLOAD_FAILURE = "file_upload_failure"
    NETWORK_FAILURE = "network_failure"
    FORM_SUBMISSION_UNCERTAINTY = "form_submission_uncertainty"
    CONFIRMATION_EVIDENCE_UNAVAILABLE = "confirmation_evidence_unavailable"
    UNSUPPORTED_APPLICATION_FEATURE = "unsupported_application_feature"
    UNEXPECTED_PLATFORM_BEHAVIOUR = "unexpected_platform_behaviour"


# PII & secret scrubbing patterns
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")
_URL_USERINFO_RE = re.compile(r"(https?://)([^/\s:@]+:[^/\s@]+)@", re.IGNORECASE)
_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_API_KEY_RE = re.compile(
    r"(?:api[_-]?key|apikey)\s*[=:]\s*['\"]?([^\s'\",;]{4,})['\"]?",
    re.IGNORECASE,
)
_SECRET_KV_RE = re.compile(
    r"(password|passwd|secret|token|client_secret|access_token|refresh_token)\s*[=:]\s*['\"]?([^\s'\",;]{4,})['\"]?",
    re.IGNORECASE,
)
_HEADER_SECRET_RE = re.compile(
    r"(?im)^(\s*(?:authorization|x-api-key|cookie|set-cookie)\s*:\s*)(.+)$",
)
_PROVIDER_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AIzaSy[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,})\b"
)
_SSN_SIN_RE = re.compile(r"\b(?:\d{3}[-\s]\d{3}[-\s]\d{3}|\d{3}[-\s]\d{2}[-\s]\d{4})\b")


def scrub_pii(text: Any) -> str:
    """Scrub candidate PII and credentials from error logs and diagnostic evidence."""
    if text is None:
        return ""
    scrubbed = str(text)
    if not scrubbed:
        return ""
    scrubbed = _URL_USERINFO_RE.sub(r"\1[REDACTED_CREDENTIALS]@", scrubbed)
    scrubbed = _BEARER_RE.sub("Bearer [REDACTED_TOKEN]", scrubbed)
    scrubbed = _API_KEY_RE.sub("api_key=[REDACTED_KEY]", scrubbed)
    scrubbed = _SECRET_KV_RE.sub(r"\1=[REDACTED_SECRET]", scrubbed)
    scrubbed = _HEADER_SECRET_RE.sub(r"\1[REDACTED_HEADER]", scrubbed)
    scrubbed = _PROVIDER_TOKEN_RE.sub("[REDACTED_TOKEN]", scrubbed)
    scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
    scrubbed = _PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
    scrubbed = _SSN_SIN_RE.sub("[REDACTED_ID]", scrubbed)
    return scrubbed


@dataclass(frozen=True)
class DiagnosticRecord:
    platform: str
    adapter_version: str
    stage: str
    category: FailureCategory
    summary: str
    scrubbed_detail: str
    http_status: int | None
    human_intervention_required: bool
    outcome_is_uncertain: bool
    timestamp: str

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["category"] = self.category.value
        return data


def classify_failure(
    raw_error: Any,
    *,
    platform: str = "generic",
    adapter_version: str = "2.0.0",
    stage: str = "unknown",
    http_status: int | None = None,
) -> DiagnosticRecord:
    """Classify a raw error message or exception into the standardized taxonomy."""
    raw_text = "" if raw_error is None else str(raw_error)
    error_lower = raw_text.lower()
    clean_error = scrub_pii(raw_text)

    # 1. CAPTCHA & Bot challenges
    if any(k in error_lower for k in ("captcha", "datadome", "cloudflare", "turnstile", "anti-bot", "challenge")):
        category = FailureCategory.CAPTCHA_CHALLENGE
        summary = "Interactive CAPTCHA or anti-bot challenge detected"
        human_req = True
        uncertain = True

    # 2. Authentication & MFA
    elif any(k in error_lower for k in ("login", "signin", "sign in", "mfa", "2fa", "password", "session expired")):
        category = FailureCategory.AUTHENTICATION_REQUIREMENT
        summary = "Candidate authentication or MFA required by employer portal"
        human_req = True
        uncertain = False

    # 3. Timeouts & Navigation
    elif any(k in error_lower for k in ("timeout", "timed out", "navigation timeout", "wait_for")):
        category = FailureCategory.PAGE_LOADING_TIMEOUT
        summary = "Page loading or element wait exceeded threshold"
        human_req = False
        uncertain = True

    # 4. Network & HTTP status
    elif http_status in {500, 502, 503, 504} or any(k in error_lower for k in ("connection error", "dns", "econnreset", "network")):
        category = FailureCategory.NETWORK_FAILURE
        summary = f"Network or upstream server error (HTTP {http_status or 'N/A'})"
        human_req = False
        uncertain = True

    # 5. Form validation errors
    elif any(k in error_lower for k in ("validation", "invalid value", "required field missing", "not listed option")):
        category = FailureCategory.VALIDATION_FAILURE
        summary = "Form field validation rejected submitted input"
        human_req = True
        uncertain = False

    # 6. Selectors and dynamic fields
    elif any(k in error_lower for k in ("selector", "locator", "not found", "element not visible")):
        category = FailureCategory.MISSING_OR_CHANGED_SELECTOR
        summary = "DOM selector failed to resolve candidate input or button"
        human_req = False
        uncertain = False

    # 7. File uploads
    elif any(k in error_lower for k in ("file", "resume upload", "attachment", "pdf")):
        category = FailureCategory.FILE_UPLOAD_FAILURE
        summary = "File attachment or upload input failed"
        human_req = False
        uncertain = False

    # 8. Confirmation evidence
    elif any(k in error_lower for k in ("confirmation", "uncertain outcome", "receipt")):
        category = FailureCategory.CONFIRMATION_EVIDENCE_UNAVAILABLE
        summary = "Submission confirmation banner or candidate ID could not be verified"
        human_req = True
        uncertain = True

    else:
        category = FailureCategory.UNEXPECTED_PLATFORM_BEHAVIOUR
        summary = "Unexpected error encountered during application processing"
        human_req = False
        uncertain = True

    return DiagnosticRecord(
        platform=platform,
        adapter_version=adapter_version,
        stage=stage,
        category=category,
        summary=summary,
        scrubbed_detail=clean_error[:500],
        http_status=http_status,
        human_intervention_required=human_req,
        outcome_is_uncertain=uncertain,
        timestamp=datetime.now(UTC).isoformat(),
    )
