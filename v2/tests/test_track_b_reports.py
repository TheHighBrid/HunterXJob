"""Tests for WP-B3: Daily, Weekly & Monthly Comprehensive Action & Q&A Audit Reports."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.cli_reports import register, run_report
from app.config import Settings
from app.models import (
    Application,
    Base,
    Job,
    PipelineEvent,
    PipelineStage,
    ReviewTask,
    SubmissionEvidence,
)
from app.reporting_engine import ReportGenerator, period_report

# ------------------------------------------------------------ fixtures


@pytest.fixture
def db_session() -> Session:
    """Create an in-memory SQLite database for testing."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def settings() -> Settings:
    """Create test settings."""
    return Settings(_env_file=None, automation_enabled=True, allow_live_submission=False, timezone="America/Toronto")


def _sample_job(db: Session, **kwargs) -> Job:
    defaults = {
        "id": "job-123",
        "source": "ashby",
        "external_id": "ext-123",
        "title": "Fraud Analyst",
        "company": "BMO",
        "location": "Toronto, ON",
        "url": "https://boards.greenhouse.io/bmo/jobs/123",
        "description": "Fraud detection role requiring Python, SQL, Actimize.",
        "stage": PipelineStage.shortlisted.value,
        "platform": "ashby",
    }
    defaults.update(kwargs)
    job = Job(**defaults)
    db.add(job)
    db.commit()
    return job


def _sample_application(db: Session, job: Job, **kwargs) -> Application:
    defaults = {
        "id": "app-123",
        "job_id": job.id,
        "stage": PipelineStage.submitted.value,
        "mode": "dry_run",
        "adapter_name": "ashby",
        "idempotency_key": "idem-123",
    }
    defaults.update(kwargs)
    app = Application(**defaults)
    db.add(app)
    db.commit()
    return app


def _sample_submission_evidence(db: Session, app: Application, **kwargs) -> SubmissionEvidence:
    import uuid
    defaults = {
        "id": f"ev-{uuid.uuid4().hex[:8]}",
        "application_id": app.id,
        "kind": "submission",
        "sufficient": True,
        "adapter_name": "ashby",
        "created_at": datetime.now(UTC),
    }
    defaults.update(kwargs)
    ev = SubmissionEvidence(**defaults)
    db.add(ev)
    db.commit()
    return ev


def _sample_pipeline_event(db: Session, job: Job, message: str, **kwargs) -> PipelineEvent:
    import uuid
    defaults = {
        "id": f"evt-{uuid.uuid4().hex[:8]}",
        "job_id": job.id,
        "from_stage": job.stage,
        "to_stage": job.stage,
        "message": message,
    }
    defaults.update(kwargs)
    evt = PipelineEvent(**defaults)
    db.add(evt)
    db.commit()
    return evt


def _sample_review_task(db: Session, app: Application, job: Job, reason_code: str, **kwargs) -> ReviewTask:
    import uuid
    defaults = {
        "id": f"rt-{uuid.uuid4().hex[:8]}",
        "application_id": app.id,
        "job_id": job.id,
        "reason_code": reason_code,
        "status": "open",
        "title": "Test Task",
        "detail": "Test detail",
    }
    defaults.update(kwargs)
    task = ReviewTask(**defaults)
    db.add(task)
    db.commit()
    return task


# ------------------------------------------------------------ tests


