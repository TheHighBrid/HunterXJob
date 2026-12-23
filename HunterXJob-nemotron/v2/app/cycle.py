"""Continuous-run cycles: discover -> liveness -> score -> prepare -> dry-run.

A cycle is bounded and conservative:

* It is skipped when the global kill switch is engaged, when the owner paused
  the scheduler (``scheduler_paused`` flag) or during quiet hours, and it stops
  early if the kill switch is engaged mid-cycle.
* "liveness" re-checks queued postings whose check is due (bounded by
  ``CYCLE_MAX_LIVENESS``); see :mod:`app.job_liveness`. Prepare and dry-run
  also confirm the posting is live first, and linked duplicates are never
  prepared or dry-run (:mod:`app.dedup`).
* "prepare" only drafts materials with the local model for shortlisted jobs.
  The owner still approves each application; the cycle never approves.
* "dry-run" only runs for applications the owner already approved
  (``ready_to_apply``), needs ``AUTOMATION_ENABLED=true``, and respects the
  daily submission cap and the daily dry-run cap. It calls the same
  ``execute_apply`` as the API, which never submits. If a result ever claimed
  a submission, the cycle engages the kill switch and stops.
* Cycles never overlap: a process-wide lock plus an ``flock`` on a lock file
  (so a CLI run and the API's scheduler cannot run at the same time).
* Every cycle, including skips, is recorded in ``scheduler_cycles``.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from app.adapter_runtime import platform_for_job
from app.ai import LocalAI
from app.backup import create_backup, latest_backup_time
from app.config import Settings
from app.credential_store import redact_secrets
from app.discovery import JobRecord, configured_sources, discover_all, discover_run, upsert_records
from app.flags import is_enabled, kill_switch_engaged, set_flag, submit_kill_switch_engaged
from app.job_liveness import CheckContext, Probe, ensure_live, hint_missing_from_feed, run_due_checks
from app.material_store import MaterialsError, materials_ready
from app.material_workflow import generate_for_application
from app.models import Application, ApplicationMaterial, Job, PipelineStage, ReviewTask, SchedulerCycle, iso_utc
from app.pipeline import execute_apply, score_pending_jobs
from app.profile import readiness, verified_profile
from app.resume_facts import read_resume_facts
from app.scheduler import (
    advance_cursor,
    build_daily_digest,
    day_start_utc,
    dry_runs_today,
    enqueue_action,
    in_quiet_hours,
    is_circuit_open,
    is_company_blacklisted,
    local_now,
    record_failure,
    record_success,
    submissions_today,
)

if TYPE_CHECKING:
    from app.real_forms import FormProvider

try:  # POSIX only (Linux, Android/Termux); elsewhere only the in-process lock applies.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

STEPS = ("discover", "liveness", "score", "prepare", "dry_run")
TICK_SECONDS = 30.0
_NON_BLOCKING_REVIEW_REASONS = frozenset({"liveness_review"})


def _has_open_blocking_task(db: Session, job_id: str | None, application_id: str | None) -> bool:
    filters = []
    if job_id:
        filters.append(ReviewTask.job_id == job_id)
    if application_id:
        filters.append(ReviewTask.application_id == application_id)
    if not filters:
        return False
    return (
        db.execute(
            select(ReviewTask.id)
            .where(
                ReviewTask.status == "open",
                ReviewTask.reason_code.notin_(_NON_BLOCKING_REVIEW_REASONS),
                or_(*filters),
            )
            .limit(1)
        ).first()
        is not None
    )


class LiveSubmissionLockViolation(RuntimeError):
    """A dry-run reported a submission. This must never happen."""


class CycleLock:
    """Non-blocking cross-thread and cross-process lock for cycles."""

    _process_lock = threading.Lock()

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: int | None = None

    def acquire(self) -> bool:
        if not CycleLock._process_lock.acquire(blocking=False):
            return False
        try:
            if self.path.is_symlink():
                raise ValueError(f"cycle lock path cannot be a symlink: {self.path}")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.parent.is_symlink():
                raise ValueError(f"cycle lock directory cannot be a symlink: {self.path.parent}")
            open_flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(self.path, open_flags, 0o600)
            try:
                if fcntl is not None:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        os.close(fd)
                        CycleLock._process_lock.release()
                        return False
            except BaseException:
                os.close(fd)
                raise
            self._fd = fd
            return True
        except BaseException:
            CycleLock._process_lock.release()
            raise

    def release(self) -> None:
        try:
            if self._fd is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(self._fd, fcntl.LOCK_UN)
                finally:
                    try:
                        os.close(self._fd)
                    finally:
                        self._fd = None
        finally:
            CycleLock._process_lock.release()

    def busy(self) -> bool:
        if self._fd is not None:
            return True
        if not self.acquire():
            return True
        self.release()
        return False


@dataclass(slots=True)
class CycleDeps:
    """Collaborators a cycle uses; tests replace them to stay offline."""

    discover: Callable[[Settings, list[str]], list[JobRecord]] = discover_all
    resume_loader: Callable[[], str] = read_resume_facts
    ai_factory: Callable[[Settings], LocalAI] = LocalAI
    form_provider: FormProvider | None = None
    liveness_probe: Probe | None = None


@dataclass(slots=True)
class _Context:
    resume: str = ""
    ai_ok: bool = False
    aborted: bool = False
    notes: list[str] = field(default_factory=list)


def cycle_to_dict(cycle: SchedulerCycle) -> dict[str, Any]:
    return {
        "id": cycle.id,
        "trigger": cycle.trigger,
        "status": cycle.status,
        "reason": cycle.reason,
        "error": cycle.error,
        "started_at": iso_utc(cycle.started_at),
        "finished_at": iso_utc(cycle.finished_at),
        "steps": json.loads(cycle.steps_json) if cycle.steps_json else {},
    }


def recent_cycles(db: Session, limit: int = 20) -> list[dict[str, Any]]:
    rows = db.execute(select(SchedulerCycle).order_by(SchedulerCycle.started_at.desc()).limit(max(1, min(limit, 200)))).scalars()
    return [cycle_to_dict(row) for row in rows]


def _skipped(reason: str) -> dict[str, Any]:
    return {"status": "skipped", "reason": reason}


class CycleRunner:
    def __init__(
        self,
        settings: Settings,
        session_factory: Callable[[], Session],
        lock_path: Path = Path("run/cycle.lock"),
        deps: CycleDeps | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.lock = CycleLock(lock_path)
        self.deps = deps or CycleDeps()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._current_cycle_id: str | None = None
        self.next_run_at: datetime | None = None
        self.last_backup: dict[str, Any] | None = None

    # ----------------------------------------------------------------- running

    def run_once(self, trigger: str = "manual") -> dict[str, Any]:
        """Run one cycle now (or record why it could not run) and return its record."""
        if not self.lock.acquire():
            return self._record_overlap(trigger)
        try:
            with self.session_factory() as db:
                self._mark_interrupted(db)
                cycle = SchedulerCycle(trigger=trigger, status="running")
                db.add(cycle)
                db.commit()
                self._current_cycle_id = cycle.id
                # The ledger must record any failure, and the scheduler thread must survive it.
                try:
                    status, reason, steps = self._execute(db)
                    error = None
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    logger.exception("cycle %s failed", cycle.id)
                    db.rollback()
                    status, reason, steps, error = "failed", "unexpected error", {}, f"{type(exc).__name__}: {exc}"
                cycle = db.get(SchedulerCycle, cycle.id)
                cycle.status = status
                cycle.reason = reason
                cycle.error = error
                cycle.steps_json = json.dumps(steps, default=str)
                cycle.finished_at = datetime.now(UTC)
                db.commit()
                return cycle_to_dict(cycle)
        finally:
            self._current_cycle_id = None
            self.lock.release()

    def _record_overlap(self, trigger: str) -> dict[str, Any]:
        with self.session_factory() as db:
            now = datetime.now(UTC)
            cycle = SchedulerCycle(
                trigger=trigger, status="skipped", reason="previous cycle still running", started_at=now, finished_at=now
            )
            db.add(cycle)
            db.commit()
            return cycle_to_dict(cycle)

    @staticmethod
    def _mark_interrupted(db: Session) -> None:
        # We hold the lock, so any cycle still marked running died with its process.
        for row in db.execute(select(SchedulerCycle).where(SchedulerCycle.status == "running")).scalars():
            row.status = "interrupted"
            row.finished_at = datetime.now(UTC)
            row.reason = "process stopped before the cycle finished"
        db.commit()

    def _gate(self, db: Session) -> str | None:
        if kill_switch_engaged(db):
            return "global kill switch engaged"
        if is_enabled(db, "scheduler_paused"):
            return "scheduler paused"
        if in_quiet_hours(local_now(self.settings), self.settings.quiet_hours_start, self.settings.quiet_hours_end):
            return "quiet hours"
        return None

    def _execute(self, db: Session) -> tuple[str, str | None, dict[str, Any]]:
        gate = self._gate(db)
        if gate:
            return "skipped", gate, {}
        ctx = _Context(resume=self.deps.resume_loader().strip())
        if ctx.resume:
            ctx.ai_ok = bool(self.deps.ai_factory(self.settings).health().get("ok"))
        handlers = {"discover": self._discover, "liveness": self._liveness, "score": self._score,
                    "prepare": self._prepare, "dry_run": self._dry_run}
        steps: dict[str, Any] = {}
        for name in STEPS:
            if ctx.aborted or kill_switch_engaged(db):
                ctx.aborted = True
                steps[name] = _skipped("global kill switch engaged")
                continue
            steps[name] = self._guarded(db, name, handlers[name], ctx)
        if ctx.aborted:
            return "aborted", "global kill switch engaged during the cycle", steps
        errors = [name for name, step in steps.items() if step.get("status") == "error" or step.get("errors")]
        return ("completed_with_errors" if errors else "completed"), None, steps

    @staticmethod
    def _guarded(db: Session, name: str, handler: Callable[[Session, _Context], dict[str, Any]], ctx: _Context) -> dict[str, Any]:
        # One failing step is recorded and must not stop the others.
        try:
            return handler(db, ctx)
        except LiveSubmissionLockViolation:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            logger.exception("cycle step %s failed", name)
            db.rollback()
            return {"status": "error", "error": f"{type(exc).__name__}: {exc}"}

    # ------------------------------------------------------------------- steps

    def _discover(self, db: Session, _ctx: _Context) -> dict[str, Any]:
        s = self.settings
        sources = configured_sources(s)
        if not sources:
            return _skipped("no job sources configured (GREENHOUSE_BOARD_TOKENS / LEVER_COMPANIES / ASHBY_ORGS)")
        errors: list[str] = []
        skipped: list[dict[str, str]] = []
        if self.deps.discover is discover_all:
            run = discover_run(s, db=db)
            records = run.records
            errors = run.errors
            complete = set(run.complete_boards)
            skipped = [{"source": src, "board": brd, "reason": rsn} for src, brd, rsn in run.skipped_boards]
        else:
            records = self.deps.discover(s, errors)
            failed = {error.split(": ", 1)[0] for error in errors}
            for error in errors:
                head = error.split(": ", 1)[0]
                src = head.split(":", 1)[0] if ":" in head else "unknown"
                brd = head.split(":", 1)[1].lower() if ":" in head else ""
                record_failure(db, src, "discover_error", "discover", retryable=True, normalized_error=error)
                if brd:
                    advance_cursor(db, f"{src}:{brd}", success=False)
            complete = {(source, board.lower()) for source, board in sources if f"{source}:{board}" not in failed}
        result = upsert_records(db, records)
        # Boards that answered completely: queued postings they no longer list get an early liveness check.
        seen = {record.canonical_id for record in records}
        hinted = sum(
            hint_missing_from_feed(db, source, board.lower(), seen)
            for source, board in sources if (source, board.lower()) in complete
        )
        payload: dict[str, Any] = {
            "status": "ok",
            "discovered": len(records),
            "added": result.added,
            "duplicates": result.duplicates,
            "missing_from_feed": hinted,
            "errors": errors[:20],
        }
        if skipped:
            payload["skipped"] = skipped
        return payload

    def _liveness(self, db: Session, _ctx: _Context) -> dict[str, Any]:
        if self.settings.cycle_max_liveness == 0:
            return _skipped("CYCLE_MAX_LIVENESS=0")
        summary = run_due_checks(db, self.settings, CheckContext(probe=self.deps.liveness_probe))
        return {"status": "ok", **summary}

    def _score(self, db: Session, ctx: _Context) -> dict[str, Any]:
        if not ctx.resume:
            return _skipped("resume facts are not configured")
        if self.settings.cycle_max_score == 0:
            return _skipped("CYCLE_MAX_SCORE=0")
        processed = score_pending_jobs(db, self.settings, ctx.resume, use_ai=ctx.ai_ok, limit=self.settings.cycle_max_score)
        return {"status": "ok", "processed": processed, "ai_used": ctx.ai_ok}

    def _prepare(self, db: Session, ctx: _Context) -> dict[str, Any]:
        # Materials come from verified profile facts (deterministic template;
        # optional guarded LLM rewording), so the local AI is not required.
        missing = readiness(verified_profile(db))
        if missing:
            return _skipped("profile is not ready: " + "; ".join(missing))
        budget = max(0, self.settings.cycle_max_prepare)
        if budget == 0:
            return _skipped("CYCLE_MAX_PREPARE=0")
        excluded_prepare_app_stages = (
            PipelineStage.submitted.value,
            PipelineStage.confirmed.value,
            PipelineStage.submit_pending.value,
            PipelineStage.submission_unknown.value,
            PipelineStage.submission_uncertain.value,
            PipelineStage.applying.value,
            PipelineStage.rejected.value,
            PipelineStage.withdrawn.value,
            PipelineStage.closed.value,
            PipelineStage.duplicate.value,
        )
        has_materials = exists().where(ApplicationMaterial.application_id == Application.id)
        rows_query = (
            select(Application).join(Job)
            .where(
                Job.stage == PipelineStage.shortlisted.value,
                Job.duplicate_of_id.is_(None),
                Application.stage.notin_(excluded_prepare_app_stages),
                ~has_materials,
            )
            .order_by(Job.final_score.desc().nullslast())
        )
        candidates = [
            app
            for app in db.execute(rows_query).scalars()
            if not is_company_blacklisted(self.settings, app.job.company)
        ]
        results = []
        for application in candidates:
            if len(results) >= budget:
                break
            if kill_switch_engaged(db):
                ctx.aborted = True
                break
            if is_company_blacklisted(self.settings, application.job.company):
                continue
            if _has_open_blocking_task(db, application.job_id, application.id):
                continue
            gate = ensure_live(db, self.settings, application.job, action="prepare",
                               ctx=CheckContext(probe=self.deps.liveness_probe))
            if not gate.allowed:
                results.append({"application_id": application.id, "stage": application.stage,
                                "error": f"not prepared: posting liveness is {gate.status} ({gate.reason})"})
                continue
            try:
                rows = generate_for_application(db, self.settings, application.id)
            except MaterialsError as exc:
                results.append({"application_id": application.id, "stage": application.stage, "error": exc.detail})
                continue
            results.append({"application_id": application.id, "stage": application.stage, "error": None,
                            "materials": [row.id for row in rows]})
        return {"status": "ok", "prepared": results, "note": "draft materials await owner approval"}

    def _dry_run_budget(self, db: Session) -> tuple[int, str | None]:
        s = self.settings
        if submit_kill_switch_engaged(db):
            return 0, "global submit kill switch engaged"
        if in_quiet_hours(local_now(s), s.quiet_hours_start, s.quiet_hours_end):
            return 0, "quiet hours"
        if not s.automation_enabled:
            return 0, "automation disabled (AUTOMATION_ENABLED=false)"
        since = day_start_utc(s)
        if submissions_today(db, since, include_pending=True) >= s.max_applications_per_day:
            return 0, "daily application cap reached"
        remaining = s.max_dry_runs_per_day - dry_runs_today(db, since)
        if remaining <= 0:
            return 0, "daily dry-run cap reached"
        budget = max(0, min(s.cycle_max_dry_runs, remaining))
        return budget, None if budget > 0 else "CYCLE_MAX_DRY_RUNS=0"

    def _dry_run(self, db: Session, ctx: _Context) -> dict[str, Any]:
        budget, reason = self._dry_run_budget(db)
        if reason:
            return _skipped(reason)
        excluded_app_stages = (
            PipelineStage.submitted.value,
            PipelineStage.confirmed.value,
            PipelineStage.submit_pending.value,
            PipelineStage.submission_unknown.value,
            PipelineStage.submission_uncertain.value,
            PipelineStage.rejected.value,
            PipelineStage.withdrawn.value,
            PipelineStage.closed.value,
            PipelineStage.duplicate.value,
        )
        rows_query = (
            select(Application).join(Job)
            .where(
                Job.stage == PipelineStage.ready_to_apply.value,
                Job.duplicate_of_id.is_(None),
                Application.stage.notin_(excluded_app_stages),
            )
            .order_by(Job.final_score.desc().nullslast())
        )
        candidates = list(db.execute(rows_query).scalars())
        results = []
        attempted = 0
        for application in candidates:
            if attempted >= budget:
                break
            if kill_switch_engaged(db):
                ctx.aborted = True
                break
            if is_company_blacklisted(self.settings, application.job.company):
                results.append({"application_id": application.id, "status": "skipped", "reason": "employer excluded"})
                continue
            if _has_open_blocking_task(db, application.job_id, application.id):
                results.append({"application_id": application.id, "status": "deferred", "reason": "open_review_task"})
                continue
            if not materials_ready(db, application):
                results.append({"application_id": application.id, "status": "deferred", "reason": "materials_not_ready"})
                continue
            attempted += 1
            results.append(self._dry_run_one(db, application.id))
        return {"status": "ok", "attempted": attempted, "results": results, "submitted": 0}

    def _dry_run_one(self, db: Session, application_id: str) -> dict[str, Any]:
        application = db.get(Application, application_id)
        platform = ""
        if application is not None:
            platform = platform_for_job(application.job)
            if platform and is_circuit_open(db, platform):
                return {"application_id": application_id, "status": "deferred", "reason": f"circuit_open:{platform}"}
            gate = ensure_live(db, self.settings, application.job, action="dry_run",
                               ctx=CheckContext(probe=self.deps.liveness_probe))
            if not gate.allowed:
                return {"application_id": application_id, "status": "deferred", "reason": f"liveness_{gate.status}"}
        try:
            result = execute_apply(db, self.settings, application_id, form_provider=self.deps.form_provider)
        except (RuntimeError, ValueError) as exc:
            return {"application_id": application_id, "status": "refused", "reason": str(exc)}
        if not isinstance(result, dict) or result.get("submitted") is not False:
            db.rollback()
            set_flag(db, "global_kill_switch", True, "engaged by scheduler: a dry-run reported a submission")
            raise LiveSubmissionLockViolation(f"dry-run for {application_id} did not report submitted=False")
        if platform and application is not None:
            self._record_dry_run_outcome(db, application, platform, result)
        return {"application_id": application_id, "status": result.get("status"), "reason": result.get("reason")}

    @staticmethod
    def _record_dry_run_outcome(
        db: Session,
        application: Application,
        platform: str,
        result: dict[str, object],
    ) -> None:
        status = result.get("status")
        reason = str(result.get("reason") or "")
        if status == "dry_run_complete":
            record_success(db, platform)
            return
        if status != "needs_review":
            return
        if reason in {
            "captcha_detected",
            "anti_bot_challenge",
            "blocked_by_bot_check",
            "login_required",
            "mfa_required",
            "auth_required",
            "challenge_required",
        } or reason.startswith(("captcha", "auth_", "mfa_", "login_", "anti_bot", "blocked_by_bot")):
            action_type = (
                "challenge"
                if any(token in reason for token in ("captcha", "challenge", "bot"))
                else ("mfa" if "mfa" in reason else "auth")
            )
            enqueue_action(
                db,
                action_key=f"{platform}:{reason}:{application.job_id}",
                action_type=action_type,
                portal=platform,
                metadata=json.dumps({
                    "application_id": application.id,
                    "job_id": application.job_id,
                    "reason": reason,
                    "url": application.job.url,
                }),
            )
        elif reason == "form_fetch_failed" or reason.startswith(("http_", "timeout")):
            detail = str(result.get("detail") or reason)
            detail_lower = detail.lower()
            retryable = reason in {"timeout", "http_429", "http_502", "http_503", "http_504"} or any(
                marker in detail_lower for marker in ("429", "502", "503", "504", "timeout", "timed out")
            )
            record_failure(
                db,
                platform,
                reason,
                "dry_run",
                retryable=retryable,
                normalized_error=detail,
            )

    # ------------------------------------------------------------- background

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="hunterx-scheduler", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout)

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def trigger_async(self) -> bool:
        """Start a manual cycle in the background. False if one is already running."""
        if self.lock.busy():
            return False
        threading.Thread(target=self.run_once, args=("manual",), name="hunterx-manual-cycle", daemon=True).start()
        return True

    def _loop(self) -> None:
        if self.settings.continuous_run_enabled:
            self.next_run_at = datetime.now(UTC) + timedelta(seconds=self.settings.cycle_startup_delay_seconds)
        while not self._stop.is_set():
            if self.next_run_at is not None and datetime.now(UTC) >= self.next_run_at:
                self.run_once("scheduled")
                interval = timedelta(minutes=max(1, self.settings.cycle_interval_minutes))
                self.next_run_at = datetime.now(UTC) + interval
            self.maybe_backup()
            self._stop.wait(TICK_SECONDS)

    def maybe_backup(self, now: datetime | None = None) -> dict[str, Any] | None:
        hours = self.settings.backup_interval_hours
        if hours <= 0:
            return None
        now = now or datetime.now(UTC)
        backup_dir = Path(self.settings.backup_dir)
        latest = latest_backup_time(backup_dir)
        if latest is not None and now - latest < timedelta(hours=hours):
            return None
        started = time.monotonic()
        try:
            result = create_backup(self.settings.database_file, backup_dir, self.settings.backup_retention)
            self.last_backup = {"ok": True, "path": str(result.path), "pruned": len(result.pruned),
                                "seconds": round(time.monotonic() - started, 2), "at": now.isoformat()}
        except (OSError, RuntimeError) as exc:
            safe_err = redact_secrets(str(exc))
            logger.warning("scheduled backup failed: %s", safe_err)
            self.last_backup = {"ok": False, "error": safe_err, "at": now.isoformat()}
        return self.last_backup

    def daily_digest(self, db: Session, now: datetime | None = None) -> dict[str, Any]:
        """Return a redacted 24h operating continuity digest."""
        return build_daily_digest(db, self.settings, now=now)

    # ----------------------------------------------------------------- status

    def status(self, db: Session) -> dict[str, Any]:
        s = self.settings
        since = day_start_utc(s)
        running_row = db.execute(select(SchedulerCycle).where(SchedulerCycle.status == "running")).scalars().first()
        latest = latest_backup_time(Path(s.backup_dir))
        return {
            "continuous_run_enabled": s.continuous_run_enabled,
            "scheduler_thread_alive": self.alive,
            "paused": is_enabled(db, "scheduler_paused"),
            "kill_switch": kill_switch_engaged(db),
            "automation_enabled": s.automation_enabled,
            "live_submission": "locked: cycles only run dry-runs and never submit",
            "cycle_in_progress": self._current_cycle_id is not None or running_row is not None,
            "current_cycle_id": self._current_cycle_id or (running_row.id if running_row else None),
            "interval_minutes": s.cycle_interval_minutes,
            "next_run_at": self.next_run_at.isoformat() if self.next_run_at else None,
            "quiet_hours": {
                "start": s.quiet_hours_start,
                "end": s.quiet_hours_end,
                "timezone": s.timezone,
                "active": in_quiet_hours(local_now(s), s.quiet_hours_start, s.quiet_hours_end),
            },
            "limits": {
                "cycle_max_score": s.cycle_max_score,
                "cycle_max_prepare": s.cycle_max_prepare,
                "cycle_max_dry_runs": s.cycle_max_dry_runs,
                "max_dry_runs_per_day": s.max_dry_runs_per_day,
                "max_applications_per_day": s.max_applications_per_day,
            },
            "today": {"dry_runs": dry_runs_today(db, since), "submissions": submissions_today(db, since)},
            "backup": {
                "interval_hours": s.backup_interval_hours,
                "latest_at": latest.isoformat() if latest else None,
                "last_result": self.last_backup,
            },
            "last_cycle": next(iter(recent_cycles(db, 1)), None),
        }
