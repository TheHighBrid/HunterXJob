"""Tests for Follow-up email generation and outbound dispatch."""
from __future__ import annotations

import pytest
from profile_helpers import load_example_profile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.testclient import TestClient

from app.config import Settings, get_settings
from app.db import Base, get_db
from app.follow_up import dispatch_follow_up_email
from app.main import app
from app.models import Application, Job, PipelineEvent, PipelineStage, ReviewTask

KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}


@pytest.fixture
def follow_up_env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    settings = Settings(_env_file=None, api_key=KEY)

    with Session() as session:
        load_example_profile(session, verified=True)
        job = Job(
            id="job_test_123",
            source="greenhouse",
            external_id="gh_123",
            title="Senior Fraud Analyst",
            company="Wealthsimple",
            location="Ottawa, ON",
            url="https://boards.greenhouse.io/wealthsimple/jobs/123",
            stage=PipelineStage.submitted.value,
        )
        session.add(job)
        session.flush()

        app_row = Application(
            id="app_test_123",
            job_id=job.id,
            stage=PipelineStage.submitted.value,
        )
        session.add(app_row)

        task = ReviewTask(
            id="task_follow_up_1",
            application_id=app_row.id,
            job_id=job.id,
            reason_code="follow_up_1_due",
            title="Follow-up #1 Due: Wealthsimple - Senior Fraud Analyst",
            detail="Subject: Following up on application for Senior Fraud Analyst\n\nDear Wealthsimple Hiring Team,\n\nChecking in on my application.",
        )
        session.add(task)
        session.commit()

    def _get_db():
        with Session() as session:
            yield session

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app, client=("127.0.0.1", 50000)), Session
    app.dependency_overrides.clear()


def test_dispatch_follow_up_email_dry_run(follow_up_env):
    """Verify follow-up email dispatch in dry-run mode."""
    _client, Session = follow_up_env
    with Session() as db:
        res = dispatch_follow_up_email(
            db=db,
            task_id="task_follow_up_1",
            recipient_email="talent@wealthsimple.com",
            dry_run=True,
        )
        assert res["status"] == "dry_run_dispatched"
        assert res["recipient"] == "talent@wealthsimple.com"

        task = db.get(ReviewTask, "task_follow_up_1")
        assert task.status == "resolved"

        # Event logged
        event = db.query(PipelineEvent).filter_by(job_id="job_test_123").first()
        assert event is not None
        assert "Follow-up email dispatched" in event.message


def test_dispatch_follow_up_api_route(follow_up_env):
    """Verify POST /api/follow-ups/{task_id}/dispatch endpoint."""
    client, _Session = follow_up_env
    payload = {
        "recipient_email": "recruiting@wealthsimple.com",
        "dry_run": True,
    }
    response = client.post("/api/follow-ups/task_follow_up_1/dispatch", json=payload, headers=HEADERS)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "dry_run_dispatched"
    assert data["recipient"] == "recruiting@wealthsimple.com"


def test_cloud_captcha_solver_initialization():
    """Verify CloudCaptchaSolver configuration and provider mappings."""
    from app.captcha_bridge import CloudCaptchaSolver

    solver_2cap = CloudCaptchaSolver(api_key="key_2cap", provider="2captcha")
    assert solver_2cap.api_key == "key_2cap"
    assert "2captcha.com" in solver_2cap.base_url

    solver_cap = CloudCaptchaSolver(api_key="key_capsolver", provider="capsolver")
    assert solver_cap.api_key == "key_capsolver"
    assert "capsolver.com" in solver_cap.base_url


def test_dispatch_follow_up_fails_closed_on_missing_recipient_or_header_injection(follow_up_env):
    client, Session = follow_up_env

    # Missing recipient_email is refused (never falls back to employer.com)
    r_missing = client.post(
        "/api/follow-ups/task_follow_up_1/dispatch",
        json={"dry_run": True},
        headers=HEADERS,
    )
    assert r_missing.status_code == 400

    # Header injection in recipient_email is refused
    r_crlf = client.post(
        "/api/follow-ups/task_follow_up_1/dispatch",
        json={"recipient_email": "hr@example.com\r\nBcc: attacker@evil.test", "dry_run": True},
        headers=HEADERS,
    )
    assert r_crlf.status_code == 400

    with Session() as db:
        assert db.get(ReviewTask, "task_follow_up_1").status == "open"


