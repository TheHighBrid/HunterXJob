"""GET /api/certification/dossier must never write the tracked certification dossier."""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import certification_system, main
from app.config import Settings, get_settings
from app.db import Base, get_db

KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}
TRACKED_DOSSIER = Path(certification_system.DEFAULT_DOSSIER_PATH).resolve()


def _digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine)
    settings = Settings(_env_file=None, api_key=KEY)

    def _get_db():
        with session_factory() as session:
            yield session

    main.app.dependency_overrides[get_settings] = lambda: settings
    main.app.dependency_overrides[get_db] = _get_db
    yield TestClient(main.app, client=("127.0.0.1", 50000))
    main.app.dependency_overrides.clear()


@pytest.fixture
def build_calls(tmp_path, monkeypatch):
    """Record where the endpoint asks the dossier to be written.

    build_certification_dossier's default output_path is bound to the tracked evidence
    file, so a call without output_path is redirected into tmp_path: the test fails
    without ever dirtying the repo.
    """
    calls: list[dict[str, object]] = []
    real_build = certification_system.build_certification_dossier

    def _spy(*args, **kwargs):
        requested = kwargs.get("output_path")
        calls.append({"output_path": requested})
        if requested is None or Path(requested).resolve() == TRACKED_DOSSIER:
            kwargs["output_path"] = tmp_path / "redirected-dossier.json"
        return real_build(*args, **kwargs)

    monkeypatch.setattr(certification_system, "build_certification_dossier", _spy)
    return calls


@pytest.fixture
def stored_path(tmp_path, monkeypatch):
    """Point the endpoint's stored-dossier lookup at a path the test controls."""
    path = tmp_path / "stored" / "hunterx-certification-dossier.json"
    monkeypatch.setattr(certification_system, "DEFAULT_DOSSIER_PATH", path)
    return path


def _assert_rebuilt_in_scratch(res, build_calls, stored_path, before):
    assert res.status_code == 200
    assert "overall_certification_status" in res.json()
    assert len(build_calls) == 1
    requested = build_calls[0]["output_path"]
    assert requested is not None, "GET fell back to writing the tracked evidence dossier"
    requested = Path(requested).resolve()
    assert requested != TRACKED_DOSSIER
    assert requested.is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert not requested.exists(), "scratch dossier should be removed after the request"
    assert _digest(TRACKED_DOSSIER) == before


def test_missing_stored_dossier_rebuilds_in_scratch_dir(client, build_calls, stored_path):
    before = _digest(TRACKED_DOSSIER)

    res = client.get("/api/certification/dossier", headers=HEADERS)

    _assert_rebuilt_in_scratch(res, build_calls, stored_path, before)
    assert not stored_path.exists(), "a read-only GET must not create the stored dossier"


def test_unreadable_stored_dossier_rebuilds_without_overwriting(client, build_calls, stored_path):
    stored_path.parent.mkdir(parents=True)
    stored_path.write_text("{not json", encoding="utf-8")
    before = _digest(TRACKED_DOSSIER)

    res = client.get("/api/certification/dossier", headers=HEADERS)

    _assert_rebuilt_in_scratch(res, build_calls, stored_path, before)
    assert stored_path.read_text(encoding="utf-8") == "{not json"


def test_readable_stored_dossier_is_returned_without_rebuilding(client, build_calls, stored_path):
    stored = {"overall_certification_status": "IN_PROGRESS", "marker": "stored"}
    stored_path.parent.mkdir(parents=True)
    stored_path.write_text(json.dumps(stored), encoding="utf-8")

    res = client.get("/api/certification/dossier", headers=HEADERS)

    assert res.status_code == 200
    assert res.json() == stored
    assert build_calls == []
