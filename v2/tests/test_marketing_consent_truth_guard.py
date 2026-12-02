"""Generic terms_consent must never fill a marketing opt-in.

Field shapes for consent[marketing] are copied from the Magnet Forensics
(Lever) dry-run (Bot 04 run-09 plan_trace): key, label, section, type, and
a single checkbox option "1". No personal data is included.
"""
from __future__ import annotations

import pytest

from app.answer_policy_compiler import load_master_policy
from app.answer_vault import (
    AnswerRecord,
    AnswerSource,
    AnswerVault,
    FieldRequest,
    ResolutionStatus,
    _implicit_marketing_default,
    is_marketing_consent_field,
)
from app.form_engine import ControlType, FormControl, plan_fill
from app.truth_guard import classify_consent_field

# Magnet Forensics (Lever) marketing checkbox, as recorded in plan_trace.
MAGNET_MARKETING = FormControl(
    key="consent[marketing]",
    label="consent[marketing]",
    control_type=ControlType.CHECKBOX,
    required=False,
    options=["1"],
    name="consent[marketing]",
    input_type="checkbox",
    confidence=0.85,
    sensitive=False,
    legal=False,
    section="consent",
    vault_keys=["consent[marketing]"],
    option_values={"1": "1"},
)

AFFIRMATIVE = {"1", "yes", "true"}


def _terms_only_vault() -> AnswerVault:
    return AnswerVault(
        [
            AnswerRecord(key="terms_consent", value="Yes", source=AnswerSource.USER),
            AnswerRecord(key="agreement_consent", value="Yes", source=AnswerSource.USER),
            AnswerRecord(key="general_consent", value="Yes", source=AnswerSource.USER),
        ]
    )


def _privacy_control() -> FormControl:
    return FormControl(
        key="privacy_statement",
        label="Accept applicant privacy statement?",
        control_type=ControlType.CHECKBOX,
        required=False,
        options=["1"],
        name="privacy_statement",
        input_type="checkbox",
        confidence=0.85,
        legal=True,
        section="consent",
        vault_keys=["privacy_statement"],
        option_values={"1": "1"},
    )


def _terms_control() -> FormControl:
    return FormControl(
        key="terms_and_conditions",
        label="Do you agree to our terms and conditions?",
        control_type=ControlType.CHECKBOX,
        required=False,
        options=["1"],
        name="terms_and_conditions",
        input_type="checkbox",
        confidence=0.85,
        legal=True,
        section="consent",
        vault_keys=["terms_and_conditions"],
        option_values={"1": "1"},
    )


def _marketing_item(plan) -> object:
    return next(item for item in plan.items if item.control.key == "consent[marketing]")


def _is_affirmative(value: object) -> bool:
    return str(value).strip().lower() in AFFIRMATIVE


def test_terms_consent_does_not_fill_marketing_opt_in() -> None:
    """terms_consent=Yes with no marketing answer must not opt in."""
    plan = plan_fill([MAGNET_MARKETING], _terms_only_vault())
    item = _marketing_item(plan)
    assert item.status in {"skip", "fill"}
    if item.status == "fill":
        assert item.value is not None
        assert not _is_affirmative(item.value)
    resolved = _terms_only_vault().resolve(FieldRequest(key="consent[marketing]", required=False))
    assert resolved.status is not ResolutionStatus.RESOLVED or not _is_affirmative(resolved.value)


def test_lever_consent_marketing_is_classified_as_marketing_not_terms() -> None:
    from app.truth_guard import classify_consent_field

    assert classify_consent_field("consent[marketing]", "consent[marketing]") == "marketing"
    assert classify_consent_field("consent[marketing]", "") == "marketing"
    policy = load_master_policy(force_reload=True)
    item, score = policy.find_match("consent[marketing]")
    assert item is not None
    assert item.key == "marketing_consent"
    assert item.key != "terms_consent"
    assert score >= 70.0
    labeled, _ = policy.find_match("Marketing updates?")
    assert labeled is not None
    assert labeled.key == "marketing_consent"


def test_explicit_marketing_yes_may_be_filled() -> None:
    vault = AnswerVault(
        [
            AnswerRecord(key="terms_consent", value="Yes", source=AnswerSource.USER),
            AnswerRecord(key="marketing_consent", value="Yes", source=AnswerSource.USER),
        ]
    )
    plan = plan_fill([MAGNET_MARKETING], vault)
    item = _marketing_item(plan)
    assert item.status == "fill"
    assert _is_affirmative(item.value)


