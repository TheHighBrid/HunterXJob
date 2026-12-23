"""Track A WP-A2: fixture-backed Indeed, LinkedIn, Glassdoor, and universal portal extractors."""

from __future__ import annotations

import types

import httpx
import pytest
from conftest import load_ats_fixture

from app.adapter_runtime import ADAPTER_CATALOG, REGISTRY, detect_platform
from app.config import Settings
from app.glassdoor_form import (
    GlassdoorJobRef,
    extract_glassdoor_postings,
    fetch_glassdoor_form,
    glassdoor_ref_for_job,
    parse_glassdoor_form,
    parse_glassdoor_ref,
)
from app.greenhouse_form import FormFetchError
from app.indeed_form import (
    IndeedJobRef,
    extract_indeed_postings,
    fetch_indeed_form,
    indeed_ref_for_job,
    parse_indeed_form,
    parse_indeed_ref,
)
from app.linkedin_form import (
    LinkedInJobRef,
    extract_linkedin_postings,
    fetch_linkedin_form,
    linkedin_ref_for_job,
    parse_linkedin_form,
    parse_linkedin_ref,
)
from app.models import AdapterMaturity
from app.real_forms import SUPPORTED_PLATFORMS, LiveFormProvider
from app.universal_portal_extractor import (
    AgoraJobRef,
    agora_ref_for_job,
    extract_jsonld_job_postings,
    extract_opengraph,
    extract_portal_controls,
    extract_portal_form,
    extract_portal_postings,
    fetch_agora_form,
    fetch_generic_form,
    generic_ref_for_job,
    parse_agora_form,
    parse_agora_ref,
    parse_generic_form,
)

# ------------------------------------------------------------------ detection & registration


def test_board_platform_detection_and_spoof_guards():
    assert detect_platform("https://ca.indeed.com/viewjob?jk=a1b2c3d4e5f6a7b8") == "indeed"
    assert detect_platform("https://www.indeed.com/jobs?q=fraud") == "indeed"
    assert detect_platform("https://www.linkedin.com/jobs/view/3976001234/") == "linkedin"
    assert detect_platform("https://ca.linkedin.com/jobs/view/3976001234/") == "linkedin"
    assert detect_platform("https://www.glassdoor.ca/partner/jobListing.htm?jobListingId=1001234") == "glassdoor"
    assert detect_platform("https://www.glassdoor.com/job-listing/fraud-analyst-JV_IC1_KO,0,1001234.htm") == "glassdoor"
    assert detect_platform("https://jobs.agora.com/jobs/AG-9001") == "agora"

    assert detect_platform("https://indeed.com.evil.example/viewjob?jk=1") == "generic"
    assert detect_platform("https://evil-linkedin.com/jobs/view/3976001234/") == "generic"
    assert detect_platform("https://glassdoor.ca.evil.example/job-listing/x") == "generic"
    assert detect_platform("https://agora.com.evil.example/jobs/AG-1") == "generic"


def test_board_adapters_registered_with_safe_maturity():
    for name in ("indeed", "linkedin", "glassdoor", "agora", "generic"):
        assert name in ADAPTER_CATALOG
        assert name in REGISTRY.names()
        assert name in SUPPORTED_PLATFORMS
        maturity = ADAPTER_CATALOG[name].maturity
        assert maturity in {AdapterMaturity.dry_run, AdapterMaturity.detect_only}
        assert REGISTRY.get(name).maturity != AdapterMaturity.certified_autonomous


# ------------------------------------------------------------------ ref parsers


