"""Tests for the HunterXJob Autofill Extension API and portable bundle."""
from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path

import pytest
from profile_helpers import load_example_profile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.testclient import TestClient

from app.config import Settings, get_settings
from app.db import Base, get_db
from app.main import app
from app.models import AnswerPolicy

KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}


@pytest.fixture
def client_env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    settings = Settings(_env_file=None, api_key=KEY)

    with Session() as session:
        load_example_profile(session, verified=True)
        session.add(AnswerPolicy(
            key="salary_expectation",
            value="60000",
            source="user",
            scope="global",
            confidence=1.0,
        ))
        session.add(AnswerPolicy(
            key="work_authorization_CA",
            value="Yes",
            source="user",
            scope="global",
            confidence=1.0,
        ))
        session.commit()

    def _get_db():
        with Session() as session:
            yield session

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app, client=("127.0.0.1", 50000))
    app.dependency_overrides.clear()


def test_autofill_bundle_endpoint(client_env):
    """Verify that /api/autofill/bundle returns full candidate facts and answer vault policies."""
    response = client_env.get("/api/autofill/bundle", headers=HEADERS)
    assert response.status_code == 200
    data = response.json()

    assert "profile" in data
    assert "vault" in data
    assert "version" in data

    profile = data["profile"]
    assert "contact" in profile
    assert profile["contact"]["first_name"]
    assert profile["contact"]["email"]

    vault = data["vault"]
    assert "salary_expectation" in vault
    assert "work_authorization_CA" in vault
    assert vault["work_authorization_CA"]["value"] == "Yes"


def test_autofill_evaluate_endpoint(client_env):
    """Verify field evaluation on common job application questions."""
    payload = {
        "url": "https://jobs.gc.ca/apply/123",
        "platform": "gc_jobs",
        "fields": [
            {
                "id": "fname",
                "name": "firstName",
                "label": "First Name",
                "control_type": "text",
                "options": [],
            },
            {
                "id": "work_auth",
                "name": "work_auth",
                "label": "Are you legally authorized to work in Canada?",
                "control_type": "radio",
                "options": ["Yes", "No"],
            },
            {
                "id": "unknown_field",
                "name": "random_question",
                "label": "What is your favorite astronomy telescope model?",
                "control_type": "text",
                "options": [],
            },
        ],
    }

    response = client_env.post("/api/autofill/evaluate", json=payload, headers=HEADERS)
    assert response.status_code == 200
    result = response.json()

    assert result["fields_evaluated"] == 3
    assert result["fields_matched"] >= 2

    answers = {a["field_id"]: a for a in result["answers"]}

    # First name
    assert answers["fname"]["value"]
    assert "verified_profile" in answers["fname"]["source"]

    # Work Auth in Canada
    assert answers["work_auth"]["value"] == "Yes"
    assert answers["work_auth"]["matched_option"] == "Yes"

    # Unknown field requires review
    assert answers["unknown_field"]["review_required"] is True


def test_autofill_log_application(client_env):
    """Verify that applied jobs can be logged to the SQLite database via the extension."""
    payload = {
        "title": "AML Investigator",
        "company": "Bank of Canada",
        "url": "https://careers.bankofcanada.ca/job/101",
        "platform": "generic",
        "location": "Ottawa, ON",
        "fields_filled_count": 12,
        "notes": "Reviewed and submitted via HunterXJob Portable Extension",
    }

    response = client_env.post("/api/autofill/log-application", json=payload, headers=HEADERS)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "logged"
    assert data["already_logged"] is False
    assert "job_id" in data
    assert "application_id" in data

    # Re-logging the exact same URL is idempotent
    dup = client_env.post("/api/autofill/log-application", json=payload, headers=HEADERS)
    assert dup.status_code == 200
    assert dup.json()["job_id"] == data["job_id"]
    assert dup.json()["already_logged"] is True


