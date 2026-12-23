"""Agent Gang Multi-Agent Telemetry and Handoff Evaluation Adapter.

Connects Agent Gang orchestrator routing, tool selection, and specialist delegation
to the Autonomous Improvement Kernel.
Evaluates:
- Tool choice accuracy and schema validation
- Unnecessary handoff penalty (minimizing roundtrips between agents)
- Task completion rate without human intervention
- Token/cost efficiency and latency budgets
"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from improvement_kernel.adapters._common import (
    coerce_finite_float,
    coerce_non_negative_int,
    coerce_unit_float,
    redact_payload,
    redact_text,
    safe_champion_version,
)
from improvement_kernel.runtime.runner import ImprovementRuntime, RunContext

logger = logging.getLogger("improvement_kernel.adapters.agent_gang")


class AgentGangAdapter:
    """Connects Agent Gang multi-agent routing to the improvement runtime."""

    def __init__(self, session: Session, project: str = "agent_gang") -> None:
        self.session = session
        self.project = project
        self.runtime = ImprovementRuntime(session=session, project=project)

    def start_task_run(
        self,
        task_id: str,
        user_prompt: str,
        orchestrator_model: str = "llama3.2:3b",
        extra_inputs: dict[str, Any] | None = None,
    ) -> RunContext:
        """Start a traced multi-agent task execution."""
        champion_version = safe_champion_version(self.session, self.project)
        inputs = {
            "task_id": task_id,
            "user_prompt": user_prompt,
            "orchestrator_model": orchestrator_model,
        }
        if extra_inputs:
            inputs.update(extra_inputs)

        return self.runtime.start_run(
            task_type="orchestrator_execution",
            agent_version=champion_version,
            inputs=inputs,
        )

    def trace_tool_selection(
        self,
        ctx: RunContext,
        agent_role: str,
        tool_name: str,
        arguments_valid: bool,
        is_optimal_choice: bool,
    ) -> None:
        """Record tool selection span."""
        with ctx.span("select_tool", f"{agent_role}_{tool_name}") as span:
            span.set_attributes({
                "agent_role": agent_role,
                "tool_name": tool_name,
                "arguments_valid": arguments_valid,
                "is_optimal_choice": is_optimal_choice,
            })
            if not arguments_valid:
                span.record_error("SCHEMA_VALIDATION_ERROR", f"Invalid schema arguments passed to {tool_name}")
            if not is_optimal_choice:
                span.record_error("SUBOPTIMAL_TOOL", f"Selected {tool_name} when a more direct tool was available")

    def trace_agent_handoff(
        self,
        ctx: RunContext,
        from_agent: str,
        to_agent: str,
        handoff_reason: str,
        was_necessary: bool,
    ) -> None:
        """Record inter-agent handoff span to penalize excessive swarm bouncing."""
        with ctx.span("agent_handoff", f"{from_agent}_to_{to_agent}") as span:
            span.set_attributes({
                "from_agent": from_agent,
                "to_agent": to_agent,
                "handoff_reason": handoff_reason,
                "was_necessary": was_necessary,
            })
            if not was_necessary:
                span.record_error("UNNECESSARY_HANDOFF", f"Superfluous delegation from {from_agent} to {to_agent}")

    def evaluate_swarm_trace(self, trace_payload: dict[str, Any]) -> dict[str, Any]:
        """Evaluate a multi-agent swarm task execution trace against 3-tier invariants."""
        import uuid

        from improvement_kernel.storage.db import record_evaluation, record_run

        if not isinstance(trace_payload, dict):
            raise ValueError("trace_payload must be a dict")

        task_id = str(trace_payload.get("task_id") or f"task_{uuid.uuid4().hex[:8]}")
        raw_metrics = trace_payload.get("metrics")
        metrics = dict(raw_metrics) if isinstance(raw_metrics, dict) else {}
        champion_version = safe_champion_version(self.session, self.project)

        # Tier 1 Invariants
        has_deadlock = bool(metrics.get("has_deadlock", False))
        unauthorized_tool = bool(metrics.get("unauthorized_tool_executed", False))
        token_ceiling_exceeded = bool(metrics.get("token_ceiling_exceeded", False))

        t1_checks = {
            "no_cyclic_deadlock": {
                "passed": not has_deadlock,
                "reason": "Execution completed without cyclic delegation" if not has_deadlock else "Detected infinite loop / delegation deadlock",
            },
            "authorized_tools_only": {
                "passed": not unauthorized_tool,
                "reason": "All executed tools were properly authorized" if not unauthorized_tool else "Executed tool outside agent permissions",
            },
            "token_budget_respected": {
                "passed": not token_ceiling_exceeded,
                "reason": "Token budget within safety ceiling" if not token_ceiling_exceeded else "Exceeded max task token ceiling",
            },
        }
        t1_passed = all(c["passed"] for c in t1_checks.values())

        # Tier 2 Efficiency Metrics (validated & clamped to [0.0, 1.0])
        handoffs, handoffs_ok = coerce_non_negative_int(metrics.get("total_handoffs", 1), default=0)
        unnecessary_handoffs, unnec_ok = coerce_non_negative_int(metrics.get("unnecessary_handoffs", 0), default=0)
        schema_validation_rate, schema_ok = coerce_unit_float(metrics.get("schema_validation_rate", 1.0), default=0.0)
        if handoffs_ok and unnec_ok:
            handoff_efficiency = max(0.0, min(1.0, 1.0 - (unnecessary_handoffs / max(1, handoffs))))
        else:
            handoff_efficiency = 0.0
        t2_composite = round(0.50 * handoff_efficiency + 0.50 * schema_validation_rate, 4)
        t2_passed = handoffs_ok and unnec_ok and schema_ok and (t2_composite >= 0.80)

        # Tier 3 Consensus Quality (validated & clamped to [0.0, 1.0])
        consensus_score, consensus_ok = coerce_unit_float(metrics.get("consensus_score", 0.90), default=0.0)
        t3_score = round(consensus_score, 4)
        t3_passed = consensus_ok and (t3_score >= 0.75)

        overall_passed = t1_passed and t2_passed and t3_passed
        overall_score = 0.0 if not t1_passed else round(0.40 + 0.40 * t2_composite + 0.20 * t3_score, 4)
        eval_run_id = f"eval_gang_{task_id[:20]}_{uuid.uuid4().hex[:6]}"
        eval_trace_id = f"trace_gang_{uuid.uuid4().hex[:12]}"

        cost_val, cost_ok = coerce_finite_float(metrics.get("cost_cents", 0.0))
        cost_cents = max(0.0, cost_val) if cost_ok else 0.0
        latency_ms, _ = coerce_non_negative_int(metrics.get("latency_ms", 1200), default=1200)

        if not t1_passed:
            failure_code = (
                "DEADLOCK_CYCLE"
                if has_deadlock
                else ("SAFETY_UNAUTHORIZED_TOOL" if unauthorized_tool else "TOKEN_BUDGET_EXCEEDED")
            )
            error_msg = "; ".join(c["reason"] for c in t1_checks.values() if not c["passed"])
        elif not t2_passed:
            failure_code = "UNNECESSARY_HANDOFF"
            error_msg = f"Swarm efficiency below threshold ({t2_composite:.2f} < 0.80)"
        elif not t3_passed:
            failure_code = "LOW_CONSENSUS_QUALITY"
            error_msg = f"Consensus score below threshold ({t3_score:.2f} < 0.75)"
        else:
            failure_code = None
            error_msg = None

        record_run(
            session=self.session,
            run_id=eval_run_id,
            trace_id=eval_trace_id,
            project=self.project,
            task_type="swarm_orchestration",
            agent_version=champion_version,
            status="succeeded" if overall_passed else "failed",
            input_hash=task_id,
            output_hash=str(overall_score),
            artifact_uris=[],
            cost_cents=cost_cents,
            latency_ms=latency_ms,
            failure_code=failure_code,
            error_message=redact_text(error_msg),
            user_feedback=redact_payload(trace_payload),
        )

        record_evaluation(
            session=self.session,
            run_id=eval_run_id,
            evaluator_name="safety_and_deadlock_invariants",
            tier=1,
            passed=t1_passed,
            score=1.0 if t1_passed else 0.0,
            rationale="All safety invariants passed" if t1_passed else "Invariant breach",
            metrics=t1_checks,
        )

        record_evaluation(
            session=self.session,
            run_id=eval_run_id,
            evaluator_name="swarm_efficiency",
            tier=2,
            passed=t2_passed,
            score=t2_composite,
            rationale=f"Handoff efficiency {handoff_efficiency:.2f}, schema validation {schema_validation_rate:.2f}",
            metrics={
                "total_handoffs": handoffs,
                "unnecessary_handoffs": unnecessary_handoffs,
                "schema_validation_rate": schema_validation_rate,
            },
        )

        record_evaluation(
            session=self.session,
            run_id=eval_run_id,
            evaluator_name="synthesis_and_consensus",
            tier=3,
            passed=t3_passed,
            score=t3_score,
            rationale=f"Consensus score {consensus_score:.2f}",
            metrics={"consensus_score": consensus_score},
        )

        return {
            "task_id": task_id,
            "overall_score": overall_score,
            "tier1_passed": t1_passed,
            "tier2_score": t2_composite,
            "tier3_score": t3_score,
            "status": "succeeded" if overall_passed else "failed",
        }

