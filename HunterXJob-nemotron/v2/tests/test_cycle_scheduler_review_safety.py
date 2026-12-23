from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from profile_helpers import approve_drafts, load_example_profile
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import cycle as cycle_module
from app import pipeline
from app.config import Settings
from app.cycle import CycleDeps, CycleLock, CycleRunner
from app.db import Base
from app.flags import ensure_flags, is_enabled, set_flag
from app.material_workflow import generate_for_application
from app.models import (
    Application,
    ApplicationMaterial,
    Job,
    PipelineStage,
    ReviewTask,
)
from app.review_actions import (
    ReviewActionError,
    approve_task,
    clear_uncertain_hold,
    reject_task,
    resolve_task,
)
from app.scheduler import can_run_unattended, in_quiet_hours


def _session_factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        ensure_flags(db)
        load_example_profile(db)
    return Session


def _settings(tmp_path, **overrides) -> Settings:
    base = {
        "database_path": str(tmp_path / "test.db"),
        "backup_dir": str(tmp_path / "backups"),
        "materials_dir": str(tmp_path / "materials"),
        "automation_enabled": True,
        "quiet_hours_start": "00:00",
        "quiet_hours_end": "00:00",
        "cycle_startup_delay_seconds": 0,
        "blacklisted_companies": "EvilCorp",
    }
    base.update(overrides)
    return Settings(_env_file=None, **base)


def _job(
    db,
    *,
    ext: str,
    company: str = "GoodCo",
    stage: str = PipelineStage.ready_to_apply.value,
    liveness: str = "live",
    score: float = 90.0,
) -> Job:
    job = Job(
        source="greenhouse",
        external_id=ext,
        title=f"Role {ext}",
        company=company,
        location="Ottawa, Canada",
        url=f"https://boards.greenhouse.io/goodco/jobs/{ext}",
        description="Fraud investigation role",
        stage=stage,
        platform="greenhouse",
        liveness=liveness,
        final_score=score,
    )
    db.add(job)
    db.commit()
    return job


def _app(
    db,
    job: Job,
    *,
    stage: str | None = None,
    last_error: str | None = None,
) -> Application:
    app = Application(
        job_id=job.id,
        stage=stage or job.stage,
        mode="dry_run",
        adapter_name="greenhouse",
        last_error=last_error,
    )
    db.add(app)
    db.commit()
    return app


def _approve_materials(db, settings: Settings, job: Job, app: Application, *, stage: str) -> None:
    """Generate and approve deterministic materials, then pin job/app to the requested stage."""
    orig_job_stage = job.stage
    orig_app_stage = app.stage
    job.stage = PipelineStage.shortlisted.value
    app.stage = PipelineStage.shortlisted.value
    db.commit()
    generate_for_application(db, settings, app.id, client=None)
    approve_drafts(db, app.id)
    # Close auto-opened materials_review tasks so test task counts stay explicit.
    for t in db.execute(
        select(ReviewTask).where(ReviewTask.application_id == app.id, ReviewTask.reason_code == "materials_review")
    ).scalars():
        t.status = "resolved"
    job.stage = stage or orig_job_stage
    app.stage = stage or orig_app_stage
    db.commit()


def test_in_quiet_hours_fails_closed_on_malformed_config() -> None:
    now = datetime(2026, 11, 24, 14, 0, tzinfo=UTC)
    assert in_quiet_hours(now, "25:00", "07:00") is True
    assert in_quiet_hours(now, "bad", "07:00") is True
    assert in_quiet_hours(now, "", "07:00") is True
    assert in_quiet_hours(now, "23:00", None) is True  # type: ignore[arg-type]
    assert in_quiet_hours(now, "23:00", "07:00") is False


def test_can_run_unattended_enforces_paused_stage_liveness_and_blacklist(tmp_path) -> None:
    Session = _session_factory(tmp_path)
    settings = _settings(tmp_path, max_applications_per_day=5)
    noon = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
    with Session() as db:
        set_flag(db, "unattended_mode", True)
        set_flag(db, "scheduler_paused", True)
        paused = can_run_unattended(db, settings, now=noon)
        assert paused.allowed is False
        assert "paused" in paused.reason

        set_flag(db, "scheduler_paused", False)
        closed_job = _job(db, ext="closed-1", stage=PipelineStage.closed.value)
        assert can_run_unattended(db, settings, closed_job, now=noon).allowed is False

        suspect_job = _job(db, ext="suspect-1", stage=PipelineStage.ready_to_apply.value, liveness="suspect")
        d_live = can_run_unattended(db, settings, suspect_job, now=noon)
        assert d_live.allowed is False
        assert "liveness" in d_live.reason

        evil_job = _job(db, ext="evil-1", company="EvilCorp", stage=PipelineStage.ready_to_apply.value)
        assert can_run_unattended(db, settings, evil_job, now=noon).allowed is False


