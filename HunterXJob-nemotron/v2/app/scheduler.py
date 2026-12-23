from __future__ import annotations

import logging
import re
import secrets
import time as time_mod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, tzinfo
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapter_runtime import ADAPTER_CATALOG, platform_for_job
from app.config import Settings
from app.credential_store import redact_mapping, redact_secrets
from app.dedup import duplicate_guard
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
    ReviewTask,
    SchedulerCycle,
)

logger = logging.getLogger(__name__)


_BLOCKED_UNATTENDED_STAGES = frozenset({
    PipelineStage.rejected.value,
    PipelineStage.withdrawn.value,
    PipelineStage.closed.value,
    PipelineStage.duplicate.value,
    PipelineStage.submitted.value,
    PipelineStage.confirmed.value,
    PipelineStage.submission_uncertain.value,
    PipelineStage.needs_review.value,
})
_BLOCKED_LIVENESS = frozenset({"suspect", "gone", "closed"})


@dataclass(slots=True)
class SchedulerDecision:
    allowed: bool
    reason: str


_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
_COMPANY_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)

_CONFIRMED_SUBMISSION_STAGES = (
    PipelineStage.submitted.value,
    PipelineStage.confirmed.value,
)
_ALL_SUBMISSION_STAGES = (
    PipelineStage.submitted.value,
    PipelineStage.confirmed.value,
    PipelineStage.submit_pending.value,
    PipelineStage.submission_unknown.value,
    PipelineStage.submission_uncertain.value,
)
_UNATTENDED_INELIGIBLE_STAGES = frozenset({
    PipelineStage.duplicate.value,
    PipelineStage.closed.value,
    PipelineStage.blocked.value,
    PipelineStage.rejected.value,
    PipelineStage.withdrawn.value,
    PipelineStage.submitted.value,
    PipelineStage.confirmed.value,
    PipelineStage.submit_pending.value,
    PipelineStage.submission_unknown.value,
    PipelineStage.submission_uncertain.value,
})


def is_company_blacklisted(settings: Settings, company: str | None) -> bool:
    """Return True if ``company`` matches an entry in ``blacklisted_company_list``."""
    raw = (company or "").strip()
    if not raw:
        return False
    norm = " ".join(_COMPANY_WORD_RE.findall(raw.casefold()))
    if not norm:
        return False
    for entry in getattr(settings, "blacklisted_company_list", ()):
        cleaned = " ".join(_COMPANY_WORD_RE.findall((entry or "").strip().casefold()))
        if not cleaned:
            continue
        if cleaned == norm or re.search(rf"(?:^|\s){re.escape(cleaned)}(?:\s|$)", norm):
            return True
    return False


def _parse_hhmm(value: str) -> time:
    match = _HHMM_RE.match((value or "").strip())
    if not match:
        raise ValueError(f"invalid HH:MM time {value!r}")
    return time(int(match.group(1)), int(match.group(2)))


def in_quiet_hours(now: datetime, start: str, end: str) -> bool:
    start_raw = (start or "").strip()
    end_raw = (end or "").strip()
    if not start_raw and not end_raw:
        return False
    try:
        start_t = _parse_hhmm(start_raw)
        end_t = _parse_hhmm(end_raw)
    except ValueError as exc:
        logger.warning("invalid quiet hours (%r, %r); failing closed: %s", start, end, exc)
        return True
    current = now.time().replace(tzinfo=None)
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


def submissions_today(db: Session, since: datetime | None = None, *, include_pending: bool = False) -> int:
    start = since or datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    stages = _ALL_SUBMISSION_STAGES if include_pending else _CONFIRMED_SUBMISSION_STAGES
    return int(db.execute(
        select(func.count(Application.id)).where(
            Application.stage.in_(stages),
            Application.updated_at >= start,
        )
    ).scalar_one())


