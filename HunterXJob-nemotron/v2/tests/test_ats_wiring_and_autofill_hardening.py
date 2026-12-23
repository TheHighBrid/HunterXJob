"""Tests for SmartRecruiters/Workday/medium-tier ATS wiring, discovery, liveness probes, and autofill hardening."""
from __future__ import annotations

import json
import types

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.testclient import TestClient

from app import discovery, main
from app.config import Settings, get_settings
from app.db import Base, get_db
from app.discovery import configured_sources, generic_feed_jobs, smartrecruiters_jobs
from app.job_liveness import GONE, LIVE, UNKNOWN, probe_posting
from app.medium_ats_forms import parse_medium_ats_ref
from app.models import AnswerPolicy, Application, Job, JobLink
from app.real_forms import SUPPORTED_PLATFORMS, LiveFormProvider
from app.smartrecruiters_form import SmartRecruitersJobRef, fetch_smartrecruiters_form
from app.workday_form import WorkdayJobRef, fetch_workday_form, parse_workday_ref, workday_ref_for_job

KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}


@pytest.fixture
def api_env():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    settings = Settings(_env_file=None, api_key=KEY)

    def _get_db():
        with Session() as session:
            yield session

    main.app.dependency_overrides[get_settings] = lambda: settings
    main.app.dependency_overrides[get_db] = _get_db
    yield TestClient(main.app, client=("127.0.0.1", 50000)), Session, settings
    main.app.dependency_overrides.clear()


