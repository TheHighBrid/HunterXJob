"""No owner identity is baked into the dashboard, dossier, autofill or catalog code.

Identity (name, email, phone, city) must come from verified profile facts, or
be empty / go to review when a fact is missing. The source scan compares
SHA-256 digests of words, so this test never spells out the identity it guards.
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import autofill_api, certification_system, dashboard_template, main
from app.config import Settings, get_settings
from app.db import Base, get_db
from app.models import Job
from app.profile import add_fact

KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}
SCANNED = (autofill_api, certification_system, dashboard_template, main)
# sha256 of the owner's lowercased first name, last name and phone digits.
FORBIDDEN_DIGESTS = {
    "575e500ddb529cc2e5b14dd6e7feb389a8b6e0d7c2b162b6bf31831c64d23592",
    "453b92945d1e7f70a84b50cd424669050a906f73c199a77301c76534f5f9adb5",
    "9dc27bb56467eb2baccc49fd091af25045e6da24ef63f653e704fc787bb733cc",
}


def _string_literals(module) -> list[str]:
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    return [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)]


def _tokens(text: str) -> set[str]:
    words = set(re.findall(r"[a-z]+", text.lower()))
    digits = re.sub(r"\D", "", text)
    return words | ({digits} if digits else set()) | set(re.findall(r"\d{10}", re.sub(r"[\s().-]", "", text)))


@pytest.mark.parametrize("module", SCANNED, ids=lambda m: m.__name__)
def test_no_owner_identity_literal_in_source(module):
    hits = []
    for literal in _string_literals(module):
        if any(hashlib.sha256(tok.encode()).hexdigest() in FORBIDDEN_DIGESTS for tok in _tokens(literal)):
            hits.append(literal[:40])
    assert hits == [], f"{module.__name__} still bakes in owner identity: {hits}"


@pytest.fixture
def env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    settings = Settings(_env_file=None, api_key=KEY)

    def _get_db():
        with session_factory() as session:
            yield session

    main.app.dependency_overrides[get_settings] = lambda: settings
    main.app.dependency_overrides[get_db] = _get_db
    yield TestClient(main.app, client=("127.0.0.1", 50000)), session_factory
    main.app.dependency_overrides.clear()


CONTACT_FIELDS = [
    {"id": "f1", "label": "First Name"},
    {"id": "f2", "label": "Last Name"},
    {"id": "f3", "label": "Email"},
    {"id": "f4", "label": "Phone"},
]


def _evaluate(client):
    res = client.post("/api/autofill/evaluate", headers=HEADERS, json={"fields": CONTACT_FIELDS})
    assert res.status_code == 200
    return res.json()


def test_autofill_missing_contact_goes_to_review_not_planned(env):
    client, _ = env
    body = _evaluate(client)
    assert body["fields_matched"] == 0
    for answer in body["answers"]:
        assert answer["value"] is None, answer
        assert answer["source"] == "unmatched"
        assert answer["confidence"] == 0.0
        assert answer["review_required"] is True


def test_autofill_uses_verified_contact_facts(env):
    client, session_factory = env
    with session_factory() as session:
        for field, value in (("first_name", "Jordan"), ("last_name", "Example"),
                             ("email", "jordan@example.com"), ("phone", "+1 902 555 0100")):
            add_fact(session, "contact", {"field": field, "value": value}, verified=True)
    body = _evaluate(client)
    assert body["fields_matched"] == 4
    got = {a["field_id"]: (a["value"], a["source"], a["review_required"]) for a in body["answers"]}
    assert got == {
        "f1": ("Jordan", "verified_profile:first_name", False),
        "f2": ("Example", "verified_profile:last_name", False),
        "f3": ("jordan@example.com", "verified_profile:email", False),
        "f4": ("+1 902 555 0100", "verified_profile:phone", False),
    }


def test_autofill_ignores_unverified_contact_facts(env):
    client, session_factory = env
    with session_factory() as session:
        add_fact(session, "contact", {"field": "first_name", "value": "Jordan"}, verified=False)
    body = _evaluate(client)
    assert body["answers"][0]["value"] is None
    assert body["answers"][0]["review_required"] is True


def test_logged_application_has_no_invented_location(env):
    client, session_factory = env
    res = client.post("/api/autofill/log-application", headers=HEADERS, json={
        "title": "Analyst", "company": "Acme", "url": "https://jobs.example.com/acme/1",
    })
    assert res.status_code == 200
    with session_factory() as session:
        job = session.execute(select(Job).where(Job.id == res.json()["job_id"])).scalar_one()
    assert job.location == ""


def test_dossier_candidate_defaults_to_empty():
    default = inspect.signature(certification_system.build_certification_dossier).parameters["candidate_name"].default
    assert default == ""


def test_dossier_get_rebuild_uses_verified_name(env, tmp_path, monkeypatch):
    client, session_factory = env
    with session_factory() as session:
        add_fact(session, "contact", {"field": "first_name", "value": "Jordan"}, verified=True)
        add_fact(session, "contact", {"field": "last_name", "value": "Example"}, verified=True)
    monkeypatch.setattr(certification_system, "DEFAULT_DOSSIER_PATH", tmp_path / "missing.json")
    calls = []
    real_build = certification_system.build_certification_dossier

    def _spy(*args, **kwargs):
        calls.append(kwargs.get("candidate_name"))
        kwargs["output_path"] = tmp_path / "rebuilt.json"
        return real_build(*args, **kwargs)

    monkeypatch.setattr(certification_system, "build_certification_dossier", _spy)
    res = client.get("/api/certification/dossier", headers=HEADERS)
    assert res.status_code == 200
    assert calls == ["Jordan Example"]
    assert res.json()["candidate"] == "Jordan Example"


def test_dashboard_banner_is_filled_from_catalog_candidate():
    html = dashboard_template.get_dashboard_html()
    for element_id in ("vault-name", "vault-location", "vault-work-auth", "vault-languages"):
        assert f'id="{element_id}"' in html
        assert f"setText('{element_id}'" in html
    assert "data.candidate" in html