def test_autofill_evaluate_skips_file_inputs(client_env):
    payload = {
        "url": "https://boards.greenhouse.io/acme/jobs/123",
        "platform": "greenhouse",
        "fields": [
            {"id": "resume", "name": "resume", "label": "Resume / CV", "control_type": "file", "options": []},
            {"id": "salary", "name": "salary_expectation", "label": "Salary expectation", "control_type": "text", "options": []},
        ],
    }
    res = client_env.post("/api/autofill/evaluate", json=payload, headers=HEADERS)
    assert res.status_code == 200
    answers = {a["field_id"]: a for a in res.json()["answers"]}
    assert answers["resume"]["value"] is None
    assert answers["resume"]["source"] == "file_input_skipped"
    assert answers["salary"]["value"] == "60000"


def test_autofill_log_application_validates_url_and_avoids_query_collisions(client_env):
    bad = client_env.post(
        "/api/autofill/log-application",
        json={"title": "Bad", "company": "Acme", "url": "javascript:alert(1)"},
        headers=HEADERS,
    )
    assert bad.status_code == 422

    r1 = client_env.post(
        "/api/autofill/log-application",
        json={
            "title": "Fraud Analyst",
            "company": "Acme",
            "url": "https://example.com/very/long/careers/application/portal/route?gh_jid=1001",
        },
        headers=HEADERS,
    )
    r2 = client_env.post(
        "/api/autofill/log-application",
        json={
            "title": "Risk Manager",
            "company": "Acme",
            "url": "https://example.com/very/long/careers/application/portal/route?gh_jid=2002",
        },
        headers=HEADERS,
    )
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["job_id"] != r2.json()["job_id"]


def test_autofill_evaluate_skips_third_party_contact_and_enforces_truth_guard(client_env):
    # Inject a toxic consent fallback and an unverified CPA claim in AnswerPolicy via direct DB access
    from app.models import AnswerPolicy as APModel

    # Reuse the overridden DB session from client_env
    get_db_override = app.dependency_overrides[get_db]
    gen = get_db_override()
    db = next(gen)
    try:
        db.add(APModel(key="terms_consent", value="Yes", source="user", scope="global", confidence=1.0))
        db.add(APModel(key="cpa_designation", value="Yes", source="user", scope="global", confidence=1.0))
        db.commit()
    finally:
        with contextlib.suppress(StopIteration):
            next(gen)

    payload = {
        "url": "https://boards.greenhouse.io/acme/jobs/123",
        "platform": "greenhouse",
        "fields": [
            {"id": "sup_fname", "name": "first_name", "label": "Supervisor First Name", "control_type": "text", "options": []},
            {"id": "ref_email", "name": "email", "label": "Reference Email Address", "control_type": "email", "options": []},
            {"id": "comp_web", "name": "website", "label": "Company Website", "control_type": "url", "options": []},
            {"id": "criminal", "name": "terms_consent", "label": "Have you ever been convicted of a felony?", "control_type": "radio", "options": ["Yes", "No"]},
            {"id": "cpa_q", "name": "cpa_designation", "label": "Do you hold an active CPA designation?", "control_type": "radio", "options": ["Yes", "No"]},
        ],
    }
    res = client_env.post("/api/autofill/evaluate", json=payload, headers=HEADERS)
    assert res.status_code == 200
    answers = {a["field_id"]: a for a in res.json()["answers"]}

    assert answers["sup_fname"]["value"] is None
    assert answers["ref_email"]["value"] is None
    assert answers["comp_web"]["value"] is None
    assert answers["criminal"]["value"] is None
    assert answers["cpa_q"]["value"] == "No"
    assert answers["cpa_q"]["matched_option"] == "No"
    assert answers["cpa_q"]["source"].startswith("truth_guard:")
    assert answers["cpa_q"]["review_required"] is True


def test_autofill_evaluate_and_log_application_reject_unsafe_inputs(client_env):
    for bad_url in ("javascript:alert(1)", "https://user:secret@example.com/job/1", "not-a-url"):
        res = client_env.post(
            "/api/autofill/evaluate",
            json={"url": bad_url, "fields": []},
            headers=HEADERS,
        )
        assert res.status_code == 422

    too_many = client_env.post(
        "/api/autofill/evaluate",
        json={
            "url": "https://boards.greenhouse.io/acme/jobs/123",
            "fields": [{"id": f"f{i}", "label": f"Field {i}"} for i in range(501)],
        },
        headers=HEADERS,
    )
    assert too_many.status_code == 422

    for bad_log in (
        {"title": "   ", "company": "Acme", "url": "https://example.com/job/1"},
        {"title": "Analyst", "company": "", "url": "https://example.com/job/1"},
        {"title": "Analyst", "company": "Acme", "url": "https://example.com/job/1", "fields_filled_count": -1},
        {"title": "Analyst", "company": "Acme", "url": "https://user:secret@example.com/job/1"},
    ):
        res = client_env.post("/api/autofill/log-application", json=bad_log, headers=HEADERS)
        assert res.status_code == 422


