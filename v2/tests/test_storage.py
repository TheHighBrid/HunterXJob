import os
import sqlite3
import stat
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import MetaData, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app import __version__
from app.backup import BackupError, create_backup, list_backups, prune_backups
from app.db import Base, make_engine
from app.migrations import (
    BASELINE_TABLES,
    LATEST_VERSION,
    SchemaTooNewError,
    current_version,
    pending_migrations,
    run_migrations,
)
from app.models import FeatureFlag, Job, SchemaVersion


def _engine(tmp_path: Path, name: str = "hx.db"):
    return make_engine(f"sqlite:///{tmp_path / name}")


# --- migrations ---------------------------------------------------------------

def test_fresh_database_migrates_to_latest_and_has_every_model_table(tmp_path):
    engine = _engine(tmp_path)
    assert current_version(engine) == 0
    applied = run_migrations(engine)
    assert applied == list(range(1, LATEST_VERSION + 1))
    assert current_version(engine) == LATEST_VERSION
    tables = set(inspect(engine).get_table_names())
    # A model added without a migration would be missing here.
    assert set(Base.metadata.tables) <= tables
    assert run_migrations(engine) == []


def test_pre_versioning_database_is_adopted_without_losing_data(tmp_path):
    engine = _engine(tmp_path)
    legacy = MetaData()
    for name in BASELINE_TABLES:
        Base.metadata.tables[name].to_metadata(legacy)
    legacy.create_all(engine)
    Session = sessionmaker(bind=engine)
    with Session() as db:
        db.add(Job(source="greenhouse", external_id="1", title="Fraud Analyst", company="acme", url="https://x"))
        db.commit()
    assert current_version(engine) == 0
    assert not inspect(engine).has_table("scheduler_cycles")

    seen = []
    assert run_migrations(engine, before=lambda pending: seen.append([m.version for m in pending])) == list(range(1, LATEST_VERSION + 1))
    assert seen == [list(range(1, LATEST_VERSION + 1))]
    assert inspect(engine).has_table("scheduler_cycles")
    assert inspect(engine).has_table("setting_overrides")
    assert inspect(engine).has_table("profile_facts")
    assert inspect(engine).has_table("application_materials")
    assert inspect(engine).has_table("agent_versions")
    assert inspect(engine).has_table("kernel_runs")
    with Session() as db:
        assert db.execute(select(Job.title)).scalar_one() == "Fraud Analyst"
        assert [row.version for row in db.execute(select(SchemaVersion)).scalars()] == list(range(1, LATEST_VERSION + 1))


_V4_JOBS = """
CREATE TABLE jobs (
    id VARCHAR PRIMARY KEY, source VARCHAR(50), external_id VARCHAR(255), title VARCHAR(255), company VARCHAR(255),
    location VARCHAR(255), remote BOOLEAN, url TEXT, description TEXT, stage VARCHAR(50), eligible BOOLEAN,
    eligibility_reason TEXT, deterministic_score FLOAT, ai_score FLOAT, final_score FLOAT, platform VARCHAR(50),
    liveness VARCHAR(20), discovered_at DATETIME, updated_at DATETIME,
    CONSTRAINT uq_job_source_external UNIQUE (source, external_id)
)
"""


