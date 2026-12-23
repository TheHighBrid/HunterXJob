from datetime import UTC, datetime

from conftest import load_sample_form
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import Base
from app.evidence import evidence_is_sufficient, is_confirmation_url, record_evidence
from app.flags import ensure_flags, set_flag
from app.models import Application, Job, PipelineStage
from app.pipeline import approve_application, execute_apply
from app.scheduler import can_run_unattended, in_quiet_hours
from app.state_machine import IllegalTransition, assert_transition
from app.vault_store import upsert_answer

SAMPLE_FORM = load_sample_form()


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    ensure_flags(db)
    return db


def _job_app(db, stage=PipelineStage.ready_to_apply.value):
    job = Job(
        source="greenhouse",
        external_id="99",
        title="Fraud Analyst",
        company="Bank",
        location="Ottawa",
        url="https://boards.greenhouse.io/bank/jobs/99",
        description="Fraud work",
        stage=stage,
        platform="greenhouse",
    )
    db.add(job)
    db.commit()
    application = Application(job_id=job.id, mode="dry_run", adapter_name="greenhouse", cover_letter_text="Hi")
    db.add(application)
    db.commit()
    return job, application


def test_quiet_hours_and_uncertified_adapter_block_unattended():
    db = _db()
    settings = Settings(automation_enabled=True, application_mode="dry_run", max_applications_per_day=5)
    set_flag(db, "unattended_mode", True)
    now = datetime(2026, 9, 15, 23, 30, tzinfo=UTC)
    assert in_quiet_hours(now, "23:00", "07:00") is True
    job, _ = _job_app(db)
    decision = can_run_unattended(db, settings, job, now=datetime(2026, 9, 15, 12, 0, tzinfo=UTC))
    assert decision.allowed is False
    assert "certified_autonomous" in decision.reason


def test_insufficient_click_is_not_confirmation():
    assert evidence_is_sufficient(confirmation_text="clicked submit", candidate_id=None, final_url="https://example.test/apply") is False
    assert evidence_is_sufficient(confirmation_text="Thank you for applying", candidate_id=None, final_url=None) is True


def test_dry_run_apply_never_marks_submitted():
    db = _db()
    settings = Settings(automation_enabled=True, application_mode="dry_run", allow_live_submission=False)
    for key, value in {
        "first_name": "Mo",
        "last_name": "Alem",
        "email": "mo@example.test",
        "phone": "555-0100",
        "resume": "~/hunterx/resume.pdf",
        "cover_letter": "Hello",
        "work_authorization": "Authorized to work in Canada",
    }.items():
        upsert_answer(db, key=key, value=value, source="user", sensitive=key == "work_authorization")

    job, application = _job_app(db)
    result = execute_apply(db, settings, application.id, html=SAMPLE_FORM)
    db.refresh(application)
    db.refresh(job)
    assert result["submitted"] is False
    assert result["status"] == "dry_run_complete"
    assert application.stage == PipelineStage.validated.value
    assert job.stage != PipelineStage.submitted.value


def test_live_submission_flags_do_not_claim_submission_without_adapter_execution():
    db = _db()
    settings = Settings(
        automation_enabled=True,
        application_mode="autonomous",
        allow_live_submission=True,
    )
    for key, value in {
        "first_name": "Mo",
        "last_name": "Alem",
        "email": "mo@example.test",
        "phone": "555-0100",
        "resume": "~/hunterx/resume.pdf",
        "cover_letter": "Hello",
        "work_authorization": "Authorized to work in Canada",
    }.items():
        upsert_answer(db, key=key, value=value, source="user", sensitive=key == "work_authorization")

    job, application = _job_app(db)
    result = execute_apply(db, settings, application.id, html=SAMPLE_FORM)
    db.refresh(application)
    db.refresh(job)

    assert result["status"] == "dry_run_complete"
    assert result["submitted"] is False
    assert application.stage == PipelineStage.validated.value
    assert application.evidence[-1].kind == "dry_run"
    assert application.evidence[-1].sufficient is False
    assert job.stage == PipelineStage.validated.value


