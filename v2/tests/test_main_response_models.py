"""The 10 main.py handlers the phone calls declare typed response models.

Each model must describe the handler's existing JSON exactly: same keys, same
values, keys a branch omits stay omitted. These tests pin both halves: the OpenAPI
schema is typed (not a free-form object) and every response body is unchanged.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import autonomous_loop, main
from app.cli import openapi_text
from app.config import Settings, get_settings
from app.db import Base, get_db
from app.models import Job

KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}

TYPED_ROUTES = [
    ("/api/answers", "get"),
    ("/api/answers", "post"),
    ("/api/answers/{answer_id}", "delete"),
    ("/api/vault/catalog", "get"),
    ("/api/vault/simulate", "post"),
    ("/api/jobs/{job_id}/run-autonomous", "post"),
    ("/api/autonomous/run", "post"),
    ("/api/applications/{application_id}/approve", "post"),
    ("/api/applications/{application_id}/apply", "post"),
    ("/api/jobs/{job_id}/artifacts", "get"),
]


@pytest.fixture
def env(tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    settings = Settings(_env_file=None, api_key=KEY, artifact_dir=str(tmp_path / "artifacts"))

    def _get_db():
        with session_factory() as session:
            yield session

    main.app.dependency_overrides[get_settings] = lambda: settings
    main.app.dependency_overrides[get_db] = _get_db
    yield SimpleNamespace(
        client=TestClient(main.app, client=("127.0.0.1", 50000)),
        session_factory=session_factory,
        settings=settings,
    )
    main.app.dependency_overrides.clear()


@pytest.mark.parametrize(("path", "method"), TYPED_ROUTES)
def test_route_declares_a_typed_response_schema(path, method):
    op = json.loads(openapi_text())["paths"][path][method]
    schema = op["responses"]["200"]["content"]["application/json"]["schema"]
    if schema.get("type") == "array":
        schema = schema["items"]
    assert "$ref" in schema, f"{method.upper()} {path} still returns a free-form object: {schema}"


def test_answers_round_trip_keeps_exact_keys(env):
    saved = env.client.post("/api/answers", headers=HEADERS, json={"key": "pronouns", "value": "he/him"})
    assert saved.status_code == 200
    assert set(saved.json()) == {"id", "key", "scope", "source"}

    listed = env.client.get("/api/answers", headers=HEADERS).json()
    assert len(listed) == 1
    assert set(listed[0]) == {
        "id", "key", "value", "source", "scope", "confidence", "sensitive", "note", "created_at", "updated_at",
    }
    assert listed[0]["value"] == "he/him"
    assert isinstance(listed[0]["created_at"], str)

    deleted = env.client.delete(f"/api/answers/{saved.json()['id']}", headers=HEADERS)
    assert deleted.json() == {"deleted": True, "id": saved.json()["id"], "key": "pronouns"}


def test_vault_catalog_body_is_unchanged(env):
    body = env.client.get("/api/vault/catalog", headers=HEADERS).json()
    with env.session_factory() as session:
        raw = main.get_vault_catalog(session)
    assert body == raw
    assert body["catalog_size"] == len(body["items"]) > 0
    assert set(body["items"][0]) == {
        "id", "canonical_key", "label", "category", "setup_group", "resolved_answer", "description",
    }


def test_vault_simulate_empty_question_omits_resolution_keys(env):
    body = env.client.post("/api/vault/simulate", headers=HEADERS, json={"question": "  "}).json()
    assert body == {
        "question": "",
        "canonical_key": None,
        "status": "missing",
        "stored_value": None,
        "matched_option": None,
        "tier": None,
        "confidence": 0.0,
        "explanation": "No question provided.",
    }


def test_vault_simulate_question_keeps_every_key(env):
    body = env.client.post(
        "/api/vault/simulate", headers=HEADERS, json={"question": "Are you legally authorized to work in Canada?"}
    ).json()
    assert set(body) == {
        "question", "canonical_key", "resolved_key", "status", "stored_value", "source",
        "options_provided", "matched_option", "tier", "confidence", "explanation",
    }
    assert body["status"] in {"resolved", "review", "missing"}


def test_job_artifacts_lists_files_with_exact_keys(env, tmp_path):
    job_dir = tmp_path / "artifacts" / "job_j1"
    job_dir.mkdir(parents=True)
    (job_dir / "pre_submit.png").write_bytes(b"png")
    body = env.client.get("/api/jobs/j1/artifacts", headers=HEADERS).json()
    assert body == {
        "job_id": "j1",
        "artifacts": [{"name": "pre_submit.png", "size_bytes": 3, "url": "/api/jobs/j1/artifacts/pre_submit.png"}],
    }


def test_approve_application_body_is_unchanged(env, monkeypatch):
    fake = SimpleNamespace(id="a1", stage="approved", job=SimpleNamespace(stage="approved"))
    monkeypatch.setattr(main, "approve_application", lambda db, application_id: fake)
    body = env.client.post("/api/applications/a1/approve", headers=HEADERS).json()
    assert body == {"id": "a1", "stage": "approved", "job_stage": "approved"}


APPLY_BRANCHES = [
    {"status": "deferred", "reason": "liveness_suspect", "detail": "posting not confirmed",
     "application_id": "a1", "form_source": None, "submitted": False},
    {"status": "needs_review", "reason": "form_unavailable", "detail": "posting gone",
     "application_id": "a1", "form_source": None, "submitted": False},
    {"status": "needs_review", "reason": "captcha", "application_id": "a1",
     "form": {"source": "live_fetch", "url": "https://boards.greenhouse.io/acme/jobs/1", "fields_total": 4,
              "warnings": [], "sections": {"Main": 4}, "handoff": "captcha", "metadata": {}}, "submitted": False},
    {"status": "needs_review", "reason": "ambiguous_question", "blockers": ["ambiguous_question"],
     "blocked_fields": ["q_1"], "application_id": "a1", "form": {"source": "live_fetch"}, "submitted": False},
    {"status": "dry_run_complete", "application_id": "a1", "adapter": "greenhouse", "maturity": "beta",
     "form_source": "live_fetch", "form": {"source": "live_fetch"}, "filled": ["first_name"],
     "materials": {"attached": [{"material_id": "m1", "kind": "resume", "version": 2, "status": "approved",
                                "content_sha256": "c" * 64, "pdf_sha256": "p" * 64, "docx_sha256": None,
                                "profile_sha256": None}], "problems": []}, "submitted": False},
]


@pytest.mark.parametrize("branch", APPLY_BRANCHES, ids=lambda b: f"{b['status']}-{b.get('reason', 'ok')}")
def test_apply_every_branch_body_is_unchanged(env, monkeypatch, branch):
    monkeypatch.setattr(main, "execute_apply", lambda db, settings, application_id: dict(branch))
    body = env.client.post("/api/applications/a1/apply", headers=HEADERS).json()
    assert body == branch


class _FakeRunner:
    def __init__(self, *args, **kwargs):
        pass

    def run_job(self, job):
        return SimpleNamespace(job_id=job.id, status="dry_run_verified", submitted=False, platform="greenhouse",
                               stage="validated", evidence_sha256=None, error=None)

    def run(self):
        return SimpleNamespace(started_at="2026-12-02T23:00:00+00:00", finished_at=None,
                               aborted_by_kill_switch=False, candidates_considered=3, shortlisted=1,
                               submitted_live=0, verified_dry_runs=1, skipped_duplicates=0, errors=2)


def test_run_job_autonomous_body_is_unchanged(env, monkeypatch):
    monkeypatch.setattr(autonomous_loop, "AutonomousRunner", _FakeRunner)
    with env.session_factory() as db:
        job = Job(source="greenhouse", external_id="x-1", title="Fraud Analyst", company="Acme", location="Ottawa, ON",
                  url="https://boards.greenhouse.io/acme/jobs/1", stage="validated", platform="greenhouse")
        db.add(job)
        db.commit()
        job_id = job.id
    body = env.client.post(f"/api/jobs/{job_id}/run-autonomous?dry_run=true", headers=HEADERS).json()
    assert body == {"job_id": job_id, "status": "dry_run_verified", "submitted": False, "platform": "greenhouse",
                    "stage": "validated", "evidence_sha256": None, "error": None}


def test_autonomous_run_body_is_unchanged_and_errors_is_a_count(env, monkeypatch):
    monkeypatch.setattr(autonomous_loop, "AutonomousRunner", _FakeRunner)
    body = env.client.post("/api/autonomous/run", headers=HEADERS).json()
    assert body == {"started_at": "2026-12-02T23:00:00+00:00", "finished_at": None, "aborted_by_kill_switch": False,
                    "candidates_considered": 3, "shortlisted": 1, "submitted_live": 0, "verified_dry_runs": 1,
                    "skipped_duplicates": 0, "errors": 2}
