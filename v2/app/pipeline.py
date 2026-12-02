from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapter_runtime import ADAPTER_CATALOG, AdapterInfo, platform_for_job
from app.ai import AI_FAILURES, LocalAI
from app.answer_vault import AnswerVault
from app.config import Settings
from app.decisioning import Decision, DecisionContext, JobFacts, compute_fit_score, evaluate_job
from app.dedup import RELEASING_STAGES, duplicate_guard, release_duplicates
from app.evidence import record_evidence
from app.evidence_index import EvidenceIndex, build_evidence_index
from app.flags import is_enabled, kill_switch_engaged, submit_kill_switch_engaged
from app.form_engine import FillPlan, FormControl, detect_handoff, parse_controls, plan_fill
from app.greenhouse_form import FormFetchError, RealForm
from app.job_liveness import ensure_live
from app.material_store import manifest, materials_ready, vault_records
from app.models import (
    AdapterMaturity,
    Application,
    ApplicationAttempt,
    CrossPostAlias,
    Job,
    PipelineEvent,
    PipelineStage,
    utcnow,
)
from app.profile import verified_profile
from app.review_queue import open_task
from app.state_machine import assert_transition
from app.targeting import Priority, classify_role
from app.vault_store import load_vault

if TYPE_CHECKING:
    from app.real_forms import FormProvider

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class EligibilityResult:
    eligible: bool
    reason: str
    score: float
    decision: Decision
    report: dict[str, object] | None = None


def deterministic_gate(
    job: Job,
    settings: Settings,
    evidence: EvidenceIndex | None = None,
) -> EligibilityResult:
    job_facts = JobFacts(
        title=job.title or "",
        company=job.company or "",
        location=job.location or "",
        description=job.description or "",
        remote=bool(job.remote),
        url=job.url or "",
    )
    context = DecisionContext(
        target_locations=tuple(settings.target_location_list),
        target_keywords=tuple(settings.target_keyword_list),
        excluded_locations=tuple(settings.excluded_location_list),
        excluded_titles=tuple(settings.excluded_title_list),
        blacklisted_companies=tuple(settings.blacklisted_company_list),
        shortlist_threshold=float(settings.min_match_score),
    )
    report = evaluate_job(job_facts, context)
    targeting = classify_role(
        title=job.title or "",
        description=job.description or "",
        company=job.company or "",
        location=job.location or "",
        remote=bool(job.remote),
    )
    report_payload: dict[str, object] = {
        "decision": report.decision.value,
        "matched_keywords": list(report.matched_keywords),
        "review_flags": list(report.review_flags),
        "vetoes": list(report.vetoes),
        "targeting": {
            "priority": targeting.priority.value,
            "reason": targeting.reason,
            "vetoes": list(targeting.vetoes),
            "flags": list(targeting.flags),
        },
        "dimensions": [
            {
                "name": dimension.name,
                "score": dimension.score,
                "weight": dimension.weight,
                "weighted_points": dimension.weighted_points,
                "evidence": list(dimension.evidence),
            }
            for dimension in report.dimensions
        ],
    }

    if "compensation_below_floor" in targeting.vetoes or (
        targeting.priority is Priority.EXCLUDED and "excluded_title" in targeting.vetoes
    ):
        report_payload["decision"] = Decision.REJECT.value
        report_payload["vetoes"] = list(dict.fromkeys([*report.vetoes, *targeting.vetoes]))
        return EligibilityResult(
            eligible=False,
            reason=targeting.reason,
            score=0.0,
            decision=Decision.REJECT,
            report=report_payload,
        )

    if evidence is not None and (evidence.roles or evidence.skills or evidence.certifications):
        fit = compute_fit_score(job_facts, context, report, targeting, evidence)
        report_payload["fit_score"] = {
            "total": fit.total,
            "breakdown": dict(fit.breakdown),
            "ready": fit.ready,
            "review": fit.review,
            "archive": fit.archive,
            "vetoes": list(fit.vetoes),
            "flags": list(fit.flags),
            "evidence_note": fit.evidence_note,
        }
        if "unverified_mandatory_credential" in fit.vetoes or "compensation_below_floor" in fit.vetoes:
            report_payload["decision"] = Decision.REJECT.value
            report_payload["vetoes"] = list(fit.vetoes)
            return EligibilityResult(
                eligible=False,
                reason=fit.evidence_note or report.reason,
                score=0.0,
                decision=Decision.REJECT,
                report=report_payload,
            )

    return EligibilityResult(
        eligible=report.decision is Decision.SHORTLIST,
        reason=report.reason,
        score=report.score,
        decision=report.decision,
        report=report_payload,
    )


