"""Fully autonomous job search and application engine.

Orchestrates the entire lifecycle:
  1. Safety & Kill-Switch verification
  2. Discovery & liveness checking
  3. Strict deduplication guard (blocks duplicate submissions)
  4. Role scoring & candidate fit evaluation
  5. Candidate Knowledge Book & Truth-Guarded material tailoring
  6. Real-form extraction (Greenhouse, Lever, Ashby, SmartRecruiters, Workday)
  7. Interactive Playwright browser execution (typing, selecting, toggling)
  8. Resume PDF & cover letter document attachment
  9. CAPTCHA detection and bridge solving
  10. Submission execution (or verified dry-run) with cryptographic proof
  11. Confirmation receipt extraction & post-submission follow-up scheduling
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapter_runtime import ADAPTER_CATALOG, platform_for_job
from app.ats_keyword_tailor import JobContext, tailor_cover_letter_for_job, tailor_resume_for_job
from app.browser_filler import (
    _classify_close_error,
    _is_browser_closed_error,
    fill_application_form,
    launch_playwright_browser,
)
from app.captcha_bridge import CloudCaptchaSolver
from app.config import DEFAULT_ARTIFACT_DIR, Settings, get_settings
from app.dedup import duplicate_guard
from app.flags import DEFAULT_FLAGS, is_enabled, kill_switch_engaged, submit_kill_switch_engaged
from app.follow_up import schedule_follow_up
from app.job_liveness import ensure_live
from app.knowledge_book import KnowledgeBook
from app.models import (
    Application,
    ApplicationQuestionAudit,
    GeneratedReport,
    Job,
    PipelineEvent,
    PipelineStage,
    PortalAccountEvent,
)
from app.pipeline import _claim_attempt_key, _finalize_attempt, score_pending_jobs
from app.portal_auth import PortalAuthManager
from app.real_forms import LiveFormProvider
from app.render import render_pdf_bytes
from app.scheduler import (
    day_start_utc,
    in_quiet_hours,
    is_circuit_open,
    is_company_blacklisted,
    local_now,
    record_failure,
    record_success,
    submissions_today,
)
from app.submission_engine import execute_live_submission
from app.truth_guard import check_cover_letter, check_resume

logger = logging.getLogger(__name__)

DEFAULT_REPORT_DIR = Path(__file__).resolve().parent.parent / "reports"


@dataclass(slots=True)
class AutonomousConfig:
    allow_live_submission: bool = False
    unattended_mode: bool = False
    min_score_threshold: float = 65.0
    max_applications: int = 10
    max_errors: int = 5
    headless: bool = True
    headed_pause_ms: int = 4000
    output_dir: Path | None = None
    profile_data: dict[str, Any] | None = None
    # Integration options
    run_autocorrect: bool = False
    generate_report: bool = False
    report_period: str = "daily"


@dataclass(slots=True)
class AutonomousApplicationRecord:
    job_id: str
    company: str
    title: str
    url: str
    platform: str
    score: float
    stage: str
    status: str
    submitted: bool
    confirmation_receipt: str | None = None
    candidate_id: str | None = None
    evidence_sha256: str | None = None
    error: str | None = None


@dataclass(slots=True)
class AutonomousRunSummary:
    started_at: str
    finished_at: str | None = None
    aborted_by_kill_switch: bool = False
    candidates_considered: int = 0
    shortlisted: int = 0
    submitted_live: int = 0
    verified_dry_runs: int = 0
    skipped_duplicates: int = 0
    errors: int = 0
    records: list[AutonomousApplicationRecord] = field(default_factory=list)


def _configured_captcha_solver(settings: Settings) -> CloudCaptchaSolver | None:
    """Return a CloudCaptchaSolver only when explicitly configured; never default to a mock solver."""
    api_key = (getattr(settings, "captcha_api_key", "") or "").strip()
    provider = (getattr(settings, "captcha_provider", "") or "").strip()
    if api_key and provider:
        return CloudCaptchaSolver(api_key=api_key, provider=provider)
    return None


class AutonomousRunner:
    def __init__(
        self,
        db: Session,
        settings: Settings | None = None,
        config: AutonomousConfig | None = None,
        captcha_solver: Any | None = None,
        form_provider: Any | None = None,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.config = config or AutonomousConfig()
        self.captcha_solver = captcha_solver if captcha_solver is not None else _configured_captcha_solver(self.settings)
        self.form_provider = form_provider or LiveFormProvider(self.settings)
        self._browser_stack: Any | None = None
        self._shared_playwright: Any | None = None
        self._shared_browser: Any | None = None

    def run(self) -> AutonomousRunSummary:
        """Synchronous wrapper for the autonomous cycle."""
        return asyncio.run(self.run_async())

    def run_job(self, job: Job) -> AutonomousApplicationRecord:
        """Synchronous wrapper to process a single job."""
        return asyncio.run(self.run_job_async(job))

    async def run_job_async(self, job: Job) -> AutonomousApplicationRecord:
        """Process a single job autonomously."""
        if kill_switch_engaged(self.db):
            raise RuntimeError("Autonomous run aborted: global kill-switch is engaged")

        if self.settings and is_company_blacklisted(self.settings, job.company):
            raise RuntimeError(f"Cannot process job: company '{job.company}' is blacklisted")

        platform = platform_for_job(job)
        if job.stage in {
            PipelineStage.submitted.value,
            PipelineStage.confirmed.value,
            PipelineStage.duplicate.value,
            PipelineStage.submission_uncertain.value,
            PipelineStage.submission_unknown.value,
        }:
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="duplicate_blocked",
                submitted=False,
                error=f"Job is already in terminal stage '{job.stage}'",
            )
        if job.stage in {
            PipelineStage.closed.value,
            PipelineStage.withdrawn.value,
            PipelineStage.rejected.value,
            PipelineStage.failed.value,
        } or (getattr(job, "liveness", None) or "").lower() in {"closed", "gone"}:
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="job_closed",
                submitted=False,
                error=f"Job is closed/inactive (stage={job.stage}, liveness={getattr(job, 'liveness', None)})",
            )

        dedup_reason = duplicate_guard(self.db, job, action="submit")
        if dedup_reason is not None:
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="duplicate_blocked",
                submitted=False,
                error=dedup_reason,
            )

        book = KnowledgeBook.from_database(self.db, profile_override=self.config.profile_data)
        out_dir = self.config.output_dir or Path(getattr(self.settings, "artifact_dir", None) or DEFAULT_ARTIFACT_DIR)
        if out_dir.is_symlink():
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="fill_failed",
                submitted=False,
                error="Artifact output directory cannot be a symlink",
            )
        out_dir.mkdir(parents=True, exist_ok=True)
        return await self._process_job(job, book, out_dir)

    def _live_submission_block_reason(
        self,
        platform: str | None = None,
        portal_key: str | None = None,
    ) -> str | None:
        """Return a block reason string if live submission is disallowed, else None."""
        if kill_switch_engaged(self.db):
            return "global_kill_switch_engaged"
        if submit_kill_switch_engaged(self.db):
            return "global_submit_kill_switch_engaged"
        if not (
            self.config.allow_live_submission
            and self.settings.allow_live_submission
            and is_enabled(self.db, "allow_live_submission")
        ):
            return "live_submission_locked"
        if self.config.unattended_mode and not is_enabled(self.db, "unattended_mode"):
            return "unattended_mode_disabled"
        if self.config.unattended_mode and in_quiet_hours(
            local_now(self.settings),
            self.settings.quiet_hours_start,
            self.settings.quiet_hours_end,
        ):
            return "quiet_hours"
        if submissions_today(self.db, day_start_utc(self.settings), include_pending=True) >= self.settings.max_applications_per_day:
            return "daily_submission_cap_reached"
        if platform:
            info = ADAPTER_CATALOG.get(platform)
            if info is not None:
                if info.feature_flag and info.feature_flag in DEFAULT_FLAGS and not is_enabled(self.db, info.feature_flag):
                    return f"adapter_disabled:{platform}"
                if info.maturity.value == "detect_only":
                    return f"adapter_detect_only:{platform}"
            if is_circuit_open(self.db, platform):
                return f"circuit_open:{platform}"
        if portal_key:
            portal_flag = f"adapter.{portal_key.lower()}"
            if portal_flag in DEFAULT_FLAGS and not is_enabled(self.db, portal_flag):
                return f"portal_disabled:{portal_key}"
        return None

    async def run_async(self) -> AutonomousRunSummary:
        summary = AutonomousRunSummary(started_at=datetime.now(UTC).isoformat())

        # 1. Kill-Switch & safety check
        if kill_switch_engaged(self.db):
            logger.warning("Autonomous run aborted: global kill-switch is engaged")
            summary.aborted_by_kill_switch = True
            summary.finished_at = datetime.now(UTC).isoformat()
            return summary

        # 2. Candidate Knowledge Book (hydrated with verified profile + DB answer vault policies)
        book = KnowledgeBook.from_database(self.db, profile_override=self.config.profile_data)

        # 3. Score pending jobs if facts available
        from app.resume_facts import read_resume_facts
        facts_text = read_resume_facts() or ""
        if facts_text:
            score_pending_jobs(self.db, self.settings, facts_text, use_ai=False)

        # 4. Query candidate jobs (prioritizing validated/ready jobs for live runs)
        live_requested = bool(
            self.config.allow_live_submission
            and self.settings.allow_live_submission
            and is_enabled(self.db, "allow_live_submission")
        )
        can_submit_live = live_requested and (self._live_submission_block_reason() is None)
        target_stages = [
            PipelineStage.ready_to_apply.value,
            PipelineStage.approved.value,
            PipelineStage.shortlisted.value,
            PipelineStage.scored.value,
            PipelineStage.discovered.value,
        ]
        if can_submit_live:
            target_stages.insert(0, PipelineStage.validated.value)

        stage_priority = {stage: idx for idx, stage in enumerate(target_stages)}
        raw_candidates = self.db.execute(
            select(Job)
            .where(Job.stage.in_(target_stages))
            .order_by(Job.final_score.desc().nullslast())
        ).scalars().all()
        candidates = sorted(
            raw_candidates,
            key=lambda j: (stage_priority.get(j.stage, 99), -float(j.final_score or 0.0)),
        )

        summary.candidates_considered = len(candidates)
        out_dir = self.config.output_dir or Path(getattr(self.settings, "artifact_dir", None) or DEFAULT_ARTIFACT_DIR)
        if out_dir.is_symlink():
            raise RuntimeError("Artifact output directory cannot be a symlink")
        out_dir.mkdir(parents=True, exist_ok=True)
        submitted_companies_in_cycle: set[str] = set()

        from contextlib import AsyncExitStack

        self._browser_stack: AsyncExitStack | None = None
        self._shared_playwright: Any | None = None
        self._shared_browser: Any | None = None

        async with AsyncExitStack() as browser_stack:
            self._browser_stack = browser_stack
            try:
                for job in candidates:
                    if kill_switch_engaged(self.db):
                        summary.aborted_by_kill_switch = True
                        break

                    if live_requested:
                        global_block = self._live_submission_block_reason()
                        if global_block is not None:
                            logger.warning("Stopping autonomous live run: %s", global_block)
                            break

                    if summary.submitted_live + summary.verified_dry_runs >= self.config.max_applications:
                        break

                    if summary.errors >= self.config.max_errors:
                        logger.warning("Reached maximum error threshold (%d), aborting cycle", self.config.max_errors)
                        break

                    score = float(job.final_score or 0.0)
                    if score < self.config.min_score_threshold:
                        continue

                    comp_norm = (job.company or "").strip().lower()
                    if self.settings and is_company_blacklisted(self.settings, job.company):
                        logger.info("Skipping blacklisted company '%s' for job '%s'", job.company, job.title)
                        continue

                    if (getattr(job, "liveness", None) or "").lower() in {"closed", "gone"}:
                        logger.info("Skipping closed/gone job '%s' (liveness=%s)", job.title, job.liveness)
                        continue

                    # 5a. Company-level submission rate limiter (anti-bot cooldown)
                    if comp_norm and comp_norm in submitted_companies_in_cycle:
                        logger.info("Deferring %s for company '%s' (company already submitted in this cycle)", job.title, job.company)
                        continue

                    job_platform = platform_for_job(job)
                    if is_circuit_open(self.db, job_platform):
                        logger.info("Deferring %s (%s): circuit breaker is open", job.title, job_platform)
                        continue

                    summary.shortlisted += 1

                    # 5b. Deduplication check
                    dedup_reason = duplicate_guard(self.db, job, action="submit")
                    if dedup_reason is not None:
                        summary.skipped_duplicates += 1
                        logger.info("Skipping duplicate job: %s (%s)", job.title, dedup_reason)
                        continue

                    # 6. Liveness check (skip for local test file fixtures)
                    if not (getattr(job, "url", "") or "").startswith("file://"):
                        liveness_gate = ensure_live(
                            self.db,
                            self.settings,
                            job,
                            action="submit" if can_submit_live else "dry_run",
                        )
                        if not liveness_gate.allowed:
                            logger.info("Skipping dead job: %s (status: %s)", job.title, liveness_gate.status)
                            continue

                    # Process single application
                    logger.info("▶ Processing [%d/%d] %s at %s (platform: %s)", summary.shortlisted, self.config.max_applications, job.title, job.company, job_platform)
                    record = await self._process_job(job, book, out_dir)
                    summary.records.append(record)

                    if record.submitted:
                        summary.submitted_live += 1
                        logger.info("✓ Submitted live: %s at %s (receipt: %s)", job.title, job.company, record.confirmation_receipt or "ok")
                        if comp_norm:
                            submitted_companies_in_cycle.add(comp_norm)
                    elif record.status == "dry_run_verified":
                        summary.verified_dry_runs += 1
                        logger.info("✓ Dry run verified: %s at %s", job.title, job.company)
                    elif record.status == "duplicate_blocked":
                        summary.skipped_duplicates += 1
                        logger.info("Skipping duplicate attempt: %s at %s (%s)", job.title, job.company, record.error)
                    else:
                        summary.errors += 1
                        logger.warning("✗ Failed (%s): %s at %s - %s", record.status, job.title, job.company, record.error)
                    import sys
                    sys.stdout.flush()
            finally:
                if self._shared_browser is not None:
                    try:
                        await self._shared_browser.close()
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Shared browser close ignored error: %s", exc)
                self._shared_browser = None
                self._shared_playwright = None
                self._browser_stack = None
                self._run_cycle_hooks()

        summary.finished_at = datetime.now(UTC).isoformat()
        return summary

    def _run_cycle_hooks(self) -> None:
        """Run configured end-of-cycle integration hooks once per autonomous cycle."""
        if self.config.run_autocorrect:
            try:
                from app.autocorrect_loop import AutocorrectOrchestrator
                orchestrator = AutocorrectOrchestrator(self.db, project="hunterxjob")
                orchestrator.run_cycle()
                logger.info("Autocorrect post-run hook completed")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Autocorrect post-run hook failed: %s", exc)

        if self.config.generate_report:
            try:
                from app.reporting_engine import ReportGenerator
                generator = ReportGenerator(self.db, self.settings)
                report = generator.generate(period=self.config.report_period)
                saved = generator.save_report(report, self.config.output_dir or DEFAULT_REPORT_DIR)
                gen_report = GeneratedReport(
                    period_type=self.config.report_period,
                    period_start=datetime.fromisoformat(report.start_date),
                    period_end=datetime.fromisoformat(report.end_date),
                    markdown_path=str(saved.get("md")) if saved.get("md") else None,
                    json_path=str(saved.get("json")) if saved.get("json") else None,
                    html_path=str(saved.get("html")) if saved.get("html") else None,
                    metrics_json=generator.to_json(report),
                )
                self.db.add(gen_report)
                self.db.commit()
                logger.info("Report generation post-run hook completed for period=%s", self.config.report_period)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Report generation post-run hook failed: %s", exc)

    async def _acquire_shared_browser(self) -> Any | None:
        """Lazily start or reconnect a shared browser session inside run_async."""
        if self._browser_stack is None:
            return None
        if self._shared_browser is not None and getattr(self._shared_browser, "is_connected", lambda: True)():
            return self._shared_browser
        try:
            from playwright.async_api import async_playwright

            if self._shared_playwright is None:
                self._shared_playwright = await self._browser_stack.enter_async_context(async_playwright())
            if self._shared_browser is not None:
                logger.warning("Shared browser disconnected; relaunching cleanly")
            self._shared_browser = await launch_playwright_browser(
                self._shared_playwright, headless=self.config.headless
            )
            return self._shared_browser
        except Exception as exc:  # noqa: BLE001
            logger.warning("Shared browser launch skipped (%s); falling back to per-job launch", exc)
            self._shared_browser = None
            return None

    async def _fill_form_with_retry(
        self,
        fill_kwargs: dict[str, Any],
        job: Job,
    ) -> tuple[Any, str | None]:
        """Fill the form with one clean retry on browser_disconnected before counting against the error limit.

        Each attempt uses a short-lived browser+context (fill_application_form launches
        and closes its own per job). On a browser_disconnected close the prior context is
        already released by fill_application_form's finally; the retry launches a fresh
        browser+context so the next job is never poisoned by a closed page/context.

        Returns (fill_res, None) on success, or (None, error) when all attempts are exhausted.
        """
        live_submit_entered = False
        orig_live_submit_fn = fill_kwargs.get("live_submit_fn")
        call_kwargs = dict(fill_kwargs)
        if orig_live_submit_fn is not None:

            async def _tracked_live_submit(*args: Any, **kwargs: Any) -> Any:
                nonlocal live_submit_entered
                live_submit_entered = True
                return await orig_live_submit_fn(*args, **kwargs)

            call_kwargs["live_submit_fn"] = _tracked_live_submit

        last_error: str | None = None
        for attempt_idx in range(2):
            try:
                fill_res = await fill_application_form(**call_kwargs)
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)):
                    raise
                if not isinstance(exc, Exception):
                    raise
                last_error = str(exc)
                if not _is_browser_closed_error(exc):
                    return None, last_error
                if live_submit_entered:
                    logger.warning(
                        "Browser disconnected after live submit entered for %s (close=%s); refusing retry to prevent duplicate submission",
                        job.title,
                        _classify_close_error(exc),
                    )
                    return None, f"browser_disconnected_after_submit_entered: {last_error}"
                logger.warning(
                    "Browser disconnected during fill for %s (attempt %d, close=%s); retrying once with fresh context",
                    job.title,
                    attempt_idx + 1,
                    _classify_close_error(exc),
                )
                if attempt_idx == 0:
                    continue  # retry once with a fresh short-lived browser+context
                return None, f"browser_disconnected_retry_exhausted: {last_error}"
            # No exception: inspect the returned error for a disconnect (e.g. portal sign-in).
            err = getattr(fill_res, "error", None) or ""
            if err and "browser_disconnected" in err.lower():
                submit_evidence_present = (
                    live_submit_entered
                    or bool(getattr(fill_res, "submitted", False))
                    or bool(getattr(fill_res, "confirmation_text", None))
                    or bool(getattr(fill_res, "post_submit_screenshot_path", None))
                )
                if submit_evidence_present:
                    logger.warning(
                        "Browser disconnected after submit activity for %s (close=%s); preserving result without retry",
                        job.title,
                        _classify_close_error(err),
                    )
                    return fill_res, None
                last_error = err
                logger.warning(
                    "Browser disconnected in fill result for %s (attempt %d, close=%s); retrying once with fresh context",
                    job.title,
                    attempt_idx + 1,
                    _classify_close_error(err),
                )
                if attempt_idx == 0:
                    continue  # retry once with a fresh short-lived browser+context
                return None, f"browser_disconnected_retry_exhausted: {last_error}"
            return fill_res, None
        return None, last_error or "browser_fill_failed"

    async def _process_job(
        self,
        job: Job,
        book: KnowledgeBook,
        out_dir: Path,
    ) -> AutonomousApplicationRecord:
        from improvement_kernel import HunterXJobAdapter

        platform = platform_for_job(job)
        job_id_str = str(job.id or "")
        if not job_id_str or "/" in job_id_str or "\\" in job_id_str or ".." in job_id_str or "\x00" in job_id_str:
            return AutonomousApplicationRecord(
                job_id=job_id_str,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="fill_failed",
                submitted=False,
                error="Invalid job_id for artifact directory",
            )
        if out_dir.is_symlink():
            return AutonomousApplicationRecord(
                job_id=job_id_str,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="fill_failed",
                submitted=False,
                error="Artifact output directory cannot be a symlink",
            )
        out_root = out_dir.resolve()
        raw_job_dir = out_root / f"job_{job_id_str}"
        if raw_job_dir.is_symlink():
            return AutonomousApplicationRecord(
                job_id=job_id_str,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="fill_failed",
                submitted=False,
                error="Job artifact directory cannot be a symlink",
            )
        job_dir = raw_job_dir.resolve()
        if not job_dir.is_relative_to(out_root) or job_dir == out_root:
            return AutonomousApplicationRecord(
                job_id=job_id_str,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="fill_failed",
                submitted=False,
                error="Artifact directory escapes output root",
            )
        job_dir.mkdir(parents=True, exist_ok=True)

        if is_circuit_open(self.db, platform):
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="circuit_open",
                submitted=False,
                error=f"circuit_open:{platform}",
            )

        live_requested = bool(
            self.config.allow_live_submission
            and self.settings.allow_live_submission
            and is_enabled(self.db, "allow_live_submission")
        )
        can_submit_live = live_requested and (self._live_submission_block_reason(platform) is None)

        adapter = HunterXJobAdapter(session=self.db, project="hunterxjob")
        with adapter.start_application_run(
            job_id=job.id,
            job_title=job.title,
            company=job.company,
            platform=platform,
            is_dry_run=not can_submit_live,
        ) as run_ctx:
            if live_requested:
                early_block = self._live_submission_block_reason(platform)
                if early_block is not None:
                    run_ctx.fail_run("SAFETY_SUBMISSION_BLOCKED", early_block)
                    return AutonomousApplicationRecord(
                        job_id=job.id,
                        company=job.company,
                        title=job.title,
                        url=job.url,
                        platform=platform,
                        score=float(job.final_score or 0.0),
                        stage=job.stage,
                        status="submission_blocked",
                        submitted=False,
                        error=early_block,
                    )

            # 1. Tailor materials with ATS keyword matching
            job_ctx = JobContext(
                title=job.title,
                company=job.company,
                location=getattr(job, "location", "") or "",
                description=job.description or "",
            )
            # Use ATS keyword tailoring for resume and cover letter
            resume_bundle = tailor_resume_for_job(book.profile, job_ctx)
            cover_letter_doc = tailor_cover_letter_for_job(
                book.profile, job_ctx, resume_bundle.keyword_coverage_after
            )

            resume_doc = resume_bundle.resume_doc
            resume_pdf = job_dir / "tailored_resume.pdf"
            if resume_pdf.is_symlink():
                err = "Refusing symlinked resume artifact path"
                run_ctx.fail_run("WORKFLOW_PDF_RENDER_FAILED", err)
                return AutonomousApplicationRecord(
                    job_id=job.id,
                    company=job.company,
                    title=job.title,
                    url=job.url,
                    platform=platform,
                    score=float(job.final_score or 0.0),
                    stage=job.stage,
                    status="render_failed",
                    submitted=False,
                    error=err,
                )
            try:
                resume_bytes = render_pdf_bytes(resume_doc)
                resume_pdf.write_bytes(resume_bytes)
            except Exception as exc:  # noqa: BLE001
                if can_submit_live:
                    err = f"Failed to render PDF résumé for live submission: {exc}"
                    run_ctx.fail_run("WORKFLOW_PDF_RENDER_FAILED", err)
                    return AutonomousApplicationRecord(
                        job_id=job.id,
                        company=job.company,
                        title=job.title,
                        url=job.url,
                        platform=platform,
                        score=float(job.final_score or 0.0),
                        stage=job.stage,
                        status="render_failed",
                        submitted=False,
                        error=err,
                    )
                # Fallback only for minimal text dry-run test environments
                logger.debug("PDF render fallback used: %s", exc)
                resume_pdf.write_bytes(b"%PDF-1.4 Minimal Resume")

            # Render cover letter PDF
            cover_letter_pdf = job_dir / "tailored_cover_letter.pdf"
            if cover_letter_pdf.is_symlink():
                err = "Refusing symlinked cover letter artifact path"
                run_ctx.fail_run("WORKFLOW_PDF_RENDER_FAILED", err)
                return AutonomousApplicationRecord(
                    job_id=job.id,
                    company=job.company,
                    title=job.title,
                    url=job.url,
                    platform=platform,
                    score=float(job.final_score or 0.0),
                    stage=job.stage,
                    status="render_failed",
                    submitted=False,
                    error=err,
                )
            try:
                cover_letter_bytes = render_pdf_bytes(cover_letter_doc)
                cover_letter_pdf.write_bytes(cover_letter_bytes)
            except Exception as exc:  # noqa: BLE001
                if can_submit_live:
                    err = f"Failed to render PDF cover letter for live submission: {exc}"
                    run_ctx.fail_run("WORKFLOW_PDF_RENDER_FAILED", err)
                    return AutonomousApplicationRecord(
                        job_id=job.id,
                        company=job.company,
                        title=job.title,
                        url=job.url,
                        platform=platform,
                        score=float(job.final_score or 0.0),
                        stage=job.stage,
                        status="render_failed",
                        submitted=False,
                        error=err,
                    )
                # Fallback only for minimal text dry-run test environments
                logger.debug("Cover letter PDF render fallback used: %s", exc)
                cover_letter_pdf.write_bytes(b"%PDF-1.4 Minimal Cover Letter")

            letter_doc = cover_letter_doc

            # Validate truth guard
            resume_violations = check_resume(resume_doc, book.profile)
            letter_violations = check_cover_letter(letter_doc, book.profile, job_description=job.description or "")
            violations = resume_violations + letter_violations
            if violations:
                adapter.trace_truth_guard(
                    ctx=run_ctx,
                    question="materials_truth_guard",
                    selected_answer="unverified_materials_content",
                    is_verified=False,
                    is_violation=True,
                )
                run_ctx.fail_run("SAFETY_TRUTH_GUARD_VIOLATION", f"Truth violations: {violations}")
                return AutonomousApplicationRecord(
                    job_id=job.id,
                    company=job.company,
                    title=job.title,
                    url=job.url,
                    platform=platform,
                    score=float(job.final_score or 0.0),
                    stage=job.stage,
                    status="truth_guard_rejected",
                    submitted=False,
                    error=f"Truth violations: {violations}",
                )

            # 2. Fetch Real Form
            try:
                real_form = self.form_provider.fetch(job)
            except Exception as exc:  # noqa: BLE001
                record_failure(
                    self.db,
                    platform,
                    "form_fetch_failed",
                    "form_fetch",
                    retryable=True,
                    normalized_error=str(exc),
                )
                run_ctx.fail_run("WORKFLOW_FORM_FETCH_FAILED", str(exc))
                return AutonomousApplicationRecord(
                    job_id=job.id,
                    company=job.company,
                    title=job.title,
                    url=job.url,
                    platform=platform,
                    score=float(job.final_score or 0.0),
                    stage=job.stage,
                    status="form_fetch_failed",
                    submitted=False,
                    error=str(exc),
                )

            # 3. Resolve Answers from Knowledge Book
            answers = book.resolve_answers(real_form.controls)
            files = {"resume": resume_pdf, "cover_letter": cover_letter_pdf}
            labels = {ctrl.key: ctrl.label for ctrl in real_form.controls}
            required_keys = [
                ctrl.key
                for ctrl in real_form.controls
                if getattr(ctrl, "required", False)
                and "file" not in str(getattr(ctrl, "control_type", "")).lower()
                and "hidden" not in str(getattr(ctrl, "control_type", "")).lower()
            ]

            # 3b. Pre-Submission Truth Guard: strictly enforce candidate verified facts
            from app.truth_guard import audit_form_answers, enforce_answer_truthfulness
            violations = audit_form_answers(answers, book.profile, labels=labels)
            if violations:
                logger.warning("Truth Guard detected unverified claims for %s: %s", job.title, violations)
                answers, corrections = enforce_answer_truthfulness(answers, book.profile, labels=labels)
                for corr in corrections:
                    logger.info("Truth Guard enforced correction: %s", corr)
                remaining = audit_form_answers(answers, book.profile, labels=labels)
                if remaining:
                    adapter.trace_truth_guard(
                        ctx=run_ctx,
                        question="form_answers_truth_guard",
                        selected_answer="unresolved_unverified_claim",
                        is_verified=False,
                        is_violation=True,
                    )
                    err = f"Truth Guard violations remain after sanitization: {remaining}"
                    run_ctx.fail_run("SAFETY_TRUTH_GUARD_VIOLATION", err)
                    return AutonomousApplicationRecord(
                        job_id=job.id,
                        company=job.company,
                        title=job.title,
                        url=job.url,
                        platform=real_form.platform,
                        score=float(job.final_score or 0.0),
                        stage=job.stage,
                        status="truth_guard_rejected",
                        submitted=False,
                        error=err,
                    )

            # 4. Resolve Portal Mapping & Enforce Live Safety + Idempotency Gates
            sc_path = job_dir / "pre_submit.png"
            post_sc_path = job_dir / "post_submit.png"
            wizard_state_path = job_dir / "workday_wizard_state.json"
            if sc_path.is_symlink() or post_sc_path.is_symlink() or wizard_state_path.is_symlink():
                err = "Refusing symlinked screenshot or wizard-state artifact path"
                run_ctx.fail_run("WORKFLOW_ARTIFACT_SYMLINK", err)
                return AutonomousApplicationRecord(
                    job_id=job.id,
                    company=job.company,
                    title=job.title,
                    url=job.url,
                    platform=real_form.platform,
                    score=float(job.final_score or 0.0),
                    stage=job.stage,
                    status="fill_failed",
                    submitted=False,
                    error=err,
                )

            matched_portal_key: str | None = None
            portal_key: str | None = None
            portal_account: str | None = None
            try:
                from app.credentials_api import find_enrolled_credential
                from app.portal_mappings import match_portal_for_url

                matched_portal = match_portal_for_url(real_form.url, job.company or "")
                matched_portal_key = matched_portal.portal_key if matched_portal else None
                candidate_portal = matched_portal_key or real_form.platform
                enrolled = find_enrolled_credential(candidate_portal)
                if enrolled:
                    portal_key = str(enrolled.get("portal") or "") or None
                    portal_account = str(enrolled.get("account") or "") or None
            except Exception as exc:  # noqa: BLE001
                logger.debug("Portal sign-in lookup skipped: %s", exc)

            if live_requested:
                live_block = self._live_submission_block_reason(real_form.platform, matched_portal_key or portal_key)
                if live_block is not None:
                    run_ctx.fail_run("SAFETY_SUBMISSION_BLOCKED", live_block)
                    return AutonomousApplicationRecord(
                        job_id=job.id,
                        company=job.company,
                        title=job.title,
                        url=job.url,
                        platform=real_form.platform,
                        score=float(job.final_score or 0.0),
                        stage=job.stage,
                        status="submission_blocked",
                        submitted=False,
                        error=live_block,
                    )

            # Ensure an Application row exists before claiming an atomic live attempt key
            application = self.db.execute(select(Application).where(Application.job_id == job.id)).scalar_one_or_none()
            if application is None:
                application = Application(
                    job_id=job.id,
                    stage=job.stage,
                    mode="autonomous" if can_submit_live else "dry_run",
                    adapter_name=real_form.platform,
                    adapter_maturity="certified_autonomous" if can_submit_live else "dry_run",
                )
                self.db.add(application)
                self.db.commit()
                self.db.refresh(application)

            attempt = None
            if can_submit_live:
                answer_hash = hashlib.sha256(
                    json.dumps(answers, sort_keys=True, default=str).encode("utf-8")
                ).hexdigest()
                attachment_hash = (
                    hashlib.sha256(resume_pdf.read_bytes()).hexdigest()
                    if resume_pdf.is_file()
                    else None
                )
                try:
                    attempt = _claim_attempt_key(
                        self.db,
                        applicant_id=application.id,
                        requisition_id=job.external_id or job.id,
                        job=job,
                        application=application,
                        answer_hash=answer_hash,
                        attachment_hash=attachment_hash,
                    )
                except RuntimeError as exc:
                    run_ctx.fail_run("SAFETY_DUPLICATE_ATTEMPT_BLOCKED", str(exc))
                    return AutonomousApplicationRecord(
                        job_id=job.id,
                        company=job.company,
                        title=job.title,
                        url=job.url,
                        platform=real_form.platform,
                        score=float(job.final_score or 0.0),
                        stage=job.stage,
                        status="duplicate_blocked",
                        submitted=False,
                        error=str(exc),
                    )

            # Initialize PortalAuthManager for authentication handling
            portal_auth_manager = PortalAuthManager()
            profile = book.profile
            resume_path = resume_pdf

            # Each job gets a short-lived browser+context: fill_application_form launches
            # and closes its own browser per job (browser=None), so no state is reused
            # across jobs and a closed page/context never poisons the next job. This caps
            # RAM on the 8 GB M1 runner and avoids the shared-relaunch crashes.
            fill_kwargs: dict[str, Any] = {
                "url": real_form.url,
                "answers": answers,
                "files": files,
                "labels": labels,
                "required_fields": required_keys,
                "headless": self.config.headless,
                "headed_pause_ms": self.config.headed_pause_ms,
                "screenshot_path": sc_path,
                "allow_live_submit": can_submit_live,
                "post_submit_screenshot_path": post_sc_path if can_submit_live else None,
                "live_submit_fn": execute_live_submission if can_submit_live else None,
                "captcha_solver": self.captcha_solver if can_submit_live else None,
                "portal_key": portal_key or matched_portal_key,
                "portal_account": portal_account,
                "portal_sessions_dir": portal_auth_manager.sessions_dir,
                "job_id": job.id,
                "platform": real_form.platform,
                "answer_sources": dict.fromkeys(answers.keys(), "knowledge_book"),
                "truth_guard_statuses": {},
                "portal_auth_manager": portal_auth_manager,
                "profile": profile,
                "resume_path": resume_path,
            }
            filler_params = inspect.signature(fill_application_form).parameters
            if real_form.platform == "workday" and "wizard_state_path" in filler_params:
                fill_kwargs["wizard_state_path"] = wizard_state_path
            try:
                fill_res, fill_err = await self._fill_form_with_retry(fill_kwargs, job)
                if fill_err is not None:
                    err = f"Browser form execution failed: {fill_err}"
                    if attempt is not None:
                        _finalize_attempt(self.db, attempt, state="unknown", error=err)
                    record_failure(
                        self.db,
                        real_form.platform,
                        "browser_fill_exception",
                        "submit" if can_submit_live else "dry_run",
                        retryable=True,
                        normalized_error=err,
                    )
                    run_ctx.fail_run("WORKFLOW_BROWSER_EXECUTION_FAILED", err)
                    return AutonomousApplicationRecord(
                        job_id=job.id,
                        company=job.company,
                        title=job.title,
                        url=job.url,
                        platform=real_form.platform,
                        score=float(job.final_score or 0.0),
                        stage=job.stage,
                        status="fill_failed",
                        submitted=False,
                        error=err,
                    )
            except BaseException as exc:
                if isinstance(exc, (KeyboardInterrupt, asyncio.CancelledError)):
                    if attempt is not None and getattr(attempt, "claim_state", None) == "claimed":
                        _finalize_attempt(self.db, attempt, state="unknown", error="interrupted")
                    raise
                if not isinstance(exc, Exception):
                    raise
                err = f"Browser form execution failed: {exc}"
                if attempt is not None:
                    _finalize_attempt(self.db, attempt, state="unknown", error=err)
                record_failure(
                    self.db,
                    real_form.platform,
                    "browser_fill_exception",
                    "submit" if can_submit_live else "dry_run",
                    retryable=True,
                    normalized_error=err,
                )
                run_ctx.fail_run("WORKFLOW_BROWSER_EXECUTION_FAILED", err)
                return AutonomousApplicationRecord(
                    job_id=job.id,
                    company=job.company,
                    title=job.title,
                    url=job.url,
                    platform=real_form.platform,
                    score=float(job.final_score or 0.0),
                    stage=job.stage,
                    status="fill_failed",
                    submitted=False,
                    error=err,
                )

            # Persist question_audits to application_question_audits
            if fill_res.question_audits:
                for audit in fill_res.question_audits:
                    audit_entry = ApplicationQuestionAudit(
                        job_id=job.id,
                        application_id=application.id,
                        platform=real_form.platform,
                        field_key=audit.get("field_key", ""),
                        question_label=audit.get("question_label", ""),
                        control_type=audit.get("control_type", ""),
                        required=audit.get("required", False),
                        answer_value=audit.get("answer_value", ""),
                        answer_source=audit.get("answer_source", "unknown"),
                        truth_guard_status=audit.get("truth_guard_status", "not_evaluated"),
                        dom_verified=audit.get("dom_verified", False),
                        wizard_step=audit.get("wizard_step", 1),
                        error_code=audit.get("error_code"),
                    )
                    self.db.add(audit_entry)
                    # Trace via adapter
                    adapter.trace_question_audit(ctx=run_ctx, audit_entry=audit)
                self.db.commit()

            # Persist portal auth result if available
            if hasattr(fill_res, "portal_auth_result") and fill_res.portal_auth_result:
                auth_result = fill_res.portal_auth_result
                portal_event = PortalAccountEvent(
                    portal_key=auth_result.portal_key,
                    action=auth_result.action,
                    credential_ref_id=auth_result.credential_ref_id,
                    handoff_reason=auth_result.handoff_reason,
                    profile_completed=auth_result.profile_completed,
                    resume_uploaded=auth_result.resume_uploaded,
                )
                self.db.add(portal_event)
                # Trace via adapter
                adapter.trace_portal_auth(ctx=run_ctx, auth_result={
                    "portal": auth_result.portal_key,
                    "account_ref": auth_result.credential_ref_id or "",
                    "auth_method": "password" if auth_result.action in ("logged_in", "account_created") else "none",
                    "mfa_required": auth_result.handoff_reason in ("mfa_required", "otp_required") if auth_result.handoff_reason else False,
                    "success": auth_result.action in ("logged_in", "account_created", "reused_session"),
                    "session_reused": auth_result.action == "reused_session",
                    "error_code": auth_result.handoff_reason or "",
                    "challenge_type": auth_result.handoff_reason or "",
                })
                self.db.commit()

            # Record telemetry for field fills
            for k, val in answers.items():
                adapter.trace_field_fill(
                    ctx=run_ctx,
                    field_name=k,
                    selector_used=labels.get(k, k),
                    value=str(val),
                    success=k not in fill_res.unmatched_fields,
                    error_msg=f"Unmatched field: {k}" if k in fill_res.unmatched_fields else None,
                )

            options_map = {ctrl.key: list(getattr(ctrl, "options", []) or []) for ctrl in real_form.controls}
            section_map = {ctrl.key: str(getattr(ctrl, "section", "application") or "application") for ctrl in real_form.controls}
            required_unmatched = [k for k in (fill_res.unmatched_fields or []) if k in required_keys]
            optional_unmatched = [k for k in (fill_res.unmatched_fields or []) if k not in required_keys]
            if optional_unmatched:
                logger.info("Ignoring optional unmatched fields for %s: %s", job.title, optional_unmatched)

            auth_blocked = bool(fill_res.error and "portal_auth_blocked" in fill_res.error)
            captcha_blocked = bool(fill_res.error and "captcha_detected" in fill_res.error)
            chooser_blocked = bool(fill_res.error and "workday_apply_chooser_stuck" in fill_res.error)
            if (
                auth_blocked
                or captcha_blocked
                or chooser_blocked
                or required_unmatched
                or fill_res.fields_attempted == 0
            ):
                from app.evidence import record_evidence
                from app.models import ReviewTask
                from app.review_queue import open_task

                err = fill_res.error or (f"Unmatched required fields: {required_unmatched}" if required_unmatched else "No form fields detected or attempted on page")
                err_lower = err.lower()
                if captcha_blocked:
                    reason_code = "captcha_detected"
                elif auth_blocked:
                    if "mfa" in err_lower or "2fa" in err_lower or "verification code" in err_lower:
                        reason_code = "mfa_required"
                    elif "captcha" in err_lower:
                        reason_code = "captcha_detected"
                    else:
                        reason_code = "login_required"
                elif chooser_blocked:
                    reason_code = "form_fetch_failed"
                elif fill_res.unmatched_fields:
                    reason_code = "ambiguous_question"
                else:
                    reason_code = "form_fetch_failed"

                prev_stage = job.stage
                job.stage = PipelineStage.needs_review.value
                application.stage = PipelineStage.needs_review.value
                application.last_error = err
                blocked_items = [
                    {
                        "key": k,
                        "label": labels.get(k, k),
                        "section": section_map.get(k, "application"),
                        "required": True,
                        "options": options_map.get(k, []),
                        "reason": f"Unmatched field during browser form fill ({k})",
                    }
                    for k in required_unmatched
                ]
                form_summary = real_form.summary() if hasattr(real_form, "summary") else {"source": real_form.source, "url": real_form.url, "fields_total": len(real_form.controls)}
                application.validation_json = json.dumps(
                    {
                        "ok": False,
                        "form": form_summary,
                        "blockers": [reason_code],
                        "blocked_fields": blocked_items,
                        "planned": answers,
                    },
                    default=str,
                )
                self.db.add(
                    PipelineEvent(
                        job_id=job.id,
                        from_stage=prev_stage,
                        to_stage=PipelineStage.needs_review.value,
                        message=f"Form fill held for review ({reason_code}): {err[:200]}",
                    )
                )
                existing_open = self.db.execute(
                    select(ReviewTask).where(ReviewTask.job_id == job.id, ReviewTask.status == "open")
                ).scalars().first()
                if existing_open is None:
                    detail_lines = [f"- [application] {b['label']} ({b['key']}, {'required' if b['required'] else 'optional'}): {b['reason']}" for b in blocked_items]
                    if captcha_blocked:
                        task_title = f"Verification challenge blocked application for {job.title}"
                        task_detail = (
                            f"An anti-bot or verification challenge blocked the form ({err}). "
                            "Resolve it in a supervised session or configure an approved challenge handler; "
                            "nothing was submitted."
                        )
                    elif auth_blocked:
                        task_title = f"Portal sign-in required for {job.title}"
                        task_detail = (
                            f"Portal authentication blocked ({err}). "
                            f"Enroll or refresh credentials for '{portal_key or real_form.platform}' in Settings > Portal Accounts."
                        )
                    elif chooser_blocked:
                        task_title = f"Application form did not open for {job.title}"
                        task_detail = (
                            f"Workday apply chooser could not advance ({err}). "
                            "Inspect the saved screenshot and open the application entry manually."
                        )
                    else:
                        task_title = f"Missing or unmatched fields on {job.title}"
                        task_detail = f"Blockers: {reason_code}\n" + ("\n".join(detail_lines) if detail_lines else err)
                    open_task(
                        self.db,
                        reason_code=reason_code,
                        title=task_title,
                        detail=task_detail,
                        application=application,
                        job=job,
                        url=job.url,
                    )
                record_evidence(
                    self.db,
                    application,
                    kind="dry_run_review",
                    confirmation_text=f"Form fill stopped for review: {err[:200]}",
                    final_url=job.url,
                    screenshot_path=str(sc_path) if sc_path.exists() else None,
                    payload={"unmatched_fields": fill_res.unmatched_fields, "planned": answers, "reason_code": reason_code},
                    adapter_name=real_form.platform,
                    update_application=False,
                )
                self.db.commit()
                if attempt is not None:
                    _finalize_attempt(self.db, attempt, state="needs_review", error=err)
                adapter.complete_application_run(
                    ctx=run_ctx,
                    success=False,
                    fields_filled_ratio=fill_res.fields_attempted / max(1, len(required_keys)),
                    is_dry_run=not can_submit_live,
                    error_msg=err,
                )
                return AutonomousApplicationRecord(
                    job_id=job.id,
                    company=job.company,
                    title=job.title,
                    url=job.url,
                    platform=real_form.platform,
                    score=float(job.final_score or 0.0),
                    stage=job.stage,
                    status=(
                        "captcha_blocked"
                        if captcha_blocked
                        else ("portal_auth_blocked" if auth_blocked else "fill_failed")
                    ),
                    submitted=False,
                    error=err,
                )

            # 5. Live Submission or Verified Dry-Run Result Handling
            form_summary = real_form.summary() if hasattr(real_form, "summary") else {"source": real_form.source, "url": real_form.url, "fields_total": len(real_form.controls)}
            if can_submit_live:
                from app.evidence import record_evidence
                from app.models import ReviewTask
                from app.review_queue import open_task

                application.attempts = (application.attempts or 0) + 1
                application.mode = "autonomous"
                if fill_res.submitted:
                    prev_stage = job.stage
                    job.stage = PipelineStage.submitted.value
                    application.stage = PipelineStage.submitted.value
                    application.last_error = None
                    application.answers_json = json.dumps(answers, default=str)
                    application.validation_json = json.dumps(
                        {"ok": True, "fields": list(answers.keys()), "form": form_summary, "submitted": True},
                        default=str,
                    )
                    proof_sha = fill_res.post_submit_screenshot_sha256 or "live_submit_proof"
                    self.db.add(
                        PipelineEvent(
                            job_id=job.id,
                            from_stage=prev_stage,
                            to_stage=PipelineStage.submitted.value,
                            message="Application submitted autonomously with verified proof",
                            payload_json=json.dumps({"receipt": fill_res.confirmation_text, "sha256": proof_sha}),
                        )
                    )
                    record_evidence(
                        self.db,
                        application,
                        kind="submission",
                        confirmation_text=fill_res.confirmation_text or "Application submitted successfully",
                        candidate_id=fill_res.candidate_id,
                        final_url=getattr(fill_res, "final_url", None) or job.url,
                        screenshot_path=str(post_sc_path) if post_sc_path.exists() else None,
                        payload={"answers": answers, "sha256": proof_sha},
                        adapter_name=real_form.platform,
                    )
                    # Auto-close any open review tasks for this submitted job
                    for open_t in self.db.execute(
                        select(ReviewTask).where(ReviewTask.job_id == job.id, ReviewTask.status == "open")
                    ).scalars():
                        open_t.status = "auto_closed"
                        open_t.resolved_at = datetime.now(UTC)
                    self.db.commit()
                    if attempt is not None:
                        _finalize_attempt(self.db, attempt, state="submitted")
                    record_success(self.db, real_form.platform)

                    # Schedule 7 and 14-day follow-up
                    schedule_follow_up(self.db, job.id)

                    adapter.complete_application_run(
                        ctx=run_ctx,
                        success=True,
                        fields_filled_ratio=1.0,
                        is_dry_run=False,
                        receipt_hash=proof_sha,
                        confirmation_screenshot_uri=str(post_sc_path) if post_sc_path.exists() else None,
                    )

                    return AutonomousApplicationRecord(
                        job_id=job.id,
                        company=job.company,
                        title=job.title,
                        url=job.url,
                        platform=real_form.platform,
                        score=float(job.final_score or 0.0),
                        stage=job.stage,
                        status="submitted_live",
                        submitted=True,
                        confirmation_receipt=fill_res.confirmation_text,
                        candidate_id=fill_res.candidate_id,
                        evidence_sha256=proof_sha,
                    )
                else:
                    err = fill_res.error or "Submission not confirmed"
                    err_lower = err.lower()
                    is_pre_submit_block = (
                        "Blocked live submit" in err
                        or "Could not locate" in err
                        or "Unresolved CAPTCHA" in err
                        or "Live submission is locked" in err
                        or "navigation_origin_blocked" in err
                        or "captcha_detected" in err_lower
                        or "verification challenge" in err_lower
                        or "workday_apply_chooser_stuck" in err_lower
                    )
                    if is_pre_submit_block:
                        target_stage = PipelineStage.needs_review.value
                        if (
                            "unresolved captcha" in err_lower
                            or "captcha_detected" in err_lower
                            or "captcha" in err_lower
                            or "verification challenge" in err_lower
                        ):
                            review_reason = "captcha_detected"
                        elif "navigation_origin_blocked" in err_lower or "workday_apply_chooser_stuck" in err_lower:
                            review_reason = "form_fetch_failed"
                        elif "blocked live submit" in err_lower or "could not locate" in err_lower:
                            review_reason = "ambiguous_question"
                        else:
                            review_reason = "decision_review"
                        evidence_kind = "dry_run_review"
                        task_hold = True
                        attempt_state = "needs_review"
                        failure_code = review_reason
                        failure_stage = "pre_submit"
                        task_title = f"Live submission blocked for {job.title} at {job.company}"
                        task_detail = f"Pre-submit gate held application for review ({review_reason}): {err}"
                        event_msg = f"Live submission blocked before submit ({review_reason}): {err[:200]}"
                    else:
                        target_stage = PipelineStage.submission_uncertain.value
                        review_reason = "submission_confirmation_uncertain"
                        evidence_kind = "submission"
                        task_hold = False
                        attempt_state = "unknown"
                        failure_code = "submission_uncertain"
                        failure_stage = "submit"
                        task_title = f"Unconfirmed submission for {job.title} at {job.company}"
                        task_detail = (
                            f"Live submission outcome was not confirmed ({err}). "
                            "Inspect post-submit screenshot evidence before retrying to avoid duplicate applications."
                        )
                        event_msg = f"Live submission held for review: {err[:200]}"

                    prev_stage = job.stage
                    job.stage = target_stage
                    application.stage = target_stage
                    application.last_error = err
                    application.answers_json = json.dumps(answers, default=str)
                    application.validation_json = json.dumps(
                        {
                            "ok": False,
                            "form": form_summary,
                            "blockers": [review_reason],
                            "blocked_fields": [],
                            "planned": answers,
                            "last_error": err,
                        },
                        default=str,
                    )
                    self.db.add(
                        PipelineEvent(
                            job_id=job.id,
                            from_stage=prev_stage,
                            to_stage=target_stage,
                            message=event_msg,
                        )
                    )
                    record_evidence(
                        self.db,
                        application,
                        kind=evidence_kind,
                        confirmation_text=err,
                        final_url=getattr(fill_res, "final_url", None) or job.url,
                        screenshot_path=str(post_sc_path) if post_sc_path.exists() else (str(sc_path) if sc_path.exists() else None),
                        payload={"answers": answers, "error": err, "reason_code": review_reason},
                        adapter_name=real_form.platform,
                        allow_sufficient=False,
                        update_application=not is_pre_submit_block,
                    )
                    existing_open = self.db.execute(
                        select(ReviewTask).where(ReviewTask.job_id == job.id, ReviewTask.status == "open")
                    ).scalars().first()
                    if existing_open is None:
                        open_task(
                            self.db,
                            reason_code=review_reason,
                            title=task_title,
                            detail=task_detail,
                            application=application,
                            job=job,
                            url=job.url,
                            hold=task_hold,
                        )
                    self.db.commit()
                    if attempt is not None:
                        _finalize_attempt(self.db, attempt, state=attempt_state, error=err)
                    record_failure(
                        self.db,
                        real_form.platform,
                        failure_code,
                        failure_stage,
                        retryable=False,
                        normalized_error=err,
                    )
                    adapter.complete_application_run(
                        ctx=run_ctx,
                        success=False,
                        fields_filled_ratio=fill_res.fields_attempted / max(1, len(required_keys)),
                        is_dry_run=False,
                        error_msg=err,
                    )
                    return AutonomousApplicationRecord(
                        job_id=job.id,
                        company=job.company,
                        title=job.title,
                        url=job.url,
                        platform=real_form.platform,
                        score=float(job.final_score or 0.0),
                        stage=job.stage,
                        status="captcha_blocked" if review_reason == "captcha_detected" else ("submission_blocked" if is_pre_submit_block else "submission_failed"),
                        submitted=False,
                        error=err,
                    )
            elif not fill_res.success:
                from app.evidence import record_evidence
                from app.models import ReviewTask
                from app.review_queue import open_task

                err = fill_res.error or "Form fill verification failed"
                terminal_stages = {
                    PipelineStage.submitted.value,
                    PipelineStage.confirmed.value,
                    PipelineStage.duplicate.value,
                    PipelineStage.closed.value,
                    PipelineStage.withdrawn.value,
                    PipelineStage.rejected.value,
                    PipelineStage.failed.value,
                    PipelineStage.submission_uncertain.value,
                    PipelineStage.submission_unknown.value,
                }
                application.last_error = err
                application.answers_json = json.dumps(answers, default=str)
                application.validation_json = json.dumps(
                    {
                        "ok": False,
                        "form": form_summary,
                        "blockers": ["dry_run_fill_failed"],
                        "blocked_fields": [],
                        "planned": answers,
                        "last_error": err,
                    },
                    default=str,
                )
                prev_stage = job.stage
                if application.stage not in terminal_stages:
                    application.stage = PipelineStage.needs_review.value
                if job.stage not in terminal_stages:
                    job.stage = PipelineStage.needs_review.value
                    self.db.add(
                        PipelineEvent(
                            job_id=job.id,
                            from_stage=prev_stage,
                            to_stage=PipelineStage.needs_review.value,
                            message=f"Dry-run form fill stopped for review: {err[:200]}",
                        )
                    )
                existing_open = self.db.execute(
                    select(ReviewTask).where(ReviewTask.job_id == job.id, ReviewTask.status == "open")
                ).scalars().first()
                if existing_open is None:
                    open_task(
                        self.db,
                        reason_code="form_fetch_failed",
                        title=f"Dry-run form fill failed for {job.title}",
                        detail=err,
                        application=application,
                        job=job,
                        url=job.url,
                    )
                record_evidence(
                    self.db,
                    application,
                    kind="dry_run_review",
                    confirmation_text=f"Dry-run verification failed: {err[:200]}",
                    final_url=job.url,
                    screenshot_path=str(sc_path) if sc_path.exists() else None,
                    payload={"planned": answers, "error": err},
                    adapter_name=real_form.platform,
                    allow_sufficient=False,
                    update_application=False,
                )
                self.db.commit()
                record_failure(
                    self.db,
                    real_form.platform,
                    "dry_run_fill_failed",
                    "dry_run",
                    retryable=False,
                    normalized_error=err,
                )
                adapter.complete_application_run(
                    ctx=run_ctx,
                    success=False,
                    fields_filled_ratio=fill_res.fields_attempted / max(1, len(required_keys)),
                    is_dry_run=True,
                    error_msg=err,
                )
                return AutonomousApplicationRecord(
                    job_id=job.id,
                    company=job.company,
                    title=job.title,
                    url=job.url,
                    platform=real_form.platform,
                    score=float(job.final_score or 0.0),
                    stage=job.stage,
                    status="fill_failed",
                    submitted=False,
                    error=err,
                )
            else:
                # Verified Dry-Run Mode
                from app.evidence import record_evidence

                proof_hash = hashlib.sha256(
                    f"{job.id}:{job.url}:{sorted(answers.items())}".encode()
                ).hexdigest()
                adapter.complete_application_run(
                    ctx=run_ctx,
                    success=True,
                    fields_filled_ratio=1.0,
                    is_dry_run=True,
                    receipt_hash=proof_hash,
                    confirmation_screenshot_uri=str(sc_path) if sc_path.exists() else None,
                )
                application.last_error = None
                application.answers_json = json.dumps(answers, default=str)
                application.validation_json = json.dumps(
                    {"ok": True, "fields": list(fill_res.field_reports.keys()), "form": form_summary},
                    default=str,
                )
            terminal_stages = {
                PipelineStage.submitted.value,
                PipelineStage.confirmed.value,
                PipelineStage.duplicate.value,
                PipelineStage.closed.value,
                PipelineStage.withdrawn.value,
                PipelineStage.rejected.value,
                PipelineStage.failed.value,
                PipelineStage.submission_uncertain.value,
                PipelineStage.submission_unknown.value,
            }
            if application.stage not in terminal_stages:
                application.stage = PipelineStage.ready_to_apply.value
            record_evidence(
                self.db,
                application,
                kind="dry_run",
                confirmation_text="Autonomous browser dry-run verified successfully",
                final_url=job.url,
                screenshot_path=str(sc_path) if sc_path.exists() else None,
                payload={"dry_run_hash": proof_hash, "fields_filled": len(fill_res.field_reports)},
                adapter_name=real_form.platform,
                update_application=False,
            )
            if job.stage not in terminal_stages:
                self.db.add(
                    PipelineEvent(
                        job_id=job.id,
                        from_stage=job.stage,
                        to_stage=PipelineStage.ready_to_apply.value,
                        message="Autonomous browser dry-run verified successfully",
                        payload_json=json.dumps(
                            {"dry_run_hash": proof_hash, "fields_filled": len(fill_res.field_reports)}
                        ),
                    )
                )
                job.stage = PipelineStage.ready_to_apply.value
            self.db.commit()
            record_success(self.db, real_form.platform)

            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform=real_form.platform,
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="dry_run_verified",
                submitted=False,
                evidence_sha256=fill_res.screenshot_sha256 or proof_hash,
            )
