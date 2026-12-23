"""Integration tests for Phase 3: Track A + B merge, Migration v9, autocorrect/report hooks."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.autocorrect_loop import AutocorrectOrchestrator
from app.autonomous_loop import AutonomousApplicationRecord, AutonomousConfig, AutonomousRunner
from app.config import Settings
from app.db import Base
from app.form_engine import ControlType, FormControl
from app.models import (
    Application,
    ApplicationQuestionAudit,
    GeneratedReport,
    Job,
    PipelineStage,
    PortalAccountEvent,
)
from app.portal_auth import PortalAuthResult


def _db_session() -> tuple[Session, sessionmaker]:
    """Create an in-memory SQLite database for testing."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    db = Session()
    return db, Session


def _job_app(db: Session, **kwargs) -> tuple[Job, Application]:
    """Create a test job and application."""
    job = Job(
        source="greenhouse",
        external_id=kwargs.get("external_id", "99"),
        title=kwargs.get("title", "Fraud Analyst"),
        company=kwargs.get("company", "Bank"),
        location=kwargs.get("location", "Ottawa"),
        url=kwargs.get("url", "https://boards.greenhouse.io/bank/jobs/99"),
        description=kwargs.get("description", "Fraud work"),
        stage=kwargs.get("stage", PipelineStage.ready_to_apply.value),
        platform=kwargs.get("platform", "greenhouse"),
    )
    db.add(job)
    db.commit()
    application = Application(
        job_id=job.id,
        mode=kwargs.get("mode", "dry_run"),
        adapter_name=kwargs.get("adapter_name", "greenhouse"),
        cover_letter_text=kwargs.get("cover_letter_text", "Hi"),
    )
    db.add(application)
    db.commit()
    return job, application


def _mock_real_form(job: Job):
    """Create a mock RealForm for testing."""
    controls = [
        FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, options=[]),
        FormControl(key="last_name", label="Last Name", control_type=ControlType.TEXT, required=True, options=[]),
        FormControl(key="email", label="Email", control_type=ControlType.EMAIL, required=True, options=[]),
        FormControl(key="phone", label="Phone", control_type=ControlType.TEL, required=True, options=[]),
        FormControl(key="work_authorization", label="Work Authorization", control_type=ControlType.SELECT, required=True, options=["Yes", "No"]),
    ]
    # Create a simple object with the needed attributes
    return SimpleNamespace(
        url=job.url,
        platform=job.platform,
        controls=controls,
        source=job.source,
        external_id=job.external_id,
        title=job.title,
    )