def transition(db: Session, job: Job, to_stage: PipelineStage, message: str, payload: dict | None = None) -> None:
    previous = job.stage
    assert_transition(previous, to_stage.value)
    job.stage = to_stage.value
    db.add(PipelineEvent(
        job_id=job.id,
        from_stage=previous,
        to_stage=to_stage.value,
        message=message,
        payload_json=json.dumps(payload) if payload else None,
    ))
    db.add(job)
    db.commit()
    if to_stage.value in RELEASING_STAGES:
        release_duplicates(db, job, to_stage.value)


def _route_non_shortlist(db: Session, job: Job, result: EligibilityResult) -> bool:
    """Handle deterministic reject/review outcomes. Returns True if the job was routed."""
    if result.decision is Decision.REJECT:
        job.final_score = result.score
        transition(db, job, PipelineStage.rejected, result.reason, result.report)
        return True
    if result.decision is Decision.REVIEW:
        job.final_score = result.score
        transition(db, job, PipelineStage.review, result.reason, result.report)
        open_task(
            db,
            reason_code="decision_review",
            title=f"Review {job.title} at {job.company}",
            detail=result.reason,
            job=job,
            url=job.url,
        )
        return True
    return False


def _ai_evaluation(ai: LocalAI | None, resume_facts: str, job: Job) -> tuple[float | None, dict[str, object]]:
    if ai is None:
        return None, {}
    try:
        evaluation = ai.evaluate_job(resume_facts, f"{job.title}\n{job.company}\n{job.location}\n{job.description}")
        return float(evaluation.get("score", 0)), evaluation
    except AI_FAILURES as exc:
        return None, {"error": str(exc)}


def shortlist_job(db: Session, settings: Settings, job: Job, message: str = "score above threshold") -> None:
    """Move a job to shortlisted and make sure it has a (dry-run mode) application."""
    transition(db, job, PipelineStage.shortlisted, message)
    existing = db.execute(select(Application).where(Application.job_id == job.id)).scalar_one_or_none()
    if existing is not None:
        return
    info = ADAPTER_CATALOG.get(job.platform or "")
    db.add(Application(
        job_id=job.id,
        mode=settings.application_mode,
        adapter_name=job.platform,
        adapter_maturity=info.maturity.value if info else AdapterMaturity.dry_run.value,
    ))
    db.commit()


def score_pending_jobs(db: Session, settings: Settings, resume_facts: str, use_ai: bool = True, limit: int | None = None) -> int:
    """Gate and score discovered jobs. ``limit`` caps how many are processed in one call."""
    query = select(Job).where(Job.stage.in_([
        PipelineStage.discovered.value,
        PipelineStage.normalized.value,
    ])).order_by(Job.discovered_at)
    if limit is not None:
        query = query.limit(max(limit, 0))
    jobs = list(db.execute(query).scalars())
    ai = LocalAI(settings) if use_ai else None
    profile = verified_profile(db)
    evidence = build_evidence_index(profile) if profile.facts else None
    processed = 0

    for job in jobs:
        if job.stage not in {PipelineStage.discovered.value, PipelineStage.normalized.value}:
            continue
        processed += 1
        job.platform = platform_for_job(job)
        result = deterministic_gate(job, settings, evidence=evidence)
        job.eligible = result.eligible
        job.eligibility_reason = result.reason
        job.deterministic_score = result.score
        if _route_non_shortlist(db, job, result):
            continue

        transition(db, job, PipelineStage.eligible, result.reason, result.report)
        ai_score, evaluation = _ai_evaluation(ai, resume_facts, job)
        job.ai_score = ai_score
        job.final_score = round(result.score if ai_score is None else (result.score * 0.45 + ai_score * 0.55), 2)
        transition(db, job, PipelineStage.scored, "job scored", evaluation)

        if job.final_score >= settings.min_match_score:
            shortlist_job(db, settings, job)
        else:
            transition(db, job, PipelineStage.rejected, "score below threshold")
    return processed


