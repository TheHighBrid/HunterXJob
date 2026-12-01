"""Policy revalidation service for manual review tasks.

Automatically re-evaluates open review tasks against updated candidate profile facts,
the answer vault catalog, Truth Guard constraints, and material claims verification.
When blockers are satisfied and safety invariants hold (kill switch off, employer not
blacklisted, not already submitted, materials approved when present), marks the task
resolved and promotes the application to ``ready_to_apply``.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.autonomous_material_verification import verify_job_materials_claims
from app.config import Settings
from app.decisioning import Decision
from app.flags import kill_switch_engaged
from app.material_store import materials_for, materials_ready
from app.models import Application, Job, PipelineStage, ReviewTask
from app.pipeline import deterministic_gate, transition
from app.profile import VerifiedProfile, verified_profile
from app.question_catalog import QUESTION_CATALOG
from app.state_machine import can_transition
from app.truth_guard import audit_form_answers

logger = logging.getLogger(__name__)

REVALIDATABLE_REASONS = frozenset({
    "decision_review",
    "ambiguous_question",
    "legal_answer_missing",
    "sensitive_answer_missing",
    "unsupported_control",
    "materials_review",
})

_SUBMISSION_STAGES = frozenset({
    PipelineStage.submitted.value,
    PipelineStage.confirmed.value,
    PipelineStage.submission_uncertain.value,
})


def _get_stored_answers(db: Session) -> dict[str, str]:
    """Fetch all known answers from the answer_policies table."""
    try:
        from app.models import AnswerPolicy
        rows = db.execute(select(AnswerPolicy.key, AnswerPolicy.value)).all()
        return {r[0]: r[1] for r in rows if r[0] and r[1]}
    except SQLAlchemyError as exc:
        logger.debug("Could not load answer_policies: %s", exc)
        return {}


def _is_blacklisted(job: Job | None, settings: Settings | None) -> bool:
    if job is None or settings is None:
        return False
    blacklisted = {name.strip().lower() for name in settings.blacklisted_company_list if name.strip()}
    return (job.company or "").strip().lower() in blacklisted


def _key_mentioned_in_detail(key: str, detail_lower: str) -> bool:
    """Match a catalog/policy key in task.detail on token boundaries."""
    k_lower = (key or "").strip().lower()
    if len(k_lower) < 3 or not detail_lower:
        return False
    pattern = re.compile(rf"(?<![a-z0-9_.]){re.escape(k_lower)}(?![a-z0-9_.])")
    return bool(pattern.search(detail_lower))


def _lookup_stored_answer(bk: str, stored_lower: dict[str, str]) -> str | None:
    """Match blocked field key exactly or by dotted canonical suffix (never arbitrary substring)."""
    if not bk:
        return None
    if bk in stored_lower:
        return stored_lower[bk]
    bk_suffix = bk.split(".")[-1]
    if len(bk_suffix) < 4:
        return None
    for sa, sv in stored_lower.items():
        if sa.split(".")[-1] == bk_suffix:
            return sv
    return None


def _passes_truth_guard(
    key: str,
    value: Any,
    label: str,
    profile: VerifiedProfile,
) -> bool:
    """Return True if the candidate answer does not violate Truth Guard credential rules."""
    check_key = key or label or "answer"
    return not audit_form_answers({check_key: value}, profile, labels={check_key: label or check_key})


def _load_existing_answers(app: Application | None) -> dict[str, Any]:
    if app is None or not app.answers_json:
        return {}
    try:
        loaded = json.loads(app.answers_json)
        return loaded if isinstance(loaded, dict) else {}
    except (json.JSONDecodeError, TypeError) as exc:
        logger.debug("Invalid answers_json on application %s: %s", getattr(app, "id", None), exc)
        return {}


def _reject_task_and_job(
    db: Session,
    task: ReviewTask,
    job: Job | None,
    app: Application | None,
    reason_msg: str,
) -> dict[str, Any]:
    task.status = "rejected"
    task.resolved_at = datetime.now(UTC)
    note = f"[Auto-rejected on revalidation: {reason_msg}]"
    task.detail = f"{task.detail} {note}".strip() if task.detail else note
    db.add(task)
    if job is not None and can_transition(job.stage, PipelineStage.rejected.value):
        transition(db, job, PipelineStage.rejected, reason_msg)
    if app is not None and app.stage not in _SUBMISSION_STAGES:
        app.stage = PipelineStage.rejected.value
        db.add(app)
    db.commit()
    return {
        "task_id": task.id,
        "status": "rejected",
        "revalidated": True,
        "resolved": False,
        "promoted_to_ready": False,
        "reason": reason_msg,
    }


def _open_result(task: ReviewTask, reason: str, *, revalidated: bool = True) -> dict[str, Any]:
    return {
        "task_id": task.id,
        "status": task.status,
        "revalidated": revalidated,
        "resolved": False,
        "promoted_to_ready": False,
        "reason": reason,
    }


def revalidate_single_task(
    db: Session,
    task: ReviewTask,
    settings: Settings | None = None,
    stored_answers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Revalidate a single open ReviewTask against candidate facts, answers, and safety gates."""
    if task.status != "open":
        return _open_result(task, f"Task is already {task.status}", revalidated=False)

    app = task.application or (db.get(Application, task.application_id) if task.application_id else None)
    job = (db.get(Job, task.job_id) if task.job_id else None) or (app.job if app else None)

    if (job and job.stage in _SUBMISSION_STAGES) or (app and app.stage in _SUBMISSION_STAGES):
        return _open_result(task, "Application already reached a submission stage; revalidation skipped")

    reason = task.reason_code

    if _is_blacklisted(job, settings):
        msg = f"Company {job.company} is on exclusion list"
        if reason == "decision_review":
            return _reject_task_and_job(db, task, job, app, msg)
        return _open_result(task, msg)

    if stored_answers is None:
        stored_answers = _get_stored_answers(db)

    profile = verified_profile(db)
    can_resolve = False
    resolution_note = ""
    resolved_answers: dict[str, Any] = {}
    resolved_labels: dict[str, str] = {}

    # 1. Decision Review Revalidation
    if reason == "decision_review":
        if job is not None and settings is not None:
            report = deterministic_gate(job, settings)
            if report.decision == Decision.REJECT:
                return _reject_task_and_job(db, task, job, app, report.reason)
            if report.decision == Decision.REVIEW:
                return _open_result(task, f"Still requires review: {report.reason}")

        if len(profile.facts) >= 5:
            can_resolve = True
            resolution_note = "Deterministic eligibility and profile facts confirmed; decision review satisfied"

    # 2. Materials Review Revalidation
    elif reason == "materials_review":
        if job is not None:
            artifact_dir = getattr(settings, "artifact_dir", None) if settings is not None else None
            claims_check = verify_job_materials_claims(db, job, profile=profile, artifact_dir=artifact_dir)
            if claims_check["truth_grounded"] and claims_check["unsupported_count"] == 0:
                if app is not None and not materials_ready(db, app):
                    return _open_result(task, "Materials require owner approval before promotion")
                can_resolve = True
                resolution_note = "Materials verified: 100% truth-grounded claims against profile"

    # 3. Question & Control Revalidations
    elif reason in {"ambiguous_question", "legal_answer_missing", "sensitive_answer_missing", "unsupported_control"}:
        from app.knowledge_book import KnowledgeBook
        from app.option_derivation import derive_option

        task_detail = task.detail or ""
        bfs: list[Any] = []
        if app and app.validation_json:
            try:
                vdata = json.loads(app.validation_json)
                bfs = vdata.get("blocked_fields") or []
            except (json.JSONDecodeError, TypeError, AttributeError) as exc:
                logger.debug("Invalid validation_json on application %s: %s", app.id, exc)
                bfs = []

        stored_lower = {k.lower(): v for k, v in stored_answers.items()}

        if bfs:
            kb = KnowledgeBook.from_database(db)
            all_resolved = True
            failure_reason = "Blocker conditions remain unresolved"
            for bf in bfs:
                if isinstance(bf, dict):
                    if bf.get("required") is False:
                        continue
                    bk = str(bf.get("key") or bf.get("name") or "").lower()
                    blabel = str(bf.get("label") or bf.get("question") or bk)
                    bopts = list(bf.get("options") or [])
                    breason = str(bf.get("reason") or "")
                else:
                    bk = str(bf).lower()
                    blabel = str(bf)
                    bopts = []
                    breason = ""

                if "unsupported" in breason.lower():
                    all_resolved = False
                    failure_reason = "Unsupported form control requires adapter update or manual fill"
                    break

                accepted_val: Any = None
                stored_val = _lookup_stored_answer(bk, stored_lower)
                if stored_val is not None:
                    opt_ok = not bopts or derive_option(bk, stored_val, bopts) or kb._match_option(stored_val, bopts)
                    if opt_ok:
                        if _passes_truth_guard(bk, stored_val, blabel, profile):
                            accepted_val = stored_val
                        else:
                            all_resolved = False
                            failure_reason = f"Stored answer for {bk or blabel!r} failed Truth Guard"
                            break

                if accepted_val is None:
                    ans_val, _ans_reason = kb.resolve_screening_question(blabel, bopts or None)
                    if ans_val is not None:
                        opt_ok = (
                            not bopts
                            or derive_option(bk or "custom", ans_val, bopts)
                            or kb._match_option(str(ans_val), bopts)
                        )
                        if opt_ok and _passes_truth_guard(bk, ans_val, blabel, profile):
                            accepted_val = ans_val

                if accepted_val is None:
                    all_resolved = False
                    break

                if bk:
                    resolved_answers[bk] = accepted_val
                    resolved_labels[bk] = blabel

            if all_resolved:
                merged_answers = {**_load_existing_answers(app), **resolved_answers}
                violations = audit_form_answers(merged_answers, profile, labels=resolved_labels)
                if violations:
                    return _open_result(task, violations[0])
                can_resolve = True
                resolution_note = f"All {len(bfs)} blocked field(s) resolved or optional-only"
            else:
                return _open_result(task, failure_reason)
        else:
            catalog_keys = {
                (item.get("canonical_key") or item.get("key")): (
                    item.get("label") or item.get("canonical_question", "")
                )
                for item in QUESTION_CATALOG
                if isinstance(item, dict) and (item.get("canonical_key") or item.get("key"))
            }
            detail_lower = task_detail.lower()
            matched_key = None
            for k in stored_answers:
                if _key_mentioned_in_detail(k, detail_lower) or (
                    catalog_keys.get(k, "") and catalog_keys.get(k, "").lower() in detail_lower
                ):
                    matched_key = k
                    break

            if matched_key is not None:
                matched_val = stored_answers[matched_key]
                matched_label = catalog_keys.get(matched_key, matched_key)
                if not _passes_truth_guard(matched_key, matched_val, matched_label, profile):
                    return _open_result(task, f"Stored answer for {matched_key!r} failed Truth Guard")
                can_resolve = True
                resolution_note = f"Answer found in vault for key '{matched_key}'"

    if can_resolve:
        if kill_switch_engaged(db):
            return _open_result(task, "Kill switch is engaged; revalidation promotions are paused")

        if app is not None and materials_for(db, app.id) and not materials_ready(db, app):
            return _open_result(task, "Materials require owner approval before promotion")

        task.status = "resolved"
        task.resolved_at = datetime.now(UTC)
        task.detail = f"{task.detail} [Auto-revalidated: {resolution_note}]".strip()
        db.add(task)

        if app is not None and resolved_answers:
            merged = {**_load_existing_answers(app), **resolved_answers}
            app.answers_json = json.dumps(merged)
            db.add(app)

        if app is not None and app.validation_json:
            try:
                vdata = json.loads(app.validation_json)
                vdata["ok"] = True
                vdata["blocked_fields"] = []
                vdata["blockers"] = []
                app.validation_json = json.dumps(vdata)
                db.add(app)
            except (json.JSONDecodeError, TypeError) as exc:
                logger.debug("Could not update validation_json on application %s: %s", app.id, exc)

        promoted = False
        if (
            job
            and job.stage == PipelineStage.needs_review.value
            and can_transition(job.stage, PipelineStage.ready_to_apply.value)
        ):
            transition(db, job, PipelineStage.ready_to_apply, f"Revalidation resolved task {task.id}")
            promoted = True
        if app and app.stage == PipelineStage.needs_review.value:
            app.stage = PipelineStage.ready_to_apply.value
            db.add(app)
            promoted = True

        db.commit()
        return {
            "task_id": task.id,
            "status": "resolved",
            "revalidated": True,
            "resolved": True,
            "promoted_to_ready": promoted,
            "reason": resolution_note,
        }

    return _open_result(task, "Blocker conditions remain unresolved")


def revalidate_open_tasks(
    db: Session,
    settings: Settings | None = None,
    task_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Scans and revalidates all or targeted open review tasks."""
    query = select(ReviewTask).where(ReviewTask.status == "open")
    if task_ids:
        query = query.where(ReviewTask.id.in_(list(task_ids)))

    tasks = list(db.execute(query).scalars().all())
    stored_answers = _get_stored_answers(db)

    results = []
    resolved_count = 0
    promoted_count = 0

    for task in tasks:
        try:
            outcome = revalidate_single_task(db, task, settings=settings, stored_answers=stored_answers)
        except (SQLAlchemyError, ValueError, TypeError, RuntimeError) as exc:
            db.rollback()
            outcome = {
                "task_id": task.id,
                "status": task.status,
                "revalidated": False,
                "resolved": False,
                "promoted_to_ready": False,
                "reason": f"Revalidation error: {exc}",
            }
        results.append(outcome)
        if outcome.get("resolved"):
            resolved_count += 1
        if outcome.get("promoted_to_ready"):
            promoted_count += 1

    return {
        "examined": len(tasks),
        "resolved": resolved_count,
        "retained": len(tasks) - resolved_count,
        "promoted_to_ready": promoted_count,
        "details": results,
    }
