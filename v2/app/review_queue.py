from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Application, Job, PipelineStage, ReviewTask
from app.state_machine import can_transition

REASON_CODES = frozenset({
    "captcha_detected",
    "anti_bot_challenge",
    "mfa_required",
    "assessment_required",
    "legal_answer_missing",
    "sensitive_answer_missing",
    "ambiguous_question",
    "unsupported_control",
    "login_required",
    "submission_confirmation_uncertain",
    "decision_review",
    "liveness_review",
    "form_fetch_failed",
    "form_unavailable",
    "materials_review",
})

_PROTECTED_JOB_STAGES = frozenset({
    PipelineStage.submitted.value,
    PipelineStage.confirmed.value,
    PipelineStage.rejected.value,
    PipelineStage.withdrawn.value,
    PipelineStage.duplicate.value,
    PipelineStage.closed.value,
    PipelineStage.review.value,
})
_PROTECTED_APPLICATION_STAGES = frozenset({
    PipelineStage.confirmed.value,
    PipelineStage.rejected.value,
    PipelineStage.withdrawn.value,
    PipelineStage.duplicate.value,
    PipelineStage.closed.value,
})


def _scrub_task_url(url: str | None) -> str | None:
    """Strip embedded userinfo credentials from stored task URLs."""
    if not url:
        return url
    raw = url.strip()
    if not raw:
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    if not parts.username and not parts.password:
        return raw
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{parts.port}" if parts.port is not None else host
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def open_task(
    db: Session,
    *,
    reason_code: str,
    title: str,
    detail: str = "",
    application: Application | None = None,
    job: Job | None = None,
    url: str | None = None,
    hold: bool = True,
) -> ReviewTask:
    """Open a review task. With ``hold`` (default) the job/application move to needs_review."""
    if reason_code not in REASON_CODES:
        reason_code = "ambiguous_question"

    clean_title = (title or "").strip() or reason_code
    clean_url = _scrub_task_url(url)
    app_id = application.id if application else None
    job_id = job.id if job else (application.job_id if application else None)

    task: ReviewTask | None = None
    if app_id is not None or job_id is not None:
        query = select(ReviewTask).where(
            ReviewTask.status == "open",
            ReviewTask.reason_code == reason_code,
            ReviewTask.title == clean_title,
        )
        if app_id is not None:
            query = query.where(ReviewTask.application_id == app_id)
        else:
            query = query.where(ReviewTask.application_id.is_(None))
        if job_id is not None:
            query = query.where(ReviewTask.job_id == job_id)
        else:
            query = query.where(ReviewTask.job_id.is_(None))
        task = db.execute(query).scalars().first()

    if task is None:
        task = ReviewTask(
            application_id=app_id,
            job_id=job_id,
            reason_code=reason_code,
            title=clean_title,
            detail=detail,
            url=clean_url,
            status="open",
        )
        db.add(task)
    else:
        if detail:
            task.detail = detail
        if clean_url:
            task.url = clean_url
        db.add(task)

    if not hold:
        db.commit()
        db.refresh(task)
        return task
    if application is not None and application.stage not in _PROTECTED_APPLICATION_STAGES:
        application.stage = PipelineStage.needs_review.value
        db.add(application)
    if (
        job is not None
        and job.stage not in _PROTECTED_JOB_STAGES
        and can_transition(job.stage, PipelineStage.needs_review.value)
    ):
        job.stage = PipelineStage.needs_review.value
        db.add(job)
    db.commit()
    db.refresh(task)
    return task