class TestMigrationV9:
    """Test Migration v9 table creation and rollback compatibility."""

    def test_migration_v9_creates_new_tables(self):
        """Migration v9 should create application_question_audits, portal_account_events, generated_reports."""
        db, _Session = _db_session()
        try:
            from app.db import make_engine
            from app.migrations import run_migrations

            engine = make_engine("sqlite:///:memory:")
            applied = run_migrations(engine)
            assert 9 in applied

            from sqlalchemy import inspect
            tables = set(inspect(engine).get_table_names())
            assert "application_question_audits" in tables
            assert "portal_account_events" in tables
            assert "generated_reports" in tables
        finally:
            db.close()

    def test_application_question_audit_table_accepts_rows(self):
        """application_question_audits table should accept audit rows."""
        db, _ = _db_session()
        try:
            audit = ApplicationQuestionAudit(
                job_id="job-1",
                application_id="app-1",
                platform="greenhouse",
                field_key="work_authorization",
                question_label="Are you authorized to work in Canada?",
                control_type="select",
                required=True,
                answer_value="Yes",
                answer_source="vault",
                truth_guard_status="pass",
                dom_verified=True,
                wizard_step=1,
                error_code=None,
            )
            db.add(audit)
            db.commit()
            assert db.get(ApplicationQuestionAudit, audit.id) is not None
        finally:
            db.close()

    def test_portal_account_event_table_accepts_rows(self):
        """portal_account_events table should accept portal auth event rows."""
        db, _ = _db_session()
        try:
            event = PortalAccountEvent(
                portal_key="greenhouse",
                action="logged_in",
                credential_ref_id="ref-123",
                handoff_reason=None,
                profile_completed=True,
                resume_uploaded=True,
            )
            db.add(event)
            db.commit()
            assert db.get(PortalAccountEvent, event.id) is not None
        finally:
            db.close()

    def test_report_generator_reads_v9_audit_and_portal_tables(self):
        """Report Q&A and portal sections read v9 audit/event rows for dry-run apps."""
        from app.reporting_engine import ReportGenerator

        db, _ = _db_session()
        try:
            job, app = _job_app(db)
            app.stage = PipelineStage.ready_to_apply.value
            app.mode = "dry_run"
            db.commit()

            db.add(ApplicationQuestionAudit(
                job_id=job.id,
                application_id=app.id,
                platform="greenhouse",
                field_key="work_authorization",
                question_label="Are you authorized to work in Canada?",
                control_type="select",
                required=True,
                answer_value="Yes",
                answer_source="vault",
                truth_guard_status="pass",
                dom_verified=True,
                wizard_step=1,
            ))
            db.add_all([
                PortalAccountEvent(portal_key="rbc", action="reused_session"),
                PortalAccountEvent(portal_key="rbc", action="account_created", credential_ref_id="cred-ref-1"),
                PortalAccountEvent(portal_key="rbc", action="handoff_required", handoff_reason="mfa"),
            ])
            db.commit()

            generator = ReportGenerator(db, Settings(_env_file=None))
            report = generator.generate(period="daily")

            assert len(report.application_qa_summaries) == 1
            summary = report.application_qa_summaries[0]
            assert summary.application_id == app.id
            assert summary.job_id == job.id
            assert len(summary.qa_entries) == 1
            entry = summary.qa_entries[0]
            assert entry.question_key == "work_authorization"
            assert entry.question_label == "Are you authorized to work in Canada?"
            assert entry.answer_value == "Yes"
            assert entry.answer_source == "vault"
            assert entry.truth_guard_verdict == "pass"
            assert entry.dom_verified is True

            assert report.sessions_reused == 1
            assert report.new_accounts_created == 1
            assert report.mfa_captcha_handoffs == 1
        finally:
            db.close()

    def test_qa_audit_rows_take_precedence_over_pipeline_events(self):
        """Audit rows are used for an application instead of legacy fallback events."""
        from app.models import PipelineEvent
        from app.reporting_engine import ReportGenerator

        db, _ = _db_session()
        try:
            job, app = _job_app(db)
            app.stage = PipelineStage.ready_to_apply.value
            db.commit()
            db.add(ApplicationQuestionAudit(
                job_id=job.id,
                application_id=app.id,
                platform="greenhouse",
                field_key="from_audit",
                question_label="Audit Question",
                control_type="text",
                required=True,
                answer_value="audit answer",
                answer_source="vault",
                truth_guard_status="pass",
                dom_verified=True,
            ))
            db.add(PipelineEvent(
                job_id=job.id,
                from_stage=job.stage,
                to_stage=job.stage,
                message="Form fill fallback",
                payload_json=json.dumps({
                    "question_key": "from_event",
                    "question_label": "Event Question",
                    "answer_value": "event answer",
                    "answer_source": "llm",
                    "truth_guard_verdict": "warning",
                    "dom_verified": False,
                }),
            ))
            db.commit()

            report = ReportGenerator(db, Settings(_env_file=None)).generate(period="daily")

            assert len(report.application_qa_summaries) == 1
            entries = report.application_qa_summaries[0].qa_entries
            assert [e.question_key for e in entries] == ["from_audit"]
        finally:
            db.close()

    def test_generated_report_table_accepts_rows(self, tmp_path):
        """generated_reports table should accept report rows."""
        db, _ = _db_session()
        try:
            now = datetime.now(UTC)
            report = GeneratedReport(
                period_type="daily",
                period_start=now,
                period_end=now,
                markdown_path=str(tmp_path / "daily.md"),
                json_path=str(tmp_path / "daily.json"),
                html_path=str(tmp_path / "daily.html"),
                metrics_json='{"jobs_discovered": 5}',
            )
            db.add(report)
            db.commit()
            assert db.get(GeneratedReport, report.id) is not None
        finally:
            db.close()