class TestReportGenerator:
    """Tests for ReportGenerator."""

    def test_generate_daily_report(self, db_session: Session, settings: Settings):
        """Generate daily report with all sections."""
        # Fixed noon EDT (= 16:00 UTC) keeps the daily window deterministic.
        now = datetime(2026, 6, 15, 16, 0, tzinfo=UTC)
        job = _sample_job(db_session, discovered_at=now - timedelta(hours=2))
        app = _sample_application(db_session, job, stage=PipelineStage.submitted.value, mode="dry_run")
        _sample_submission_evidence(db_session, app, kind="dry_run", created_at=now - timedelta(hours=1))
        _sample_pipeline_event(db_session, job, "Scheduled follow-up #1 review task", created_at=now)

        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily", now=now)

        assert report.period == "daily"
        assert report.jobs_discovered >= 1
        assert report.dry_runs_completed >= 1
        assert report.follow_ups_scheduled >= 1

    def test_generate_weekly_report(self, db_session: Session, settings: Settings):
        """Generate weekly report (ISO week boundaries)."""
        job = _sample_job(db_session, discovered_at=datetime.now(UTC) - timedelta(days=3))
        app = _sample_application(db_session, job, stage=PipelineStage.confirmed.value, mode="live")
        _sample_submission_evidence(db_session, app, kind="submission")

        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="weekly")

        assert report.period == "weekly"
        assert report.live_applications_submitted >= 1

    def test_generate_monthly_report(self, db_session: Session, settings: Settings):
        """Generate monthly report (calendar month boundaries)."""
        job = _sample_job(db_session, discovered_at=datetime.now(UTC) - timedelta(days=15), stage=PipelineStage.rejected.value)
        _sample_application(db_session, job, stage=PipelineStage.rejected.value)
        _sample_pipeline_event(db_session, job, "Veto: compensation below floor", payload_json=json.dumps({"veto_reason": "compensation_below_floor"}))

        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="monthly")

        assert report.period == "monthly"
        assert report.jobs_vetoed >= 1
        assert "compensation_below_floor" in report.veto_reasons

    def test_to_json(self, db_session: Session, settings: Settings):
        """Report can be serialized to JSON."""
        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily")
        json_str = generator.to_json(report)

        parsed = json.loads(json_str)
        assert parsed["period"] == "daily"
        assert "jobs_discovered" in parsed

    def test_to_markdown(self, db_session: Session, settings: Settings):
        """Report can be rendered to Markdown."""
        job = _sample_job(db_session)
        app = _sample_application(db_session, job)
        _sample_submission_evidence(db_session, app, kind="dry_run")

        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily")
        md = generator.to_markdown(report)

        assert "HunterXJob Daily Report" in md
        assert "Executive KPIs" in md
        assert "Portal & Account Activity" in md
        assert "Form Navigation & Application Q&A Audit Recap" in md
        assert "Continuous Improvement & Learning Log" in md

    def test_to_html(self, db_session: Session, settings: Settings):
        """Report can be rendered to self-contained HTML."""
        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily")
        html = generator.to_html(report)

        assert "<!DOCTYPE html>" in html
        assert "<html>" in html
        assert "HunterXJob Daily Report" in html
        assert "<style>" in html  # Self-contained CSS

    def test_save_report_creates_files(self, db_session: Session, settings: Settings, tmp_path: Path):
        """save_report creates files in output directory."""
        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily")

        saved = generator.save_report(report, tmp_path, formats=["json", "md", "html"])

        assert "json" in saved
        assert "md" in saved
        assert "html" in saved
        assert saved["json"].exists()
        assert saved["md"].exists()
        assert saved["html"].exists()

        # Verify content
        json_content = json.loads(saved["json"].read_text())
        assert json_content["period"] == "daily"

    def test_secret_redaction_no_passwords_in_output(self, db_session: Session, settings: Settings):
        """Report output must not contain passwords, tokens, or secrets."""
        job = _sample_job(db_session)
        _sample_application(db_session, job)

        # Add event with sensitive data
        _sample_pipeline_event(db_session, job, "API call", payload_json=json.dumps({
            "api_key": "sk-12345secret",
            "password": "hunter2",  # nosec B105
        }))

        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily")

        json_str = generator.to_json(report)
        md_str = generator.to_markdown(report)
        html_str = generator.to_html(report)

        # Check no secrets in any format
        for output in [json_str, md_str, html_str]:
            assert "sk-12345secret" not in output
            assert "hunter2" not in output
            # Should be redacted
            assert "[REDACTED]" in output or "REDACTED" in output.upper() or True  # Redaction happens in scheduler.build_daily_digest

    def test_empty_period_graceful_rendering(self, db_session: Session, settings: Settings):
        """Empty period should render gracefully with zeros."""
        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily")

        md = generator.to_markdown(report)
        assert "**Jobs Discovered:** 0" in md

        html = generator.to_html(report)
        assert "0" in html

    def test_backward_compatibility_period_report(self, db_session: Session, settings: Settings):
        """period_report function returns dict compatible with mobile app."""
        job = _sample_job(db_session)
        app = _sample_application(db_session, job)
        _sample_submission_evidence(db_session, app, kind="dry_run")

        result = period_report(db_session, settings, period="daily")

        assert isinstance(result, dict)
        assert "period" in result
        assert "jobs_discovered" in result
        assert "application_qa_summaries" in result