def test_ref_parsers_and_domain_guards():
    indeed = parse_indeed_ref("https://ca.indeed.com/viewjob?jk=a1b2c3d4e5f6a7b8")
    assert indeed == IndeedJobRef("a1b2c3d4e5f6a7b8", country="ca")
    assert indeed.apply_url == "https://ca.indeed.com/viewjob?jk=a1b2c3d4e5f6a7b8"
    assert "indeed:a1b2c3d4e5f6a7b8" in indeed.vault_scopes
    assert parse_indeed_ref("http://ca.indeed.com/viewjob?jk=a1b2c3d4e5f6a7b8") is None
    assert parse_indeed_ref("https://ca.indeed.com.evil.example/viewjob?jk=a1b2c3d4e5f6a7b8") is None
    with pytest.raises(ValueError):
        IndeedJobRef("../bad")

    linkedin = parse_linkedin_ref("https://www.linkedin.com/jobs/view/3976001234/?refId=abc")
    assert linkedin == LinkedInJobRef("3976001234")
    assert linkedin.page_url == "https://www.linkedin.com/jobs/view/3976001234/"
    assert parse_linkedin_ref("https://www.linkedin.com/jobs/search/?currentJobId=3976001234") == LinkedInJobRef("3976001234")
    assert parse_linkedin_ref("http://www.linkedin.com/jobs/view/3976001234/") is None
    assert parse_linkedin_ref("https://www.linkedin.com.evil.example/jobs/view/3976001234/") is None
    with pytest.raises(ValueError):
        LinkedInJobRef("abc/def")

    glassdoor = parse_glassdoor_ref("https://www.glassdoor.ca/partner/jobListing.htm?jobListingId=1001234")
    assert glassdoor == GlassdoorJobRef("1001234")
    path_ref = parse_glassdoor_ref(
        "https://www.glassdoor.ca/job-listing/fraud-analyst-acme-JV_IC123456_KO,0,1001234.htm"
    )
    assert path_ref == GlassdoorJobRef("1001234")
    assert parse_glassdoor_ref("http://www.glassdoor.ca/partner/jobListing.htm?jobListingId=1001234") is None
    assert parse_glassdoor_ref("https://www.glassdoor.ca.evil.example/job-listing/x") is None
    with pytest.raises(ValueError):
        GlassdoorJobRef("12345; DROP")

    agora = parse_agora_ref("https://jobs.agora.com/jobs/AG-9001")
    assert agora == AgoraJobRef("AG-9001", "https://jobs.agora.com/jobs/AG-9001")
    assert parse_agora_ref("https://jobs.agora.com.evil.example/jobs/AG-9001") is None
    assert parse_agora_ref("http://jobs.agora.com/jobs/AG-9001") is None

    job = types.SimpleNamespace(source="indeed", board="", external_id="a1b2c3d4e5f6a7b8", url="http://127.0.0.1/x")
    ref = indeed_ref_for_job(job)
    assert ref is not None and ref.job_key == "a1b2c3d4e5f6a7b8"
    assert indeed_ref_for_job(types.SimpleNamespace(source="indeed", board="", external_id="../bad", url="")) is None

    li_job = types.SimpleNamespace(source="linkedin", board="", external_id="3976001234", url="")
    assert linkedin_ref_for_job(li_job) == LinkedInJobRef("3976001234")
    gd_job = types.SimpleNamespace(source="glassdoor", board="", external_id="1001234", url="")
    assert glassdoor_ref_for_job(gd_job) == GlassdoorJobRef("1001234")
    ag_job = types.SimpleNamespace(source="agora", board="acme", external_id="AG-9001", url="")
    assert agora_ref_for_job(ag_job) is not None


# ------------------------------------------------------------------ Indeed


def test_indeed_postings_extraction_skips_unsafe_urls():
    html = load_ats_fixture("indeed_search.html")
    postings = extract_indeed_postings(html, base_url="https://ca.indeed.com")
    assert len(postings) == 3
    first = postings[0]
    assert first.external_id == "a1b2c3d4e5f6a7b8"
    assert first.title == "Senior Fraud Analyst"
    assert first.company == "Northern Bank"
    assert first.location == "Ottawa, ON"
    assert first.url == "https://ca.indeed.com/viewjob?jk=a1b2c3d4e5f6a7b8"
    assert first.remote is False
    assert "AML" in first.description
    assert postings[1].remote is True
    assert postings[2].url.startswith("https://ca.indeed.com/viewjob?jk=")


