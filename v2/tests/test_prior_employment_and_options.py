"""Prior-employment answers from verified history, and deterministic option derivation."""
from __future__ import annotations

from app.answer_vault import AnswerRecord, AnswerSource, AnswerVault
from app.form_engine import ControlType, FormControl, plan_fill
from app.option_derivation import derive_option, parse_languages
from app.prior_employment import employer_in_label, looks_like, tag_prior_employer

HISTORY = {"employment_0_company": "Northwind Credit Union", "employment_1_company": "Lakeshore Payments Inc."}
LANGS = "English (Native)|French (Professional working)"


def _vault(answers: dict[str, str]) -> AnswerVault:
    return AnswerVault([AnswerRecord(key, value, AnswerSource.USER) for key, value in answers.items()])


def _prior(board: str, label: str, options: list[str], *, control_type=ControlType.SELECT, key="question_1"):
    control = FormControl(key=key, label=label, control_type=control_type, required=True, options=options, confidence=0.9)
    tag_prior_employer([control], board)
    return control


def _only(plan):
    assert len(plan.items) == 1
    return plan.items[0]


def test_known_employer_goes_to_review():
    control = _prior("lakeshore", "Have you previously worked for Lakeshore?", ["Yes", "No"])
    assert control.employer == "lakeshore"
    plan = plan_fill([control], _vault(HISTORY))
    item = _only(plan)
    assert item.status == "review"
    assert "Lakeshore Payments" in item.reason
    assert "ambiguous_question" in plan.blockers


def test_lookalike_employer_goes_to_review():
    control = _prior("northwind", "Have you ever been previously employed by Northwind?",
                     ["No", "Yes - Intern", "Yes - Full Time Employment"])
    item = _only(plan_fill([control], _vault(HISTORY)))
    assert item.status == "review"
    assert "possible match" in item.reason


def test_lookalike_similarity_and_suffixes():
    assert looks_like("northwnd", "Northwind Credit Union")
    assert looks_like("lakeshore payments", "Lakeshore Payments Inc.")
    assert looks_like("acme", "ACME Corp")
    assert not looks_like("gitlab", "Northwind Credit Union")


def test_empty_history_goes_to_review():
    control = _prior("gitlab", "Have you previously been employed by GitLab?", ["Yes", "No"])
    plan = plan_fill([control], _vault({}))
    item = _only(plan)
    assert item.status == "review"
    assert "no verified employment history" in item.reason


def test_absent_employer_fills_the_single_no_option():
    control = _prior("gitlab", "Have you previously been employed by GitLab?", ["Yes", "No"])
    item = _only(plan_fill([control], _vault(HISTORY)))
    assert (item.status, item.value) == ("fill", "No")


def test_absent_employer_fills_no_on_a_multiselect():
    options = ["No, I have not worked for D2L in any capacity", "Yes, as an employee", "Yes, as a contractor"]
    control = _prior("d2l", "Have you previously worked for D2L in any capacity?", options,
                     control_type=ControlType.MULTISELECT)
    item = _only(plan_fill([control], _vault(HISTORY)))
    assert (item.status, item.value) == ("fill", [options[0]])


def test_ambiguous_no_options_go_to_review():
    control = _prior("gitlab", "Have you previously been employed by GitLab?", ["No", "No - but applied before", "Yes"])
    assert _only(plan_fill([control], _vault(HISTORY))).status == "review"


def test_label_that_does_not_name_the_board_is_not_tagged():
    label = "Have you previously been employed by the US government?"
    control = _prior("asana", label, ["Yes", "No"])
    assert control.employer == ""
    assert employer_in_label("asana", label) == ""
    assert _only(plan_fill([control], _vault(HISTORY))).status == "review"


def test_explicit_answer_for_the_question_wins_over_history_rule():
    control = _prior("northwind", "Have you ever been previously employed by Northwind?", ["No", "Yes - Intern"])
    item = _only(plan_fill([control], _vault({**HISTORY, "question_1": "Yes - Intern"})))
    assert (item.status, item.value) == ("fill", "Yes - Intern")


def test_sensitive_or_legal_controls_never_use_the_history_rule():
    control = _prior("gitlab", "Have you previously been employed by GitLab?", ["Yes", "No"])
    control.legal = True
    assert _only(plan_fill([control], _vault(HISTORY))).status == "review"


def _lang_control(label: str, options: list[str], control_type=ControlType.SELECT):
    return FormControl(key="question_9", label=label, control_type=control_type, required=True, options=options,
                       confidence=0.9, vault_keys=["language_proficiency"])


def test_parse_languages_maps_to_cefr():
    assert parse_languages(LANGS) == {"english": "C2", "french": "B2"}


def test_bilingual_yes_when_both_languages_professional():
    control = _lang_control("Are you fluent in BOTH French AND English?",
                            ["YES, I am fluent in both.", "NO, I am not bilingual."])
    item = _only(plan_fill([control], _vault({"language_proficiency": LANGS})))
    assert (item.status, item.value) == ("fill", "YES, I am fluent in both.")