def approve_application(db: Session, application_id: str) -> Application:
    application = db.get(Application, application_id)
    if application is None:
        raise ValueError("application not found")
    job = application.job
    if job.stage == PipelineStage.shortlisted.value:
        transition(db, job, PipelineStage.approved, "owner approved application")
    # Only an owner-approved résumé (intact, all facts still verified) counts.
    has_materials = materials_ready(db, application)
    if has_materials and job.stage in {
        PipelineStage.approved.value,
        PipelineStage.materials_generated.value,
        PipelineStage.materials_reviewed.value,
    }:
        if job.stage == PipelineStage.materials_generated.value:
            transition(db, job, PipelineStage.materials_reviewed, "materials accepted by owner")
        application.stage = PipelineStage.ready_to_apply.value
        if job.stage in {PipelineStage.approved.value, PipelineStage.materials_reviewed.value}:
            transition(db, job, PipelineStage.ready_to_apply, "ready for bounded apply cycle")
        db.add(application)
        db.commit()
    db.refresh(application)
    return application


def _blocker_detail(plan: FillPlan) -> str:
    lines = []
    for item in plan.items:
        if item.status != "review":
            continue
        required = "required" if item.control.required else "optional"
        lines.append(f"- [{item.control.section}] {item.control.label or item.control.key} ({item.control.key}, {required}): {item.reason}")
    return "\n".join(lines)


def preview_form(db: Session, form: RealForm, application: Application | None = None) -> tuple[FillPlan, dict[str, object]]:
    """Plan a real form against the vault without changing any state."""
    vault = load_vault(db, form.vault_scopes)
    if application is not None:
        vault = _with_materials(db, application, vault)
    plan = plan_fill(form.controls, vault)
    return plan, form.summary()


_APPLY_READY_STAGES = frozenset({
    PipelineStage.ready_to_apply.value,
    PipelineStage.validated.value,
    PipelineStage.needs_review.value,
})


@dataclass(slots=True)
class _LoadedForm:
    controls: list[FormControl]
    handoff: str | None
    vault: AnswerVault
    summary: dict[str, object]


def _apply_adapter(db: Session, settings: Settings, job: Job) -> tuple[str, AdapterInfo]:
    """Enforce every precondition for an apply cycle; return (platform, catalog entry)."""
    if kill_switch_engaged(db):
        raise RuntimeError("global kill switch is engaged")
    if not settings.automation_enabled:
        raise RuntimeError("automation is disabled")
    if job.stage not in _APPLY_READY_STAGES:
        raise RuntimeError(f"job stage {job.stage} is not ready to apply")
    platform = platform_for_job(job)
    info = ADAPTER_CATALOG.get(platform)
    if info is None:
        raise RuntimeError(f"no adapter catalog entry for {platform}")
    if not is_enabled(db, info.feature_flag):
        raise RuntimeError(f"adapter {platform} is feature-flagged off")
    if submit_kill_switch_engaged(db):
        raise RuntimeError("global submit kill switch is engaged")
    duplicate = duplicate_guard(db, job, "dry_run")
    if duplicate:
        raise RuntimeError(duplicate)
    return platform, info


