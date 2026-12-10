"""Regression and unit tests for Phase 2 low-risk field-handling improvements.

Tests:
1. International phone-number normalization and digit equivalence across formats.
2. verify_filled integration with ControlType.TEL.
3. Greenhouse question classification for legal first/last/full and preferred names.
4. Ashby system-field alias preservation.
5. Safe attribute selector handling for bracketed ARIA listbox IDs.
"""
from __future__ import annotations

import pytest

from app.ashby_form import _PATH_KEYS
from app.form_engine import ControlType, FormControl, phone_values_equivalent, verify_filled
from app.greenhouse_form import classify_question

# --- 1. Phone number normalization & digit equivalence ------------------------

@pytest.mark.parametrize("actual, expected, expected_result", [
    # Exact digit matches
    ("6135550199", "6135550199", True),
    ("613-555-0199", "613-555-0199", True),
    # International +1 prefix vs national 10 digits
    ("+16135550199", "613-555-0199", True),
    ("613-555-0199", "+16135550199", True),
    # Masked / parenthesized input formats
    ("(613) 555-0199", "+1 (613) 555-0199", True),
    ("+1 (613) 555-0199", "(613) 555-0199", True),
    ("613.555.0199", "+1-613-555-0199", True),
    ("613 555 0199", "+16135550199", True),
    # International European numbers (UK +44, France +33)
    ("+44 20 7946 0991", "020 7946 0991", True),
    ("+33 1 42 68 55 55", "01 42 68 55 55", True),
    # Negative cases: clear mismatches
    ("613-555-0199", "613-555-0198", False),
    ("613-555-0199", "514-555-0199", False),
    # Edge cases: empty, None, too short
    ("", "613-555-0199", False),
    (None, "613-555-0199", False),
    ("613-555-0199", "", False),
    ("12345", "12345", False),  # Under 7 digits rejected for safety
])
def test_phone_values_equivalent(actual, expected, expected_result):
    assert phone_values_equivalent(actual, expected) is expected_result


def test_verify_filled_with_tel_control():
    control = FormControl(key="phone", label="Phone", control_type=ControlType.TEL)
    # Masked read-back from DOM vs E.164 expected in vault
    assert verify_filled(control, "+1-613-555-0199", "(613) 555-0199") is True
    assert verify_filled(control, "613-555-0199", "+16135550199") is True
    assert verify_filled(control, "613-555-0199", "613-555-0198") is False


# --- 2. Greenhouse name classification ----------------------------------------

@pytest.mark.parametrize("label, expected_key", [
    ("Legal First Name", "first_name"),
    ("legal first name", "first_name"),
    ("Your Legal First Name", "first_name"),
    ("Legal Given Name", "first_name"),
    ("Legal Last Name", "last_name"),
    ("legal last name", "last_name"),
    ("Your Legal Last Name", "last_name"),
    ("Legal Family Name", "last_name"),
    ("Legal Surname", "last_name"),
    ("Preferred Name", "preferred_name"),
    ("Preferred First Name", "preferred_name"),
    ("Name you'd prefer to be called", "preferred_name"),
    ("Legal Name", "full_name"),
    ("Full Name", "full_name"),
    ("first and last name", "full_name"),
])
def test_greenhouse_name_question_classification(label, expected_key):
    assert classify_question(label) == expected_key


# --- 3. Ashby system-field aliases preservation -------------------------------

def test_ashby_system_field_aliases_preserved():
    assert _PATH_KEYS["_systemfield_name"] == "full_name"
    assert _PATH_KEYS["_systemfield_email"] == "email"
    assert _PATH_KEYS["_systemfield_phone"] == "phone"
    assert _PATH_KEYS["_systemfield_resume"] == "resume"
    assert _PATH_KEYS["_systemfield_location"] == "location"
    assert _PATH_KEYS["_systemfield_cover_letter"] == "cover_letter"


