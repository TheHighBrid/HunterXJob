"""Versioned SQLite schema migrations.

Each migration has an integer version and is applied once, in order, inside a
transaction; the ``schema_version`` table records what has been applied. A
database created before versioning existed is adopted by the baseline
migration (its tables already exist, so creating them is a no-op).

To change the schema: add a model change *and* a new ``Migration`` with the
next version number. Never edit or renumber a released migration.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Connection, Engine, inspect, select, text

from app.db import Base

BASELINE_TABLES = (
    "jobs",
    "applications",
    "pipeline_events",
    "answer_policies",
    "review_tasks",
    "submission_evidence",
    "feature_flags",
)


class SchemaTooNewError(RuntimeError):
    """The database was written by a newer HunterXJob than the running code."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    description: str
    apply: Callable[[Connection], None]


def _create_tables(*names: str) -> Callable[[Connection], None]:
    def apply(connection: Connection) -> None:
        tables = [Base.metadata.tables[name] for name in names]
        Base.metadata.create_all(connection, tables=tables, checkfirst=True)

    return apply


_JOB_COLUMNS_V5 = (
    "board", "canonical_id", "dedup_key", "description_hash", "description_simhash", "duplicate_of_id",
    "last_seen_at", "liveness_reason", "liveness_checked_at", "liveness_failures", "liveness_next_check_at", "closed_at",
)


def _discovery_identity(connection: Connection) -> None:
    """v5: canonical job identity, duplicate links and liveness evidence."""
    _create_tables("job_links", "liveness_checks")(connection)
    jobs = Base.metadata.tables["jobs"]
    existing = {column["name"] for column in inspect(connection).get_columns("jobs")}
    for name in _JOB_COLUMNS_V5:
        if name in existing:
            continue
        column_type = jobs.c[name].type.compile(dialect=connection.dialect)
        # Column names come from the constant _JOB_COLUMNS_V5 and types from the ORM model.
        connection.exec_driver_sql(f'ALTER TABLE jobs ADD COLUMN "{name}" {column_type}')
    for index in jobs.indexes:
        if any(column.name in _JOB_COLUMNS_V5 for column in index.columns):
            index.create(connection, checkfirst=True)
    # Existing Greenhouse/Lever rows stored the board token in ``company``.
    connection.execute(text(
        "UPDATE jobs SET board = lower(company), canonical_id = source || ':' || lower(company) || ':' || external_id "
        "WHERE canonical_id IS NULL AND source IN ('greenhouse', 'lever', 'ashby')"
    ))
    connection.execute(text(
        "UPDATE jobs SET canonical_id = source || ':' || external_id WHERE canonical_id IS NULL"
    ))
    connection.execute(text("UPDATE jobs SET liveness_failures = 0 WHERE liveness_failures IS NULL"))


KERNEL_TABLES = (
    "agent_versions",
    "kernel_runs",
    "kernel_traces",
    "kernel_evaluations",
    "kernel_defects",
    "kernel_improvement_jobs",
    "kernel_promotions",
)

_ANSWER_POLICY_V7_COLUMNS = (
    "version", "verification_date", "expires_at", "sensitivity_level",
    "source_fact_ids", "en_label", "fr_label", "value_type",
)

_MIGRATION_V7_TABLES = (
    "application_attempts",
    "cross_post_aliases",
)


def _answer_policy_v7(connection: Connection) -> None:
    """v7a: extend AnswerPolicy with versioning, expiry, sensitivity, EN/FR aliases, fact IDs."""
    jobs = Base.metadata.tables["answer_policies"]
    existing = {column["name"] for column in inspect(connection).get_columns("answer_policies")}
    for name in _ANSWER_POLICY_V7_COLUMNS:
        if name in existing:
            continue
        column_type = jobs.c[name].type.compile(dialect=connection.dialect)
        connection.exec_driver_sql(f'ALTER TABLE answer_policies ADD COLUMN "{name}" {column_type}')