def _claim_attempt_key(
    db: Session,
    *,
    applicant_id: str,
    requisition_id: str,
    job: Job,
    application: Application,
    answer_hash: str | None = None,
    attachment_hash: str | None = None,
    form_schema_revision: str | None = None,
) -> ApplicationAttempt:
    """Atomically claim one transactional attempt key per applicant and requisition.

    The claim is recorded durably before any submit boundary is crossed.
    Uses INSERT with IntegrityError handling to guarantee exactly-one-attempt
    semantics across concurrent workers.
    """
    import hashlib
    from sqlalchemy.exc import IntegrityError

    attempt_key = hashlib.sha256(
        f"{applicant_id}:{requisition_id}".encode("utf-8")
    ).hexdigest()

    attempt = ApplicationAttempt(
        attempt_key=attempt_key,
        applicant_id=applicant_id,
        requisition_id=requisition_id,
        job_id=job.id,
        application_id=application.id,
        claim_state="claimed",
        answer_hash=answer_hash,
        attachment_hash=attachment_hash,
        form_schema_revision=form_schema_revision,
        employer=job.company,
        claimed_at=utcnow(),
    )
    db.add(attempt)
    try:
        db.commit()
        db.refresh(attempt)
        return attempt
    except IntegrityError:
        db.rollback()
        # Conflict: an attempt row already exists. Fetch it and check its state.
        existing = db.execute(
            select(ApplicationAttempt).where(
                ApplicationAttempt.applicant_id == applicant_id,
                ApplicationAttempt.requisition_id == requisition_id,
            )
        ).scalar_one()

    # Only allow re-claim if the previous attempt is NOT in a terminal or claimed state.
    # "claimed" blocks other workers; only the claiming worker may finalize it.
    # "unknown" is NOT blocking: it goes to receipt reconciliation before retry.
    if existing.claim_state in {"claimed", "submitted", "confirmed", "blocked", "rolled_back"}:
        raise RuntimeError(
            f"attempt {existing.attempt_key} is already in state {existing.claim_state}; "
            "cannot submit a duplicate application for this requisition"
        )

    # Re-claim: update the existing row.
    existing.claim_state = "claimed"
    existing.application_id = application.id
    existing.answer_hash = answer_hash
    existing.attachment_hash = attachment_hash
    existing.form_schema_revision = form_schema_revision
    existing.employer = job.company
    existing.claimed_at = utcnow()
    existing.updated_at = utcnow()
    db.add(existing)
    db.commit()
    db.refresh(existing)
    return existing


def _finalize_attempt(
    db: Session,
    attempt: ApplicationAttempt,
    *,
    state: str,
    error: str | None = None,
) -> ApplicationAttempt:
    """Move an attempt to a terminal state (submitted/confirmed/unknown/blocked/rolled_back)."""
    attempt.claim_state = state
    attempt.updated_at = utcnow()
    if state == "submitted":
        attempt.submitted_at = utcnow()
    elif state == "confirmed":
        attempt.confirmed_at = utcnow()
    if error:
        attempt.last_error = error
    db.add(attempt)
    db.commit()
    db.refresh(attempt)
    return attempt


def _with_materials(db: Session, application: Application, vault: AnswerVault) -> AnswerVault:
    """Offer only owner-approved material versions to résumé/cover-letter fields."""
    for record in vault_records(db, application):
        vault.put(record)
    return vault


def _load_form(db: Session, settings: Settings, application: Application, html: str | None,
               form_provider: FormProvider | None) -> _LoadedForm:
    """Load the form to plan against. Raises FormFetchError if the real form is unavailable."""
    job = application.job
    if html is not None:
        controls = parse_controls(html)
        summary: dict[str, object] = {"source": "supplied_snapshot", "url": job.url, "fields_total": len(controls), "warnings": []}
        return _LoadedForm(controls, detect_handoff(html), _with_materials(db, application, load_vault(db)), summary)
    if form_provider is None:
        from app.real_forms import LiveFormProvider

        form_provider = LiveFormProvider(settings)
    form = form_provider.fetch(job)
    vault = _with_materials(db, application, load_vault(db, form.vault_scopes))
    return _LoadedForm(form.controls, form.handoff, vault, form.summary())


