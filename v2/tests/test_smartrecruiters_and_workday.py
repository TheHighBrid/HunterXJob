import types

import pytest

from app.adapter_runtime import ADAPTER_CATALOG, REGISTRY, SmartRecruitersAdapter, WorkdayAdapter
from app.browser_filler import fill_application_form
from app.models import AdapterMaturity
from app.smartrecruiters_form import (
    SmartRecruitersJobRef,
    parse_smartrecruiters_form,
    parse_smartrecruiters_ref,
    smartrecruiters_ref_for_job,
)
from app.workday_form import (
    WorkdayJobRef,
    parse_workday_form,
    parse_workday_ref,
    workday_ref_for_job,
)


def test_smartrecruiters_ref_parsing():
    url = "https://jobs.smartrecruiters.com/AcmeCorp/743999999999999-senior-software-engineer"
    ref = parse_smartrecruiters_ref(url)
    assert ref is not None
    assert ref.company == "AcmeCorp"
    assert "743999999999999-senior-software-engineer" in ref.posting_id
    assert ref.apply_url == f"https://jobs.smartrecruiters.com/AcmeCorp/{ref.posting_id}/apply"
    assert "smartrecruiters:acmecorp" in ref.vault_scopes

    # Careers host
    url_careers = "https://careers.smartrecruiters.com/AcmeCorp/743999999999999"
    ref2 = parse_smartrecruiters_ref(url_careers)
    assert ref2 is not None
    assert ref2.company == "AcmeCorp"

    # From job object
    import types
    job = types.SimpleNamespace(url=url, source="smartrecruiters")
    assert smartrecruiters_ref_for_job(job) == ref


def test_workday_ref_parsing():
    url = "https://acme.wd3.myworkdayjobs.com/en-US/Acme_Careers/job/Ottawa-ON/Senior-Developer_R12345"
    ref = parse_workday_ref(url)
    assert ref is not None
    assert ref.tenant == "acme"
    assert ref.company == "Acme_Careers"
    assert ref.posting_id == "R12345"
    assert "workday:acme" in ref.vault_scopes

    job = types.SimpleNamespace(url=url, source="workday")
    assert workday_ref_for_job(job) == ref


def test_smartrecruiters_html_parsing():
    html = """
    <html>
      <body>
        <form id="sr-apply-form">
          <label for="firstName">First name</label>
          <input type="text" id="firstName" name="firstName" required />

          <label for="lastName">Last name</label>
          <input type="text" id="lastName" name="lastName" required />

          <label for="email">Email</label>
          <input type="email" id="email" name="email" required />

          <label for="phone">Phone</label>
          <input type="tel" id="phone" name="phoneNumber" />

          <label for="resume">Resume/CV</label>
          <input type="file" id="resume" name="file" required />

          <label for="msg">Message to hiring manager</label>
          <textarea id="msg" name="additionalInformation"></textarea>

          <label>
            <input type="checkbox" name="privacyPolicy" required />
            I agree to the privacy policy and consent to processing.
          </label>
        </form>
      </body>
    </html>
    """
    ref = SmartRecruitersJobRef("Acme", "12345")
    form = parse_smartrecruiters_form(html, ref)
    assert form.platform == "smartrecruiters"
    keys = {c.key for c in form.controls}
    assert "first_name" in keys
    assert "last_name" in keys
    assert "email" in keys
    assert "phone" in keys
    assert "resume" in keys
    assert "cover_letter" in keys
    assert "terms_consent" in keys


def test_workday_html_parsing():
    html = """
    <html>
      <body>
        <div data-automation-id="workday-app">
          <input type="text" data-automation-id="legalNameSection_firstName" name="legalNameSection_firstName" required />
          <input type="text" data-automation-id="legalNameSection_lastName" name="legalNameSection_lastName" required />
          <input type="email" data-automation-id="email" name="email" required />
          <input type="tel" data-automation-id="phone-number" name="phoneNumber" />
          <input type="file" data-automation-id="file-upload-input-ref" name="resumeUpload" required />
          <select data-automation-id="workAuth_authorized" name="authorized">
            <option value="Yes">Yes</option>
            <option value="No">No</option>
          </select>
          <input type="checkbox" data-automation-id="agreementCheckbox" name="terms" required />
        </div>
      </body>
    </html>
    """
    ref = WorkdayJobRef("acme", "acme", "job1")
    form = parse_workday_form(html, ref)
    assert form.platform == "workday"
    keys = {c.key for c in form.controls}
    assert "first_name" in keys
    assert "last_name" in keys
    assert "email" in keys
    assert "resume" in keys
    assert "authorized_to_work" in keys
    assert "terms_agreement" in keys


