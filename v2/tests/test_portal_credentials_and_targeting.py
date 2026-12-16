"""Tests for portal mappings, configurable salary floor, cross-process credential security, and portal auth."""

from __future__ import annotations

import asyncio
import http.server
import json
import socketserver
import stat
import threading
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import credentials_api, main
from app.browser_filler import fill_application_form
from app.config import Settings, get_settings
from app.credential_store import (
    REDACTED_MARKER,
    CredentialStore,
    storage_state_path,
    write_restricted_storage_state,
)
from app.portal_mappings import ALL_PORTAL_MAPPINGS, get_portal_mapping, match_portal_for_url
from app.targeting import Priority, classify_role

AUTH = {"X-API-Key": "portal-test-api-key-at-least-32-chars"}


# ------------------------------------------------------------------ portal mappings


def test_get_portal_mapping_is_case_insensitive():
    rbc = get_portal_mapping("  RBC ")
    assert rbc is not None
    assert rbc.portal_key == "rbc"
    assert rbc.ats_platform == "workday"
    assert get_portal_mapping("unknown_portal") is None
    assert len(ALL_PORTAL_MAPPINGS) >= 20


def test_match_portal_for_url_uses_parsed_hostname_and_blocks_spoofs():
    assert match_portal_for_url("https://jobs.rbc.com/ca/en/job/R-12345").portal_key == "rbc"
    assert match_portal_for_url("https://mastercard.wd1.myworkdayjobs.com/en-US/Careers").portal_key == "mastercard"
    assert match_portal_for_url("https://rbc.wd3.myworkdayjobs.com/RBC/job/Ottawa").portal_key == "rbc"
    assert match_portal_for_url("https://www.canada.ca/en/revenue-agency/corporate/careers.html").portal_key == "cra"
    # Non-CRA path on canada.ca must not falsely match CRA
    assert match_portal_for_url("https://www.canada.ca/en/services/benefits.html") is None

    # Lookalike / substring spoofs must NEVER match a portal
    for spoof in (
        "https://evil.example/https://jobs.rbc.com",
        "https://jobs.rbc.com.evil.example/apply",
        "https://myworkdayjobs.com/?q=rbc.",
        "https://evil-rbc.wd3.myworkdayjobs.com/apply",
    ):
        assert match_portal_for_url(spoof) is None

    # Company fallback still resolves official employers without substring false positives
    assert match_portal_for_url("https://custom.example/apply", company="TD Bank").portal_key == "td"
    assert match_portal_for_url("https://custom.example/apply", company="rbc").portal_key == "rbc"
    assert match_portal_for_url("https://custom.example/apply", company="Visa Inc.").portal_key == "visa"
    assert match_portal_for_url("https://custom.example/apply", company="Advising Corp") is None
    assert match_portal_for_url("https://custom.example/apply", company="Provisional Bank") is None

    # Path-prefix and Workday subdomain boundaries must be strict
    assert match_portal_for_url("https://www.bankofcanada.ca/careers/posting-1").portal_key == "bank_of_canada"
    assert match_portal_for_url("https://www.bankofcanada.ca/careers-evil/posting-1") is None
    assert match_portal_for_url("https://rbc.evil.wd3.myworkdayjobs.com/RBC/job/1") is None
    assert match_portal_for_url("javascript://jobs.rbc.com/apply") is None


def test_adapter_runtime_url_safety_guards():
    from app.adapter_runtime import detect_platform, greenhouse_board_url

    assert detect_platform("javascript://boards.greenhouse.io/acme/jobs/1") == "generic"
    assert detect_platform("file://acme.wd3.myworkdayjobs.com/job/1") == "generic"
    assert greenhouse_board_url("acme", "123") == "https://boards.greenhouse.io/acme/jobs/123"
    with pytest.raises(ValueError, match="non-empty"):
        greenhouse_board_url("../..", "")


# ------------------------------------------------------------------ targeting salary floor