def test_terms_and_privacy_still_resolve_from_terms_consent() -> None:
    vault = _terms_only_vault()
    plan = plan_fill([_privacy_control(), _terms_control()], vault)
    assert len(plan.items) == 2
    for item in plan.items:
        assert item.status == "fill"
        assert _is_affirmative(item.value)
    resolved = vault.resolve(FieldRequest(key="terms_consent"))
    assert resolved.status is ResolutionStatus.RESOLVED
    assert resolved.value == "Yes"
    policy = load_master_policy(force_reload=True)
    privacy, _ = policy.find_match("Accept applicant privacy statement?")
    terms, _ = policy.find_match("Do you agree to our terms and conditions?")
    assert privacy is not None and privacy.key == "terms_consent"
    assert terms is not None and terms.key == "terms_consent"


MARKETING_DEFAULT_REASON = "marketing opt-in defaults to no without an explicit answer"

# Aliases that _canonical_key maps to marketing_consent, excluding the bare catalog key.
MARKETING_OPT_IN_ALIASES = (
    "consent[marketing]",
    "consent_marketing",
    "marketing_opt_in",
    "marketing_opt-in",
    "marketingconsent",
)

SENSITIVE_FIELD_CASES = (
    # EEO / self-identification
    ("gender", "Gender"),
    ("gender_identity", "Gender identity"),
    ("race_ethnicity", "Race / ethnicity"),
    ("race", "Race"),
    ("veteran_status", "Veteran status"),
    ("veteran", "Are you a veteran?"),
    ("disability", "Disability status"),
    ("disability_status", "Disability"),
    # Compensation
    ("salary_expectation", "Desired salary"),
    ("desired_salary", "What are your salary expectations?"),
    ("salary", "Salary"),
    # Work authorization / sponsorship
    ("work_authorization", "Are you authorized to work in Canada?"),
    ("sponsorship", "Will you require sponsorship?"),
    ("sponsorship_required", "Do you now or in the future require visa sponsorship?"),
    # Other high-sensitivity declarations
    ("criminal_record", "Criminal record"),
    ("citizenship", "Citizenship"),
)

# Question text used as the field key, mixing consent/opt-in/agree wording with
# sensitive topics. None of these are marketing-consent aliases.
ADVERSARIAL_SENSITIVE_KEYS = (
    "I consent to providing my gender",
    "Do you agree to disclose salary expectations",
    "Opt in to sponsorship",
    "consent to work authorization",
    "I agree to disclose my veteran status",
    "disability opt in",
    "race and ethnicity consent",
    "I consent to a criminal record check",
)


def _empty_vault() -> AnswerVault:
    return AnswerVault([])


def _is_marketing_default(resolved) -> bool:
    return (
        resolved.status is ResolutionStatus.RESOLVED
        and resolved.value == "No"
        and resolved.reason == MARKETING_DEFAULT_REASON
    )


@pytest.mark.parametrize("key", MARKETING_OPT_IN_ALIASES)
def test_marketing_opt_in_alias_gets_implicit_default(key: str) -> None:
    """A concrete marketing alias with no stored answer resolves to No.

    This return happens before sensitivity-tier assignment, so the default
    answer has no sensitivity_level. The bare catalog key marketing_consent
    is intentionally excluded (see test_bare_marketing_consent_key_is_not_defaulted).
    """
    assert _implicit_marketing_default(key) is True
    resolved = _empty_vault().resolve(FieldRequest(key=key, required=False))
    assert _is_marketing_default(resolved)
    assert resolved.sensitivity_level is None


def test_bare_marketing_consent_key_is_not_defaulted() -> None:
    """The catalog key stays unanswered until an explicit value is stored."""
    assert _implicit_marketing_default("marketing_consent") is False
    resolved = _empty_vault().resolve(FieldRequest(key="marketing_consent", required=False))
    assert not _is_marketing_default(resolved)
    assert resolved.value is None
    assert resolved.status is ResolutionStatus.REVIEW
    assert resolved.reason == "no answer stored"
    # Fell through to normal tier logic (marketing_consent is in SENSITIVE_KEYS).
    assert resolved.sensitivity_level == "high"


