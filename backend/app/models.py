"""SQLAlchemy ORM models matching docs/ARCHITECTURE.md section 4 (data model)."""
from __future__ import annotations

import datetime as dt
import enum
import json
import uuid
from datetime import timezone
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> dt.datetime:
    return dt.datetime.utcnow()


class ApplicationStatus(str, enum.Enum):
    DISCOVERED = "discovered"
    QUEUED = "queued"
    APPLIED = "applied"
    BLOCKED = "blocked"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"
    INTERVIEW = "interview"
    OFFER = "offer"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


class ApplicationChannel(str, enum.Enum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    EMAIL = "email"
    GENERIC = "generic"
    LINKEDIN = "linkedin"
    INDEED = "indeed"
    UPWORK = "upwork"


class Profile(Base):
    """The single user's identity, contact info, work-auth status, and links."""

    __tablename__ = "profile"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    full_name: Mapped[str] = mapped_column(String, default="")
    email: Mapped[str] = mapped_column(String, default="")
    phone: Mapped[str] = mapped_column(String, default="")
    location: Mapped[str] = mapped_column(String, default="")
    work_authorized: Mapped[bool] = mapped_column(Boolean, default=True)
    requires_sponsorship: Mapped[bool] = mapped_column(Boolean, default=False)
    linkedin_url: Mapped[str] = mapped_column(String, default="")
    portfolio_url: Mapped[str] = mapped_column(String, default="")
    github_url: Mapped[str] = mapped_column(String, default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class ResumeVersion(Base):
    """Structured resume JSON + rendered PDF path. tailored_for_job_id nullable = base resume."""

    __tablename__ = "resume_version"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    resume_json: Mapped[str] = mapped_column(Text)  # JSON-encoded structured resume
    pdf_path: Mapped[str | None] = mapped_column(String, nullable=True)
    tailored_for_job_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("job_posting.id"), nullable=True
    )
    match_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_base: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    tailored_for_job: Mapped["JobPosting | None"] = relationship(
        foreign_keys=[tailored_for_job_id]
    )


class JobPosting(Base):
    """A discovered job posting."""

    __tablename__ = "job_posting"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    source: Mapped[str] = mapped_column(String)  # greenhouse | lever | generic_feed | ...
    external_id: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    company: Mapped[str] = mapped_column(String)
    location: Mapped[str] = mapped_column(String, default="")
    remote: Mapped[bool] = mapped_column(Boolean, default=False)
    description: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(String, default="")
    discovered_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    match_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    fit_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    fit_score_tier: Mapped[str | None] = mapped_column(String, nullable=True)
    fit_score_breakdown_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    @property
    def fit_score_breakdown(self) -> dict[str, Any]:
        if self.fit_score_breakdown_json:
            return json.loads(self.fit_score_breakdown_json)
        return {}


class Application(Base):
    """A tracked application against a job posting."""

    __tablename__ = "application"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    job_posting_id: Mapped[str] = mapped_column(String, ForeignKey("job_posting.id"))
    resume_version_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("resume_version.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String, default=ApplicationStatus.DISCOVERED.value)
    channel: Mapped[str] = mapped_column(String, default=ApplicationChannel.GENERIC.value)
    cover_letter_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    last_status_change: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
    notes: Mapped[str] = mapped_column(Text, default="")
    thread_email_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    job_posting: Mapped["JobPosting"] = relationship(foreign_keys=[job_posting_id])
    resume_version: Mapped["ResumeVersion | None"] = relationship(foreign_keys=[resume_version_id])


class QAAnswer(Base):
    """Q&A answer bank: question_pattern -> reusable answer, refined per application.

    Extended with v7 fields for tiered resolution, sensitivity, value types,
    and provenance tracking.
    """

    __tablename__ = "qa_answer"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    question_pattern: Mapped[str] = mapped_column(Text)
    answer_text: Mapped[str] = mapped_column(Text)
    tone_variant: Mapped[str] = mapped_column(String, default="neutral")
    usage_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    # --- v7: tiered resolution ---
    tier: Mapped[str] = mapped_column(String, default="2")  # "1", "2", "3"
    sensitivity: Mapped[str] = mapped_column(String, default="low")  # low, medium, high, critical
    value_type: Mapped[str] = mapped_column(String, default="text")  # text, boolean, number, date, enum, multiselect, file
    disposition: Mapped[str] = mapped_column(String, default="")  # verified_false, unknown, declined, inapplicable

    # --- v7: provenance & lifecycle ---
    source: Mapped[str] = mapped_column(String, default="user")  # user, policy, resume, imported, generated
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    source_fact_ids: Mapped[str] = mapped_column(Text, default="[]")  # JSON array
    verification_date: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)

    # --- v7: multilingual labels ---
    en_label: Mapped[str] = mapped_column(String, default="")
    fr_label: Mapped[str] = mapped_column(String, default="")


class AutomationRun(Base):
    """A record of a single automation-cycle execution."""

    __tablename__ = "automation_run"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    jobs_found: Mapped[int] = mapped_column(Integer, default=0)
    applications_submitted: Mapped[int] = mapped_column(Integer, default=0)
    applications_blocked: Mapped[int] = mapped_column(Integer, default=0)
    errors_json: Mapped[str] = mapped_column(Text, default="[]")


class Report(Base):
    """A periodic (daily/weekly) summary report."""

    __tablename__ = "report"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    period: Mapped[str] = mapped_column(String)  # e.g. "daily", "weekly"
    summary_json: Mapped[str] = mapped_column(Text)
    generated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)

    @property
    def summary(self) -> dict[str, Any]:
        """Parsed view of summary_json, for ReportOut (from_attributes)."""
        return json.loads(self.summary_json)