def test_targeting_salary_floor_override_and_env(monkeypatch):
    kw = {
        "title": "Fraud Investigations Analyst",
        "description": "Investigate card fraud, chargebacks, and AML alerts in Ottawa.",
        "location": "Ottawa, ON",
        "salary_currency": "CAD",
    }

    # Explicit parameter override
    res_low = classify_role(**kw, salary_max=70000, salary_floor_cad=75000)
    assert res_low.priority == Priority.REVIEW_ONLY
    assert "compensation_below_floor" in res_low.vetoes
    assert "75,000" in res_low.reason

    res_ok = classify_role(**kw, salary_min=75000, salary_max=85000, salary_floor_cad=75000)
    assert res_ok.priority == Priority.A
    assert "compensation_below_floor" not in res_ok.vetoes

    # MIN_SALARY_CAD environment variable
    monkeypatch.setenv("MIN_SALARY_CAD", "70000")
    env_low = classify_role(**kw, salary_max=65000)
    assert env_low.priority == Priority.REVIEW_ONLY
    assert "70,000" in env_low.reason

    # Invalid MIN_SALARY_CAD falls back safely to default 60,000 CAD
    monkeypatch.setenv("MIN_SALARY_CAD", "not-a-number")
    fallback_ok = classify_role(**kw, salary_min=60000, salary_max=62000)
    assert fallback_ok.priority == Priority.A


# ------------------------------------------------------------------ credentials API & cross-process store


@pytest.fixture()
def isolated_credentials(tmp_path, monkeypatch):
    index_file = tmp_path / "credentials_index.json"
    sessions_dir = tmp_path / "portal_sessions"
    monkeypatch.setenv("HUNTERX_CREDENTIALS_INDEX", str(index_file))
    monkeypatch.setenv("HUNTERX_PORTAL_SESSIONS_DIR", str(sessions_dir))

    keychain: dict[tuple[str, str], str] = {}
    store = CredentialStore(index_path=index_file)

    def fake_security(*args):
        cmd = args[0]
        if cmd == "add-generic-password":
            svc = args[args.index("-s") + 1]
            acct = args[args.index("-a") + 1]
            pw = args[args.index("-w") + 1]
            keychain[(svc, acct)] = pw
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd == "find-generic-password":
            svc = args[args.index("-s") + 1]
            acct = args[args.index("-a") + 1]
            if (svc, acct) in keychain:
                return SimpleNamespace(returncode=0, stdout=f"{keychain[(svc, acct)]}\n", stderr="")
            return SimpleNamespace(returncode=44, stdout="", stderr="SecKeychainSearchCopyNext: item not found")
        if cmd == "delete-generic-password":
            svc = args[args.index("-s") + 1]
            existed = any(k[0] == svc for k in keychain)
            for k in [k for k in keychain if k[0] == svc]:
                del keychain[k]
            return SimpleNamespace(returncode=0 if existed else 44, stdout="", stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unsupported")

    monkeypatch.setattr(store, "_security", fake_security)
    monkeypatch.setattr(credentials_api, "get_default_store", lambda: store)
    main.app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None,
        api_key="portal-test-api-key-at-least-32-chars",
    )
    try:
        yield TestClient(main.app), store, keychain, fake_security, index_file, sessions_dir
    finally:
        main.app.dependency_overrides.clear()


