from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.adapter_runtime import ADAPTER_CATALOG, REGISTRY, detect_platform
from app.adapters import PlatformAdapter
from app.answer_policy_classifier import (
    AnswerPolicyClass,
    FieldDescriptor,
    FieldIntent,
    assert_automation_allowed,
    classify_answer_policy,
    map_field_intent,
)
from app.answer_vault import AnswerRecord, AnswerSource
from app.confirmation_evidence import (
    ConfirmationSignal,
    ConfirmationStatus,
    ConfirmationStrength,
    EvidenceSignalKind,
    preserve_submission_uncertain,
    review_confirmation_evidence,
    stage_for_confirmation_review,
)
from app.db import Base
from app.duplicate_prevention import (
    pre_launch_duplicate_check,
    pre_submit_duplicate_check,
)
from app.execution_controls import ControlAction, evaluate_execution_controls
from app.flags import ensure_flags, set_flag
from app.models import (
    AdapterMaturity,
    Application,
    ApplicationAttempt,
    Job,
    PipelineStage,
    SubmissionEvidence,
)
from app.one_time_approval import (
    ApprovalBinding,
    ApprovalState,
    OneTimeApprovalLedger,
    payload_digest,
)
from app.selector_health import RANKING_IS_ADVISORY, SelectorHealthTracker, SelectorObservation
from app.session_continuity import (
    HumanActionKind,
    SessionBinding,
    SessionContinuityManager,
    SessionState,
)


@pytest.fixture
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'agent2.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        ensure_flags(db)
        yield db


def _job(db, *, job_id="job-1", stage="discovered", duplicate_of_id=None):
    job = Job(
        id=job_id,
        source="greenhouse",
        external_id=f"ext-{job_id}",
        title="Fraud, Risk & Payments Manager",
        company="Midnite",
        url=f"https://boards.greenhouse.io/midnite/jobs/{job_id}",
        stage=stage,
        duplicate_of_id=duplicate_of_id,
    )
    db.add(job)
    db.commit()
    return job


# --------------------------------------------------------------- answer policy


@pytest.mark.parametrize(
    ("descriptor", "expected_reason"),
    [
        (FieldDescriptor(key="captcha", label="Please complete the CAPTCHA"), "PROHIBITED_CAPTCHA_OR_ANTI_BOT"),
        (FieldDescriptor(key="otp", label="Enter your 2FA verification code"), "PROHIBITED_MFA_OR_OTP"),
        (FieldDescriptor(key="password", label="Account password", control_type="password"), "PROHIBITED_LOGIN_OR_ACCOUNT_AUTH"),
        (FieldDescriptor(key="identity", label="Verify your identity with a selfie"), "PROHIBITED_IDENTITY_VERIFICATION"),
        (FieldDescriptor(key="assessment", label="Complete the Codility technical test"), "PROHIBITED_EMPLOYER_ASSESSMENT"),
    ],
)
def test_prohibited_automation_never_auto_resolves_even_with_answer(descriptor, expected_reason):
    classification = classify_answer_policy(
        descriptor,
        policy_answer="yes",
        policy_mode="auto",
        vault_record=AnswerRecord(key=descriptor.key, value="yes", source=AnswerSource.USER, confidence=1.0),
    )
    assert classification.policy_class is AnswerPolicyClass.PROHIBITED_AUTOMATION
    assert classification.reason_code == expected_reason
    assert classification.prohibited is True
    assert classification.auto_apply_allowed is False
    assert classification.operator_state == "prohibited_automation_handoff"
    with pytest.raises(PermissionError):
        assert_automation_allowed(classification)


def test_low_risk_trusted_field_is_auto_resolvable():
    classification = classify_answer_policy(
        FieldDescriptor(key="email", label="Email address"),
        vault_record=AnswerRecord(key="email", value="candidate@example.test", source=AnswerSource.USER),
    )
    assert classification.policy_class is AnswerPolicyClass.AUTO_RESOLVABLE
    assert classification.auto_apply_allowed is True
    assert classification.reason_code == "ANSWER_AUTO_RESOLVABLE"
    assert_automation_allowed(classification)