def test_indeed_smartapply_form_controls():
    html = load_ats_fixture("indeed_job.html")
    ref = parse_indeed_ref("https://ca.indeed.com/viewjob?jk=a1b2c3d4e5f6a7b8")
    assert ref is not None
    form = parse_indeed_form(html, ref, title="Senior Fraud Analyst")
    assert form.platform == "indeed"
    assert form.handoff is None
    assert form.metadata["apply_mode"] == "smart_apply"
    controls = {c.key: c for c in form.controls}
    assert {"full_name", "email", "phone", "resume", "work_authorized", "desired_salary", "why_interested", "preferred_location"} <= set(controls)
    assert controls["email"].control_type.value == "email"
    assert controls["email"].required is True
    assert controls["email"].accessible_label == "Email address"
    assert controls["resume"].control_type.value == "file"
    assert controls["resume"].constraints.get("accept") == ".pdf,.doc,.docx"
    assert controls["work_authorized"].options == ["Yes", "No"]
    assert controls["preferred_location"].options == ["Ottawa, ON", "Toronto, ON", "Remote"]
    assert controls["preferred_location"].required is True
    assert controls["why_interested"].constraints.get("max_length") == 1500
    assert controls["phone"].constraints.get("pattern") == "[0-9 +()-]{7,20}"
    assert controls["desired_salary"].constraints.get("min") == 0
    assert controls["desired_salary"].constraints.get("max") == 400000
    assert controls["full_name"].constraints.get("max_length") == 120


def test_indeed_external_ats_redirect_is_structured_not_inlined():
    ref = parse_indeed_ref("https://ca.indeed.com/viewjob?jk=a1b2c3d4e5f6a7b8")
    assert ref is not None
    form = parse_indeed_form(load_ats_fixture("indeed_external_job.html"), ref)
    assert form.handoff == "external_ats_redirect"
    assert form.controls == []
    assert form.metadata["external_ats_url"] == "https://boards.greenhouse.io/acmefintech/jobs/123456"
    assert form.metadata["external_ats_platform"] == "greenhouse"

    unsafe_html = (
        '<html><body><a id="apply-button" data-indeed-apply-external="true" '
        'href="javascript:alert(1)">Apply on company site</a></body></html>'
    )
    unsafe_form = parse_indeed_form(unsafe_html, ref)
    assert unsafe_form.handoff == "external_ats_redirect"
    assert unsafe_form.metadata.get("external_ats_url") in ("", None)
    assert "javascript:" not in str(unsafe_form.metadata)


# ------------------------------------------------------------------ LinkedIn


def test_linkedin_postings_extraction():
    html = load_ats_fixture("linkedin_jobs.html")
    postings = extract_linkedin_postings(html)
    assert len(postings) == 2
    first = postings[0]
    assert first.external_id == "3976001234"
    assert first.title == "Senior Fraud Analyst"
    assert first.company == "Northern Bank"
    assert first.location == "Ottawa, Ontario, Canada"
    assert first.url == "https://www.linkedin.com/jobs/view/3976001234/"
    assert postings[1].remote is True


def test_linkedin_easy_apply_modal_multistep_controls():
    html = load_ats_fixture("linkedin_easy_apply.html")
    ref = LinkedInJobRef("3976001234")
    form = parse_linkedin_form(html, ref, title="Senior Fraud Analyst")
    assert form.platform == "linkedin"
    assert form.handoff is None
    assert form.metadata["apply_mode"] == "easy_apply"
    assert form.metadata["step_count"] == 2
    assert form.metadata["multi_step"] is True
    controls = {c.key: c for c in form.controls}
    assert {"email", "phone", "resume", "work_authorized", "additional_information"} <= set(controls)
    assert controls["email"].required is True
    assert controls["phone"].constraints.get("step") == 1
    assert controls["resume"].constraints.get("accept") == ".pdf,.docx"
    assert controls["work_authorized"].control_type.value == "select"
    assert controls["work_authorized"].options == ["Select an option", "Yes", "No"]
    assert controls["work_authorized"].constraints.get("step") == 2
    assert controls["additional_information"].constraints.get("max_length") == 3000