def test_kill_switch_blocks_apply():
    db = _db()
    settings = Settings(automation_enabled=True)
    set_flag(db, "global_kill_switch", True)
    _, application = _job_app(db)
    try:
        execute_apply(db, settings, application.id)
        raise AssertionError("kill switch should block apply")
    except RuntimeError as exc:
        assert "kill switch" in str(exc)


def test_illegal_transition_rejected():
    try:
        assert_transition(PipelineStage.discovered.value, PipelineStage.submitted.value)
        raise AssertionError("should be illegal")
    except IllegalTransition:
        pass


def test_approve_requires_materials_to_become_ready():
    db = _db()
    job, application = _job_app(db, stage=PipelineStage.shortlisted.value)
    application.cover_letter_text = None
    db.commit()
    result = approve_application(db, application.id)
    db.refresh(job)
    assert job.stage == PipelineStage.approved.value
    assert result.stage != PipelineStage.ready_to_apply.value


def test_record_evidence_without_proof_is_uncertain():
    db = _db()
    _, application = _job_app(db)
    row = record_evidence(
        db,
        application,
        kind="submission",
        confirmation_text="clicked the button",
        final_url="https://boards.greenhouse.io/bank/jobs/99",
        adapter_name="greenhouse",
    )
    db.refresh(application)
    assert row.sufficient is False
    assert application.stage == PipelineStage.submission_uncertain.value


def test_confirmation_url_rejects_company_and_role_slug_false_positives():
    false_positives = (
        "https://jobs.ashbyhq.com/cohere/customer-success-manager",
        "https://boards.greenhouse.io/successfactors/jobs/101",
        "https://boards.greenhouse.io/success/jobs/101",
        "https://jobs.lever.co/thankful/101",
        "https://jobs.lever.co/success/1a2b3c4d",
        "https://example.test/apply",
    )
    for url in false_positives:
        assert is_confirmation_url(url) is False, url
        assert evidence_is_sufficient(confirmation_text="clicked submit", candidate_id=None, final_url=url) is False, url

    true_positives = (
        "https://boards.greenhouse.io/novacorp/jobs/101/confirmation",
        "https://jobs.ashbyhq.com/cohere/thanks",
        "https://jobs.ashbyhq.com/wealthsimple/success",
        "https://jobs.example.com/apply/thank-you",
        "https://jobs.example.com/apply?status=submitted",
        "https://jobs.example.com/apply?submitted=true",
    )
    for url in true_positives:
        assert is_confirmation_url(url) is True, url
        assert evidence_is_sufficient(confirmation_text=None, candidate_id=None, final_url=url) is True, url


def test_record_evidence_respects_allow_sufficient_false():
    db = _db()
    _, application = _job_app(db)
    row = record_evidence(
        db,
        application,
        kind="submission",
        confirmation_text="Thank you for applying",
        final_url="https://jobs.ashbyhq.com/cohere/thanks",
        adapter_name="ashby",
        allow_sufficient=False,
    )
    db.refresh(application)
    assert row.sufficient is False
    assert application.stage == PipelineStage.submission_uncertain.value


