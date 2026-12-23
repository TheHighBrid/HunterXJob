from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from profile_helpers import load_example_profile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.config import Settings, get_settings
from app.db import Base, get_db

KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}


@pytest.fixture
def client_env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    settings = Settings(_env_file=None, api_key=KEY)

    def _get_db():
        with Session() as session:
            yield session

    main.app.dependency_overrides[get_settings] = lambda: settings
    main.app.dependency_overrides[get_db] = _get_db
    client = TestClient(main.app, client=("127.0.0.1", 50000))
    client._session_factory = Session
    yield client
    main.app.dependency_overrides.clear()


def test_dashboard_renders_html(client_env):
    response = client_env.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert "HunterXJob" in response.text
    assert "Command Center" in response.text
    assert "Review Tasks" in response.text
    assert "Evidence Ledger" in response.text
    assert "Knowledge Book" in response.text
    assert "Reports &amp; Evidence" in response.text
    assert "GET /api/reports/{period}" in response.text
    assert "ATS Platform Adapters & Health Matrix" in response.text
    assert "Truth Guard Claims Inspector" in response.text
    assert "Re-evaluate Against Vault" in response.text
    assert "Batch Approve" in response.text
    assert "select-all-tasks" in response.text
    assert "Portal Accounts &amp; Keychain" in response.text
    assert "Targeting &amp; Compensation Floor" in response.text
    assert "mohamed@melato.ca" not in response.text
    assert "Scotiabank, BMO, RBC, TD, Melato" not in response.text


def test_certification_dossier_endpoint(client_env, monkeypatch, tmp_path):
    from app import certification_system

    # Even if cached dossier path is a symlink, endpoint ignores it and builds truthful dossier
    outside = tmp_path / "forged_dossier.json"
    outside.write_text('{"overall_certification_status": "CERTIFIED", "forged": true}', encoding="utf-8")
    symlink_dossier = tmp_path / "dossier_link.json"
    symlink_dossier.symlink_to(outside)
    monkeypatch.setattr(certification_system, "DEFAULT_DOSSIER_PATH", symlink_dossier)

    response = client_env.get("/api/certification/dossier", headers=HEADERS)
    assert response.status_code == 200
    data = response.json()
    assert "forged" not in data
    assert "evidence_ledger" in data
    assert "coverage_matrix" in data
    assert "milestones" in data
    assert data["candidate"] == "Mohamed Alem"
    assert isinstance(data.get("dossier_digest"), str) and len(data["dossier_digest"]) == 64
    ledger = data["evidence_ledger"]
    assert isinstance(ledger["records"], list)
    assert ledger["total_verified_submissions"] == len(ledger["records"])
    assert isinstance(ledger["ledger_digest"], str) and len(ledger["ledger_digest"]) == 64
    # This endpoint reads the recorded dossier; CI must not invent nine live submissions.
    if len(ledger["records"]) < 5:
        assert data["overall_certification_status"] != "CERTIFIED"


def test_vault_catalog_endpoint(client_env):
    response = client_env.get("/api/vault/catalog", headers=HEADERS)
    assert response.status_code == 200
    data = response.json()
    assert "catalog_size" in data
    assert data["catalog_size"] > 0
    assert "items" in data
    assert len(data["items"]) == data["catalog_size"]
    assert "candidate" in data
    assert data["candidate"]["name"] == "Unconfigured Candidate"

    with client_env._session_factory() as db:
        load_example_profile(db, verified=True)
    hydrated = client_env.get("/api/vault/catalog", headers=HEADERS).json()
    assert hydrated["candidate"]["name"] == "Avery Quinn"
    assert hydrated["candidate"]["location"] == "Ottawa, ON"
    assert "Northwind Credit Union" in hydrated["candidate"]["employers"]
    assert any("English" in lang for lang in hydrated["candidate"]["languages"])
    assert "CA: Authorized" in hydrated["candidate"]["work_authorization"]


def test_inbox_matcher_endpoint(client_env):
    payload = {
        "sender": "recruiting@cohere.com",
        "subject": "Thank you for applying to Cohere",
        "body": "Hi Mohamed, thank you for applying to Cohere! We have received your application.",
        "message_id": "<msg-cohere-1@cohere.com>",
    }
    response = client_env.post("/api/inbox/match", json=payload, headers=HEADERS)
    assert response.status_code == 200
    data = response.json()
    assert "intent" in data
    assert data["intent"] == "confirmation"
    assert data["deduplicated"] is False


def test_follow_ups_due_endpoint(client_env):
    response = client_env.get("/api/follow-ups/due", headers=HEADERS)
    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)