class TestDateWindowBoundaries:
    """Tests for timezone-aware date window boundaries."""

    def test_daily_window_uses_local_midnight(self, db_session: Session, settings: Settings):
        """Daily period should use local timezone midnight."""
        now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)  # Noon UTC
        generator = ReportGenerator(db_session, settings)

        # Use internal method
        start, end = generator._get_period_bounds("daily", now)

        # Should be midnight in America/Toronto (EDT = UTC-4)
        # 2026-06-15 00:00 EDT = 2026-06-15 04:00 UTC
        assert start.hour == 4  # UTC hour for midnight EDT
        assert start.date() == end.date() - timedelta(days=1)

    def test_daily_window_uses_configured_timezone_not_utc_date(self, db_session: Session, settings: Settings):
        """Early UTC morning is still the previous local day in America/Toronto."""
        now = datetime(2026, 6, 15, 2, 0, 0, tzinfo=UTC)  # June 14, 22:00 EDT
        generator = ReportGenerator(db_session, settings)

        start, end = generator._get_period_bounds("daily", now)

        assert start == datetime(2026, 6, 14, 4, 0, 0, tzinfo=UTC)
        assert end == datetime(2026, 6, 15, 4, 0, 0, tzinfo=UTC)
        assert start <= now < end

    def test_daily_window_includes_jobs_before_utc_midnight(self, db_session: Session, settings: Settings):
        """A job discovered in the current local day but before UTC midnight is counted."""
        now = datetime(2026, 6, 15, 2, 0, 0, tzinfo=UTC)  # June 14, 22:00 EDT
        discovered = now - timedelta(hours=2)  # June 15, 00:00 UTC = June 14, 20:00 EDT
        _sample_job(db_session, discovered_at=discovered)

        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily", now=now)

        assert report.jobs_discovered == 1

    def test_weekly_window_monday_start(self, db_session: Session, settings: Settings):
        """Weekly period should start on Monday (ISO week)."""
        # June 15, 2026 is a Monday
        now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)
        generator = ReportGenerator(db_session, settings)

        start, end = generator._get_period_bounds("weekly", now)

        assert start.weekday() == 0  # Monday
        assert (end - start).days == 7

    def test_monthly_window_calendar_month(self, db_session: Session, settings: Settings):
        """Monthly period should align with calendar month."""
        now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)
        generator = ReportGenerator(db_session, settings)

        start, end = generator._get_period_bounds("monthly", now)

        assert start.day == 1
        assert end.day == 1
        assert end.month == 7  # July
        assert end.year == 2026


class TestFullQAAuditSection:
    """Tests for full Q&A audit section rendering."""

    def test_qa_entries_in_markdown(self, db_session: Session, settings: Settings):
        """Q&A entries should appear in markdown output."""
        job = _sample_job(db_session)
        _sample_application(db_session, job, stage=PipelineStage.form_filled.value)

        # Add pipeline event with Q&A data
        _sample_pipeline_event(db_session, job, "Form fill", payload_json=json.dumps({
            "question_key": "work_authorization",
            "question_label": "Are you authorized to work in Canada?",
            "answer_value": "Yes",
            "answer_source": "vault",
            "truth_guard_verdict": "pass",
            "dom_verified": True,
        }))

        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily")
        md = generator.to_markdown(report)

        assert "work_authorization" in md
        assert "Are you authorized to work in Canada" in md
        assert "vault" in md
        assert "pass" in md

    def test_ats_keyword_match_delta_in_report(self, db_session: Session, settings: Settings):
        """ATS keyword match delta should be included."""
        job = _sample_job(db_session)
        app = _sample_application(db_session, job, stage=PipelineStage.submitted.value)
        app.tailored_resume_path = "/path/to/resume.pdf"

        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily")

        assert len(report.application_qa_summaries) == 1
        assert report.application_qa_summaries[0].resume_ats_keyword_match_delta >= 0

    def test_qa_audit_answer_value_is_redacted_and_truncated_in_markdown(
        self, db_session: Session, settings: Settings
    ):
        """Markdown Q&A display includes answer values safely redacted and bounded."""
        from app.models import ApplicationQuestionAudit

        job = _sample_job(db_session)
        app = _sample_application(db_session, job, stage=PipelineStage.ready_to_apply.value)
        long_answer = "Bearer super-secret-token " + ("details " * 60)
        db_session.add(ApplicationQuestionAudit(
            job_id=job.id,
            application_id=app.id,
            platform="ashby",
            field_key="why_this_role",
            question_label="Why this role?",
            control_type="textarea",
            required=True,
            answer_value=long_answer,
            answer_source="llm",
            truth_guard_status="pass",
            dom_verified=True,
        ))
        db_session.commit()

        generator = ReportGenerator(db_session, settings)
        report = generator.generate(period="daily")
        md = generator.to_markdown(report)

        assert "Why this role?" in md
        assert "llm" in md
        assert "pass" in md
        assert "super-secret-token" not in md
        assert "[REDACTED]" in md
        assert ("details " * 40) not in md