def test_autofill_evaluate_never_fabricates_pii_when_profile_empty(api_env):
    client, _Session, _settings = api_env
    res = client.post(
        "/api/autofill/evaluate",
        headers=HEADERS,
        json={
            "url": "https://jobs.td.com/apply/123",
            "platform": "generic",
            "fields": [
                {"id": "firstName", "name": "firstName", "label": "First Name", "control_type": "text"},
                {"id": "lastName", "name": "lastName", "label": "Last Name", "control_type": "text"},
                {"id": "email", "name": "email", "label": "Email", "control_type": "email"},
                {"id": "phone", "name": "phone", "label": "Phone", "control_type": "tel"},
            ],
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["platform"] == "workday"
    assert body["fields_matched"] == 0
    for ans in body["answers"]:
        assert ans["value"] is None
        assert ans["source"] == "unmatched"
        assert ans["review_required"] is True


def test_autofill_evaluate_enforces_truth_guard_and_portal_scope(api_env):
    client, Session, _settings = api_env
    with Session() as db:
        # Simulate an over-permissive vault answer claiming CPA and security clearance without verified profile facts
        db.add(AnswerPolicy(key="cpa_designation", value="Yes", source="user", scope="global", confidence=1.0))
        db.add(AnswerPolicy(key="security_clearance", value="Secret clearance", source="user", scope="global", confidence=1.0))
        db.add(AnswerPolicy(key="authorized_to_work", value="Yes", source="user", scope="workday:td", confidence=1.0))
        db.commit()

    res = client.post(
        "/api/autofill/evaluate",
        headers=HEADERS,
        json={
            "url": "https://jobs.td.com/apply/999",
            "platform": "generic",
            "fields": [
                {
                    "id": "q_cpa",
                    "name": "cpa_designation",
                    "label": "Do you hold an active CPA designation?",
                    "control_type": "radio",
                    "options": ["Yes", "No"],
                },
                {
                    "id": "q_clearance",
                    "name": "security_clearance",
                    "label": "Do you hold a valid Government Security Clearance?",
                    "control_type": "text",
                },
                {
                    "id": "q_auth",
                    "name": "authorized_to_work",
                    "label": "Are you legally authorized to work in Canada?",
                    "control_type": "radio",
                    "options": ["Yes", "No"],
                },
            ],
        },
    )
    assert res.status_code == 200
    answers = {a["field_id"]: a for a in res.json()["answers"]}
    assert answers["q_cpa"]["value"] == "No"
    assert answers["q_cpa"]["matched_option"] == "No"
    assert answers["q_cpa"]["source"].startswith("truth_guard:")
    assert answers["q_clearance"]["value"] == "I do not have security clearance"
    assert answers["q_clearance"]["source"].startswith("truth_guard:")
    assert answers["q_auth"]["value"] == "Yes"
    assert answers["q_auth"]["matched_option"] == "Yes"


def test_autofill_log_application_persists_dedup_and_safe_json(api_env):
    client, Session, _settings = api_env
    with Session() as db:
        existing = Job(
            source="greenhouse",
            board="acme",
            external_id="gh-55",
            canonical_id="greenhouse:acme:gh-55",
            title="Senior Fraud Analyst",
            company="Acme Bank",
            location="Ottawa, ON",
            url="https://boards.greenhouse.io/acme/jobs/55",
            dedup_key="acmebank",
        )
        db.add(existing)
        db.commit()

    res = client.post(
        "/api/autofill/log-application",
        headers=HEADERS,
        json={
            "title": "Senior Fraud Analyst",
            "company": "Acme Bank",
            "url": "https://jobs.td.com/careers/fraud-55",
            "platform": "generic",
            "location": "Ottawa, ON",
            "fields_filled_count": 7,
            "notes": 'Submitted with "quoted" note\nLine 2',
        },
    )
    assert res.status_code == 200
    job_id = res.json()["job_id"]
    with Session() as db:
        job = db.get(Job, job_id)
        assert job is not None
        assert job.canonical_id is not None and job.canonical_id.startswith("extension:jobs.td.com:")
        assert job.platform == "workday"
        assert job.dedup_key == "acmebank"
        app_row = db.execute(select(Application).where(Application.job_id == job_id)).scalar_one()
        conf = json.loads(app_row.confirmation_json)
        assert conf["fields_filled"] == 7
        assert conf["notes"] == 'Submitted with "quoted" note\nLine 2'
        assert db.execute(
            select(JobLink).where((JobLink.job_id == job_id) | (JobLink.primary_job_id == job_id))
        ).scalar_one_or_none() is not None


def test_smartrecruiters_api_fallback_and_discovery(monkeypatch):
    ref = SmartRecruitersJobRef("AcmeCorp", "743999-analyst")
    assert ref.api_url == "https://api.smartrecruiters.com/v1/companies/AcmeCorp/postings/743999-analyst"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "jobs.smartrecruiters.com":
            return httpx.Response(403, text="DataDome challenge")
        assert str(request.url) == ref.api_url
        return httpx.Response(
            200,
            json={
                "id": "743999-analyst",
                "name": "AML Compliance Specialist",
                "questions": [
                    {"id": "q1", "label": "Years of AML experience", "type": "text", "required": True},
                ],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        form = fetch_smartrecruiters_form(ref, client=client)
    assert form.platform == "smartrecruiters"
    assert form.title == "AML Compliance Specialist"
    assert any("aml_experience" in c.key for c in form.controls)

    sr_payload = {
        "content": [
            {
                "id": "9001",
                "name": "Bilingual Risk Officer",
                "company": {"name": "Acme Corp"},
                "location": {"city": "Ottawa", "region": "ON", "country": "CA", "remote": True},
                "postingUrl": "https://jobs.smartrecruiters.com/AcmeCorp/9001",
                "jobAd": {"sections": {"jobDescription": {"text": "<p>Manage fraud controls.</p>"}}},
            }
        ]
    }
    monkeypatch.setattr(
        discovery.httpx,
        "get",
        lambda url, **kwargs: httpx.Response(200, json=sr_payload, request=httpx.Request("GET", url)),
    )
    records = smartrecruiters_jobs("AcmeCorp")
    assert len(records) == 1
    assert records[0].source == "smartrecruiters"
    assert records[0].board == "acmecorp"
    assert records[0].remote is True
    assert records[0].canonical_id == "smartrecruiters:acmecorp:9001"
    assert "Manage fraud controls." in records[0].description


def test_workday_host_preservation_and_cxs_parsing():
    url = "https://acme.wd3.myworkdayjobs.com/en-US/Acme_Ext/job/Ottawa-ON/Risk-Lead_R42"
    ref = parse_workday_ref(url)
    assert ref is not None
    assert ref.host == "acme.wd3.myworkdayjobs.com"
    assert ref.cxs_job_url == "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Acme_Ext/job/Ottawa-ON/Risk-Lead_R42"
    rebuilt = WorkdayJobRef(tenant=ref.tenant, company=ref.company, posting_id=ref.posting_id, host=ref.host)
    assert rebuilt.page_url == "https://acme.wd3.myworkdayjobs.com/en-US/Acme_Ext/job/R42"
    assert rebuilt.cxs_job_url == "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Acme_Ext/job/R42"

    apply_ref = parse_workday_ref(f"{url}/apply/")
    assert apply_ref is not None
    assert apply_ref.cxs_job_url == "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Acme_Ext/job/Ottawa-ON/Risk-Lead_R42"
    assert apply_ref.apply_url == "https://acme.wd3.myworkdayjobs.com/en-US/Acme_Ext/job/Ottawa-ON/Risk-Lead_R42/apply"

    # Traversal, encoded dot-segments, and incomplete /job paths fall back to /job/<posting_id>
    for bad_url in (
        "https://acme.wd3.myworkdayjobs.com/en-US/Acme_Ext/job/../../secret",
        "https://acme.wd3.myworkdayjobs.com/en-US/Acme_Ext/job/%2e%2e/secret",
        "https://acme.wd3.myworkdayjobs.com/en-US/Acme_Ext/job",
    ):
        bad_ref = WorkdayJobRef("acme", "Acme_Ext", "R42", url=bad_url, host="acme.wd3.myworkdayjobs.com")
        assert bad_ref.cxs_job_url == "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Acme_Ext/job/R42"

    mapped_job = types.SimpleNamespace(url="https://mastercard.wd1.myworkdayjobs.com/en-US/Mastercard/job/99", company="Mastercard", source="")
    mapped_ref = workday_ref_for_job(mapped_job)
    assert mapped_ref is not None
    assert mapped_ref.host == "mastercard.wd1.myworkdayjobs.com"

    cxs_payload = {
        "jobPostingInfo": {
            "title": "Senior Fraud Manager",
            "externalUrl": "https://acme.wd3.myworkdayjobs.com/en-US/Acme_Ext/job/R42/apply",
            "questionnaire": [{"id": "q_bilingual", "label": "Are you bilingual in English and French?", "type": "radio", "options": ["Yes", "No"], "required": True}],
        }
    }
    with httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=cxs_payload))
    ) as client:
        form = fetch_workday_form(ref, client=client)
    assert form.title == "Senior Fraud Manager"
    assert any("bilingual" in c.key for c in form.controls)


def test_medium_tier_ats_real_forms_support():
    for plat in ("bamboohr", "teamtailor", "rippling", "pinpoint", "jazzhr"):
        assert plat in SUPPORTED_PLATFORMS

    assert parse_medium_ats_ref("bamboohr", "https://acme.bamboohr.com/careers/55") is not None
    assert parse_medium_ats_ref("teamtailor", "https://acme.teamtailor.com/jobs/999") is not None
    assert parse_medium_ats_ref("rippling", "https://rippling.com/careers/acme/job/12345") is not None
    assert parse_medium_ats_ref("pinpoint", "https://acme.pinpointhq.com/postings/777") is not None
    assert parse_medium_ats_ref("jazzhr", "https://acme.applytojob.com/apply/xyz123") is not None

    html = """
    <form>
      <label for="fn">First Name</label><input id="fn" name="first_name" type="text" required />
      <label for="em">Email</label><input id="em" name="email" type="email" required />
      <label for="cv">Resume</label><input id="cv" name="resume" type="file" required />
    </form>
    """
    provider = LiveFormProvider(Settings(_env_file=None))
    provider.client = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text=html))
    )
    job = types.SimpleNamespace(source="bamboohr", board="acme", external_id="55", title="Fraud Lead", url="https://acme.bamboohr.com/careers/55")
    form = provider.fetch(job)
    assert form.platform == "bamboohr"
    keys = {c.key for c in form.controls}
    assert {"first_name", "email", "resume"} <= keys