def can_run_unattended(db: Session, settings: Settings, job: Job | None = None, now: datetime | None = None) -> SchedulerDecision:
    now = local_now(settings, now)
    if kill_switch_engaged(db):
        return SchedulerDecision(False, "global kill switch")
    if submit_kill_switch_engaged(db):
        return SchedulerDecision(False, "global submit kill switch")
    if is_enabled(db, "scheduler_paused"):
        return SchedulerDecision(False, "scheduler paused")
    if not settings.automation_enabled:
        return SchedulerDecision(False, "automation disabled")
    if not is_enabled(db, "unattended_mode"):
        return SchedulerDecision(False, "unattended mode disabled")
    if in_quiet_hours(now, settings.quiet_hours_start, settings.quiet_hours_end):
        return SchedulerDecision(False, "quiet hours")
    if submissions_today(db, day_start_utc(settings, now), include_pending=True) >= settings.max_applications_per_day:
        return SchedulerDecision(False, "daily cap reached")
    if job is not None:
        if job.duplicate_of_id is not None:
            return SchedulerDecision(False, "duplicate posting")
        if job.stage in _UNATTENDED_INELIGIBLE_STAGES or job.stage in _BLOCKED_UNATTENDED_STAGES:
            return SchedulerDecision(False, f"job stage {job.stage} is not eligible")
        if (job.liveness or "").strip().lower() in _BLOCKED_LIVENESS:
            return SchedulerDecision(False, f"posting liveness is {job.liveness}")
        ineligible_app = db.execute(
            select(Application.stage).where(
                Application.job_id == job.id,
                Application.stage.in_(_UNATTENDED_INELIGIBLE_STAGES),
            )
        ).first()
        if ineligible_app is not None:
            return SchedulerDecision(False, f"application stage {ineligible_app[0]} is not eligible")
        if is_company_blacklisted(settings, job.company):
            return SchedulerDecision(False, "employer excluded")
        platform = platform_for_job(job)
        info = ADAPTER_CATALOG.get(platform)
        if info is None:
            return SchedulerDecision(False, "unknown platform")
        if not is_enabled(db, info.feature_flag):
            return SchedulerDecision(False, f"{platform} adapter disabled")
        if info.maturity is not AdapterMaturity.certified_autonomous:
            return SchedulerDecision(False, f"{platform} is {info.maturity.value}, not certified_autonomous")
        if is_circuit_open(db, platform):
            return SchedulerDecision(False, f"{platform} circuit breaker open")
        dup_reason = duplicate_guard(db, job, "submit")
        if dup_reason:
            return SchedulerDecision(False, dup_reason)
    return SchedulerDecision(True, "eligible for unattended apply")


# ------------------------------------------------------------------ circuit breaker

_TRANSIENT_HTTP_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def circuit_state(db: Session, adapter_name: str, *, now: datetime | None = None) -> str:
    """Return the circuit breaker state for an adapter: closed, open, or half_open."""
    cb = db.execute(
        select(CircuitBreaker).where(CircuitBreaker.adapter_name == adapter_name)
    ).scalar_one_or_none()
    if cb is None:
        return "closed"
    current = now or datetime.now(UTC)
    if cb.state == "open":
        if cb.opened_at and cb.cool_down_seconds is not None:
            opened = _as_utc(cb.opened_at)
            if (current - opened).total_seconds() >= cb.cool_down_seconds:
                return "half_open"
        return "open"
    return cb.state


