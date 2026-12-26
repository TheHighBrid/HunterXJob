import asyncio
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from starlette.testclient import TestClient

from app.autonomous_loop import (
    AutonomousConfig,
    AutonomousRunner,
)
from app.config import Settings
from app.db import Base
from app.flags import set_flag
from app.form_engine import ControlType, FormControl
from app.greenhouse_form import RealForm
from app.models import (
    Application,
    Job,
    PipelineEvent,
    PipelineStage,
    ReviewTask,
)
from app.submission_engine import SubmissionResult
from improvement_kernel.storage.models import AgentVersion


@pytest.fixture
def test_db(tmp_path):
    db_file = tmp_path / "test_autonomous.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    SessionClass = sessionmaker(bind=engine)
    with SessionClass() as db:
        db.add(
            AgentVersion(
                project="hunterxjob",
                version="v2.0.0-champion",
                git_commit="initial",
                prompt_hash="h1",
                config_hash="c1",
                status="champion",
            )
        )
        db.commit()
        yield db


@pytest.fixture
def candidate_profile():
    return {
        "verified": True,
        "contact": {
            "first_name": "Jordan",
            "last_name": "Lee",
            "email": "jordan.lee@example.com",
            "phone": "+1 613 555 0199",
            "location": "Ottawa, ON",
            "linkedin_url": "https://www.linkedin.com/in/jordanlee",
            "github_url": "https://github.com/jordanlee",
        },
        "summary": "Senior software engineer with 5 years building automation and cloud systems.",
        "work_authorization": [
            {
                "country": "CA",
                "authorized": True,
                "requires_sponsorship": False,
                "status": "Citizen",
            }
        ],
        "employment": [
            {
                "id": "techcorp",
                "employer": "TechCorp",
                "title": "Senior Automation Engineer",
                "location": "Ottawa, ON",
                "start": "2021-01",
                "current": True,
                "achievements": [
                    {
                        "text": "Engineered automated browser pipelines with Playwright",
                        "metrics": ["50%"],
                        "skills": ["Python", "Playwright"],
                    }
                ],
            }
        ],
        "education": [
            {
                "id": "uottawa",
                "institution": "University of Ottawa",
                "degree": "B.Sc. Computer Science",
                "start": "2016-09",
                "end": "2020-05",
            }
        ],
        "skills": [
            {"name": "Python"},
            {"name": "Playwright"},
            {"name": "FastAPI"},
        ],
    }


def test_kill_switch_aborts_loop(test_db, tmp_path, candidate_profile):
    set_flag(test_db, "global_kill_switch", True, "testing safety abort")
    runner = AutonomousRunner(
        db=test_db,
        config=AutonomousConfig(profile_data=candidate_profile, output_dir=tmp_path),
    )
    summary = runner.run()
    assert summary.aborted_by_kill_switch is True
    assert summary.submitted_live == 0
    assert summary.verified_dry_runs == 0


def test_autonomous_dry_run_cycle(test_db, tmp_path, candidate_profile):
    # Create HTML test form
    html = """
    <!DOCTYPE html>
    <html>
      <body>
        <form id="apply-form">
          <input type="text" id="first_name" name="first_name" value="" />
          <input type="text" id="last_name" name="last_name" value="" />
          <input type="email" id="email" name="email" value="" />
          <input type="file" id="resume" name="resume" />
          <button type="submit" id="submit-btn">Submit</button>
        </form>
      </body>
    </html>
    """
    html_file = tmp_path / "form.html"
    html_file.write_text(html, encoding="utf-8")

    job = Job(
        source="greenhouse",
        external_id="gh_123",
        url=f"file://{html_file}",
        company="Shopify",
        title="Senior Python Engineer",
        stage=PipelineStage.ready_to_apply.value,
        final_score=92.0,
    )
    test_db.add(job)
    test_db.commit()

    # Mock form provider returning controls matching our fixture
    mock_provider = MagicMock()
    mock_provider.fetch.return_value = RealForm(
        platform="greenhouse",
        source="greenhouse",
        url=f"file://{html_file}",
        title="Senior Python Engineer",
        controls=[
            FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="first_name"),
            FormControl(key="last_name", label="Last Name", control_type=ControlType.TEXT, required=True, name="last_name"),
            FormControl(key="email", label="Email", control_type=ControlType.EMAIL, required=True, name="email"),
            FormControl(key="resume", label="Resume", control_type=ControlType.FILE, required=True, name="resume"),
        ],
    )

    runner = AutonomousRunner(
        db=test_db,
        config=AutonomousConfig(
            allow_live_submission=False,
            min_score_threshold=70.0,
            profile_data=candidate_profile,
            output_dir=tmp_path,
        ),
        form_provider=mock_provider,
    )

    summary = runner.run()
    assert summary.aborted_by_kill_switch is False
    assert summary.candidates_considered >= 1
    assert summary.shortlisted == 1
    assert summary.verified_dry_runs == 1
    assert summary.submitted_live == 0

    # Verify event recorded in DB
    event = test_db.execute(select(PipelineEvent).where(PipelineEvent.job_id == job.id)).scalar_one_or_none()
    assert event is not None
    assert "dry-run verified" in event.message


def test_autonomous_dedup_blocks_duplicate(test_db, tmp_path, candidate_profile):
    job1 = Job(
        id="job1_primary",
        source="greenhouse",
        external_id="ext_dup1",
        url="https://boards.greenhouse.io/acme/jobs/111",
        company="Acme Corp",
        title="Software Engineer",
        stage=PipelineStage.submitted.value,
        final_score=95.0,
    )
    job2 = Job(
        id="job2_duplicate",
        source="lever",
        external_id="ext_dup2",
        url="https://jobs.lever.co/acme/222",
        company="Acme Corp",
        title="Software Engineer",
        stage=PipelineStage.ready_to_apply.value,
        final_score=95.0,
        duplicate_of_id="job1_primary",
    )
    test_db.add_all([job1, job2])
    test_db.commit()

    runner = AutonomousRunner(
        db=test_db,
        config=AutonomousConfig(
            allow_live_submission=False,
            min_score_threshold=70.0,
            profile_data=candidate_profile,
            output_dir=tmp_path,
        ),
    )
    summary = runner.run()
    # job2 is a duplicate of already-submitted job1, so it must be skipped by dedup
    assert summary.skipped_duplicates >= 1
    assert summary.submitted_live == 0