def test_cycle_prepare_and_dry_run_enforce_blacklist_sync_tasks_and_materials(tmp_path, monkeypatch) -> None:
    Session = _session_factory(tmp_path)
    settings = _settings(
        tmp_path,
        cycle_max_prepare=1,
        cycle_max_dry_runs=1,
        cycle_max_liveness=0,
    )

    class _FakeAI:
        def __init__(self, *_args, **_kwargs):
            pass

        def health(self):
            return {"ok": True}

    monkeypatch.setattr(pipeline, "LocalAI", _FakeAI)

    executed: list[str] = []

    def _fake_execute_apply(db, _settings, application_id, **_kwargs):
        executed.append(application_id)
        return {"status": "dry_run_complete", "submitted": False, "reason": None}

    monkeypatch.setattr(cycle_module, "execute_apply", _fake_execute_apply)

    with Session() as db:
        # Prepare candidates: highest-score is blacklisted, second has open blocking task, third is valid.
        j_evil_prep = _job(db, ext="prep-evil", company="EvilCorp", stage=PipelineStage.shortlisted.value, score=99.0)
        a_evil_prep = _app(db, j_evil_prep, stage=PipelineStage.shortlisted.value)

        j_task_prep = _job(db, ext="prep-task", stage=PipelineStage.shortlisted.value, score=98.0)
        a_task_prep = _app(db, j_task_prep, stage=PipelineStage.shortlisted.value)
        db.add(ReviewTask(job_id=j_task_prep.id, application_id=a_task_prep.id, reason_code="decision_review", title="Hold", status="open"))
        db.commit()

        j_ok_prep = _job(db, ext="prep-ok", stage=PipelineStage.shortlisted.value, score=90.0)
        a_ok_prep = _app(db, j_ok_prep, stage=PipelineStage.shortlisted.value)

        # Dry-run candidates: blacklisted, desynced, open blocking task, unapproved materials, and valid (+ non-blocking liveness_review).
        j_evil_dr = _job(db, ext="dr-evil", company="EvilCorp", stage=PipelineStage.ready_to_apply.value, score=99.0)
        a_evil_dr = _app(db, j_evil_dr, stage=PipelineStage.ready_to_apply.value)

        j_desync = _job(db, ext="dr-desync", stage=PipelineStage.ready_to_apply.value, score=98.0)
        _app(db, j_desync, stage=PipelineStage.withdrawn.value)

        j_blocked = _job(db, ext="dr-blocked", stage=PipelineStage.ready_to_apply.value, score=97.0)
        a_blocked = _app(db, j_blocked, stage=PipelineStage.ready_to_apply.value)
        db.add(ReviewTask(job_id=j_blocked.id, application_id=a_blocked.id, reason_code="legal_answer_missing", title="Legal", status="open"))
        db.commit()

        j_nomat = _job(db, ext="dr-nomat", stage=PipelineStage.ready_to_apply.value, score=96.0)
        a_nomat = _app(db, j_nomat, stage=PipelineStage.ready_to_apply.value)

        j_ok_dr = _job(db, ext="dr-ok", stage=PipelineStage.ready_to_apply.value, score=85.0)
        a_ok_dr = _app(db, j_ok_dr, stage=PipelineStage.ready_to_apply.value)
        _approve_materials(db, settings, j_ok_dr, a_ok_dr, stage=PipelineStage.ready_to_apply.value)
        db.add(ReviewTask(job_id=j_ok_dr.id, application_id=a_ok_dr.id, reason_code="liveness_review", title="Liveness", status="open"))
        db.commit()

        ok_prep_id, evil_prep_id = a_ok_prep.id, a_evil_prep.id
        ok_dr_id, evil_dr_id, blocked_dr_id, nomat_dr_id = a_ok_dr.id, a_evil_dr.id, a_blocked.id, a_nomat.id

    deps = CycleDeps(discover=lambda _s, _e: [], resume_loader=lambda: "Fraud analyst resume", ai_factory=_FakeAI)
    runner = CycleRunner(settings, Session, tmp_path / "run" / "cycle.lock", deps)
    result = runner.run_once("manual")

    assert result["status"] == "completed", result
    prepared_ids = [item["application_id"] for item in result["steps"]["prepare"]["prepared"]]
    assert prepared_ids == [ok_prep_id]
    with Session() as db:
        assert db.execute(select(ApplicationMaterial).where(ApplicationMaterial.application_id == evil_prep_id)).first() is None

    assert executed == [ok_dr_id]
    dr_results = {item["application_id"]: item for item in result["steps"]["dry_run"]["results"]}
    assert dr_results[evil_dr_id]["reason"] == "employer excluded"
    assert dr_results[blocked_dr_id]["reason"] == "open_review_task"
    assert dr_results[nomat_dr_id]["reason"] == "materials_not_ready"
    assert dr_results[ok_dr_id]["status"] == "dry_run_complete"


