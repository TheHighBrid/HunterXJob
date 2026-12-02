"""GET /api/vault/catalog reads its candidate block from verified profile facts.

On main the block was a hardcoded literal (a real person's name, city,
languages and work authorization). These tests use a fictitious profile, so
they only pass when every candidate value comes from the database.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.config import Settings, get_settings
from app.db import Base, get_db
from app.profile import add_fact

KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}
CANDIDATE_KEYS = {"name", "location", "languages", "work_authorization"}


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


def _candidate(client: TestClient) -> dict:
    response = client.get("/api/vault/catalog", headers=HEADERS)
    assert response.status_code == 200
    candidate = response.json()["candidate"]
    assert set(candidate) == CANDIDATE_KEYS
    return candidate


def _seed(session, *, verified: bool = True) -> None:
    for field, value in (("first_name", "Jordan"), ("last_name", "Example"), ("location", "Halifax, NS")):
        add_fact(session, "contact", {"field": field, "value": value}, verified=verified)
    add_fact(session, "language", {"name": "English", "proficiency": "Native"}, verified=verified)
    add_fact(session, "language", {"name": "Spanish", "proficiency": ""}, verified=verified)
    add_fact(session, "work_authorization",
             {"country": "CA", "authorized": True, "requires_sponsorship": False, "status": "Permanent resident"},
             verified=verified)


def test_empty_profile_gives_empty_candidate(env):
    client, _ = env
    assert _candidate(client) == {"name": "", "location": "", "languages": [], "work_authorization": ""}


def test_candidate_comes_from_verified_facts(env):
    client, session_factory = env
    with session_factory() as session:
        _seed(session)
    assert _candidate(client) == {
        "name": "Jordan Example",
        "location": "Halifax, NS",
        "languages": ["English (Native)", "Spanish"],
        "work_authorization": "CA: Permanent resident without sponsorship",
    }


def test_preferred_name_wins_and_sponsorship_is_stated(env):
    client, session_factory = env
    with session_factory() as session:
        add_fact(session, "contact", {"field": "first_name", "value": "Alexandra"}, verified=True)
        add_fact(session, "contact", {"field": "preferred_name", "value": "Alex"}, verified=True)
        add_fact(session, "contact", {"field": "last_name", "value": "Sample"}, verified=True)
        add_fact(session, "work_authorization", {"country": "US", "authorized": True, "requires_sponsorship": True},
                 verified=True)
        add_fact(session, "work_authorization", {"country": "GB", "authorized": False}, verified=True)
    candidate = _candidate(client)
    assert candidate["name"] == "Alex Sample"
    assert candidate["work_authorization"] == "US: authorized, requires sponsorship / GB: not authorized"


def test_unverified_facts_never_reach_the_catalog(env):
    client, session_factory = env
    with session_factory() as session:
        _seed(session, verified=False)
    assert _candidate(client) == {"name": "", "location": "", "languages": [], "work_authorization": ""}


def test_catalog_items_are_unaffected_by_the_profile(env):
    client, session_factory = env
    before = client.get("/api/vault/catalog", headers=HEADERS).json()
    with session_factory() as session:
        _seed(session)
    after = client.get("/api/vault/catalog", headers=HEADERS).json()
    assert after["items"] == before["items"]
    assert after["catalog_size"] == before["catalog_size"] == len(after["items"])


def test_handler_has_no_literal_candidate_values():
    """The catalog handler and its helper build the block without any literal person data."""
    tree = ast.parse(Path(main.__file__).read_text(encoding="utf-8"))
    funcs = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    allowed = CANDIDATE_KEYS | {
        "candidate", "catalog_size", "items", "id", "canonical_key", "label", "category", "setup_group",
        "resolved_answer", "description", "general", "General", "Grounded profile facts", "",
        "language", "name", "proficiency", "work_authorization", "location", " / ", " (", ")",
        "suggested_answers", "/api/vault/catalog",
    }
    for name in ("get_vault_catalog", "_catalog_candidate"):
        assert name in funcs, name
        literals = {
            node.value for node in ast.walk(funcs[name])
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        literals -= {ast.get_docstring(funcs[name])}
        assert literals <= allowed, sorted(literals - allowed)


def test_work_authorization_without_country_has_no_leading_colon(env):
    client, session_factory = env
    with session_factory() as session:
        add_fact(session, "work_authorization", {"country": "CA", "authorized": True}, verified=True)
    assert main._work_authorization_label({"country": "", "authorized": True}) == "authorized"
    assert main._work_authorization_label({"authorized": True, "status": "Citizen"}) == "Citizen"
    assert main._work_authorization_label({"authorized": True, "requires_sponsorship": False}) == (
        "authorized without sponsorship"
    )
    assert _candidate(client)["work_authorization"] == "CA: authorized"