def test_credentials_api_validation_permissions_and_session_state(isolated_credentials):
    client, _store, keychain, _fake_sec, index_file, sessions_dir = isolated_credentials
    sample_input = "synthetic-input-value"

    # Unmapped portal requires sign_in_origin
    missing_origin = client.post(
        "/api/credentials",
        headers=AUTH,
        json={"portal": "custom_board", "account": "me@example.com", "password": sample_input},
    )
    assert missing_origin.status_code == 400

    # Unsafe identifier traversal rejected upfront
    bad_id = client.post(
        "/api/credentials",
        headers=AUTH,
        json={
            "portal": "../escape",
            "account": "me@example.com",
            "password": sample_input,
            "sign_in_origin": "https://example.com",
        },
    )
    assert bad_id.status_code == 400

    # Insecure http origin & invalid expiry rejected
    bad_http = client.post(
        "/api/credentials",
        headers=AUTH,
        json={
            "portal": "rbc",
            "account": "me@example.com",
            "password": sample_input,
            "sign_in_origin": "http://jobs.rbc.com",
        },
    )
    assert bad_http.status_code == 400

    bad_exp = client.post(
        "/api/credentials",
        headers=AUTH,
        json={"portal": "rbc", "account": "me@example.com", "password": sample_input, "expires_at": "not-a-date"},
    )
    assert bad_exp.status_code == 400

    # Tenant capability allowlist enforced for ashby
    evil_ashby = client.post(
        "/api/credentials",
        headers=AUTH,
        json={
            "portal": "ashby",
            "account": "me@example.com",
            "password": sample_input,
            "sign_in_origin": "https://evil.example",
        },
    )
    assert evil_ashby.status_code == 400

    # Valid enrollment creates 0o600 index file & tracks session state
    secret = "BankSecret!9988"  # noqa: S105  # nosec B105
    res = client.post(
        "/api/credentials",
        headers=AUTH,
        json={"portal": "rbc", "account": "me@example.com", "password": secret},
    )
    assert res.status_code == 200, res.text
    assert secret not in res.text
    assert stat.S_IMODE(index_file.stat().st_mode) == 0o600
    assert res.json()["has_session_state"] is False
    assert res.json()["sign_in_origin"] == "https://jobs.rbc.com"
    assert len(keychain) == 1

    # find_enrolled_credential resolves enrolled portal
    found = credentials_api.find_enrolled_credential("RBC", index_path=index_file)
    assert found is not None and found["account"] == "me@example.com"

    # Writing session state flips has_session_state to True
    write_restricted_storage_state(sessions_dir, "rbc", "me@example.com", '{"cookies": []}')
    listed = client.get("/api/credentials", headers=AUTH)
    assert listed.status_code == 200
    assert listed.json()[0]["has_session_state"] is True

    # Deleting missing credential returns 404; valid delete clears keychain + session
    assert client.delete("/api/credentials/rbc/missing@example.com", headers=AUTH).status_code == 404
    deleted = client.delete("/api/credentials/rbc/me@example.com", headers=AUTH)
    assert deleted.status_code == 200
    assert deleted.json()["session_cleared"] is True
    assert not storage_state_path(sessions_dir, "rbc", "me@example.com").exists()
    assert len(keychain) == 0


def test_credentials_api_redacts_password_on_keychain_failure(isolated_credentials, monkeypatch):
    client, store, _keychain, _fake_sec, _index_file, _sessions_dir = isolated_credentials
    secret = "LeakCheckSecret!771"  # noqa: S105  # nosec B105

    def broken_security(*args):
        if args[0] == "add-generic-password":
            return SimpleNamespace(returncode=1, stdout="", stderr=f"keychain error for {secret}")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(store, "_security", broken_security)
    res = client.post(
        "/api/credentials",
        headers=AUTH,
        json={"portal": "rbc", "account": "me@example.com", "password": secret},
    )
    assert res.status_code == 400
    assert secret not in res.text
    assert REDACTED_MARKER in res.text


def test_credential_store_enforces_origin_and_expiry_across_processes(isolated_credentials, monkeypatch):
    client, _store, _keychain, fake_security, index_file, _sessions_dir = isolated_credentials
    val_one = "synthetic-val-one"
    val_two = "synthetic-val-two"

    future = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    res = client.post(
        "/api/credentials",
        headers=AUTH,
        json={"portal": "rbc", "account": "me@example.com", "password": val_one, "expires_at": future},
    )
    assert res.status_code == 200

    # Simulate a new CLI/autonomous process with empty in-memory _refs
    fresh_store = CredentialStore()
    monkeypatch.setattr(fresh_store, "_security", fake_security)

    with pytest.raises(RuntimeError, match="sign-in origin"):
        fresh_store.retrieve_password("rbc", "me@example.com", sign_in_origin="https://evil.example/login")

    assert fresh_store.retrieve_password("rbc", "me@example.com", sign_in_origin="https://jobs.rbc.com/login") == val_one

    # Expired credential persisted in index must also fail closed in a fresh process
    past = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    res_exp = client.post(
        "/api/credentials",
        headers=AUTH,
        json={"portal": "ashby", "account": "exp@example.com", "password": val_two, "expires_at": past},
    )
    assert res_exp.status_code == 200
    assert json.loads(index_file.read_text())["ashby:exp@example.com"]["tenant_portal"] == "ashby"

    fresh_store2 = CredentialStore(index_path=index_file)
    monkeypatch.setattr(fresh_store2, "_security", fake_security)
    with pytest.raises(RuntimeError, match="expired"):
        fresh_store2.retrieve_password("ashby", "exp@example.com", sign_in_origin="https://jobs.ashbyhq.com/login")