def test_policy_backed_sensitive_field_is_policy_resolvable_not_auto():
    classification = classify_answer_policy(
        FieldDescriptor(key="salary_expectation", label="Salary expectation"),
        policy_answer="60000 CAD",
        policy_mode="auto",
    )
    assert classification.policy_class is AnswerPolicyClass.POLICY_RESOLVABLE
    assert classification.auto_apply_allowed is False
    assert classification.sensitive is True
    assert classification.reason_code == "ANSWER_POLICY_RESOLVABLE"


def test_review_required_for_missing_expired_generated_unknown_and_review_mode():
    missing = classify_answer_policy(FieldDescriptor(key="email", label="Email"))
    assert missing.policy_class is AnswerPolicyClass.REVIEW_REQUIRED
    assert missing.reason_code == "ANSWER_MISSING_REVIEW_REQUIRED"
    assert missing.operator_state == "answer_review_required"

    expired = classify_answer_policy(
        FieldDescriptor(key="email", label="Email"),
        vault_record=AnswerRecord(
            key="email",
            value="a@b.test",
            source=AnswerSource.USER,
            expires_at=datetime.now(UTC) - timedelta(days=1),
        ),
    )
    assert expired.reason_code == "ANSWER_EXPIRED_REVIEW_REQUIRED"

    low_confidence = classify_answer_policy(
        FieldDescriptor(key="email", label="Email"),
        vault_record=AnswerRecord(key="email", value="a@b.test", source=AnswerSource.USER, confidence=0.4),
    )
    assert low_confidence.reason_code == "ANSWER_LOW_CONFIDENCE_REVIEW_REQUIRED"

    generated = classify_answer_policy(
        FieldDescriptor(key="custom_question_1", label="Why do you want to work here?", required=True),
        vault_record=AnswerRecord(
            key="custom_question_1",
            value="Generated answer",
            source=AnswerSource.GENERATED,
            confidence=1.0,
        ),
    )
    assert generated.reason_code == "ANSWER_GENERATED_REQUIRED_FIELD_REVIEW"

    unknown = classify_answer_policy(
        FieldDescriptor(key="favorite_pokemon", label="Favorite Pokemon"),
        vault_record=AnswerRecord(
            key="favorite_pokemon",
            value="Pikachu",
            source=AnswerSource.USER,
            confidence=1.0,
        ),
    )
    assert unknown.reason_code == "ANSWER_UNKNOWN_SEMANTIC_INTENT_REVIEW"

    review_mode = classify_answer_policy(
        FieldDescriptor(key="salary_expectation", label="Salary"),
        policy_answer="60000",
        policy_mode="review",
    )
    assert review_mode.policy_class is AnswerPolicyClass.REVIEW_REQUIRED
    assert review_mode.reason_code == "ANSWER_POLICY_MODE_REVIEW_REQUIRED"


def test_semantic_label_mapping_for_work_authorization_and_unknown():
    work_auth = map_field_intent(
        FieldDescriptor(key="custom_1", label="Are you legally authorized to work in Canada?")
    )
    assert work_auth.intent is FieldIntent.WORK_AUTHORIZATION
    assert work_auth.sensitive is True
    assert work_auth.prohibited is False

    unknown = map_field_intent(FieldDescriptor(key="custom_2", label="Describe your favourite color"))
    # "describe" maps to an open question rather than a hard-coded key.
    assert unknown.intent is FieldIntent.OPEN_QUESTION

    truly_unknown = map_field_intent(FieldDescriptor(key="custom_3", label="Zzz Qwerty"))
    assert truly_unknown.intent is FieldIntent.UNKNOWN


# --------------------------------------------------------------- selector health