def test_linkedin_external_apply_and_fail_closed_walls():
    ref = LinkedInJobRef("3976001234")
    external = parse_linkedin_form(load_ats_fixture("linkedin_external_apply.html"), ref)
    assert external.handoff == "external_ats_redirect"
    assert external.controls == []
    assert external.metadata["external_ats_url"] == "https://boards.greenhouse.io/northwind/jobs/998877"

    authwall = parse_linkedin_form(load_ats_fixture("linkedin_authwall.html"), ref)
    assert authwall.handoff == "login_required"
    assert authwall.controls == []
    assert authwall.warnings

    antibot = parse_linkedin_form(load_ats_fixture("linkedin_antibot.html"), ref)
    assert antibot.handoff == "captcha_detected"
    assert antibot.controls == []


# ------------------------------------------------------------------ Glassdoor


def test_glassdoor_postings_form_and_external_redirect():
    postings = extract_glassdoor_postings(
        load_ats_fixture("glassdoor_jobs.html"),
        base_url="https://www.glassdoor.ca",
    )
    assert len(postings) == 2
    assert postings[0].external_id == "1001234"
    assert postings[0].title == "Fraud Analyst"
    assert postings[0].company == "Acme Bank"
    assert postings[0].location == "Ottawa, ON"
    assert postings[0].url == "https://www.glassdoor.ca/partner/jobListing.htm?jobListingId=1001234"
    assert postings[1].remote is True

    ref = GlassdoorJobRef("1001234")
    form = parse_glassdoor_form(load_ats_fixture("glassdoor_apply.html"), ref, title="Fraud Analyst")
    assert form.platform == "glassdoor"
    assert form.handoff is None
    assert form.metadata["apply_mode"] == "glassdoor_apply"
    controls = {c.key: c for c in form.controls}
    assert {"full_name", "email", "phone", "resume", "cover_letter", "work_authorized"} <= set(controls)
    assert controls["resume"].required is True
    assert controls["cover_letter"].control_type.value == "textarea"
    assert controls["work_authorized"].options == ["Select", "Yes", "No"]

    external = parse_glassdoor_form(load_ats_fixture("glassdoor_external.html"), ref)
    assert external.handoff == "external_ats_redirect"
    assert external.controls == []
    assert external.metadata["external_ats_url"] == "https://acme.wd3.myworkdayjobs.com/Acme/job/12345"
    assert external.metadata["external_ats_platform"] == "workday"


# ------------------------------------------------------------------ universal portal extractor


def test_universal_jsonld_opengraph_and_semantic_controls():
    html = load_ats_fixture("jsonld_portal.html")
    postings = extract_jsonld_job_postings(html)
    assert len(postings) == 1
    posting = postings[0]
    assert posting["title"] == "Senior Fraud Analyst"
    assert posting["company"] == "Northern Credit Union"
    assert posting["location"] == "Ottawa, ON, CA"
    assert posting["description"] == "Investigate fraud alerts and support AML controls."
    assert posting["identifier"] == "NCU-2026-014"
    assert posting["remote"] is False

    og = extract_opengraph(html)
    assert og["title"] == "Senior Fraud Analyst"
    assert og["description"] == "Protect members from fraud across Canada."
    assert og["site_name"] == "Northern Credit Union"
    assert og["url"] == "https://jobs.northerncu.example/careers/senior-fraud-analyst"
    assert og["locale"] == "en_CA"

    normalized = extract_portal_postings(
        html,
        base_url="https://jobs.northerncu.example/careers/senior-fraud-analyst",
        source="generic",
        default_company="",
    )
    assert len(normalized) == 1
    assert normalized[0].external_id == "NCU-2026-014"
    assert normalized[0].title == "Senior Fraud Analyst"
    assert normalized[0].company == "Northern Credit Union"
    assert normalized[0].url == "https://jobs.northerncu.example/careers/senior-fraud-analyst"

    controls = {c.key: c for c in extract_portal_controls(html)}
    assert controls["full_name"].accessible_label == "Full name"
    assert controls["full_name"].required is True
    assert controls["full_name"].locale == "en"
    assert controls["full_name"].constraints.get("max_length") == 100
    assert controls["email"].control_type.value == "email"
    assert controls["email"].constraints.get("required") is True
    assert controls["phone"].constraints.get("pattern") == "[0-9 +()-]{7,20}"
    assert controls["resume"].constraints.get("accept") == ".pdf,.docx"
    assert controls["province"].options == ["Choose", "Ontario", "Quebec"]
    assert controls["work_authorized"].control_type.value == "radio"
    assert controls["work_authorized"].options == ["Yes", "No"]
    assert controls["work_authorized"].required is True