class TestAutocorrectOrchestratorIntegration:
    """Test AutocorrectOrchestrator integration in autonomous loop."""

    def test_autocorrect_orchestrator_import_and_call_signature(self):
        """AutocorrectOrchestrator should be importable from app.autocorrect_loop and callable with run_cycle()."""
        db, _ = _db_session()
        try:
            orchestrator = AutocorrectOrchestrator(db, project="hunterxjob")
            report = orchestrator.run_cycle()
            assert report is not None
            assert hasattr(report, "timestamp")
            assert hasattr(report, "dry_run_sweep")
            assert hasattr(report, "failure_clusters")
            assert hasattr(report, "synthesized_candidates")
            assert hasattr(report, "benchmark_decisions")
            assert hasattr(report, "adapter_readiness")
            assert hasattr(report, "promoted_adapters")
        finally:
            db.close()

    def test_autonomous_runner_autocorrect_hook_executes_without_error(self, monkeypatch, tmp_path):
        """AutonomousRunner with run_autocorrect=True should execute AutocorrectOrchestrator.run_cycle() without import/signature errors."""
        db, Session = _db_session()
        try:
            from app import cli as cli_module
            from app import db as app_db

            # Patch the CLI module to use our test DB
            monkeypatch.setattr(cli_module, "get_settings", lambda: Settings(
                _env_file=None,
                database_file=str(tmp_path / "test.db"),
                allow_live_submission=False,
                application_mode="dry_run",
            ))
            monkeypatch.setattr(app_db, "SessionLocal", Session)
            monkeypatch.setattr(app_db, "init_db", lambda: None)

            # Create a job ready for dry-run
            job, _ = _job_app(db, stage=PipelineStage.ready_to_apply.value)

            config = AutonomousConfig(
                allow_live_submission=False,
                min_score_threshold=0.0,
                max_applications=1,
                run_autocorrect=True,
            )

            runner = AutonomousRunner(db=db, settings=Settings(_env_file=None, allow_live_submission=False), config=config)

            # Mock the form provider and browser form fill
            with patch.object(runner.form_provider, "fetch", return_value=_mock_real_form(job)), \
                 patch("app.autonomous_loop.fill_application_form", new_callable=AsyncMock) as mock_fill, \
                 patch("app.autonomous_loop.render_pdf_bytes", side_effect=[
                     b"%PDF-1.4 Resume",  # resume
                     b"%PDF-1.4 Cover Letter",  # cover letter
                 ]):
                mock_fill.return_value = SimpleNamespace(
                    success=True,
                    fields_attempted=5,
                    fields_filled=5,
                    field_reports={},
                    unmatched_fields=[],
                    files_attached=[],
                    screenshot_path=None,
                    screenshot_sha256=None,
                    trace_path=None,
                    trace_sha256=None,
                    submitted=False,
                    final_url=None,
                    confirmation_text=None,
                    candidate_id=None,
                    post_submit_screenshot_path=None,
                    post_submit_screenshot_sha256=None,
                    wizard_steps_completed=1,
                    error=None,
                    question_audits=[
                        {
                            "job_id": job.id,
                            "platform": "greenhouse",
                            "field_key": "work_authorization",
                            "question_label": "Work Authorization",
                            "control_type": "select",
                            "required": True,
                            "answer_value": "Yes",
                            "answer_source": "vault",
                            "truth_guard_status": "pass",
                            "dom_verified": True,
                            "wizard_step": 1,
                            "error_code": None,
                        }
                    ],
                    wizard_validation_errors=[],
                    portal_auth_result=PortalAuthResult(
                        portal_key="greenhouse",
                        action="logged_in",
                        credential_ref_id="ref-123",
                        handoff_reason=None,
                        profile_completed=True,
                        resume_uploaded=True,
                    ),
                )
                summary = runner.run()

            # Verify autocorrect ran without error
            assert summary.errors == 0 or summary.aborted_by_kill_switch

            # Verify application_question_audits persisted
            audits = db.query(ApplicationQuestionAudit).all()
            assert len(audits) >= 1
            assert any(a.field_key == "work_authorization" for a in audits)

            # Verify portal_account_events persisted with action="logged_in"
            portal_events = db.query(PortalAccountEvent).all()
            assert len(portal_events) >= 1
            assert any(e.action == "logged_in" for e in portal_events)

            # Verify generated_reports persisted (if generate_report=True)
            # Not testing here since generate_report=False in this config
        finally:
            db.close()