class SettingsKV(Base):
    """Key/value store for runtime-configurable settings (caps, channels, LLM config)."""

    __tablename__ = "settings_kv"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)


class SubmissionConfirmation(Base):
    """Record of a confirmed job application submission.

    Stores lightweight confirmation evidence for audit trail and duplicate prevention.
    Keyed by employer + requisition ID / normalized URL to prevent re-applications.
    """

    __tablename__ = "submission_confirmation"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    application_id: Mapped[str] = mapped_column(String, ForeignKey("application.id"))
    job_posting_id: Mapped[str] = mapped_column(String, ForeignKey("job_posting.id"))
    employer: Mapped[str] = mapped_column(String, index=True)
    requisition_id: Mapped[str | None] = mapped_column(String, index=True, nullable=True)
    normalized_url: Mapped[str] = mapped_column(String, index=True)
    confirmation_type: Mapped[str] = mapped_column(String)  # message, reference_id, redirect, dom_transition
    confirmation_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    reference_id: Mapped[str | None] = mapped_column(String, nullable=True)
    redirect_url: Mapped[str | None] = mapped_column(String, nullable=True)
    screenshot_path: Mapped[str | None] = mapped_column(String, nullable=True)
    submitted_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    raw_evidence_json: Mapped[str] = mapped_column(Text, default="{}")  # JSON for flexible evidence

    application: Mapped["Application"] = relationship(foreign_keys=[application_id])
    job_posting: Mapped["JobPosting"] = relationship(foreign_keys=[job_posting_id])

    @property
    def deduplication_key(self) -> str:
        """Unique key for duplicate prevention: employer + requisition_id or normalized_url."""
        if self.requisition_id:
            return f"{self.employer.lower()}|{self.requisition_id}"
        return f"{self.employer.lower()}|{self.normalized_url}"


class FailureLog(Base):
    """Persistent failure log for retry logic and failure learning.

    Survives restarts. Distinguishes transient errors from real blockers.
    Tracks retry counts and cooldowns per (platform, error_type, selector/field).
    """

    __tablename__ = "failure_log"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    platform: Mapped[str] = mapped_column(String, index=True)  # greenhouse, lever, generic, linkedin, etc.
    error_type: Mapped[str] = mapped_column(String, index=True)  # timeout, network, 429, closed, expired_session, mfa, captcha, selector, unknown
    selector_or_field: Mapped[str | None] = mapped_column(String, nullable=True)
    error_message: Mapped[str] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, default=3)
    is_transient: Mapped[bool] = mapped_column(Boolean, default=True)
    cooldown_until: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    last_attempt_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    resolved_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    @property
    def is_in_cooldown(self) -> bool:
        if self.cooldown_until is None:
            return False
        now = dt.datetime.utcnow()
        cooldown = self.cooldown_until
        # Ensure both are timezone-aware or both naive for comparison
        if cooldown.tzinfo is not None and now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        elif cooldown.tzinfo is None and now.tzinfo is not None:
            cooldown = cooldown.replace(tzinfo=timezone.utc)
        return now < cooldown


