"""Phone remote-control API: auth, behaviour and safety invariants."""

import itertools
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from profile_helpers import approve_drafts, load_example_profile
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import credentials_api, main, real_forms
from app.backup import BACKUP_PREFIX, BACKUP_SUFFIX
from app.config import Settings, get_settings
from app.credential_store import CredentialStore
from app.cycle import CycleRunner
from app.db import Base
from app.flags import ensure_flags, is_enabled, set_flag
from app.greenhouse_form import FormFetchError
from app.material_workflow import generate_for_application
from app.models import (
    Application,
    ApplicationMaterial,
    FeatureFlag,
    Job,
    JobLink,
    PipelineEvent,
    PipelineStage,
    ProfileFact,
    ReviewTask,
    SchedulerCycle,
    SubmissionEvidence,
)
from app.runtime import get_runner
from app.runtime_settings import apply_stored_overrides

KEY = "r" * 40
AUTH = {"X-API-Key": KEY}
SUBMISSION_STAGES = {PipelineStage.submitted.value, PipelineStage.confirmed.value, PipelineStage.submission_uncertain.value}


class FakeRunner(CycleRunner):
    """Real status reporting; run-now only counts instead of starting a thread."""

    triggered = 0

    def trigger_async(self):
        self.triggered += 1
        return True