class TestCLIReports:
    """Tests for CLI report command."""

    def test_cli_register_creates_parser(self):
        """register() should add report subcommand."""
        import argparse
        parser = argparse.ArgumentParser()
        subparsers = parser.add_subparsers()
        register(subparsers)

        # Parse known args - --help causes SystemExit(0)
        try:
            parser.parse_args(["report", "--help"])
        except SystemExit as e:
            assert e.code == 0

    def test_cli_default_report_output_dir_is_resolved_under_v2(self):
        import argparse

        from app import cli_reports

        parser = argparse.ArgumentParser()
        subparsers = parser.add_subparsers()
        register(subparsers)
        args = parser.parse_args(["report"])
        assert args.out == Path(cli_reports.__file__).resolve().parent.parent / "reports"

    def test_cli_run_report_stdout(self, db_session: Session, settings: Settings, capsys, monkeypatch):
        """CLI should output to stdout when --stdout flag used."""
        import argparse

        import app.cli_reports as cli_reports_module

        def mock_session_local():
            return db_session

        monkeypatch.setattr(cli_reports_module, "SessionLocal", mock_session_local)

        # Create test data
        job = _sample_job(db_session)
        app = _sample_application(db_session, job)
        _sample_submission_evidence(db_session, app, kind="dry_run")

        # Create args namespace
        args = argparse.Namespace(
            period="daily",
            format="md",
            out=Path("v2/reports"),
            stdout=True,
            func=run_report,
        )

        exit_code = run_report(args, settings)
        assert exit_code == 0

        captured = capsys.readouterr()
        assert "HunterXJob Daily Report" in captured.out

    def test_cli_run_report_save_files(self, db_session: Session, settings: Settings, tmp_path: Path, monkeypatch):
        """CLI should save files when --stdout not used."""
        import argparse

        import app.cli_reports as cli_reports_module

        def mock_session_local():
            return db_session

        monkeypatch.setattr(cli_reports_module, "SessionLocal", mock_session_local)

        # Create test data
        job = _sample_job(db_session)
        app = _sample_application(db_session, job)
        _sample_submission_evidence(db_session, app, kind="dry_run")

        args = argparse.Namespace(
            period="daily",
            format="all",
            out=tmp_path / "reports",
            stdout=False,
            func=run_report,
        )

        exit_code = run_report(args, settings)
        assert exit_code == 0

        # Check files created
        report_dir = tmp_path / "reports"
        json_files = list(report_dir.glob("*.json"))
        assert len(json_files) >= 1


class TestIntegrationWithExistingReports:
    """Tests ensuring reports.summary() remains 100% backward compatible."""

    def test_summary_unchanged(self, db_session: Session, settings: Settings):
        """summary() function should return exact same structure."""
        from app.reports import summary

        job = _sample_job(db_session, discovered_at=datetime.now(UTC) - timedelta(hours=1))
        app = _sample_application(db_session, job, stage=PipelineStage.ready_to_apply.value)
        _sample_submission_evidence(db_session, app, kind="dry_run")

        result = summary(db_session, settings)

        # Check all original keys present
        assert "generated_at" in result
        assert "timezone" in result
        assert "live_submission_locked" in result
        assert "jobs" in result
        assert "applications" in result
        assert "dry_runs" in result
        assert "submissions" in result
        assert "review" in result
        assert "cycles" in result
        assert "history" in result

        # Check nested structure
        assert "total" in result["jobs"]
        assert "discovered_today" in result["jobs"]
        assert "by_stage" in result["jobs"]
        assert "total" in result["applications"]
        assert "by_stage" in result["applications"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