def test_liveness_api_probes_for_workable_breezy_recruitee_smartrecruiters():
    def ok_client(payload: dict, status: int = 200) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(status, json=payload)))

    w_job = Job(source="workable", board="faire", external_id="B89", title="T", company="Faire", location="", url="https://apply.workable.com/faire/j/B89/")
    assert probe_posting(w_job, client=ok_client({"id": "B89"})).outcome == LIVE
    assert probe_posting(w_job, client=ok_client({}, status=404)).outcome == GONE

    b_job = Job(source="breezy", board="acme", external_id="pos1", title="T", company="Acme", location="", url="https://acme.breezy.hr/p/pos1")
    assert probe_posting(b_job, client=ok_client({"id": "pos1"})).outcome == LIVE
    assert probe_posting(b_job, client=ok_client({}, status=403)).outcome == UNKNOWN

    r_job = Job(source="recruitee", board="fin", external_id="slug-1", title="T", company="Fin", location="", url="https://fin.recruitee.com/o/slug-1")
    assert probe_posting(r_job, client=ok_client({"offer": {"id": 42, "slug": "slug-1"}})).outcome == LIVE

    s_job = Job(source="smartrecruiters", board="acme", external_id="9001", title="T", company="Acme", location="", url="https://jobs.smartrecruiters.com/Acme/9001")
    assert probe_posting(s_job, client=ok_client({"id": "9001"})).outcome == LIVE
    assert probe_posting(s_job, client=ok_client({}, status=410)).outcome == GONE