def record_failure(
    db: Session,
    adapter_name: str,
    error_code: str,
    stage: str,
    schema_fingerprint: str = "",
    retryable: bool = True,
    *,
    now: datetime | None = None,
    normalized_error: str | None = None,
    receipt_metadata: str | None = None,
) -> None:
    """Record a failure and open the circuit if the threshold is reached."""
    current = now or datetime.now(UTC)
    effective_state = circuit_state(db, adapter_name, now=current)

    # Cluster the failure.
    cluster = db.execute(
        select(FailureCluster).where(
            FailureCluster.portal == adapter_name,
            FailureCluster.schema_fingerprint == schema_fingerprint,
            FailureCluster.stage == stage,
            FailureCluster.error_code == error_code,
        )
    ).scalar_one_or_none()
    clean_error = redact_secrets(normalized_error)[:255] if normalized_error else None
    clean_meta = redact_secrets(receipt_metadata) if receipt_metadata else None
    if cluster is None:
        cluster = FailureCluster(
            portal=adapter_name,
            schema_fingerprint=schema_fingerprint,
            stage=stage,
            error_code=error_code,
            retryable=retryable,
            attempt_count=1,
            first_seen=current,
            last_seen=current,
            normalized_error=clean_error,
            receipt_metadata=clean_meta,
        )
        db.add(cluster)
    else:
        cluster.attempt_count += 1
        cluster.last_seen = current
        cluster.retryable = retryable
        if clean_error is not None:
            cluster.normalized_error = clean_error
        if clean_meta is not None:
            cluster.receipt_metadata = clean_meta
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
    cb.last_failure_at = current
    threshold = cb.failure_threshold or 5
    if effective_state == "half_open" or (cb.state == "closed" and cb.failure_count >= threshold):
        cb.state = "open"
        cb.opened_at = current
        cb.half_open_at = None
    db.add(cb)
    db.commit()


def record_success(db: Session, adapter_name: str, *, now: datetime | None = None) -> None:
    """Record a success; if half-open, close the circuit."""
    current = now or datetime.now(UTC)
    effective_state = circuit_state(db, adapter_name, now=current)
    cb = db.execute(
        select(CircuitBreaker).where(CircuitBreaker.adapter_name == adapter_name)
    ).scalar_one_or_none()
    if cb is None:
        return
    cb.last_success_at = current
    if effective_state == "half_open":
        cb.state = "closed"
        cb.opened_at = None
        cb.half_open_at = None
        cb.failure_count = 0
    else:
        cb.failure_count = max(0, (cb.failure_count or 0) - 1)
    db.add(cb)
    db.commit()


def is_circuit_open(db: Session, adapter_name: str, *, now: datetime | None = None) -> bool:
    """Return True if the circuit breaker is open for this adapter."""
    return circuit_state(db, adapter_name, now=now) == "open"


# ------------------------------------------------------------------ retries & backoff


def parse_retry_after(
    value: str | None,
    *,
    now: datetime | None = None,
    max_delay: float = 30.0,
) -> float | None:
    """Parse an HTTP Retry-After header (seconds or HTTP-date), clamped to [0, max_delay]."""
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        seconds = float(raw)
        return max(0.0, min(seconds, max_delay))
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if target.tzinfo is None:
        target = target.replace(tzinfo=UTC)
    current = now or datetime.now(UTC)
    delta = (target - current).total_seconds()
    return max(0.0, min(delta, max_delay))


def is_transient_http_status(status_code: int) -> bool:
    """Return True for HTTP status codes safe to retry with backoff."""
    return status_code in _TRANSIENT_HTTP_STATUSES


def is_transient_error(exc: BaseException) -> bool:
    """Return True if ``exc`` represents a transient read/transport error."""
    if isinstance(exc, httpx.HTTPStatusError):
        return is_transient_http_status(exc.response.status_code)
    return isinstance(
        exc,
        (
            httpx.TimeoutException,
            httpx.ConnectError,
            httpx.RemoteProtocolError,
            TimeoutError,
            ConnectionError,
        ),
    )