class TestCoverLetterPDFRendering:
    """Test tailored cover letter PDF rendering and attachment."""

    def test_cover_letter_pdf_rendered_and_passed_in_files(self, monkeypatch, tmp_path):
        """AutonomousRunner should render cover_letter_pdf and pass it in files dict."""
        db, _Session = _db_session()
        try:
            job, _ = _job_app(db, stage=PipelineStage.ready_to_apply.value)

            config = AutonomousConfig(
                allow_live_submission=False,
                min_score_threshold=0.0,
                max_applications=1,
            )

            runner = AutonomousRunner(db=db, settings=Settings(_env_file=None), config=config)

            with patch.object(runner.form_provider, "fetch", return_value=_mock_real_form(job)), \
                 patch("app.autonomous_loop.fill_application_form", new_callable=AsyncMock) as mock_fill, \
                 patch("app.autonomous_loop.render_pdf_bytes", side_effect=[
                     b"%PDF-1.4 Resume",  # resume
                     b"%PDF-1.4 Cover Letter",  # cover letter
                 ]) as mock_render:
                mock_fill.return_value = SimpleNamespace(
                    success=True,
                    fields_attempted=5,
                    fields_filled=5,
                    field_reports={},
                    unmatched_fields=[],
                    files_attached=[],
                    screenshot_path=None,
                    screenshot_sha256=None,
                    trace_path=None,
                    trace_sha256=None,
                    submitted=False,
                    final_url=None,
                    confirmation_text=None,
                    candidate_id=None,
                    post_submit_screenshot_path=None,
                    post_submit_screenshot_sha256=None,
                    wizard_steps_completed=1,
                    error=None,
                    question_audits=[],
                    wizard_validation_errors=[],
                )
                runner.run()

            # Verify render_pdf_bytes was called twice (resume + cover letter)
            assert mock_render.call_count == 2

            # Verify fill_application_form was called with both resume and cover_letter in files
            call_args = mock_fill.call_args
            assert call_args is not None
            files = call_args.kwargs.get("files", {})
            assert "resume" in files
            assert "cover_letter" in files
        finally:
            db.close()