def test_generic_feed_jobs_and_settings_source_lists(api_env, monkeypatch):
    with pytest.raises(ValueError):
        generic_feed_jobs("http://insecure.example.com/jobs.json")

    monkeypatch.setattr(
        discovery.httpx,
        "get",
        lambda url, **kwargs: httpx.Response(
            200,
            json={"jobs": [{"id": "g1", "title": "Risk Analyst", "company": "Maple", "location": "Remote Canada", "url": "https://maple.example/jobs/g1"}]},
            request=httpx.Request("GET", url),
        ),
    )
    recs = generic_feed_jobs("https://maple.example/feed.json")
    assert len(recs) == 1
    assert recs[0].source == "generic" and recs[0].board == "maple.example" and recs[0].remote is True

    settings = Settings(_env_file=None, smartrecruiters_companies="AcmeCorp", generic_feed_urls="https://maple.example/feed.json")
    sources = configured_sources(settings)
    assert ("smartrecruiters", "AcmeCorp") in sources
    assert ("generic", "https://maple.example/feed.json") in sources
    assert settings.source_counts()["smartrecruiters_companies"] == 1

    client, _Session, _s = api_env
    patch_res = client.patch(
        "/api/settings",
        headers=HEADERS,
        json={
            "workable_companies": ["faire"],
            "breezy_companies": ["acme"],
            "recruitee_companies": ["fintech"],
            "smartrecruiters_companies": ["AcmeCorp"],
        },
    )
    assert patch_res.status_code == 200, patch_res.text
    body = patch_res.json()
    assert body["workable_companies"] == ["faire"]
    assert body["breezy_companies"] == ["acme"]
    assert body["recruitee_companies"] == ["fintech"]
    assert body["smartrecruiters_companies"] == ["AcmeCorp"]
    assert body["sources"]["smartrecruiters_companies"] == 1
    assert client.patch("/api/settings", headers=HEADERS, json={"smartrecruiters_companies": ["https://bad"]}).status_code == 422