def test_adapter_registry_and_catalog():
    sr_cls = REGISTRY.get("smartrecruiters")
    assert sr_cls is SmartRecruitersAdapter
    wd_cls = REGISTRY.get("workday")
    assert wd_cls is WorkdayAdapter

    assert ADAPTER_CATALOG["smartrecruiters"].maturity == AdapterMaturity.human_reviewed_submit
    assert ADAPTER_CATALOG["workday"].maturity == AdapterMaturity.human_reviewed_submit


@pytest.mark.anyio
async def test_browser_filling_smartrecruiters_form(tmp_path):
    html = """
    <!DOCTYPE html>
    <html>
      <body>
        <form id="sr-form">
          <input type="text" id="firstName" name="firstName" value="" />
          <input type="text" id="lastName" name="lastName" value="" />
          <input type="email" id="email" name="email" value="" />
          <input type="file" id="resume" name="file" />
          <label for="consent"><input type="checkbox" id="consent" name="privacyPolicy" /> I agree to the privacy policy</label>
          <button type="submit" id="submit-btn">Submit Application</button>
        </form>
      </body>
    </html>
    """
    html_file = tmp_path / "sr_form.html"
    html_file.write_text(html, encoding="utf-8")
    resume_file = tmp_path / "resume.pdf"
    resume_file.write_bytes(b"%PDF-1.4 test resume content")

    answers = {
        "first_name": "Alex",
        "last_name": "Smith",
        "email": "alex.smith@example.com",
        "terms_consent": True,
    }
    files = {"resume": resume_file}

    result = await fill_application_form(
        url=f"file://{html_file}",
        answers=answers,
        files=files,
        labels={"terms_consent": "privacy policy"},
    )
    assert result.success is True
    assert len(result.field_reports) >= 3
    assert len(result.files_attached) == 1
    assert result.files_attached[0].key == "resume"


@pytest.mark.anyio
async def test_browser_filling_workday_form(tmp_path):
    html = """
    <!DOCTYPE html>
    <html>
      <body>
        <form id="wd-form">
          <input type="text" data-automation-id="legalNameSection_firstName" name="legalNameSection_firstName" value="" />
          <input type="text" data-automation-id="legalNameSection_lastName" name="legalNameSection_lastName" value="" />
          <input type="email" data-automation-id="email" name="email" value="" />
          <select data-automation-id="workAuth_authorized" name="authorized">
            <option value="Yes">Yes</option>
            <option value="No">No</option>
          </select>
          <input type="file" data-automation-id="file-upload-input-ref" name="resumeFile" />
          <input type="checkbox" data-automation-id="agreementCheckbox" name="terms" />
          <button type="submit" data-automation-id="bottom-navigation-next-button">Submit</button>
        </form>
      </body>
    </html>
    """
    html_file = tmp_path / "wd_form.html"
    html_file.write_text(html, encoding="utf-8")
    resume_file = tmp_path / "resume.pdf"
    resume_file.write_bytes(b"%PDF-1.4 test workday resume content")

    answers = {
        "first_name": "Jordan",
        "last_name": "Lee",
        "email": "jordan.lee@example.com",
        "workAuth_authorized": "Yes",
        "agreementCheckbox": True,
    }
    files = {"resume": resume_file}

    result = await fill_application_form(
        url=f"file://{html_file}",
        answers=answers,
        files=files,
    )
    assert result.success is True
    assert len(result.field_reports) >= 4
    assert len(result.files_attached) == 1
    assert result.files_attached[0].key == "resume"