def test_execute_apply_dedup_and_review_actions_enforce_safety_guards():
    import pytest

    from app.dedup import duplicate_guard
    from app.models import ApplicationAttempt, ReviewTask
    from app.review_actions import ReviewActionError, approve_task, available_actions

    db = _db()
    settings = Settings(
        _env_file=None,
        automation_enabled=True,
        blacklisted_companies="EvilCorp",
    )

    # 1. Blacklisted company cannot be executed in execute_apply
    bl_job, bl_app = _job_app(db)
    bl_job.company = "EvilCorp Inc."
    db.commit()
    with pytest.raises(RuntimeError, match="excluded"):
        execute_apply(db, settings, bl_app.id, html=SAMPLE_FORM)

    # 2. Claimed or unknown ApplicationAttempt blocks dry-run execute_apply
    job = Job(
        source="greenhouse",
        external_id="100",
        title="Fraud Analyst",
        company="Bank",
        location="Ottawa",
        url="https://boards.greenhouse.io/bank/jobs/100",
        description="Fraud work",
        stage=PipelineStage.ready_to_apply.value,
        platform="greenhouse",
        liveness="live",
    )
    db.add(job)
    db.commit()
    app = Application(job_id=job.id, mode="dry_run", adapter_name="greenhouse", cover_letter_text="Hi")
    db.add(app)
    db.commit()
    attempt = ApplicationAttempt(
        attempt_key="k-claimed-1",
        applicant_id=app.id,
        requisition_id=job.external_id,
        job_id=job.id,
        application_id=app.id,
        claim_state="claimed",
    )
    db.add(attempt)
    db.commit()
    with pytest.raises(RuntimeError, match="already in state claimed"):
        execute_apply(db, settings, app.id, html=SAMPLE_FORM)

    attempt.claim_state = "unknown"
    db.commit()
    with pytest.raises(RuntimeError, match="already in state unknown"):
        execute_apply(db, settings, app.id, html=SAMPLE_FORM)

    # 3. duplicate_guard and review_actions treat submit_pending and submission_unknown as locked
    attempt.claim_state = "rolled_back"
    app.stage = PipelineStage.submission_unknown.value
    job.stage = PipelineStage.submission_unknown.value
    db.commit()
    assert duplicate_guard(db, job, "submit") is not None
    assert duplicate_guard(db, job, "dry_run") is not None

    task = ReviewTask(
        id="rt-sub-unknown",
        application_id=app.id,
        job_id=job.id,
        reason_code="submission_confirmation_uncertain",
        title="Verify submission",
        status="open",
    )
    db.add(task)
    db.commit()
    assert "approve" not in available_actions(db, task)
    with pytest.raises(ReviewActionError, match="nothing to approve"):
        approve_task(db, settings, task.id)


def test_evidence_rejects_unsafe_url_schemes_whitespace_ids_and_negative_markers():
    for unsafe_url in (
        "javascript:void(0)/confirmation",
        "data:text/html,/thanks",
        "file:///tmp/confirmation",
    ):
        assert is_confirmation_url(unsafe_url) is False, unsafe_url
        assert evidence_is_sufficient(confirmation_text=None, candidate_id=None, final_url=unsafe_url) is False

    assert evidence_is_sufficient(
        confirmation_text="Submission not confirmed",
        candidate_id="   ",
        final_url=None,
    ) is False
    assert evidence_is_sufficient(
        confirmation_text="Error verifying your application — thank you for applying",
        candidate_id=None,
        final_url=None,
    ) is False