def test_bilingual_below_professional_goes_to_review():
    control = _lang_control("Are you fluent in BOTH French AND English?",
                            ["YES, I am fluent in both.", "NO, I am not bilingual."])
    vault = _vault({"language_proficiency": "English (Native)|French (Elementary)"})
    assert _only(plan_fill([control], vault)).status == "review"


def test_cefr_scale_picks_the_weaker_language():
    options = ["A1: No proficiency", "A2: Elementary", "B1: Intermediate", "B2: Upper intermediate",
               "C1: Advanced", "C2: Bilingual/Native speaker"]
    control = _lang_control("Rate your English and French proficiency", options, ControlType.MULTISELECT)
    item = _only(plan_fill([control], _vault({"language_proficiency": LANGS})))
    assert (item.status, item.value) == ("fill", ["B2: Upper intermediate"])


def test_non_bilingual_language_question_is_not_derived():
    control = _lang_control("Do you speak Spanish?", ["Yes", "No"])
    assert derive_option(control, LANGS, "language_proficiency") is None


def test_yes_no_prefix_matching():
    control = FormControl(key="q", label="Are you open to hybrid work?", control_type=ControlType.SELECT,
                          options=["Yes, I am open to it", "No, remote only"])
    assert derive_option(control, "Yes") == "Yes, I am open to it"
    assert derive_option(control, "no") == "No, remote only"
    assert derive_option(control, "Maybe") is None
    two_yes = FormControl(key="q", label="x", control_type=ControlType.SELECT, options=["Yes - A", "Yes - B", "No"])
    assert derive_option(two_yes, "Yes") is None


def test_derive_option_supports_string_key_and_options_list():
    assert derive_option("terms_consent", "Yes", ["I agree", "I disagree"]) == "I agree"
    assert derive_option("salary_expectation", "65000", ["50k-60k", "60k-70k", "70k-80k"]) == "60k-70k"
    assert derive_option("work_location_preference", "Remote Canada", ["Remote within Canada", "In-office"]) == "Remote within Canada"
    assert derive_option("timezone", "Eastern Time", ["GMT-5 :Eastern Standard Time (EST)", "GMT-8 :Pacific Standard Time (PST)"]) == "GMT-5 :Eastern Standard Time (EST)"
    # Resilient against non-string keys
    assert derive_option("terms_consent", "Yes", ["Yes", "No"]) == "Yes"


def test_gender_veteran_referral_and_experience_option_derivation():
    # Gender: Man -> Male (and Woman -> Female), without substring bug ('man' inside 'woman')
    c_gen = FormControl(
        key="demographic_4005225008", label="What gender do you identify as?",
        control_type=ControlType.SELECT,
        options=["Female", "Male", "Non-binary", "Prefer not to respond"],
        section="demographic", required=False, sensitive=True, vault_keys=["demographic_4005225008", "gender"],
    )
    assert derive_option(c_gen, "Man", "gender") == "Male"
    assert derive_option(c_gen, "Woman", "gender") == "Female"

    # Veteran: No -> I am not a veteran / I am not a protected veteran
    c_vet = FormControl(
        key="question_18933206008",
        label='If you are a veteran of the armed forces in your country and would like to identify this fact to our recruiting team, please write "YES" in the text box below.',
        control_type=ControlType.SELECT,
        options=["I am not a veteran", "I identify as a veteran", "I do not wish to answer"],
        section="application", required=False, sensitive=True,
    )
    assert derive_option(c_vet, "No", "veteran_status") == "I am not a veteran"

    # Referral comma-separated multi-source policy string
    c_ref = FormControl(
        key="question_18073604008", label="How did you hear about this job opportunity?",
        control_type=ControlType.SELECT,
        options=["Referral", "LinkedIn", "Indeed", "Other"],
        required=True, vault_keys=["question_18073604008", "referral_source"],
    )
    assert derive_option(c_ref, "Indeed, LinkedIn, Social Media", "referral_source") == "Indeed"

    # Experience duration stored on a boolean Yes/No experience question
    c_exp = FormControl(
        key="cards[x][field0]", label="Do you have experience in Customer Support with a SaaS technology?",
        control_type=ControlType.RADIO, options=["Yes", "No"], required=True,
    )
    assert derive_option(c_exp, "3-5 years") == "Yes"
    assert derive_option(c_exp, "0 years") == "No"


def test_optional_questions_never_stall_application_plan():
    # Optional demographic or custom sensitive field without match skips instead of blocking
    opt_unmatched = FormControl(
        key="demographic_custom", label="What gender do you identify as?",
        control_type=ControlType.SELECT, options=["Option A", "Option B"],
        section="demographic", required=False, sensitive=True,
    )
    opt_vet_text = FormControl(
        key="question_vet_text",
        label='If you are a veteran of the armed forces in your country, please write "YES" in the text box below.',
        control_type=ControlType.TEXT, options=[], section="application", required=False, sensitive=True,
    )
    plan = plan_fill([opt_unmatched, opt_vet_text], _vault({"gender": "Man"}))
    assert plan.ready is True
    assert plan.blockers == []
    assert all(item.status == "skip" for item in plan.items)