@pytest.mark.anyio
async def test_workday_apply_manually_modal_advances_to_step1(tmp_path, monkeypatch):
    from conftest import load_ats_fixture

    from app import browser_filler

    chooser = tmp_path / "workday_apply_chooser.html"
    step1 = tmp_path / "workday_apply_step1.html"
    chooser.write_text(load_ats_fixture("workday_apply_chooser.html"), encoding="utf-8")
    step1.write_text(load_ats_fixture("workday_apply_step1.html"), encoding="utf-8")
    resume_file = tmp_path / "resume.pdf"
    resume_file.write_bytes(b"%PDF-1.4 workday resume")
    monkeypatch.setattr(browser_filler, "_is_workday_application_url", lambda _url: True)

    result = await fill_application_form(
        url=f"file://{chooser}",
        answers={
            "first_name": "Jordan",
            "last_name": "Lee",
            "email": "jordan.lee@example.com",
            "workAuth_authorized": "Yes",
        },
        files={"resume": resume_file},
    )
    assert result.success is True
    assert result.field_reports["first_name"].matched is True
    assert result.field_reports["last_name"].matched is True
    assert result.field_reports["email"].matched is True
    assert result.field_reports["resume"].matched is True
    assert len(result.files_attached) == 1


@pytest.mark.anyio
async def test_workday_apply_manually_modal_advances_to_signin_wall(tmp_path, monkeypatch):
    from conftest import load_ats_fixture

    from app import browser_filler

    chooser = tmp_path / "workday_apply_chooser_login.html"
    login = tmp_path / "workday_login.html"
    chooser.write_text(load_ats_fixture("workday_apply_chooser_login.html"), encoding="utf-8")
    login.write_text(load_ats_fixture("workday_login.html"), encoding="utf-8")
    monkeypatch.setattr(browser_filler, "_is_workday_application_url", lambda _url: True)

    result = await fill_application_form(
        url=f"file://{chooser}",
        answers={"first_name": "Jordan"},
    )
    assert result.success is False
    assert "portal_auth_blocked" in (result.error or "")
    assert "login_required" in (result.error or "")


@pytest.mark.anyio
async def test_workday_security_check_fails_closed_without_field_audits(tmp_path):
    from app.browser_filler import fill_application_form

    widget = tmp_path / "challenges.cloudflare.com-widget.html"
    widget.write_text("<html><body></body></html>", encoding="utf-8")
    security = tmp_path / "workday_security_check.html"
    security.write_text(
        """
        <html><body>
          <h1>Security Check</h1>
          <p>Verify you are human</p>
          <iframe title="widget" src="challenges.cloudflare.com-widget.html"></iframe>
        </body></html>
        """,
        encoding="utf-8",
    )

    result = await fill_application_form(
        url=f"file://{security}",
        answers={"first_name": "Jordan", "email": "jordan.lee@example.com"},
        required_fields=["first_name", "email"],
    )
    assert result.success is False
    assert "captcha_detected" in (result.error or "")
    assert result.fields_attempted == 0
    assert result.question_audits == []


@pytest.mark.anyio
async def test_workday_chooser_rendered_late_still_advances(tmp_path, monkeypatch):
    from conftest import load_ats_fixture

    from app import browser_filler

    chooser = tmp_path / "workday_late_chooser.html"
    step1 = tmp_path / "workday_apply_step1.html"
    step1.write_text(load_ats_fixture("workday_apply_step1.html"), encoding="utf-8")
    chooser.write_text(
        """
        <html><body>
          <div id="root"></div>
          <script>
            setTimeout(function () {
              var link = document.createElement('a');
              link.setAttribute('data-automation-id', 'applyManually');
              link.href = 'workday_apply_step1.html';
              link.textContent = 'Apply Manually';
              document.getElementById('root').appendChild(link);
            }, 350);
          </script>
        </body></html>
        """,
        encoding="utf-8",
    )
    resume_file = tmp_path / "resume.pdf"
    resume_file.write_bytes(b"%PDF-1.4 workday resume")
    monkeypatch.setattr(browser_filler, "_is_workday_application_url", lambda _url: True)

    result = await browser_filler.fill_application_form(
        url=f"file://{chooser}",
        answers={
            "first_name": "Jordan",
            "last_name": "Lee",
            "email": "jordan.lee@example.com",
            "workAuth_authorized": "Yes",
        },
        files={"resume": resume_file},
    )
    assert result.success is True
    assert result.field_reports["first_name"].matched is True
    assert result.field_reports["resume"].matched is True


