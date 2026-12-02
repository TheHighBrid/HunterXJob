"""Typed request/response models for the phone-facing API.

These drive the OpenAPI schema (``v2/openapi.json``) that the mobile app's
TypeScript types are generated from, so keep them in sync with the views in
``app.job_views``, ``app.reports``, ``app.review_actions`` and
``app.runtime_settings``. FastAPI validates every response against them.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def _all_required(schema: dict[str, Any]) -> None:
    schema["required"] = sorted(schema.get("properties", {}))


class Out(BaseModel):
    """Response model: every field is always present in the JSON, so the
    schema marks all of them required (the generated TypeScript then has no
    optional fields, only explicit ``| null``)."""

    model_config = ConfigDict(json_schema_extra=_all_required)

# ------------------------------------------------------------------ health/auth


class AuthCheckOut(Out):
    ok: bool
    version: str
    auth: str


class HealthOut(BaseModel):
    ok: bool
    version: str
    auth: str
    # Only present for authenticated callers:
    mode: str | None = None
    automation_enabled: bool | None = None
    allow_live_submission: bool | None = None
    live_submission_locked: bool | None = None
    continuous_run_enabled: bool | None = None
    unattended_allowed: bool | None = None
    unattended_reason: str | None = None
    submissions_today: int | None = None
    open_review_tasks: int | None = None
    flags: dict[str, bool] | None = None
    ai: dict[str, Any] | None = None
    resume_loaded: bool | None = None


# --------------------------------------------------------------------- settings


class LiveSubmissionOut(Out):
    locked: bool
    env_allow_live_submission: bool
    reason: str | None = None


class SourcesOut(Out):
    greenhouse_boards: int
    lever_companies: int
    ashby_orgs: int
    generic_feeds: int


class SettingsOut(Out):
    auth_mode: str
    application_mode: str
    automation_enabled: bool
    live_submission: LiveSubmissionOut
    continuous_run_enabled: bool
    cycle_interval_minutes: int
    cycle_max_score: int
    cycle_max_prepare: int
    cycle_max_dry_runs: int
    max_dry_runs_per_day: int
    max_applications_per_day: int
    min_match_score: int
    quiet_hours_start: str
    quiet_hours_end: str
    timezone: str
    target_locations: list[str]
    target_keywords: list[str]
    excluded_locations: list[str]
    excluded_titles: list[str]
    blacklisted_companies: list[str]
    greenhouse_board_tokens: Annotated[list[str], Field(description="Public Greenhouse board slugs")]
    lever_companies: list[str]
    ashby_orgs: list[str]
    sources: SourcesOut
    llm_provider: str
    llm_fast_model: str
    llm_quality_model: str
    greenhouse_browser_verify: bool
    lever_browser_verify: bool
    ashby_browser_verify: bool
    backup_interval_hours: int
    backup_retention: int
    editable: list[str]
    overridden: list[str]


# -------------------------------------------------------------------- scheduler


class CycleOut(Out):
    id: str
    trigger: str
    status: str
    reason: str | None = None
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    steps: dict[str, Any] = Field(default_factory=dict)


class QuietHoursOut(Out):
    start: str
    end: str
    timezone: str
    active: bool


class LimitsOut(Out):
    cycle_max_score: int
    cycle_max_prepare: int
    cycle_max_dry_runs: int
    max_dry_runs_per_day: int
    max_applications_per_day: int


class TodayOut(Out):
    dry_runs: int
    submissions: int


class BackupStatusOut(Out):
    interval_hours: int
    latest_at: str | None = None
    last_result: dict[str, Any] | None = None


class SchedulerStatusOut(Out):
    continuous_run_enabled: bool
    scheduler_thread_alive: bool
    paused: bool
    kill_switch: bool
    automation_enabled: bool
    live_submission: str
    cycle_in_progress: bool
    current_cycle_id: str | None = None
    interval_minutes: int
    next_run_at: str | None = None
    quiet_hours: QuietHoursOut
    limits: LimitsOut
    today: TodayOut
    backup: BackupStatusOut
    last_cycle: CycleOut | None = None


class RunCycleOut(Out):
    started: bool
    reason: str | None = None
    status_url: str | None = None


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=500)


# ------------------------------------------------------------------ kill switch


class KillSwitchOut(Out):
    engaged: bool
    note: str
    updated_at: str | None = None


class KillSwitchIn(BaseModel):
    engaged: bool
    confirm: bool = False
    note: str = Field(default="", max_length=500)


class FlagIn(BaseModel):
    enabled: bool
    note: str = Field(default="", max_length=500)
    confirm: bool = False


class FlagOut(Out):
    key: str
    enabled: bool
    note: str


# ---------------------------------------------------------------------- backups


class BackupOut(Out):
    name: str
    size_bytes: int
    created_at: str


class BackupsOut(Out):
    items: list[BackupOut]
    latest_at: str | None = None
    retention: int
    interval_hours: int


# ------------------------------------------------------------------------- jobs


class JobOut(Out):
    id: str
    title: str
    company: str
    location: str
    remote: bool
    stage: str
    eligible: bool | None = None
    score: float | None = None
    url: str
    reason: str | None = None
    platform: str | None = None
    discovered_at: str | None = None
    application_id: str | None = None
    application_stage: str | None = None
    open_review_tasks: int = 0
    source: str = ""
    board: str | None = None
    canonical_id: str | None = None
    liveness: str | None = None
    duplicate_of_id: str | None = None
    linked_count: int = 0


class ScoresOut(Out):
    final: float | None = None
    deterministic: float | None = None
    ai: float | None = None


class DimensionOut(Out):
    name: str
    score: float
    weight: float
    weighted_points: float
    evidence: list[str] = Field(default_factory=list)


class DecisionOut(Out):
    decision: str | None = None
    matched_keywords: list[str] = Field(default_factory=list)
    review_flags: list[str] = Field(default_factory=list)
    vetoes: list[str] = Field(default_factory=list)
    dimensions: list[DimensionOut] = Field(default_factory=list)


class JobApplicationOut(Out):
    id: str
    stage: str
    mode: str
    attempts: int
    last_error: str | None = None
    adapter: str | None = None
    maturity: str | None = None
    has_cover_letter: bool
    materials_ready: bool
    updated_at: str | None = None


class BlockedFieldOut(Out):
    key: str
    label: str | None = None
    section: str | None = None
    required: bool = False
    reason: str | None = None
    options: list[str] = Field(default_factory=list)


class ClearUncertainHoldIn(BaseModel):
    action: Literal["requeue", "withdraw"] = "requeue"


class FormStatusOut(Out):
    state: Literal["no_application", "not_checked", "validated", "unavailable", "blocked", "in_progress", "submission_uncertain"]
    source: str | None = None
    fields_total: int | None = None
    fields_required: int | None = None
    fields_filled: int | None = None
    warnings: list[str] = Field(default_factory=list)
    blockers: list[str] = Field(default_factory=list)
    blocked_fields: list[BlockedFieldOut] = Field(default_factory=list)
    last_error: str | None = None


class ReviewTaskOut(Out):
    id: str
    reason_code: str
    status: str
    title: str
    detail: str
    url: str | None = None
    application_id: str | None = None
    job_id: str | None = None
    job_title: str | None = None
    company: str | None = None
    created_at: str | None = None
    resolved_at: str | None = None


class EventOut(Out):
    from_stage: str | None = None
    to_stage: str
    message: str
    created_at: str | None = None


class LivenessCheckOut(Out):
    checked_at: str | None = None
    trigger: str
    outcome: str
    signal: str
    http_status: int | None = None
    detail: str
    action: str


class LivenessOut(Out):
    status: str | None = None
    reason: str | None = None
    checked_at: str | None = None
    next_check_at: str | None = None
    failures: int = 0
    closed_at: str | None = None
    last_seen_at: str | None = None
    checks: list[LivenessCheckOut] = Field(default_factory=list)


class LinkedPostingOut(Out):
    id: str
    title: str
    company: str
    location: str
    source: str
    canonical_id: str | None = None
    stage: str
    url: str
    relation: Literal["primary", "duplicate"]
    method: str | None = None
    score: float | None = None


class JobDetailOut(JobOut):
    description: str
    liveness_detail: LivenessOut
    linked_postings: list[LinkedPostingOut] = Field(default_factory=list)
    scores: ScoresOut
    decision: DecisionOut | None = None
    application: JobApplicationOut | None = None
    form_status: FormStatusOut
    review_tasks: list[ReviewTaskOut]
    events: list[EventOut]


class FormFieldOut(Out):
    key: str
    label: str
    type: str
    section: str
    required: bool
    sensitive: bool
    legal: bool
    options: int
    choices: list[str] = []
    vault_keys: list[str] = []
    status: str
    reason: str
    value: Any = None


class FormPreviewOut(Out):
    form: dict[str, Any]
    ready: bool
    blockers: list[str]
    fields: list[FormFieldOut]


# -------------------------------------------------------------------- materials


class MaterialOut(Out):
    id: str
    application_id: str
    job_id: str
    kind: Literal["resume", "cover_letter"]
    version: int
    status: Literal["draft", "approved", "rejected", "superseded"]
    generator: str
    content_sha256: str
    pdf_sha256: str | None = None
    docx_sha256: str | None = None
    profile_sha256: str
    has_pdf: bool
    has_docx: bool
    llm: str
    decision_note: str
    created_at: str | None = None
    decided_at: str | None = None


class MaterialDetailOut(MaterialOut):
    text: str
    facts_used: list[str]
    llm_report: dict[str, Any]
    guard: dict[str, Any]
    render_warnings: list[str]


class JobMaterialsOut(Out):
    job_id: str
    application_id: str | None = None
    job_stage: str
    can_generate: bool
    generate_blockers: list[str]
    llm_enabled: bool
    approved: dict[str, str]
    items: list[MaterialOut]
    live_submission_locked: bool


class MaterialDecisionIn(BaseModel):
    note: str = Field(default="", max_length=500)


class MaterialActionOut(Out):
    material: MaterialOut
    job_stage: str
    application_stage: str
    materials_ready: bool
    submitted: bool = False


# ---------------------------------------------------------------------- profile


class ProfileFactOut(Out):
    id: str
    key: str
    category: str
    data: dict[str, Any]
    verified: bool
    source: str
    provenance: str
    verified_at: str | None = None
    updated_at: str | None = None


class ProfileOut(Out):
    facts: list[ProfileFactOut]
    total: int
    verified: int
    unverified: int
    ready: bool
    missing: list[str]
    categories: list[str]


class ProfileImportIn(BaseModel):
    format: Literal["yaml", "json", "resume_text"]
    content: str = Field(min_length=1, max_length=200_000)
    filename: str = Field(default="", max_length=120)


class ProfileImportOut(Out):
    created: int
    updated: int
    unchanged: int
    verified: int
    unverified: int
    keys: list[str]
    warnings: list[str]


class FactCreateIn(BaseModel):
    category: Literal[
        "contact", "summary", "work_authorization", "employment", "education",
        "skill", "certification", "language", "project", "achievement",
    ]
    data: dict[str, Any]
    verified: bool = False


class FactEditIn(BaseModel):
    data: dict[str, Any]
    verified: bool = False


class FactVerifyIn(BaseModel):
    verified: bool


class FactRemovedOut(Out):
    removed: str


# ----------------------------------------------------------------------- review


class ReviewJobOut(Out):
    id: str
    title: str
    company: str
    location: str
    stage: str
    score: float | None = None
    url: str
    platform: str | None = None


class ReviewApplicationOut(Out):
    id: str
    stage: str
    mode: str
    attempts: int
    last_error: str | None = None
    adapter: str | None = None
    maturity: str | None = None
    has_materials: bool


class ReviewTaskDetailOut(ReviewTaskOut):
    job: ReviewJobOut | None = None
    application: ReviewApplicationOut | None = None
    materials: list[MaterialOut] = Field(default_factory=list)
    blocked_fields: list[BlockedFieldOut] = Field(default_factory=list)
    actions: list[Literal["approve", "reject", "resolve"]]
    approve_effect: str | None = None
    live_submission_locked: bool


class ReviewActionOut(Out):
    task: ReviewTaskOut
    action: str
    job_stage: str | None = None
    application_stage: str | None = None
    submitted: bool = False
    live_submission_locked: bool


class ReviewResolveIn(BaseModel):
    resolution: Literal["resolved", "dismissed"] = "resolved"


class BatchTaskIdsIn(BaseModel):
    task_ids: list[str] = Field(default_factory=list)


class BatchReviewResultOut(Out):
    total: int
    succeeded: int
    failed: int
    results: list[dict[str, Any]] = Field(default_factory=list)


class RevalidateReviewResultOut(Out):
    examined: int
    resolved: int
    retained: int
    promoted_to_ready: int
    details: list[dict[str, Any]] = Field(default_factory=list)


class ClaimsVerificationOut(Out):
    job_id: str
    company: str
    title: str
    status: str
    truth_grounded: bool
    claims_total: int
    verified_count: int
    unsupported_count: int
    verified_claims: list[dict[str, Any]] = Field(default_factory=list)
    unsupported_claims: list[dict[str, Any]] = Field(default_factory=list)
    resume_artifact: dict[str, Any] = Field(default_factory=dict)
    material_hash: str
    policy_version: str
    profile_facts_grounding_rate: float


# ---------------------------------------------------------------------- reports


class JobsSummaryOut(Out):
    total: int
    discovered_today: int
    scored: int
    shortlisted: int
    rejected: int
    by_stage: dict[str, int]


class ApplicationsSummaryOut(Out):
    total: int
    ready_to_apply: int
    by_stage: dict[str, int]


class DryRunSummaryOut(Out):
    today: int
    completed_today: int
    completed_total: int
    daily_cap: int


class SubmissionSummaryOut(Out):
    today: int
    total: int
    daily_cap: int


class ReviewSummaryOut(Out):
    open: int
    open_by_reason: dict[str, int]
    closed_total: int


class CyclesSummaryOut(Out):
    last_24h: dict[str, int]
    last: CycleOut | None = None


class HistoryDayOut(Out):
    date: str
    discovered: int
    dry_runs: int
    cycles: int


class SummaryOut(Out):
    generated_at: str
    timezone: str
    live_submission_locked: bool
    jobs: JobsSummaryOut
    applications: ApplicationsSummaryOut
    dry_runs: DryRunSummaryOut
    submissions: SubmissionSummaryOut
    review: ReviewSummaryOut
    cycles: CyclesSummaryOut
    history: list[HistoryDayOut]


# ------------------------------------------------------- answers, vault, apply
# These describe the dicts the main.py handlers already return, key for key. They
# add types to the OpenAPI schema; they do not change any response body.


class AnswerOut(Out):
    id: str
    key: str
    value: str
    source: str
    scope: str
    confidence: float
    sensitive: bool
    note: str
    created_at: str | None
    updated_at: str | None


class AnswerSavedOut(Out):
    id: str
    key: str
    scope: str
    source: str


class AnswerDeletedOut(Out):
    deleted: bool
    id: str
    key: str


class VaultCatalogItemOut(Out):
    id: str | None
    canonical_key: str | None
    label: str
    category: str
    setup_group: str
    resolved_answer: str
    description: str


class VaultCandidateOut(Out):
    name: str
    location: str
    languages: list[str]
    work_authorization: str


class VaultCatalogOut(Out):
    catalog_size: int
    items: list[VaultCatalogItemOut]
    candidate: VaultCandidateOut


class VaultSimulateOut(BaseModel):
    """``resolved_key``, ``source`` and ``options_provided`` are absent when no
    question was given; the route serialises with ``exclude_unset`` so they stay absent.
    When present, ``resolved_key`` and ``options_provided`` are never null."""

    question: str
    canonical_key: str | None
    status: Literal["resolved", "missing", "review"]
    stored_value: str | None
    matched_option: str | None
    tier: str | None
    confidence: float
    explanation: str
    resolved_key: str = Field(default=None)
    source: str | None = None
    options_provided: int = Field(default=None)


class AutonomousJobRunOut(Out):
    job_id: str
    status: str
    submitted: bool
    platform: str
    stage: str
    evidence_sha256: str | None
    error: str | None


class AutonomousRunOut(Out):
    started_at: str
    finished_at: str | None
    aborted_by_kill_switch: bool
    candidates_considered: int
    shortlisted: int
    submitted_live: int
    verified_dry_runs: int
    skipped_duplicates: int
    errors: int


class ApplicationApprovedOut(Out):
    id: str
    stage: str
    job_stage: str


class ApplyFormSummaryOut(BaseModel):
    """``form.summary`` from the fetched or supplied form. Only the keys every
    source writes are typed; the rest (sections, metadata, browser evidence...)
    pass through unchanged."""

    model_config = ConfigDict(extra="allow")

    source: str
    url: str = Field(default=None)
    fields_total: int = Field(default=None)
    warnings: list[str] = Field(default=None)


class ApplyMaterialEntryOut(Out):
    material_id: str
    kind: str
    version: int
    status: str
    content_sha256: str
    pdf_sha256: str | None
    docx_sha256: str | None
    profile_sha256: str | None


class ApplyMaterialsManifestOut(Out):
    attached: list[ApplyMaterialEntryOut]
    problems: list[str]


class ApplyResultOut(BaseModel):
    """One apply outcome. Which keys appear depends on ``status`` (deferred/closed,
    needs_review or dry_run_complete); the route serialises with ``exclude_unset``
    so keys a branch does not return stay absent. ``submitted`` is always false.
    Optional keys are never null when present, except ``form_source``."""

    status: str
    application_id: str
    submitted: bool
    reason: str = Field(default=None)
    detail: str = Field(default=None)
    form_source: str | None = None
    form: ApplyFormSummaryOut = Field(default=None)
    adapter: str = Field(default=None)
    maturity: str = Field(default=None)
    filled: list[str] = Field(default=None)
    materials: ApplyMaterialsManifestOut = Field(default=None)
    blockers: list[str] = Field(default=None)
    blocked_fields: list[str] = Field(default=None)


class ArtifactOut(Out):
    name: str
    size_bytes: int
    url: str


class JobArtifactsOut(Out):
    job_id: str
    artifacts: list[ArtifactOut]