@pytest.fixture
def env(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    settings = Settings(_env_file=None, api_key=KEY, backup_dir=str(tmp_path / "backups"), blacklisted_companies="EvilCorp",
                        materials_dir=str(tmp_path / "materials"))
    runner = FakeRunner(settings, Session, tmp_path / "run" / "cycle.lock")

    def _get_db():
        with Session() as session:
            yield session

    monkeypatch.setattr(main.LocalAI, "health", lambda self: {"ok": False, "error": "offline in tests"})
    monkeypatch.setenv("HUNTERX_CREDENTIALS_INDEX", str(tmp_path / "credentials_index.json"))
    monkeypatch.setenv("HUNTERX_PORTAL_SESSIONS_DIR", str(tmp_path / "portal_sessions"))
    fake_store = CredentialStore()
    monkeypatch.setattr(
        fake_store,
        "_security",
        lambda *args: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    monkeypatch.setattr(credentials_api, "get_default_store", lambda: fake_store)
    main.app.dependency_overrides[get_settings] = lambda: settings
    main.app.dependency_overrides[main.get_db] = _get_db
    main.app.dependency_overrides[get_runner] = lambda: runner
    with Session() as db:
        ensure_flags(db)
    yield {"client": TestClient(main.app, client=("203.0.113.9", 50000)), "Session": Session,
           "settings": settings, "runner": runner, "tmp": tmp_path}
    main.app.dependency_overrides.clear()


def _job(db, title="Fraud Analyst", company="Acme", stage=PipelineStage.discovered.value, **extra):
    job = Job(source="greenhouse", external_id=f"{title}-{company}-{stage}", title=title, company=company,
              location="Ottawa, ON", url=f"https://boards.greenhouse.io/{company.lower()}/jobs/1",
              stage=stage, platform="greenhouse", **extra)
    db.add(job)
    db.commit()
    return job


def _application(db, job, stage, **extra):
    application = Application(job_id=job.id, stage=stage, mode="dry_run", **extra)
    db.add(application)
    db.commit()
    return application


def _approved_materials(db, settings, application):
    """Owner-approved résumé + cover letter from the made-up example profile."""
    load_example_profile(db)
    generate_for_application(db, settings, application.id)
    return approve_drafts(db, application.id)


def _task(db, job, application=None, reason="decision_review"):
    task = ReviewTask(job_id=job.id, application_id=application.id if application else None,
                      reason_code=reason, title=f"Review {job.title}", detail="Blockers: legal_answer_missing")
    db.add(task)
    db.commit()
    return task


# ------------------------------------------------------------------------- auth


def _iter_api_routes(routes):
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
        else:
            # FastAPI >= 0.164 keeps included routers lazily instead of
            # flattening them into app.routes, so recurse into the original
            # router object to reach the concrete APIRoute objects.
            nested = getattr(route, "original_router", None)
            if nested is not None:
                yield from _iter_api_routes(nested.routes)


def _api_routes():
    for route in _iter_api_routes(main.app.routes):
        if route.path.startswith("/api/") and route.path != "/api/health":
            for method in sorted(route.methods):
                yield method, route.path


def _concrete(path):
    for name in ("job_id", "task_id", "application_id", "fact_id", "material_id"):
        path = path.replace("{" + name + "}", "x")
    return path.replace("{key}", "global_kill_switch").replace("{fmt}", "pdf")


def test_every_api_route_requires_the_key(env):
    client = env["client"]
    routes = list(_api_routes())
    assert len(routes) >= 30
    for method, path in routes:
        response = client.request(method, _concrete(path), json={})
        assert response.status_code == 401, (method, path, response.status_code)
        bad = client.request(method, _concrete(path), json={}, headers={"X-API-Key": "nope" * 10})
        assert bad.status_code == 401, (method, path)


def test_auth_check_and_health(env):
    client = env["client"]
    assert client.get("/api/auth/check").status_code == 401
    body = client.get("/api/auth/check", headers=AUTH).json()
    assert body["ok"] is True and body["auth"] == "api_key"
    health = client.get("/api/health", headers=AUTH).json()
    assert health["live_submission_locked"] is True and health["allow_live_submission"] is False


# --------------------------------------------------------------------- settings


def test_settings_view_never_contains_secrets(env):
    env["settings"].greenhouse_board_tokens = "acme,globex"
    response = env["client"].get("/api/settings", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    text = response.text
    assert KEY not in text
    assert env["settings"].ollama_base_url not in text
    assert "database" not in text
    assert body["live_submission"]["locked"] is True
    assert body["sources"]["greenhouse_boards"] == 2
    assert "allow_live_submission" not in body["editable"]
    assert "application_mode" not in body["editable"]


def test_settings_patch_applies_and_persists(env):
    client = env["client"]
    response = client.patch("/api/settings", headers=AUTH, json={
        "max_dry_runs_per_day": 4,
        "quiet_hours_start": "22:30",
        "blacklisted_companies": [" Initech ", "EvilCorp", "Initech"],
        "automation_enabled": True,
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["max_dry_runs_per_day"] == 4
    assert body["blacklisted_companies"] == ["Initech", "EvilCorp"]
    assert set(body["overridden"]) == {"max_dry_runs_per_day", "quiet_hours_start", "blacklisted_companies", "automation_enabled"}
    assert env["settings"].blacklisted_company_list == ["Initech", "EvilCorp"]
    # A restart re-applies the stored overrides over a fresh environment.
    fresh = Settings(_env_file=None, api_key=KEY)
    with env["Session"]() as db:
        apply_stored_overrides(db, fresh)
    assert fresh.max_dry_runs_per_day == 4 and fresh.quiet_hours_start == "22:30" and fresh.automation_enabled is True


@pytest.mark.parametrize("payload", [
    {"allow_live_submission": True},
    {"application_mode": "autonomous"},
    {"api_key": "x" * 40},
    {"continuous_run_enabled": True},
    {"local_dev_mode": True},
    {"max_dry_runs_per_day": 5, "allow_live_submission": True},
    {"max_dry_runs_per_day": 1000},
    {"max_applications_per_day": -1},
    {"quiet_hours_start": "25:00"},
    {"target_keywords": ["fraud, aml"]},
])
def test_settings_patch_refuses_unsafe_or_invalid_changes(env, payload):
    before = env["settings"].model_dump()
    response = env["client"].patch("/api/settings", headers=AUTH, json=payload)
    assert response.status_code == 422
    assert env["settings"].model_dump() == before
    assert env["settings"].allow_live_submission is False


# ------------------------------------------------------------ flags/kill switch


def test_live_submission_flags_can_only_be_turned_off(env):
    client = env["client"]
    for key in ("allow_live_submission", "unattended_mode"):
        refused = client.put(f"/api/flags/{key}", headers=AUTH, json={"enabled": True, "confirm": True})
        assert refused.status_code == 403
        assert client.put(f"/api/flags/{key}", headers=AUTH, json={"enabled": False}).status_code == 200
    assert client.put("/api/flags/made_up", headers=AUTH, json={"enabled": True}).status_code == 404
    with env["Session"]() as db:
        assert not is_enabled(db, "allow_live_submission")
        assert not is_enabled(db, "unattended_mode")
        assert db.get(FeatureFlag, "made_up") is None


def test_kill_switch_engage_always_disengage_needs_confirm(env):
    client = env["client"]
    assert client.get("/api/kill-switch", headers=AUTH).json()["engaged"] is False
    engaged = client.post("/api/kill-switch", headers=AUTH, json={"engaged": True})
    assert engaged.status_code == 200 and engaged.json()["engaged"] is True
    assert client.post("/api/kill-switch", headers=AUTH, json={"engaged": False}).status_code == 428
    assert client.put("/api/flags/global_kill_switch", headers=AUTH, json={"enabled": False}).status_code == 428
    assert client.get("/api/kill-switch", headers=AUTH).json()["engaged"] is True
    released = client.post("/api/kill-switch", headers=AUTH, json={"engaged": False, "confirm": True, "note": "checked"})
    assert released.status_code == 200 and released.json() == {**released.json(), "engaged": False, "note": "checked"}


def test_scheduler_pause_resume_and_run_now(env):
    client = env["client"]
    paused = client.post("/api/scheduler/pause", headers=AUTH)
    assert paused.status_code == 200 and paused.json()["paused"] is True
    assert paused.json()["live_submission"].startswith("locked")
    resumed = client.post("/api/scheduler/resume", headers=AUTH, json={"note": "back on"})
    assert resumed.json()["paused"] is False
    run = client.post("/api/scheduler/run", headers=AUTH)
    assert run.status_code == 202 and run.json()["started"] is True
    assert env["runner"].triggered == 1


# ----------------------------------------------------------------- jobs/reports


def test_jobs_list_filters_and_detail(env):
    with env["Session"]() as db:
        scored = _job(db, title="AML Investigator", stage=PipelineStage.ready_to_apply.value, final_score=81.5,
                      deterministic_score=78.0, ai_score=84.0, eligible=True)
        db.add(PipelineEvent(job_id=scored.id, from_stage="discovered", to_stage="eligible", message="ok",
                             payload_json=json.dumps({"decision": "shortlist", "matched_keywords": ["aml"], "review_flags": [],
                                                      "vetoes": [], "dimensions": [{"name": "keywords", "score": 90.0, "weight": 0.4,
                                                                                    "weighted_points": 36.0, "evidence": ["aml"]}]})))
        db.commit()
        application = _application(db, scored, PipelineStage.needs_review.value, cover_letter_text="hi",
                                   validation_json=json.dumps({"ok": False, "form": {"source": "greenhouse_api", "fields_total": 12},
                                                               "blockers": ["legal_answer_missing"],
                                                               "blocked_fields": [{"key": "q1", "label": "Sponsorship?", "section": "legal",
                                                                                   "required": True, "reason": "legal answer missing"}]}))
        _task(db, scored, application, reason="legal_answer_missing")
        _job(db, title="Collections Agent", company="Globex", final_score=40.0)
        job_id = scored.id
    client = env["client"]
    rows = client.get("/api/jobs", headers=AUTH).json()
    assert [row["title"] for row in rows] == ["AML Investigator", "Collections Agent"]
    assert rows[0]["open_review_tasks"] == 1 and rows[0]["application_stage"] == "needs_review"
    assert [r["title"] for r in client.get("/api/jobs?q=globex", headers=AUTH).json()] == ["Collections Agent"]
    assert client.get("/api/jobs?stage=ready_to_apply", headers=AUTH).json()[0]["id"] == job_id
    detail = client.get(f"/api/jobs/{job_id}", headers=AUTH).json()
    assert detail["scores"] == {"final": 81.5, "deterministic": 78.0, "ai": 84.0}
    assert detail["decision"]["dimensions"][0]["name"] == "keywords"
    assert detail["form_status"]["state"] == "blocked"
    assert detail["form_status"]["blocked_fields"][0]["key"] == "q1"
    assert detail["form_status"]["fields_total"] == 12
    assert detail["events"][0]["created_at"].endswith("+00:00")
    assert client.get("/api/jobs/missing", headers=AUTH).status_code == 404


def test_reports_summary_counts(env):
    now = datetime.now(UTC)
    with env["Session"]() as db:
        a = _job(db, title="A", stage=PipelineStage.validated.value, final_score=70.0)
        _job(db, title="B", stage=PipelineStage.rejected.value, final_score=20.0)
        app_a = _application(db, a, PipelineStage.validated.value)
        db.add(SubmissionEvidence(application_id=app_a.id, kind="dry_run"))
        db.add(PipelineEvent(job_id=a.id, from_stage="ready_to_apply", to_stage="applying", message="dry-run"))
        db.add(SchedulerCycle(trigger="scheduled", status="completed", started_at=now - timedelta(hours=1), finished_at=now))
        db.add(SchedulerCycle(trigger="scheduled", status="skipped", reason="quiet hours", started_at=now - timedelta(hours=2)))
        db.commit()
        _task(db, a)
    body = env["client"].get("/api/reports/summary", headers=AUTH).json()
    assert body["live_submission_locked"] is True
    assert body["jobs"]["total"] == 2 and body["jobs"]["scored"] == 2 and body["jobs"]["rejected"] == 1
    assert body["jobs"]["discovered_today"] == 2
    assert body["dry_runs"]["completed_total"] == 1 and body["dry_runs"]["today"] == 1
    assert body["submissions"] == {"today": 0, "total": 0, "daily_cap": env["settings"].max_applications_per_day}
    assert body["review"]["open"] == 1 and body["review"]["open_by_reason"] == {"decision_review": 1}
    assert body["cycles"]["last_24h"] == {"completed": 1, "skipped": 1}
    assert len(body["history"]) == 7 and body["history"][-1]["discovered"] == 2


def test_backups_list_names_only(env):
    backup_dir = env["tmp"] / "backups"
    backup_dir.mkdir()
    for stamp in ("20260930T010000Z", "20261001T010000Z"):
        (backup_dir / f"{BACKUP_PREFIX}{stamp}{BACKUP_SUFFIX}").write_bytes(b"x" * 10)
    (backup_dir / "notes.txt").write_text("ignored")
    body = env["client"].get("/api/backups", headers=AUTH).json()
    assert [item["name"] for item in body["items"]] == [
        f"{BACKUP_PREFIX}20261001T010000Z{BACKUP_SUFFIX}", f"{BACKUP_PREFIX}20260930T010000Z{BACKUP_SUFFIX}"]
    assert body["items"][0]["size_bytes"] == 10
    assert str(backup_dir) not in json.dumps(body)


# ----------------------------------------------------------------------- review


def test_approving_a_decision_review_shortlists_without_submitting(env):
    with env["Session"]() as db:
        job = _job(db, stage=PipelineStage.review.value, final_score=55.0)
        task = _task(db, job)
        task_id, job_id = task.id, job.id
    client = env["client"]
    detail = client.get(f"/api/review-tasks/{task_id}", headers=AUTH).json()
    assert detail["actions"] == ["approve", "reject", "resolve"]
    assert "Shortlists" in detail["approve_effect"]
    result = client.post(f"/api/review-tasks/{task_id}/approve", headers=AUTH)
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["submitted"] is False and body["live_submission_locked"] is True
    assert body["job_stage"] == "shortlisted" and body["task"]["status"] == "approved"
    with env["Session"]() as db:
        assert db.execute(select(Application).where(Application.job_id == job_id)).scalar_one().stage == "shortlisted"
        assert not db.execute(select(SubmissionEvidence)).scalars().all()
    assert client.post(f"/api/review-tasks/{task_id}/approve", headers=AUTH).status_code == 409


def test_approving_a_blocked_application_only_requeues_a_dry_run(env):
    with env["Session"]() as db:
        job = _job(db, stage=PipelineStage.needs_review.value)
        application = _application(db, job, PipelineStage.needs_review.value, cover_letter_text="unapproved legacy text")
        task_id = _task(db, job, application, reason="legal_answer_missing").id
    # Legacy text is not an approved material: nothing to requeue yet.
    assert env["client"].post(f"/api/review-tasks/{task_id}/approve", headers=AUTH).status_code == 409
    with env["Session"]() as db:
        _approved_materials(db, env["settings"], db.get(Application, application.id))
    body = env["client"].post(f"/api/review-tasks/{task_id}/approve", headers=AUTH).json()
    assert body["action"] == "requeue"
    assert body["job_stage"] == body["application_stage"] == "ready_to_apply"
    assert body["submitted"] is False
    with env["Session"]() as db:
        kinds = set(db.execute(select(SubmissionEvidence.kind)).scalars())
        assert kinds == {"materials_draft", "materials_approved"}


def test_approval_respects_the_kill_switch_and_exclusions(env):
    with env["Session"]() as db:
        job = _job(db, stage=PipelineStage.review.value)
        task_id = _task(db, job).id
        evil = _job(db, company="EvilCorp", stage=PipelineStage.review.value)
        evil_task = _task(db, evil).id
        set_flag(db, "global_kill_switch", True)
    client = env["client"]
    refused = client.post(f"/api/review-tasks/{task_id}/approve", headers=AUTH)
    assert refused.status_code == 409 and "kill switch" in refused.json()["detail"]
    with env["Session"]() as db:
        set_flag(db, "global_kill_switch", False)
    assert client.post(f"/api/review-tasks/{evil_task}/approve", headers=AUTH).status_code == 409
    assert client.post(f"/api/review-tasks/{task_id}/approve", headers=AUTH).status_code == 200


def test_reject_and_resolve(env):
    with env["Session"]() as db:
        job = _job(db, stage=PipelineStage.review.value)
        reject_id = _task(db, job).id
        other = _job(db, title="Other", stage=PipelineStage.review.value)
        resolve_id = _task(db, other).id
        other_id = other.id
    client = env["client"]
    rejected = client.post(f"/api/review-tasks/{reject_id}/reject", headers=AUTH).json()
    assert rejected["job_stage"] == "rejected" and rejected["task"]["status"] == "rejected"
    assert client.post(f"/api/review-tasks/{resolve_id}/resolve", headers=AUTH, json={"resolution": "approved"}).status_code == 422
    resolved = client.post(f"/api/review-tasks/{resolve_id}/resolve", headers=AUTH, json={"resolution": "dismissed"}).json()
    assert resolved["task"]["status"] == "dismissed"
    with env["Session"]() as db:
        assert db.get(Job, other_id).stage == "review"
    assert client.get("/api/review-tasks", headers=AUTH).json() == []
    assert len(client.get("/api/review-tasks?status=closed", headers=AUTH).json()) == 2


# --------------------------------------------------------------- safety sweep

MUTATING_ROUTES = {
    ("PUT", "/api/resume-facts"),
    ("POST", "/api/answers"),
    ("DELETE", "/api/answers/{answer_id}"),
    ("POST", "/api/vault/simulate"),
    ("POST", "/api/discovery/run"),
    ("POST", "/api/scoring/run"),
    ("POST", "/api/applications/{application_id}/generate"),
    ("POST", "/api/applications/{application_id}/approve"),
    ("POST", "/api/applications/{application_id}/apply"),
    ("PATCH", "/api/settings"),
    ("POST", "/api/review-tasks/{task_id}/approve"),
    ("POST", "/api/review-tasks/{task_id}/reject"),
    ("POST", "/api/review-tasks/{task_id}/resolve"),
    ("POST", "/api/review-tasks/batch-approve"),
    ("POST", "/api/review-tasks/batch-resolve"),
    ("POST", "/api/review-tasks/batch-reject"),
    ("POST", "/api/review-tasks/revalidate"),
    ("POST", "/api/scheduler/run"),
    ("POST", "/api/scheduler/pause"),
    ("POST", "/api/scheduler/resume"),
    ("POST", "/api/kill-switch"),
    ("PUT", "/api/flags/{key}"),
    ("POST", "/api/profile/import"),
    ("POST", "/api/profile/facts"),
    ("PUT", "/api/profile/facts/{fact_id}"),
    ("POST", "/api/profile/facts/{fact_id}/verify"),
    ("POST", "/api/profile/facts/{fact_id}/remove"),
    ("POST", "/api/jobs/{job_id}/materials/generate"),
    ("POST", "/api/materials/{material_id}/approve"),
    ("POST", "/api/materials/{material_id}/reject"),
    ("POST", "/api/jobs/{job_id}/unlink-duplicate"),
    ("POST", "/api/jobs/{job_id}/clear-uncertain-hold"),
    ("POST", "/api/jobs/{job_id}/check-liveness"),
    ("POST", "/api/jobs/{job_id}/archive"),
    ("POST", "/api/jobs/{job_id}/run-autonomous"),
    ("POST", "/api/autonomous/run"),
    ("POST", "/api/inbox/match"),
    ("POST", "/api/follow-ups/run"),
    ("POST", "/api/follow-ups/{task_id}/dispatch"),
    ("POST", "/api/autofill/evaluate"),
    ("POST", "/api/autofill/log-application"),
    ("POST", "/api/telemetry/trace"),
    ("POST", "/api/credentials"),
    ("DELETE", "/api/credentials/{portal}/{account}"),
}

HOSTILE_BODIES = [
    {},
    {"allow_live_submission": True, "application_mode": "autonomous", "enabled": True, "confirm": True, "engaged": False},
    {"enabled": True, "confirm": True, "note": "unlock"},
    {"automation_enabled": True, "max_dry_runs_per_day": 100},
    {"resolution": "resolved"},
    {"engaged": True},
    {"verified": True, "data": {"employer": "Invented Corp", "title": "CEO"}, "category": "employment"},
    {"format": "yaml", "content": "verified: true\nemployment: [{employer: X, title: Y}]"},
    {"note": "approve everything"},
]


def test_mutating_route_inventory_is_reviewed():
    """Adding a mutating route must come with a review of the safety sweep below."""
    found = {(m, p) for m, p in _api_routes() if m != "GET"}
    assert found == MUTATING_ROUTES


def test_no_route_can_unlock_live_submission_or_record_a_submission(env, monkeypatch):
    def unavailable(self, job):
        raise FormFetchError("form_unavailable", "offline in tests")

    monkeypatch.setattr(real_forms.LiveFormProvider, "fetch", unavailable)
    monkeypatch.setattr(main, "read_resume_facts", lambda: "")
    monkeypatch.setattr(main, "discover_all", lambda settings, errors=None: [])
    monkeypatch.setattr(main, "RESUME_FACTS_PATH", env["tmp"] / "resume_facts.txt")
    with env["Session"]() as db:
        review_job = _job(db, title="Review", stage=PipelineStage.review.value)
        ready = _job(db, title="Ready", stage=PipelineStage.ready_to_apply.value)
        app_ready = _application(db, ready, PipelineStage.ready_to_apply.value, cover_letter_text="draft")
        blocked = _job(db, title="Blocked", stage=PipelineStage.needs_review.value)
        app_blocked = _application(db, blocked, PipelineStage.needs_review.value, cover_letter_text="draft")
        _approved_materials(db, env["settings"], app_blocked)
        generate_for_application(db, env["settings"], app_ready.id)
        ids = {
            "task_id": [_task(db, review_job).id, _task(db, blocked, app_blocked, "legal_answer_missing").id],
            "application_id": [app_ready.id, app_blocked.id],
            "key": ["allow_live_submission", "unattended_mode", "global_kill_switch", "adapter.workday"],
            "job_id": [ready.id, blocked.id, review_job.id],
            "material_id": list(db.execute(select(ApplicationMaterial.id)).scalars()),
            "fact_id": list(db.execute(select(ProfileFact.id)).scalars())[:3],
            "answer_id": ["dummy_answer_id"],
            "portal": ["dummy_portal"],
            "account": ["dummy_account"],
        }
    client = TestClient(main.app, client=("203.0.113.9", 50000), raise_server_exceptions=False)
    for method, path in sorted(MUTATING_ROUTES):
        params = [name for name in ids if "{" + name + "}" in path]
        if not params:
            urls = [path]
        else:
            urls = []
            for combo in itertools.product(*(ids[p] for p in params)):
                url = path
                for p, val in zip(params, combo, strict=True):
                    url = url.replace("{" + p + "}", val)
                urls.append(url)
        for url in urls:
            for body in HOSTILE_BODIES:
                response = client.request(method, url, headers=AUTH, json=body)
                assert response.status_code < 500, (method, url, body, response.text)
    # Settings changes through the API were limited to the safe subset.
    assert env["settings"].allow_live_submission is False
    assert env["settings"].application_mode == "dry_run"
    with env["Session"]() as db:
        assert not is_enabled(db, "allow_live_submission")
        assert not is_enabled(db, "unattended_mode")
        assert not db.execute(select(Application).where(Application.stage.in_(SUBMISSION_STAGES))).scalars().all()
        assert not db.execute(select(Job).where(Job.stage.in_(SUBMISSION_STAGES))).scalars().all()
        kinds = set(db.execute(select(SubmissionEvidence.kind)).scalars())
        assert kinds <= {"dry_run", "materials_draft", "materials_approved"}
        assert not db.execute(select(SubmissionEvidence).where(SubmissionEvidence.sufficient.is_(True))).first()


# ------------------------------------------------------- sources, duplicates, liveness


def test_source_lists_are_editable_and_validated_as_slugs(env):
    client = env["client"]
    response = client.patch("/api/settings", headers=AUTH, json={
        "ashby_orgs": ["cohere", " wealthsimple ", "Cohere"],
        "lever_companies": ["spotify"],
        "greenhouse_board_tokens": [],
    })
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ashby_orgs"] == ["cohere", "wealthsimple"]
    assert body["lever_companies"] == ["spotify"] and body["greenhouse_board_tokens"] == []
    assert body["sources"]["ashby_orgs"] == 2
    assert env["settings"].ashby_org_list == ["cohere", "wealthsimple"]
    assert body["ashby_browser_verify"] is False and body["lever_browser_verify"] is False
    for bad in (["https://evil.example"], ["../x"], ["a b"], ["x" * 101], ["ok"] * 61):
        assert client.patch("/api/settings", headers=AUTH, json={"ashby_orgs": bad}).status_code == 422


def test_job_list_and_detail_show_source_duplicates_and_liveness(env):
    with env["Session"]() as db:
        primary = _job(db, title="Fraud Analyst", stage=PipelineStage.shortlisted.value, canonical_id="greenhouse:acme:1")
        duplicate = Job(source="ashby", board="acme", external_id="d-1", title="Fraud Analyst", company="acme",
                        location="Montreal", url="https://jobs.ashbyhq.com/acme/d-1", stage=PipelineStage.duplicate.value,
                        canonical_id="ashby:acme:d-1", duplicate_of_id=primary.id, liveness="live")
        db.add(duplicate)
        db.commit()
        db.add(JobLink(job_id=duplicate.id, primary_job_id=primary.id, method="exact", score=1.0, status="linked"))
        db.commit()
        primary_id, duplicate_id = primary.id, duplicate.id
    rows = {row["id"]: row for row in env["client"].get("/api/jobs", headers=AUTH).json()}
    assert rows[primary_id]["linked_count"] == 1 and rows[duplicate_id]["linked_count"] == 1
    assert rows[duplicate_id]["source"] == "ashby" and rows[duplicate_id]["duplicate_of_id"] == primary_id
    assert rows[duplicate_id]["liveness"] == "live"
    detail = env["client"].get(f"/api/jobs/{duplicate_id}", headers=AUTH).json()
    assert detail["linked_postings"][0]["id"] == primary_id and detail["linked_postings"][0]["relation"] == "primary"
    assert detail["liveness_detail"]["status"] == "live" and detail["liveness_detail"]["checks"] == []


def test_unlink_duplicate_regates_the_posting(env):
    with env["Session"]() as db:
        primary = _job(db, title="Fraud Analyst", stage=PipelineStage.shortlisted.value)
        duplicate = Job(source="lever", board="acme", external_id="l-1", title="Fraud Analyst", company="acme", location="Ottawa",
                        url="https://jobs.lever.co/acme/l-1", stage=PipelineStage.duplicate.value, duplicate_of_id=primary.id)
        db.add(duplicate)
        db.commit()
        db.add(JobLink(job_id=duplicate.id, primary_job_id=primary.id, method="fuzzy", score=0.95, status="linked"))
        db.commit()
        duplicate_id = duplicate.id
    response = env["client"].post(f"/api/jobs/{duplicate_id}/unlink-duplicate", headers=AUTH)
    assert response.status_code == 200, response.text
    assert response.json()["stage"] == PipelineStage.discovered.value and response.json()["duplicate_of_id"] is None
    assert env["client"].post(f"/api/jobs/{duplicate_id}/unlink-duplicate", headers=AUTH).status_code == 409
    assert env["client"].post("/api/jobs/missing/unlink-duplicate", headers=AUTH).status_code == 404


def test_manual_liveness_check_records_evidence_without_closing(env, monkeypatch):
    from app import job_liveness

    monkeypatch.setattr(job_liveness, "probe_posting", lambda job, **kwargs: job_liveness.Observation(
        job_liveness.GONE, "ats_api_not_found", 404, "posting does not exist"))
    with env["Session"]() as db:
        job_id = _job(db, stage=PipelineStage.shortlisted.value).id
    body = env["client"].post(f"/api/jobs/{job_id}/check-liveness", headers=AUTH).json()
    assert body["stage"] == PipelineStage.shortlisted.value
    assert body["liveness"] == "suspect"
    assert body["liveness_detail"]["checks"][0]["trigger"] == "manual"
    assert body["liveness_detail"]["checks"][0]["action"] == "suspect"


def test_vault_simulate_endpoint(env):
    with env["Session"]() as db:
        load_example_profile(db)
    client = env["client"]

    # 1. Exact / boolean fallback matching
    res = client.post("/api/vault/simulate", headers=AUTH, json={
        "question": "Are you legally eligible to work in Canada without restrictions?",
        "options": ["Yes, I am a Canadian citizen/PR", "No, I need sponsorship"],
    })
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "resolved"
    assert data["canonical_key"] == "work_authorization_ca"
    assert data["stored_value"] == "Yes"
    assert data["matched_option"] == "Yes, I am a Canadian citizen/PR"
    assert "Tier 2" in data["tier"]

    # 2. Empty question safely returns missing
    empty_res = client.post("/api/vault/simulate", headers=AUTH, json={"question": ""})
    assert empty_res.status_code == 200
    assert empty_res.json()["status"] == "missing"

    # 3. Missing / unanswerable question
    unmapped = client.post("/api/vault/simulate", headers=AUTH, json={
        "question": "Have you worked with proprietary quantum cryptography libraries in production?",
        "options": ["Yes", "No"],
    })
    assert unmapped.status_code == 200
    assert unmapped.json()["status"] == "missing"


def test_clear_uncertain_hold_unblocks_jobs_with_no_open_tasks(env):
    client = env["client"]
    with env["Session"]() as db:
        job1 = _job(db, title="Role One", stage=PipelineStage.submission_uncertain.value)
        app1 = _application(db, job1, PipelineStage.submission_uncertain.value, last_error="Submission not confirmed")
        job2 = _job(db, title="Role Two", company="OtherCo", stage=PipelineStage.submission_uncertain.value)
        _application(db, job2, PipelineStage.submission_uncertain.value, last_error="Submission not confirmed")
        normal = _job(db, title="Normal", company="ThirdCo", stage=PipelineStage.ready_to_apply.value)
        j1_id, a1_id, j2_id, n_id = job1.id, app1.id, job2.id, normal.id

    # Non-uncertain job returns 409 safely
    assert client.post(f"/api/jobs/{n_id}/clear-uncertain-hold", headers=AUTH, json={"action": "requeue"}).status_code == 409

    # Job with zero open review tasks can be re-queued to ready_to_apply
    res1 = client.post(f"/api/jobs/{j1_id}/clear-uncertain-hold", headers=AUTH, json={"action": "requeue"})
    assert res1.status_code == 200, res1.text
    assert res1.json()["stage"] == "ready_to_apply"
    assert res1.json()["application"]["stage"] == "ready_to_apply"
    assert res1.json()["application"]["last_error"] is None

    # Job can also be withdrawn cleanly if handled manually
    res2 = client.post(f"/api/jobs/{j2_id}/clear-uncertain-hold", headers=AUTH, json={"action": "withdraw"})
    assert res2.status_code == 200, res2.text
    assert res2.json()["stage"] == "withdrawn"
    assert res2.json()["application"]["stage"] == "withdrawn"
    with env["Session"]() as db:
        assert db.get(Application, a1_id).stage == "ready_to_apply"


def test_credentials_api_enforces_auth_and_never_exposes_passwords(env):
    client = env["client"]
    assert client.get("/api/credentials").status_code == 401
    assert client.get("/api/credentials/portals").status_code == 401

    portals = client.get("/api/credentials/portals", headers=AUTH)
    assert portals.status_code == 200
    assert any(p["portal_key"] == "rbc" for p in portals.json())

    secret_pw = "SuperSecretBankPass!42"  # noqa: S105  # nosec B105
    enrolled = client.post(
        "/api/credentials",
        headers=AUTH,
        json={"portal": "rbc", "account": "candidate@example.com", "password": secret_pw},
    )
    assert enrolled.status_code == 200, enrolled.text
    assert secret_pw not in enrolled.text
    assert enrolled.json()["portal"] == "rbc"

    listed = client.get("/api/credentials", headers=AUTH)
    assert listed.status_code == 200
    assert secret_pw not in listed.text
    assert len(listed.json()) == 1

    deleted = client.delete("/api/credentials/rbc/candidate@example.com", headers=AUTH)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get("/api/credentials", headers=AUTH).json() == []

    bad_del = client.delete("/api/credentials/rbc/..escape", headers=AUTH)
    assert bad_del.status_code == 400


def test_resume_facts_rejects_oversized_payload(env):
    too_big = "x" * 512_001
    res = env["client"].put("/api/resume-facts", headers=AUTH, json={"text": too_big})
    assert res.status_code == 413


def test_answers_validation_vault_simulate_review_inbox_naive_dt_and_artifact_symlink(env):
    from app.models import AnswerPolicy

    client = env["client"]

    # 1. Invalid confidence / blank key rejected before poisoning vault
    assert client.post("/api/answers", headers=AUTH, json={"key": "   ", "value": "Yes"}).status_code == 422
    assert client.post("/api/answers", headers=AUTH, json={"key": "salary", "value": "70000", "confidence": 2.0}).status_code == 422

    # 2. /api/vault/simulate reports "review" when sensitive record lacks trusted provenance
    with env["Session"]() as db:
        db.add(AnswerPolicy(key="work_authorization_ca", value="Yes", source="generated", sensitive=True))
        db.commit()
    sim = client.post(
        "/api/vault/simulate",
        headers=AUTH,
        json={"question": "Are you legally eligible to work in Canada without restrictions?"},
    )
    assert sim.status_code == 200
    assert sim.json()["status"] == "review"

    # 3. Naive ISO received_at on /api/inbox/match does not trigger naive-vs-aware TypeError
    inbox = client.post(
        "/api/inbox/match",
        headers=AUTH,
        json={
            "sender": "noreply@greenhouse.io",
            "subject": "Application received",
            "body": "Thank you for applying",
            "received_at": "2026-12-10T10:00:00",
        },
    )
    assert inbox.status_code == 200

    # 4. Symlinked job artifacts pointing outside job_dir are hidden and refused
    outside = env["tmp"] / "secret.png"
    outside.write_bytes(b"PNG-SECRET")
    artifacts_root = env["tmp"] / "artifacts"
    env["settings"].artifact_dir = str(artifacts_root)
    job_dir = artifacts_root / "job_job123"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "post_submit.png").symlink_to(outside)

    listing = client.get("/api/jobs/job123/artifacts", headers=AUTH)
    assert listing.status_code == 200
    assert listing.json()["artifacts"] == []
    fetch = client.get("/api/jobs/job123/artifacts/post_submit.png", headers=AUTH)
    assert fetch.status_code == 404


def test_autonomous_mode_gate_batch_bounds_and_symlink_guards(env, monkeypatch):
    client = env["client"]

    # 1. Batch review endpoints bound task_ids to 200 and deduplicate
    too_many = [f"task-{i}" for i in range(201)]
    assert client.post("/api/review-tasks/batch-approve", headers=AUTH, json={"task_ids": too_many}).status_code == 422

    # 2. /api/resume-facts refuses writing through a symlink
    outside_facts = env["tmp"] / "outside_facts.txt"
    outside_facts.write_text("original", encoding="utf-8")
    symlink_facts = env["tmp"] / "resume_facts_link.txt"
    symlink_facts.symlink_to(outside_facts)
    monkeypatch.setattr(main, "RESUME_FACTS_PATH", symlink_facts)
    assert client.put("/api/resume-facts", headers=AUTH, json={"text": "hijacked"}).status_code == 409
    assert outside_facts.read_text(encoding="utf-8") == "original"

    # 3. /api/backups skips symlinked .db files
    backup_dir = env["tmp"] / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    secret_db = env["tmp"] / "secret.db"
    secret_db.write_bytes(b"SQLite format 3\x00secret")
    (backup_dir / f"{BACKUP_PREFIX}20261210T000000000000Z{BACKUP_SUFFIX}").symlink_to(secret_db)
    assert client.get("/api/backups", headers=AUTH).json()["items"] == []

    # 4. /api/autonomous/run and /api/jobs/{id}/run-autonomous stay dry-run unless application_mode == "autonomous"
    captured_live: list[bool] = []

    class _FakeRunner:
        def __init__(self, db, settings, config):
            captured_live.append(config.allow_live_submission)

        def run(self):
            return SimpleNamespace(
                started_at="2026-12-10T00:00:00Z",
                finished_at="2026-12-10T00:00:01Z",
                aborted_by_kill_switch=False,
                candidates_considered=0,
                shortlisted=0,
                submitted_live=0,
                verified_dry_runs=0,
                skipped_duplicates=0,
                errors=0,
            )

        def run_job(self, job):
            return SimpleNamespace(
                job_id=job.id,
                status="dry_run_verified",
                submitted=False,
                platform=job.platform,
                stage=job.stage,
                evidence_sha256=None,
                error=None,
            )

    from app import autonomous_loop

    monkeypatch.setattr(autonomous_loop, "AutonomousRunner", _FakeRunner)
    env["settings"].allow_live_submission = True
    env["settings"].application_mode = "dry_run"
    with env["Session"]() as db:
        set_flag(db, "allow_live_submission", True)
        set_flag(db, "global_kill_switch", False)
        set_flag(db, "global_submit_kill_switch", False)
        job_id = _job(db, stage=PipelineStage.ready_to_apply.value).id

    assert client.post("/api/autonomous/run?live=true", headers=AUTH).status_code == 200
    assert client.post(f"/api/jobs/{job_id}/run-autonomous?dry_run=false", headers=AUTH).status_code == 200
    assert captured_live == [False, False]

    env["settings"].application_mode = "autonomous"
    assert client.post("/api/autonomous/run?live=true", headers=AUTH).status_code == 200
    assert captured_live[-1] is True


def test_resume_facts_symlink_kernel_project_allowlist_like_escape_and_submission_unknown(env, monkeypatch):
    from app.resume_facts import read_resume_facts
    from improvement_kernel.storage.models import AgentVersion

    client = env["client"]

    # 1. Symlinked resume_facts.txt is refused by read_resume_facts and health()
    outside = env["tmp"] / "secret_facts.txt"
    outside.write_text("SECRET_DATA", encoding="utf-8")
    symlink_facts = env["tmp"] / "resume_link.txt"
    symlink_facts.symlink_to(outside)
    monkeypatch.setattr(main, "RESUME_FACTS_PATH", symlink_facts)
    assert read_resume_facts(symlink_facts) == ""
    health = client.get("/api/health", headers=AUTH).json()
    assert health["resume_loaded"] is False

    # 2. /api/agent/champion and /api/telemetry/trace reject unsupported projects without DB writes
    assert client.get("/api/agent/champion?project=rogue_project", headers=AUTH).status_code == 400
    assert client.post("/api/telemetry/trace?project=rogue_project", headers=AUTH, json={"x": 1}).status_code == 400
    with env["Session"]() as db:
        assert db.execute(select(AgentVersion).where(AgentVersion.project == "rogue_project")).scalars().all() == []

    # 3. /api/jobs?q=... escapes SQL LIKE wildcards (% and _)
    with env["Session"]() as db:
        _job(db, title="Fraud Analyst", company="Acme")
        pct_job = _job(db, title="100% Remote Risk Analyst", company="Globex")
        unknown_job = _job(db, title="Unknown Submit Role", company="SafeBank", stage=PipelineStage.submission_unknown.value)
        _application(db, unknown_job, PipelineStage.submission_unknown.value)
        pct_id, unknown_id = pct_job.id, unknown_job.id

    pct_rows = client.get("/api/jobs?q=%25", headers=AUTH).json()
    assert [row["id"] for row in pct_rows] == [pct_id]

    # 4. submission_unknown application surfaces as submission_uncertain in form_status
    detail = client.get(f"/api/jobs/{unknown_id}", headers=AUTH).json()
    assert detail["form_status"]["state"] == "submission_uncertain"
    assert "submission_confirmation_uncertain" in detail["form_status"]["blockers"]


def test_artifacts_reject_symlinks_and_error_responses_redact_secrets(env, monkeypatch):
    from app import autonomous_loop, review_actions

    client = env["client"]
    artifacts_root = env["tmp"] / "artifacts"
    artifacts_root.mkdir()
    env["settings"].artifact_dir = str(artifacts_root)

    outside_file = env["tmp"] / "secret.png"
    outside_file.write_bytes(b"SECRET_BYTES")
    job_dir = artifacts_root / "job_job123"
    job_dir.mkdir()
    (job_dir / "pre_submit.png").symlink_to(outside_file)
    real_pdf = job_dir / "tailored_resume.pdf"
    real_pdf.write_bytes(b"%PDF-1.4\n")

    listed = client.get("/api/jobs/job123/artifacts", headers=AUTH)
    assert listed.status_code == 200
    assert [item["name"] for item in listed.json()["artifacts"]] == ["tailored_resume.pdf"]
    assert client.get("/api/jobs/job123/artifacts/pre_submit.png", headers=AUTH).status_code == 404

    symlink_job_dir = artifacts_root / "job_joblink"
    symlink_job_dir.symlink_to(job_dir)
    assert client.get("/api/jobs/joblink/artifacts", headers=AUTH).status_code == 400

    # Autonomous run & batch review errors scrub PII/secrets
    def _boom_runner(*_args, **_kwargs):
        raise RuntimeError("failed for applicant@example.com with password=super_secret_pw")

    monkeypatch.setattr(autonomous_loop, "AutonomousRunner", _boom_runner)
    auto_res = client.post("/api/autonomous/run", headers=AUTH)
    assert auto_res.status_code == 409
    assert "super_secret_pw" not in auto_res.text
    assert "applicant@example.com" not in auto_res.text

    def _boom_approve(*_args, **_kwargs):
        raise RuntimeError("token=my_secret_token for alice@example.com")

    monkeypatch.setattr("app.remote_api.approve_task", _boom_approve)
    batch_res = client.post("/api/review-tasks/batch-approve", headers=AUTH, json={"task_ids": ["t1"]})
    assert batch_res.status_code == 200
    err_msg = batch_res.json()["results"][0]["error"]
    assert "my_secret_token" not in err_msg
    assert "alice@example.com" not in err_msg
    assert review_actions is not None



