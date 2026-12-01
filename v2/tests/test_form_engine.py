from conftest import load_sample_form

from app.adapter_runtime import detect_platform, plan_for_html
from app.answer_vault import AnswerRecord, AnswerSource, AnswerVault
from app.form_engine import (
    ControlType,
    detect_handoff,
    parse_controls,
    plan_fill,
    verify_filled,
)
from app.models import AdapterMaturity

GREENHOUSE_FIXTURE = load_sample_form()


def test_parse_greenhouse_fixture_controls():
    controls = parse_controls(GREENHOUSE_FIXTURE)
    keys = {control.key for control in controls}
    assert {"first_name", "last_name", "email", "work_authorization", "resume"} <= keys
    work = next(control for control in controls if control.key == "work_authorization")
    assert work.control_type is ControlType.SELECT
    assert work.sensitive is True
    assert work.required is True


def test_plan_stops_on_missing_sensitive_answer():
    controls = parse_controls(GREENHOUSE_FIXTURE)
    vault = AnswerVault([
        AnswerRecord("first_name", "Mo", AnswerSource.USER),
        AnswerRecord("last_name", "Alem", AnswerSource.USER),
        AnswerRecord("email", "mo@example.test", AnswerSource.USER),
        AnswerRecord("resume", "~/hunterx/resume.pdf", AnswerSource.USER),
    ])
    plan = plan_fill(controls, vault)
    assert plan.ready is False
    assert "sensitive_answer_missing" in plan.blockers


def test_plan_fills_when_policy_answers_exist():
    controls = parse_controls(GREENHOUSE_FIXTURE)
    vault = AnswerVault([
        AnswerRecord("first_name", "Mo", AnswerSource.USER),
        AnswerRecord("last_name", "Alem", AnswerSource.USER),
        AnswerRecord("email", "mo@example.test", AnswerSource.USER),
        AnswerRecord("phone", "555-0100", AnswerSource.USER),
        AnswerRecord("resume", "~/hunterx/resume.pdf", AnswerSource.USER),
        AnswerRecord("cover_letter", "Hello", AnswerSource.USER),
        AnswerRecord("work_authorization", "Authorized to work in Canada", AnswerSource.POLICY),
    ])
    plan = plan_fill(controls, vault)
    assert plan.ready is True
    filled = {item.control.key: item.value for item in plan.items if item.status == "fill"}
    assert filled["work_authorization"] == "Authorized to work in Canada"


def test_verify_filled_and_captcha_handoff():
    from app.form_engine import FormControl

    control = FormControl(key="email", label="Email", control_type=ControlType.EMAIL)
    assert verify_filled(control, "a@b.c", "a@b.c")
    assert not verify_filled(control, "a@b.c", "nope")
    assert detect_handoff("Please complete the captcha to continue") == "captcha_detected"
    assert detect_platform("https://boards.greenhouse.io/acme/jobs/123") == "greenhouse"
    assert detect_platform("https://jobs.lever.co/acme/abc") == "lever"


def test_plan_for_html_ready_path():
    vault = AnswerVault([
        AnswerRecord("first_name", "Mo", AnswerSource.USER),
        AnswerRecord("last_name", "Alem", AnswerSource.USER),
        AnswerRecord("email", "mo@example.test", AnswerSource.USER),
        AnswerRecord("phone", "555-0100", AnswerSource.USER),
        AnswerRecord("resume", "~/hunterx/resume.pdf", AnswerSource.USER),
        AnswerRecord("cover_letter", "Hello", AnswerSource.USER),
        AnswerRecord("work_authorization", "Authorized to work in Canada", AnswerSource.POLICY),
    ])
    handoff, plan = plan_for_html(GREENHOUSE_FIXTURE, vault)
    assert handoff is None
    assert plan.ready is True
    assert AdapterMaturity.certified_autonomous.value == "certified_autonomous"


def test_sensitive_legal_questions_never_fallback_to_terms_consent_or_auto_affirm():
    from app.form_engine import FormControl

    vault = AnswerVault([
        AnswerRecord("terms_consent", "Yes", AnswerSource.USER),
        AnswerRecord("agreement_consent", "Yes", AnswerSource.USER),
        AnswerRecord("general_consent", "Yes", AnswerSource.USER),
    ])
    controls = [
        FormControl(
            key="criminal_conviction",
            label="Have you ever been convicted of a criminal offense?",
            control_type=ControlType.SELECT,
            required=True,
            options=["Yes", "No"],
            legal=True,
        ),
        FormControl(
            key="criminal_single_yes",
            label="I confirm I have been convicted of a criminal offense.",
            control_type=ControlType.RADIO,
            required=True,
            options=["Yes"],
            legal=True,
        ),
        FormControl(
            key="non_compete_q",
            label="Are you bound by a non-compete or post-employment restriction?",
            control_type=ControlType.SELECT,
            required=True,
            options=["Yes", "No"],
            legal=True,
        ),
        FormControl(
            key="bg_consent",
            label="Do you consent to a background check?",
            control_type=ControlType.RADIO,
            required=True,
            options=["I consent"],
            legal=True,
        ),
        FormControl(
            key="export_ctl",
            label="Are you subject to export control or ITAR restrictions?",
            control_type=ControlType.SELECT,
            required=True,
            options=["Yes", "No"],
            legal=True,
        ),
        FormControl(
            key="credit_chk",
            label="Do you consent to a credit check?",
            control_type=ControlType.RADIO,
            required=True,
            options=["I agree"],
            legal=True,
        ),
        FormControl(
            key="privacy_terms",
            label="I agree to the terms and privacy policy",
            control_type=ControlType.RADIO,
            required=True,
            options=["I agree"],
            legal=True,
            sensitive=False,
        ),
    ]
    plan = plan_fill(controls, vault)
    by_key = {item.control.key: item for item in plan.items}
    for key in ("criminal_conviction", "criminal_single_yes", "non_compete_q", "bg_consent", "export_ctl", "credit_chk"):
        assert by_key[key].status == "review", f"{key} should stay in review, got {by_key[key]}"
    assert by_key["privacy_terms"].status == "fill"
    assert by_key["privacy_terms"].value == "I agree"
    assert "sensitive_answer_missing" in plan.blockers


def test_parse_controls_marks_criminal_background_noncompete_as_sensitive():
    html = """
    <form>
      <label for="crim">Have you ever been convicted of a criminal offense?</label>
      <select id="crim" name="crim" required><option value="Yes">Yes</option><option value="No">No</option></select>
      <label for="bg">Do you consent to a background check?</label>
      <input id="bg" name="bg" type="checkbox" required />
      <label for="nc">Are you subject to a non-compete restriction?</label>
      <input id="nc" name="nc" type="checkbox" required />
      <label for="priv">I agree to the privacy policy and terms</label>
      <input id="priv" name="priv" type="checkbox" required />
    </form>
    """
    controls = {c.key: c for c in parse_controls(html)}
    assert controls["crim"].sensitive is True
    assert controls["bg"].sensitive is True
    assert controls["nc"].sensitive is True
    assert controls["priv"].sensitive is False and controls["priv"].legal is True
