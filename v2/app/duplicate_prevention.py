"""Pre-launch and pre-submit duplicate prevention contracts.

Wraps the canonical ``duplicate_guard`` with explicit boundary checks and adds
a durable ``ApplicationAttempt`` claim-state guard at the final submit
boundary.  A claimed, submitted, confirmed, blocked, or uncertain attempt is
never silently retried.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.dedup import duplicate_guard
from app.models import ApplicationAttempt, Job

PRE_SUBMIT_BLOCKING_CLAIM_STATES = frozenset({
    "claimed",
    "submitted",
    "confirmed",
    "blocked",
    "unknown",
    "submission_unknown",
})

REASON_PRE_LAUNCH_CLEAR = "DUPLICATE_PRE_LAUNCH_CLEAR"
REASON_PRE_LAUNCH_BLOCKED = "DUPLICATE_PRE_LAUNCH_BLOCKED"
REASON_PRE_SUBMIT_CLEAR = "DUPLICATE_PRE_SUBMIT_CLEAR"
REASON_PRE_SUBMIT_BLOCKED = "DUPLICATE_PRE_SUBMIT_BLOCKED"
REASON_ATTEMPT_CLAIM_BLOCKED = "DUPLICATE_ATTEMPT_CLAIM_BLOCKED"


@dataclass(frozen=True, slots=True)
class DuplicateDecision:
    boundary: str
    allowed: bool
    reason_code: str
    detail: str
    operator_state: str

    def as_dict(self) -> dict[str, object]:
        return {
            "boundary": self.boundary,
            "allowed": self.allowed,
            "reason_code": self.reason_code,
            "detail": self.detail,
            "operator_state": self.operator_state,
        }


def pre_launch_duplicate_check(db: Session, job: Job) -> DuplicateDecision:
    """Block preparing or dry-running a linked/already-handled duplicate posting."""
    detail = duplicate_guard(db, job, "prepare") or duplicate_guard(db, job, "dry_run")
    if detail:
        return DuplicateDecision(
            boundary="pre_launch",
            allowed=False,
            reason_code=REASON_PRE_LAUNCH_BLOCKED,
            detail=detail,
            operator_state="duplicate_pre_launch_blocked",
        )
    return DuplicateDecision(
        boundary="pre_launch",
        allowed=True,
        reason_code=REASON_PRE_LAUNCH_CLEAR,
        detail="",
        operator_state="ready_for_launch",
    )


def pre_submit_duplicate_check(
    db: Session,
    job: Job,
    *,
    application_id: str | None = None,
) -> DuplicateDecision:
    """Block the submit boundary for duplicates, prior submissions, and uncertain attempts."""
    detail = duplicate_guard(db, job, "submit")
    if detail:
        return DuplicateDecision(
            boundary="pre_submit",
            allowed=False,
            reason_code=REASON_PRE_SUBMIT_BLOCKED,
            detail=detail,
            operator_state="duplicate_pre_submit_blocked",
        )

    query = select(ApplicationAttempt).where(
        ApplicationAttempt.job_id == job.id,
        ApplicationAttempt.claim_state.in_(tuple(PRE_SUBMIT_BLOCKING_CLAIM_STATES)),
    )
    if application_id is not None:
        query = query.where(ApplicationAttempt.application_id == application_id)
    attempt = db.execute(query.limit(1)).scalars().first()
    if attempt is not None:
        return DuplicateDecision(
            boundary="pre_submit",
            allowed=False,
            reason_code=REASON_ATTEMPT_CLAIM_BLOCKED,
            detail=(
                f"application attempt {attempt.attempt_key} is already in state "
                f"{attempt.claim_state}; refusing to submit again"
            ),
            operator_state="duplicate_attempt_claim_blocked",
        )

    return DuplicateDecision(
        boundary="pre_submit",
        allowed=True,
        reason_code=REASON_PRE_SUBMIT_CLEAR,
        detail="",
        operator_state="ready_for_submit",
    )


__all__ = [
    "PRE_SUBMIT_BLOCKING_CLAIM_STATES",
    "DuplicateDecision",
    "pre_launch_duplicate_check",
    "pre_submit_duplicate_check",
]