def test_autonomous_live_submission_flow(test_db, tmp_path, candidate_profile, monkeypatch):
    from unittest.mock import AsyncMock

    from app.submission_engine import SubmissionResult

    html = """
    <!DOCTYPE html>
    <html><body><form id="f"><input id="first_name" name="first_name" /><input id="last_name" name="last_name" /><input id="email" name="email" /><input type="file" id="resume" name="resume" /><button type="submit">Submit</button></form></body></html>
    """
    html_file = tmp_path / "live_form.html"
    html_file.write_text(html, encoding="utf-8")

    job = Job(
        source="greenhouse",
        external_id="gh_live_999",
        url=f"file://{html_file}",
        company="Klarna",
        title="Software Engineer",
        stage=PipelineStage.ready_to_apply.value,
        final_score=88.0,
    )
    test_db.add(job)
    test_db.commit()

    mock_provider = MagicMock()
    mock_provider.fetch.return_value = RealForm(
        platform="greenhouse",
        source="greenhouse",
        url=f"file://{html_file}",
        title="Software Engineer",
        controls=[
            FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="first_name"),
            FormControl(key="last_name", label="Last Name", control_type=ControlType.TEXT, required=True, name="last_name"),
            FormControl(key="email", label="Email", control_type=ControlType.EMAIL, required=True, name="email"),
            FormControl(key="resume", label="Resume", control_type=ControlType.FILE, required=True, name="resume"),
        ],
    )

    # Mock execute_live_submission to return a verified submission
    mock_sub = AsyncMock()
    mock_sub.return_value = SubmissionResult(
        status="submitted",
        success=True,
        final_url="https://boards.greenhouse.io/confirmation",
        confirmation_text="Application submitted successfully. Candidate ID: CAND-7788",
        candidate_id="CAND-7788",
        screenshot_sha256="abc123proofsha",
    )
    monkeypatch.setattr("app.autonomous_loop.execute_live_submission", mock_sub)

    # Enable live submission on DB and settings
    set_flag(test_db, "allow_live_submission", True, "testing live run")
    settings = Settings(allow_live_submission=True, application_mode="autonomous")

    runner = AutonomousRunner(
        db=test_db,
        settings=settings,
        config=AutonomousConfig(
            allow_live_submission=True,
            min_score_threshold=70.0,
            profile_data=candidate_profile,
            output_dir=tmp_path,
        ),
        form_provider=mock_provider,
    )

    summary = runner.run()
    assert summary.submitted_live == 1
    assert len(summary.records) == 1
    assert summary.records[0].submitted is True
    assert summary.records[0].candidate_id == "CAND-7788"
    assert summary.records[0].evidence_sha256 == "abc123proofsha"

    # Verify job stage updated to submitted
    test_db.refresh(job)
    assert job.stage == PipelineStage.submitted.value

    # Verify event logged
    events = test_db.execute(select(PipelineEvent).where(PipelineEvent.job_id == job.id)).scalars().all()
    assert any("Application submitted autonomously" in e.message for e in events)
    assert any("Follow-up cadence scheduled" in e.message for e in events)