def classify_error_code(exc: BaseException) -> tuple[str, bool]:
    """Return ``(error_code, retryable)`` for clustering and circuit breakers."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return f"http_{code}", is_transient_http_status(code)
    if isinstance(exc, httpx.TimeoutException | TimeoutError):
        return "timeout", True
    if isinstance(exc, httpx.ConnectError | ConnectionError):
        return "connect_error", True
    if isinstance(exc, httpx.RemoteProtocolError):
        return "protocol_error", True
    return type(exc).__name__.lower(), False


def _default_jitter(delay: float) -> float:
    return delay * (secrets.randbelow(250) / 1000.0)


def retry_with_backoff(
    fn: Callable[[], Any],
    *,
    max_retries: int = 2,
    base_delay: float = 0.25,
    max_delay: float = 10.0,
    sleep_fn: Callable[[float], None] = time_mod.sleep,
    jitter_fn: Callable[[float], float] | None = None,
) -> Any:
    """Execute ``fn`` with bounded exponential backoff, jitter, and Retry-After support."""
    jitter = jitter_fn or _default_jitter
    attempts = max(0, max_retries) + 1
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as exc:
            if attempt >= attempts - 1 or not is_transient_error(exc):
                raise
            retry_after: float | None = None
            if isinstance(exc, httpx.HTTPStatusError):
                retry_after = parse_retry_after(
                    exc.response.headers.get("Retry-After"),
                    max_delay=max_delay,
                )
            if retry_after is not None:
                wait = retry_after
            else:
                backoff = min(max_delay, max(0.0, base_delay) * (2 ** attempt))
                wait = min(max_delay, backoff + max(0.0, jitter(backoff)))
            if wait > 0:
                sleep_fn(wait)
    raise AssertionError("unreachable")  # pragma: no cover


# ------------------------------------------------------------------ job cursor

def get_cursor(db: Session, source_name: str) -> JobCursor | None:
    """Get the persistent cursor for a source (None if never polled)."""
    return db.execute(
        select(JobCursor).where(JobCursor.source_name == source_name)
    ).scalar_one_or_none()


def cursor_allows_poll(
    db: Session,
    source_name: str,
    *,
    now: datetime | None = None,
    min_pace_override: int | None = None,
) -> bool:
    """Return True if ``source_name`` has no cursor or its pacing interval has elapsed."""
    cursor = get_cursor(db, source_name)
    if cursor is None or cursor.last_polled_at is None:
        return True
    pace = min_pace_override if min_pace_override is not None else (cursor.pace_min_seconds or 0)
    if pace <= 0:
        return True
    current = now or datetime.now(UTC)
    elapsed = (current - _as_utc(cursor.last_polled_at)).total_seconds()
    return elapsed >= pace


def advance_cursor(db: Session, source_name: str, cursor_token: str | None = None,
                   success: bool = True, pace_min_seconds: int = 30,
                   *, now: datetime | None = None) -> JobCursor:
    """Advance the cursor for a source after a poll cycle."""
    current = now or datetime.now(UTC)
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
    cursor.last_polled_at = current
    if success:
        cursor.last_success_at = current
        cursor.consecutive_failures = 0
    else:
        cursor.consecutive_failures = (cursor.consecutive_failures or 0) + 1
    cursor.updated_at = current
    db.add(cursor)
    db.commit()
    db.refresh(cursor)
    return cursor


def list_cursors(db: Session) -> list[JobCursor]:
    """List persistent poll cursors ordered by source name."""
    return list(db.execute(select(JobCursor).order_by(JobCursor.source_name.asc())).scalars())


# ------------------------------------------------------------------ action queue

def enqueue_action(db: Session, *, action_key: str, action_type: str, portal: str,
                   metadata: str | None = None, expires_at: Any = None) -> None:
    """Enqueue an owner action (auth/MFA/challenge/attestation) in the action queue."""
    clean_metadata = redact_secrets(metadata) if metadata else None
    existing = db.execute(
        select(ActionQueue).where(ActionQueue.action_key == action_key)
    ).scalar_one_or_none()
    if existing is None:
        db.add(ActionQueue(
            action_key=action_key,
            action_type=action_type,
            portal=portal,
            metadata_json=clean_metadata,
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


def list_pending_actions(db: Session, *, portal: str | None = None) -> list[ActionQueue]:
    """Return pending/owner-action-required items from the action queue."""
    query = select(ActionQueue).where(ActionQueue.status.in_(["pending", "owner_action_required"]))
    if portal:
        query = query.where(ActionQueue.portal == portal)
    return list(db.execute(query.order_by(ActionQueue.created_at.asc())).scalars())


def list_open_circuits(db: Session, *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Return all adapters whose circuit breaker is currently open or half-open."""
    rows = db.execute(select(CircuitBreaker).order_by(CircuitBreaker.adapter_name.asc())).scalars().all()
    out: list[dict[str, Any]] = []
    for row in rows:
        state = circuit_state(db, row.adapter_name, now=now)
        if state != "closed":
            out.append({
                "adapter_name": row.adapter_name,
                "state": state,
                "failure_count": row.failure_count,
                "opened_at": _as_utc(row.opened_at).isoformat() if row.opened_at else None,
            })
    return out


