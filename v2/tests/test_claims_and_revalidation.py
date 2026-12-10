from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from profile_helpers import load_example_profile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.autonomous_material_verification import inspect_resume_artifact, verify_job_materials_claims
from app.config import Settings, get_settings
from app.db import Base, get_db
from app.flags import set_flag
from app.manual_review_policy_revalidation import revalidate_open_tasks, revalidate_single_task
from app.models import AnswerPolicy, Application, ApplicationMaterial, Job, PipelineStage, ReviewTask

KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}


@pytest.fixture
def env(tmp_path: Path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    settings = Settings(_env_file=None, api_key=KEY, artifact_dir=str(tmp_path / "artifacts"))

    with Session() as db:
        load_example_profile(db, verified=True)

    def _get_db():
        with Session() as session:
            yield session

    main.app.dependency_overrides[get_settings] = lambda: settings
    main.app.dependency_overrides[get_db] = _get_db
    client = TestClient(main.app, client=("127.0.0.1", 50000))
    yield {"Session": Session, "client": client, "settings": settings, "tmp": tmp_path}
    main.app.dependency_overrides.clear()


def test_claims_verification_logic(env):
    Session = env["Session"]
    settings = env["settings"]
    with Session() as db:
        job = Job(
            id="job-claims-1",
            source="test",
            external_id="job-claims-1",
            url="https://example.com/job-claims-1",
            title="Fraud Analyst",
            company="Wealthsimple",
            location="Remote, Canada",
            description="We are seeking an AML and Fraud Detection specialist.",
            stage=PipelineStage.ready_to_apply.value,
        )
        db.add(job)
        db.commit()

        report = verify_job_materials_claims(db, job, artifact_dir=settings.artifact_dir)
        assert report["job_id"] == "job-claims-1"
        assert report["truth_grounded"] is True
        assert report["unsupported_count"] == 0
        assert report["claims_total"] > 0
        assert report["profile_facts_grounding_rate"] == 1.0
        assert report["material_hash"]


def test_claims_verification_api_endpoint(env):
    Session = env["Session"]
    client = env["client"]

    with Session() as db:
        job = Job(
            id="job-api-claims",
            source="test",
            external_id="job-api-claims",
            url="https://example.com/job-api-claims",
            title="Risk Operations Associate",
            company="FinTech Inc",
            location="Ottawa, ON",
            description="Seeking skills in Risk Analysis and AML compliance.",
            stage=PipelineStage.shortlisted.value,
        )
        db.add(job)
        db.commit()

    resp = client.get("/api/jobs/job-api-claims/claims-verification", headers=HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert data["job_id"] == "job-api-claims"
    assert data["status"] == "verified"
    assert data["truth_grounded"] is True
    assert len(data["verified_claims"]) > 0


def test_batch_review_actions(env):
    Session = env["Session"]
    client = env["client"]

    with Session() as db:
        j1 = Job(id="j-b-1", source="test", external_id="j-b-1", url="https://example.com/1", title="Role 1", company="Co 1", stage=PipelineStage.review.value)
        j2 = Job(id="j-b-2", source="test", external_id="j-b-2", url="https://example.com/2", title="Role 2", company="Co 2", stage=PipelineStage.review.value)
        db.add_all([j1, j2])
        t1 = ReviewTask(id="task-b-1", job_id="j-b-1", title="Task 1", reason_code="decision_review", status="open")
        t2 = ReviewTask(id="task-b-2", job_id="j-b-2", title="Task 2", reason_code="decision_review", status="open")
        db.add_all([t1, t2])
        db.commit()

    # Batch resolve
    resp = client.post("/api/review-tasks/batch-resolve", headers=HEADERS, json={"task_ids": ["task-b-1"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["succeeded"] == 1
    assert body["failed"] == 0

    with Session() as db:
        task1 = db.get(ReviewTask, "task-b-1")
        assert task1.status == "resolved"

    # Batch approve remaining
    resp = client.post("/api/review-tasks/batch-approve", headers=HEADERS, json={"task_ids": ["task-b-2"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["succeeded"] == 1

    with Session() as db:
        task2 = db.get(ReviewTask, "task-b-2")
        assert task2.status == "approved"


def test_review_revalidation_service_and_endpoint(env):
    Session = env["Session"]
    client = env["client"]

    with Session() as db:
        job = Job(id="j-reval-1", source="test", external_id="j-reval-1", url="https://example.com/reval1", title="Dispute Agent", company="CardCo", stage=PipelineStage.needs_review.value)
        db.add(job)
        task = ReviewTask(
            id="task-reval-1",
            job_id="j-reval-1",
            title="Question Review",
            reason_code="legal_answer_missing",
            detail="legal.work_authorization_canada needs answer",
            status="open",
        )
        db.add(task)
        ans = AnswerPolicy(key="legal.work_authorization_canada", value="Yes", source="user")
        db.add(ans)
        db.commit()

    resp = client.post("/api/review-tasks/revalidate", headers=HEADERS, json={"task_ids": ["task-reval-1"]})
    assert resp.status_code == 200
    data = resp.json()
    assert data["examined"] == 1
    assert data["resolved"] == 1
    assert data["promoted_to_ready"] == 1

    with Session() as db:
        updated_task = db.get(ReviewTask, "task-reval-1")
        assert updated_task.status == "resolved"
        updated_job = db.get(Job, "j-reval-1")
        assert updated_job.stage == PipelineStage.ready_to_apply.value


def test_claims_verification_catches_truth_guard_and_traversal(env, monkeypatch):
    Session = env["Session"]
    settings = env["settings"]

    for bad_id in ("", "../escape", "a/b", "a\\b", "job..1"):
        with pytest.raises(ValueError, match="Invalid job_id"):
            inspect_resume_artifact(bad_id, artifact_dir=settings.artifact_dir)

    with Session() as db:
        job = Job(
            id="job-tg-violation",
            source="test",
            external_id="job-tg-violation",
            url="https://example.com/job-tg-violation",
            title="Fraud Analyst",
            company="CardCo",
            location="Ottawa, ON",
            description="Fraud analyst",
            stage=PipelineStage.shortlisted.value,
        )
        db.add(job)
        db.commit()

        monkeypatch.setattr(
            "app.autonomous_material_verification.check_resume",
            lambda _doc, _profile: ["unsupported claim word 'cpa' (not in the verified facts)"],
        )
        report = verify_job_materials_claims(db, job, artifact_dir=settings.artifact_dir)
        assert report["truth_grounded"] is False
        assert report["status"] == "needs_review"
        assert report["unsupported_count"] >= 1
        assert any("cpa" in item["reason"] for item in report["unsupported_claims"])


def test_revalidation_respects_kill_switch_submission_stage_and_blacklist(env):
    Session = env["Session"]
    settings = Settings(
        _env_file=None,
        api_key=KEY,
        artifact_dir=str(env["tmp"] / "artifacts"),
        blacklisted_companies="EvilCorp",
    )

    with Session() as db:
        # 1. Kill switch engaged blocks promotion
        set_flag(db, "global_kill_switch", True, "test")
        j1 = Job(
            id="j-ks",
            source="test",
            external_id="j-ks",
            url="https://example.com/ks",
            title="Fraud Analyst",
            company="SafeCo",
            stage=PipelineStage.needs_review.value,
        )
        t1 = ReviewTask(
            id="t-ks",
            job_id="j-ks",
            title="Q",
            reason_code="legal_answer_missing",
            detail="legal.work_authorization_canada",
            status="open",
        )
        db.add_all([j1, t1, AnswerPolicy(key="legal.work_authorization_canada", value="Yes", source="user")])
        db.commit()

        out1 = revalidate_single_task(db, t1, settings=settings)
        assert out1["resolved"] is False
        assert out1["promoted_to_ready"] is False
        assert "kill switch" in out1["reason"].lower()

        set_flag(db, "global_kill_switch", False, "test")

        # 2. Already submitted application cannot be re-queued or wiped
        j2 = Job(
            id="j-sub",
            source="test",
            external_id="j-sub",
            url="https://example.com/sub",
            title="Fraud Analyst",
            company="SafeCo",
            stage=PipelineStage.submitted.value,
        )
        a2 = Application(
            id="a-sub",
            job_id="j-sub",
            stage=PipelineStage.submitted.value,
            validation_json=json.dumps({"ok": False, "blocked_fields": ["x"]}),
        )
        t2 = ReviewTask(
            id="t-sub",
            job_id="j-sub",
            application_id="a-sub",
            title="Q",
            reason_code="legal_answer_missing",
            detail="legal.work_authorization_canada",
            status="open",
        )
        db.add_all([j2, a2, t2])
        db.commit()

        out2 = revalidate_single_task(db, t2, settings=settings)
        assert out2["resolved"] is False
        assert db.get(Application, "a-sub").stage == PipelineStage.submitted.value
        assert json.loads(db.get(Application, "a-sub").validation_json)["blocked_fields"] == ["x"]

        # 3. Blacklisted company decision_review auto-rejects job + app and records detail
        j3 = Job(
            id="j-bl",
            source="test",
            external_id="j-bl",
            url="https://example.com/bl",
            title="Fraud Analyst",
            company="EvilCorp",
            stage=PipelineStage.needs_review.value,
        )
        a3 = Application(id="a-bl", job_id="j-bl", stage=PipelineStage.needs_review.value)
        t3 = ReviewTask(
            id="t-bl",
            job_id="j-bl",
            application_id="a-bl",
            title="Review",
            reason_code="decision_review",
            detail="initial",
            status="open",
        )
        db.add_all([j3, a3, t3])
        db.commit()

        batch = revalidate_open_tasks(db, settings=settings, task_ids=["t-bl"])
        assert batch["examined"] == 1
        assert batch["resolved"] == 0
        assert db.get(Job, "j-bl").stage == PipelineStage.rejected.value
        assert db.get(Application, "a-bl").stage == PipelineStage.rejected.value
        assert "Auto-rejected on revalidation" in db.get(ReviewTask, "t-bl").detail


def test_revalidation_enforces_truth_guard_materials_ready_and_persists_answers(env):
    Session = env["Session"]
    settings = env["settings"]

    with Session() as db:
        # 1. Unapproved materials block materials_review resolution
        j_mat = Job(
            id="j-mat",
            source="test",
            external_id="j-mat",
            url="https://example.com/mat",
            title="Fraud Analyst",
            company="SafeCo",
            description="Fraud analysis",
            stage=PipelineStage.needs_review.value,
        )
        a_mat = Application(id="a-mat", job_id="j-mat", stage=PipelineStage.needs_review.value)
        m_mat = ApplicationMaterial(
            id="m-mat",
            application_id="a-mat",
            job_id="j-mat",
            kind="resume",
            version=1,
            status="draft",
            content_json="{}",
            text="draft",
            content_sha256="0" * 64,
            profile_sha256="0" * 64,
        )
        t_mat = ReviewTask(
            id="t-mat",
            job_id="j-mat",
            application_id="a-mat",
            title="Materials",
            reason_code="materials_review",
            detail="draft pending",
            status="open",
        )
        db.add_all([j_mat, a_mat, m_mat, t_mat])
        db.commit()

        out_mat = revalidate_single_task(db, t_mat, settings=settings)
        assert out_mat["resolved"] is False
        assert "approval" in out_mat["reason"].lower()

        # 2. Truth Guard blocks resolving unverified CPA claim in blocked_fields
        j_cpa = Job(
            id="j-cpa",
            source="test",
            external_id="j-cpa",
            url="https://example.com/cpa",
            title="Risk Analyst",
            company="SafeCo",
            stage=PipelineStage.needs_review.value,
        )
        a_cpa = Application(
            id="a-cpa",
            job_id="j-cpa",
            stage=PipelineStage.needs_review.value,
            validation_json=json.dumps({
                "ok": False,
                "blocked_fields": [
                    {"key": "cpa_designation", "label": "Do you hold a CPA designation?", "required": True}
                ],
            }),
        )
        t_cpa = ReviewTask(
            id="t-cpa",
            job_id="j-cpa",
            application_id="a-cpa",
            title="Missing",
            reason_code="legal_answer_missing",
            detail="cpa",
            status="open",
        )
        db.add_all([j_cpa, a_cpa, t_cpa, AnswerPolicy(key="cpa_designation", value="Yes", source="user")])
        db.commit()

        out_cpa = revalidate_single_task(db, t_cpa, settings=settings)
        assert out_cpa["resolved"] is False
        assert "truth guard" in out_cpa["reason"].lower()
        assert db.get(Job, "j-cpa").stage == PipelineStage.needs_review.value

        # 3. Short key 'ca' must not substring-match 'applicant' in detail
        j_tok = Job(
            id="j-tok",
            source="test",
            external_id="j-tok",
            url="https://example.com/tok",
            title="Analyst",
            company="SafeCo",
            stage=PipelineStage.needs_review.value,
        )
        t_tok = ReviewTask(
            id="t-tok",
            job_id="j-tok",
            title="Missing",
            reason_code="legal_answer_missing",
            detail="applicant needs manual review",
            status="open",
        )
        db.add_all([j_tok, t_tok, AnswerPolicy(key="ca", value="Canada", source="user")])
        db.commit()

        out_tok = revalidate_single_task(db, t_tok, settings=settings)
        assert out_tok["resolved"] is False

        # 4. Valid blocked_field answer persists to app.answers_json and promotes cleanly
        j_ok = Job(
            id="j-ok",
            source="test",
            external_id="j-ok",
            url="https://example.com/ok",
            title="Fraud Analyst",
            company="SafeCo",
            stage=PipelineStage.needs_review.value,
        )
        a_ok = Application(
            id="a-ok",
            job_id="j-ok",
            stage=PipelineStage.needs_review.value,
            answers_json=json.dumps({"email": "test@example.com"}),
            validation_json=json.dumps({
                "ok": False,
                "blocked_fields": [
                    {
                        "key": "work_auth_ca",
                        "label": "Are you legally authorized to work in Canada?",
                        "options": ["Yes", "No"],
                        "required": True,
                    }
                ],
            }),
        )
        t_ok = ReviewTask(
            id="t-ok",
            job_id="j-ok",
            application_id="a-ok",
            title="Auth",
            reason_code="legal_answer_missing",
            detail="work_auth_ca",
            status="open",
        )
        db.add_all([j_ok, a_ok, t_ok, AnswerPolicy(key="work_auth_ca", value="Yes", source="user")])
        db.commit()

        out_ok = revalidate_single_task(db, t_ok, settings=settings)
        assert out_ok["resolved"] is True
        assert out_ok["promoted_to_ready"] is True
        refreshed_app = db.get(Application, "a-ok")
        assert json.loads(refreshed_app.answers_json)["work_auth_ca"] == "Yes"
        assert json.loads(refreshed_app.validation_json)["ok"] is True


def test_default_artifact_dir_consistency():
    from types import SimpleNamespace

    from app.config import DEFAULT_ARTIFACT_DIR, Settings
    from app.main import _resolve_job_artifact_dir

    assert Settings(_env_file=None).artifact_dir == DEFAULT_ARTIFACT_DIR
    resolved = _resolve_job_artifact_dir(SimpleNamespace(artifact_dir=None), "job-123")
    assert resolved == (Path(DEFAULT_ARTIFACT_DIR).resolve() / "job_job-123")


def test_revalidation_enforces_expiry_provenance_confidence_and_all_detail_keys(env):
    from datetime import UTC, datetime, timedelta

    Session = env["Session"]
    settings = env["settings"]

    with Session() as db:
        j1 = Job(
            id="j-exp",
            source="test",
            external_id="j-exp",
            url="https://example.com/exp",
            title="Fraud Analyst",
            company="SafeCo",
            stage=PipelineStage.needs_review.value,
        )
        t1 = ReviewTask(
            id="t-exp",
            job_id="j-exp",
            title="Expired",
            reason_code="legal_answer_missing",
            detail="Missing: legal.work_authorization_canada",
            status="open",
        )
        db.add_all([
            j1,
            t1,
            AnswerPolicy(
                key="legal.work_authorization_canada",
                value="Yes",
                source="user",
                sensitive=True,
                expires_at=datetime.now(UTC) - timedelta(days=1),
            ),
        ])
        db.commit()
        assert revalidate_single_task(db, t1, settings=settings)["resolved"] is False

        # Untrusted generated source on sensitive key must also fail
        row = db.query(AnswerPolicy).filter_by(key="legal.work_authorization_canada").one()
        row.expires_at = None
        row.source = "generated"
        db.commit()
        assert revalidate_single_task(db, t1, settings=settings)["resolved"] is False

        # Low confidence must also fail
        row.source = "user"
        row.confidence = 0.5
        db.commit()
        assert revalidate_single_task(db, t1, settings=settings)["resolved"] is False

        # Valid first key still fails when detail names a second unresolved key
        row.confidence = 1.0
        t1.detail = "Missing: legal.work_authorization_canada and legal.sponsorship_required"
        db.commit()
        assert revalidate_single_task(db, t1, settings=settings)["resolved"] is False

        # Resolving the second key allows revalidation to succeed
        db.add(AnswerPolicy(key="legal.sponsorship_required", value="No", source="user", sensitive=True))
        db.commit()
        out = revalidate_single_task(db, t1, settings=settings)
        assert out["resolved"] is True
        assert out["promoted_to_ready"] is True


def test_claims_verification_blocks_artifact_symlinks_and_ungrounded_empty_fact_paragraphs(env, monkeypatch):
    Session = env["Session"]
    settings = env["settings"]
    artifacts_root = Path(settings.artifact_dir)
    outside = env["tmp"] / "secret.pdf"
    outside.write_bytes(b"%PDF-SECRET")

    job_dir = artifacts_root / "job_job-sym-1"
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "tailored_resume.pdf").symlink_to(outside)

    artifact = inspect_resume_artifact("job-sym-1", artifact_dir=settings.artifact_dir)
    assert artifact["exists"] is False
    assert artifact["status"] == "not_generated"
    assert artifact["sha256"] is None

    sym_dir = artifacts_root / "job_job-sym-dir"
    sym_dir.symlink_to(env["tmp"])
    with pytest.raises(ValueError, match="Invalid job_id"):
        inspect_resume_artifact("job-sym-dir", artifact_dir=settings.artifact_dir)

    with Session() as db:
        job = Job(
            id="job-ungrounded-para",
            source="test",
            external_id="job-ungrounded-para",
            url="https://example.com/ungrounded",
            title="Fraud Analyst",
            company="SafeCo",
            location="Ottawa, ON",
            description="Fraud analysis",
            stage=PipelineStage.shortlisted.value,
        )
        db.add(job)
        db.commit()

        monkeypatch.setattr(
            "app.autonomous_material_verification.build_cover_letter",
            lambda _p, _j, _r: {
                "kind": "cover_letter",
                "name": "Alex",
                "greeting": "Dear Hiring Team,",
                "paragraphs": [
                    {"text": "I built distributed Kubernetes clusters for 10 years.", "facts": []},
                ],
                "closing": "Sincerely,",
                "signature": ["Alex"],
            },
        )
        report = verify_job_materials_claims(db, job, artifact_dir=settings.artifact_dir)
        assert report["truth_grounded"] is False
        assert report["status"] == "needs_review"
        assert any("no verified fact keys" in item["reason"] for item in report["unsupported_claims"])