def test_cycle_non_dict_result_engages_kill_switch_and_lock_release_handles_oserror(tmp_path, monkeypatch) -> None:
    Session = _session_factory(tmp_path)
    settings = _settings(tmp_path, cycle_max_liveness=0)

    with Session() as db:
        j = _job(db, ext="non-dict-1", stage=PipelineStage.ready_to_apply.value)
        app = _app(db, j, stage=PipelineStage.ready_to_apply.value)
        _approve_materials(db, settings, j, app, stage=PipelineStage.ready_to_apply.value)

    monkeypatch.setattr(cycle_module, "execute_apply", lambda *_args, **_kwargs: None)
    deps = CycleDeps(discover=lambda _s, _e: [], resume_loader=lambda: "")
    runner = CycleRunner(settings, Session, tmp_path / "run" / "cycle.lock", deps)
    result = runner.run_once("manual")
    assert result["status"] == "failed"
    assert "LiveSubmissionLockViolation" in (result["error"] or "")
    with Session() as db:
        assert is_enabled(db, "global_kill_switch") is True

    lock = CycleLock(tmp_path / "run" / "err.lock")
    assert lock.acquire() is True
    real_close = cycle_module.os.close
    fd = lock._fd
    with patch("app.cycle.os.close", side_effect=OSError("bad fd")), pytest.raises(OSError):
        lock.release()
    assert lock._fd is None
    if fd is not None:
        real_close(fd)
    assert lock.acquire() is True
    lock.release()


def test_review_actions_prevent_multi_task_bypass_terminal_resurrection_and_stage_desync(tmp_path) -> None:
    Session = _session_factory(tmp_path)
    settings = _settings(tmp_path)

    with Session() as db:
        # 1. Multiple open blocking tasks block approve_task requeue until the second task is closed.
        j1 = _job(db, ext="rev-1", stage=PipelineStage.needs_review.value)
        a1 = _app(db, j1, stage=PipelineStage.needs_review.value, last_error="Missing legal answer")
        _approve_materials(db, settings, j1, a1, stage=PipelineStage.needs_review.value)
        t1 = ReviewTask(job_id=j1.id, application_id=a1.id, reason_code="legal_answer_missing", title="T1", status="open")
        t2 = ReviewTask(job_id=j1.id, application_id=a1.id, reason_code="ambiguous_question", title="T2", status="open")
        db.add_all([t1, t2])
        db.commit()

        with pytest.raises(ReviewActionError) as exc1:
            approve_task(db, settings, t1.id)
        assert exc1.value.status_code == 409

        resolve_task(db, t2.id, "resolved")
        approved = approve_task(db, settings, t1.id)
        assert approved["action"] == "requeue"
        assert approved["job_stage"] == PipelineStage.ready_to_apply.value
        db.refresh(a1)
        assert a1.last_error is None

        # 2. Terminal application stage cannot be resurrected via review-stage approve_task.
        j2 = _job(db, ext="rev-2", stage=PipelineStage.review.value)
        a2 = _app(db, j2, stage=PipelineStage.withdrawn.value)
        t3 = ReviewTask(job_id=j2.id, application_id=a2.id, reason_code="decision_review", title="T3", status="open")
        db.add(t3)
        db.commit()
        with pytest.raises(ReviewActionError) as exc2:
            approve_task(db, settings, t3.id)
        assert exc2.value.status_code == 409

        # 3. reject_task on submission_uncertain withdraws BOTH job and application.
        j3 = _job(db, ext="rev-3", stage=PipelineStage.submission_uncertain.value)
        a3 = _app(db, j3, stage=PipelineStage.submission_uncertain.value, last_error="uncertain")
        t4 = ReviewTask(job_id=j3.id, application_id=a3.id, reason_code="submission_confirmation_uncertain", title="T4", status="open")
        db.add(t4)
        db.commit()
        rejected = reject_task(db, t4.id)
        assert rejected["job_stage"] == PipelineStage.withdrawn.value
        assert rejected["application_stage"] == PipelineStage.withdrawn.value

        # 4. clear_uncertain_hold / resolve_task keeps job in needs_review when another blocking task remains.
        j4 = _job(db, ext="rev-4", stage=PipelineStage.submission_uncertain.value)
        a4 = _app(db, j4, stage=PipelineStage.submission_uncertain.value, last_error="uncertain")
        t5 = ReviewTask(job_id=j4.id, application_id=a4.id, reason_code="submission_confirmation_uncertain", title="T5", status="open")
        t6 = ReviewTask(job_id=j4.id, application_id=a4.id, reason_code="captcha_detected", title="T6", status="open")
        db.add_all([t5, t6])
        db.commit()
        res = resolve_task(db, t5.id, "resolved")
        assert res["job_stage"] == PipelineStage.needs_review.value
        assert res["application_stage"] == PipelineStage.needs_review.value

        j5 = _job(db, ext="rev-5", stage=PipelineStage.submission_uncertain.value)
        a5 = _app(db, j5, stage=PipelineStage.submission_uncertain.value, last_error="uncertain")
        t7 = ReviewTask(job_id=j5.id, application_id=a5.id, reason_code="legal_answer_missing", title="T7", status="open")
        db.add(t7)
        db.commit()
        cleared = clear_uncertain_hold(db, j5.id, "requeue")
        assert cleared.stage == PipelineStage.needs_review.value
        db.refresh(a5)
        assert a5.stage == PipelineStage.needs_review.value
        assert a5.last_error is None