def test_api_autonomous_endpoints(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import main
    from app.config import Settings, get_settings
    from app.db import Base
    from app.main import app, get_db

    KEY = "k" * 40
    settings = Settings(api_key=KEY, database_file=str(tmp_path / "test.db"))
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    def _get_db():
        with Session() as session:
            yield session

    monkeypatch.setattr(main, "settings", settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _get_db

    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/api/autonomous/status", headers={"X-API-Key": KEY})
    assert resp.status_code == 200
    data = resp.json()
    assert "kill_switch_engaged" in data
    assert "adapters_available" in data
    assert "smartrecruiters" in data["adapters_available"]
    assert "workday" in data["adapters_available"]
    app.dependency_overrides.clear()


def test_autonomous_loop_prioritizes_validated_and_approved_and_skips_validated_in_dry_run(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.autonomous_loop import AutonomousApplicationRecord, AutonomousConfig, AutonomousRunner
    from app.config import Settings
    from app.db import Base
    from app.flags import set_flag
    from app.models import Job, PipelineStage

    db_path = tmp_path / "loop.db"
    settings = Settings(
        api_key="k" * 40,
        database_file=str(db_path),
        artifact_dir=str(tmp_path / "artifacts"),
        allow_live_submission=True,
    )
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    monkeypatch.setattr("app.resume_facts.read_resume_facts", lambda: "")

    with Session() as db:
        set_flag(db, "allow_live_submission", True)
        set_flag(db, "global_kill_switch", False)
        db.add_all([
            Job(
                id="validated-job",
                source="greenhouse",
                external_id="gh-val-1",
                title="Product Designer Validated",
                company="Acme Validated",
                url="https://boards.greenhouse.io/acme1/jobs/1",
                stage=PipelineStage.validated.value,
                eligible=True,
                final_score=70.0,
            ),
            Job(
                id="ready-job",
                source="greenhouse",
                external_id="gh-ready-2",
                title="Product Designer Ready",
                company="Acme Ready",
                url="https://boards.greenhouse.io/acme2/jobs/2",
                stage=PipelineStage.ready_to_apply.value,
                eligible=True,
                final_score=72.0,
            ),
            Job(
                id="approved-job",
                source="greenhouse",
                external_id="gh-appr-3",
                title="Product Designer Approved",
                company="Acme Approved",
                url="https://boards.greenhouse.io/acme3/jobs/3",
                stage=PipelineStage.approved.value,
                eligible=True,
                final_score=75.0,
            ),
            Job(
                id="discovered-job",
                source="greenhouse",
                external_id="gh-disc-4",
                title="Product Designer Discovered",
                company="Acme Discovered",
                url="https://boards.greenhouse.io/acme4/jobs/4",
                stage=PipelineStage.discovered.value,
                eligible=True,
                final_score=95.0,
            ),
        ])
        db.commit()

        processed_live: list[tuple[str, str]] = []

        async def _fake_live(self, job, book, out_dir):
            processed_live.append((job.id, job.stage))
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform="greenhouse",
                score=float(job.final_score or 0.0),
                stage=PipelineStage.submitted.value,
                status="submitted",
                submitted=True,
            )

        monkeypatch.setattr(AutonomousRunner, "_process_job", _fake_live)
        live_runner = AutonomousRunner(db, settings, AutonomousConfig(allow_live_submission=True))
        live_runner.run()

        assert processed_live == [
            ("validated-job", PipelineStage.validated.value),
            ("ready-job", PipelineStage.ready_to_apply.value),
            ("approved-job", PipelineStage.approved.value),
            ("discovered-job", PipelineStage.discovered.value),
        ]

        processed_dry: list[tuple[str, str]] = []

        async def _fake_dry(self, job, book, out_dir):
            processed_dry.append((job.id, job.stage))
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform="greenhouse",
                score=float(job.final_score or 0.0),
                stage=PipelineStage.ready_to_apply.value,
                status="dry_run_verified",
                submitted=False,
            )

        monkeypatch.setattr(AutonomousRunner, "_process_job", _fake_dry)
        dry_runner = AutonomousRunner(db, settings, AutonomousConfig(allow_live_submission=False))
        dry_runner.run()

        assert processed_dry == [
            ("ready-job", PipelineStage.ready_to_apply.value),
            ("approved-job", PipelineStage.approved.value),
            ("discovered-job", PipelineStage.discovered.value),
        ]


def test_api_autonomous_run_respects_live_and_headed_query_params(monkeypatch, tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import main
    from app.autonomous_loop import AutonomousApplicationRecord, AutonomousRunSummary
    from app.config import Settings, get_settings
    from app.db import Base
    from app.flags import set_flag
    from app.main import app, get_db
    from app.models import Job, PipelineStage

    KEY = "k" * 40
    db_path = tmp_path / "api_loop.db"
    settings = Settings(
        _env_file=None,
        api_key=KEY,
        database_file=str(db_path),
        allow_live_submission=False,
    )
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    with Session() as seed:
        seed.add(
            Job(
                id="job-headed-1",
                source="greenhouse",
                external_id="gh-head-1",
                title="Senior UX Designer",
                company="Headed Co",
                url="https://boards.greenhouse.io/headedco/jobs/1",
                stage=PipelineStage.validated.value,
                eligible=True,
                final_score=80.0,
            )
        )
        seed.commit()

    def _get_db():
        with Session() as session:
            yield session

    captured_configs = []

    class _StubRunner:
        def __init__(self, db, s, config):
            captured_configs.append(config)

        def run(self):
            return AutonomousRunSummary(started_at="2026-11-10T00:00:00+00:00", finished_at="2026-11-10T00:00:01+00:00")

        def run_job(self, job):
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform="greenhouse",
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="dry_run_verified",
                submitted=False,
            )

    monkeypatch.setattr("app.autonomous_loop.AutonomousRunner", _StubRunner)
    monkeypatch.setattr(main, "settings", settings)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _get_db

    try:
        client = TestClient(app, raise_server_exceptions=False)

        # 1. Server & DB disallow live -> ?live=true&headed=true keeps allow_live_submission=False, headless=False
        resp = client.post("/api/autonomous/run?live=true&headed=true", headers={"X-API-Key": KEY})
        assert resp.status_code == 200
        assert captured_configs[-1].allow_live_submission is False
        assert captured_configs[-1].headless is False

        # 2. Unlock locally -> ?live=false forces dry-run; omitted defaults to live=True
        settings.allow_live_submission = True
        settings.application_mode = "autonomous"
        with Session() as s:
            set_flag(s, "allow_live_submission", True)

        resp = client.post("/api/autonomous/run?live=false&headed=false", headers={"X-API-Key": KEY})
        assert resp.status_code == 200
        assert captured_configs[-1].allow_live_submission is False
        assert captured_configs[-1].headless is True

        resp = client.post("/api/autonomous/run", headers={"X-API-Key": KEY})
        assert resp.status_code == 200
        assert captured_configs[-1].allow_live_submission is True
        assert captured_configs[-1].headless is True

        # 3. Single-job run forwards headed=true and respects dry_run
        resp = client.post("/api/jobs/job-headed-1/run-autonomous?dry_run=false&headed=true", headers={"X-API-Key": KEY})
        assert resp.status_code == 200
        assert captured_configs[-1].allow_live_submission is True
        assert captured_configs[-1].headless is False

        resp = client.post("/api/jobs/job-headed-1/run-autonomous?dry_run=true&headed=true", headers={"X-API-Key": KEY})
        assert resp.status_code == 200
        assert captured_configs[-1].allow_live_submission is False
        assert captured_configs[-1].headless is False

        # 4. global_submit_kill_switch blocks live even when server + allow_live_submission are enabled
        with Session() as s:
            set_flag(s, "global_submit_kill_switch", True, "freeze live submits")
        resp = client.post("/api/autonomous/run?live=true", headers={"X-API-Key": KEY})
        assert resp.status_code == 200
        assert captured_configs[-1].allow_live_submission is False

        resp = client.post("/api/jobs/job-headed-1/run-autonomous?dry_run=false", headers={"X-API-Key": KEY})
        assert resp.status_code == 200
        assert captured_configs[-1].allow_live_submission is False
    finally:
        app.dependency_overrides.clear()


def test_autonomous_submit_kill_switch_and_flags_block_live_submission(test_db, tmp_path, candidate_profile, monkeypatch):
    from unittest.mock import AsyncMock

    html_file = tmp_path / "form.html"
    html_file.write_text(
        "<html><body><form><input name='first_name'/><input name='last_name'/><input name='email'/><input type='file' name='resume'/><button type='submit'>Submit</button></form></body></html>",
        encoding="utf-8",
    )
    job = Job(
        id="job-submit-guard-1",
        source="greenhouse",
        external_id="gh-guard-1",
        url=f"file://{html_file}",
        company="GuardCo",
        title="Fraud Analyst",
        stage=PipelineStage.ready_to_apply.value,
        final_score=90.0,
    )
    test_db.add(job)
    test_db.commit()

    mock_provider = MagicMock()
    mock_provider.fetch.return_value = RealForm(
        platform="greenhouse",
        source="greenhouse",
        url=f"file://{html_file}",
        title="Fraud Analyst",
        controls=[
            FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="first_name"),
            FormControl(key="last_name", label="Last Name", control_type=ControlType.TEXT, required=True, name="last_name"),
            FormControl(key="email", label="Email", control_type=ControlType.EMAIL, required=True, name="email"),
            FormControl(key="resume", label="Resume", control_type=ControlType.FILE, required=True, name="resume"),
        ],
    )
    mock_fill = AsyncMock()
    monkeypatch.setattr("app.autonomous_loop.fill_application_form", mock_fill)

    set_flag(test_db, "allow_live_submission", True, "test")
    settings = Settings(allow_live_submission=True, application_mode="autonomous", max_applications_per_day=5)
    runner = AutonomousRunner(
        db=test_db,
        settings=settings,
        config=AutonomousConfig(allow_live_submission=True, min_score_threshold=70.0, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=mock_provider,
    )

    # 1. global_submit_kill_switch blocks live submission before touching the browser
    set_flag(test_db, "global_submit_kill_switch", True, "freeze")
    rec = runner.run_job(job)
    assert rec.submitted is False
    assert rec.status == "submission_blocked"
    assert rec.error == "global_submit_kill_switch_engaged"
    assert mock_fill.call_count == 0
    summary = runner.run()
    assert summary.submitted_live == 0

    # 2. Disabling adapter.greenhouse blocks live submission
    set_flag(test_db, "global_submit_kill_switch", False, "unfreeze")
    set_flag(test_db, "adapter.greenhouse", False, "disable adapter")
    rec2 = runner.run_job(job)
    assert rec2.submitted is False
    assert rec2.status == "submission_blocked"
    assert rec2.error == "adapter_disabled:greenhouse"
    assert mock_fill.call_count == 0


def test_autonomous_daily_cap_circuit_breaker_and_attempt_idempotency(test_db, tmp_path, candidate_profile, monkeypatch):
    from unittest.mock import AsyncMock

    from app.models import ApplicationAttempt
    from app.scheduler import record_failure

    html_file = tmp_path / "idem_form.html"
    html_file.write_text(
        "<html><body><form><input name='first_name'/><input name='last_name'/><input name='email'/><input type='file' name='resume'/><button type='submit'>Submit</button></form></body></html>",
        encoding="utf-8",
    )
    job = Job(
        id="job-idem-1",
        source="greenhouse",
        external_id="req-idem-99",
        url=f"file://{html_file}",
        company="IdemCo",
        title="Fraud Operations Lead",
        stage=PipelineStage.ready_to_apply.value,
        final_score=91.0,
    )
    test_db.add(job)
    test_db.commit()

    mock_provider = MagicMock()
    mock_provider.fetch.return_value = RealForm(
        platform="greenhouse",
        source="greenhouse",
        url=f"file://{html_file}",
        title="Fraud Operations Lead",
        controls=[
            FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="first_name"),
            FormControl(key="last_name", label="Last Name", control_type=ControlType.TEXT, required=True, name="last_name"),
            FormControl(key="email", label="Email", control_type=ControlType.EMAIL, required=True, name="email"),
            FormControl(key="resume", label="Resume", control_type=ControlType.FILE, required=True, name="resume"),
        ],
    )
    mock_sub = AsyncMock(
        return_value=SubmissionResult(
            status="submitted",
            success=True,
            final_url="https://boards.greenhouse.io/confirmation",
            confirmation_text="Application submitted successfully. Reference ID: IDEM-77",
            candidate_id="IDEM-77",
            screenshot_sha256="idemproofsha",
        )
    )
    monkeypatch.setattr("app.autonomous_loop.execute_live_submission", mock_sub)

    set_flag(test_db, "allow_live_submission", True, "test")
    set_flag(test_db, "adapter.greenhouse", True, "enable")
    settings = Settings(allow_live_submission=True, application_mode="autonomous", max_applications_per_day=5)
    runner = AutonomousRunner(
        db=test_db,
        settings=settings,
        config=AutonomousConfig(allow_live_submission=True, min_score_threshold=70.0, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=mock_provider,
    )

    # First live run claims and submits once
    rec1 = runner.run_job(job)
    assert rec1.submitted is True
    assert mock_sub.call_count == 1
    attempt = test_db.execute(select(ApplicationAttempt).where(ApplicationAttempt.job_id == job.id)).scalar_one()
    assert attempt.claim_state == "submitted"

    # Second run_job for same requisition is blocked atomically by _claim_attempt_key
    rec2 = runner.run_job(job)
    assert rec2.submitted is False
    assert rec2.status == "duplicate_blocked"
    assert mock_sub.call_count == 1

    # Daily cap of 1 blocks a second job from submitting live
    job2 = Job(
        id="job-cap-2",
        source="greenhouse",
        external_id="req-cap-2",
        url=f"file://{html_file}",
        company="CapCo",
        title="AML Specialist",
        stage=PipelineStage.ready_to_apply.value,
        final_score=89.0,
    )
    test_db.add(job2)
    test_db.commit()
    settings.max_applications_per_day = 1
    rec_cap = runner.run_job(job2)
    assert rec_cap.submitted is False
    assert rec_cap.status == "submission_blocked"
    assert rec_cap.error == "daily_submission_cap_reached"

    # Circuit breaker open blocks processing
    settings.max_applications_per_day = 10
    for _ in range(5):
        record_failure(test_db, "greenhouse", "form_fetch_failed", "form_fetch", retryable=True, normalized_error="503")
    rec_cb = runner.run_job(job2)
    assert rec_cb.submitted is False
    assert rec_cb.status == "circuit_open"


def test_autonomous_browser_exception_releases_claimed_attempt(test_db, tmp_path, candidate_profile, monkeypatch):
    from unittest.mock import AsyncMock

    from app.models import ApplicationAttempt

    job = Job(
        id="job-crash-1",
        source="greenhouse",
        external_id="req-crash-1",
        url="https://boards.greenhouse.io/crashco/jobs/1",
        company="CrashCo",
        title="Reliability Engineer",
        stage=PipelineStage.ready_to_apply.value,
        final_score=92.0,
    )
    test_db.add(job)
    test_db.commit()

    mock_provider = MagicMock()
    mock_provider.fetch.return_value = RealForm(
        platform="greenhouse",
        source="greenhouse",
        url=job.url,
        title=job.title,
        controls=[
            FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="first_name"),
        ],
    )
    monkeypatch.setattr(
        "app.autonomous_loop.fill_application_form",
        AsyncMock(side_effect=RuntimeError("playwright target crashed")),
    )

    set_flag(test_db, "allow_live_submission", True, "test")
    set_flag(test_db, "adapter.greenhouse", True, "enable")
    settings = Settings(allow_live_submission=True, application_mode="autonomous", max_applications_per_day=5)
    runner = AutonomousRunner(
        db=test_db,
        settings=settings,
        config=AutonomousConfig(allow_live_submission=True, min_score_threshold=70.0, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=mock_provider,
    )

    rec = runner.run_job(job)
    assert rec.submitted is False
    assert rec.status == "fill_failed"
    assert "playwright target crashed" in (rec.error or "")

    attempt = test_db.execute(select(ApplicationAttempt).where(ApplicationAttempt.job_id == job.id)).scalar_one()
    assert attempt.claim_state == "unknown"


@pytest.mark.parametrize("interrupt_cls", [KeyboardInterrupt, asyncio.CancelledError])
def test_autonomous_browser_interrupt_releases_claimed_attempt_with_interrupted_error(
    test_db, tmp_path, candidate_profile, monkeypatch, interrupt_cls
):
    from app.models import ApplicationAttempt

    job = Job(
        id="job-interrupt-1",
        source="greenhouse",
        external_id="req-interrupt-1",
        url="https://boards.greenhouse.io/crashco/jobs/2",
        company="CrashCo",
        title="Reliability Engineer",
        stage=PipelineStage.ready_to_apply.value,
        final_score=92.0,
    )
    test_db.add(job)
    test_db.commit()

    mock_provider = MagicMock()
    mock_provider.fetch.return_value = RealForm(
        platform="greenhouse",
        source="greenhouse",
        url=job.url,
        title=job.title,
        controls=[
            FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="first_name"),
        ],
    )

    async def _interrupt(*_args, **_kwargs):
        raise interrupt_cls()

    monkeypatch.setattr("app.autonomous_loop.fill_application_form", _interrupt)

    set_flag(test_db, "allow_live_submission", True, "test")
    set_flag(test_db, "adapter.greenhouse", True, "enable")
    settings = Settings(allow_live_submission=True, application_mode="autonomous", max_applications_per_day=5)
    runner = AutonomousRunner(
        db=test_db,
        settings=settings,
        config=AutonomousConfig(allow_live_submission=True, min_score_threshold=70.0, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=mock_provider,
    )

    with pytest.raises(interrupt_cls):
        asyncio.run(runner.run_job_async(job))

    attempt = test_db.execute(select(ApplicationAttempt).where(ApplicationAttempt.job_id == job.id)).scalar_one()
    assert attempt.claim_state == "unknown"
    assert attempt.last_error == "interrupted"


def test_autonomous_unconfirmed_submit_with_success_slug_stays_submission_uncertain(
    test_db, tmp_path, candidate_profile, monkeypatch
):
    from unittest.mock import AsyncMock

    from app.models import ApplicationAttempt, SubmissionEvidence
    from app.review_actions import resolve_task
    from app.submission_engine import SubmissionResult

    job = Job(
        id="job-unc-slug-1",
        source="ashby",
        external_id="req-unc-slug-1",
        url="https://jobs.ashbyhq.com/acmeco/customer-success-manager",
        company="AcmeCo",
        title="Customer Success Manager",
        stage=PipelineStage.ready_to_apply.value,
        final_score=91.0,
    )
    test_db.add(job)
    test_db.commit()

    html_file = tmp_path / "ashby_cs.html"
    html_file.write_text(
        """
        <html><body>
          <form>
            <input name="first_name" id="first_name" required>
            <button type="submit">Submit Application</button>
          </form>
        </body></html>
        """,
        encoding="utf-8",
    )

    mock_provider = MagicMock()
    mock_provider.fetch.return_value = RealForm(
        platform="ashby",
        source="ashby",
        url=f"file://{html_file}",
        title=job.title,
        controls=[
            FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="first_name"),
        ],
    )
    mock_sub = AsyncMock(
        return_value=SubmissionResult(
            status="submission_uncertain",
            success=False,
            final_url=f"file://{html_file}",
            error="Submission not confirmed",
        )
    )
    monkeypatch.setattr("app.autonomous_loop.execute_live_submission", mock_sub)

    set_flag(test_db, "allow_live_submission", True, "test")
    set_flag(test_db, "adapter.ashby", True, "enable")
    settings = Settings(
        _env_file=None,
        allow_live_submission=True,
        application_mode="autonomous",
        max_applications_per_day=5,
    )
    runner = AutonomousRunner(
        db=test_db,
        settings=settings,
        config=AutonomousConfig(allow_live_submission=True, min_score_threshold=70.0, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=mock_provider,
    )

    rec = runner.run_job(job)
    assert rec.submitted is False
    assert rec.status == "submission_failed"
    test_db.refresh(job)
    app = test_db.execute(select(Application).where(Application.job_id == job.id)).scalar_one()
    assert job.stage == PipelineStage.submission_uncertain.value
    assert app.stage == PipelineStage.submission_uncertain.value

    ev = test_db.execute(select(SubmissionEvidence).where(SubmissionEvidence.application_id == app.id)).scalar_one()
    assert ev.sufficient is False

    attempt = test_db.execute(select(ApplicationAttempt).where(ApplicationAttempt.job_id == job.id)).scalar_one()
    assert attempt.claim_state == "unknown"

    # Resolving the review task clears submission_uncertain cleanly on both job and application
    task = test_db.execute(select(ReviewTask).where(ReviewTask.job_id == job.id, ReviewTask.status == "open")).scalar_one()
    resolve_task(test_db, task.id, "resolved")
    test_db.refresh(job)
    test_db.refresh(app)
    assert job.stage == PipelineStage.ready_to_apply.value
    assert app.stage == PipelineStage.ready_to_apply.value
    assert app.last_error is None


def test_autonomous_runner_never_defaults_to_mock_captcha_solver(test_db):
    from app.captcha_bridge import CloudCaptchaSolver

    default_runner = AutonomousRunner(db=test_db, settings=Settings(_env_file=None))
    assert default_runner.captcha_solver is None

    configured_runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None, captcha_provider="capsolver", captcha_api_key="test-key"),
    )
    assert isinstance(configured_runner.captcha_solver, CloudCaptchaSolver)
    assert configured_runner.captcha_solver.base_url == "https://api.capsolver.com"