def test_universal_french_locale_and_label_detection():
    html = load_ats_fixture("french_portal_form.html")
    controls = {c.key: c for c in extract_portal_controls(html)}
    assert controls["first_name"].accessible_label == "Prénom"
    assert controls["first_name"].locale == "fr"
    assert controls["first_name"].constraints.get("max_length") == 80
    assert controls["last_name"].accessible_label == "Nom de famille"
    assert controls["email"].accessible_label == "Courriel"
    assert controls["phone"].accessible_label == "Téléphone"
    assert controls["resume"].accessible_label == "Curriculum vitae"
    assert controls["resume"].control_type.value == "file"
    assert controls["cover_letter"].accessible_label == "Lettre de présentation"
    assert controls["province"].options == ["Choisir", "Ontario", "Québec"]

    og = extract_opengraph(html)
    assert og["locale"] == "fr_CA"
    assert og["site_name"] == "Banque du Nord"
    postings = extract_portal_postings(html, base_url="https://emplois.banquedunord.example/analyste-fraude", source="generic")
    assert postings[0].title == "Analyste principal en fraude"
    assert postings[0].company == "Banque du Nord"


def test_universal_extract_portal_form_and_agora():
    html = load_ats_fixture("jsonld_portal.html")
    form = extract_portal_form(
        html,
        url="https://jobs.northerncu.example/careers/senior-fraud-analyst",
        platform="generic",
        title="Senior Fraud Analyst",
    )
    assert form.platform == "generic"
    assert form.title == "Senior Fraud Analyst"
    assert form.handoff is None
    assert {c.key for c in form.controls} >= {"full_name", "email", "resume", "province", "work_authorized"}

    agora_html = load_ats_fixture("agora_job.html")
    ref = parse_agora_ref("https://jobs.agora.com/jobs/AG-9001")
    assert ref is not None
    agora_form = parse_agora_form(agora_html, ref, title="KYC Analyst")
    assert agora_form.platform == "agora"
    assert {c.key for c in agora_form.controls} >= {"full_name", "email", "phone", "resume"}
    assert agora_form.metadata.get("company") == "Agora Financial"

    agora_postings = extract_portal_postings(
        agora_html,
        base_url="https://jobs.agora.com/jobs/AG-9001",
        source="agora",
    )
    assert agora_postings[0].title == "KYC Analyst"
    assert agora_postings[0].company == "Agora Financial"
    assert agora_postings[0].location == "Montreal, QC, CA"


# ------------------------------------------------------------------ LiveFormProvider + fetch wiring


def _job(platform: str, url: str, **extra):
    defaults = {
        "platform": platform,
        "source": platform,
        "url": url,
        "title": "Senior Fraud Analyst",
        "company": "Northern Bank",
        "location": "Ottawa, ON",
        "external_id": "",
        "board": "",
    }
    defaults.update(extra)
    return types.SimpleNamespace(**defaults)