def test_liveness_and_medium_ats_block_ssrf_redirects():
    from app.greenhouse_form import FormFetchError
    from app.medium_ats_forms import MediumATSJobRef, fetch_medium_ats_form

    visited_liveness: list[str] = []

    def ssrf_liveness(request: httpx.Request) -> httpx.Response:
        visited_liveness.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/api/health"})

    job = Job(source="generic", board="x", external_id="1", title="T", company="C", location="", url="https://careers.example.com/jobs/1")
    with httpx.Client(transport=httpx.MockTransport(ssrf_liveness)) as client:
        obs = probe_posting(job, client=client)
    assert obs.outcome == UNKNOWN
    assert obs.signal == "unsafe_redirect"
    assert visited_liveness == ["https://careers.example.com/jobs/1"]

    visited_medium: list[str] = []

    def ssrf_medium(request: httpx.Request) -> httpx.Response:
        visited_medium.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://169.254.169.254/latest/meta-data/"})

    ref = MediumATSJobRef(platform="bamboohr", company="acme", posting_id="55")
    with (
        httpx.Client(transport=httpx.MockTransport(ssrf_medium)) as client,
        pytest.raises(FormFetchError) as exc_info,
    ):
        fetch_medium_ats_form("bamboohr", ref, client=client)
    assert exc_info.value.reason_code == "form_fetch_failed"
    assert "unsafe redirect" in exc_info.value.detail
    assert visited_medium == ["https://acme.bamboohr.com/careers/55"]


def test_discovery_and_smartrecruiters_workday_block_ssrf_and_redirects(monkeypatch):
    from app.discovery import greenhouse_jobs, lever_jobs, workable_jobs
    from app.greenhouse_form import FormFetchError
    from app.redirect_validator import RedirectOriginError

    # generic_feed_jobs blocks private/reserved/metadata hosts and embedded creds before network calls
    monkeypatch.setattr(discovery.httpx, "get", lambda *a, **k: pytest.fail("no request expected"))
    for bad_feed in (
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/feed.json",
        "https://192.168.1.50/feed.json",
        "https://internal.local/feed.json",
        "https://user:pass@maple.example/feed.json",
        "http://169.254.169.254/feed.json",
    ):
        with pytest.raises(RedirectOriginError):
            generic_feed_jobs(bad_feed)

    # generic_feed_jobs filters out malicious/private item URLs returned inside feed JSON
    monkeypatch.setattr(
        discovery.httpx,
        "get",
        lambda url, **kwargs: httpx.Response(
            200,
            json={
                "jobs": [
                    {"id": "ok", "title": "Fraud Analyst", "url": "https://maple.example/jobs/ok"},
                    {"id": "js", "title": "Bad JS", "url": "javascript:alert(1)"},
                    {"id": "meta", "title": "Bad Meta", "url": "https://169.254.169.254/steal"},
                    {"id": "http", "title": "Bad HTTP", "url": "http://maple.example/jobs/http"},
                ]
            },
            request=httpx.Request("GET", url),
        ),
    )
    recs = generic_feed_jobs("https://maple.example/feed.json")
    assert [r.external_id for r in recs] == ["ok"]

    # Discovery board fetchers pass follow_redirects=False and reject private/HTTP redirects
    seen_calls: list[tuple[str, bool]] = []

    def ssrf_discovery_get(url, **kwargs):
        seen_calls.append((url, kwargs.get("follow_redirects")))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/api/health"}, request=httpx.Request("GET", url))

    monkeypatch.setattr(discovery.httpx, "get", ssrf_discovery_get)
    for fn, arg in ((greenhouse_jobs, "acme"), (lever_jobs, "acme"), (workable_jobs, "acme")):
        with pytest.raises(RedirectOriginError):
            fn(arg)
    assert all(follow is False for _, follow in seen_calls)

    # SmartRecruiters and Workday form fetchers block SSRF redirects
    visited_sr: list[str] = []

    def ssrf_sr(request: httpx.Request) -> httpx.Response:
        visited_sr.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://169.254.169.254/latest/meta-data/"})

    sr_ref = SmartRecruitersJobRef("AcmeCorp", "743999-analyst")
    with (
        httpx.Client(transport=httpx.MockTransport(ssrf_sr)) as client,
        pytest.raises(FormFetchError) as sr_exc,
    ):
        fetch_smartrecruiters_form(sr_ref, client=client)
    assert sr_exc.value.reason_code == "form_fetch_failed"
    assert "unsafe redirect" in sr_exc.value.detail
    assert visited_sr == [sr_ref.apply_url]

    visited_wd: list[str] = []

    def ssrf_wd(request: httpx.Request) -> httpx.Response:
        visited_wd.append(str(request.url))
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:8000/api/health"})

    wd_ref = WorkdayJobRef("acme", "Acme_Ext", "R42", host="acme.wd3.myworkdayjobs.com")
    with (
        httpx.Client(transport=httpx.MockTransport(ssrf_wd)) as client,
        pytest.raises(FormFetchError) as wd_exc,
    ):
        fetch_workday_form(wd_ref, client=client)
    assert wd_exc.value.reason_code == "form_fetch_failed"
    assert "unsafe redirect" in wd_exc.value.detail
    assert visited_wd == [wd_ref.apply_url]