def test_autonomous_live_unresolved_captcha_routes_to_needs_review(test_db, tmp_path, candidate_profile):
    from app.models import ApplicationAttempt, SubmissionEvidence

    html_file = tmp_path / "captcha_form.html"
    html_file.write_text(
        """
        <html><body>
          <form>
            <input name="first_name" id="first_name" required>
            <div class="g-recaptcha" data-sitekey="sitekey-real-check"></div>
            <textarea name="g-recaptcha-response"></textarea>
            <button type="submit">Submit Application</button>
          </form>
        </body></html>
        """,
        encoding="utf-8",
    )
    job = Job(
        id="job-captcha-block-1",
        source="greenhouse",
        external_id="req-captcha-1",
        url=f"file://{html_file}",
        company="CaptchaCo",
        title="Fraud Operations Analyst",
        stage=PipelineStage.ready_to_apply.value,
        final_score=91.0,
    )
    test_db.add(job)
    test_db.commit()

    mock_provider = MagicMock()
    mock_provider.fetch.return_value = RealForm(
        platform="greenhouse",
        source="greenhouse",
        url=f"file://{html_file}",
        title=job.title,
        controls=[
            FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="first_name"),
        ],
    )

    set_flag(test_db, "allow_live_submission", True, "test")
    set_flag(test_db, "adapter.greenhouse", True, "enable")
    settings = Settings(_env_file=None, allow_live_submission=True, application_mode="autonomous", max_applications_per_day=5)
    runner = AutonomousRunner(
        db=test_db,
        settings=settings,
        config=AutonomousConfig(allow_live_submission=True, min_score_threshold=70.0, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=mock_provider,
    )
    assert runner.captcha_solver is None

    rec = runner.run_job(job)
    assert rec.submitted is False
    assert rec.status == "captcha_blocked"
    assert "Unresolved CAPTCHA" in (rec.error or "")

    test_db.refresh(job)
    app = test_db.execute(select(Application).where(Application.job_id == job.id)).scalar_one()
    assert job.stage == PipelineStage.needs_review.value
    assert app.stage == PipelineStage.needs_review.value

    task = test_db.execute(select(ReviewTask).where(ReviewTask.job_id == job.id, ReviewTask.status == "open")).scalar_one()
    assert task.reason_code == "captcha_detected"

    attempt = test_db.execute(select(ApplicationAttempt).where(ApplicationAttempt.job_id == job.id)).scalar_one()
    assert attempt.claim_state == "needs_review"

    ev = test_db.execute(select(SubmissionEvidence).where(SubmissionEvidence.application_id == app.id)).scalar_one()
    assert ev.sufficient is False
    assert ev.kind == "dry_run_review"


def test_autonomous_dry_run_verification_challenge_routes_to_captcha_review(
    test_db, tmp_path, candidate_profile, monkeypatch
):
    from unittest.mock import AsyncMock

    from app.browser_filler import FormFillResult
    from app.models import ApplicationQuestionAudit, SubmissionEvidence

    job = Job(
        id="job-workday-verification-1",
        source="workday",
        external_id="R_1001",
        url="https://acme.wd3.myworkdayjobs.com/Acme_Careers/job/Ottawa/R_1001",
        company="Acme Bank",
        title="Senior Risk Analyst",
        platform="workday",
        stage=PipelineStage.ready_to_apply.value,
        final_score=91.0,
    )
    test_db.add(job)
    test_db.commit()

    provider = MagicMock()
    provider.fetch.return_value = RealForm(
        platform="workday",
        source="workday",
        url=job.url,
        title=job.title,
        controls=[
            FormControl(
                key="first_name",
                label="First Name",
                control_type=ControlType.TEXT,
                required=True,
                name="firstName",
            ),
        ],
    )
    monkeypatch.setattr(
        "app.autonomous_loop.fill_application_form",
        AsyncMock(
            return_value=FormFillResult(
                url=job.url,
                success=False,
                fields_attempted=0,
                fields_filled=0,
                unmatched_fields=["first_name"],
                error="captcha_detected: unresolved turnstile challenge blocks the application form",
            )
        ),
    )
    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None, application_mode="autonomous"),
        config=AutonomousConfig(
            allow_live_submission=False,
            min_score_threshold=70.0,
            profile_data=candidate_profile,
            output_dir=tmp_path,
        ),
        form_provider=provider,
    )

    rec = runner.run_job(job)
    assert rec.status == "captcha_blocked"
    assert rec.submitted is False
    assert "captcha_detected" in (rec.error or "")

    test_db.refresh(job)
    assert job.stage == PipelineStage.needs_review.value
    task = test_db.execute(
        select(ReviewTask).where(ReviewTask.job_id == job.id, ReviewTask.status == "open")
    ).scalar_one()
    assert task.reason_code == "captcha_detected"
    assert "Verification challenge" in task.title
    audits = test_db.execute(
        select(ApplicationQuestionAudit).where(ApplicationQuestionAudit.job_id == job.id)
    ).scalars().all()
    assert audits == []
    evidences = test_db.execute(
        select(SubmissionEvidence).where(SubmissionEvidence.application_id == job.application.id)
    ).scalars().all()
    assert any(e.kind == "dry_run_review" and not e.sufficient for e in evidences)


