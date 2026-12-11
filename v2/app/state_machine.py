from __future__ import annotations

from app.models import PipelineStage

ALLOWED: dict[str, frozenset[str]] = {
    PipelineStage.discovered.value: frozenset({
        PipelineStage.normalized.value,
        PipelineStage.eligible.value,
        PipelineStage.review.value,
        PipelineStage.rejected.value,
        PipelineStage.failed.value,
    }),
    PipelineStage.normalized.value: frozenset({
        PipelineStage.eligible.value,
        PipelineStage.review.value,
        PipelineStage.rejected.value,
        PipelineStage.failed.value,
    }),
    PipelineStage.eligible.value: frozenset({
        PipelineStage.scored.value,
        PipelineStage.review.value,
        PipelineStage.rejected.value,
        PipelineStage.failed.value,
    }),
    PipelineStage.review.value: frozenset({
        PipelineStage.eligible.value,
        PipelineStage.shortlisted.value,
        PipelineStage.rejected.value,
        PipelineStage.needs_review.value,
    }),
    PipelineStage.scored.value: frozenset({
        PipelineStage.shortlisted.value,
        PipelineStage.rejected.value,
        PipelineStage.review.value,
        # v2: scored jobs proceed to ranking
        PipelineStage.ranked.value,
    }),
    PipelineStage.ranked.value: frozenset({
        PipelineStage.drafted.value,
        PipelineStage.rejected.value,
        PipelineStage.review.value,
        PipelineStage.failed.value,
    }),
    PipelineStage.shortlisted.value: frozenset({
        PipelineStage.approved.value,
        PipelineStage.preparing.value,
        PipelineStage.materials_generated.value,
        PipelineStage.rejected.value,
        PipelineStage.withdrawn.value,
    }),
    PipelineStage.approved.value: frozenset({
        PipelineStage.preparing.value,
        PipelineStage.drafted.value,
        PipelineStage.materials_generated.value,
        PipelineStage.ready_to_apply.value,
        PipelineStage.withdrawn.value,
    }),
    PipelineStage.preparing.value: frozenset({
        PipelineStage.materials_generated.value,
        PipelineStage.drafted.value,
        PipelineStage.failed.value,
        PipelineStage.needs_review.value,
    }),
    PipelineStage.drafted.value: frozenset({
        PipelineStage.ready_review.value,
        PipelineStage.needs_review.value,
        PipelineStage.failed.value,
        PipelineStage.rejected.value,
    }),
    PipelineStage.materials_generated.value: frozenset({
        PipelineStage.materials_reviewed.value,
        PipelineStage.ready_to_apply.value,
        PipelineStage.needs_review.value,
        PipelineStage.failed.value,
    }),
    PipelineStage.materials_reviewed.value: frozenset({
        PipelineStage.ready_to_apply.value,
        PipelineStage.needs_review.value,
        PipelineStage.withdrawn.value,
    }),
    PipelineStage.ready_to_apply.value: frozenset({
        PipelineStage.applying.value,
        PipelineStage.ready_review.value,
        PipelineStage.needs_review.value,
        PipelineStage.withdrawn.value,
    }),
    # v2: ready_review is the final gate before submit_pending
    PipelineStage.ready_review.value: frozenset({
        PipelineStage.submit_pending.value,
        PipelineStage.needs_review.value,
        PipelineStage.rejected.value,
        PipelineStage.withdrawn.value,
    }),
    PipelineStage.applying.value: frozenset({
        PipelineStage.form_filled.value,
        PipelineStage.validated.value,
        PipelineStage.needs_review.value,
        PipelineStage.failed.value,
        PipelineStage.submission_uncertain.value,
        PipelineStage.submitted.value,
    }),
    PipelineStage.form_filled.value: frozenset({
        PipelineStage.validated.value,
        PipelineStage.needs_review.value,
        PipelineStage.failed.value,
    }),
    PipelineStage.validated.value: frozenset({
        PipelineStage.submitted.value,
        PipelineStage.submission_uncertain.value,
        PipelineStage.needs_review.value,
        PipelineStage.ready_to_apply.value,
        # v2: validated jobs proceed to ready_review before submission
        PipelineStage.ready_review.value,
    }),
    PipelineStage.needs_review.value: frozenset({
        PipelineStage.applying.value,
        PipelineStage.ready_to_apply.value,
        PipelineStage.ready_review.value,
        PipelineStage.rejected.value,
        PipelineStage.withdrawn.value,
        PipelineStage.failed.value,
        PipelineStage.submission_uncertain.value,
    }),
    # v2: submit_pending = awaiting owner confirmation or portal action
    PipelineStage.submit_pending.value: frozenset({
        PipelineStage.submitted.value,
        PipelineStage.submission_unknown.value,
        PipelineStage.confirmed.value,
        PipelineStage.needs_review.value,
        PipelineStage.failed.value,
        PipelineStage.blocked.value,
    }),
    PipelineStage.submission_uncertain.value: frozenset({
        PipelineStage.submitted.value,
        PipelineStage.confirmed.value,
        PipelineStage.ready_to_apply.value,
        PipelineStage.needs_review.value,
        PipelineStage.failed.value,
        PipelineStage.withdrawn.value,
    }),
    # v2: submission_unknown = submit boundary crossed but receipt not confirmed
    PipelineStage.submission_unknown.value: frozenset({
        PipelineStage.confirmed.value,
        PipelineStage.submission_uncertain.value,
        PipelineStage.needs_review.value,
        PipelineStage.blocked.value,
    }),
    PipelineStage.submitted.value: frozenset({
        PipelineStage.confirmed.value,
        PipelineStage.submission_uncertain.value,
        PipelineStage.needs_review.value,
    }),
    PipelineStage.confirmed.value: frozenset(),
    # v2: blocked = circuit breaker, unrecoverable error, or owner hold
    PipelineStage.blocked.value: frozenset({
        PipelineStage.ready_review.value,
        PipelineStage.needs_review.value,
    }),
    PipelineStage.rejected.value: frozenset(),
    PipelineStage.withdrawn.value: frozenset(),
    PipelineStage.failed.value: frozenset({
        PipelineStage.ready_to_apply.value,
        PipelineStage.preparing.value,
        PipelineStage.needs_review.value,
    }),
    PipelineStage.duplicate.value: frozenset(),
    PipelineStage.closed.value: frozenset(),
}