def _form_unavailable(db: Session, application: Application, job: Job, exc: FormFetchError) -> dict[str, object]:
    application.last_error = exc.detail
    db.add(application)
    db.commit()
    open_task(
        db,
        reason_code=exc.reason_code,
        title=f"Could not load the real application form for {job.title}",
        detail=f"{exc.detail}. The dry-run was not performed; no sample form was used.",
        application=application,
        job=job,
        url=job.url,
    )
    return {
        "status": "needs_review",
        "reason": exc.reason_code,
        "detail": exc.detail,
        "application_id": application.id,
        "form_source": None,
        "submitted": False,
    }


def _planned(plan: FillPlan | None) -> dict[str, object]:
    return {} if plan is None else {item.control.key: item.value for item in plan.items if item.status == "fill"}


def _record_blockers(application: Application, form: _LoadedForm, blockers: list[str], plan: FillPlan | None) -> None:
    """Keep a structured copy of why the dry-run stopped (shown in the job detail)."""
    blocked = [] if plan is None else [{
        "key": item.control.key,
        "label": item.control.label,
        "section": item.control.section,
        "required": item.control.required,
        "reason": item.reason,
        "options": list(item.control.options or []),
    } for item in plan.items if item.status == "review"]
    application.validation_json = json.dumps(
        {"ok": False, "form": form.summary, "blockers": blockers, "blocked_fields": blocked, "planned": _planned(plan)},
        default=str,
    )


def _record_review_evidence(db: Session, application: Application, job: Job, plan: FillPlan | None, form: _LoadedForm,
                            blockers: list[str], platform: str) -> None:
    """Ledger row for a dry-run that loaded the real form but stopped for review.

    Most real forms stop here (employer-specific questions), so this is where
    the browser evidence (trace hash, request counts) is bound into the ledger
    for them. ``kind="dry_run_review"`` is never counted as a completed dry-run
    and, like every non-submission row, can never be sufficient.
    """
    browser = browser_ledger_entry(form.summary)
    review = [] if plan is None else [item.control.key for item in plan.items if item.status == "review"]
    planned = _planned(plan)
    note = (f"dry-run stopped for review against {form.summary['source']} form ({len(planned)} planned, "
            f"{len(review)} need review: {', '.join(blockers)}); submit button was not clicked")
    if browser and browser.get("trace_sha256"):
        note += f"; browser trace sha256={browser['trace_sha256']}"
    payload: dict[str, object] = {"planned": planned, "needs_review": review, "blockers": blockers,
                                  "form_source": form.summary["source"]}
    if browser:
        payload["browser"] = browser
    record_evidence(db, application, kind="dry_run_review", confirmation_text=note, final_url=job.url, payload=payload,
                    adapter_name=platform, update_application=False)


def _stop_for_review(db: Session, application: Application, job: Job, plan: FillPlan, form: _LoadedForm,
                     platform: str) -> dict[str, object] | None:
    """Open a review task and return the result if the form cannot be completed automatically."""
    if form.handoff:
        _record_blockers(application, form, [form.handoff], None)
        _record_review_evidence(db, application, job, None, form, [form.handoff], platform)
        open_task(
            db,
            reason_code=form.handoff,
            title=f"{form.handoff} on {job.title}",
            detail="Automatic apply stopped at a manual-handoff boundary.",
            application=application,
            job=job,
            url=job.url,
        )
        return {"status": "needs_review", "reason": form.handoff, "application_id": application.id, "form": form.summary, "submitted": False}
    if plan.ready:
        return None
    reason = plan.blockers[0] if plan.blockers else "ambiguous_question"
    _record_blockers(application, form, list(plan.blockers) or [reason], plan)
    _record_review_evidence(db, application, job, plan, form, list(plan.blockers) or [reason], platform)
    open_task(
        db,
        reason_code=reason,
        title=f"Missing answers for {job.title}",
        detail=f"Blockers: {', '.join(plan.blockers)}\n{_blocker_detail(plan)}",
        application=application,
        job=job,
        url=job.url,
    )
    return {
        "status": "needs_review",
        "reason": reason,
        "blockers": plan.blockers,
        "blocked_fields": [item.control.key for item in plan.items if item.status == "review"],
        "application_id": application.id,
        "form": form.summary,
        "submitted": False,
    }