def test_live_form_provider_fetches_all_new_boards_without_network():
    fixtures = {
        "ca.indeed.com": "indeed_job.html",
        "www.linkedin.com": "linkedin_easy_apply.html",
        "www.glassdoor.ca": "glassdoor_apply.html",
        "jobs.agora.com": "agora_job.html",
        "jobs.northerncu.example": "jsonld_portal.html",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host not in fixtures:
            return httpx.Response(404, text="not found")
        html = load_ats_fixture(fixtures[host])
        return httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(_env_file=None)
    provider = LiveFormProvider(settings, client=client)

    indeed_form = provider.fetch(_job("indeed", "https://ca.indeed.com/viewjob?jk=a1b2c3d4e5f6a7b8"))
    assert indeed_form.platform == "indeed"
    assert {c.key for c in indeed_form.controls} >= {"email", "resume"}

    linkedin_form = provider.fetch(_job("linkedin", "https://www.linkedin.com/jobs/view/3976001234/"))
    assert linkedin_form.platform == "linkedin"
    assert linkedin_form.metadata["apply_mode"] == "easy_apply"

    glassdoor_form = provider.fetch(
        _job("glassdoor", "https://www.glassdoor.ca/partner/jobListing.htm?jobListingId=1001234")
    )
    assert glassdoor_form.platform == "glassdoor"

    agora_form = provider.fetch(_job("agora", "https://jobs.agora.com/jobs/AG-9001"))
    assert agora_form.platform == "agora"

    generic_form = provider.fetch(
        _job("generic", "https://jobs.northerncu.example/careers/senior-fraud-analyst")
    )
    assert generic_form.platform == "generic"
    assert {c.key for c in generic_form.controls} >= {"full_name", "email", "resume"}


def test_board_fetchers_fail_closed_on_bot_block_and_ref_guard():
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(403, text="DataDome challenge")
        )
    )
    with pytest.raises(FormFetchError) as excinfo:
        fetch_linkedin_form(LinkedInJobRef("3976001234"), client=client)
    assert excinfo.value.reason_code == "blocked_by_bot_check"

    with pytest.raises(FormFetchError):
        fetch_indeed_form(IndeedJobRef("a1b2c3d4e5f6a7b8"), client=client)
    with pytest.raises(FormFetchError):
        fetch_glassdoor_form(GlassdoorJobRef("1001234"), client=client)
    with pytest.raises(FormFetchError):
        fetch_agora_form(AgoraJobRef("AG-9001", "https://jobs.agora.com/jobs/AG-9001"), client=client)

    assert generic_ref_for_job(types.SimpleNamespace(url="http://127.0.0.1:8000/private", external_id="x")) is None
    assert generic_ref_for_job(types.SimpleNamespace(url="javascript:alert(1)", external_id="x")) is None
    generic_ref = generic_ref_for_job(
        types.SimpleNamespace(url="https://jobs.northerncu.example/careers/senior-fraud-analyst", external_id="NCU-1")
    )
    assert generic_ref is not None
    generic_form = parse_generic_form(
        load_ats_fixture("jsonld_portal.html"),
        generic_ref,
        title="Senior Fraud Analyst",
    )
    assert generic_form.platform == "generic"

    blocked_client = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(403, text="blocked"))
    )
    with pytest.raises(FormFetchError):
        fetch_generic_form(generic_ref, client=blocked_client)