class TestPortalAuthResultActionMapping:
    """Test PortalAuthResult action mapping to 'logged_in'."""

    def test_portal_auth_result_action_values(self):
        """PortalAuthResult should use 'logged_in' for successful auth (not 'authenticated')."""
        # Check the actual action values used in portal_auth.py
        result = PortalAuthResult(portal_key="greenhouse", action="logged_in")
        assert result.action == "logged_in"

        result2 = PortalAuthResult(portal_key="greenhouse", action="account_created")
        assert result2.action == "account_created"

        result3 = PortalAuthResult(portal_key="greenhouse", action="reused_session")
        assert result3.action == "reused_session"

    def test_autonomous_loop_trace_portal_auth_maps_logged_in(self, monkeypatch, tmp_path):
        """AutonomousLoop trace_portal_auth should map 'logged_in' as success with password auth_method."""
        db, _Session = _db_session()
        try:
            job, _ = _job_app(db, stage=PipelineStage.ready_to_apply.value)

            config = AutonomousConfig(
                allow_live_submission=False,
                min_score_threshold=0.0,
                max_applications=1,
            )

            runner = AutonomousRunner(db=db, settings=Settings(_env_file=None), config=config)

            with patch.object(runner.form_provider, "fetch", return_value=_mock_real_form(job)), \
                 patch("app.autonomous_loop.fill_application_form", new_callable=AsyncMock) as mock_fill, \
                 patch("app.autonomous_loop.render_pdf_bytes", side_effect=[
                     b"%PDF-1.4 Resume",  # resume
                     b"%PDF-1.4 Cover Letter",  # cover letter
                 ]):
                # Create a mock FormFillResult with portal_auth_result
                mock_fill_result = SimpleNamespace(
                    success=True,
                    fields_attempted=5,
                    fields_filled=5,
                    field_reports={},
                    unmatched_fields=[],
                    files_attached=[],
                    screenshot_path=None,
                    screenshot_sha256=None,
                    trace_path=None,
                    trace_sha256=None,
                    submitted=False,
                    final_url=None,
                    confirmation_text=None,
                    candidate_id=None,
                    post_submit_screenshot_path=None,
                    post_submit_screenshot_sha256=None,
                    wizard_steps_completed=1,
                    error=None,
                    question_audits=[],
                    wizard_validation_errors=[],
                    portal_auth_result=PortalAuthResult(
                        portal_key="greenhouse",
                        action="logged_in",
                        credential_ref_id="ref-123",
                        handoff_reason=None,
                        profile_completed=True,
                        resume_uploaded=True,
                    ),
                )
                mock_fill.return_value = mock_fill_result

                runner.run()

            # Verify portal_account_events persisted with action="logged_in"
            portal_events = db.query(PortalAccountEvent).all()
            assert len(portal_events) >= 1
            assert any(e.action == "logged_in" for e in portal_events)
        finally:
            db.close()


class TestReportAPIEndpoints:
    """Test GET /api/reports/{period} and /api/reports/summary endpoints."""

    def test_get_report_daily(self):
        """GET /api/reports/daily should return daily report."""
        db, _Session = _db_session()
        try:
            from app.config import Settings
            from app.remote_api import get_report

            settings = Settings(_env_file=None)
            # Should not raise
            report = get_report("daily", db, settings)
            assert isinstance(report, dict)
            assert report["period"] == "daily"
        finally:
            db.close()

    def test_get_report_weekly(self):
        """GET /api/reports/weekly should return weekly report."""
        db, _Session = _db_session()
        try:
            from app.config import Settings
            from app.remote_api import get_report

            settings = Settings(_env_file=None)
            report = get_report("weekly", db, settings)
            assert isinstance(report, dict)
            assert report["period"] == "weekly"
        finally:
            db.close()

    def test_get_report_monthly(self):
        """GET /api/reports/monthly should return monthly report."""
        db, _Session = _db_session()
        try:
            from app.config import Settings
            from app.remote_api import get_report

            settings = Settings(_env_file=None)
            report = get_report("monthly", db, settings)
            assert isinstance(report, dict)
            assert report["period"] == "monthly"
        finally:
            db.close()

    def test_get_report_invalid_period_returns_400(self):
        """GET /api/reports/invalid should return 400."""
        db, _Session = _db_session()
        try:
            from fastapi import HTTPException

            from app.config import Settings
            from app.remote_api import get_report

            settings = Settings(_env_file=None)
            with pytest.raises(HTTPException) as exc_info:
                get_report("invalid", db, settings)
            assert exc_info.value.status_code == 400
        finally:
            db.close()

    def test_reports_summary_endpoint_not_shadowed(self):
        """GET /api/reports/summary should still work (no route shadowing)."""
        db, _Session = _db_session()
        try:
            from app.config import Settings
            from app.remote_api import reports_summary

            settings = Settings(_env_file=None)
            summary = reports_summary(db, settings)
            assert isinstance(summary, dict)
            assert "live_submission_locked" in summary
        finally:
            db.close()