def test_dispatch_follow_up_fails_closed_without_smtp_when_not_dry_run(follow_up_env):
    client, Session = follow_up_env
    res = client.post(
        "/api/follow-ups/task_follow_up_1/dispatch",
        json={"recipient_email": "talent@wealthsimple.com", "dry_run": False},
        headers=HEADERS,
    )
    assert res.status_code == 409
    assert "SMTP host is not configured" in res.json()["detail"]
    with Session() as db:
        assert db.get(ReviewTask, "task_follow_up_1").status == "open"


def test_dispatch_follow_up_blocked_by_kill_switch_and_non_followup_task(follow_up_env):
    from app.flags import set_flag

    client, Session = follow_up_env
    with Session() as db:
        db.add(ReviewTask(
            id="task_legal_1",
            application_id="app_test_123",
            job_id="job_test_123",
            reason_code="legal_answer_missing",
            title="Legal check",
            detail="Blocked",
        ))
        set_flag(db, "global_kill_switch", True, "test pause")

    r_ks = client.post(
        "/api/follow-ups/task_follow_up_1/dispatch",
        json={"recipient_email": "talent@wealthsimple.com", "dry_run": True},
        headers=HEADERS,
    )
    assert r_ks.status_code == 409

    with Session() as db:
        set_flag(db, "global_kill_switch", False, "test resume")

    r_wrong = client.post(
        "/api/follow-ups/task_legal_1/dispatch",
        json={"recipient_email": "talent@wealthsimple.com", "dry_run": True},
        headers=HEADERS,
    )
    assert r_wrong.status_code == 409

    # First dry-run succeeds; second replay on resolved task is rejected
    r_ok = client.post(
        "/api/follow-ups/task_follow_up_1/dispatch",
        json={"recipient_email": "talent@wealthsimple.com", "dry_run": True},
        headers=HEADERS,
    )
    assert r_ok.status_code == 200
    r_replay = client.post(
        "/api/follow-ups/task_follow_up_1/dispatch",
        json={"recipient_email": "talent@wealthsimple.com", "dry_run": True},
        headers=HEADERS,
    )
    assert r_replay.status_code == 409


def test_dispatch_follow_up_live_smtp_uses_profile_email_without_hardcoded_pii(follow_up_env, monkeypatch):
    import smtplib

    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=10.0):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self):
            pass

        def login(self, user, password):
            pass

        def send_message(self, msg):
            sent_messages.append(msg)

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    _, Session = follow_up_env
    with Session() as db:
        res = dispatch_follow_up_email(
            db=db,
            task_id="task_follow_up_1",
            smtp_host="smtp.example.com",
            smtp_port=587,
            recipient_email="talent@wealthsimple.com",
            dry_run=False,
        )
        assert res["status"] == "dispatched"
        assert len(sent_messages) == 1
        assert "melato.ca" not in sent_messages[0]["From"]
        assert sent_messages[0]["From"] == "avery.quinn@example.com"
        assert db.get(ReviewTask, "task_follow_up_1").resolved_at is not None


def test_dispatch_follow_up_validates_smtp_port_and_passes_tls_context(follow_up_env, monkeypatch):
    import smtplib
    import ssl

    from app.follow_up import FollowUpDispatchError

    seen_contexts = []

    class TLSFakeSMTP:
        def __init__(self, host, port, timeout=10.0):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context=None):
            seen_contexts.append(context)

        def login(self, user, password):
            pass

        def send_message(self, msg):
            pass

    monkeypatch.setattr(smtplib, "SMTP", TLSFakeSMTP)
    _, Session = follow_up_env
    with Session() as db:
        with pytest.raises(FollowUpDispatchError, match="smtp_port"):
            dispatch_follow_up_email(
                db=db,
                task_id="task_follow_up_1",
                smtp_host="smtp.example.com",
                smtp_port=70000,
                recipient_email="talent@wealthsimple.com",
                dry_run=False,
            )
        res = dispatch_follow_up_email(
            db=db,
            task_id="task_follow_up_1",
            smtp_host="smtp.example.com",
            smtp_port=587,
            recipient_email="talent@wealthsimple.com",
            dry_run=False,
        )
        assert res["status"] == "dispatched"
        assert len(seen_contexts) == 1
        assert isinstance(seen_contexts[0], ssl.SSLContext)
