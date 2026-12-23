"""Retained-session continuity for declared human handoffs.

A paused session may resume only when the target, user, platform, posting,
region, adapter and frozen payload are all identical to the bindings recorded
before the pause.  Any drift, expiry, missing declaration, or second resume
attempt fails closed and terminates the session.  The paused session never
solves or bypasses the human action (CAPTCHA, MFA, login, identity check); it
only waits for the declared human action and then re-validates identity.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any


class HumanActionKind(str, Enum):
    CAPTCHA = "captcha"
    MFA = "mfa"
    LOGIN = "login"
    IDENTITY_VERIFICATION = "identity_verification"


class SessionState(str, Enum):
    ACTIVE = "active"
    PAUSED_FOR_HUMAN = "paused_for_human"
    RESUMED = "resumed"
    ABORTED = "aborted"
    EXPIRED = "expired"


REASON_SESSION_OPENED = "SESSION_OPENED"
REASON_SESSION_PAUSED = "SESSION_PAUSED_FOR_HUMAN_ACTION"
REASON_SESSION_RESUMED = "SESSION_RESUMED"
REASON_SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
REASON_SESSION_NOT_ACTIVE = "SESSION_NOT_ACTIVE"
REASON_SESSION_NOT_PAUSED = "SESSION_NOT_PAUSED"
REASON_SESSION_ALREADY_RESUMED = "SESSION_ALREADY_RESUMED"
REASON_SESSION_TERMINATED = "SESSION_TERMINATED"
REASON_SESSION_EXPIRED = "SESSION_EXPIRED"
REASON_SESSION_PAUSE_UNDECLARED = "SESSION_PAUSE_UNDECLARED"
REASON_IDENTITY_DRIFT = "SESSION_IDENTITY_DRIFT"
REASON_PAYLOAD_DRIFT = "SESSION_PAYLOAD_DRIFT"
REASON_INVALID_ACTION = "SESSION_INVALID_HUMAN_ACTION"
REASON_INVALID_BINDING = "SESSION_INVALID_BINDING"
REASON_SESSION_ABORTED = "SESSION_ABORTED"

_REASON_OPERATOR_STATES = {
    REASON_SESSION_OPENED: "session_active",
    REASON_SESSION_PAUSED: "awaiting_human_action",
    REASON_SESSION_RESUMED: "session_resumed",
    REASON_SESSION_EXPIRED: "session_expired_review",
    REASON_IDENTITY_DRIFT: "session_identity_drift_blocked",
    REASON_PAYLOAD_DRIFT: "session_payload_drift_blocked",
    REASON_SESSION_ALREADY_RESUMED: "session_consumed",
    REASON_SESSION_TERMINATED: "session_terminated",
    REASON_SESSION_ABORTED: "session_aborted",
}


def payload_digest(payload: dict[str, Any] | list[Any] | str | int | float | bool | None) -> str:
    """Return the canonical SHA-256 digest used for frozen-payload binding."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _normalize_now(now: datetime | None) -> datetime:
    current = now or datetime.now(UTC)
    return current if current.tzinfo else current.replace(tzinfo=UTC)


def _is_sha256(value: str) -> bool:
    if len(value) != 64:
        return False
    return all(char in "0123456789abcdef" for char in value.lower())


@dataclass(frozen=True, slots=True)
class SessionBinding:
    user_id: str
    target: str
    platform: str
    posting_id: str
    region: str
    adapter_name: str
    frozen_payload_sha256: str

    def validation_errors(self) -> list[str]:
        errors: list[str] = []
        for name in ("user_id", "target", "platform", "posting_id", "region", "adapter_name"):
            if not str(getattr(self, name) or "").strip():
                errors.append(f"{name} is required")
        if not _is_sha256(self.frozen_payload_sha256 or ""):
            errors.append("frozen_payload_sha256 must be a 64-character SHA-256 hex digest")
        return errors

    def mismatched_fields(self, other: SessionBinding) -> tuple[str, ...]:
        fields = ("user_id", "target", "platform", "posting_id", "region", "adapter_name")
        return tuple(name for name in fields if getattr(self, name) != getattr(other, name))

    @classmethod
    def from_payload(
        cls,
        *,
        user_id: str,
        target: str,
        platform: str,
        posting_id: str,
        region: str,
        adapter_name: str,
        payload: dict[str, Any] | list[Any] | str | int | float | bool | None,
    ) -> SessionBinding:
        return cls(
            user_id=user_id,
            target=target,
            platform=platform,
            posting_id=posting_id,
            region=region,
            adapter_name=adapter_name,
            frozen_payload_sha256=payload_digest(payload),
        )


@dataclass(slots=True)
class RetainedSession:
    session_id: str
    binding: SessionBinding
    state: SessionState = SessionState.ACTIVE
    paused_for: HumanActionKind | None = None
    pause_reason: str = ""
    paused_at: datetime | None = None
    expires_at: datetime | None = None
    resumed_at: datetime | None = None
    resume_count: int = 0
    terminal_reason: str = ""


@dataclass(frozen=True, slots=True)
class ContinuityDecision:
    allowed: bool
    reason_code: str
    state: SessionState
    session_id: str
    mismatched_fields: tuple[str, ...] = ()
    operator_state: str = ""

    def __post_init__(self) -> None:
        if not self.operator_state:
            object.__setattr__(
                self,
                "operator_state",
                _REASON_OPERATOR_STATES.get(self.reason_code, "session_blocked"),
            )