def test_autonomous_run_job_blocks_duplicates_closed_and_terminal_stages(test_db, tmp_path, candidate_profile):
    mock_provider = MagicMock()
    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None, blacklisted_companies=" , "),
        config=AutonomousConfig(allow_live_submission=False, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=mock_provider,
    )

    closed_job = Job(
        id="job-closed-1",
        source="greenhouse",
        external_id="req-closed-1",
        url="https://boards.greenhouse.io/acme/jobs/101",
        company="GoodCo",
        title="Fraud Analyst",
        stage=PipelineStage.closed.value,
        final_score=90.0,
    )
    dup_primary = Job(
        id="job-primary-1",
        source="greenhouse",
        external_id="req-prim-1",
        url="https://boards.greenhouse.io/acme/jobs/102",
        company="GoodCo",
        title="AML Analyst",
        stage=PipelineStage.ready_to_apply.value,
        final_score=90.0,
    )
    dup_child = Job(
        id="job-dup-1",
        source="ashby",
        external_id="req-dup-1",
        url="https://jobs.ashbyhq.com/acme/102",
        company="GoodCo",
        title="AML Analyst",
        stage=PipelineStage.ready_to_apply.value,
        duplicate_of_id="job-primary-1",
        final_score=90.0,
    )
    submitted_job = Job(
        id="job-submitted-1",
        source="greenhouse",
        external_id="req-sub-1",
        url="https://boards.greenhouse.io/acme/jobs/103",
        company="GoodCo",
        title="Risk Specialist",
        stage=PipelineStage.submitted.value,
        final_score=90.0,
    )
    test_db.add_all([closed_job, dup_primary, dup_child, submitted_job])
    test_db.commit()

    rec_closed = runner.run_job(closed_job)
    assert rec_closed.status == "job_closed"
    assert rec_closed.submitted is False

    rec_dup = runner.run_job(dup_child)
    assert rec_dup.status == "duplicate_blocked"
    assert rec_dup.submitted is False

    rec_sub = runner.run_job(submitted_job)
    assert rec_sub.status == "duplicate_blocked"
    assert rec_sub.submitted is False
    test_db.refresh(submitted_job)
    assert submitted_job.stage == PipelineStage.submitted.value
    assert mock_provider.fetch.call_count == 0


