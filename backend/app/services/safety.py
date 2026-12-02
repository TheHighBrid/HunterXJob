"""Safety rails, always enforced regardless of automation mode.

- Configurable daily submission cap
- Configurable minimum delay between application submissions
- Company/domain blacklist
- Platform-specific pause/resume for MFA/CAPTCHA
- Per-platform rate limiting

All checks take a `RuntimeSettings` (app.services.runtime_settings) rather
than the raw env-only `Settings`, so overrides made via `PUT /api/settings`
are honored on the very next cycle instead of requiring a process restart.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Application,
    PlatformPauseState,
    PlatformRateLimit,
)
from app.services.runtime_settings import RuntimeSettings

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Safety Functions
# --------------------------------------------------------------------------

def _submitted_today_count(db: Session) -> int:
    start_of_day = dt.datetime.combine(dt.date.today(), dt.time.min)
    stmt = select(func.count(Application.id)).where(
        Application.submitted_at.is_not(None),
        Application.submitted_at >= start_of_day,
    )
    return db.execute(stmt).scalar_one()


def enforce_daily_cap(db: Session, settings: RuntimeSettings) -> bool:
    """Return True if another submission is allowed today under the daily cap."""
    return _submitted_today_count(db) < settings.max_applications_per_day


def enforce_delay(db: Session, settings: RuntimeSettings) -> bool:
    """Return True if enough time has passed since the last submission."""
    stmt = (
        select(Application.submitted_at)
        .where(Application.submitted_at.is_not(None))
        .order_by(Application.submitted_at.desc())
        .limit(1)
    )
    last_submitted_at = db.execute(stmt).scalar_one_or_none()
    if last_submitted_at is None:
        return True
    elapsed = (dt.datetime.utcnow() - last_submitted_at).total_seconds()
    return elapsed >= settings.min_delay_between_applications_seconds


def is_blacklisted(company: str, settings: RuntimeSettings) -> bool:
    if not company:
        return False
    company_lower = company.strip().lower()
    for entry in settings.blacklisted_companies:
        if entry and (entry == company_lower or entry in company_lower):
            return True
    return False


# --------------------------------------------------------------------------
# Platform Pause/Resume Functions
# --------------------------------------------------------------------------

def pause_platform(
    db: Session,
    platform: str,
    reason: str,
    auto_resume_minutes: int | None = None,
    notes: str = "",
) -> PlatformPauseState:
    """Pause a platform due to MFA, CAPTCHA, rate limit, etc.

    Args:
        db: Database session
        platform: Platform identifier (greenhouse, lever, workday, etc.)
        reason: Pause reason (mfa, captcha, rate_limit, error)
        auto_resume_minutes: Minutes until auto-resume (None = manual only)
        notes: Additional notes

    Returns:
        Updated PlatformPauseState
    """
    stmt = select(PlatformPauseState).where(PlatformPauseState.platform == platform)
    state = db.execute(stmt).scalars().first()

    now = dt.datetime.utcnow()
    if state is None:
        state = PlatformPauseState(id=platform, platform=platform)
        db.add(state)

    state.is_paused = True
    state.pause_reason = reason
    state.paused_at = now
    state.failure_count += 1
    state.last_failure_at = now
    state.notes = notes

    if auto_resume_minutes:
        state.resume_after = now + dt.timedelta(minutes=auto_resume_minutes)
    else:
        state.resume_after = None

    db.commit()
    db.refresh(state)
    logger.info(f"Paused platform {platform}: {reason}")
    return state


def resume_platform(db: Session, platform: str) -> PlatformPauseState | None:
    """Manually resume a paused platform."""
    stmt = select(PlatformPauseState).where(PlatformPauseState.platform == platform)
    state = db.execute(stmt).scalars().first()

    if state is None or not state.is_paused:
        return None

    state.is_paused = False
    state.pause_reason = ""
    state.resume_after = None
    state.notes = "Manually resumed"
    db.commit()
    db.refresh(state)
    logger.info(f"Resumed platform {platform}")
    return state


def check_platform_paused(db: Session, platform: str) -> tuple[bool, str]:
    """Check if a platform is paused. Returns (is_paused, reason)."""
    # Auto-resume check
    stmt = select(PlatformPauseState).where(PlatformPauseState.platform == platform)
    state = db.execute(stmt).scalars().first()

    if state is None or not state.is_paused:
        return False, ""

    if state.should_auto_resume:
        # Auto-resume
        state.is_paused = False
        state.pause_reason = ""
        state.resume_after = None
        state.notes = "Auto-resumed"
        db.commit()
        logger.info(f"Auto-resumed platform {platform}")
        return False, ""

    return True, state.pause_reason


def get_all_platform_states(db: Session) -> list[PlatformPauseState]:
    """Get pause states for all platforms."""
    stmt = select(PlatformPauseState)
    return db.execute(stmt).scalars().all()


# --------------------------------------------------------------------------
# Platform Rate Limiting
# --------------------------------------------------------------------------

def check_platform_rate_limit(db: Session, platform: str, max_per_hour: int = 10, max_per_day: int = 50) -> bool:
    """Check if platform is within rate limits.

    Args:
        db: Database session
        platform: Platform identifier
        max_per_hour: Maximum submissions per hour
        max_per_day: Maximum submissions per day

    Returns:
        True if within limits, False if rate limited
    """
    stmt = select(PlatformRateLimit).where(PlatformRateLimit.platform == platform)
    limit = db.execute(stmt).scalars().first()

    now = dt.datetime.utcnow()

    if limit is None:
        limit = PlatformRateLimit(id=platform, platform=platform)
        db.add(limit)
        db.commit()
        db.refresh(limit)
        return True

    # Reset hourly window if needed
    if (now - limit.hour_window_start).total_seconds() >= 3600:
        limit.current_hour_count = 0
        limit.hour_window_start = now

    # Reset daily window if needed
    if (now - limit.day_window_start).total_seconds() >= 86400:
        limit.current_day_count = 0
        limit.day_window_start = now

    # Check limits
    if limit.current_hour_count >= max_per_hour:
        logger.warning(f"Platform {platform} hourly rate limit reached ({max_per_hour}/hr)")
        return False

    if limit.current_day_count >= max_per_day:
        logger.warning(f"Platform {platform} daily rate limit reached ({max_per_day}/day)")
        return False

    return True


def increment_platform_rate_limit(db: Session, platform: str) -> None:
    """Increment rate limit counters after a submission."""
    stmt = select(PlatformRateLimit).where(PlatformRateLimit.platform == platform)
    limit = db.execute(stmt).scalars().first()

    if limit is None:
        limit = PlatformRateLimit(id=platform, platform=platform)
        db.add(limit)

    limit.current_hour_count += 1
    limit.current_day_count += 1
    limit.updated_at = dt.datetime.utcnow()
    db.commit()


def get_platform_rate_limit_status(db: Session, platform: str) -> dict[str, Any]:
    """Get current rate limit status for a platform."""
    stmt = select(PlatformRateLimit).where(PlatformRateLimit.platform == platform)
    limit = db.execute(stmt).scalars().first()

    if limit is None:
        return {
            "platform": platform,
            "hourly_used": 0,
            "hourly_limit": 10,
            "daily_used": 0,
            "daily_limit": 50,
        }

    return {
        "platform": platform,
        "hourly_used": limit.current_hour_count,
        "hourly_limit": 10,
        "daily_used": limit.current_day_count,
        "daily_limit": 50,
    }


# --------------------------------------------------------------------------
# Combined Safety Check
# --------------------------------------------------------------------------

def can_submit_now(db: Session, settings: RuntimeSettings, company: str, platform: str) -> tuple[bool, str]:
    """Combined safety check including platform pause/rate limit.

    Returns (allowed, reason_if_blocked).
    """
    if not settings.automation_enabled:
        return False, "automation is disabled in settings"
    if is_blacklisted(company, settings):
        return False, f"company '{company}' is blacklisted"
    if not enforce_daily_cap(db, settings):
        return False, f"daily cap of {settings.max_applications_per_day} applications reached"
    if not enforce_delay(db, settings):
        return False, (
            f"minimum delay of {settings.min_delay_between_applications_seconds}s "
            "since last submission not yet elapsed"
        )

    # Platform-specific checks
    paused, reason = check_platform_paused(db, platform)
    if paused:
        return False, f"platform {platform} is paused: {reason}"

    if not check_platform_rate_limit(db, platform):
        return False, f"platform {platform} rate limit exceeded"

    return True, ""