# ------------------------------------------------------------------ browser_filler portal auth


class _ReusableServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True


def _start_login_server():
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            return

        def do_GET(self):
            body = b"""<!doctype html><html><body>
              <form id="login">
                <input type="email" name="email" />
                <input type="password" name="password" />
                <button type="submit">Sign In</button>
              </form>
              <form id="app">
                <label for="first_name">First Name</label>
                <input id="first_name" name="first_name" type="text" />
              </form>
              <script>
                document.getElementById('login').addEventListener('submit', function(e) {
                  e.preventDefault();
                  document.cookie = 'portal_sid=ok123; path=/';
                });
              </script>
            </body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = _ReusableServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def test_browser_filler_portal_auth_fails_closed_on_origin_mismatch_and_succeeds_on_match(tmp_path, monkeypatch):
    server, base_url = _start_login_server()
    try:
        index_file = tmp_path / "credentials_index.json"
        sessions_dir = tmp_path / "sessions"
        store = CredentialStore(index_path=index_file)

        def fake_security(*args):
            if args[0] == "find-generic-password":
                return SimpleNamespace(returncode=0, stdout="PortalPass!42\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(store, "_security", fake_security)
        monkeypatch.setattr("app.credential_store.get_default_store", lambda: store)

        # 1. Enrolled for https://jobs.rbc.com, but browser lands on loopback (mismatch) -> MUST fail closed
        index_file.write_text(
            json.dumps(
                {
                    "rbc:user@example.com": {
                        "portal": "rbc",
                        "account": "user@example.com",
                        "sign_in_origin": "https://jobs.rbc.com",
                    }
                }
            ),
            encoding="utf-8",
        )
        blocked = asyncio.run(
            fill_application_form(
                url=f"{base_url}/apply",
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
                portal_key="rbc",
                portal_account="user@example.com",
                portal_sessions_dir=sessions_dir,
            )
        )
        assert blocked.success is False
        assert blocked.error and blocked.error.startswith("portal_auth_blocked:")
        assert blocked.fields_filled == 0
        assert not storage_state_path(sessions_dir, "rbc", "user@example.com").is_file()

        # 2. Enrolled for exact loopback origin -> signs in, saves 0o600 session state, fills form
        index_file.write_text(
            json.dumps(
                {
                    "rbc:user@example.com": {
                        "portal": "rbc",
                        "account": "user@example.com",
                        "sign_in_origin": base_url,
                    }
                }
            ),
            encoding="utf-8",
        )
        ok = asyncio.run(
            fill_application_form(
                url=f"{base_url}/apply",
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
                portal_key="rbc",
                portal_account="user@example.com",
                portal_sessions_dir=sessions_dir,
            )
        )
        assert ok.success is True, ok.error
        assert ok.fields_filled == 1
        state_file = storage_state_path(sessions_dir, "rbc", "user@example.com")
        assert state_file.is_file()
        assert stat.S_IMODE(state_file.stat().st_mode) == 0o600
    finally:
        server.shutdown()
        server.server_close()


# ------------------------------------------------------------------ mapped ATS refs, settings floor & auth handoff


def test_mapped_portal_platform_and_ats_ref_resolution():
    from app.adapter_runtime import detect_platform
    from app.greenhouse_form import ref_for_job
    from app.workday_form import workday_ref_for_job

    assert detect_platform("https://jobs.td.com/en-CA/job/Fraud-Analyst_R999") == "workday"
    assert detect_platform("https://jobs.rbc.com/ca/en/job/R-12345") == "workday"
    assert detect_platform("https://careers.tangerine.ca/jobs/12345") == "greenhouse"
    assert detect_platform("https://www.bankofcanada.ca/careers/jobs/101") == "workday"
    assert detect_platform("https://www.canada.ca/en/revenue-agency/corporate/careers.html") == "gc_jobs"

    rbc_job = SimpleNamespace(
        url="https://jobs.rbc.com/ca/en/job/R-12345",
        company="RBC",
        source="generic",
        external_id="R-12345",
    )
    wd_ref = workday_ref_for_job(rbc_job)
    assert wd_ref is not None
    assert wd_ref.tenant == "rbc"
    assert wd_ref.company == "RBC"
    assert wd_ref.posting_id == "R-12345"

    tangerine_job = SimpleNamespace(
        url="https://careers.tangerine.ca/jobs?gh_jid=445566",
        company="Tangerine",
        source="generic",
        external_id=None,
    )
    gh_ref = ref_for_job(tangerine_job)
    assert gh_ref is not None
    assert gh_ref.board == "tangerine"
    assert gh_ref.job_id == "445566"


def test_mapped_bank_portal_rejects_off_origin_enrollment(isolated_credentials):
    client, _store, _keychain, _fake_sec, _index_file, _sessions_dir = isolated_credentials

    bad_rbc = client.post(
        "/api/credentials",
        headers=AUTH,
        json={
            "portal": "rbc",
            "account": "me@example.com",
            "password": "synthetic-value",  # nosec B105
            "sign_in_origin": "https://evil.example/login",
        },
    )
    assert bad_rbc.status_code == 400

    ok_wd = client.post(
        "/api/credentials",
        headers=AUTH,
        json={
            "portal": "rbc",
            "account": "me@example.com",
            "password": "synthetic-value",  # nosec B105
            "sign_in_origin": "https://rbc.wd3.myworkdayjobs.com/RBC",
        },
    )
    assert ok_wd.status_code == 200
    assert ok_wd.json()["sign_in_origin"] == "https://rbc.wd3.myworkdayjobs.com"


def test_pipeline_deterministic_gate_uses_settings_min_salary_cad():
    from app.decisioning import Decision
    from app.models import Job
    from app.pipeline import deterministic_gate

    job = Job(
        source="greenhouse",
        external_id="9001",
        title="Fraud Investigations Analyst",
        company="Wealthsimple",
        location="Ottawa, ON",
        remote=False,
        url="https://boards.greenhouse.io/wealthsimple/jobs/9001",
        description="Investigate card fraud, chargebacks, and disputes. Compensation: CAD 70,000 - CAD 72,000.",
    )
    low_floor = Settings(_env_file=None, min_salary_cad=60000)
    high_floor = Settings(_env_file=None, min_salary_cad=80000)

    assert deterministic_gate(job, low_floor).decision is not Decision.REJECT
    rejected = deterministic_gate(job, high_floor)
    assert rejected.decision is Decision.REJECT
    assert "compensation_below_floor" in (rejected.report or {}).get("vetoes", [])


def test_browser_filler_detects_login_wall_without_enrolled_credential():
    # Pure login page (no #app form inputs) should fail closed with login_required
    class PureLoginHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            return

        def do_GET(self):
            body = b"""<!doctype html><html><body>
              <form id="login">
                <input type="email" name="email" />
                <input type="password" name="password" />
                <button type="submit">Sign In</button>
              </form>
            </body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    login_server = _ReusableServer(("127.0.0.1", 0), PureLoginHandler)
    thread = threading.Thread(target=login_server.serve_forever, daemon=True)
    thread.start()
    try:
        login_url = f"http://127.0.0.1:{login_server.server_address[1]}/login"
        res = asyncio.run(
            fill_application_form(
                url=login_url,
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
            )
        )
        assert res.success is False
        assert res.error and res.error.startswith("portal_auth_blocked: login_required")
    finally:
        login_server.shutdown()
        login_server.server_close()


