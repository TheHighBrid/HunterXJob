"""GET /api/diagnostics/export must not write the tracked certification dossier."""

from __future__ import annotations

import hashlib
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

    A call without output_path would fall back to the tracked evidence file, so the
    spy redirects that case into tmp_path: the test fails without ever dirtying the repo.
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


def test_export_writes_dossier_to_scratch_dir_not_tracked_evidence(client, build_calls):
    before = _digest(TRACKED_DOSSIER)

    res = client.get("/api/diagnostics/export", headers=HEADERS)

    assert res.status_code == 200
    assert res.json()["certification_dossier_summary"]["status"] != "unavailable"
    assert len(build_calls) == 1
    requested = build_calls[0]["output_path"]
    assert requested is not None, "export fell back to the tracked evidence dossier"
    requested = Path(requested).resolve()
    assert requested != TRACKED_DOSSIER
    assert requested.is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert not requested.exists(), "scratch dossier should be removed after the request"
    assert _digest(TRACKED_DOSSIER) == before


def test_export_still_reports_posture_and_locked_live_submission(client, build_calls):
    data = client.get("/api/diagnostics/export", headers=HEADERS).json()

    assert data["posture"]["live_submission_locked"] is True
    assert data["posture"]["allow_live_submission"] is False
    assert {"status", "dossier_digest", "milestones"} <= set(data["certification_dossier_summary"])