def test_ats_ref_parsers_reject_host_spoofing_and_insecure_schemes():
    from app.ashby_form import ashby_ref_for_job
    from app.breezy_form import parse_breezy_ref
    from app.canadian_gov_portals import (
        parse_gatineau_ref,
        parse_gc_jobs_ref,
        parse_ops_ref,
        parse_ottawa_ref,
        parse_quebec_emploi_ref,
    )
    from app.greenhouse_form import parse_greenhouse_ref
    from app.lever_form import lever_ref_for_job
    from app.recruitee_form import parse_recruitee_ref
    from app.smartrecruiters_form import parse_smartrecruiters_ref
    from app.workable_form import parse_workable_ref

    assert parse_workday_ref("https://myworkdayjobs.com.evil.example/en-US/Acme/job/R1") is None
    assert parse_workday_ref("http://acme.wd3.myworkdayjobs.com/en-US/Acme/job/R1") is None
    assert parse_workday_ref("https://user:pass@acme.wd3.myworkdayjobs.com/en-US/Acme/job/R1") is None

    # workday_ref_for_job never leaks an insecure/internal job.url into WorkdayJobRef.apply_url
    malicious_wd_job = types.SimpleNamespace(source="workday", board="acme", external_id="R1", url="http://127.0.0.1:8000/secret")
    safe_wd_ref = workday_ref_for_job(malicious_wd_job)
    assert safe_wd_ref is not None
    assert safe_wd_ref.apply_url.startswith("https://acme.myworkdayjobs.com/")

    assert parse_smartrecruiters_ref("http://jobs.smartrecruiters.com/Acme/12345") is None
    assert parse_smartrecruiters_ref("https://smartrecruiters.com.evil.example/Acme/12345") is None

    assert parse_medium_ats_ref("rippling", "https://rippling.com.evil.example/careers/acme/job/123") is None
    assert parse_medium_ats_ref("jazzhr", "https://eviljazz.co/acme/apply/123") is None
    assert parse_medium_ats_ref("bamboohr", "https://evilbamboohr.com/careers/123") is None
    assert parse_medium_ats_ref("bamboohr", "http://acme.bamboohr.com/careers/123") is None

    assert parse_workable_ref("https://evilworkable.com/acme/j/ABC123") is None
    assert parse_workable_ref("https://workable.com.evil.example/acme/j/ABC123") is None
    assert parse_workable_ref("http://apply.workable.com/acme/j/ABC123") is None

    assert parse_greenhouse_ref("https://evilgreenhouse.io/acme/jobs/123") is None
    assert parse_greenhouse_ref("http://boards.greenhouse.io/acme/jobs/123") is None
    assert lever_ref_for_job(types.SimpleNamespace(source="", url="http://jobs.lever.co/acme/11111111-1111-1111-1111-111111111111")) is None
    assert ashby_ref_for_job(types.SimpleNamespace(source="", url="http://jobs.ashbyhq.com/acme/11111111-1111-1111-1111-111111111111")) is None

    assert parse_breezy_ref("https://evilbreezy.hr/p/12345") is None
    assert parse_breezy_ref("http://acme.breezy.hr/p/12345") is None
    assert parse_recruitee_ref("https://evilrecruitee.com/o/fraud-analyst") is None
    assert parse_recruitee_ref("http://acme.recruitee.com/o/fraud-analyst") is None

    assert parse_gc_jobs_ref("https://jobs.gc.ca.evil.example/jobs/preview/987654") is None
    assert parse_gc_jobs_ref("http://jobs.gc.ca/jobs/preview/987654") is None
    assert parse_ottawa_ref("https://evilottawa.ca/job/2026") is None
    assert parse_ops_ref("https://ontario.ca.evil.example/Preview.aspx?JobID=12345") is None
    assert parse_gatineau_ref("https://gatineau.ca.evil.example/display.asp?id=12345") is None
    assert parse_quebec_emploi_ref("https://quebecemploi.gouv.qc.ca.evil.example/offre-emploi/12345") is None