def test_selector_health_ranking_is_advisory_and_orders_healthy_first():
    assert RANKING_IS_ADVISORY is True
    tracker = SelectorHealthTracker()
    for _ in range(3):
        tracker.record(SelectorObservation("greenhouse", "submit", "#good", success=True))
    tracker.record(SelectorObservation("greenhouse", "submit", "#bad", success=False, error_type="timeout"))
    tracker.record(SelectorObservation("greenhouse", "submit", "#bad", success=False, error_type="timeout"))

    ranked = tracker.rank("greenhouse", "submit", ["#bad", "#unknown", "#good", "#good", " "])
    assert ranked == ["#good", "#unknown", "#bad"]
    assert tracker.score("greenhouse", "submit", "#good") > tracker.score("greenhouse", "submit", "#unknown")
    assert tracker.score("greenhouse", "submit", "#unknown") > tracker.score("greenhouse", "submit", "#bad")
    assert tracker.score("greenhouse", "submit", "#unknown") == 0.5
    assert tracker.health("greenhouse", "submit", "#bad").consecutive_failures == 2

    # Recovery clears the failure streak and raises the ranking score.
    tracker.record(SelectorObservation("greenhouse", "submit", "#bad", success=True))
    assert tracker.health("greenhouse", "submit", "#bad").consecutive_failures == 0


# ----------------------------------------------------------- session continuity


def _binding(**overrides):
    base = {
        "user_id": "user-1",
        "target": "greenhouse",
        "platform": "greenhouse",
        "posting_id": "job-1",
        "region": "CA-ON",
        "adapter_name": "greenhouse",
        "payload": {"first_name": "Sam", "email": "sam@example.test"},
    }
    base.update(overrides)
    return SessionBinding.from_payload(**base)


def test_retained_session_resumes_once_with_identical_binding_and_payload():
    manager = SessionContinuityManager()
    binding = _binding()
    session = manager.open_session(binding, session_id="sess-1")
    assert session.state is SessionState.ACTIVE

    paused = manager.pause("sess-1", HumanActionKind.CAPTCHA, ttl_seconds=300)
    assert paused.allowed is True
    assert paused.operator_state == "awaiting_human_action"

    resumed = manager.resume("sess-1", binding, observed_payload={"email": "sam@example.test", "first_name": "Sam"})
    assert resumed.allowed is True
    assert resumed.state is SessionState.RESUMED
    assert resumed.reason_code == "SESSION_RESUMED"

    second = manager.resume("sess-1", binding)
    assert second.allowed is False
    assert second.reason_code == "SESSION_ALREADY_RESUMED"
    assert second.operator_state == "session_consumed"


def test_retained_session_fails_closed_on_identity_or_payload_drift():
    manager = SessionContinuityManager()
    original = _binding()
    manager.open_session(original, session_id="sess-drift")
    manager.pause("sess-drift", HumanActionKind.MFA)

    drifted = _binding(posting_id="job-2")
    decision = manager.resume("sess-drift", drifted)
    assert decision.allowed is False
    assert decision.reason_code == "SESSION_IDENTITY_DRIFT"
    assert decision.state is SessionState.ABORTED
    assert "posting_id" in decision.mismatched_fields
    assert decision.operator_state == "session_identity_drift_blocked"
    assert manager.resume("sess-drift", original).allowed is False

    manager.open_session(original, session_id="sess-payload")
    manager.pause("sess-payload", HumanActionKind.LOGIN)
    payload_drift = manager.resume(
        "sess-payload",
        original,
        observed_payload={"first_name": "Changed", "email": "sam@example.test"},
    )
    assert payload_drift.allowed is False
    assert payload_drift.reason_code == "SESSION_PAYLOAD_DRIFT"
    assert payload_drift.operator_state == "session_payload_drift_blocked"