class TestCLIReportCommand:
    """Test ./hunterx report CLI command."""

    def test_cli_report_stdout_json(self, monkeypatch, tmp_path):
        """./hunterx report --period daily --format json --stdout should output JSON to stdout."""
        db, Session = _db_session()
        try:
            from app import cli as cli_module
            from app import db as app_db
            from app.cli import main as cli_main
            from app.config import Settings
            monkeypatch.setattr(cli_module, "get_settings", lambda: Settings(
                _env_file=None,
                database_file=str(tmp_path / "test.db"),
            ))
            monkeypatch.setattr(app_db, "SessionLocal", Session)
            monkeypatch.setattr(app_db, "init_db", lambda: None)

            # Create test data
            _job, _ = _job_app(db, stage=PipelineStage.ready_to_apply.value)
            from app.models import SubmissionEvidence
            db.add(SubmissionEvidence(
                application_id="app-1",
                kind="dry_run",
                adapter_name="greenhouse",
            ))
            db.commit()

            import sys
            from io import StringIO
            old_stdout = sys.stdout
            sys.stdout = StringIO()
            try:
                exit_code = cli_main(["report", "--period", "daily", "--format", "json", "--stdout"])
                output = sys.stdout.getvalue()
            finally:
                sys.stdout = old_stdout

            assert exit_code == 0
            parsed = json.loads(output)
            assert parsed["period"] == "daily"
            assert "jobs_discovered" in parsed
        finally:
            db.close()


def test_autonomous_passes_matched_portal_key_when_unenrolled(monkeypatch, tmp_path):
    db, _Session = _db_session()
    try:
        from app.config import Settings

        job, _ = _job_app(
            db,
            external_id="req-workday-cibc",
            url="https://careers.cibc.com/en/job/12345/senior-fraud-analyst",
            company="CIBC",
        )
        job.final_score = 85.0
        db.commit()

        monkeypatch.setattr("app.credentials_api.find_enrolled_credential", lambda *a, **k: None)

        config = AutonomousConfig(
            allow_live_submission=False,
            min_score_threshold=0.0,
            max_applications=1,
            output_dir=tmp_path,
        )
        runner = AutonomousRunner(
            db=db,
            settings=Settings(_env_file=None, allow_live_submission=False),
            config=config,
        )
        fill_result = SimpleNamespace(
            success=True,
            fields_attempted=5,
            fields_filled=5,
            field_reports={},
            unmatched_fields=[],
            files_attached=[],
            screenshot_path=None,
            screenshot_sha256=None,
            trace_path=None,
            trace_sha256=None,
            submitted=False,
            final_url=None,
            confirmation_text=None,
            candidate_id=None,
            post_submit_screenshot_path=None,
            post_submit_screenshot_sha256=None,
            wizard_steps_completed=1,
            error=None,
            question_audits=[],
            wizard_validation_errors=[],
        )
        mock_fill = AsyncMock(return_value=fill_result)
        with patch.object(runner.form_provider, "fetch", return_value=_mock_real_form(job)), \
             patch("app.autonomous_loop.fill_application_form", mock_fill), \
             patch("app.autonomous_loop.render_pdf_bytes", side_effect=[b"%PDF-1.4 Resume", b"%PDF-1.4 Cover Letter"]):
            record = runner.run_job(job)

        assert record.status == "dry_run_verified"
        assert mock_fill.call_args is not None
        assert mock_fill.call_args.kwargs["portal_key"] == "cibc"
        assert mock_fill.call_args.kwargs["portal_account"] is None
    finally:
        db.close()