def top_failure_clusters(db: Session, *, limit: int = 10) -> list[FailureCluster]:
    """Return highest-frequency failure clusters."""
    return list(
        db.execute(
            select(FailureCluster)
            .order_by(FailureCluster.attempt_count.desc(), FailureCluster.last_seen.desc())
            .limit(max(1, limit))
        ).scalars()
    )


def build_daily_digest(
    db: Session,
    settings: Settings,
    *,
    now: datetime | None = None,
    extra_secrets: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build a redacted 24-hour operating continuity digest for dashboard/owner alerts."""
    current = now or datetime.now(UTC)
    window_start = current - timedelta(hours=24)
    day_start = day_start_utc(settings, current)

    cycle_rows = db.execute(
        select(SchedulerCycle).where(SchedulerCycle.started_at >= window_start)
    ).scalars().all()
    cycle_counts: dict[str, int] = {}
    for row in cycle_rows:
        cycle_counts[row.status] = cycle_counts.get(row.status, 0) + 1

    jobs_discovered = int(
        db.execute(select(func.count(Job.id)).where(Job.discovered_at >= window_start)).scalar_one()
    )
    open_reviews = int(
        db.execute(select(func.count(ReviewTask.id)).where(ReviewTask.status == "open")).scalar_one()
    )
    pending_actions = [
        {
            "action_key": item.action_key,
            "action_type": item.action_type,
            "portal": item.portal,
            "status": item.status,
        }
        for item in list_pending_actions(db)
    ]
    open_circuits = list_open_circuits(db, now=current)
    clusters = [
        {
            "portal": c.portal,
            "stage": c.stage,
            "error_code": c.error_code,
            "attempt_count": c.attempt_count,
            "retryable": c.retryable,
            "normalized_error": c.normalized_error,
        }
        for c in top_failure_clusters(db, limit=5)
    ]
    cursors = [
        {
            "source_name": c.source_name,
            "cursor_token": c.cursor_token,
            "consecutive_failures": c.consecutive_failures,
            "last_success_at": _as_utc(c.last_success_at).isoformat() if c.last_success_at else None,
        }
        for c in list_cursors(db)
    ]

    dry_runs = dry_runs_today(db, day_start)
    submissions = submissions_today(db, day_start)
    secrets_to_scrub = tuple(extra_secrets) + tuple(
        secret
        for secret in (
            settings.api_key,
            settings.materials_llm_api_key,
            settings.smtp_password,
            settings.captcha_api_key,
        )
        if secret
    )
    summary_text = redact_secrets(
        (
            f"HunterXJob 24h digest ({settings.timezone}): "
            f"cycles={sum(cycle_counts.values())} ({cycle_counts}), "
            f"discovered={jobs_discovered}, dry_runs_today={dry_runs}, submissions_today={submissions}, "
            f"open_reviews={open_reviews}, pending_actions={len(pending_actions)}, "
            f"open_circuits={len(open_circuits)}"
        ),
        secrets_to_scrub,
    )
    return redact_mapping(
        {
            "generated_at": current.isoformat(),
            "timezone": settings.timezone,
            "window_hours": 24,
            "cycles": cycle_counts,
            "jobs_discovered_24h": jobs_discovered,
            "dry_runs_today": dry_runs,
            "submissions_today": submissions,
            "open_review_tasks": open_reviews,
            "pending_actions": pending_actions,
            "open_circuits": open_circuits,
            "top_failure_clusters": clusters,
            "cursors": cursors,
            "summary_text": summary_text,
        },
        secrets_to_scrub,
    )
