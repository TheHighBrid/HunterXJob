"""Shared validation, numeric clamping, redaction, and champion helpers for adapters."""
from __future__ import annotations

import math
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from improvement_kernel.runtime.redactor import TraceRedactor
from improvement_kernel.storage.db import DEFAULT_CHAMPION_VERSION, get_current_champion

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def safe_champion_version(
    session: Session,
    project: str,
    default: str = DEFAULT_CHAMPION_VERSION,
) -> str:
    """Return active champion version or fallback default without crashing if missing."""
    try:
        champion = get_current_champion(session, project)
        return champion.version if champion and champion.version else default
    except (SQLAlchemyError, RuntimeError):
        return default


def coerce_finite_float(value: Any) -> tuple[float, bool]:
    """Parse a finite float, rejecting booleans, None, NaN, and Inf."""
    if isinstance(value, bool) or value is None:
        return 0.0, False
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0, False
    if not math.isfinite(parsed):
        return 0.0, False
    return parsed, True


def coerce_unit_float(value: Any, *, default: float = 0.0) -> tuple[float, bool]:
    """Parse a finite float in [0.0, 1.0]; invalid or out-of-range inputs return (default, False)."""
    parsed, ok = coerce_finite_float(value)
    if not ok or parsed < 0.0 or parsed > 1.0:
        return default, False
    return parsed, True


def coerce_non_negative_int(value: Any, *, default: int = 0) -> tuple[int, bool]:
    """Parse a non-negative integer, rejecting booleans, NaN/Inf, strings, and negatives."""
    if isinstance(value, bool) or value is None:
        return default, False
    if isinstance(value, int):
        return (value, True) if value >= 0 else (default, False)
    if isinstance(value, float):
        if not math.isfinite(value) or value < 0:
            return default, False
        return int(value), True
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default, False
    return (parsed, True) if parsed >= 0 else (default, False)


def is_loopback_http_url(url: str) -> bool:
    """Return True only for http/https URLs targeting a loopback host."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    return parts.scheme in {"http", "https"} and (parts.hostname or "").lower() in _LOOPBACK_HOSTS


def redact_payload(payload: Any) -> Any:
    """Scrub secrets and PII from nested trace payloads."""
    return TraceRedactor().scrub_object(payload)


def redact_text(text: str | None) -> str | None:
    """Scrub secrets and PII from optional strings."""
    if text is None:
        return None
    return TraceRedactor().scrub_text(text)