@pytest.mark.parametrize("key,label", SENSITIVE_FIELD_CASES)
def test_sensitive_fields_never_get_implicit_marketing_default(key: str, label: str) -> None:
    """EEO, salary, sponsorship, and related keys fall through to tier logic."""
    assert _implicit_marketing_default(key) is False
    resolved = _empty_vault().resolve(FieldRequest(key=key, required=False))
    assert not _is_marketing_default(resolved)
    assert resolved.value is None
    assert resolved.status is ResolutionStatus.REVIEW
    assert resolved.reason == "no answer stored"
    # Normal tier logic ran (these keys are sensitive or always-high).
    assert resolved.sensitivity_level == "high"
    # An adversarial label on a sensitive key still does not default via plan_fill.
    control = FormControl(
        key=key,
        label=label,
        control_type=ControlType.TEXT,
        required=False,
        name=key,
        sensitive=True,
        vault_keys=[key],
    )
    plan = plan_fill([control], _empty_vault())
    assert len(plan.items) == 1
    item = plan.items[0]
    assert item.status != "fill" or item.value != "No"


@pytest.mark.parametrize(
    "key,label",
    [
        ("gender", "I consent to providing my gender"),
        ("salary_expectation", "Do you agree to disclose salary expectations"),
        ("sponsorship", "Opt in to sponsorship"),
        ("work_authorization", "I consent to confirming work authorization"),
        ("veteran_status", "I agree to disclose my veteran status"),
        ("disability", "Please opt in to sharing disability status"),
        ("race_ethnicity", "I consent to providing my race and ethnicity"),
        ("criminal_record", "I agree to a criminal record declaration"),
    ],
)
def test_adversarial_consent_wording_on_sensitive_fields_is_not_marketing_default(
    key: str, label: str
) -> None:
    """Sensitive topics plus 'consent' / 'opt in' / 'agree' still do not default."""
    assert _implicit_marketing_default(key) is False
    resolved = _empty_vault().resolve(FieldRequest(key=key, required=False))
    assert not _is_marketing_default(resolved)
    assert resolved.value is None
    assert resolved.status is ResolutionStatus.REVIEW
    assert resolved.reason == "no answer stored"
    assert resolved.sensitivity_level == "high"
    assert classify_consent_field(key, label) != "marketing"
    control = FormControl(
        key=key,
        label=label,
        control_type=ControlType.TEXT,
        required=False,
        name=key,
        sensitive=True,
        vault_keys=[key],
    )
    plan = plan_fill([control], _empty_vault())
    assert len(plan.items) == 1
    item = plan.items[0]
    assert item.status != "fill" or item.value != "No"


@pytest.mark.parametrize("key", ADVERSARIAL_SENSITIVE_KEYS)
def test_adversarial_sensitive_question_used_as_key_is_not_marketing_default(key: str) -> None:
    """When the question text itself is the field key, implicit default still stays off."""
    assert _implicit_marketing_default(key) is False
    resolved = _empty_vault().resolve(FieldRequest(key=key, required=False))
    assert not _is_marketing_default(resolved)
    assert resolved.value is None
    assert resolved.status is ResolutionStatus.REVIEW
    assert resolved.reason == "no answer stored"
    # Not a known sensitive alias, so tier logic still ran (low, not the marketing default).
    assert resolved.sensitivity_level is not None


EXPERIENCE_QUESTIONS_NOT_MARKETING_CONSENT = (
    "Have you run marketing email campaigns?",
    "Describe your experience managing company newsletters",
    "Years of experience with marketing emails",
    "Have you written marketing emails for B2B clients?",
)

CONSENT_WORDING_MARKETING_CONTROLS = (
    "I would like to receive marketing emails",
    "Opt in to company newsletters",
    "Yes, subscribe me to marketing email updates",
    "I consent to receive marketing communications",
)


@pytest.mark.parametrize("question", EXPERIENCE_QUESTIONS_NOT_MARKETING_CONSENT)
def test_experience_questions_are_not_marketing_consent_fields(question: str) -> None:
    """Experience questions that mention marketing email/newsletters are not opt-ins."""
    assert is_marketing_consent_field(question, question) is False
    assert classify_consent_field(question, question) != "marketing"
    policy = load_master_policy(force_reload=True)
    item, _score = policy.find_match(question)
    assert item is None or item.key != "marketing_consent"


@pytest.mark.parametrize("question", CONSENT_WORDING_MARKETING_CONTROLS)
def test_consent_wording_controls_still_map_to_marketing_consent(question: str) -> None:
    """Opt-in / subscribe / receive / consent wording next to marketing topics still maps."""
    assert is_marketing_consent_field(question, question) is True
    assert classify_consent_field(question, question) == "marketing"
    policy = load_master_policy(force_reload=True)
    item, score = policy.find_match(question)
    assert item is not None
    assert item.key == "marketing_consent"
    assert score == 100.0