def test_v4_jobs_table_gains_identity_columns_and_backfilled_canonical_ids(tmp_path):
    engine = _engine(tmp_path)
    with engine.begin() as connection:
        connection.execute(text(_V4_JOBS))
        connection.execute(text(
            "INSERT INTO jobs (id, source, external_id, title, company, url, stage) VALUES "
            "('a', 'greenhouse', '123', 'Fraud Analyst', 'AcmeBoard', 'https://x', 'scored'), "
            "('b', 'manual', 'm-1', 'KYC Analyst', 'Acme', 'https://y', 'scored')"
        ))
    others = [table for name, table in Base.metadata.tables.items() if name != "jobs"]
    Base.metadata.create_all(engine, tables=others)
    with engine.begin() as connection:
        for version in (1, 2, 3, 4):
            connection.execute(
                text("INSERT INTO schema_version (version, description, applied_at) VALUES (:version, :description, '2026-01-01')"),
                {"version": version, "description": f"v{version}"},
            )
    assert run_migrations(engine) == [5, 6, 7, 8, 9]
    columns = {column["name"] for column in inspect(engine).get_columns("jobs")}
    assert {"canonical_id", "board", "duplicate_of_id", "liveness_next_check_at", "closed_at"} <= columns
    with engine.connect() as connection:
        rows = dict(connection.execute(text("SELECT id, canonical_id FROM jobs")).all())
    assert rows == {"a": "greenhouse:acmeboard:123", "b": "manual:m-1"}


def test_before_hook_not_called_when_up_to_date(tmp_path):
    engine = _engine(tmp_path)
    run_migrations(engine)
    calls = []
    run_migrations(engine, before=calls.append)
    assert calls == []


def test_newer_schema_is_refused(tmp_path):
    engine = _engine(tmp_path)
    run_migrations(engine)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO schema_version (version, description, applied_at) VALUES (999, 'future', '2030-01-01')"))
    with pytest.raises(SchemaTooNewError):
        pending_migrations(engine)


def test_file_databases_use_wal(tmp_path):
    engine = _engine(tmp_path)
    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA journal_mode")).scalar() == "wal"


# --- backups ------------------------------------------------------------------

def _seeded_db(tmp_path: Path) -> Path:
    engine = _engine(tmp_path)
    run_migrations(engine)
    with sessionmaker(bind=engine)() as db:
        db.add(FeatureFlag(key="global_kill_switch", enabled=True, note="seed"))
        db.commit()
    engine.dispose()
    return tmp_path / "hx.db"


def test_backup_is_consistent_private_and_restorable(tmp_path):
    database = _seeded_db(tmp_path)
    result = create_backup(database, tmp_path / "backups", retention=3)
    assert result.path.exists() and result.path.name.startswith("hunterxjob-v2-")
    assert stat.S_IMODE(os.stat(result.path).st_mode) == 0o600
    with sqlite3.connect(result.path) as copy:
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert copy.execute("SELECT enabled FROM feature_flags WHERE key='global_kill_switch'").fetchone()[0] == 1
        assert copy.execute("SELECT max(version) FROM schema_version").fetchone()[0] == LATEST_VERSION
    assert not list((tmp_path / "backups").glob("*.partial"))


def test_backup_retention_keeps_newest(tmp_path):
    database = _seeded_db(tmp_path)
    start = datetime(2026, 10, 1, tzinfo=UTC)
    paths = [create_backup(database, tmp_path / "b", retention=2, now=start + timedelta(hours=i)).path for i in range(4)]
    assert list_backups(tmp_path / "b") == paths[-2:]
    (tmp_path / "b" / "unrelated.db").write_text("keep me")
    assert prune_backups(tmp_path / "b", 1) == [paths[-2]]
    assert (tmp_path / "b" / "unrelated.db").exists()


def test_backup_errors(tmp_path):
    with pytest.raises(BackupError):
        create_backup(tmp_path / "missing.db", tmp_path / "b", retention=2)
    with pytest.raises(BackupError):
        prune_backups(tmp_path, 0)


def test_cli_backup_command(tmp_path, monkeypatch, capsys):
    from app import cli
    from app.config import Settings

    database = _seeded_db(tmp_path)
    settings = Settings(_env_file=None, database_path=str(database), backup_dir=str(tmp_path / "cli"), backup_retention=5)
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert cli.main(["backup", "--keep", "1"]) == 0
    assert cli.main(["backup", "--keep", "1"]) == 0
    assert len(list_backups(tmp_path / "cli")) == 1
    assert "backup written" in capsys.readouterr().out


# --- version ------------------------------------------------------------------

