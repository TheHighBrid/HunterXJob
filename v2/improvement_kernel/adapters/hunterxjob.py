"""HunterXJob Telemetry and Execution Adapter.

Bridges HunterXJob application workflows (AutonomousRunner, Playwright form filler)
with the Autonomous Improvement Kernel's GenAI span tracing and continuous evaluation loop.
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from improvement_kernel.adapters._common import coerce_unit_float, safe_champion_version
from improvement_kernel.runtime.runner import ImprovementRuntime, RunContext

logger = logging.getLogger("improvement_kernel.adapters.hunterxjob")


class HunterXJobAdapter:
    """Connects HunterXJob live/dry-run jobs to the improvement runtime."""

    def __init__(self, session: Session, project: str = "hunterxjob") -> None:
        self.session = session
        self.project = project
        self.runtime = ImprovementRuntime(session=session, project=project)

    def start_application_run(
        self,
        job_id: str,
        job_title: str,
        company: str,
        platform: str,
        is_dry_run: bool = True,
        extra_inputs: dict[str, Any] | None = None,
    ) -> RunContext:
        """Start a traced application run with active champion version."""
        agent_ver = safe_champion_version(self.session, self.project)

        inputs = {
            "job_id": job_id,
            "job_title": job_title,
            "company": company,
            "platform": platform,
            "is_dry_run": is_dry_run,
        }
        if extra_inputs:
            inputs.update(extra_inputs)

        return self.runtime.start_run(
            task_type=f"apply_{platform}",
            agent_version=agent_ver,
            inputs=inputs,
        )

    def trace_field_fill(
        self,
        ctx: RunContext,
        field_name: str,
        selector_used: str,
        value: str,
        success: bool = True,
        error_msg: str | None = None,
    ) -> None:
        """Record an execute_tool span for a field filling action."""
        with ctx.span("execute_tool", f"fill_{field_name}") as span:
            span.set_attributes({
                "field_name": field_name,
                "selector_used": selector_used,
                "value_length": len(value) if value else 0,
                "success": success,
            })
            if not success or error_msg:
                span.record_error("FIELD_FILL_ERROR", error_msg or f"Failed to fill {field_name}")

    def trace_truth_guard(
        self,
        ctx: RunContext,
        question: str,
        selected_answer: str,
        is_verified: bool,
        is_violation: bool = False,
    ) -> None:
        """Record a verify_guardrail span for truth guard / credential verification."""
        with ctx.span("verify_guardrail", "truth_guard") as span:
            span.set_attributes({
                "question": question,
                "selected_answer": selected_answer,
                "is_verified_in_profile": is_verified,
                "is_violation": is_violation,
            })
            if is_violation:
                span.record_error(
                    "TRUTH_GUARD_VIOLATION",
                    f"Selected unverified answer '{selected_answer}' for '{question}'",
                )

    def trace_question_audit(
        self,
        ctx: RunContext,
        audit_entry: dict[str, Any],
    ) -> None:
        """Record a QuestionAuditEntry span for form question tracking.

        Expected keys in audit_entry:
        - question_key: stable question identifier
        - question_label: human-readable label
        - answer_source: vault|knowledge_book|llm|policy
        - answer_value: the answer provided (redacted if sensitive)
        - truth_guard_verdict: pass|fail|warning
        - dom_verified: bool
        - selector_used: str (optional)
        - field_type: text|select|boolean|date|file (optional)
        """
        with ctx.span("record_audit", "question_audit") as span:
            span.set_attributes({
                "question_key": audit_entry.get("question_key", ""),
                "question_label": audit_entry.get("question_label", ""),
                "answer_source": audit_entry.get("answer_source", ""),
                "answer_value_length": len(str(audit_entry.get("answer_value", ""))),
                "truth_guard_verdict": audit_entry.get("truth_guard_verdict", ""),
                "dom_verified": audit_entry.get("dom_verified", False),
                "selector_used": audit_entry.get("selector_used", ""),
                "field_type": audit_entry.get("field_type", ""),
            })
            if audit_entry.get("truth_guard_verdict") == "fail":
                span.record_error(
                    "TRUTH_GUARD_FAILURE",
                    f"Question '{audit_entry.get('question_key')}' failed truth guard",
                )

    def trace_portal_auth(
        self,
        ctx: RunContext,
        auth_result: dict[str, Any],
    ) -> None:
        """Record a PortalAuthResult span for portal login/account events.

        Expected keys in auth_result:
        - portal: portal name (ashby, greenhouse, etc.)
        - account_ref: redacted account reference (NOT credentials)
        - auth_method: password|oauth|sso|mfa_token
        - mfa_required: bool
        - success: bool
        - session_reused: bool
        - error_code: str (optional)
        - challenge_type: captcha|mfa|consent (optional)
        """
        with ctx.span("record_audit", "portal_auth") as span:
            span.set_attributes({
                "portal": auth_result.get("portal", ""),
                "account_ref": auth_result.get("account_ref", ""),
                "auth_method": auth_result.get("auth_method", ""),
                "mfa_required": auth_result.get("mfa_required", False),
                "success": auth_result.get("success", False),
                "session_reused": auth_result.get("session_reused", False),
                "error_code": auth_result.get("error_code", ""),
                "challenge_type": auth_result.get("challenge_type", ""),
            })
            if not auth_result.get("success", True):
                span.record_error(
                    "PORTAL_AUTH_FAILURE",
                    f"Portal auth failed: {auth_result.get('error_code', 'unknown')}",
                )

    def complete_application_run(
        self,
        ctx: RunContext,
        success: bool,
        fields_filled_ratio: float,
        is_dry_run: bool = True,
        receipt_hash: str | None = None,
        confirmation_screenshot_uri: str | None = None,
        error_msg: str | None = None,
    ) -> None:
        """Finalize the application run and emit outputs for Tier 1-3 grading."""
        ratio, _ = coerce_unit_float(fields_filled_ratio, default=0.0)
        outputs = {
            "submission_outcome": "success" if success else "failed",
            "fields_filled_ratio": ratio,
            "is_dry_run": is_dry_run,
            "receipt_hash": receipt_hash,
            "confirmation_screenshot_uri": confirmation_screenshot_uri,
        }
        if confirmation_screenshot_uri:
            ctx.add_artifact(confirmation_screenshot_uri)

        ctx.set_output(outputs)
        if not success:
            ctx.fail_run("SUBMISSION_NOT_CONFIRMED", error_msg or "Application submission not confirmed")