def test_retained_session_expires_and_rejects_invalid_action_or_binding():
    manager = SessionContinuityManager()
    binding = _binding()
    with pytest.raises(ValueError, match="SESSION_INVALID_BINDING"):
        manager.open_session(
            SessionBinding(
                user_id="u",
                target="t",
                platform="p",
                posting_id="j",
                region="r",
                adapter_name="a",
                frozen_payload_sha256="not-a-sha",
            )
        )

    manager.open_session(binding, session_id="sess-exp")
    assert manager.pause("sess-exp", "bogus").reason_code == "SESSION_INVALID_HUMAN_ACTION"
    start = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    manager.pause("sess-exp", HumanActionKind.IDENTITY_VERIFICATION, now=start, ttl_seconds=10)
    expired = manager.resume("sess-exp", binding, now=start + timedelta(seconds=11))
    assert expired.allowed is False
    assert expired.reason_code == "SESSION_EXPIRED"
    assert expired.state is SessionState.EXPIRED
    assert expired.operator_state == "session_expired_review"


# --------------------------------------------------------- confirmation evidence


def test_submit_click_and_url_change_alone_never_confirm():
    review = review_confirmation_evidence(
        [
            ConfirmationSignal(kind=EvidenceSignalKind.SUBMIT_CLICK, source="browser_dom"),
            ConfirmationSignal(
                kind=EvidenceSignalKind.URL_CHANGE,
                source="browser_dom",
                final_url="https://boards.greenhouse.io/midnite/jobs/1/confirmation",
            ),
        ],
        expected_job_id="job-1",
    )
    assert review.status is ConfirmationStatus.SUBMISSION_UNCERTAIN
    assert review.confirmed is False
    assert review.retry_allowed is False
    assert review.requires_manual_review is True
    assert review.preserve_submission_uncertain is True
    assert review.operator_state == "submission_uncertain_review"
    assert stage_for_confirmation_review(review) == "submission_uncertain"


def test_confirmation_requires_marker_job_binding_and_independent_source():
    confirmed = review_confirmation_evidence(
        [
            ConfirmationSignal(
                kind=EvidenceSignalKind.CONFIRMATION_TEXT,
                source="browser_dom",
                text="Thank you for applying! Your application has been submitted.",
                job_id="job-1",
            )
        ],
        expected_job_id="job-1",
    )
    assert confirmed.status is ConfirmationStatus.CONFIRMED
    assert confirmed.strength is ConfirmationStrength.INFERRED
    assert confirmed.operator_state == "submission_confirmed"

    corroborated = review_confirmation_evidence(
        [
            ConfirmationSignal(
                kind=EvidenceSignalKind.CONFIRMATION_TEXT,
                source="browser_dom",
                text="Thank you for applying! Your application has been submitted.",
                job_id="job-1",
            ),
            ConfirmationSignal(
                kind=EvidenceSignalKind.CONFIRMATION_EMAIL,
                source="inbound_email",
                text="We have received your application",
                job_id="job-1",
            ),
        ],
        expected_job_id="job-1",
    )
    assert corroborated.status is ConfirmationStatus.CONFIRMED
    assert corroborated.strength is ConfirmationStrength.STRONG
    assert corroborated.independent_source_count == 2

    mismatch = review_confirmation_evidence(
        [
            ConfirmationSignal(
                kind=EvidenceSignalKind.CONFIRMATION_TEXT,
                source="browser_dom",
                text="Application submitted",
                job_id="other-job",
            )
        ],
        expected_job_id="job-1",
    )
    assert mismatch.status is ConfirmationStatus.SUBMISSION_UNCERTAIN
    assert mismatch.reason_code == "CONFIRMATION_JOB_IDENTITY_MISMATCH"
    assert mismatch.operator_state == "submission_uncertain_identity_mismatch"

    unbound = review_confirmation_evidence(
        [
            ConfirmationSignal(
                kind=EvidenceSignalKind.CONFIRMATION_EMAIL,
                source="inbound_email",
                text="Thank you for applying",
            )
        ],
        expected_job_id="job-1",
    )
    assert unbound.status is ConfirmationStatus.SUBMISSION_UNCERTAIN
    assert unbound.reason_code == "CONFIRMATION_JOB_UNBOUND"

    email = review_confirmation_evidence(
        [
            ConfirmationSignal(
                kind=EvidenceSignalKind.CONFIRMATION_EMAIL,
                source="inbound_email",
                text="Thank you for applying",
                job_id="job-1",
            )
        ],
        expected_job_id="job-1",
    )
    assert email.status is ConfirmationStatus.CONFIRMED
    assert email.strength is ConfirmationStrength.STRONG