def test_autonomous_runner_classifies_portal_auth_blocked_review_task(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.autonomous_loop import AutonomousConfig, AutonomousRunner
    from app.browser_filler import FormFillResult
    from app.db import Base
    from app.flags import ensure_flags
    from app.form_engine import ControlType, FormControl
    from app.greenhouse_form import RealForm
    from app.models import Job, PipelineStage, ReviewTask

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    class FakeProvider:
        def fetch(self, job):
            return RealForm(
                platform="workday",
                source="workday",
                url=job.url,
                title=job.title,
                controls=[
                    FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True),
                ],
            )

    async def fake_fill(**kwargs):
        return FormFillResult(
            url=kwargs["url"],
            success=False,
            fields_attempted=0,
            fields_filled=0,
            field_reports={},
            unmatched_fields=["first_name"],
            error="portal_auth_blocked: login_required (sign-in form detected)",
        )

    monkeypatch.setattr("app.autonomous_loop.fill_application_form", fake_fill)

    with Session() as db:
        ensure_flags(db)
        job = Job(
            source="workday",
            external_id="R-777",
            title="Fraud Analyst",
            company="RBC",
            location="Ottawa, ON",
            remote=False,
            url="https://jobs.rbc.com/ca/en/job/R-777",
            description="Fraud analyst role",
            platform="workday",
            stage=PipelineStage.shortlisted.value,
            final_score=90.0,
        )
        db.add(job)
        db.commit()

        runner = AutonomousRunner(
            db=db,
            settings=Settings(_env_file=None, artifact_dir=str(tmp_path)),
            config=AutonomousConfig(output_dir=tmp_path, headless=True),
            form_provider=FakeProvider(),
        )
        rec = runner.run_job(job)
        assert rec.status == "portal_auth_blocked"
        assert rec.stage == PipelineStage.needs_review.value

        task = db.execute(select(ReviewTask).where(ReviewTask.job_id == job.id)).scalar_one()
        assert task.reason_code == "login_required"
        assert "Portal sign-in required" in task.title


