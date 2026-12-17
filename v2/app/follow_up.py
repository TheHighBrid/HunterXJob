"""Automated Application Follow-up Cadence and Draft Generator.

Tracks submitted applications over time, identifies candidates due for a follow-up,
and generates polite, personalized check-in messages grounded in verified profile facts:
1. Cadence schedule: Follow-up 1 (~7-10 days), Follow-up 2 (~14-21 days).
2. Generates tailored email drafts referencing the submission date, role title, and top skills.
3. Automatically enqueues review tasks for owner verification before sending.
4. Duplicate-safe: blocks repeat follow-ups within cadence window.
5. Tracks contact history: contact method, date sent, application ID, recipient.
"""
from __future__ import annotations

import inspect
import json
import logging
import re
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.flags import kill_switch_engaged
from app.models import Application, Job, PipelineEvent, PipelineStage, ReviewTask, SubmissionEvidence
from app.profile import VerifiedProfile, verified_profile

logger = logging.getLogger(__name__)

FIRST_FOLLOW_UP_DAYS = 7
SECOND_FOLLOW_UP_DAYS = 14
MAX_FOLLOW_UPS = 2

_EMAIL_RE = re.compile(r"^[^@\s\r\n]+@[^@\s\r\n]+\.[^@\s\r\n]+$")