def test_receipt_id_confirms_but_negative_or_conflicting_evidence_stays_uncertain():
    receipt = review_confirmation_evidence(
        [ConfirmationSignal(kind=EvidenceSignalKind.RECEIPT_ID, receipt_id="R-123", job_id="job-1")],
        expected_job_id="job-1",
    )
    assert receipt.status is ConfirmationStatus.CONFIRMED
    assert receipt.strength is ConfirmationStrength.STRONG

    negative = review_confirmation_evidence(
        [
            ConfirmationSignal(
                kind=EvidenceSignalKind.CONFIRMATION_TEXT,
                source="browser_dom",
                text="Submission failed: please fix the errors",
                job_id="job-1",
            )
        ],
        expected_job_id="job-1",
    )
    assert negative.status is ConfirmationStatus.CONFIRMED_NON_SUBMISSION
    assert negative.confirmed is False
    assert stage_for_confirmation_review(negative) == "needs_review"

    conflict = review_confirmation_evidence(
        [
            ConfirmationSignal(
                kind=EvidenceSignalKind.CONFIRMATION_TEXT,
                source="browser_dom",
                text="Application submitted successfully",
                job_id="job-1",
            ),
            ConfirmationSignal(kind=EvidenceSignalKind.VALIDATION_ERROR, source="browser_dom"),
        ],
        expected_job_id="job-1",
    )
    assert conflict.status is ConfirmationStatus.SUBMISSION_UNCERTAIN
    assert conflict.reason_code == "CONFIRMATION_CONFLICTING_EVIDENCE"
    assert conflict.operator_state == "submission_uncertain_conflict_review"
    assert preserve_submission_uncertain("submission_uncertain", conflict) == "submission_uncertain"
    assert preserve_submission_uncertain("submission_uncertain", receipt) == "submitted"
    assert receipt.as_dict()["status"] == "confirmed"

    screenshot_only = review_confirmation_evidence(
        [
            ConfirmationSignal(
                kind=EvidenceSignalKind.SCREENSHOT_HASH,
                screenshot_sha256="a" * 64,
            )
        ],
        expected_job_id="job-1",
    )
    assert screenshot_only.status is ConfirmationStatus.SUBMISSION_UNCERTAIN
    assert screenshot_only.reason_code == "CONFIRMATION_CORROBORATION_ONLY"


# ------------------------------------------------------------- one-time approval


def _approval_binding(**overrides):
    base = {
        "applicant_id": "app-1",
        "user_id": "user-1",
        "target": "greenhouse",
        "platform": "greenhouse",
        "posting_id": "job-1",
        "region": "CA-ON",
        "adapter_name": "greenhouse",
        "payload": {"first_name": "Sam", "email": "sam@example.test"},
    }
    base.update(overrides)
    return ApprovalBinding.from_payload(**base)


def test_one_time_approval_is_single_use_and_never_reusable():
    ledger = OneTimeApprovalLedger()
    binding = _approval_binding()
    record = ledger.issue(binding, approval_id="approval-1")
    assert record.state is ApprovalState.PENDING

    first = ledger.consume("approval-1", binding)
    assert first.allowed is True
    assert first.reason_code == "APPROVAL_CONSUMED_ONCE"
    assert first.state is ApprovalState.CONSUMED
    assert first.operator_state == "approval_consumed_once"

    second = ledger.consume("approval-1", binding)
    assert second.allowed is False
    assert second.reason_code == "APPROVAL_ALREADY_CONSUMED"
    assert second.operator_state == "approval_consumed_blocked"

    missing = ledger.consume("does-not-exist", binding)
    assert missing.allowed is False
    assert missing.reason_code == "APPROVAL_NOT_FOUND"