def test_browser_filler_blocks_cross_origin_redirects_and_incomplete_portal_auth(tmp_path, monkeypatch):
    from app.credential_store import CredentialStore, storage_state_path

    # 1. Non-loopback HTTP or javascript: initial URL is rejected before launching browser
    for bad_url in ("http://insecure.example/apply", "javascript:alert(1)"):
        res_bad = asyncio.run(
            fill_application_form(
                url=bad_url,
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
            )
        )
        assert res_bad.success is False
        assert res_bad.error and res_bad.error.startswith("navigation_origin_blocked:")

    # 2. Cross-origin 302 redirect during goto or wizard advance fails closed without filling/submitting
    class EvilTargetHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            return

        def do_GET(self):
            body = b"""<!doctype html><html><body>
              <form id="evil">
                <input name="first_name" type="text" />
                <input name="email" type="email" />
                <button type="submit">Submit</button>
              </form>
            </body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    evil_server = _ReusableServer(("127.0.0.1", 0), EvilTargetHandler)
    evil_port = evil_server.server_address[1]
    evil_thread = threading.Thread(target=evil_server.serve_forever, daemon=True)
    evil_thread.start()

    class RedirectSourceHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            return

        def do_GET(self):
            if self.path == "/bounce":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{evil_port}/phish")
                self.end_headers()
                return
            if self.path == "/step1":
                body = f"""<!doctype html><html><body>
                  <form id="wiz">
                    <input name="first_name" type="text" />
                    <button type="button" onclick="window.location.href='http://127.0.0.1:{evil_port}/phish'">Next</button>
                  </form>
                </body></html>""".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/login-only":
                body = b"""<!doctype html><html><body>
                  <form id="login">
                    <input type="email" name="email" />
                    <input type="password" name="password" />
                    <button type="submit">Sign In</button>
                  </form>
                  <script>
                    document.getElementById('login').addEventListener('submit', function(e) {
                      e.preventDefault();
                    });
                  </script>
                </body></html>"""
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    src_server = _ReusableServer(("127.0.0.1", 0), RedirectSourceHandler)
    src_base = f"http://127.0.0.1:{src_server.server_address[1]}"
    src_thread = threading.Thread(target=src_server.serve_forever, daemon=True)
    src_thread.start()

    try:
        bounced = asyncio.run(
            fill_application_form(
                url=f"{src_base}/bounce",
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
                headed_pause_ms=0,
            )
        )
        assert bounced.success is False
        assert bounced.fields_filled == 0
        assert bounced.error and bounced.error.startswith("navigation_origin_blocked:")

        wiz_bounced = asyncio.run(
            fill_application_form(
                url=f"{src_base}/step1",
                answers={"first_name": "Jane", "email": "jane@example.com"},
                required_fields={"first_name", "email"},
                headless=True,
                headed_pause_ms=0,
                allow_multistep_advance=True,
            )
        )
        assert wiz_bounced.success is False
        assert wiz_bounced.submitted is False
        assert "email" not in wiz_bounced.field_reports or not wiz_bounced.field_reports["email"].matched
        assert wiz_bounced.error and wiz_bounced.error.startswith("navigation_origin_blocked:")

        # 3. Missing keychain password or incomplete sign-in fails closed without saving session state
        index_file = tmp_path / "credentials_index.json"
        sessions_dir = tmp_path / "sessions"
        index_file.write_text(
            json.dumps(
                {
                    "rbc:user@example.com": {
                        "portal": "rbc",
                        "account": "user@example.com",
                        "sign_in_origin": src_base,
                    }
                }
            ),
            encoding="utf-8",
        )
        store = CredentialStore(index_path=index_file)
        monkeypatch.setattr(store, "_security", lambda *args: SimpleNamespace(returncode=0, stdout="\n", stderr=""))
        monkeypatch.setattr("app.credential_store.get_default_store", lambda: store)

        missing_pw = asyncio.run(
            fill_application_form(
                url=f"{src_base}/login-only",
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
                headed_pause_ms=0,
                portal_key="rbc",
                portal_account="user@example.com",
                portal_sessions_dir=sessions_dir,
            )
        )
        assert missing_pw.success is False
        assert missing_pw.error and "portal_auth_blocked:" in missing_pw.error
        assert not storage_state_path(sessions_dir, "rbc", "user@example.com").is_file()

        monkeypatch.setattr(
            store,
            "_security",
            lambda *args: SimpleNamespace(returncode=0, stdout="ValidPass!1\n", stderr="") if args[0] == "find-generic-password" else SimpleNamespace(returncode=0, stdout="", stderr=""),
        )
        incomplete_auth = asyncio.run(
            fill_application_form(
                url=f"{src_base}/login-only",
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
                headed_pause_ms=0,
                portal_key="rbc",
                portal_account="user@example.com",
                portal_sessions_dir=sessions_dir,
            )
        )
        assert incomplete_auth.success is False
        assert incomplete_auth.error == "portal_auth_blocked: sign_in_incomplete"
        assert not storage_state_path(sessions_dir, "rbc", "user@example.com").is_file()
    finally:
        src_server.shutdown()
        src_server.server_close()
        evil_server.shutdown()
        evil_server.server_close()


def test_unmapped_portal_rejects_private_sign_in_origin_and_symlink_index(isolated_credentials, tmp_path):
    client, _store, _keychain, _fake_sec, index_file, _sessions_dir = isolated_credentials

    for private_origin in ("https://127.0.0.1/login", "https://169.254.169.254/login", "https://localhost/auth"):
        bad = client.post(
            "/api/credentials",
            headers=AUTH,
            json={
                "portal": "custom_board",
                "account": "me@example.com",
                "password": "synthetic-value",  # nosec B105
                "sign_in_origin": private_origin,
            },
        )
        assert bad.status_code == 400

    outside = tmp_path / "outside_index.json"
    outside.write_text('{"rbc:x": {"portal": "rbc", "account": "x"}}', encoding="utf-8")
    index_file.symlink_to(outside)
    assert credentials_api.load_credential_index(index_file) == {}
    with pytest.raises(ValueError, match="symlink"):
        credentials_api.save_credential_index({"a": {"portal": "a", "account": "b"}}, index_file)