def test_version_has_a_single_source():
    from app.main import app

    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in pyproject["project"]
    assert "version" in pyproject["project"]["dynamic"]
    assert pyproject["tool"]["setuptools"]["dynamic"]["version"] == {"attr": "app.__version__"}
    assert app.version == __version__


def test_installed_metadata_matches_the_package_version():
    from importlib.metadata import version

    assert version("hunterxjob-v2") == __version__


def test_v8_tables_and_action_queue_column_mapping(tmp_path):
    from app.models import ActionQueue, ApplicationQuestionAudit, GeneratedReport, PortalAccountEvent

    engine = _engine(tmp_path)
    run_migrations(engine)
    tables = set(inspect(engine).get_table_names())
    assert {"application_attempts", "cross_post_aliases", "failure_clusters", "circuit_breakers", "job_cursors", "action_queue"} <= tables
    assert {"application_question_audits", "portal_account_events", "generated_reports"} <= tables
    action_cols = {c["name"] for c in inspect(engine).get_columns("action_queue")}
    assert "metadata" in action_cols
    with sessionmaker(bind=engine)() as db:
        row = ActionQueue(action_key="k1", action_type="mfa", portal="ashby", metadata_json='{"step":"otp"}')
        db.add(row)
        db.commit()
        loaded = db.get(ActionQueue, row.id)
        assert loaded is not None and loaded.metadata_json == '{"step":"otp"}'
        # Verify new v9 tables can be used
        audit = ApplicationQuestionAudit(job_id="job-1", application_id="app-1", platform="greenhouse",
                                         field_key="test", question_label="Test", control_type="text",
                                         required=False, answer_value="value", answer_source="vault",
                                         truth_guard_status="pass", dom_verified=True, wizard_step=1)
        db.add(audit)
        portal_event = PortalAccountEvent(portal_key="greenhouse", action="logged_in",
                                          credential_ref_id="ref123", handoff_reason=None,
                                          profile_completed=True, resume_uploaded=True)
        db.add(portal_event)
        gen_report = GeneratedReport(period_type="daily", period_start=datetime.now(UTC),
                                     period_end=datetime.now(UTC), metrics_json="{}")
        db.add(gen_report)
        db.commit()
        assert db.get(ApplicationQuestionAudit, audit.id) is not None
        assert db.get(PortalAccountEvent, portal_event.id) is not None
        assert db.get(GeneratedReport, gen_report.id) is not None


def test_backup_replaces_preexisting_partial_symlink_safely(tmp_path):
    from app.backup import BACKUP_PREFIX, BACKUP_SUFFIX

    database = _seeded_db(tmp_path)
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    victim = tmp_path / "victim.txt"
    victim.write_text("do-not-overwrite", encoding="utf-8")
    now = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    stamp = now.strftime("%Y%m%dT%H%M%S%fZ")
    partial_symlink = backup_dir / f"{BACKUP_PREFIX}{stamp}{BACKUP_SUFFIX}.partial"
    partial_symlink.symlink_to(victim)

    result = create_backup(database, backup_dir, retention=2, now=now)
    assert result.path.is_file()
    assert victim.read_text(encoding="utf-8") == "do-not-overwrite"


def test_backup_rejects_symlink_database_and_backup_dir(tmp_path):
    database = _seeded_db(tmp_path)
    sym_db = tmp_path / "sym.db"
    sym_db.symlink_to(database)
    with pytest.raises(BackupError, match="symlink"):
        create_backup(sym_db, tmp_path / "backups", retention=2)

    real_dir = tmp_path / "real_backups"
    real_dir.mkdir()
    sym_dir = tmp_path / "sym_backups"
    sym_dir.symlink_to(real_dir)
    with pytest.raises(BackupError, match="symlink"):
        create_backup(database, sym_dir, retention=2)
    with pytest.raises(BackupError, match="symlink"):
        prune_backups(sym_dir, 1)