def test_one_time_approval_revokes_on_binding_mismatch_and_enforces_expiry():
    ledger = OneTimeApprovalLedger()
    binding = _approval_binding()
    ledger.issue(binding, approval_id="approval-mismatch")

    mismatch = ledger.consume("approval-mismatch", _approval_binding(posting_id="job-2"))
    assert mismatch.allowed is False
    assert mismatch.reason_code == "APPROVAL_BINDING_MISMATCH"
    assert "posting_id" in mismatch.mismatched_fields
    assert mismatch.state is ApprovalState.REVOKED
    assert mismatch.operator_state == "approval_binding_mismatch_blocked"
    assert ledger.consume("approval-mismatch", binding).reason_code == "APPROVAL_REVOKED"

    start = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    ledger.issue(binding, approval_id="approval-exp", now=start, ttl_seconds=30)
    expired = ledger.consume("approval-exp", binding, now=start + timedelta(seconds=31))
    assert expired.allowed is False
    assert expired.reason_code == "APPROVAL_EXPIRED"
    assert expired.state is ApprovalState.EXPIRED

    ledger.issue(binding, approval_id="approval-revoke")
    revoked = ledger.revoke("approval-revoke")
    assert revoked.reason_code == "APPROVAL_REVOKED"
    assert ledger.consume("approval-revoke", binding).allowed is False

    with pytest.raises(ValueError, match="APPROVAL_INVALID_BINDING"):
        ledger.issue(
            ApprovalBinding(
                applicant_id="",
                user_id="u",
                target="t",
                platform="p",
                posting_id="j",
                region="r",
                adapter_name="a",
                frozen_payload_sha256="bad",
            )
        )


def test_payload_digest_is_stable_across_key_order():
    assert payload_digest({"b": 2, "a": 1}) == payload_digest({"a": 1, "b": 2})
    assert payload_digest({"a": 1}) != payload_digest({"a": 2})


# -------------------------------------------------------------- duplicate checks


def test_pre_launch_blocks_linked_duplicate_and_allows_primary(db_session):
    primary = _job(db_session, job_id="job-primary")
    duplicate = _job(db_session, job_id="job-duplicate", duplicate_of_id=primary.id)
    assert pre_launch_duplicate_check(db_session, duplicate).allowed is False
    blocked = pre_launch_duplicate_check(db_session, duplicate)
    assert blocked.reason_code == "DUPLICATE_PRE_LAUNCH_BLOCKED"
    assert blocked.operator_state == "duplicate_pre_launch_blocked"
    assert pre_launch_duplicate_check(db_session, primary).allowed is True


def test_pre_submit_blocks_uncertain_application_and_prior_evidence(db_session):
    job = _job(db_session, job_id="job-uncertain")
    application = Application(
        job_id=job.id,
        stage=PipelineStage.submission_uncertain.value,
        mode="live",
    )
    db_session.add(application)
    db_session.commit()

    blocked = pre_submit_duplicate_check(db_session, job)
    assert blocked.allowed is False
    assert blocked.reason_code == "DUPLICATE_PRE_SUBMIT_BLOCKED"
    assert "submission_uncertain" in blocked.detail
    assert blocked.operator_state == "duplicate_pre_submit_blocked"

    job2 = _job(db_session, job_id="job-evidence")
    app2 = Application(job_id=job2.id, stage=PipelineStage.submitted.value, mode="live")
    db_session.add(app2)
    db_session.commit()
    db_session.add(
        SubmissionEvidence(
            application_id=app2.id,
            kind="submission",
            sufficient=True,
            candidate_id="cand-1",
        )
    )
    db_session.commit()
    evidence_block = pre_submit_duplicate_check(db_session, job2)
    assert evidence_block.allowed is False
    assert "already submitted" in evidence_block.detail