def _v7_tables(connection: Connection) -> None:
    """v7b: transactional attempt keys and cross-post alias table."""
    _create_tables(*_MIGRATION_V7_TABLES)(connection)


_PHASE2_TABLES = (
    "failure_clusters",
    "circuit_breakers",
    "job_cursors",
    "action_queue",
)


def _phase2_tables(connection: Connection) -> None:
    """v8: failure clusters, circuit breakers, job cursors, action queue."""
    _create_tables(*_PHASE2_TABLES)(connection)


_PHASE3_TABLES = (
    "application_question_audits",
    "portal_account_events",
    "generated_reports",
)


def _phase3_tables(connection: Connection) -> None:
    """v9: question audits, portal account events, generated reports."""
    _create_tables(*_PHASE3_TABLES)(connection)


def _answer_policy_v7_and_tables(connection: Connection) -> None:
    """Apply v7 schema changes in one transaction."""
    _answer_policy_v7(connection)
    _v7_tables(connection)


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "baseline schema (v0.2)", _create_tables(*BASELINE_TABLES)),
    Migration(2, "scheduler cycle ledger", _create_tables("scheduler_cycles")),
    Migration(3, "runtime setting overrides", _create_tables("setting_overrides")),
    Migration(4, "verified profile facts and versioned application materials",
              _create_tables("profile_facts", "application_materials")),
    Migration(5, "canonical job identity, duplicate links and liveness checks", _discovery_identity),
    Migration(6, "autonomous improvement kernel tables", _create_tables(*KERNEL_TABLES)),
    Migration(7, "answer policy versioning, expiry, sensitivity, EN/FR aliases; attempt keys and cross-post aliases",
              _answer_policy_v7_and_tables),
    Migration(8, "failure clusters, circuit breakers, job cursors, action queue", _phase2_tables),
    Migration(9, "question audits, portal account events, generated reports", _phase3_tables),
)
LATEST_VERSION = MIGRATIONS[-1].version


def _ensure_version_table(connection: Connection) -> None:
    from app import models  # noqa: F401  (registers the tables on Base.metadata)
    from improvement_kernel.storage import models as kernel_models  # noqa: F401

    Base.metadata.create_all(connection, tables=[Base.metadata.tables["schema_version"]], checkfirst=True)


def current_version(engine: Engine) -> int:
    """Return the applied schema version (0 for a new or pre-versioning database)."""
    from app.models import SchemaVersion

    if not inspect(engine).has_table("schema_version"):
        return 0
    with engine.connect() as connection:
        versions = connection.execute(select(SchemaVersion.version)).scalars().all()
    return max(versions, default=0)


def pending_migrations(engine: Engine) -> list[Migration]:
    version = current_version(engine)
    if version > LATEST_VERSION:
        raise SchemaTooNewError(
            f"database schema is v{version} but this code only knows up to v{LATEST_VERSION}; "
            "upgrade HunterXJob or restore a backup taken by this version"
        )
    return [migration for migration in MIGRATIONS if migration.version > version]


def has_user_tables(engine: Engine) -> bool:
    return any(inspect(engine).has_table(name) for name in BASELINE_TABLES)


def run_migrations(engine: Engine, before: Callable[[list[Migration]], None] | None = None) -> list[int]:
    """Apply pending migrations in order. Returns the versions applied.

    ``before`` is called with the pending list (only when there is something to
    apply), e.g. to take a pre-migration backup.
    """
    from app.models import SchemaVersion

    pending = pending_migrations(engine)
    if not pending:
        return []
    if before is not None:
        before(pending)
    applied: list[int] = []
    for migration in pending:
        with engine.begin() as connection:
            _ensure_version_table(connection)
            migration.apply(connection)
            connection.execute(
                SchemaVersion.__table__.insert().values(version=migration.version, description=migration.description)
            )
        applied.append(migration.version)
    return applied