def test_job_artifacts_endpoints(client_env, tmp_path):
    # Create dummy artifact directory for job-123
    job_dir = tmp_path / "job_test-123"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "post_submit.png").write_bytes(b"\x89PNG\r\n\x1a\nDummyPNG")

    settings = Settings(_env_file=None, api_key=KEY, artifact_dir=str(tmp_path))
    main.app.dependency_overrides[get_settings] = lambda: settings

    # List artifacts
    res = client_env.get("/api/jobs/test-123/artifacts", headers=HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert "artifacts" in data
    assert any(a["name"] == "post_submit.png" for a in data["artifacts"])

    # Fetch artifact file
    res_file = client_env.get("/api/jobs/test-123/artifacts/post_submit.png", headers=HEADERS)
    assert res_file.status_code == 200
    assert res_file.headers.get("content-type") == "image/png"

    # Reject traversal job_id
    assert client_env.get("/api/jobs/../artifacts", headers=HEADERS).status_code in (400, 404)
    assert client_env.get("/api/jobs/foo..bar/artifacts/post_submit.png", headers=HEADERS).status_code == 400
    assert client_env.get("/api/jobs/../artifacts/post_submit.png", headers=HEADERS).status_code in (400, 404)


def test_export_system_diagnostics(client_env, monkeypatch):
    from app import certification_system

    res = client_env.get("/api/diagnostics/export", headers=HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert "hunterx_version" in data
    assert "system" in data
    assert "posture" in data
    assert "database" in data
    assert "profile" in data
    assert "certification_dossier_summary" in data
    assert data["posture"]["live_submission_locked"] is True
    assert isinstance(data["certification_dossier_summary"].get("dossier_digest"), str)
    assert len(data["certification_dossier_summary"]["dossier_digest"]) == 64

    # Error messages in dossier summary must be PII-scrubbed
    def boom(**kwargs):
        raise RuntimeError("DB failure for mohamed@example.com with sk-1234567890abcdef1234")

    monkeypatch.setattr(certification_system, "build_certification_dossier", boom)
    res_err = client_env.get("/api/diagnostics/export", headers=HEADERS)
    assert res_err.status_code == 200
    err_summary = res_err.json()["certification_dossier_summary"]
    assert err_summary["status"] == "unavailable"
    assert "mohamed@example.com" not in err_summary["error"]
    assert "sk-1234567890abcdef1234" not in err_summary["error"]


def test_answers_crud_endpoints(client_env):
    # Create answer
    res = client_env.post("/api/answers", json={
        "key": "custom_question_123",
        "value": "Yes, extensive experience",
        "scope": "global",
        "note": "Unit test answer",
    }, headers=HEADERS)
    assert res.status_code == 200
    ans_id = res.json()["id"]

    # List answers
    res_list = client_env.get("/api/answers", headers=HEADERS)
    assert res_list.status_code == 200
    items = res_list.json()
    assert any(a["id"] == ans_id and a["key"] == "custom_question_123" for a in items)

    # Delete answer
    res_del = client_env.delete(f"/api/answers/{ans_id}", headers=HEADERS)
    assert res_del.status_code == 200
    assert res_del.json()["deleted"] is True

    # Check not found
    res_del2 = client_env.delete(f"/api/answers/{ans_id}", headers=HEADERS)
    assert res_del2.status_code == 404


def test_dashboard_inline_script_syntax_and_xss_hardening(client_env, tmp_path):
    import re
    import shutil
    import subprocess  # nosec B404

    html = client_env.get("/").text
    assert 'href="${j.url}"' not in html
    assert 'href="${rec.url}"' not in html
    assert 'href="${escapeHtml(task.url)}"' not in html
    assert 'href="${escapeHtml(t.url)}"' not in html
    assert "sourceLink.href = formMeta.url;" not in html
    assert "onclick=\"deleteAnswerPolicy('${a.id}'" not in html
    assert "onclick=\"deletePortalCredential(${JSON.stringify" not in html
    assert 'rel="noopener noreferrer"' in html

    scripts = re.findall(r"<script>(.*?)</script>", html, flags=re.DOTALL)
    assert scripts
    js_path = tmp_path / "dashboard_inline.js"
    js_path.write_text(scripts[-1], encoding="utf-8")

    node = shutil.which("node")
    if node:
        syntax = subprocess.run([node, "-c", str(js_path)], capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        assert syntax.returncode == 0, syntax.stderr

        # Extract the three pure helper functions and verify runtime escaping/URL filtering
        helpers = []
        for fn_name in ("escapeHtml", "escapeJsAttr", "safeHttpUrl"):
            match = re.search(rf"function {fn_name}\(.*?\n    \}}", scripts[-1], flags=re.DOTALL)
            assert match, f"missing helper {fn_name}"
            helpers.append(match.group(0))
        probe_js = "\n".join(helpers) + """
const assert = require('assert');
assert.strictEqual(escapeHtml("<script>'\\"&"), "&lt;script&gt;&#39;&quot;&amp;");
const attr = escapeJsAttr("O'Reilly\\" <x>");
assert.ok(!attr.includes("'") && !attr.includes("<") && attr.startsWith("&quot;"));
assert.strictEqual(safeHttpUrl("javascript:alert(1)"), "");
assert.strictEqual(safeHttpUrl("data:text/html,<script>1</script>"), "");
assert.strictEqual(safeHttpUrl("//evil.example/path"), "");
assert.strictEqual(safeHttpUrl("https://boards.greenhouse.io/acme/jobs/1"), "https://boards.greenhouse.io/acme/jobs/1");
assert.strictEqual(safeHttpUrl("/api/jobs/1/artifacts/post_submit.png", true), "/api/jobs/1/artifacts/post_submit.png");
"""
        probe_res = subprocess.run([node, "-e", probe_js], capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        assert probe_res.returncode == 0, probe_res.stderr

    # Evidence ledger badge starts at 0 (not hardcoded 9) and uses nullish coalescing
    assert 'id="badge-ledger-count"' in html
    assert ">0</span>" in html
    assert "stages.submitted || 9" not in html
    # Kill-switch disarm requires interactive confirmation and persists note field
    assert "Disarm the global kill-switch?" in html
    assert "note: 'Operator toggle via interactive dashboard'" in html
    # applyDirect verifies res.ok before treating response as a run result
    assert "if (!res.ok)" in html