_LOCAL_EXTENSION_PROFILE = Path(__file__).resolve().parent.parent.parent / "extension" / "data" / "default_profile.json"


@pytest.mark.skipif(
    os.environ.get("HUNTERX_LOCAL_EVIDENCE") != "1" and not _LOCAL_EXTENSION_PROFILE.is_file(),
    reason="Mac-only: needs the owner's gitignored extension/data/default_profile.json (personal data, not in git)",
)
def test_bundled_extension_integrity():
    """Verify that extension manifest and data bundles exist and are well-formed."""
    ext_dir = Path(__file__).resolve().parent.parent.parent / "extension"
    assert ext_dir.exists(), "extension directory must exist"

    manifest_path = ext_dir / "manifest.json"
    assert manifest_path.exists()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert "commands" in manifest
    assert "autofill-active-form" in manifest["commands"]

    # Check default bundled profile
    profile_path = ext_dir / "data" / "default_profile.json"
    assert profile_path.exists()
    pdata = json.loads(profile_path.read_text(encoding="utf-8"))
    assert "contact" in pdata
    assert pdata["contact"]["email"] == "mohamed@melato.ca"

    # Check default bundled vault
    vault_path = ext_dir / "data" / "default_vault.json"
    assert vault_path.exists()
    vdata = json.loads(vault_path.read_text(encoding="utf-8"))
    assert len(vdata) >= 50


def test_autofill_bundle_and_evaluate_enforce_expiry_confidence_and_contact_controls(client_env):
    from datetime import UTC, datetime, timedelta

    get_db_override = app.dependency_overrides[get_db]
    gen = get_db_override()
    db = next(gen)
    try:
        db.add(
            AnswerPolicy(
                key="expired_policy_key",
                value="OldValue",
                source="user",
                scope="global",
                confidence=1.0,
                expires_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
        db.add(
            AnswerPolicy(
                key="sponsorship",
                value="No",
                source="generated",
                scope="global",
                confidence=1.0,
                sensitive=True,
            )
        )
        db.add(
            AnswerPolicy(
                key="hear_about_us",
                value="LinkedIn",
                source="user",
                scope="global",
                confidence=0.6,
            )
        )
        db.commit()
    finally:
        with contextlib.suppress(StopIteration):
            next(gen)

    bundle = client_env.get("/api/autofill/bundle", headers=HEADERS)
    assert bundle.status_code == 200
    vault_keys = bundle.json()["vault"]
    assert "expired_policy_key" not in vault_keys
    assert "sponsorship" not in vault_keys
    assert "hear_about_us" in vault_keys

    res = client_env.post(
        "/api/autofill/evaluate",
        json={
            "url": "https://boards.greenhouse.io/acme/jobs/123",
            "platform": "greenhouse",
            "fields": [
                {
                    "id": "email_consent",
                    "name": "email_consent",
                    "label": "Do you consent to receive email updates?",
                    "control_type": "checkbox",
                    "options": ["Yes", "No"],
                },
                {
                    "id": "recruiter_email",
                    "name": "email",
                    "label": "Recruiter Email",
                    "control_type": "email",
                    "options": [],
                },
                {
                    "id": "source_field",
                    "name": "hear_about_us",
                    "label": "How did you hear about us?",
                    "control_type": "text",
                    "options": [],
                },
            ],
        },
        headers=HEADERS,
    )
    assert res.status_code == 200
    answers = {a["field_id"]: a for a in res.json()["answers"]}
    assert answers["email_consent"]["value"] is None
    assert answers["recruiter_email"]["value"] is None
    assert answers["source_field"]["value"] == "LinkedIn"
    assert answers["source_field"]["confidence"] == pytest.approx(0.6)
    assert answers["source_field"]["review_required"] is True
