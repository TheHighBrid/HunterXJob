"""Unit and integration tests for Phase 2 operating continuity wiring."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
from profile_helpers import approve_drafts, load_example_profile
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import discovery, pipeline
from app.config import Settings
from app.cycle import CycleDeps, CycleRunner
from app.db import make_engine
from app.discovery import JobRecord, discover_run
from app.flags import ensure_flags
from app.form_engine import ControlType, FormControl
from app.greenhouse_form import FormFetchError, RealForm
from app.migrations import run_migrations
from app.models import (
    ActionQueue,
    Application,
    CircuitBreaker,
    FailureCluster,
    JobCursor,
)
from app.scheduler import (
    advance_cursor,
    build_daily_digest,
    circuit_state,
    cursor_allows_poll,
    is_circuit_open,
    parse_retry_after,
    record_failure,
    retry_with_backoff,
)
from app.vault_store import upsert_answer

DESCRIPTION = (
    "Investigate fraud alerts, follow AML and compliance controls, document evidence, "
    "support credit-card disputes, and communicate with customers in English and French. "
    "The analyst works with banking operations and payment-risk teams across Canada."
)


def _session_factory(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'continuity.db'}")
    run_migrations(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        ensure_flags(db)
        for key, value in {"first_name": "Test", "last_name": "Candidate", "email": "candidate@example.test"}.items():
            upsert_answer(db, key=key, value=value)
        load_example_profile(db)
    return Session


def _record(external_id: str, *, source: str = "greenhouse", board: str = "maplebank", title: str = "Bilingual Fraud Analyst") -> JobRecord:
    return JobRecord(
        source=source,
        external_id=external_id,
        title=title,
        company=board,
        location="Ottawa, Ontario, Canada",
        remote=False,
        url=f"https://job-boards.greenhouse.io/{board}/jobs/{external_id}",
        description=DESCRIPTION,
        board=board,
    )


def _http_error(status_code: int, *, retry_after: str | None = None) -> httpx.HTTPStatusError:
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    request = httpx.Request("GET", "https://example.test/jobs")
    response = httpx.Response(status_code, headers=headers, request=request)
    return httpx.HTTPStatusError(f"HTTP {status_code}", request=request, response=response)


# ------------------------------------------------------------------ retries & Retry-After


def test_parse_retry_after_handles_seconds_dates_and_clamping():
    now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=UTC)
    assert parse_retry_after(None, now=now) is None
    assert parse_retry_after("", now=now) is None
    assert parse_retry_after("not-a-date", now=now) is None
    assert parse_retry_after("4.5", now=now, max_delay=10.0) == 4.5
    assert parse_retry_after("999", now=now, max_delay=15.0) == 15.0
    assert parse_retry_after("-3", now=now) == 0.0

    future = format_datetime(now + timedelta(seconds=12), usegmt=True)
    assert parse_retry_after(future, now=now, max_delay=30.0) == pytest.approx(12.0, abs=1.0)

    past = format_datetime(now - timedelta(seconds=20), usegmt=True)
    assert parse_retry_after(past, now=now) == 0.0


def test_retry_with_backoff_respects_retry_after_and_exponential_jitter():
    sleeps: list[float] = []
    attempts = {"count": 0}

    def flaky_with_retry_after():
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise _http_error(429, retry_after="3.5")
        if attempts["count"] == 2:
            raise _http_error(503)
        return "ok"

    result = retry_with_backoff(
        flaky_with_retry_after,
        max_retries=2,
        base_delay=0.5,
        max_delay=10.0,
        sleep_fn=sleeps.append,
        jitter_fn=lambda d: d * 0.1,
    )
    assert result == "ok"
    assert attempts["count"] == 3
    # Attempt 0 used Retry-After=3.5; attempt 1 used 0.5 * 2**1 = 1.0 + 0.1 jitter = 1.1
    assert sleeps[0] == 3.5
    assert sleeps[1] == pytest.approx(1.1)


def test_retry_with_backoff_does_not_retry_non_transient_errors():
    sleeps: list[float] = []
    calls = {"count": 0}

    def permanent_404():
        calls["count"] += 1
        raise _http_error(404)

    with pytest.raises(httpx.HTTPStatusError):
        retry_with_backoff(permanent_404, max_retries=3, sleep_fn=sleeps.append)
    assert calls["count"] == 1
    assert sleeps == []


# ------------------------------------------------------------------ discovery wiring


def test_discover_run_retries_transient_errors_and_persists_cursor(tmp_path, monkeypatch):
    Session = _session_factory(tmp_path)
    attempts = {"gh": 0}

    def gh_fetch(board):
        attempts["gh"] += 1
        if attempts["gh"] == 1:
            raise httpx.TimeoutException("slow board")
        return [_record("101", board=board)]

    monkeypatch.setattr(discovery, "_FETCHERS", {"greenhouse": gh_fetch})
    settings = Settings(_env_file=None, greenhouse_board_tokens="maplebank")
    t0 = datetime(2026, 11, 28, 12, 0, 0, tzinfo=UTC)
    sleeps: list[float] = []

    with Session() as db:
        run1 = discover_run(settings, db=db, now=t0, max_retries=2, base_delay=0.2, sleep_fn=sleeps.append)
        assert len(run1.records) == 1
        assert run1.errors == []
        assert run1.complete_boards == [("greenhouse", "maplebank")]
        assert attempts["gh"] == 2
        assert len(sleeps) == 1

        # Immediate re-poll within pace_min_seconds (30s) is paced/skipped without calling fetcher.
        run2 = discover_run(settings, db=db, now=t0 + timedelta(seconds=10), sleep_fn=sleeps.append)
        assert run2.records == []
        assert run2.complete_boards == []
        assert run2.skipped_boards == [("greenhouse", "maplebank", "paced")]
        assert attempts["gh"] == 2

    # Simulated process restart (fresh Session on same SQLite DB) resumes after pace interval.
    with Session() as db2:
        assert cursor_allows_poll(db2, "greenhouse:maplebank", now=t0 + timedelta(seconds=31)) is True
        run3 = discover_run(settings, db=db2, now=t0 + timedelta(seconds=31), sleep_fn=sleeps.append)
        assert len(run3.records) == 1
        assert attempts["gh"] == 3
        cursor = db2.execute(select(JobCursor).where(JobCursor.source_name == "greenhouse:maplebank")).scalar_one()
        assert cursor.cursor_token == run3.records[0].external_id
        assert cursor.consecutive_failures == 0
        # Failure preserves the last good cursor token while incrementing consecutive_failures.
        advance_cursor(db2, "greenhouse:maplebank", success=False, now=t0 + timedelta(seconds=60))
        db2.refresh(cursor)
        assert cursor.cursor_token == run3.records[0].external_id
        assert cursor.consecutive_failures == 1


def test_discover_run_circuit_breaker_isolates_failing_adapter_and_recovers(tmp_path, monkeypatch):
    Session = _session_factory(tmp_path)

    def broken_gh(board):
        raise _http_error(503, retry_after="0")

    def healthy_lever(board):
        return [_record("lv-1", source="lever", board=board)]

    monkeypatch.setattr(discovery, "_FETCHERS", {"greenhouse": broken_gh, "lever": healthy_lever})
    settings = Settings(
        _env_file=None,
        greenhouse_board_tokens="b1,b2,b3,b4,b5,b6",
        lever_companies="northwind",
    )
    t0 = datetime(2026, 11, 28, 12, 0, 0, tzinfo=UTC)

    with Session() as db:
        run = discover_run(settings, db=db, now=t0, max_retries=1, base_delay=0.0, sleep_fn=lambda _: None)
        # First 5 boards trip greenhouse circuit; b6 is skipped with circuit_open; lever keeps working!
        assert len(run.errors) == 5
        assert ("greenhouse", "b6", "circuit_open") in run.skipped_boards
        assert [r.external_id for r in run.records] == ["lv-1"]
        assert ("lever", "northwind") in run.complete_boards
        assert is_circuit_open(db, "greenhouse", now=t0) is True
        assert is_circuit_open(db, "lever", now=t0) is False

        cluster = db.execute(select(FailureCluster).where(FailureCluster.portal == "greenhouse")).scalar_one()
        assert cluster.attempt_count == 5
        assert cluster.error_code == "http_503"
        assert cluster.retryable is True

        # After cooldown (300s), circuit moves to half_open and recovers on a single success.
        t_after = t0 + timedelta(seconds=301)
        assert circuit_state(db, "greenhouse", now=t_after) == "half_open"
        monkeypatch.setattr(
            discovery,
            "_FETCHERS",
            {"greenhouse": lambda board: [_record(f"ok-{board}", board=board)], "lever": healthy_lever},
        )
        # Ensure b1-b6 cursors are past pace window (t_after > t0 + 30s)
        run_recover = discover_run(settings, db=db, now=t_after, sleep_fn=lambda _: None)
        assert circuit_state(db, "greenhouse", now=t_after) == "closed"
        assert len([r for r in run_recover.records if r.source == "greenhouse"]) == 6


# ------------------------------------------------------------------ CycleRunner wiring


class _MixedFormProvider:
    def __init__(self, behaviors):
        self.behaviors = behaviors
        self.calls = []

    def fetch(self, job):
        self.calls.append((job.platform, job.id))
        behavior = self.behaviors[job.external_id]
        if isinstance(behavior, Exception):
            raise behavior
        return behavior


def test_cycle_runner_circuit_isolation_action_queue_and_daily_digest(tmp_path, monkeypatch):
    Session = _session_factory(tmp_path)
    monkeypatch.setattr(pipeline, "LocalAI", type("FakeAI", (), {"health": lambda self: {"ok": False}, "evaluate_job": lambda self, r, j: {"score": 90}}))

    # Pre-seed an open circuit breaker for lever to prove dry-run defers lever while greenhouse proceeds.
    with Session() as db:
        for _ in range(5):
            record_failure(db, "lever", "timeout", "dry_run", normalized_error="Bearer secret_token_12345 timed out")
        assert is_circuit_open(db, "lever") is True

    gh_captcha = _record("gh-captcha", source="greenhouse", board="acme", title="Bilingual Fraud Analyst")
    gh_ok = _record("gh-ok", source="greenhouse", board="beta", title="Bilingual Compliance Analyst")
    lv_blocked = _record("lv-1", source="lever", board="globex", title="AML Fraud Investigator")
    lv_blocked.url = "https://jobs.lever.co/globex/lv-1"

    def custom_discover(settings, errors):
        return [gh_captcha, gh_ok, lv_blocked]

    provider = _MixedFormProvider({
        "gh-captcha": RealForm(
            platform="greenhouse",
            source="greenhouse_api",
            url=gh_captcha.url,
            title=gh_captcha.title,
            controls=[FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, vault_keys=["first_name"])],
            handoff="anti_bot_challenge",
        ),
        "gh-ok": RealForm(
            platform="greenhouse",
            source="greenhouse_api",
            url=gh_ok.url,
            title=gh_ok.title,
            controls=[FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, vault_keys=["first_name"])],
        ),
        "lv-1": FormFetchError("form_fetch_failed", "should never be called when circuit open"),
    })

    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "continuity.db"),
        backup_dir=str(tmp_path / "backups"),
        materials_dir=str(tmp_path / "materials"),
        target_locations="Ottawa,Canada",
        target_keywords="fraud,compliance,aml,bilingual",
        greenhouse_board_tokens="acme,beta",
        lever_companies="globex",
        automation_enabled=True,
        cycle_max_prepare=10,
        cycle_max_dry_runs=10,
        quiet_hours_start="00:00",
        quiet_hours_end="00:00",
        api_key="super_secret_api_key_value_9999",
    )
    runner = CycleRunner(
        settings,
        Session,
        tmp_path / "run" / "cycle.lock",
        CycleDeps(discover=custom_discover, resume_loader=lambda: "Bilingual fraud and AML analyst.", form_provider=provider),
    )

    first = runner.run_once("scheduled")
    assert first["status"] == "completed", first

    with Session() as db:
        for app in db.execute(select(Application)).scalars().all():
            approve_drafts(db, app.id)

    second = runner.run_once("scheduled")
    assert second["status"] == "completed", second
    by_status = {r["status"]: r for r in second["steps"]["dry_run"]["results"]}
    assert by_status["deferred"]["reason"] == "circuit_open:lever"
    assert by_status["needs_review"]["reason"] == "anti_bot_challenge"
    assert by_status["dry_run_complete"]["reason"] is None
    assert all(platform != "lever" for platform, _ in provider.calls)

    with Session() as db:
        action = db.execute(select(ActionQueue)).scalar_one()
        assert action.action_type == "challenge"
        assert action.portal == "greenhouse"
        assert action.status == "pending"

        digest = runner.daily_digest(db)
        assert digest["window_hours"] == 24
        assert digest["cycles"]["completed"] == 2
        assert digest["jobs_discovered_24h"] == 3
        assert len(digest["pending_actions"]) == 1
        assert len(digest["open_circuits"]) == 1
        assert digest["open_circuits"][0]["adapter_name"] == "lever"
        assert "secret_token_12345" not in str(digest)
        assert "super_secret_api_key_value_9999" not in str(digest)


def test_cycle_runner_dry_run_records_transient_form_fetch_failure_cluster(tmp_path, monkeypatch):
    Session = _session_factory(tmp_path)
    monkeypatch.setattr(pipeline, "LocalAI", type("FakeAI", (), {"health": lambda self: {"ok": False}, "evaluate_job": lambda self, r, j: {"score": 90}}))

    rec = _record("gh-503", source="greenhouse", board="acme", title="Bilingual Fraud Analyst")
    provider = _MixedFormProvider({"gh-503": FormFetchError("form_fetch_failed", "Greenhouse returned HTTP 503")})
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "continuity.db"),
        backup_dir=str(tmp_path / "backups"),
        materials_dir=str(tmp_path / "materials"),
        target_locations="Ottawa,Canada",
        target_keywords="fraud,bilingual",
        greenhouse_board_tokens="acme",
        automation_enabled=True,
        quiet_hours_start="00:00",
        quiet_hours_end="00:00",
    )
    runner = CycleRunner(
        settings,
        Session,
        tmp_path / "run" / "cycle.lock",
        CycleDeps(discover=lambda s, e: [rec], resume_loader=lambda: "Bilingual fraud analyst.", form_provider=provider),
    )
    runner.run_once("manual")
    with Session() as db:
        app = db.execute(select(Application)).scalar_one()
        approve_drafts(db, app.id)

    res = runner.run_once("manual")
    assert res["steps"]["dry_run"]["results"][0]["status"] == "needs_review"
    with Session() as db:
        cluster = db.execute(
            select(FailureCluster).where(FailureCluster.portal == "greenhouse", FailureCluster.stage == "dry_run")
        ).scalar_one()
        assert cluster.error_code == "form_fetch_failed"
        assert cluster.retryable is True
        cb = db.execute(select(CircuitBreaker).where(CircuitBreaker.adapter_name == "greenhouse")).scalar_one()
        assert cb.failure_count == 1
        digest = build_daily_digest(db, settings)
        assert digest["top_failure_clusters"][0]["error_code"] == "form_fetch_failed"


def test_cycle_runner_uses_discover_run_when_default_discover_configured(tmp_path, monkeypatch):
    Session = _session_factory(tmp_path)
    monkeypatch.setattr(pipeline, "LocalAI", type("FakeAI", (), {"health": lambda self: {"ok": False}, "evaluate_job": lambda self, r, j: {"score": 90}}))
    monkeypatch.setattr(
        discovery,
        "_FETCHERS",
        {"greenhouse": lambda board: [_record("101", board=board)]},
    )
    settings = Settings(
        _env_file=None,
        database_path=str(tmp_path / "continuity.db"),
        backup_dir=str(tmp_path / "backups"),
        materials_dir=str(tmp_path / "materials"),
        target_locations="Ottawa,Canada",
        target_keywords="fraud,bilingual",
        greenhouse_board_tokens="maplebank",
        quiet_hours_start="00:00",
        quiet_hours_end="00:00",
    )
    runner = CycleRunner(
        settings,
        Session,
        tmp_path / "run" / "cycle.lock",
        CycleDeps(resume_loader=lambda: "Bilingual fraud analyst."),
    )
    first = runner.run_once("scheduled")
    assert first["status"] == "completed"
    assert first["steps"]["discover"]["discovered"] == 1

    # Immediate second cycle is paced by JobCursor and reports skipped board cleanly.
    second = runner.run_once("scheduled")
    assert second["status"] == "completed"
    assert second["steps"]["discover"]["discovered"] == 0
    assert second["steps"]["discover"]["skipped"] == [{"source": "greenhouse", "board": "maplebank", "reason": "paced"}]
    assert second["steps"]["discover"]["missing_from_feed"] == 0