def test_consent_and_disclaimer_never_turns_no_into_yes_on_single_option():
    single_yes = FormControl(
        key="non_compete_check",
        label="I acknowledge I am bound by a non-compete",
        control_type=ControlType.RADIO,
        options=["Yes"],
        legal=True,
        sensitive=True,
    )
    assert derive_option(single_yes, "No") is None
    assert derive_option(single_yes, "False") is None

    single_agree = FormControl(
        key="terms_consent",
        label="I agree to the terms",
        control_type=ControlType.RADIO,
        options=["I agree"],
        legal=True,
        sensitive=False,
    )
    assert derive_option(single_agree, "No", "terms_consent") is None
    assert derive_option(single_agree, "Yes", "terms_consent") == "I agree"

    sensitive_yes_no = FormControl(
        key="export_control",
        label="Are you subject to export control restrictions?",
        control_type=ControlType.SELECT,
        options=["Yes", "No"],
        legal=True,
        sensitive=True,
    )
    assert derive_option(sensitive_yes_no, "No") == "No"


def test_option_derivation_safety_boundaries():
    # Negative option text must never be picked as affirmative for value="Yes"
    neg_only = FormControl(
        key="terms_consent",
        label="Do you agree to the terms?",
        control_type=ControlType.SELECT,
        options=["I do not agree"],
        legal=True,
    )
    assert derive_option(neg_only, "Yes", "terms_consent") is None

    single_no = FormControl(
        key="q_single_no",
        label="Are you willing to relocate?",
        control_type=ControlType.SELECT,
        options=["No"],
    )
    assert derive_option(single_no, "Yes") is None

    # Work location must not match "ca" inside "America" or "California"
    loc_ctrl = FormControl(
        key="work_location_preference",
        label="Select work location",
        control_type=ControlType.SELECT,
        options=["Remote within Canada", "Remote within US", "In-office"],
    )
    assert derive_option(loc_ctrl, "Remote - North America") is None
    assert derive_option(loc_ctrl, "Remote - California") is None
    assert derive_option(loc_ctrl, "Remote (CA)") == "Remote within Canada"

    # Non-Eastern timezone tie-breaking uses the zone's own offset/cities
    tz_ctrl = FormControl(
        key="time_zone",
        label="Time zone",
        control_type=ControlType.SELECT,
        options=[
            "GMT-8 :Pacific Standard Time (Vancouver)",
            "GMT-8 :Pacific Daylight Time",
            "GMT-5 :Eastern Standard Time (EST)",
        ],
    )
    assert derive_option(tz_ctrl, "Pacific", "time_zone") == "GMT-8 :Pacific Standard Time (Vancouver)"

    # French bilingual label + hourly salary options
    fr_bi = _lang_control("Êtes-vous bilingue (anglais et français) ?", ["Yes", "No"])
    assert derive_option(fr_bi, LANGS, "language_proficiency") == "Yes"

    hourly_sal = FormControl(
        key="salary_expectation",
        label="Expected salary",
        control_type=ControlType.SELECT,
        options=["$20 - $25 / hr", "$30 - $40 / hr"],
    )
    assert derive_option(hourly_sal, "65000", "salary_expectation") == "$30 - $40 / hr"

    # Sensitive/legal "have you..." questions never derive Yes from duration strings
    sensitive_have_you = FormControl(
        key="background_q",
        label="Have you ever been convicted of a felony?",
        control_type=ControlType.RADIO,
        options=["Yes", "No"],
        sensitive=True,
    )
    assert derive_option(sensitive_have_you, "3 years") is None


def test_prior_employment_gap_and_checkbox_fail_closed():
    from app import prior_employment

    # Gap at index 0 should still detect employment_1_company
    vault = _vault({"employment_1_company": "Maple Bank"})
    control = _prior("maple", "Have you ever worked for Maple Bank before?", ["Yes", "No"])
    assert control.employer == "maple"
    assert _only(plan_fill([control], vault)).status == "review"

    # French & mixed-case prior employment pattern
    assert prior_employment.PRIOR_EMPLOYMENT_RE.search("Avez-vous déjà travaillé chez Acme ?")
    assert prior_employment.PRIOR_EMPLOYMENT_RE.search("Have you ever worked for Acme?")

    # Empty-options checkbox/select must fail closed to review rather than filling "No"
    chk = _prior("gitlab", "Have you previously worked for GitLab?", [], control_type=ControlType.CHECKBOX)
    assert _only(plan_fill([chk], _vault(HISTORY))).status == "review"



