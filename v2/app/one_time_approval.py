"""One-time approval binding for the final submit boundary.

An approval is bound to the exact applicant, user, target, platform, posting,
region, adapter, action and frozen payload hash.  Consuming it is atomic and
irreversible: a consumed approval can never be reused, and a binding mismatch
revokes the approval rather than allowing a retry with drifted inputs.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum
from typing import Any


class ApprovalState(str, Enum):
    PENDING = "pending"
    CONSUMED = "consumed"
    EXPIRED = "expired"
    REVOKED = "revoked"


REASON_APPROVAL_ISSUED = "APPROVAL_ISSUED"
REASON_APPROVAL_CONSUMED = "APPROVAL_CONSUMED_ONCE"
REASON_APPROVAL_NOT_FOUND = "APPROVAL_NOT_FOUND"
REASON_APPROVAL_ALREADY_CONSUMED = "APPROVAL_ALREADY_CONSUMED"
REASON_APPROVAL_EXPIRED = "APPROVAL_EXPIRED"
REASON_APPROVAL_REVOKED = "APPROVAL_REVOKED"
REASON_APPROVAL_BINDING_MISMATCH = "APPROVAL_BINDING_MISMATCH"
REASON_APPROVAL_INVALID = "APPROVAL_INVALID_BINDING"

_OPERATOR_STATES = {
    REASON_APPROVAL_ISSUED: "approval_pending",
    REASON_APPROVAL_CONSUMED: "approval_consumed_once",
    REASON_APPROVAL_ALREADY_CONSUMED: "approval_consumed_blocked",
    REASON_APPROVAL_EXPIRED: "approval_expired_review",
    REASON_APPROVAL_REVOKED: "approval_revoked",
    REASON_APPROVAL_BINDING_MISMATCH: "approval_binding_mismatch_blocked",
}


def payload_digest(payload: dict[str, Any] | list[Any] | str | int | float | bool | None) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _normalize_now(now: datetime | None) -> datetime:
    current = now or datetime.now(UTC)
    return current if current.tzinfo else current.replace(tzinfo=UTC)


def _is_sha256(value: str) -> bool:
    return len(value) == 64 and all(char in "0123456789abcdef" for char in value.lower())


@dataclass(frozen=True, slots=True)
class ApprovalBinding:
    applicant_id: str
    user_id: str
    target: str
    platform: str
    posting_id: str
    region: str
    adapter_name: str
    frozen_payload_sha256: str
    action: str = "submit"

    def validation_errors(self) -> list[str]:
        errors: list[str] = []
        for name in ("applicant_id", "user_id", "target", "platform", "posting_id", "region", "adapter_name", "action"):
            if not str(getattr(self, name) or "").strip():
                errors.append(f"{name} is required")
        if not _is_sha256(self.frozen_payload_sha256 or ""):
            errors.append("frozen_payload_sha256 must be a 64-character SHA-256 hex digest")
        return errors

    def mismatched_fields(self, other: ApprovalBinding) -> tuple[str, ...]:
        fields = (
            "applicant_id",
            "user_id",
            "target",
            "platform",
            "posting_id",
            "region",
            "adapter_name",
            "action",
        )
        mismatches = [name for name in fields if getattr(self, name) != getattr(other, name)]
        if self.frozen_payload_sha256.lower() != other.frozen_payload_sha256.lower():
            mismatches.append("frozen_payload_sha256")
        return tuple(mismatches)

    @classmethod
    def from_payload(
        cls,
        *,
        applicant_id: str,
        user_id: str,
        target: str,
        platform: str,
        posting_id: str,
        region: str,
        adapter_name: str,
        payload: dict[str, Any] | list[Any] | str | int | float | bool | None,
        action: str = "submit",
    ) -> ApprovalBinding:
        return cls(
            applicant_id=applicant_id,
            user_id=user_id,
            target=target,
            platform=platform,
            posting_id=posting_id,
            region=region,
            adapter_name=adapter_name,
            frozen_payload_sha256=payload_digest(payload),
            action=action,
        )


@dataclass(slots=True)
class ApprovalRecord:
    approval_id: str
    binding: ApprovalBinding
    state: ApprovalState = ApprovalState.PENDING
    issued_at: datetime | None = None
    expires_at: datetime | None = None
    consumed_at: datetime | None = None
    terminal_reason: str = ""


@dataclass(frozen=True, slots=True)
class ApprovalDecision:
    allowed: bool
    reason_code: str
    state: ApprovalState
    approval_id: str
    mismatched_fields: tuple[str, ...] = ()
    operator_state: str = ""

    def __post_init__(self) -> None:
        if not self.operator_state:
            object.__setattr__(
                self,
                "operator_state",
                _OPERATOR_STATES.get(self.reason_code, "approval_blocked"),
            )


@dataclass(slots=True)
class OneTimeApprovalLedger:
    _records: dict[str, ApprovalRecord] = field(default_factory=dict)

    def issue(
        self,
        binding: ApprovalBinding,
        *,
        now: datetime | None = None,
        ttl_seconds: float = 300.0,
        approval_id: str | None = None,
    ) -> ApprovalRecord:
        errors = binding.validation_errors()
        if errors:
            raise ValueError(f"{REASON_APPROVAL_INVALID}: {'; '.join(errors)}")
        if ttl_seconds <= 0:
            raise ValueError("approval ttl must be positive")
        identifier = approval_id or uuid.uuid4().hex
        if identifier in self._records:
            raise ValueError("approval_id already exists")
        issued = _normalize_now(now)
        record = ApprovalRecord(
            approval_id=identifier,
            binding=binding,
            state=ApprovalState.PENDING,
            issued_at=issued,
            expires_at=issued + timedelta(seconds=float(ttl_seconds)),
        )
        self._records[identifier] = record
        return record

    def get(self, approval_id: str) -> ApprovalRecord | None:
        return self._records.get(approval_id)

    def revoke(self, approval_id: str) -> ApprovalDecision:
        record = self._records.get(approval_id)
        if record is None:
            return ApprovalDecision(False, REASON_APPROVAL_NOT_FOUND, ApprovalState.REVOKED, approval_id)
        if record.state is ApprovalState.CONSUMED:
            return ApprovalDecision(False, REASON_APPROVAL_ALREADY_CONSUMED, record.state, approval_id)
        record.state = ApprovalState.REVOKED
        record.terminal_reason = REASON_APPROVAL_REVOKED
        return ApprovalDecision(False, REASON_APPROVAL_REVOKED, record.state, approval_id)

    def consume(
        self,
        approval_id: str,
        observed_binding: ApprovalBinding,
        *,
        now: datetime | None = None,
    ) -> ApprovalDecision:
        record = self._records.get(approval_id)
        if record is None:
            return ApprovalDecision(False, REASON_APPROVAL_NOT_FOUND, ApprovalState.REVOKED, approval_id)

        current = _normalize_now(now)
        if record.state is ApprovalState.CONSUMED:
            return ApprovalDecision(False, REASON_APPROVAL_ALREADY_CONSUMED, record.state, approval_id)
        if record.state is ApprovalState.REVOKED:
            return ApprovalDecision(False, REASON_APPROVAL_REVOKED, record.state, approval_id)
        if record.state is ApprovalState.EXPIRED:
            return ApprovalDecision(False, REASON_APPROVAL_EXPIRED, record.state, approval_id)
        if record.expires_at is not None and current >= record.expires_at:
            record.state = ApprovalState.EXPIRED
            record.terminal_reason = REASON_APPROVAL_EXPIRED
            return ApprovalDecision(False, REASON_APPROVAL_EXPIRED, record.state, approval_id)

        observed_errors = observed_binding.validation_errors()
        if observed_errors:
            record.state = ApprovalState.REVOKED
            record.terminal_reason = REASON_APPROVAL_BINDING_MISMATCH
            return ApprovalDecision(
                False,
                REASON_APPROVAL_BINDING_MISMATCH,
                record.state,
                approval_id,
                mismatched_fields=("invalid_binding",),
            )
        mismatched = record.binding.mismatched_fields(observed_binding)
        if mismatched:
            record.state = ApprovalState.REVOKED
            record.terminal_reason = REASON_APPROVAL_BINDING_MISMATCH
            return ApprovalDecision(
                False,
                REASON_APPROVAL_BINDING_MISMATCH,
                record.state,
                approval_id,
                mismatched_fields=mismatched,
            )

        record.state = ApprovalState.CONSUMED
        record.consumed_at = current
        return ApprovalDecision(True, REASON_APPROVAL_CONSUMED, record.state, approval_id)


__all__ = [
    "ApprovalBinding",
    "ApprovalDecision",
    "ApprovalRecord",
    "ApprovalState",
    "OneTimeApprovalLedger",
    "payload_digest",
]