class AdapterSelectorCache(Base):
    """Persists working selectors, question aliases, and form mappings across restarts.

    Shared across adapters for common EN/FR/boolean mappings.
    Platform-specific selectors are namespaced by platform.
    """

    __tablename__ = "adapter_selector_cache"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    platform: Mapped[str] = mapped_column(String, index=True)  # greenhouse, lever, generic, common
    selector_key: Mapped[str] = mapped_column(String, index=True)  # email, resume, submit, etc.
    selector_value: Mapped[str] = mapped_column(Text)  # CSS selector or XPath
    field_type: Mapped[str] = mapped_column(String, default="input")  # input, textarea, select, file, button
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    success_count: Mapped[int] = mapped_column(Integer, default=0)
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    __table_args__ = (
        # Unique constraint per platform + selector_key
        # Note: SQLite doesn't enforce this but we respect it in code
    )


class TargetingConfig(Base):
    """User-editable targeting configuration for job discovery and filtering.

    Stores primary/adjacent/negative role keywords, location preferences,
    compensation minimums, and employer exclusions.
    """

    __tablename__ = "targeting_config"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String, default="default")  # Allow multiple configs
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    # Primary role keywords (high weight) - fraud, banking, financial ops, etc.
    primary_role_keywords_json: Mapped[str] = mapped_column(Text, default="[]")

    # Adjacent role keywords (medium weight) - AML, compliance, trust & safety, etc.
    adjacent_role_keywords_json: Mapped[str] = mapped_column(Text, default="[]")

    # Negative exclusion keywords (hard filter) - unrelated engineering/design roles
    negative_role_keywords_json: Mapped[str] = mapped_column(Text, default="[]")

    # Location preferences
    preferred_locations_json: Mapped[str] = mapped_column(Text, default="[]")  # e.g., ["Ottawa", "Gatineau", "remote"]
    location_mode: Mapped[str] = mapped_column(String, default="flexible")  # strict, flexible, remote_only

    # Compensation
    min_annual_salary_cad: Mapped[int] = mapped_column(Integer, default=60000)
    reject_undisclosed_salary: Mapped[bool] = mapped_column(Boolean, default=False)

    # Employer lists
    excluded_employers_json: Mapped[str] = mapped_column(Text, default="[]")
    review_employers_json: Mapped[str] = mapped_column(Text, default="[]")  # flag for manual review

    # Scoring weights (must sum to 1.0)
    weight_domain_experience: Mapped[float] = mapped_column(Float, default=0.30)
    weight_responsibilities: Mapped[float] = mapped_column(Float, default=0.25)
    weight_transferable_skills: Mapped[float] = mapped_column(Float, default=0.20)
    weight_language: Mapped[float] = mapped_column(Float, default=0.10)
    weight_location: Mapped[float] = mapped_column(Float, default=0.10)
    weight_compensation: Mapped[float] = mapped_column(Float, default=0.05)

    # Thresholds
    auto_apply_threshold: Mapped[int] = mapped_column(Integer, default=70)
    secondary_threshold: Mapped[int] = mapped_column(Integer, default=55)

    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    @property
    def primary_role_keywords(self) -> list[str]:
        return json.loads(self.primary_role_keywords_json or "[]")

    @primary_role_keywords.setter
    def primary_role_keywords(self, value: list[str]) -> None:
        self.primary_role_keywords_json = json.dumps(value)

    @property
    def adjacent_role_keywords(self) -> list[str]:
        return json.loads(self.adjacent_role_keywords_json or "[]")

    @adjacent_role_keywords.setter
    def adjacent_role_keywords(self, value: list[str]) -> None:
        self.adjacent_role_keywords_json = json.dumps(value)

    @property
    def negative_role_keywords(self) -> list[str]:
        return json.loads(self.negative_role_keywords_json or "[]")

    @negative_role_keywords.setter
    def negative_role_keywords(self, value: list[str]) -> None:
        self.negative_role_keywords_json = json.dumps(value)

    @property
    def preferred_locations(self) -> list[str]:
        return json.loads(self.preferred_locations_json or "[]")

    @preferred_locations.setter
    def preferred_locations(self, value: list[str]) -> None:
        self.preferred_locations_json = json.dumps(value)

    @property
    def excluded_employers(self) -> list[str]:
        return [e.strip().lower() for e in json.loads(self.excluded_employers_json or "[]")]

    @excluded_employers.setter
    def excluded_employers(self, value: list[str]) -> None:
        self.excluded_employers_json = json.dumps(value)

    @property
    def review_employers(self) -> list[str]:
        return [e.strip().lower() for e in json.loads(self.review_employers_json or "[]")]

    @review_employers.setter
    def review_employers(self, value: list[str]) -> None:
        self.review_employers_json = json.dumps(value)