def test_autonomous_process_job_fails_closed_on_truth_violations_live_pdf_error_and_bad_id(
    test_db, tmp_path, candidate_profile, monkeypatch
):
    from unittest.mock import AsyncMock

    html_file = tmp_path / "guard_form.html"
    html_file.write_text("<form><input name='first_name' required></form>", encoding="utf-8")

    # 1. Path traversal job.id is blocked before creating directories
    bad_job = Job(
        id="../escape",
        source="greenhouse",
        external_id="req-esc-1",
        url=f"file://{html_file}",
        company="SafeCo",
        title="Analyst",
        stage=PipelineStage.ready_to_apply.value,
        final_score=85.0,
    )
    test_db.add(bad_job)
    test_db.commit()

    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None),
        config=AutonomousConfig(allow_live_submission=False, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=MagicMock(),
    )
    rec_bad = runner.run_job(bad_job)
    assert rec_bad.status == "fill_failed"
    assert rec_bad.submitted is False
    assert not (tmp_path.parent / "job_escape").exists()

    # 2. Live PDF render failure fails closed without uploading stub PDF
    job = Job(
        id="job-live-pdf-err",
        source="greenhouse",
        external_id="req-live-pdf-err",
        url=f"file://{html_file}",
        company="SafeCo",
        title="Analyst",
        stage=PipelineStage.ready_to_apply.value,
        final_score=90.0,
    )
    test_db.add(job)
    test_db.commit()

    set_flag(test_db, "allow_live_submission", True, "test")
    set_flag(test_db, "adapter.greenhouse", True, "enable")
    live_runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None, allow_live_submission=True, application_mode="autonomous"),
        config=AutonomousConfig(allow_live_submission=True, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=MagicMock(
            fetch=MagicMock(
                return_value=RealForm(
                    platform="greenhouse",
                    source="greenhouse",
                    url=f"file://{html_file}",
                    title="Analyst",
                    controls=[FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True)],
                )
            )
        ),
    )
    mock_fill = AsyncMock()
    monkeypatch.setattr("app.autonomous_loop.fill_application_form", mock_fill)
    monkeypatch.setattr("app.autonomous_loop.render_pdf_bytes", MagicMock(side_effect=RuntimeError("reportlab crash")))
    rec_pdf = live_runner.run_job(job)
    assert rec_pdf.status == "render_failed"
    assert rec_pdf.submitted is False
    assert mock_fill.call_count == 0

    # 3. Remaining Truth Guard violation after enforce_answer_truthfulness fails closed
    monkeypatch.undo()
    monkeypatch.setattr("app.autonomous_loop.fill_application_form", mock_fill)
    monkeypatch.setattr("app.truth_guard.audit_form_answers", lambda *a, **kw: ["Residual unverified claim"])
    monkeypatch.setattr("app.truth_guard.enforce_answer_truthfulness", lambda ans, *a, **kw: (ans, []))
    rec_tg = live_runner.run_job(job)
    assert rec_tg.status == "truth_guard_rejected"
    assert rec_tg.submitted is False
    assert mock_fill.call_count == 0