def test_workday_board_ref_platform_spoofing_and_settings_wiring(api_env):
    from app.adapter_runtime import detect_platform
    from app.workday_form import WorkdayJobRef, workday_ref_for_job

    # Workday discovery stores board="tenant:site" (or "tenant:cluster:site"); fallback ref parsing handles both
    discovered_wd = types.SimpleNamespace(source="workday", board="rbc:rbcglobal1", external_id="R-555", url="")
    ref = workday_ref_for_job(discovered_wd)
    assert ref == WorkdayJobRef(tenant="rbc", company="rbcglobal1", posting_id="R-555")

    clustered_wd = types.SimpleNamespace(source="workday", board="rbc:wd3:rbcglobal1", external_id="R-556", url="")
    clustered_ref = workday_ref_for_job(clustered_wd)
    assert clustered_ref == WorkdayJobRef(
        tenant="rbc", company="rbcglobal1", posting_id="R-556", host="rbc.wd3.myworkdayjobs.com"
    )

    with pytest.raises(ValueError, match="invalid Workday company/site"):
        WorkdayJobRef(tenant="rbc", company="../evil", posting_id="R-555")

    # detect_platform must reject host-substring spoofing & query-embedded mailto
    assert detect_platform("https://evil-lever.co.attacker.com/acme/123") == "generic"
    assert detect_platform("https://myworkdayjobs.com.attacker.com/en-US/Acme/job/R1") == "generic"
    assert detect_platform("https://evilgreenhouse.io/acme/jobs/1") == "generic"
    assert detect_platform("https://jobs.gc.ca.attacker.com/jobs/preview/1") == "generic"
    assert detect_platform("https://evil.com/apply?next=mailto:jobs@acme.com") == "generic"
    assert detect_platform("mailto:jobs@acme.com") == "email"

    # Settings PATCH/GET exposes workday_sites and Workday/Adzuna source counts
    client, _Session, _s = api_env
    res = client.patch(
        "/api/settings",
        headers=HEADERS,
        json={"workday_sites": ["rbc:wd3:RBCGLOBAL1"]},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["workday_sites"] == ["rbc:wd3:RBCGLOBAL1"]
    assert body["sources"]["workday_sites"] == 1
    assert body["sources"]["adzuna_countries"] == 0
    assert client.patch("/api/settings", headers=HEADERS, json={"workday_sites": ["https://bad"]}).status_code == 422
    assert client.patch("/api/settings", headers=HEADERS, json={"workday_sites": ["rbc:wd3"]}).status_code == 422


def test_medium_ats_ref_domain_guards_and_discovery_ssrf_url_sanitization(monkeypatch):
    from app.discovery import (
        ashby_jobs,
        breezy_jobs,
        greenhouse_jobs,
        lever_jobs,
        recruitee_jobs,
        smartrecruiters_jobs,
        workable_jobs,
    )
    from app.medium_ats_forms import MediumATSJobRef, medium_ats_ref_for_job, parse_medium_ats_ref
    from app.redirect_validator import RedirectOriginError

    # JazzHR path without company segment before /apply/ must not treat "apply" as company
    assert parse_medium_ats_ref("jazzhr", "https://jazzhr.com/apply/xyz123") is None
    j_ref = parse_medium_ats_ref("jazzhr", "https://jazzhr.com/acme/apply/xyz123")
    assert j_ref is not None
    assert j_ref.company == "acme"
    assert j_ref.posting_id == "xyz123"

    # MediumATSJobRef rejects off-domain URLs
    with pytest.raises(ValueError, match="invalid bamboohr URL"):
        MediumATSJobRef(platform="bamboohr", company="acme", posting_id="55", url="https://evil.example/careers/55")

    # medium_ats_ref_for_job ignores malicious job.url and falls back to canonical platform URL
    spoofed = types.SimpleNamespace(source="bamboohr", board="acme", external_id="55", url="http://127.0.0.1:8000/secret")
    safe_ref = medium_ats_ref_for_job("bamboohr", spoofed)
    assert safe_ref is not None
    assert safe_ref.apply_url == "https://acme.bamboohr.com/careers/55"

    # ashby_jobs and smartrecruiters_jobs block SSRF redirects via _safe_httpx_get
    monkeypatch.setattr(
        discovery.httpx,
        "get",
        lambda url, **kwargs: httpx.Response(
            302,
            headers={"Location": "http://127.0.0.1:8000/api/health"},
            request=httpx.Request("GET", url),
        ),
    )
    for fn in (ashby_jobs, smartrecruiters_jobs):
        with pytest.raises(RedirectOriginError):
            fn("acme")

    # Discovery adapters sanitize malicious item URLs back to canonical https:// ATS URLs
    responses = {
        "boards-api.greenhouse.io": {"jobs": [{"id": 101, "title": "Analyst", "absolute_url": "http://127.0.0.1:8000/bad"}]},
        "api.lever.co": [{"id": "uuid-1", "text": "Analyst", "hostedUrl": "javascript:alert(1)"}],
        "api.ashbyhq.com": {"jobs": [{"id": "uuid-2", "title": "Analyst", "jobUrl": "https://169.254.169.254/steal"}]},
        "apply.workable.com": {"jobs": [{"shortcode": "SC1", "title": "Analyst", "url": "http://localhost/evil"}]},
        "acme.breezy.hr": [{"id": "pos1", "name": "Analyst", "url": "https://10.0.0.1/bad"}],
        "acme.recruitee.com": {"offers": [{"slug": "off1", "title": "Analyst", "careers_url": "http://evil.local/bad"}]},
        "api.smartrecruiters.com": {"content": [{"id": "sr1", "name": "Analyst", "postingUrl": "https://user:pass@evil.example/bad"}]},
    }

    def mock_discovery_get(url, **kwargs):
        host = httpx.URL(url).host
        return httpx.Response(200, json=responses[host], request=httpx.Request("GET", url))

    monkeypatch.setattr(discovery.httpx, "get", mock_discovery_get)
    for fn, expected_prefix in (
        (greenhouse_jobs, "https://boards.greenhouse.io/acme/jobs/101"),
        (lever_jobs, "https://jobs.lever.co/acme/uuid-1"),
        (ashby_jobs, "https://jobs.ashbyhq.com/acme/uuid-2"),
        (workable_jobs, "https://apply.workable.com/acme/j/SC1/"),
        (breezy_jobs, "https://acme.breezy.hr/p/pos1"),
        (recruitee_jobs, "https://acme.recruitee.com/o/off1"),
        (smartrecruiters_jobs, "https://jobs.smartrecruiters.com/acme/sr1"),
    ):
        recs = fn("acme")
        assert len(recs) == 1
        assert recs[0].url == expected_prefix
