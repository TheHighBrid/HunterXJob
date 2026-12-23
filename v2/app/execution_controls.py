"""Operational control checks for execution boundaries.

Composes the existing feature flags, adapter catalog maturity gates and circuit
breaker state into a single fail-closed decision for prepare, dry-run and final
submit actions.  Defaults remain safe: live submission is disabled, only an
explicitly certified adapter could ever bypass human review, and no adapter in
the catalog is currently ``certified_autonomous``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from sqlalchemy.orm import Session

from app.adapter_runtime import ADAPTER_CATALOG
from app.flags import is_enabled
from app.models import AdapterMaturity
from app.scheduler import circuit_state


class ControlAction(str, Enum):
    PREPARE = "prepare"
    DRY_RUN = "dry_run"
    SUBMIT = "submit"


REASON_CONTROL_CLEAR = "OPERATIONAL_CONTROL_CLEAR"
REASON_GLOBAL_KILL_SWITCH = "OPERATIONAL_GLOBAL_KILL_SWITCH"
REASON_SUBMIT_KILL_SWITCH = "OPERATIONAL_GLOBAL_SUBMIT_KILL_SWITCH"
REASON_UNKNOWN_PLATFORM = "OPERATIONAL_UNKNOWN_PLATFORM"
REASON_PLATFORM_DISABLED = "OPERATIONAL_PLATFORM_DISABLED"
REASON_CIRCUIT_OPEN = "OPERATIONAL_CIRCUIT_OPEN"
REASON_LIVE_SUBMISSION_DISABLED = "OPERATIONAL_LIVE_SUBMISSION_DISABLED"
REASON_ADAPTER_NOT_SUBMITTABLE = "OPERATIONAL_ADAPTER_NOT_SUBMITTABLE"
REASON_ADAPTER_DRY_RUN_ONLY = "OPERATIONAL_ADAPTER_DRY_RUN_ONLY"
REASON_HUMAN_APPROVAL_REQUIRED = "OPERATIONAL_HUMAN_APPROVAL_REQUIRED"
REASON_ADAPTER_DETECT_ONLY = "OPERATIONAL_ADAPTER_DETECT_ONLY"
REASON_INVALID_ACTION = "OPERATIONAL_INVALID_ACTION"

_OPERATOR_STATES = {
    REASON_CONTROL_CLEAR: "controls_clear",
    REASON_GLOBAL_KILL_SWITCH: "global_kill_switch_engaged",
    REASON_SUBMIT_KILL_SWITCH: "submit_kill_switch_engaged",
    REASON_UNKNOWN_PLATFORM: "unknown_platform_blocked",
    REASON_PLATFORM_DISABLED: "platform_disabled_blocked",
    REASON_CIRCUIT_OPEN: "circuit_breaker_open_blocked",
    REASON_LIVE_SUBMISSION_DISABLED: "live_submission_disabled_default",
    REASON_ADAPTER_NOT_SUBMITTABLE: "adapter_detect_only_blocked",
    REASON_ADAPTER_DRY_RUN_ONLY: "adapter_dry_run_only_blocked",
    REASON_HUMAN_APPROVAL_REQUIRED: "human_approval_required",
    REASON_ADAPTER_DETECT_ONLY: "adapter_detect_only_blocked",
    REASON_INVALID_ACTION: "invalid_action_blocked",
}


@dataclass(frozen=True, slots=True)
class ControlDecision:
    allowed: bool
    reason_code: str
    action: str
    platform: str
    operator_state: str
    detail: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "allowed": self.allowed,
            "reason_code": self.reason_code,
            "action": self.action,
            "platform": self.platform,
            "operator_state": self.operator_state,
            "detail": self.detail,
        }


def _decision(
    allowed: bool,
    reason: str,
    action: str,
    platform: str,
    detail: str = "",
) -> ControlDecision:
    return ControlDecision(
        allowed=allowed,
        reason_code=reason,
        action=action,
        platform=platform,
        operator_state=_OPERATOR_STATES.get(reason, "controls_blocked"),
        detail=detail,
    )


def evaluate_execution_controls(
    db: Session,
    platform: str,
    action: ControlAction | str,
    *,
    human_approval_valid: bool = False,
    now: datetime | None = None,
) -> ControlDecision:
    """Return a fail-closed operational control decision for ``platform``."""
    try:
        requested = action if isinstance(action, ControlAction) else ControlAction(action)
    except ValueError:
        return _decision(False, REASON_INVALID_ACTION, str(action), platform)
    platform_key = (platform or "").strip().lower()
    action_value = requested.value

    if is_enabled(db, "global_kill_switch"):
        return _decision(False, REASON_GLOBAL_KILL_SWITCH, action_value, platform_key, "global kill switch is engaged")
    if requested is ControlAction.SUBMIT and is_enabled(db, "global_submit_kill_switch"):
        return _decision(
            False,
            REASON_SUBMIT_KILL_SWITCH,
            action_value,
            platform_key,
            "global submit kill switch is engaged",
        )

    info = ADAPTER_CATALOG.get(platform_key)
    if info is None:
        return _decision(False, REASON_UNKNOWN_PLATFORM, action_value, platform_key, "platform is not in adapter catalog")
    if not is_enabled(db, info.feature_flag):
        return _decision(
            False,
            REASON_PLATFORM_DISABLED,
            action_value,
            platform_key,
            f"{platform_key} adapter is disabled",
        )
    if info.maturity in {AdapterMaturity.unsupported, AdapterMaturity.detect_only}:
        reason = REASON_ADAPTER_DETECT_ONLY if requested is not ControlAction.SUBMIT else REASON_ADAPTER_NOT_SUBMITTABLE
        return _decision(
            False,
            reason,
            action_value,
            platform_key,
            f"{platform_key} maturity is {info.maturity.value}",
        )

    if requested is ControlAction.SUBMIT:
        if circuit_state(db, platform_key, now=now) != "closed":
            return _decision(False, REASON_CIRCUIT_OPEN, action_value, platform_key, "adapter circuit breaker is not closed")
        if not is_enabled(db, "allow_live_submission"):
            return _decision(
                False,
                REASON_LIVE_SUBMISSION_DISABLED,
                action_value,
                platform_key,
                "allow_live_submission is disabled by default",
            )
        if info.maturity is AdapterMaturity.dry_run:
            return _decision(
                False,
                REASON_ADAPTER_DRY_RUN_ONLY,
                action_value,
                platform_key,
                f"{platform_key} is dry_run only",
            )
        if info.maturity is AdapterMaturity.human_reviewed_submit and not human_approval_valid:
            return _decision(
                False,
                REASON_HUMAN_APPROVAL_REQUIRED,
                action_value,
                platform_key,
                "a valid one-time human approval is required for human_reviewed_submit adapters",
            )

    return _decision(True, REASON_CONTROL_CLEAR, action_value, platform_key)


__all__ = [
    "ControlAction",
    "ControlDecision",
    "evaluate_execution_controls",
]