class FollowUpDispatchError(ValueError):
    """Raised when a follow-up email dispatch is refused or invalid."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _clean_header_value(value: str, field_name: str) -> str:
    cleaned = (value or "").strip()
    if "\r" in cleaned or "\n" in cleaned:
        raise FollowUpDispatchError(400, f"Invalid {field_name}: newline characters are not permitted")
    return cleaned


def _validate_email(value: str | None, field_name: str) -> str:
    cleaned = _clean_header_value(value or "", field_name)
    if not cleaned or not _EMAIL_RE.match(cleaned):
        raise FollowUpDispatchError(400, f"A valid {field_name} address is required")
    return cleaned


@dataclass
class FollowUpDraft:
    application_id: str
    job_id: str
    company: str
    title: str
    follow_up_number: int
    subject: str
    body: str


@dataclass
class FollowUpContactRecord:
    """Record of a follow-up contact attempt."""
    application_id: str
    job_id: str
    follow_up_number: int
    contact_method: str  # email, linkedin, phone, portal_message
    recipient: str  # redacted recipient identifier
    sent_at: datetime
    status: str  # sent, failed, bounced, pending_review
    review_task_id: str | None = None
    message_id: str | None = None  # email message ID if applicable


def generate_follow_up_draft(
    profile: VerifiedProfile,
    job: Job,
    application: Application,
    follow_up_number: int = 1,
) -> FollowUpDraft:
    """Generate a polite, tailored follow-up check-in note."""
    candidate_name = profile.full_name or profile.contact.get("first_name", "Applicant")
    email = profile.contact.get("email", "")
    phone = profile.contact.get("phone", "")
    company = job.company or "the recruiting team"
    title = job.title or "the position"

    # Top skills from profile
    skills = [f.data.get("name") for f in profile.of("skill")[:3] if f.data.get("name")]
    skills_phrase = f" with strong background in {', '.join(skills)}" if skills else ""

    subject = f"Following up on application for {title} - {candidate_name}"

    if follow_up_number == 1:
        body = (
            f"Dear {company} Hiring Team,\n\n"
            f"I hope you are having a productive week. I am following up on my application for the {title} role "
            f"that I submitted recently.\n\n"
            f"I remain very enthusiastic about the opportunity to contribute to {company}{skills_phrase}. "
            f"Please let me know if there are any additional materials, references, or details I can provide to assist your evaluation.\n\n"
            f"Thank you for your time and consideration, and I look forward to hearing from you.\n\n"
            f"Sincerely,\n"
            f"{candidate_name}\n"
            f"{email}\n"
            f"{phone}"
        )
    else:
        body = (
            f"Dear {company} Hiring Team,\n\n"
            f"I wanted to briefly check in regarding my application for the {title} position.\n\n"
            f"I understand you are likely reviewing many qualified applicants. I remain very interested in the team's work "
            f"at {company} and would welcome the opportunity to discuss how my experience can support your goals.\n\n"
            f"Best regards,\n"
            f"{candidate_name}\n"
            f"{email}\n"
            f"{phone}"
        )

    return FollowUpDraft(
        application_id=application.id,
        job_id=job.id,
        company=company,
        title=title,
        follow_up_number=follow_up_number,
        subject=subject,
        body=body.strip(),
    )


def count_previous_follow_ups(db: Session, job_id: str, application_id: str | None = None) -> int:
    """Count how many follow-up events or tasks have already been generated for this job/application."""
    events = db.execute(select(PipelineEvent).where(
        PipelineEvent.job_id == job_id,
        PipelineEvent.message.like("Scheduled follow-up #%"),
    )).scalars().all()
    task_query = select(ReviewTask).where(ReviewTask.reason_code.like("follow_up_%_due"))
    if application_id:
        task_query = task_query.where(ReviewTask.application_id == application_id)
    else:
        task_query = task_query.where(ReviewTask.job_id == job_id)
    tasks = db.execute(task_query).scalars().all()
    return max(len(events), len(tasks))


def get_due_follow_ups(
    db: Session,
    as_of: datetime | None = None,
) -> list[tuple[Application, Job, int]]:
    """Identify applications that are due for follow-up 1 or 2."""
    now = as_of or datetime.now(UTC)

    # Query submitted applications that are not rejected or closed
    stmt = (
        select(Application, Job)
        .join(Job, Job.id == Application.job_id)
        .where(
            Application.stage == PipelineStage.submitted.value,
            Job.stage != PipelineStage.rejected.value,
            Job.stage != PipelineStage.closed.value,
        )
    )
    rows = db.execute(stmt).all()
    due_items: list[tuple[Application, Job, int]] = []

    for app, job in rows:
        # Find submission timestamp
        sub_evidence = db.execute(select(SubmissionEvidence).where(
            SubmissionEvidence.application_id == app.id,
            SubmissionEvidence.kind == "submission",
            SubmissionEvidence.sufficient.is_(True),
        ).order_by(SubmissionEvidence.created_at.desc())).first()

        if not sub_evidence or not sub_evidence[0].created_at:
            continue

        submitted_at = sub_evidence[0].created_at
        if submitted_at.tzinfo is None:
            submitted_at = submitted_at.replace(tzinfo=UTC)

        days_elapsed = (now - submitted_at).days
        prev_count = count_previous_follow_ups(db, job.id, application_id=app.id)

        # Check cadence
        if prev_count == 0 and days_elapsed >= FIRST_FOLLOW_UP_DAYS:
            due_items.append((app, job, 1))
        elif prev_count == 1 and days_elapsed >= SECOND_FOLLOW_UP_DAYS:
            due_items.append((app, job, 2))

    return due_items


def process_due_follow_ups(
    db: Session,
    profile: VerifiedProfile,
    as_of: datetime | None = None,
) -> list[ReviewTask]:
    """Scan for due follow-ups, generate drafts, and queue review tasks."""
    due = get_due_follow_ups(db, as_of=as_of)
    created_tasks: list[ReviewTask] = []

    for app, job, follow_up_num in due:
        reason_code = f"follow_up_{follow_up_num}_due"
        existing = db.execute(
            select(ReviewTask).where(
                ReviewTask.application_id == app.id,
                ReviewTask.reason_code == reason_code,
            )
        ).scalars().first()
        if existing is not None:
            continue

        draft = generate_follow_up_draft(profile, job, app, follow_up_number=follow_up_num)

        task = ReviewTask(
            application_id=app.id,
            job_id=job.id,
            reason_code=reason_code,
            title=f"Follow-up #{follow_up_num} Due: {job.company} - {job.title}",
            detail=f"Subject: {draft.subject}\n\n{draft.body}",
        )
        db.add(task)
        db.add(PipelineEvent(
            job_id=job.id,
            from_stage=job.stage,
            to_stage=job.stage,
            message=f"Scheduled follow-up #{follow_up_num} review task ({draft.subject})",
        ))
        created_tasks.append(task)

    db.commit()
    return created_tasks


def schedule_follow_up(db: Session, job_id: str) -> None:
    """Log an event or marker for follow-up tracking."""
    db.add(PipelineEvent(
        job_id=job_id,
        from_stage=PipelineStage.submitted.value,
        to_stage=PipelineStage.submitted.value,
        message="Follow-up cadence scheduled (Day 7 / Day 14 checkpoints)",
    ))
    db.commit()


def record_follow_up_contact(
    db: Session,
    application_id: str,
    job_id: str,
    follow_up_number: int,
    contact_method: str,
    recipient: str,
    status: str = "sent",
    review_task_id: str | None = None,
    message_id: str | None = None,
) -> FollowUpContactRecord:
    """Record a follow-up contact attempt for duplicate prevention and audit trail."""
    record = FollowUpContactRecord(
        application_id=application_id,
        job_id=job_id,
        follow_up_number=follow_up_number,
        contact_method=contact_method,
        recipient=recipient,
        sent_at=datetime.now(UTC),
        status=status,
        review_task_id=review_task_id,
        message_id=message_id,
    )

    # Store as PipelineEvent with JSON payload
    payload = {
        "type": "follow_up_contact",
        "application_id": application_id,
        "job_id": job_id,
        "follow_up_number": follow_up_number,
        "contact_method": contact_method,
        "recipient": recipient,
        "status": status,
        "review_task_id": review_task_id,
        "message_id": message_id,
    }

    db.add(PipelineEvent(
        job_id=job_id,
        from_stage=PipelineStage.submitted.value,
        to_stage=PipelineStage.submitted.value,
        message=f"Follow-up #{follow_up_number} contact recorded: {contact_method} to {recipient} ({status})",
        payload_json=json.dumps(payload),
    ))
    db.commit()

    return record


def has_recent_follow_up_contact(
    db: Session,
    application_id: str,
    follow_up_number: int,
    contact_method: str,
    within_days: int = 7,
) -> bool:
    """Check if a follow-up contact was recently made (prevents duplicate sends)."""
    from datetime import timedelta
    cutoff = datetime.now(UTC) - timedelta(days=within_days)

    events = db.execute(select(PipelineEvent).where(
        PipelineEvent.payload_json.like(f'%"application_id": "{application_id}"%'),
        PipelineEvent.payload_json.like(f'%"follow_up_number": {follow_up_number}%'),
        PipelineEvent.payload_json.like(f'%"contact_method": "{contact_method}"%'),
        PipelineEvent.created_at >= cutoff,
    )).scalars().all()

    for event in events:
        try:
            payload = json.loads(event.payload_json or "{}")
            if payload.get("type") == "follow_up_contact":
                return True
        except (json.JSONDecodeError, KeyError):
            continue

    return False


def dispatch_follow_up_email(
    db: Session,
    task_id: str,
    smtp_host: str | None = None,
    smtp_port: int = 587,
    smtp_user: str | None = None,
    smtp_password: str | None = None,
    recipient_email: str | None = None,
    dry_run: bool = False,
    from_email: str | None = None,
) -> dict[str, Any]:
    """Dispatch an approved follow-up email via SMTP or record dry-run delivery."""
    if kill_switch_engaged(db):
        raise FollowUpDispatchError(409, "the kill switch is engaged; follow-up dispatch is paused")

    task = db.get(ReviewTask, task_id)
    if not task:
        raise FollowUpDispatchError(404, f"ReviewTask {task_id} not found")
    if task.status != "open":
        raise FollowUpDispatchError(409, f"ReviewTask {task_id} is already {task.status}")
    if not (task.reason_code or "").startswith("follow_up_"):
        raise FollowUpDispatchError(409, f"ReviewTask {task_id} ({task.reason_code}) is not a follow-up task")

    lines = (task.detail or "").split("\n\n", 1)
    raw_subject = lines[0].replace("Subject: ", "").strip() if lines else "Application Follow-up"
    subject = _clean_header_value(raw_subject or "Application Follow-up", "subject")
    body = lines[1] if len(lines) > 1 else task.detail or ""

    recipient = _validate_email(recipient_email, "recipient_email")

    profile_email = (verified_profile(db).contact.get("email") or "").strip()
    candidate_sender = (from_email or smtp_user or profile_email or "").strip()

    if dry_run:
        if candidate_sender:
            _clean_header_value(candidate_sender, "from_email")
        status = "dry_run_dispatched"
    else:
        host = (smtp_host or "").strip()
        if not host:
            raise FollowUpDispatchError(
                409,
                "SMTP host is not configured; cannot dispatch live follow-up email (set dry_run=True to simulate)",
            )
        if not isinstance(smtp_port, int) or isinstance(smtp_port, bool) or not (1 <= smtp_port <= 65535):
            raise FollowUpDispatchError(400, "Invalid smtp_port: must be between 1 and 65535")
        sender = _validate_email(candidate_sender, "from_email")

        import smtplib
        from email.mime.text import MIMEText

        msg = MIMEText(body)
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = recipient

        with smtplib.SMTP(host, smtp_port, timeout=10.0) as server:
            if "context" in inspect.signature(server.starttls).parameters:
                server.starttls(context=ssl.create_default_context())
            else:
                server.starttls()
            if smtp_user and smtp_password:
                server.login(smtp_user, smtp_password)
            server.send_message(msg)
        status = "dispatched"

    task.status = "resolved"
    task.resolved_at = datetime.now(UTC)
    if task.job_id:
        job = db.get(Job, task.job_id)
        stage = job.stage if job is not None else PipelineStage.submitted.value
        db.add(PipelineEvent(
            job_id=task.job_id,
            from_stage=stage,
            to_stage=stage,
            message=f"Follow-up email dispatched ({status}): {subject} to {recipient}",
        ))

        # Record contact for duplicate prevention
        follow_up_num = 1 if "follow_up_1_due" in task.reason_code else 2
        record_follow_up_contact(
            db=db,
            application_id=task.application_id or "",
            job_id=task.job_id,
            follow_up_number=follow_up_num,
            contact_method="email",
            recipient=recipient,
            status=status,
            review_task_id=task_id,
            message_id=msg["Message-ID"] if not dry_run else None,
        )
    db.commit()
    return {"status": status, "task_id": task_id, "subject": subject, "recipient": recipient}
