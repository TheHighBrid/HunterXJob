"""Inbox Confirmation Matching and Recruiter Communication Classifier.

Analyzes incoming email messages (via IMAP, webhook, or polling feeds) and:
1. Matches emails to existing applications by company name, title, reference IDs, and ATS domain.
2. Classifies recruiter intent (Confirmation, Interview Invitation, Assessment, Rejection).
3. Updates the application lifecycle state and logs verifiable audit events.
4. Alerts the user or schedules next actions accordingly.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.dedup import _LEGAL_SUFFIXES, _words, normalize_company, normalize_title
from app.models import Application, Job, PipelineEvent, PipelineStage, ReviewTask

logger = logging.getLogger(__name__)


class EmailIntent(str, Enum):
    CONFIRMATION = "confirmation"
    INTERVIEW_INVITATION = "interview_invitation"
    ASSESSMENT = "assessment"
    REJECTION = "rejection"
    GENERAL = "general"


CONFIRMATION_PATTERNS = [
    re.compile(r"thank\s+you\s+for\s+applying", re.IGNORECASE),
    re.compile(r"thanks\s+for\s+applying", re.IGNORECASE),
    re.compile(r"application\s+(?:has\s+been\s+)?received", re.IGNORECASE),
    re.compile(r"received\s+your\s+application", re.IGNORECASE),
    re.compile(r"application\s+submitted\s+successfully", re.IGNORECASE),
]

INTERVIEW_PATTERNS = [
    re.compile(r"invite\s+you\s+to\s+interview", re.IGNORECASE),
    re.compile(r"like\s+to\s+schedule\s+a\s+(?:call|phone\s+screen|chat|meeting|interview)", re.IGNORECASE),
    re.compile(r"invitation\s+to\s+interview", re.IGNORECASE),
    re.compile(r"next\s+step\s+in\s+our\s+interview\s+process", re.IGNORECASE),
    re.compile(r"calendly\.com|goodtime\.io|chilipiper\.com", re.IGNORECASE),
]

REJECTION_PATTERNS = [
    re.compile(r"not\s+moving\s+forward", re.IGNORECASE),
    re.compile(r"pursue\s+other\s+candidates", re.IGNORECASE),
    re.compile(r"decided\s+to\s+move\s+forward\s+with\s+other", re.IGNORECASE),
    re.compile(r"decided\s+not\s+to\s+(?:move\s+forward|proceed|advance)", re.IGNORECASE),
    re.compile(r"regret\s+to\s+inform\s+you", re.IGNORECASE),
    re.compile(
        r"unfortunately.{0,80}(?:cannot|unable\s+to|will\s+not|not\s+able\s+to)\s+"
        r"(?:move\s+forward|proceed|offer|advance|consider|select)",
        re.IGNORECASE,
    ),
    re.compile(r"will\s+not\s+be\s+moving\s+forward", re.IGNORECASE),
]

ASSESSMENT_PATTERNS = [
    re.compile(r"complete\s+the\s+following\s+.*assessment", re.IGNORECASE),
    re.compile(r"online\s+assessment|technical\s+assessment|coding\s+assessment", re.IGNORECASE),
    re.compile(r"coding\s+challenge", re.IGNORECASE),
    re.compile(r"take-home\s+(?:exercise|project|assignment|assessment|challenge)", re.IGNORECASE),
    re.compile(r"hackerrank\.com|codesignal\.com|codility\.com", re.IGNORECASE),
]

URL_PATTERN = re.compile(r"https?://[^\s<>\"']+")
_TITLE_STOP_WORDS = frozenset({"the", "and", "or", "for", "of", "in", "to", "a", "an", "at", "with", "on"})
_PRIORITY_LINK_TOKENS = ("calendly", "goodtime", "interview", "schedule", "hackerrank", "codesignal")


@dataclass
class EmailMessage:
    sender: str
    recipient: str
    subject: str
    body: str
    date: datetime | None = None
    message_id: str | None = None


@dataclass
class EmailMatchResult:
    matched: bool
    application_id: str | None = None
    job_id: str | None = None
    intent: EmailIntent = EmailIntent.GENERAL
    confidence: float = 0.0
    extracted_reference_id: str | None = None
    extracted_links: list[str] = field(default_factory=list)
    summary: str = ""
    deduplicated: bool = False


def classify_email_intent(subject: str, body: str) -> EmailIntent:
    """Classify the primary intent of an email message."""
    content = f"{subject} \n {body}"

    # Priority 1: Interview Invitation
    if any(p.search(content) for p in INTERVIEW_PATTERNS):
        return EmailIntent.INTERVIEW_INVITATION

    # Priority 2: Technical Assessment
    if any(p.search(content) for p in ASSESSMENT_PATTERNS):
        return EmailIntent.ASSESSMENT

    # Priority 3: Rejection
    if any(p.search(content) for p in REJECTION_PATTERNS):
        return EmailIntent.REJECTION

    # Priority 4: Application Confirmation
    if any(p.search(content) for p in CONFIRMATION_PATTERNS):
        return EmailIntent.CONFIRMATION

    return EmailIntent.GENERAL


def _word_boundary_match(needle: str, haystack: str) -> bool:
    if not needle or not haystack:
        return False
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", haystack))


def _company_match_score(job_company: str, subject: str, body: str, sender: str) -> float:
    raw = (job_company or "").strip()
    if not raw:
        return 0.0
    content_lower = f"{subject} \n {body}".lower()
    raw_lower = raw.lower()
    stripped_words = [w for w in _words(raw) if w not in _LEGAL_SUFFIXES]
    spaced_norm = " ".join(stripped_words)
    compact_norm = normalize_company(raw)

    if _word_boundary_match(raw_lower, content_lower) or (
        spaced_norm and _word_boundary_match(spaced_norm, content_lower)
    ):
        return 0.50

    if len(compact_norm) >= 4:
        if compact_norm in normalize_company(subject):
            return 0.50
        sender_domain = sender.split("@", 1)[-1].lower() if "@" in (sender or "") else ""
        domain_label = re.sub(r"[^a-z0-9]", "", sender_domain.split(".")[0]) if sender_domain else ""
        if domain_label and compact_norm in domain_label:
            return 0.45

    return 0.0


def _extract_priority_links(body: str) -> list[str]:
    links: list[str] = []
    seen: set[str] = set()
    for raw in URL_PATTERN.findall(body or ""):
        cleaned = raw.rstrip(".,;:!?)\"'\\]")
        if not cleaned or any(ch.isspace() for ch in cleaned):
            continue
        parsed = urlparse(cleaned)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            continue
        lowered = cleaned.lower()
        if any(token in lowered for token in _PRIORITY_LINK_TOKENS) and cleaned not in seen:
            seen.add(cleaned)
            links.append(cleaned)
    return links


def _message_fingerprint(email: EmailMessage, intent: EmailIntent) -> str:
    basis = f"{email.sender.strip().lower()}|{email.subject.strip()}|{intent.value}|{(email.body or '')[:500]}"
    return hashlib.sha256(basis.encode("utf-8", errors="replace")).hexdigest()


def match_email_to_application(db: Session, email: EmailMessage) -> EmailMatchResult:
    """Find the best matching application for an incoming email."""
    intent = classify_email_intent(email.subject, email.body)
    content = f"{email.subject} \n {email.body}".lower()
    sender_lower = (email.sender or "").lower()

    # Extract any validated scheduling or assessment URLs
    priority_links = _extract_priority_links(email.body)

    # Query all active or submitted applications
    stmt = select(Application, Job).join(Job, Job.id == Application.job_id)
    candidates = db.execute(stmt).all()

    best_app = None
    best_job = None
    best_score = 0.0
    matched_ref = None

    for app, job in candidates:
        score = 0.0
        candidate_ref: str | None = None

        # 1. Company match (word-boundary safe so short names like "TD" don't false-match)
        score += _company_match_score(job.company or "", email.subject or "", email.body or "", email.sender or "")

        # 2. Title match (exclude generic stop words)
        norm_title = normalize_title(job.title or "")
        if norm_title:
            title_words = {w for w in norm_title.split() if w not in _TITLE_STOP_WORDS}
            if title_words:
                body_words = set(_words(content))
                overlap = title_words & body_words
                if overlap:
                    score += 0.30 * (len(overlap) / len(title_words))

        # 3. Exact Candidate/Reference ID match if stored on application
        if app.confirmation_json:
            try:
                conf = json.loads(app.confirmation_json)
                cid = conf.get("candidate_id") if isinstance(conf, dict) else None
                if isinstance(cid, str):
                    cid_clean = cid.strip()
                    if len(cid_clean) >= 3 and cid_clean.lower() in content:
                        score += 0.50
                        candidate_ref = cid_clean
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                logger.debug("Skipping unreadable confirmation_json on %s: %s", app.id, exc)

        # 4. ATS domain match (Greenhouse, Lever, Ashby, etc.)
        if job.platform and job.platform.lower() in sender_lower:
            score += 0.15

        if score > best_score:
            best_score = score
            best_app = app
            best_job = job
            matched_ref = candidate_ref

    # Threshold for a positive match
    if best_app and best_job and best_score >= 0.50:
        summary = f"Matched to {best_job.company} - {best_job.title} (score={round(best_score, 2)}, intent={intent.value})"
        return EmailMatchResult(
            matched=True,
            application_id=best_app.id,
            job_id=best_job.id,
            intent=intent,
            confidence=round(best_score, 2),
            extracted_reference_id=matched_ref,
            extracted_links=priority_links,
            summary=summary,
        )

    return EmailMatchResult(
        matched=False,
        intent=intent,
        confidence=round(best_score, 2),
        summary=f"No matching application found for email subject '{email.subject}'",
    )


_TERMINAL_NO_REJECTION_STAGES = frozenset({
    PipelineStage.rejected.value,
    PipelineStage.closed.value,
    PipelineStage.withdrawn.value,
})
_REJECTION_ELIGIBLE_STAGES = frozenset({
    PipelineStage.submitted.value,
    PipelineStage.confirmed.value,
    PipelineStage.submit_pending.value,
    PipelineStage.submission_unknown.value,
    PipelineStage.submission_uncertain.value,
    PipelineStage.applying.value,
    PipelineStage.needs_review.value,
})


def _already_processed_message(
    db: Session,
    job_id: str,
    message_id: str | None,
    fingerprint: str | None = None,
) -> bool:
    if not message_id and not fingerprint:
        return False
    events = db.execute(
        select(PipelineEvent).where(
            PipelineEvent.job_id == job_id,
            PipelineEvent.payload_json.is_not(None),
        )
    ).scalars().all()
    for event in events:
        try:
            payload = json.loads(event.payload_json or "{}")
        except ValueError:
            continue
        if not isinstance(payload, dict):
            continue
        if message_id and payload.get("message_id") == message_id:
            return True
        if not message_id and fingerprint and payload.get("fingerprint") == fingerprint:
            return True
    return False


def process_inbox_email(db: Session, email: EmailMessage) -> EmailMatchResult:
    """Match email and execute lifecycle state transitions and review tasks."""
    result = match_email_to_application(db, email)
    if not result.matched or not result.application_id:
        return result

    app = db.get(Application, result.application_id)
    job = db.get(Job, result.job_id)
    if not app or not job:
        return result

    fingerprint = _message_fingerprint(email, result.intent)
    if _already_processed_message(db, job.id, email.message_id, fingerprint=fingerprint):
        result.deduplicated = True
        result.summary = f"{result.summary} (already processed)"
        return result

    base_payload: dict[str, Any] = {
        "sender": email.sender,
        "subject": email.subject,
        "intent": result.intent.value,
        "fingerprint": fingerprint,
    }
    if email.message_id:
        base_payload["message_id"] = email.message_id

    # 1. Confirmation: update confirmation record
    if result.intent == EmailIntent.CONFIRMATION:
        db.add(PipelineEvent(
            job_id=job.id,
            from_stage=job.stage,
            to_stage=job.stage,
            message=f"Email receipt confirmed from {email.sender}: {email.subject[:100]}",
            payload_json=json.dumps(base_payload),
        ))
        db.commit()

    # 2. Interview Invitation: open high-priority review task
    elif result.intent == EmailIntent.INTERVIEW_INVITATION:
        db.add(ReviewTask(
            application_id=app.id,
            job_id=job.id,
            reason_code="interview_invitation",
            title=f"Interview Invitation: {job.company} - {job.title}",
            detail=f"From: {email.sender}\nSubject: {email.subject}\nLinks: {', '.join(result.extracted_links)}\n\n{email.body[:500]}",
            url=result.extracted_links[0] if result.extracted_links else None,
        ))
        db.add(PipelineEvent(
            job_id=job.id,
            from_stage=job.stage,
            to_stage=job.stage,
            message=f"Interview invitation received from {job.company}",
            payload_json=json.dumps({**base_payload, "links": result.extracted_links}),
        ))
        db.commit()

    # 3. Technical Assessment
    elif result.intent == EmailIntent.ASSESSMENT:
        db.add(ReviewTask(
            application_id=app.id,
            job_id=job.id,
            reason_code="assessment_requested",
            title=f"Assessment Requested: {job.company} - {job.title}",
            detail=f"From: {email.sender}\nSubject: {email.subject}\nLinks: {', '.join(result.extracted_links)}",
            url=result.extracted_links[0] if result.extracted_links else None,
        ))
        db.add(PipelineEvent(
            job_id=job.id,
            from_stage=job.stage,
            to_stage=job.stage,
            message=f"Assessment requested by {job.company}",
            payload_json=json.dumps({**base_payload, "links": result.extracted_links}),
        ))
        db.commit()

    # 4. Rejection: only transition applications that have entered submission/active review
    elif result.intent == EmailIntent.REJECTION:
        if job.stage in _REJECTION_ELIGIBLE_STAGES:
            old_stage = job.stage
            app.stage = PipelineStage.rejected.value
            job.stage = PipelineStage.rejected.value
            now = datetime.now(UTC)
            open_follow_ups = db.execute(
                select(ReviewTask).where(
                    ReviewTask.application_id == app.id,
                    ReviewTask.status == "open",
                    ReviewTask.reason_code.like("follow_up_%"),
                )
            ).scalars().all()
            for task in open_follow_ups:
                task.status = "dismissed"
                task.resolved_at = now
            db.add(PipelineEvent(
                job_id=job.id,
                from_stage=old_stage,
                to_stage=PipelineStage.rejected.value,
                message=f"Rejection email received from {job.company}",
                payload_json=json.dumps(base_payload),
            ))
            db.commit()
        elif job.stage not in _TERMINAL_NO_REJECTION_STAGES:
            db.add(PipelineEvent(
                job_id=job.id,
                from_stage=job.stage,
                to_stage=job.stage,
                message=f"Rejection-like email ignored for pre-submission stage '{job.stage}' from {job.company}",
                payload_json=json.dumps(base_payload),
            ))
            db.commit()

    return result


_OTP_CONTEXT_RE = re.compile(
    r"(?:verification|security|one[\s-]?time|passcode|otp|confirmation|code(?:\s+de\s+v[ée]rification)?)"
    r"[^\d]{0,40}\b(\d{4,8})\b",
    re.IGNORECASE,
)
_STANDALONE_6DIGIT_RE = re.compile(r"\b(\d{6})\b")
_VERIFICATION_LINK_TOKENS = (
    "verify",
    "verification",
    "confirm",
    "activate",
    "validate",
    "vérifier",
    "verifier",
    "confirmer",
)


def extract_otp_code(subject: str, body: str) -> str | None:
    """Extract a 4-8 digit OTP / verification code from an email without logging it."""
    combined = f"{subject or ''}\n{body or ''}"
    match = _OTP_CONTEXT_RE.search(combined)
    if match:
        return match.group(1)
    # Conservative fallback: only accept a standalone 6-digit code when verification intent is present.
    if any(tok in combined.lower() for tok in ("code", "otp", "passcode", "verify", "vérification", "verification")):
        standalone = _STANDALONE_6DIGIT_RE.search(combined)
        if standalone:
            return standalone.group(1)
    return None


def extract_verification_link(body: str, *, allowed_domains: tuple[str, ...] = ()) -> str | None:
    """Extract the first HTTPS email verification link matching ``allowed_domains``."""
    for raw in URL_PATTERN.findall(body or ""):
        cleaned = raw.rstrip(".,;:!?)\"'\\]")
        if not cleaned or any(ch.isspace() for ch in cleaned):
            continue
        parsed = urlparse(cleaned)
        if parsed.scheme.lower() != "https" or not parsed.hostname:
            continue
        host = parsed.hostname.lower().rstrip(".")
        if allowed_domains and not any(host == d.lower() or host.endswith(f".{d.lower()}") for d in allowed_domains):
            continue
        if any(tok in cleaned.lower() for tok in _VERIFICATION_LINK_TOKENS):
            return cleaned
    return None


def match_otp_email(
    emails: list[EmailMessage],
    *,
    portal_domain: str,
    requested_after: datetime | None = None,
    used_codes: set[str] | None = None,
) -> tuple[str | None, str | None]:
    """Match the newest valid OTP code or verification link for ``portal_domain``.

    Rejects messages from unrelated domains, messages older than ``requested_after``,
    and codes already present in ``used_codes``. Returns ``(otp_code, verify_link)``.
    """
    domain_norm = (portal_domain or "").strip().lower().lstrip(".")
    used = used_codes or set()
    candidates = sorted(
        emails,
        key=lambda m: (m.date or datetime.min.replace(tzinfo=UTC)),
        reverse=True,
    )
    for msg in candidates:
        sender_domain = msg.sender.split("@", 1)[-1].strip().lower() if "@" in (msg.sender or "") else ""
        if domain_norm and sender_domain and not (
            sender_domain == domain_norm or sender_domain.endswith(f".{domain_norm}")
        ):
            continue
        if requested_after is not None and msg.date is not None:
            msg_dt = msg.date if msg.date.tzinfo else msg.date.replace(tzinfo=UTC)
            req_dt = requested_after if requested_after.tzinfo else requested_after.replace(tzinfo=UTC)
            if msg_dt < req_dt:
                continue
        code = extract_otp_code(msg.subject, msg.body)
        if code and code not in used:
            return code, None
        link = extract_verification_link(
            msg.body,
            allowed_domains=(domain_norm,) if domain_norm else (),
        )
        if link:
            return None, link
    return None, None


__all__ = [
    "EmailIntent",
    "EmailMatchResult",
    "EmailMessage",
    "classify_email_intent",
    "extract_otp_code",
    "extract_verification_link",
    "match_email_to_application",
    "match_otp_email",
    "process_inbox_email",
]