def test_autonomous_blacklist_word_boundary_stage_guards_symlink_and_dry_run_failure(
    test_db, tmp_path, candidate_profile, monkeypatch
):
    from unittest.mock import AsyncMock

    from app.browser_filler import FormFillResult
    from app.models import SubmissionEvidence

    # 1. Word-boundary blacklist: "td" blocks "TD Bank" but does NOT block "United Rentals"
    mock_provider = MagicMock()
    mock_provider.fetch.return_value = RealForm(
        platform="greenhouse",
        source="greenhouse",
        url="https://boards.greenhouse.io/united/jobs/1",
        title="Analyst",
        controls=[FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True)],
    )
    monkeypatch.setattr(
        "app.autonomous_loop.fill_application_form",
        AsyncMock(
            return_value=FormFillResult(
                url="https://boards.greenhouse.io/united/jobs/1",
                success=False,
                fields_attempted=1,
                fields_filled=0,
                error="Simulated dry-run failure",
            )
        ),
    )

    td_job = Job(
        id="job-td-1",
        source="greenhouse",
        external_id="td-1",
        url="https://boards.greenhouse.io/td/jobs/1",
        company="TD Bank",
        title="AML Analyst",
        stage=PipelineStage.ready_to_apply.value,
        final_score=90.0,
    )
    united_job = Job(
        id="job-united-1",
        source="greenhouse",
        external_id="united-1",
        url="https://boards.greenhouse.io/united/jobs/1",
        company="United Rentals",
        title="Risk Analyst",
        stage=PipelineStage.ready_to_apply.value,
        final_score=90.0,
    )
    uncertain_job = Job(
        id="job-uncertain-2",
        source="greenhouse",
        external_id="unc-2",
        url="https://boards.greenhouse.io/safe/jobs/2",
        company="SafeCo",
        title="Risk Analyst",
        stage=PipelineStage.submission_unknown.value,
        final_score=90.0,
    )
    gone_job = Job(
        id="job-gone-1",
        source="greenhouse",
        external_id="gone-1",
        url="https://boards.greenhouse.io/safe/jobs/3",
        company="SafeCo",
        title="Risk Analyst",
        stage=PipelineStage.ready_to_apply.value,
        liveness="gone",
        final_score=90.0,
    )
    test_db.add_all([td_job, united_job, uncertain_job, gone_job])
    test_db.commit()

    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None, blacklisted_companies="td"),
        config=AutonomousConfig(allow_live_submission=False, profile_data=candidate_profile, output_dir=tmp_path),
        form_provider=mock_provider,
    )

    with pytest.raises(RuntimeError, match="blacklisted"):
        runner.run_job(td_job)

    assert runner.run_job(uncertain_job).status == "duplicate_blocked"
    assert runner.run_job(gone_job).status == "job_closed"

    # Dry-run failure on United Rentals records review task, event, and evidence
    rec_fail = runner.run_job(united_job)
    assert rec_fail.status == "fill_failed"
    assert rec_fail.submitted is False
    test_db.refresh(united_job)
    assert united_job.stage == PipelineStage.needs_review.value
    open_tasks = test_db.execute(select(ReviewTask).where(ReviewTask.job_id == united_job.id, ReviewTask.status == "open")).scalars().all()
    assert len(open_tasks) == 1
    ev = test_db.execute(select(SubmissionEvidence).where(SubmissionEvidence.application_id == united_job.application.id)).scalars().all()
    assert any(e.kind == "dry_run_review" and not e.sufficient for e in ev)

    # 2. Symlinked artifact directory / resume PDF fails closed without overwriting target
    outside_target = tmp_path / "outside.pdf"
    outside_target.write_bytes(b"KEEP_ME")
    sym_dir = tmp_path / "sym_out"
    sym_dir.symlink_to(tmp_path)
    sym_runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None),
        config=AutonomousConfig(allow_live_submission=False, profile_data=candidate_profile, output_dir=sym_dir),
        form_provider=mock_provider,
    )
    united_job.stage = PipelineStage.ready_to_apply.value
    test_db.commit()
    assert sym_runner.run_job(united_job).status == "fill_failed"

    job_dir = tmp_path / f"job_{united_job.id}"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "tailored_resume.pdf").unlink(missing_ok=True)
    (job_dir / "tailored_resume.pdf").symlink_to(outside_target)
    rec_sym_pdf = runner.run_job(united_job)
    assert rec_sym_pdf.status == "render_failed"
    assert outside_target.read_bytes() == b"KEEP_ME"