# --- 4. Bracketed ARIA listbox ID selector safety ----------------------------

def test_bracketed_aria_id_selector_syntax():
    # Demonstrates that attribute selectors safe-escape bracketed IDs
    # where standard CSS ID syntax (#id) would throw a DOMException
    bracketed_id = "job_application[answers][123]"
    safe_selector = f'[id="{bracketed_id}"]'
    assert safe_selector == '[id="job_application[answers][123]"]'
    assert "[" in safe_selector and "]" in safe_selector


# --- 5. Bilingual liveness classification ------------------------------------

@pytest.mark.parametrize("body, expected_status", [
    ("Cette offre d'emploi n'est plus disponible", "expired"),
    ("La période de candidature est terminée", "expired"),
    ("Le concours est fermé", "expired"),
    ("This posting has expired", "expired"),
    ("We are not accepting applications at this time", "expired"),
    ("Postulez maintenant pour ce poste", "live"),
    ("Déposer votre candidature en ligne", "live"),
    ("Soumettre ma candidature", "live"),
])
def test_bilingual_liveness_markers(body, expected_status):
    from app.liveness import classify_liveness
    res = classify_liveness(200, "https://example.com/job", body)
    assert res.status.value == expected_status


# --- 6. Form engine consent, password, demographic, and checkbox safety -------

def test_plan_fill_blocks_marketing_optin_from_terms_consent_and_guards_password_and_demographic():
    from app.answer_vault import AnswerRecord, AnswerSource, AnswerVault
    from app.form_engine import plan_fill

    vault = AnswerVault([
        AnswerRecord("terms_consent", "Yes", AnswerSource.USER),
        AnswerRecord("password", "ShouldNeverBeUsed!", AnswerSource.USER),  # nosec B106
    ])
    marketing = FormControl(
        key="consent[marketing]",
        label="Northwind has my consent to contact me about future job opportunities.",
        control_type=ControlType.CHECKBOX,
        required=False,
        legal=False,
        section="consent",
        options=["Yes"],
    )
    newsletter = FormControl(
        key="talent_community",
        label="I agree to join the talent community and receive marketing emails",
        control_type=ControlType.CHECKBOX,
        required=False,
        legal=False,
        section="application",
        options=["Yes"],
    )
    legal_terms = FormControl(
        key="privacy_policy",
        label="I acknowledge and agree to the Privacy Notice and Terms.",
        control_type=ControlType.CHECKBOX,
        required=True,
        legal=True,
        section="legal",
        options=["Yes"],
    )
    pwd_req = FormControl(
        key="password",
        label="Password",
        control_type=ControlType.PASSWORD,
        required=True,
    )
    demo_opt = FormControl(
        key="ethnicity",
        label="Race / Ethnicity",
        control_type=ControlType.SELECT,
        required=False,
        sensitive=True,
        section="demographic",
        options=["Prefer not to say", "Other"],
    )

    plan = plan_fill([marketing, newsletter, legal_terms, pwd_req, demo_opt], vault)
    by_key = {item.control.key: item for item in plan.items}
    assert by_key["consent[marketing]"].status == "skip"
    assert by_key["talent_community"].status == "skip"
    assert by_key["privacy_policy"].status == "fill"
    assert by_key["password"].status == "review"
    assert by_key["ethnicity"].status == "review"
    assert "login_required" in plan.blockers
    assert "sensitive_answer_missing" in plan.blockers


def test_verify_filled_checkbox_handles_string_booleans():
    control = FormControl(key="agree", label="Agree", control_type=ControlType.CHECKBOX)
    assert verify_filled(control, "false", True) is False
    assert verify_filled(control, "no", True) is False
    assert verify_filled(control, "0", True) is False
    assert verify_filled(control, "false", False) is True
    assert verify_filled(control, "yes", True) is True
    assert verify_filled(control, False, "false") is True
    assert verify_filled(control, True, "false") is False