@pytest.mark.anyio
async def test_workday_chooser_opening_new_tab_is_followed(tmp_path, monkeypatch):
    from conftest import load_ats_fixture

    from app import browser_filler

    chooser = tmp_path / "workday_popup_chooser.html"
    step1 = tmp_path / "workday_apply_step1.html"
    step1.write_text(load_ats_fixture("workday_apply_step1.html"), encoding="utf-8")
    chooser.write_text(
        """
        <html><body>
          <button type="button" data-automation-id="applyManually"
            onclick="window.open('workday_apply_step1.html', '_blank')">Apply Manually</button>
        </body></html>
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(browser_filler, "_is_workday_application_url", lambda _url: True)
    monkeypatch.setattr(browser_filler, "WORKDAY_CHOOSER_APPEAR_TIMEOUT_MS", 1500)
    monkeypatch.setattr(browser_filler, "WORKDAY_CHOOSER_SETTLE_TIMEOUT_MS", 1500)

    result = await browser_filler.fill_application_form(
        url=f"file://{chooser}",
        answers={
            "first_name": "Jordan",
            "last_name": "Lee",
            "email": "jordan.lee@example.com",
            "workAuth_authorized": "Yes",
        },
    )
    assert result.success is True
    assert result.field_reports["email"].matched is True


@pytest.mark.anyio
async def test_workday_chooser_that_never_advances_fails_closed(tmp_path, monkeypatch):
    from app import browser_filler

    chooser = tmp_path / "workday_stuck_chooser.html"
    chooser.write_text(
        """
        <html><body>
          <main data-automation-id="applyFlowPage">
            <h1>Start Your Application</h1>
            <button type="button" data-automation-id="applyManually">Apply Manually</button>
          </main>
        </body></html>
        """,
        encoding="utf-8",
    )
    monkeypatch.setattr(browser_filler, "_is_workday_application_url", lambda _url: True)
    monkeypatch.setattr(browser_filler, "WORKDAY_CHOOSER_APPEAR_TIMEOUT_MS", 600)
    monkeypatch.setattr(browser_filler, "WORKDAY_CHOOSER_SETTLE_TIMEOUT_MS", 600)

    result = await browser_filler.fill_application_form(
        url=f"file://{chooser}",
        answers={"first_name": "Jordan", "email": "jordan.lee@example.com"},
        required_fields=["first_name", "email"],
    )
    assert result.success is False
    assert "workday_apply_chooser_stuck" in (result.error or "")
    assert result.fields_attempted == 0
    assert result.question_audits == []


def test_smartrecruiters_and_workday_separate_screening_questions_from_terms_consent():
    from app.answer_vault import AnswerRecord, AnswerSource, AnswerVault
    from app.form_engine import plan_fill
    from app.smartrecruiters_form import parse_smartrecruiters_api_payload
    from app.workday_form import parse_workday_cxs_payload

    vault = AnswerVault([
        AnswerRecord("first_name", "Jordan", AnswerSource.USER),
        AnswerRecord("last_name", "Lee", AnswerSource.USER),
        AnswerRecord("email", "jordan@example.com", AnswerSource.USER),
        AnswerRecord("resume", "resume.pdf", AnswerSource.USER),
        AnswerRecord("terms_consent", "Yes", AnswerSource.USER),
    ])

    sr_ref = SmartRecruitersJobRef("Acme", "12345")
    sr_form = parse_smartrecruiters_api_payload(
        {
            "name": "Risk Analyst",
            "questions": [
                {"id": "q1", "label": "Have you ever been convicted of a criminal offense?", "type": "select", "required": True, "options": ["Yes", "No"]},
                {"id": "q2", "label": "Do you consent to a background check?", "type": "select", "required": True, "options": ["Yes", "No"]},
                {"id": "q3", "label": "Are you bound by any non-compete agreement?", "type": "select", "required": True, "options": ["Yes", "No"]},
                {"id": "q4", "label": "Are you legally authorized to work in Canada?", "type": "select", "required": True, "options": ["Yes", "No"]},
            ],
        },
        sr_ref,
    )
    sr_controls = {c.key: c for c in sr_form.controls}
    assert {"criminal_record", "background_check_consent", "non_compete", "work_authorization", "terms_consent"} <= set(sr_controls)
    assert sr_controls["criminal_record"].sensitive is True
    assert sr_controls["background_check_consent"].sensitive is True
    assert sr_controls["non_compete"].sensitive is True
    assert sr_controls["work_authorization"].sensitive is True

    sr_plan = {item.control.key: item for item in plan_fill(sr_form.controls, vault).items}
    assert sr_plan["terms_consent"].status == "fill"
    for k in ("criminal_record", "background_check_consent", "non_compete", "work_authorization"):
        assert sr_plan[k].status == "review"

    wd_ref = WorkdayJobRef("acme", "acme", "R1")
    wd_form = parse_workday_cxs_payload(
        {
            "title": "Fraud Analyst",
            "questionnaire": [
                {"id": "w1", "label": "Have you ever been convicted of a criminal offense?", "type": "select", "required": True, "options": ["Yes", "No"]},
                {"id": "w2", "label": "Do you consent to a background check?", "type": "select", "required": True, "options": ["Yes", "No"]},
                {"id": "w3", "label": "Are you bound by any non-compete restriction?", "type": "select", "required": True, "options": ["Yes", "No"]},
                {"id": "w4", "label": "Are you authorized to work in the United States?", "type": "select", "required": True, "options": ["Yes", "No"]},
            ],
        },
        wd_ref,
    )
    wd_controls = {c.key: c for c in wd_form.controls}
    assert {"criminal_record", "background_check_consent", "non_compete", "terms_agreement"} <= set(wd_controls)
    assert wd_controls["authorized_to_work"].sensitive is True and wd_controls["authorized_to_work"].legal is False
    assert wd_controls["require_sponsorship"].sensitive is True and wd_controls["require_sponsorship"].legal is False

    wd_plan = {item.control.key: item for item in plan_fill(wd_form.controls, vault).items}
    assert wd_plan["terms_agreement"].status == "fill"
    for k in ("criminal_record", "background_check_consent", "non_compete", "authorized_to_work", "require_sponsorship"):
        assert wd_plan[k].status == "review"


def test_smartrecruiters_and_workday_fail_closed_and_sanitize():
    import httpx

    from app.greenhouse_form import FormFetchError
    from app.smartrecruiters_form import (
        fetch_smartrecruiters_form,
        parse_smartrecruiters_api_payload,
    )
    from app.workday_form import (
        fetch_workday_form,
        parse_workday_cxs_payload,
    )

    sr_ref = SmartRecruitersJobRef("AcmeCorp", "12345")
    wd_ref = WorkdayJobRef("acme", "AcmeExt", "R99")

    # Non-dict payloads fail closed
    with pytest.raises(FormFetchError) as exc_sr:
        parse_smartrecruiters_api_payload(["bad"], sr_ref)  # type: ignore[arg-type]
    assert exc_sr.value.reason_code == "form_fetch_failed"

    with pytest.raises(FormFetchError) as exc_wd:
        parse_workday_cxs_payload(["bad"], wd_ref)  # type: ignore[arg-type]
    assert exc_wd.value.reason_code == "form_fetch_failed"

    # 403 -> API fallback returning invalid JSON fails closed
    def sr_bad_api(request: httpx.Request) -> httpx.Response:
        if request.url.host == "jobs.smartrecruiters.com":
            return httpx.Response(403, text="blocked")
        return httpx.Response(200, text="<html>not json</html>")

    with (
        httpx.Client(transport=httpx.MockTransport(sr_bad_api)) as client,
        pytest.raises(FormFetchError) as sr_json_exc,
    ):
        fetch_smartrecruiters_form(sr_ref, client=client)
    assert sr_json_exc.value.reason_code == "form_fetch_failed"
    assert "non-JSON" in sr_json_exc.value.detail

    # 200 application/json with list or malformed JSON fails closed (does not fall back to default controls)
    for bad_resp in (
        httpx.Response(200, headers={"content-type": "application/json"}, text="{broken"),
        httpx.Response(200, json=["unexpected"]),
    ):
        with (
            httpx.Client(transport=httpx.MockTransport(lambda req, r=bad_resp: r)) as client,
            pytest.raises(FormFetchError) as sr_err,
        ):
            fetch_smartrecruiters_form(sr_ref, client=client)
        assert sr_err.value.reason_code == "form_fetch_failed"

        with (
            httpx.Client(transport=httpx.MockTransport(lambda req, r=bad_resp: r)) as client,
            pytest.raises(FormFetchError) as wd_err,
        ):
            fetch_workday_form(wd_ref, client=client)
        assert wd_err.value.reason_code == "form_fetch_failed"

    # Unsafe externalUrl in Workday CXS payload is ignored in favor of ref.apply_url
    wd_form = parse_workday_cxs_payload(
        {"jobPostingInfo": {"title": "Analyst", "externalUrl": "http://127.0.0.1:8000/admin"}},
        wd_ref,
    )
    assert wd_form.url == wd_ref.apply_url

    # HTML parser marks sensitive controls, detects handoff, and tags prior employer
    sr_html = """
    <form>
      <div class="g-recaptcha"></div>
      <label for="auth">Are you legally authorized to work in Canada?</label>
      <select id="auth" name="auth" required><option value="Yes">Yes</option></select>
      <label for="prior">Have you worked for AcmeCorp before?</label>
      <input id="prior" name="prior_emp" type="text" />
    </form>
    """
    parsed_sr = parse_smartrecruiters_form(sr_html, sr_ref)
    assert parsed_sr.handoff == "captcha_detected"
    auth_ctrl = next(c for c in parsed_sr.controls if c.key == "work_authorization")
    assert auth_ctrl.sensitive is True
    assert auth_ctrl.accessible_label == "Are you legally authorized to work in Canada?"
    assert auth_ctrl.constraints == {"required": True}
    prior_ctrl = next(c for c in parsed_sr.controls if "prior_emp" in c.key or "worked_for" in c.key)
    assert prior_ctrl.employer == "acmecorp"

    wd_html = """
    <form>
      <input type="password" name="pw" /> Sign in to continue
      <input type="text" data-automation-id="workAuth_visa" name="visa" aria-label="Do you require sponsorship?" required />
    </form>
    """
    parsed_wd = parse_workday_form(wd_html, wd_ref)
    assert parsed_wd.handoff == "login_required"
    spon_ctrl = next(c for c in parsed_wd.controls if c.key == "require_sponsorship")
    assert spon_ctrl.sensitive is True
    assert spon_ctrl.constraints == {"required": True}


def test_workday_smartrecruiters_and_medium_ats_domain_pinning_and_bounds():
    import httpx

    from app.greenhouse_form import FormFetchError
    from app.medium_ats_forms import MediumATSJobRef, fetch_medium_ats_form
    from app.smartrecruiters_form import fetch_smartrecruiters_form
    from app.workday_form import fetch_workday_form, parse_workday_cxs_payload

    for bad_call in (
        lambda: WorkdayJobRef("acme", "site", ".."),
        lambda: WorkdayJobRef("a..b", "site", "R1"),
        lambda: SmartRecruitersJobRef("a..b", "123"),
        lambda: MediumATSJobRef("bamboohr", "acme", ".."),
    ):
        with pytest.raises(ValueError):
            bad_call()

    # Unmapped workday job with off-domain external URL must not preserve that URL in ref.apply_url
    evil_job = types.SimpleNamespace(
        source="workday",
        board="acme",
        external_id="R1",
        url="https://evil.example/steal",
    )
    evil_ref = workday_ref_for_job(evil_job)
    assert evil_ref is not None
    assert evil_ref.apply_url.startswith("https://acme.myworkdayjobs.com/")

    # CXS payload externalUrl off-domain is ignored
    wd_ref = WorkdayJobRef("acme", "AcmeExt", "R99")
    cxs_form = parse_workday_cxs_payload(
        {"jobPostingInfo": {"title": "Role", "externalUrl": "https://evil.example/phish"}},
        wd_ref,
    )
    assert cxs_form.url == wd_ref.apply_url

    # SmartRecruiters path parsing only strips trailing /apply
    sr_ref_mid = parse_smartrecruiters_ref("https://jobs.smartrecruiters.com/apply/12345")
    assert sr_ref_mid is not None and sr_ref_mid.company == "apply" and sr_ref_mid.posting_id == "12345"

    off_domain = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(302, headers={"Location": "https://evil.example/steal"})
        )
    )
    empty_redir = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(302)))
    sr_oversized_api = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(403)
            if req.url.host == "jobs.smartrecruiters.com"
            else httpx.Response(200, content=b"{" + b" " * 4_000_005 + b"}")
        )
    )
    with off_domain, empty_redir, sr_oversized_api:
        for fn, ref in (
            (fetch_workday_form, wd_ref),
            (fetch_smartrecruiters_form, SmartRecruitersJobRef("Acme", "12345")),
            (lambda r, client: fetch_medium_ats_form("bamboohr", r, client=client), MediumATSJobRef("bamboohr", "acme", "55")),
        ):
            with pytest.raises(FormFetchError, match="outside allowed domains"):
                fn(ref, client=off_domain)
            with pytest.raises(FormFetchError, match="redirect"):
                fn(ref, client=empty_redir)
        with pytest.raises(FormFetchError, match="large"):
            fetch_smartrecruiters_form(SmartRecruitersJobRef("Acme", "12345"), client=sr_oversized_api)


def test_workday_wizard_state_persistence_and_symlink_safety(tmp_path):
    import os
    import stat

    from app.workday_form import WizardStepSnapshot, WorkdayWizardState

    state = WorkdayWizardState(
        url_origin="https://acme.wd3.myworkdayjobs.com",
        job_id="R26001",
        platform="workday",
        steps=[
            WizardStepSnapshot(
                step_index=1,
                step_label="My Information",
                progress_automation_id="progressBarActiveStep",
                dom_signature="sig-step-1",
                field_automation_ids=["legalNameSection_firstName", "email"],
                matched_keys=["first_name", "email"],
                url_path="/en-US/External/job/R26001/apply",
                timestamp_utc="2026-12-23T07:30:00+00:00",
            )
        ],
        completed=True,
    )
    assert state.has_signature("sig-step-1") is True
    assert state.has_signature("sig-step-2") is False

    out_path = tmp_path / "wizard_state.json"
    saved = state.save_json(out_path)
    assert saved == out_path
    assert stat.S_IMODE(os.stat(out_path).st_mode) == 0o600

    loaded = WorkdayWizardState.load_json(out_path)
    assert loaded.job_id == "R26001"
    assert loaded.completed is True
    assert loaded.steps[0].field_automation_ids == ["legalNameSection_firstName", "email"]
    assert "values" not in loaded.to_dict()["steps"][0]

    link_path = tmp_path / "wizard_link.json"
    link_path.symlink_to(out_path)
    with pytest.raises(ValueError, match="symlink"):
        state.save_json(link_path)
    with pytest.raises(ValueError, match="symlink"):
        WorkdayWizardState.load_json(link_path)


@pytest.mark.anyio
async def test_workday_multistep_wizard_persists_state_and_blocks_loops(tmp_path):
    from app.browser_filler import fill_application_form
    from app.workday_form import WorkdayWizardState

    html_file = tmp_path / "wd_multistep.html"
    html_file.write_text(
        """
        <html><body>
          <div data-automation-id="progressBarActiveStep">My Information</div>
          <form id="step1">
            <label for="fn">First Name</label>
            <input id="fn" data-automation-id="legalNameSection_firstName" name="first_name" type="text" required />
            <button type="button" data-automation-id="bottom-navigation-next-button"
              onclick="document.getElementById('step1').style.display='none';document.getElementById('step2').style.display='block';document.querySelector('[data-automation-id=progressBarActiveStep]').innerText='My Experience';">
              Save and Continue
            </button>
          </form>
          <form id="step2" style="display:none">
            <label for="ln">Last Name</label>
            <input id="ln" data-automation-id="legalNameSection_lastName" name="last_name" type="text" required />
          </form>
        </body></html>
        """,
        encoding="utf-8",
    )
    state_path = tmp_path / "wd_state.json"
    result = await fill_application_form(
        url=html_file.as_uri(),
        answers={"first_name": "Avery", "last_name": "Rivera"},
        required_fields={"first_name", "last_name"},
        allow_multistep_advance=True,
        max_wizard_steps=4,
        job_id="R-WIZ-1",
        platform="workday",
        headless=True,
        headed_pause_ms=0,
        wizard_state_path=state_path,
    )
    assert result.success is True, result.error
    assert result.wizard_steps_completed == 2
    assert len(result.wizard_step_states) == 2
    assert result.wizard_step_states[0]["step_label"] == "My Information"
    assert "legalNameSection_firstName" in result.wizard_step_states[0]["field_automation_ids"]
    assert result.wizard_step_states[1]["step_label"] == "My Experience"
    assert "legalNameSection_lastName" in result.wizard_step_states[1]["field_automation_ids"]

    persisted = WorkdayWizardState.load_json(state_path)
    assert persisted.completed is True
    assert persisted.job_id == "R-WIZ-1"
    assert len(persisted.steps) == 2
    # Ensure zero applicant field values leaked into persisted wizard state JSON
    raw_json = state_path.read_text(encoding="utf-8")
    assert "Avery" not in raw_json
    assert "Rivera" not in raw_json


@pytest.mark.anyio
async def test_workday_spa_delayed_step1_render_waits_before_fill(tmp_path):
    """After Apply Manually, Workday SPA may render Step 1 asynchronously after networkidle."""
    from app.browser_filler import _wait_for_workday_form_or_auth_ready
    from playwright.async_api import async_playwright

    html_file = tmp_path / "wd_delayed_spa.html"
    html_file.write_text(
        """
        <html><body>
          <div id="root">Loading application...</div>
          <script>
            setTimeout(() => {
              document.getElementById('root').innerHTML = `
                <form>
                  <input type="text" data-automation-id="legalNameSection_firstName" name="first_name" />
                  <input type="file" data-automation-id="file-upload-input-ref" name="resume" style="display:none" />
                </form>
              `;
            }, 450);
          </script>
        </body></html>
        """,
        encoding="utf-8",
    )
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(html_file.as_uri(), wait_until="domcontentloaded")
            ready = await _wait_for_workday_form_or_auth_ready(page, timeout_ms=3000)
            assert ready is True
            assert await page.locator('input[data-automation-id="legalNameSection_firstName"]').count() == 1
        finally:
            await browser.close()


@pytest.mark.anyio
async def test_workday_beecatcher_honeypot_is_skipped_and_ignored_by_readiness(tmp_path):
    """A visible Workday beecatcher honeypot must never be filled or satisfy form readiness."""
    from app.browser_filler import (
        _detect_verification_challenge,
        _fill_input_by_heuristics,
        _wait_for_workday_form_or_auth_ready,
    )
    from playwright.async_api import async_playwright

    html_file = tmp_path / "wd_honeypot.html"
    html_file.write_text(
        """
        <html><body>
          <h1>Verify you are human</h1>
          <input type="text" name="website" data-automation-id="beecatcher" value="" />
        </body></html>
        """,
        encoding="utf-8",
    )
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto(html_file.as_uri(), wait_until="domcontentloaded")

            assert await _wait_for_workday_form_or_auth_ready(page, timeout_ms=400) is False
            challenge = await _detect_verification_challenge(page)
            assert challenge is not None

            report = await _fill_input_by_heuristics(page, "website", "https://example.com")
            assert report.control_type == "honeypot"
            assert report.matched is False
            assert report.error == "honeypot_field_skipped"
            assert await page.locator('input[data-automation-id="beecatcher"]').input_value() == ""
        finally:
            await browser.close()


def test_autonomous_loop_passes_wizard_state_path_for_workday():
    """Confirm autonomous_loop.py wires wizard_state_path for Workday with symlink protection."""
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "app" / "autonomous_loop.py"
    text = source.read_text(encoding="utf-8")
    assert 'wizard_state_path = job_dir / "workday_wizard_state.json"' in text
    assert "wizard_state_path.is_symlink()" in text
    assert 'fill_kwargs["wizard_state_path"] = wizard_state_path' in text