# Duplicate links and closed postings (see app.dedup and app.job_liveness).
# Neither is reachable from an in-flight or submission stage.
_DEDUP_SOURCES = (
    PipelineStage.discovered, PipelineStage.normalized, PipelineStage.eligible, PipelineStage.review,
    PipelineStage.scored, PipelineStage.ranked, PipelineStage.shortlisted, PipelineStage.approved,
    PipelineStage.preparing, PipelineStage.drafted, PipelineStage.materials_generated,
    PipelineStage.materials_reviewed, PipelineStage.ready_to_apply, PipelineStage.ready_review,
    PipelineStage.needs_review, PipelineStage.failed,
)
_CLOSE_SOURCES = (*_DEDUP_SOURCES, PipelineStage.validated, PipelineStage.duplicate, PipelineStage.submission_uncertain,
                  PipelineStage.submit_pending, PipelineStage.submission_unknown)

for _stage in _DEDUP_SOURCES:
    ALLOWED[_stage.value] = ALLOWED[_stage.value] | {PipelineStage.duplicate.value}
for _stage in _CLOSE_SOURCES:
    ALLOWED[_stage.value] = ALLOWED.get(_stage.value, frozenset()) | {PipelineStage.closed.value, PipelineStage.withdrawn.value}
# The owner can unlink a duplicate (re-gated from scratch); a closed posting
# that a later definitive check finds live again is reopened the same way.
ALLOWED[PipelineStage.duplicate.value] = ALLOWED[PipelineStage.duplicate.value] | {PipelineStage.discovered.value}
ALLOWED[PipelineStage.closed.value] = frozenset({PipelineStage.discovered.value})

#: Stages from which a job can never again be prepared or dry-run without re-gating.
INACTIVE_STAGES = frozenset({PipelineStage.duplicate.value, PipelineStage.closed.value, PipelineStage.blocked.value})
VALID_STAGES = frozenset(stage.value for stage in PipelineStage)


class IllegalTransition(ValueError):
    pass


def can_transition(from_stage: str | None, to_stage: str) -> bool:
    if to_stage not in VALID_STAGES:
        return False
    if from_stage is None:
        return True
    if from_stage not in VALID_STAGES:
        return False
    if from_stage == to_stage:
        return True
    allowed = ALLOWED.get(from_stage)
    return bool(allowed and to_stage in allowed)


def assert_transition(from_stage: str | None, to_stage: str) -> None:
    if not can_transition(from_stage, to_stage):
        raise IllegalTransition(f"illegal transition {from_stage} -> {to_stage}")