def test_classify_close_error_categories():
    from app.browser_filler import _classify_close_error

    assert _classify_close_error("JavaScript heap out of memory") == "oom"
    assert _classify_close_error("Memory limit exceeded") == "oom"
    assert _classify_close_error("Navigation timeout of 30000 ms exceeded") == "timeout"
    assert _classify_close_error("Target page, context or browser has been closed") == "explicit_close"
    assert _classify_close_error("websocket is closed") == "explicit_close"
    assert _classify_close_error("some unrelated failure") == "unknown"


def test_fill_form_with_retry_retries_once_on_disconnect(test_db, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app import autonomous_loop as loop_mod

    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None),
        config=AutonomousConfig(allow_live_submission=False),
    )
    job = SimpleNamespace(title="Fraud Analyst")
    calls = 0

    async def fake_fill(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("Target page, context or browser has been closed")
        return SimpleNamespace(error=None, submitted=False, success=True)

    monkeypatch.setattr(loop_mod, "fill_application_form", fake_fill)
    res, err = asyncio.run(runner._fill_form_with_retry({"url": "https://example.com"}, job))
    assert calls == 2
    assert err is None
    assert res.success is True


def test_fill_form_with_retry_exhausts_after_two_disconnects(test_db, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app import autonomous_loop as loop_mod

    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None),
        config=AutonomousConfig(allow_live_submission=False),
    )
    job = SimpleNamespace(title="Fraud Analyst")
    calls = 0

    async def fake_fill(**_kwargs):
        nonlocal calls
        calls += 1
        raise RuntimeError("browser has been closed")

    monkeypatch.setattr(loop_mod, "fill_application_form", fake_fill)
    res, err = asyncio.run(runner._fill_form_with_retry({"url": "https://example.com"}, job))
    assert calls == 2
    assert res is None
    assert err is not None
    assert err.startswith("browser_disconnected_retry_exhausted:")


def test_fill_form_with_retry_retries_once_on_result_error(test_db, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app import autonomous_loop as loop_mod

    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None),
        config=AutonomousConfig(allow_live_submission=False),
    )
    job = SimpleNamespace(title="Fraud Analyst")
    calls = 0

    async def fake_fill(**_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return SimpleNamespace(
                error="browser_disconnected: context_init: target closed",
                submitted=False,
                confirmation_text=None,
                post_submit_screenshot_path=None,
            )
        return SimpleNamespace(error=None, submitted=False, success=True)

    monkeypatch.setattr(loop_mod, "fill_application_form", fake_fill)
    res, err = asyncio.run(runner._fill_form_with_retry({"url": "https://example.com"}, job))
    assert calls == 2
    assert err is None
    assert res.success is True


def test_fill_form_with_retry_no_retry_on_non_disconnect_error(test_db, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app import autonomous_loop as loop_mod

    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None),
        config=AutonomousConfig(allow_live_submission=False),
    )
    job = SimpleNamespace(title="Fraud Analyst")
    calls = 0

    async def fake_fill(**_kwargs):
        nonlocal calls
        calls += 1
        raise ValueError("invalid selector syntax")

    monkeypatch.setattr(loop_mod, "fill_application_form", fake_fill)
    res, err = asyncio.run(runner._fill_form_with_retry({"url": "https://example.com"}, job))
    assert calls == 1
    assert res is None
    assert err == "invalid selector syntax"


def test_fill_form_with_retry_never_retries_after_live_submit_entered(test_db, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app import autonomous_loop as loop_mod

    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None),
        config=AutonomousConfig(allow_live_submission=True),
    )
    job = SimpleNamespace(title="Fraud Analyst")
    calls = 0
    submit_calls = 0

    async def real_submit():
        nonlocal submit_calls
        submit_calls += 1
        raise RuntimeError("Target page, context or browser has been closed")

    async def fake_fill(**kwargs):
        nonlocal calls
        calls += 1
        await kwargs["live_submit_fn"]()

    monkeypatch.setattr(loop_mod, "fill_application_form", fake_fill)
    res, err = asyncio.run(
        runner._fill_form_with_retry(
            {"url": "https://example.com", "allow_live_submit": True, "live_submit_fn": real_submit},
            job,
        )
    )
    assert calls == 1
    assert submit_calls == 1
    assert res is None
    assert err is not None
    assert err.startswith("browser_disconnected_after_submit_entered:")


def test_fill_form_with_retry_preserves_submitted_result_on_disconnect(test_db, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app import autonomous_loop as loop_mod

    runner = AutonomousRunner(
        db=test_db,
        settings=Settings(_env_file=None),
        config=AutonomousConfig(allow_live_submission=True),
    )
    job = SimpleNamespace(title="Fraud Analyst")
    calls = 0

    async def fake_fill(**_kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(
            error="browser_disconnected: post_submit: target closed",
            submitted=True,
            confirmation_text="Thanks for applying!",
            post_submit_screenshot_path=None,
        )

    monkeypatch.setattr(loop_mod, "fill_application_form", fake_fill)
    res, err = asyncio.run(
        runner._fill_form_with_retry({"url": "https://example.com", "allow_live_submit": True}, job)
    )
    assert calls == 1
    assert err is None
    assert res.submitted is True
    assert res.confirmation_text == "Thanks for applying!"