def test_cycle_hooks_run_once_even_when_process_job_fails(monkeypatch, tmp_path):
    from pathlib import Path

    from app import autocorrect_loop as autocorrect_module
    from app import reporting_engine as reporting_module
    from app.config import Settings

    db, _Session = _db_session()
    try:
        job, _ = _job_app(db, external_id="hooks-1")
        job.final_score = 85.0
        db.commit()

        calls: dict[str, object] = {"autocorrect": 0, "report_generate": 0, "report_save": []}

        def fake_cycle(self):
            calls["autocorrect"] = int(calls["autocorrect"]) + 1
            return SimpleNamespace()

        monkeypatch.setattr(autocorrect_module.AutocorrectOrchestrator, "run_cycle", fake_cycle)

        original_generate = reporting_module.ReportGenerator.generate

        def fake_generate(self, period="daily"):
            calls["report_generate"] = int(calls["report_generate"]) + 1
            return original_generate(self, period=period)

        def fake_save(self, report, out_dir, formats=None):
            calls["report_save"].append(Path(out_dir))
            return {"md": None, "json": None, "html": None}

        monkeypatch.setattr(reporting_module.ReportGenerator, "generate", fake_generate)
        monkeypatch.setattr(reporting_module.ReportGenerator, "save_report", fake_save)

        async def failing_process(self, job, book, out_dir):
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform="greenhouse",
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="fill_failed",
                submitted=False,
                error="boom",
            )

        monkeypatch.setattr(AutonomousRunner, "_process_job", failing_process)
        config = AutonomousConfig(
            allow_live_submission=False,
            min_score_threshold=0.0,
            max_applications=5,
            output_dir=tmp_path,
            run_autocorrect=True,
            generate_report=True,
            report_period="daily",
        )
        runner = AutonomousRunner(
            db=db,
            settings=Settings(_env_file=None, allow_live_submission=False),
            config=config,
        )

        summary = runner.run()
        assert summary.errors == 1
        assert calls["autocorrect"] == 1
        assert calls["report_generate"] == 1
        assert calls["report_save"] == [tmp_path]

        calls["autocorrect"] = 0
        calls["report_generate"] = 0
        calls["report_save"] = []

        async def raising_process(self, job, book, out_dir):
            raise RuntimeError("process exploded")

        monkeypatch.setattr(AutonomousRunner, "_process_job", raising_process)
        with pytest.raises(RuntimeError, match="process exploded"):
            runner.run()
        assert calls["autocorrect"] == 1
        assert calls["report_generate"] == 1
        assert calls["report_save"] == [tmp_path]
    finally:
        db.close()


def test_cycle_default_report_path_resolves_under_v2(monkeypatch, tmp_path):
    from pathlib import Path

    from app import autonomous_loop as autonomous_module
    from app import reporting_engine as reporting_module
    from app.config import Settings

    db, _Session = _db_session()
    try:
        job, _ = _job_app(db, external_id="hooks-default-report-path")
        job.final_score = 85.0
        db.commit()

        captured_dirs: list[Path] = []

        def fake_save(self, report, out_dir, formats=None):
            captured_dirs.append(Path(out_dir))
            return {"md": None, "json": None, "html": None}

        monkeypatch.setattr(reporting_module.ReportGenerator, "save_report", fake_save)

        async def failing_process(self, job, book, out_dir):
            return AutonomousApplicationRecord(
                job_id=job.id,
                company=job.company,
                title=job.title,
                url=job.url,
                platform="greenhouse",
                score=float(job.final_score or 0.0),
                stage=job.stage,
                status="fill_failed",
                submitted=False,
                error="boom",
            )

        monkeypatch.setattr(AutonomousRunner, "_process_job", failing_process)
        settings = Settings(
            _env_file=None,
            allow_live_submission=False,
            artifact_dir=str(tmp_path / "artifacts"),
        )
        config = AutonomousConfig(
            allow_live_submission=False,
            min_score_threshold=0.0,
            max_applications=5,
            output_dir=None,
            generate_report=True,
        )
        runner = AutonomousRunner(db=db, settings=settings, config=config)
        runner.run()

        expected = Path(autonomous_module.__file__).resolve().parent.parent / "reports"
        assert captured_dirs == [expected]
    finally:
        db.close()