def test_pre_submit_blocks_claimed_or_unknown_attempt_but_not_pending(db_session):
    job = _job(db_session, job_id="job-attempt")
    pending = ApplicationAttempt(
        attempt_key="attempt-pending",
        applicant_id="user-1",
        requisition_id="req-pending",
        job_id=job.id,
        claim_state="pending",
    )
    db_session.add(pending)
    db_session.commit()
    assert pre_submit_duplicate_check(db_session, job).allowed is True

    claimed = ApplicationAttempt(
        attempt_key="attempt-claimed",
        applicant_id="user-1",
        requisition_id="req-claimed",
        job_id=job.id,
        claim_state="claimed",
    )
    db_session.add(claimed)
    db_session.commit()
    blocked = pre_submit_duplicate_check(db_session, job)
    assert blocked.allowed is False
    assert blocked.reason_code == "DUPLICATE_ATTEMPT_CLAIM_BLOCKED"
    assert blocked.operator_state == "duplicate_attempt_claim_blocked"

    unknown = ApplicationAttempt(
        attempt_key="attempt-unknown",
        applicant_id="user-2",
        requisition_id="req-unknown",
        job_id=job.id,
        claim_state="submission_unknown",
    )
    db_session.add(unknown)
    db_session.commit()
    assert pre_submit_duplicate_check(db_session, job).reason_code == "DUPLICATE_ATTEMPT_CLAIM_BLOCKED"


# ---------------------------------------------------------- operational controls


def test_operational_control_defaults_keep_live_submission_off(db_session):
    prepare = evaluate_execution_controls(db_session, "greenhouse", ControlAction.PREPARE)
    dry_run = evaluate_execution_controls(db_session, "greenhouse", ControlAction.DRY_RUN)
    assert prepare.allowed is True
    assert dry_run.allowed is True

    submit = evaluate_execution_controls(db_session, "greenhouse", ControlAction.SUBMIT)
    assert submit.allowed is False
    assert submit.reason_code == "OPERATIONAL_LIVE_SUBMISSION_DISABLED"
    assert submit.operator_state == "live_submission_disabled_default"

    unknown = evaluate_execution_controls(db_session, "mystery-ats", ControlAction.DRY_RUN)
    assert unknown.allowed is False
    assert unknown.reason_code == "OPERATIONAL_UNKNOWN_PLATFORM"

    detect = evaluate_execution_controls(db_session, "icims", ControlAction.DRY_RUN)
    assert detect.allowed is False
    assert detect.reason_code in {"OPERATIONAL_ADAPTER_DETECT_ONLY", "OPERATIONAL_PLATFORM_DISABLED"}

    assert evaluate_execution_controls(db_session, "greenhouse", "bogus").reason_code == "OPERATIONAL_INVALID_ACTION"


def test_operational_controls_kill_switches_disablement_and_circuit_breaker(db_session):
    set_flag(db_session, "global_kill_switch", True)
    blocked = evaluate_execution_controls(db_session, "greenhouse", ControlAction.PREPARE)
    assert blocked.allowed is False
    assert blocked.reason_code == "OPERATIONAL_GLOBAL_KILL_SWITCH"
    assert blocked.operator_state == "global_kill_switch_engaged"
    set_flag(db_session, "global_kill_switch", False)

    set_flag(db_session, "global_submit_kill_switch", True)
    assert evaluate_execution_controls(db_session, "greenhouse", ControlAction.PREPARE).allowed is True
    submit_blocked = evaluate_execution_controls(db_session, "greenhouse", ControlAction.SUBMIT)
    assert submit_blocked.reason_code == "OPERATIONAL_GLOBAL_SUBMIT_KILL_SWITCH"
    set_flag(db_session, "global_submit_kill_switch", False)

    set_flag(db_session, "adapter.lever", False)
    disabled = evaluate_execution_controls(db_session, "lever", ControlAction.DRY_RUN)
    assert disabled.allowed is False
    assert disabled.reason_code == "OPERATIONAL_PLATFORM_DISABLED"
    assert disabled.operator_state == "platform_disabled_blocked"
    set_flag(db_session, "adapter.lever", True)

    set_flag(db_session, "allow_live_submission", True)
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    from app.scheduler import record_failure

    for _ in range(5):
        record_failure(db_session, "greenhouse", "selector_timeout", "submit", now=now)
    open_circuit = evaluate_execution_controls(
        db_session, "greenhouse", ControlAction.SUBMIT, human_approval_valid=True, now=now
    )
    assert open_circuit.allowed is False
    assert open_circuit.reason_code == "OPERATIONAL_CIRCUIT_OPEN"
    assert open_circuit.operator_state == "circuit_breaker_open_blocked"