def browser_ledger_entry(form_summary: dict[str, object]) -> dict[str, object] | None:
    """The part of a browser verification session bound into the dry-run ledger hash."""
    metadata = form_summary.get("metadata")
    evidence = metadata.get("browser_evidence") if isinstance(metadata, dict) else None
    if not isinstance(evidence, dict):
        return None
    trace = evidence.get("trace") if isinstance(evidence.get("trace"), dict) else {}
    screenshot = evidence.get("screenshot") if isinstance(evidence.get("screenshot"), dict) else {}
    return {
        "launcher": evidence.get("launcher"),
        "browser_version": evidence.get("browser_version"),
        "request_count": evidence.get("request_count"),
        "non_get_attempts": evidence.get("non_get_attempts"),
        "submit_events": len(evidence.get("submit_events") or []),
        "main_frame_navigations": len(evidence.get("main_frame_navigations") or []),
        "trace_sha256": trace.get("sha256"),
        "trace_bytes": trace.get("bytes"),
        "trace_zip_ok": trace.get("zip_ok"),
        "screenshot_sha256": screenshot.get("sha256"),
    }


NOT_RENDERED_BLOCKER = "field_not_rendered"


def _hold_unrendered_fills(plan: FillPlan, form_summary: dict[str, object]) -> list[str]:
    """Never count a vault value as filled for a field the rendered page did not show.

    A dry run types nothing, so a planned value is only credible for a field the
    browser actually saw. When the page was DOM-verified and lists a control in
    ``api_fields_not_rendered``, a planned value for it has nowhere to go: it was
    neither typed nor read back. Such items go to review (the job stops before
    ``form_filled``) instead of being reported as filled. Returns the held keys.
    """
    metadata = form_summary.get("metadata")
    if not isinstance(metadata, dict) or not metadata.get("dom_verified"):
        return []
    not_rendered = set(metadata.get("api_fields_not_rendered") or [])
    held: list[str] = []
    for item in plan.items:
        if item.status == "fill" and item.control.key in not_rendered:
            item.status = "review"
            item.reason = "value resolved from the vault for a field the rendered page never showed; not typed"
            held.append(item.control.key)
    if held and NOT_RENDERED_BLOCKER not in plan.blockers:
        plan.blockers.append(NOT_RENDERED_BLOCKER)
    return held


def _complete_dry_run(db: Session, application: Application, job: Job, plan: FillPlan, form_summary: dict[str, object],
                      platform: str) -> tuple[list[str], dict[str, object]]:
    filled = {item.control.key: item.value for item in plan.items if item.status == "fill"}
    # Which approved material versions would be attached (drafts never are).
    materials = manifest(db, application)
    application.answers_json = json.dumps(filled)
    application.stage = PipelineStage.form_filled.value
    transition(db, job, PipelineStage.form_filled, "form fields resolved from vault")
    application.validation_json = json.dumps(
        {"ok": True, "fields": list(filled), "form": form_summary, "materials": materials}, default=str
    )
    application.stage = PipelineStage.validated.value
    transition(db, job, PipelineStage.validated, "dry-run validation passed")

    # This pipeline only resolves and validates forms. It does not invoke a
    # platform adapter's submit operation, so it must never create submission
    # evidence merely because configuration flags say live submission is allowed.
    # A future certified adapter must perform the real submission and collect
    # confirmation evidence before the application can enter submitted/confirmed.
    browser = browser_ledger_entry(form_summary)
    note = f"dry-run complete against {form_summary['source']} form; submit button was not clicked"
    if browser and browser.get("trace_sha256"):
        note += f"; browser trace sha256={browser['trace_sha256']}"
    payload: dict[str, object] = {"filled": filled, "form_source": form_summary["source"], "materials": materials}
    if browser:
        payload["browser"] = browser
    record_evidence(
        db,
        application,
        kind="dry_run",
        confirmation_text=note,
        final_url=job.url,
        payload=payload,
        adapter_name=platform,
    )
    application.stage = PipelineStage.validated.value
    db.add(application)
    db.commit()
    return list(filled), materials