@dataclass(slots=True)
class SessionContinuityManager:
    _sessions: dict[str, RetainedSession] = field(default_factory=dict)

    def open_session(self, binding: SessionBinding, *, session_id: str | None = None) -> RetainedSession:
        errors = binding.validation_errors()
        if errors:
            raise ValueError(f"{REASON_INVALID_BINDING}: {'; '.join(errors)}")
        identifier = session_id or uuid.uuid4().hex
        if identifier in self._sessions:
            raise ValueError("session_id already exists")
        session = RetainedSession(session_id=identifier, binding=binding)
        self._sessions[identifier] = session
        return session

    def get(self, session_id: str) -> RetainedSession | None:
        return self._sessions.get(session_id)

    def pause(
        self,
        session_id: str,
        action: HumanActionKind | str,
        *,
        now: datetime | None = None,
        ttl_seconds: float = 900.0,
        reason: str = "",
    ) -> ContinuityDecision:
        session = self._sessions.get(session_id)
        if session is None:
            return ContinuityDecision(False, REASON_SESSION_NOT_FOUND, SessionState.ABORTED, session_id)
        if session.state is not SessionState.ACTIVE:
            return ContinuityDecision(False, REASON_SESSION_NOT_ACTIVE, session.state, session_id)
        try:
            declared = action if isinstance(action, HumanActionKind) else HumanActionKind(action)
        except ValueError:
            return ContinuityDecision(False, REASON_INVALID_ACTION, session.state, session_id)
        if ttl_seconds <= 0:
            return ContinuityDecision(False, REASON_INVALID_BINDING, session.state, session_id)
        current = _normalize_now(now)
        session.state = SessionState.PAUSED_FOR_HUMAN
        session.paused_for = declared
        session.paused_at = current
        session.expires_at = current + timedelta(seconds=float(ttl_seconds))
        session.pause_reason = reason
        return ContinuityDecision(True, REASON_SESSION_PAUSED, session.state, session_id)

    def resume(
        self,
        session_id: str,
        observed_binding: SessionBinding,
        *,
        now: datetime | None = None,
        observed_payload: dict[str, Any] | list[Any] | str | int | float | bool | None = None,
        observed_payload_sha256: str | None = None,
    ) -> ContinuityDecision:
        session = self._sessions.get(session_id)
        if session is None:
            return ContinuityDecision(False, REASON_SESSION_NOT_FOUND, SessionState.ABORTED, session_id)
        current = _normalize_now(now)

        if session.state is SessionState.RESUMED or session.resume_count > 0:
            session.terminal_reason = REASON_SESSION_ALREADY_RESUMED
            return ContinuityDecision(False, REASON_SESSION_ALREADY_RESUMED, session.state, session_id)
        if session.state is SessionState.EXPIRED:
            return ContinuityDecision(False, REASON_SESSION_EXPIRED, session.state, session_id)
        if session.state is SessionState.ABORTED:
            return ContinuityDecision(False, REASON_SESSION_TERMINATED, session.state, session_id)
        if session.state is not SessionState.PAUSED_FOR_HUMAN:
            return ContinuityDecision(False, REASON_SESSION_NOT_PAUSED, session.state, session_id)
        if session.paused_for is None:
            session.state = SessionState.ABORTED
            session.terminal_reason = REASON_SESSION_PAUSE_UNDECLARED
            return ContinuityDecision(False, REASON_SESSION_PAUSE_UNDECLARED, session.state, session_id)
        if session.expires_at is not None and current >= session.expires_at:
            session.state = SessionState.EXPIRED
            session.terminal_reason = REASON_SESSION_EXPIRED
            return ContinuityDecision(False, REASON_SESSION_EXPIRED, session.state, session_id)

        observed_errors = observed_binding.validation_errors()
        if observed_errors:
            session.state = SessionState.ABORTED
            session.terminal_reason = REASON_INVALID_BINDING
            return ContinuityDecision(False, REASON_INVALID_BINDING, session.state, session_id)

        mismatched = session.binding.mismatched_fields(observed_binding)
        if mismatched:
            session.state = SessionState.ABORTED
            session.terminal_reason = REASON_IDENTITY_DRIFT
            return ContinuityDecision(
                False,
                REASON_IDENTITY_DRIFT,
                session.state,
                session_id,
                mismatched_fields=mismatched,
            )

        observed_hash = (
            payload_digest(observed_payload)
            if observed_payload is not None
            else (observed_payload_sha256 or observed_binding.frozen_payload_sha256)
        )
        if observed_hash.lower() != session.binding.frozen_payload_sha256.lower():
            session.state = SessionState.ABORTED
            session.terminal_reason = REASON_PAYLOAD_DRIFT
            return ContinuityDecision(False, REASON_PAYLOAD_DRIFT, session.state, session_id)

        session.state = SessionState.RESUMED
        session.resumed_at = current
        session.resume_count += 1
        session.terminal_reason = ""
        return ContinuityDecision(True, REASON_SESSION_RESUMED, session.state, session_id)

    def abort(self, session_id: str, *, reason: str = REASON_SESSION_ABORTED) -> ContinuityDecision:
        session = self._sessions.get(session_id)
        if session is None:
            return ContinuityDecision(False, REASON_SESSION_NOT_FOUND, SessionState.ABORTED, session_id)
        session.state = SessionState.ABORTED
        session.terminal_reason = reason
        return ContinuityDecision(False, reason, session.state, session_id)


__all__ = [
    "ContinuityDecision",
    "HumanActionKind",
    "RetainedSession",
    "SessionBinding",
    "SessionContinuityManager",
    "SessionState",
    "payload_digest",
]