class Credential(Base):
    """Non-secret credential reference stored in SQLite.

    Actual secrets (passwords, API keys, cookies, MFA tokens) are stored
    in macOS Keychain. This model stores only metadata and Keychain references.
    """

    __tablename__ = "credential"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    portal_key: Mapped[str] = mapped_column(String, index=True)  # e.g., "gc_jobs", "workday:td"
    portal_display_name: Mapped[str] = mapped_column(String)
    username: Mapped[str] = mapped_column(String)  # Email or username (not secret)
    keychain_account: Mapped[str] = mapped_column(String)  # Keychain account name
    keychain_service: Mapped[str] = mapped_column(String)  # Keychain service name (e.g., "HunterXJob")
    auth_type: Mapped[str] = mapped_column(String, default="password")  # password, api_key, oauth, sso
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_verified_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    verification_status: Mapped[str] = mapped_column(String, default="unverified")  # unverified, verified, failed, expired
    mfa_type: Mapped[str | None] = mapped_column(String, nullable=True)  # totp, sms, email, push
    mfa_secret_ref: Mapped[str | None] = mapped_column(String, nullable=True)  # Keychain ref for TOTP secret
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    @property
    def keychain_query(self) -> dict:
        """Return Keychain query dict for retrieving this credential."""
        return {
            "service": self.keychain_service,
            "account": self.keychain_account,
        }


class PlatformPauseState(Base):
    """Tracks pause/resume state for platforms due to MFA, CAPTCHA, etc.

    When a platform hits a challenge (MFA, CAPTCHA), it's paused.
    Other platforms continue running. Owner is notified and can resume.
    """

    __tablename__ = "platform_pause_state"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    platform: Mapped[str] = mapped_column(String, unique=True, index=True)  # greenhouse, lever, workday, etc.
    is_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    pause_reason: Mapped[str] = mapped_column(Text, default="")  # mfa, captcha, rate_limit, error
    paused_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    resume_after: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)  # Auto-resume time
    failure_count: Mapped[int] = mapped_column(Integer, default=0)
    last_failure_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)

    @property
    def should_auto_resume(self) -> bool:
        if not self.is_paused or not self.resume_after:
            return False
        return dt.datetime.utcnow() >= self.resume_after


class PlatformRateLimit(Base):
    """Per-platform rate limiting configuration and state."""

    __tablename__ = "platform_rate_limit"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    platform: Mapped[str] = mapped_column(String, unique=True, index=True)
    max_per_hour: Mapped[int] = mapped_column(Integer, default=10)
    max_per_day: Mapped[int] = mapped_column(Integer, default=50)
    current_hour_count: Mapped[int] = mapped_column(Integer, default=0)
    current_day_count: Mapped[int] = mapped_column(Integer, default=0)
    hour_window_start: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    day_window_start: Mapped[dt.datetime] = mapped_column(DateTime, default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=_now, onupdate=_now)