def test_cli_autonomous_live_gate_and_profile_symlink_guards(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import cli
    from app import db as app_db
    from app.flags import ensure_flags, is_enabled

    db_path = tmp_path / "cli_safety.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as s:
        ensure_flags(s)

    settings = Settings(_env_file=None, database_file=str(db_path), allow_live_submission=False, application_mode="dry_run")
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(app_db, "SessionLocal", Session)
    monkeypatch.setattr(app_db, "init_db", lambda: None)

    assert cli.main(["autonomous-run", "--live"]) == 1
    with Session() as s:
        assert is_enabled(s, "allow_live_submission") is False

    real_yaml = tmp_path / "real.yaml"
    real_yaml.write_text("contact:\n  first_name: Avery\n", encoding="utf-8")
    link_yaml = tmp_path / "link.yaml"
    link_yaml.symlink_to(real_yaml)
    assert cli.main(["profile", "import", str(link_yaml)]) == 1
    assert cli.main(["autonomous-run", "--profile", str(link_yaml)]) == 1

    desc = tmp_path / "desc.txt"
    desc.write_text("Fraud analyst role", encoding="utf-8")
    desc_link = tmp_path / "desc-link.txt"
    desc_link.symlink_to(desc)
    assert cli.main(["materials", "preview", "--title", "Fraud Analyst", "--description-file", str(desc_link)]) == 1


def test_cli_autonomous_run_without_live_flag_stays_dry_run_even_when_env_allows_live(
    monkeypatch, tmp_path
):
    from app import cli, runtime_settings
    from app import db as app_db
    from app.autonomous_loop import AutonomousRunSummary
    from app.flags import ensure_flags, is_enabled

    db_path = tmp_path / "cli_live_gate.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    with Session() as s:
        ensure_flags(s)

    settings = Settings(
        _env_file=None,
        database_file=str(db_path),
        allow_live_submission=True,
        application_mode="autonomous",
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(app_db, "SessionLocal", Session)
    monkeypatch.setattr(app_db, "init_db", lambda: None)
    monkeypatch.setattr(runtime_settings, "apply_stored_overrides", lambda db, s: None)

    captured: list[object] = []

    class _StubRunner:
        def __init__(self, db, settings, config):
            captured.append(config)

        def run(self):
            return AutonomousRunSummary(
                started_at="2026-12-19T00:00:00+00:00",
                finished_at="2026-12-19T00:00:01+00:00",
            )

    monkeypatch.setattr("app.autonomous_loop.AutonomousRunner", _StubRunner)

    assert cli.main(["autonomous-run"]) == 0
    assert captured
    assert captured[-1].allow_live_submission is False
    with Session() as s:
        assert is_enabled(s, "allow_live_submission") is False


def test_state_machine_rejects_unknown_stages_and_review_queue_protects_terminal_records():
    from app.models import Application, Job, PipelineStage, ReviewTask
    from app.review_queue import open_task
    from app.state_machine import can_transition

    # State machine must reject bogus stage names even on None or self-transitions
    assert can_transition(None, "bogus_stage") is False
    assert can_transition("bogus_stage", "bogus_stage") is False
    assert can_transition(PipelineStage.discovered.value, "bogus_stage") is False

    db = _db()
    closed_job = Job(
        id="job-closed-1",
        source="greenhouse",
        external_id="jc1",
        title="Analyst",
        company="Maple",
        url="https://user:secret@boards.greenhouse.io/maple/jobs/1",
        stage=PipelineStage.closed.value,
    )
    confirmed_app = Application(
        id="app-conf-1",
        job_id=closed_job.id,
        mode="dry_run",
        stage=PipelineStage.confirmed.value,
    )
    db.add_all([closed_job, confirmed_app])
    db.commit()

    task = open_task(
        db,
        reason_code="ambiguous_question",
        title="Check question",
        detail="Initial detail",
        application=confirmed_app,
        job=closed_job,
        url="https://user:secret@boards.greenhouse.io/maple/jobs/1",
        hold=True,
    )
    db.refresh(closed_job)
    db.refresh(confirmed_app)
    assert closed_job.stage == PipelineStage.closed.value
    assert confirmed_app.stage == PipelineStage.confirmed.value
    assert task.url == "https://boards.greenhouse.io/maple/jobs/1"

    # Calling open_task again with the same key deduplicates rather than spamming open tasks
    task2 = open_task(
        db,
        reason_code="ambiguous_question",
        title="Check question",
        detail="Updated detail",
        application=confirmed_app,
        job=closed_job,
        hold=False,
    )
    assert task2.id == task.id
    assert task2.detail == "Updated detail"
    assert db.query(ReviewTask).count() == 1


def test_evidence_negative_markers_override_confirmation_url_without_candidate_id():
    assert (
        evidence_is_sufficient(
            confirmation_text="Unable to confirm your application; please fix the errors.",
            candidate_id=None,
            final_url="https://jobs.example.com/apply/confirmation",
        )
        is False
    )
    assert (
        evidence_is_sufficient(
            confirmation_text="Votre candidature n'a pas été reçue.",
            candidate_id=None,
            final_url="https://jobs.example.com/apply/submitted",
        )
        is False
    )
    assert (
        evidence_is_sufficient(
            confirmation_text="Could not submit application due to server error.",
            candidate_id=None,
            final_url=None,
        )
        is False
    )

