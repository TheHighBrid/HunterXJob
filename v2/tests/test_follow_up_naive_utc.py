"""Cadence boundaries for get_due_follow_ups when SQLite returns naive UTC created_at.

These tests exercise the existing tzinfo-is-None branch in follow_up.py. They
are expected to pass on main; they do not change production code.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.follow_up import FIRST_FOLLOW_UP_DAYS, SECOND_FOLLOW_UP_DAYS, get_due_follow_ups
from app.models import Application, Job, PipelineEvent, PipelineStage, SubmissionEvidence
from tests.profile_helpers import memory_db

# Fixed instant so as_of arithmetic is exact. Naive form is UTC-without-tzinfo,
# which is how SQLAlchemy/SQLite hands timestamps back (see models.iso_utc).
SUBMITTED_AT_AWARE = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
SUBMITTED_AT_NAIVE = SUBMITTED_AT_AWARE.replace(tzinfo=None)


def _seed_submitted(
    *,
    created_at: datetime,
    suffix: str,
    prior_follow_ups: int = 0,
) -> tuple[Session, Application, SubmissionEvidence]:
    db = memory_db()
    job = Job(
        id=f"greenhouse:naive-utc:{suffix}",
        source="greenhouse",
        external_id=suffix,
        title="Fraud Operations Lead",
        company="Metro Payments",
        url=f"https://boards.greenhouse.io/metro/jobs/{suffix}",
        stage=PipelineStage.submitted.value,
    )
    app = Application(
        id=f"app-naive-utc-{suffix}",
        job_id=job.id,
        stage=PipelineStage.submitted.value,
    )
    db.add_all([job, app])
    db.commit()

    evidence = SubmissionEvidence(
        application_id=app.id,
        kind="submission",
        sufficient=True,
        created_at=created_at,
        confirmation_text="Application submitted",
        final_url=job.url,
    )
    db.add(evidence)
    db.commit()

    # memory_db sets expire_on_commit=False; expire and re-get so the value
    # comes back through the SQLite driver rather than the in-memory object.
    evidence_id = evidence.id
    db.expire_all()
    loaded = db.get(SubmissionEvidence, evidence_id)
    assert loaded is not None
    assert loaded.created_at is not None

    for _ in range(prior_follow_ups):
        db.add(
            PipelineEvent(
                job_id=job.id,
                from_stage=PipelineStage.submitted.value,
                to_stage=PipelineStage.submitted.value,
                message="Scheduled follow-up #1 review task (test)",
            )
        )
    if prior_follow_ups:
        db.commit()

    return db, app, loaded


def test_naive_created_at_round_trips_through_sqlite_as_tzinfo_none() -> None:
    _db, _app, loaded = _seed_submitted(created_at=SUBMITTED_AT_NAIVE, suffix="roundtrip")
    assert loaded.created_at.tzinfo is None
    assert loaded.created_at == SUBMITTED_AT_NAIVE


def test_naive_utc_first_follow_up_due_at_exactly_7_days() -> None:
    db, app, loaded = _seed_submitted(created_at=SUBMITTED_AT_NAIVE, suffix="7d")
    assert loaded.created_at.tzinfo is None

    as_of = SUBMITTED_AT_AWARE + timedelta(days=FIRST_FOLLOW_UP_DAYS)
    due = get_due_follow_ups(db, as_of=as_of)
    assert len(due) == 1
    assert due[0][0].id == app.id
    assert due[0][2] == 1


def test_naive_utc_first_follow_up_not_due_one_second_before_7_days() -> None:
    db, _app, loaded = _seed_submitted(created_at=SUBMITTED_AT_NAIVE, suffix="7d-1s")
    assert loaded.created_at.tzinfo is None

    as_of = SUBMITTED_AT_AWARE + timedelta(days=FIRST_FOLLOW_UP_DAYS) - timedelta(seconds=1)
    due = get_due_follow_ups(db, as_of=as_of)
    assert due == []


def test_naive_utc_second_follow_up_due_at_exactly_14_days() -> None:
    db, app, loaded = _seed_submitted(
        created_at=SUBMITTED_AT_NAIVE,
        suffix="14d",
        prior_follow_ups=1,
    )
    assert loaded.created_at.tzinfo is None

    as_of = SUBMITTED_AT_AWARE + timedelta(days=SECOND_FOLLOW_UP_DAYS)
    due = get_due_follow_ups(db, as_of=as_of)
    assert len(due) == 1
    assert due[0][0].id == app.id
    assert due[0][2] == 2


def test_naive_utc_second_follow_up_not_due_one_second_before_14_days() -> None:
    db, _app, loaded = _seed_submitted(
        created_at=SUBMITTED_AT_NAIVE,
        suffix="14d-1s",
        prior_follow_ups=1,
    )
    assert loaded.created_at.tzinfo is None

    as_of = SUBMITTED_AT_AWARE + timedelta(days=SECOND_FOLLOW_UP_DAYS) - timedelta(seconds=1)
    due = get_due_follow_ups(db, as_of=as_of)
    assert due == []


def test_aware_utc_first_follow_up_boundaries_match_naive() -> None:
    """Writing an aware UTC created_at must yield the same 7-day boundaries."""
    db, app, _loaded = _seed_submitted(created_at=SUBMITTED_AT_AWARE, suffix="aware-7d")

    due_at_7d = get_due_follow_ups(
        db, as_of=SUBMITTED_AT_AWARE + timedelta(days=FIRST_FOLLOW_UP_DAYS)
    )
    assert len(due_at_7d) == 1
    assert due_at_7d[0][0].id == app.id
    assert due_at_7d[0][2] == 1

    due_before_7d = get_due_follow_ups(
        db,
        as_of=SUBMITTED_AT_AWARE + timedelta(days=FIRST_FOLLOW_UP_DAYS) - timedelta(seconds=1),
    )
    assert due_before_7d == []