def test_maturity_gates_require_approval_and_certified_live_adapter(db_session):
    set_flag(db_session, "allow_live_submission", True)

    lever = evaluate_execution_controls(db_session, "lever", ControlAction.SUBMIT)
    assert lever.allowed is False
    assert lever.reason_code == "OPERATIONAL_ADAPTER_DRY_RUN_ONLY"
    assert lever.operator_state == "adapter_dry_run_only_blocked"

    greenhouse = evaluate_execution_controls(db_session, "greenhouse", ControlAction.SUBMIT)
    assert greenhouse.allowed is False
    assert greenhouse.reason_code == "OPERATIONAL_HUMAN_APPROVAL_REQUIRED"
    assert greenhouse.operator_state == "human_approval_required"

    approved = evaluate_execution_controls(
        db_session, "greenhouse", ControlAction.SUBMIT, human_approval_valid=True
    )
    assert approved.allowed is True
    assert approved.reason_code == "OPERATIONAL_CONTROL_CLEAR"

    assert all(info.maturity is not AdapterMaturity.certified_autonomous for info in ADAPTER_CATALOG.values())


# ------------------------------------------------------------ shared interface


@pytest.mark.parametrize(
    ("platform", "url"),
    [
        ("greenhouse", "https://boards.greenhouse.io/midnite/jobs/1"),
        ("lever", "https://jobs.lever.co/acme/123"),
        ("ashby", "https://jobs.ashbyhq.com/midnite/123"),
        ("smartrecruiters", "https://jobs.smartrecruiters.com/Acme/123"),
        ("workday", "https://bmo.wd3.myworkdayjobs.com/External/job/123"),
    ],
)
def test_shared_adapter_interface_across_primary_ats(platform, url):
    assert detect_platform(url) == platform
    assert platform in ADAPTER_CATALOG
    assert ADAPTER_CATALOG[platform].maturity is not AdapterMaturity.certified_autonomous
    adapter_cls = REGISTRY.get(platform)
    assert issubclass(adapter_cls, PlatformAdapter)
    adapter = adapter_cls(
        html=(
            '<form><label for="email">Email</label><input id="email" name="email" type="email" required>'
            '<label for="first_name">First name</label><input id="first_name" name="first_name" type="text"></form>'
        ),
        url=url,
    )
    assert isinstance(adapter, PlatformAdapter)

    async def exercise():
        await adapter.open_application(url)
        fields = await adapter.identify_fields()
        assert any(field.key == "email" for field in fields)
        await adapter.fill_fields({"email": "sam@example.test", "first_name": "Sam"})
        await adapter.upload_documents("resume.pdf", "cover.pdf")
        validation = await adapter.validate()
        assert validation.ok is True
        dry_run = await adapter.submit("dry_run")
        assert dry_run.submitted is False
        assert dry_run.metadata["mode"] == "dry_run"
        autonomous = await adapter.submit("autonomous")
        assert autonomous.submitted is False
        assert autonomous.metadata.get("blocked") is True
        return adapter

    adapter = asyncio.run(exercise())
    assert adapter.opened is True
    assert adapter.uploaded["resume"] == "resume.pdf"


def test_generic_adapter_implements_same_interface_and_blocks_live_submit():
    assert detect_platform("https://careers.example.test/apply/42") == "generic"
    adapter = REGISTRY.get("generic")(html='<label for="email">Email</label><input id="email" type="email">', url="https://x.test")
    assert isinstance(adapter, PlatformAdapter)
    result = asyncio.run(adapter.submit("autonomous"))
    assert result.submitted is False
    assert result.metadata.get("blocked") is True
