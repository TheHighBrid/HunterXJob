"""Strong confirmation-evidence contracts and independent outcome review.

Safety invariants:
* A submit click or URL change alone never confirms a submission.
* Explicit confirmation text, an employer receipt ID, or an independently
  received confirmation email bound to the expected posting can confirm.
* Negative signals or conflicting independent signals stay
  ``submission_uncertain`` and require manual review.
* Uncertain outcomes are never auto-retried.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum

from app.evidence import (
    CONFIRMATION_MARKERS,
    has_negative_confirmation_signal,
    is_confirmation_url,
)


class EvidenceSignalKind(str, Enum):
    SUBMIT_CLICK = "submit_click"
    URL_CHANGE = "url_change"
    CONFIRMATION_TEXT = "confirmation_text"
    CONFIRMATION_EMAIL = "confirmation_email"
    RECEIPT_ID = "receipt_id"
    SCREENSHOT_HASH = "screenshot_hash"
    VALIDATION_ERROR = "validation_error"


class ConfirmationStatus(str, Enum):
    CONFIRMED = "confirmed"
    SUBMISSION_UNCERTAIN = "submission_uncertain"
    CONFIRMED_NON_SUBMISSION = "confirmed_non_submission"


class ConfirmationStrength(str, Enum):
    STRONG = "strong"
    INFERRED = "inferred"
    INSUFFICIENT = "insufficient"


REASON_CONFIRMED = "CONFIRMATION_CONFIRMED"
REASON_SUBMIT_CLICK_ONLY = "CONFIRMATION_SUBMIT_CLICK_ONLY"
REASON_URL_CHANGE_ONLY = "CONFIRMATION_URL_CHANGE_ONLY"
REASON_CORROBORATION_ONLY = "CONFIRMATION_CORROBORATION_ONLY"
REASON_NO_EVIDENCE = "CONFIRMATION_NO_EVIDENCE"
REASON_CONFLICT = "CONFIRMATION_CONFLICTING_EVIDENCE"
REASON_JOB_MISMATCH = "CONFIRMATION_JOB_IDENTITY_MISMATCH"
REASON_JOB_UNBOUND = "CONFIRMATION_JOB_UNBOUND"
REASON_NON_SUBMISSION = "CONFIRMATION_NON_SUBMISSION_EVIDENCE"
REASON_TEXT_NO_MARKER = "CONFIRMATION_TEXT_NO_MARKER"

_OPERATOR_STATES = {
    REASON_CONFIRMED: "submission_confirmed",
    REASON_SUBMIT_CLICK_ONLY: "submission_uncertain_review",
    REASON_URL_CHANGE_ONLY: "submission_uncertain_review",
    REASON_CORROBORATION_ONLY: "submission_uncertain_review",
    REASON_NO_EVIDENCE: "submission_uncertain_review",
    REASON_CONFLICT: "submission_uncertain_conflict_review",
    REASON_JOB_MISMATCH: "submission_uncertain_identity_mismatch",
    REASON_JOB_UNBOUND: "submission_uncertain_job_unbound",
    REASON_NON_SUBMISSION: "submission_non_submission_review",
    REASON_TEXT_NO_MARKER: "submission_uncertain_review",
}

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class ConfirmationSignal:
    kind: EvidenceSignalKind
    source: str = "browser_dom"
    text: str | None = None
    receipt_id: str | None = None
    final_url: str | None = None
    job_id: str | None = None
    screenshot_sha256: str | None = None
    captured_at: str | None = None


@dataclass(frozen=True, slots=True)
class SignalAssessment:
    kind: EvidenceSignalKind
    source: str
    qualifies_primary: bool
    negative: bool
    job_mismatch: bool
    job_unbound: bool
    reason_code: str


@dataclass(frozen=True, slots=True)
class ConfirmationReview:
    status: ConfirmationStatus
    strength: ConfirmationStrength
    reason_code: str
    operator_state: str
    retry_allowed: bool = False
    requires_manual_review: bool = False
    independent_source_count: int = 0
    primary_signal_count: int = 0
    assessments: tuple[SignalAssessment, ...] = ()
    reviewed_at: str = ""

    @property
    def confirmed(self) -> bool:
        return self.status is ConfirmationStatus.CONFIRMED

    @property
    def preserve_submission_uncertain(self) -> bool:
        return self.status is ConfirmationStatus.SUBMISSION_UNCERTAIN

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "strength": self.strength.value,
            "reason_code": self.reason_code,
            "operator_state": self.operator_state,
            "retry_allowed": self.retry_allowed,
            "requires_manual_review": self.requires_manual_review,
            "independent_source_count": self.independent_source_count,
            "primary_signal_count": self.primary_signal_count,
        }


def _has_confirmation_marker(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in CONFIRMATION_MARKERS)


def _job_matches(signal: ConfirmationSignal, expected_job_id: str | None) -> tuple[bool, bool]:
    if not expected_job_id:
        return True, False
    provided = (signal.job_id or "").strip()
    if not provided:
        return False, True
    return provided == expected_job_id, False


def classify_confirmation_signal(
    signal: ConfirmationSignal,
    *,
    expected_job_id: str | None = None,
) -> SignalAssessment:
    kind = signal.kind
    source = (signal.source or "").strip().lower() or "unknown"
    job_matches, job_unbound = _job_matches(signal, expected_job_id)
    job_mismatch = not job_matches and not job_unbound

    if kind is EvidenceSignalKind.SUBMIT_CLICK:
        return SignalAssessment(kind, source, False, False, False, False, REASON_SUBMIT_CLICK_ONLY)
    if kind is EvidenceSignalKind.URL_CHANGE:
        reason = REASON_URL_CHANGE_ONLY
        if not is_confirmation_url(signal.final_url):
            reason = REASON_URL_CHANGE_ONLY
        return SignalAssessment(kind, source, False, False, False, False, reason)
    if kind is EvidenceSignalKind.SCREENSHOT_HASH:
        valid_hash = bool(_SHA256_RE.match((signal.screenshot_sha256 or "").strip().lower()))
        reason = REASON_CORROBORATION_ONLY if valid_hash else REASON_NO_EVIDENCE
        return SignalAssessment(kind, source, False, False, False, False, reason)
    if kind is EvidenceSignalKind.VALIDATION_ERROR:
        return SignalAssessment(kind, source, False, True, False, False, REASON_NON_SUBMISSION)

    if kind in {EvidenceSignalKind.CONFIRMATION_TEXT, EvidenceSignalKind.CONFIRMATION_EMAIL}:
        text = signal.text or ""
        if has_negative_confirmation_signal(text):
            return SignalAssessment(kind, source, False, True, False, False, REASON_NON_SUBMISSION)
        if not _has_confirmation_marker(text):
            return SignalAssessment(kind, source, False, False, False, False, REASON_TEXT_NO_MARKER)
        if job_mismatch:
            return SignalAssessment(kind, source, False, False, True, False, REASON_JOB_MISMATCH)
        if kind is EvidenceSignalKind.CONFIRMATION_EMAIL:
            independent_source = source == "inbound_email"
            if not independent_source:
                return SignalAssessment(kind, source, False, False, False, False, REASON_NO_EVIDENCE)
            if job_unbound:
                return SignalAssessment(kind, source, False, False, False, True, REASON_JOB_UNBOUND)
        return SignalAssessment(kind, source, True, False, False, False, REASON_CONFIRMED)

    if kind is EvidenceSignalKind.RECEIPT_ID:
        receipt = (signal.receipt_id or "").strip()
        if not receipt:
            return SignalAssessment(kind, source, False, False, False, False, REASON_NO_EVIDENCE)
        if job_mismatch:
            return SignalAssessment(kind, source, False, False, True, False, REASON_JOB_MISMATCH)
        if job_unbound:
            return SignalAssessment(kind, source, False, False, False, True, REASON_JOB_UNBOUND)
        return SignalAssessment(kind, source, True, False, False, False, REASON_CONFIRMED)

    return SignalAssessment(kind, source, False, False, False, False, REASON_NO_EVIDENCE)


def review_confirmation_evidence(
    signals: list[ConfirmationSignal] | tuple[ConfirmationSignal, ...],
    *,
    expected_job_id: str | None = None,
    platform: str = "",
    reviewed_at: str | None = None,
) -> ConfirmationReview:
    """Independently classify all signals and return a fail-closed outcome."""
    assessments = [
        classify_confirmation_signal(signal, expected_job_id=expected_job_id)
        for signal in signals
    ]
    timestamp = reviewed_at or datetime.now(UTC).isoformat()

    job_mismatch = any(item.job_mismatch for item in assessments)
    job_unbound = any(item.job_unbound for item in assessments)
    negative = any(item.negative for item in assessments)
    primary = [item for item in assessments if item.qualifies_primary]
    sources = {item.source for item in primary}

    def _review(
        status: ConfirmationStatus,
        strength: ConfirmationStrength,
        reason: str,
        *,
        manual: bool,
    ) -> ConfirmationReview:
        return ConfirmationReview(
            status=status,
            strength=strength,
            reason_code=reason,
            operator_state=_OPERATOR_STATES.get(reason, "submission_uncertain_review"),
            retry_allowed=False,
            requires_manual_review=manual,
            independent_source_count=len(sources),
            primary_signal_count=len(primary),
            assessments=tuple(assessments),
            reviewed_at=timestamp,
        )

    if job_mismatch:
        return _review(ConfirmationStatus.SUBMISSION_UNCERTAIN, ConfirmationStrength.INSUFFICIENT, REASON_JOB_MISMATCH, manual=True)
    if job_unbound:
        return _review(ConfirmationStatus.SUBMISSION_UNCERTAIN, ConfirmationStrength.INSUFFICIENT, REASON_JOB_UNBOUND, manual=True)
    if negative and primary:
        return _review(ConfirmationStatus.SUBMISSION_UNCERTAIN, ConfirmationStrength.INSUFFICIENT, REASON_CONFLICT, manual=True)
    if negative:
        return _review(ConfirmationStatus.CONFIRMED_NON_SUBMISSION, ConfirmationStrength.INSUFFICIENT, REASON_NON_SUBMISSION, manual=False)
    if not primary:
        if any(item.kind is EvidenceSignalKind.SUBMIT_CLICK for item in assessments):
            reason = REASON_SUBMIT_CLICK_ONLY
        elif any(item.kind is EvidenceSignalKind.URL_CHANGE for item in assessments):
            reason = REASON_URL_CHANGE_ONLY
        elif any(item.kind is EvidenceSignalKind.SCREENSHOT_HASH for item in assessments):
            reason = REASON_CORROBORATION_ONLY
        elif any(item.kind is EvidenceSignalKind.CONFIRMATION_TEXT for item in assessments):
            reason = REASON_TEXT_NO_MARKER
        else:
            reason = REASON_NO_EVIDENCE
        return _review(ConfirmationStatus.SUBMISSION_UNCERTAIN, ConfirmationStrength.INSUFFICIENT, reason, manual=True)

    strong = len(sources) >= 2 or any(
        item.kind in {EvidenceSignalKind.RECEIPT_ID, EvidenceSignalKind.CONFIRMATION_EMAIL}
        for item in primary
    )
    return _review(
        ConfirmationStatus.CONFIRMED,
        ConfirmationStrength.STRONG if strong else ConfirmationStrength.INFERRED,
        REASON_CONFIRMED,
        manual=False,
    )


def stage_for_confirmation_review(review: ConfirmationReview) -> str:
    """Map a review outcome to the pipeline stage without inventing confirmation."""
    if review.status is ConfirmationStatus.CONFIRMED:
        return "submitted"
    if review.status is ConfirmationStatus.CONFIRMED_NON_SUBMISSION:
        return "needs_review"
    return "submission_uncertain"


def preserve_submission_uncertain(current_stage: str, review: ConfirmationReview) -> str:
    """Never downgrade an uncertain final submit; only strong confirmation advances."""
    if current_stage in {"submission_uncertain", "submission_unknown"}:
        if review.status is ConfirmationStatus.CONFIRMED:
            return "submitted"
        return "submission_uncertain"
    return stage_for_confirmation_review(review)


__all__ = [
    "ConfirmationReview",
    "ConfirmationSignal",
    "ConfirmationStatus",
    "ConfirmationStrength",
    "EvidenceSignalKind",
    "SignalAssessment",
    "classify_confirmation_signal",
    "preserve_submission_uncertain",
    "review_confirmation_evidence",
    "stage_for_confirmation_review",
]