def _liveness_refusal(db: Session, settings: Settings, application: Application) -> dict[str, object] | None:
    """Only a posting confirmed live is dry-run; suspect/unknown ones wait, confirmed-closed ones close.

    The cycle checks first with its own probe, so this normally reuses that fresh result.
    """
    job = application.job
    gate = ensure_live(db, settings, job, action="dry_run")
    if gate.allowed:
        return None
    return {
        "status": "closed" if job.stage == PipelineStage.closed.value else "deferred",
        "reason": f"liveness_{gate.status}",
        "detail": gate.reason,
        "application_id": application.id,
        "form_source": None,
        "submitted": False,
    }


def execute_apply(
    db: Session,
    settings: Settings,
    application_id: str,
    html: str | None = None,
    form_provider: FormProvider | None = None,
) -> dict[str, object]:
    """Run a dry-run apply cycle against the job's real application form.

    The form comes from ``form_provider`` (default: live, read-only fetch of
    the employer's posting). ``html`` lets a caller supply an explicit form
    snapshot instead (used by tests); it is labelled ``supplied_snapshot`` in
    the evidence. If the real form cannot be obtained the application goes to
    review. There is no fallback to a sample form, and nothing is submitted.
    A linked duplicate is refused, and the posting must be confirmed live
    first (suspect/unknown postings are deferred, confirmed-closed ones closed).
    """
    application = db.get(Application, application_id)
    if application is None:
        raise ValueError("application not found")
    job = application.job
    platform, info = _apply_adapter(db, settings, job)
    refusal = _liveness_refusal(db, settings, application)
    if refusal is not None:
        return refusal

    # Dry-run apply never crosses a submit boundary, so do not claim/lock a
    # live ApplicationAttempt row (doing so would block retries after review).
    existing_attempt = db.execute(
        select(ApplicationAttempt).where(
            ApplicationAttempt.applicant_id == application.id,
            ApplicationAttempt.requisition_id == (job.external_id or job.id),
        )
    ).scalar_one_or_none()
    if existing_attempt is not None and existing_attempt.claim_state in {"submitted", "confirmed", "blocked"}:
        raise RuntimeError(
            f"attempt {existing_attempt.attempt_key} is already in state {existing_attempt.claim_state}; "
            "cannot dry-run a submitted requisition"
        )

    application.adapter_name = platform
    application.adapter_maturity = info.maturity.value
    application.attempts += 1

    try:
        form = _load_form(db, settings, application, html, form_provider)
    except FormFetchError as exc:
        return _form_unavailable(db, application, job, exc)

    plan = plan_fill(form.controls, form.vault)
    _hold_unrendered_fills(plan, form.summary)
    application.last_error = None
    application.validation_json = json.dumps({"ok": False, "form": form.summary}, default=str)
    transition(db, job, PipelineStage.applying, f"dry-run apply started on {platform} ({form.summary['source']})")
    application.stage = PipelineStage.applying.value

    review = _stop_for_review(db, application, job, plan, form, platform)
    if review is not None:
        return review

    filled, materials = _complete_dry_run(db, application, job, plan, form.summary, platform)
    return {
        "status": "dry_run_complete",
        "application_id": application.id,
        "adapter": platform,
        "maturity": info.maturity.value,
        "form_source": form.summary["source"],
        "form": form.summary,
        "filled": filled,
        "materials": materials,
        "submitted": False,
    }