@pytest.mark.parametrize(
    ("tenant", "board", "posting_id", "host", "response", "expected_reason"),
    [
        (
            "bmo",
            "External",
            "R260029761",
            "bmo.wd3.myworkdayjobs.com",
            httpx.Response(303, headers={"Location": "https://bmo.wd3.myworkdayjobs.com/en-US/External/error"}),
            "form_unavailable",
        ),
        (
            "bmo",
            "External",
            "R260030197-1",
            "bmo.wd3.myworkdayjobs.com",
            httpx.Response(303, headers={"Location": "https://bmo.wd3.myworkdayjobs.com/en-US/External/job-not-found"}),
            "form_unavailable",
        ),
        (
            "rbc",
            "RBCGLOBAL1",
            "R-0000189540-1",
            "rbc.wd3.myworkdayjobs.com",
            httpx.Response(403, text="<html><body>This job is no longer available</body></html>"),
            "form_unavailable",
        ),
        (
            "td",
            "TD_Bank_Careers",
            "R_1527449",
            "td.wd3.myworkdayjobs.com",
            httpx.Response(403, text="<html><body>Access denied</body></html>"),
            "blocked_by_bot_check",
        ),
        (
            "td",
            "TD_Bank_Careers",
            "R_1525381",
            "td.wd3.myworkdayjobs.com",
            httpx.Response(303, headers={"Location": "https://td.wd3.myworkdayjobs.com/en-US/TD_Bank_Careers/login"}),
            "login_required",
        ),
        (
            "td",
            "TD_Bank_Careers",
            "R_1525381",
            "td.wd3.myworkdayjobs.com",
            httpx.Response(303, headers={"Location": "https://td.wd3.myworkdayjobs.com/en-US/TD_Bank_Careers"}),
            "form_unavailable",
        ),
        (
            "rbc",
            "RBCGLOBAL1",
            "R-0000189540-1",
            "rbc.wd3.myworkdayjobs.com",
            httpx.Response(403, text="<html><body>Verify you are human captcha. Job is no longer available</body></html>"),
            "blocked_by_bot_check",
        ),
    ],
)
def test_workday_303_and_403_liveness_classification(
    tenant, board, posting_id, host, response, expected_reason
):
    from app.workday_form import WorkdayJobRef, fetch_workday_form

    ref = WorkdayJobRef(tenant, board, posting_id, host=host)
    with (
        httpx.Client(transport=httpx.MockTransport(lambda request: response)) as client,
        pytest.raises(FormFetchError) as excinfo,
    ):
        fetch_workday_form(ref, client=client)
    assert excinfo.value.reason_code == expected_reason


def test_track_a_extractors_classify_303_and_expired_403_fail_closed():
    from app.workday_form import classify_http_liveness_error

    assert classify_http_liveness_error(404, platform="Workday")[0] == "form_unavailable"
    assert classify_http_liveness_error(410, platform="Workday")[0] == "form_unavailable"
    assert classify_http_liveness_error(303, platform="Indeed", location="https://ca.indeed.com/viewjob")[0] == "form_unavailable"
    assert classify_http_liveness_error(
        302, platform="LinkedIn", location="https://www.linkedin.com/login"
    )[0] == "login_required"
    assert classify_http_liveness_error(
        403, platform="Glassdoor", body_text="Position has been filled"
    )[0] == "form_unavailable"
    assert classify_http_liveness_error(
        403, platform="generic", body_text="Access denied"
    )[0] == "blocked_by_bot_check"

    expired_403 = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(403, text="This job posting has expired"))
    )
    with pytest.raises(FormFetchError) as exc_indeed:
        fetch_indeed_form(IndeedJobRef("a1b2c3d4e5f6a7b8"), client=expired_403)
    assert exc_indeed.value.reason_code == "form_unavailable"

    with pytest.raises(FormFetchError) as exc_linkedin:
        fetch_linkedin_form(LinkedInJobRef("3976001234"), client=expired_403)
    assert exc_linkedin.value.reason_code == "form_unavailable"

    with pytest.raises(FormFetchError) as exc_gd:
        fetch_glassdoor_form(GlassdoorJobRef("1001234"), client=expired_403)
    assert exc_gd.value.reason_code == "form_unavailable"

    redirect_303 = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(303, headers={"Location": "https://www.indeed.com/error"})
        )
    )
    with pytest.raises(FormFetchError) as exc_303:
        fetch_indeed_form(IndeedJobRef("a1b2c3d4e5f6a7b8"), client=redirect_303)
    assert exc_303.value.reason_code == "form_unavailable"

    generic_ref = generic_ref_for_job(
        types.SimpleNamespace(url="https://jobs.northerncu.example/careers/senior-fraud-analyst", external_id="NCU-1")
    )
    assert generic_ref is not None
    with pytest.raises(FormFetchError) as exc_generic:
        fetch_generic_form(generic_ref, client=expired_403)
    assert exc_generic.value.reason_code == "form_unavailable"
