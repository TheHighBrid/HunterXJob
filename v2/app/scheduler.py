from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, time, tzinfo
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapter_runtime import ADAPTER_CATALOG, detect_platform
from app.config import Settings
from app.flags import is_enabled, kill_switch_engaged, submit_kill_switch_engaged
from app.models import (
    ActionQueue,
    AdapterMaturity,
    Application,
    CircuitBreaker,
    FailureCluster,
    Job,
    JobCursor,
    PipelineEvent,
    PipelineStage,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class SchedulerDecision:
    allowed: bool
    reason: str


def _parse_hhmm(value: str) -> time:
    hour, minute = value.split(":")
    return time(int(hour), int(minute))


def in_quiet_hours(now: datetime, start: str, end: str) -> bool:
    current = now.time().replace(tzinfo=None)
    start_t = _parse_hhmm(start)
    end_t = _parse_hhmm(end)
    if start_t == end_t:
        return False
    if start_t < end_t:
        return start_t <= current < end_t
    return current >= start_t or current < end_t


@lru_cache(maxsize=8)
def _zone(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("unknown TIMEZONE %r; using UTC", name)
        return UTC


def local_now(settings: Settings, now: datetime | None = None) -> datetime:
    """``now`` (default: current time) in the configured TIMEZONE."""
    return (now or datetime.now(UTC)).astimezone(_zone(settings.timezone))


def day_start_utc(settings: Settings, now: datetime | None = None) -> datetime:
    """Start of the current local day (TIMEZONE), expressed in UTC."""
    local = local_now(settings, now)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


def dry_runs_today(db: Session, since: datetime) -> int:
    """Dry-run attempts that reached the form since ``since`` (manual or scheduled)."""
    return int(db.execute(
        select(func.count(PipelineEvent.id)).where(
            PipelineEvent.to_stage == PipelineStage.applying.value,
            PipelineEvent.created_at >= since,
        )
    ).scalar_one())


def submissions_today(db: Session, since: datetime | None = None) -> int:
    start = since or datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(db.execute(
        select(func.count(Application.id)).where(
            Application.stage.in_([PipelineStage.submitted.value, PipelineStage.confirmed.value]),
            Application.updated_at >= start,
        )
    ).scalar_one())


def can_run_unattended(db: Session, settings: Settings, job: Job | None = None, now: datetime | None = None) -> SchedulerDecision:
    now = local_now(settings, now)
    if kill_switch_engaged(db):
        return SchedulerDecision(False, "global kill switch")
    if submit_kill_switch_engaged(db):
        return SchedulerDecision(False, "global submit kill switch")
    if not settings.automation_enabled:
        return SchedulerDecision(False, "automation disabled")
    if not is_enabled(db, "unattended_mode"):
        return SchedulerDecision(False, "unattended mode disabled")
    if in_quiet_hours(now, settings.quiet_hours_start, settings.quiet_hours_end):
        return SchedulerDecision(False, "quiet hours")
    if submissions_today(db, day_start_utc(settings, now)) >= settings.max_applications_per_day:
        return SchedulerDecision(False, "daily cap reached")
    if job is not None:
        platform = job.platform or detect_platform(job.url)
        info = ADAPTER_CATALOG.get(platform)
        if info is None:
            return SchedulerDecision(False, "unknown platform")
        if not is_enabled(db, info.feature_flag):
            return SchedulerDecision(False, f"{platform} adapter disabled")
        if info.maturity is not AdapterMaturity.certified_autonomous:
            return SchedulerDecision(False, f"{platform} is {info.maturity.value}, not certified_autonomous")
        if is_circuit_open(db, platform):
            return SchedulerDecision(False, f"{platform} circuit breaker open")
        if job.company.lower() in {name.lower() for name in settings.blacklisted_company_list}:
            return SchedulerDecision(False, "employer excluded")
    return SchedulerDecision(True, "eligible for unattended apply")


# ------------------------------------------------------------------ circuit breaker

def circuit_state(db: Session, adapter_name: str) -> str:
    """Return the circuit breaker state for an adapter: closed, open, or half_open."""
    cb = db.execute(
        select(CircuitBreaker).where(CircuitBreaker.adapter_name == adapter_name)
    ).scalar_one_or_none()
    if cb is None:
        return "closed"
    from datetime import UTC, datetime
    now = datetime.now(UTC)
    if cb.state == "open":
        if cb.opened_at and cb.cool_down_seconds:
            opened = cb.opened_at
            if opened.tzinfo is None:
                opened = opened.replace(tzinfo=UTC)
            if (now - opened).total_seconds() >= cb.cool_down_seconds:
                return "half_open"
        return "open"
    return cb.state


def record_failure(db: Session, adapter_name: str, error_code: str, stage: str,
                   schema_fingerprint: str = "", retryable: bool = True) -> None:
    """Record a failure and open the circuit if the threshold is reached."""
    from datetime import UTC, datetime
    now = datetime.now(UTC)

    # Cluster the failure.
    cluster = db.execute(
        select(FailureCluster).where(
            FailureCluster.portal == adapter_name,
            FailureCluster.schema_fingerprint == schema_fingerprint,
            FailureCluster.stage == stage,
            FailureCluster.error_code == error_code,
        )
    ).scalar_one_or_none()
    if cluster is None:
        cluster = FailureCluster(
            portal=adapter_name,
            schema_fingerprint=schema_fingerprint,
            stage=stage,
            error_code=error_code,
            retryable=retryable,
            attempt_count=1,
            first_seen=now,
            last_seen=now,
        )
        db.add(cluster)
    else:
        cluster.attempt_count += 1
        cluster.last_seen = now
    db.add(cluster)

    # Update circuit breaker.
    cb = db.execute(
        select(CircuitBreaker).where(CircuitBreaker.adapter_name == adapter_name)
    ).scalar_one_or_none()
    if cb is None:
        cb = CircuitBreaker(
            adapter_name=adapter_name,
            state="closed",
            failure_count=0,
            failure_threshold=5,
            cool_down_seconds=300,
        )
        db.add(cb)
    cb.failure_count = (cb.failure_count or 0) + 1
    cb.last_failure_at = now
    threshold = cb.failure_threshold or 5
    if cb.state == "closed" and cb.failure_count >= threshold:
        cb.state = "open"
        cb.opened_at = now
    db.add(cb)
    db.commit()


def record_success(db: Session, adapter_name: str) -> None:
    """Record a success; if half-open, close the circuit."""
    now = datetime.now(UTC)
    cb = db.execute(
        select(CircuitBreaker).where(CircuitBreaker.adapter_name == adapter_name)
    ).scalar_one_or_none()
    if cb is None:
        return
    cb.last_success_at = now
    cb.failure_count = max(0, (cb.failure_count or 0) - 1)
    if cb.state == "half_open":
        cb.state = "closed"
        cb.opened_at = None
    db.add(cb)
    db.commit()


def is_circuit_open(db: Session, adapter_name: str) -> bool:
    """Return True if the circuit breaker is open for this adapter."""
    return circuit_state(db, adapter_name) == "open"


# ------------------------------------------------------------------ job cursor

def get_cursor(db: Session, source_name: str) -> JobCursor | None:
    """Get the persistent cursor for a source (None if never polled)."""
    return db.execute(
        select(JobCursor).where(JobCursor.source_name == source_name)
    ).scalar_one_or_none()


def advance_cursor(db: Session, source_name: str, cursor_token: str | None = None,
                   success: bool = True, pace_min_seconds: int = 30) -> JobCursor:
    """Advance the cursor for a source after a poll cycle."""
    from datetime import UTC, datetime
    now = datetime.now(UTC)
    cursor = get_cursor(db, source_name)
    if cursor is None:
        cursor = JobCursor(
            source_name=source_name,
            cursor_token=cursor_token,
            consecutive_failures=0,
            pace_min_seconds=pace_min_seconds,
        )
        db.add(cursor)
    if cursor_token is not None:
        cursor.cursor_token = cursor_token
    cursor.last_polled_at = now
    if success:
        cursor.last_success_at = now
        cursor.consecutive_failures = 0
    else:
        cursor.consecutive_failures = (cursor.consecutive_failures or 0) + 1
    cursor.updated_at = now
    db.add(cursor)
    db.commit()
    db.refresh(cursor)
    return cursor


# ------------------------------------------------------------------ action queue

def enqueue_action(db: Session, *, action_key: str, action_type: str, portal: str,
                   metadata: str | None = None, expires_at: Any = None) -> None:
    """Enqueue an owner action (auth/MFA/challenge/attestation) in the action queue."""
    existing = db.execute(
        select(ActionQueue).where(ActionQueue.action_key == action_key)
    ).scalar_one_or_none()
    if existing is None:
        db.add(ActionQueue(
            action_key=action_key,
            action_type=action_type,
            portal=portal,
            metadata_json=metadata,
            expires_at=expires_at,
        ))
        db.commit()


def complete_action(db: Session, action_key: str) -> None:
    """Mark an action queue item as completed."""
    item = db.execute(
        select(ActionQueue).where(ActionQueue.action_key == action_key)
    ).scalar_one_or_none()
    if item is not None:
        item.status = "completed"
        item.resolved_at = datetime.now(UTC)
        db.add(item)
        db.commit()
