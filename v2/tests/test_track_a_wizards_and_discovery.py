"""Track A WP-A3: wizard hardening, question audits, and Canadian portal discovery."""

from __future__ import annotations

import asyncio
import http.server
import json
import socketserver
import threading
from types import SimpleNamespace

import pytest
from conftest import load_ats_fixture

from app import discovery
from app.browser_filler import BrowserFillResult, FormFillResult, fill_application_form
from app.canadian_gov_portals import (
    GCJobsJobRef,
    fetch_canadian_gov_form,
    make_canadian_gov_controls,
)
from app.form_engine import ControlType
from app.portal_auth import PortalAuthResult
from app.workday_form import WorkdayJobRef, parse_workday_form

# ------------------------------------------------------------------ discovery helpers


class _FakeHTTPResponse:
    def __init__(self, text: str, status_code: int = 200) -> None:
        self.text = text
        self.content = text.encode("utf-8")
        self.status_code = status_code
        self.headers = {"content-type": "text/html; charset=utf-8"}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return json.loads(self.text)


def _record(source: str, ext_id: str, board: str = "") -> discovery.JobRecord:
    return discovery.JobRecord(
        source=source,
        external_id=ext_id,
        title="Senior Fraud Analyst",
        company="Northern Bank",
        location="Ottawa, ON",
        remote=False,
        url="https://example.com/jobs/1",
        description="Investigate fraud alerts.",
        board=board,
    )


def test_bank_portal_jobs_dispatches_workday_and_greenhouse_mappings(monkeypatch):
    workday_specs: list[str] = []
    greenhouse_tokens: list[str] = []

    def fake_workday_jobs(site_spec: str, **kwargs):
        workday_specs.append(site_spec)
        assert kwargs.get("timeout", 0) <= 20.0
        return [_record("workday", site_spec.split(":")[0], board=":".join(site_spec.split(":")[1:]))]

    def fake_greenhouse_jobs(token: str, **kwargs):
        greenhouse_tokens.append(token)
        assert kwargs.get("timeout", 0) <= 20.0
        return [_record("greenhouse", "G-1", board=token)]

    monkeypatch.setattr(discovery, "workday_jobs", fake_workday_jobs)
    monkeypatch.setattr(discovery, "greenhouse_jobs", fake_greenhouse_jobs)

    records = discovery.bank_portal_jobs(timeout=999.0)
    tenants = {spec.split(":")[0] for spec in workday_specs}
    assert {
        "td",
        "rbc",
        "bmo",
        "scotiabank",
        "cibc",
        "nbc",
        "desjardins",
        "bankofcanada",
        "mastercard",
        "visa",
        "paymentscanada",
        "manulife",
        "sunlife",
        "canadalife",
    } <= tenants
    assert {"tangerine", "eqbank", "interac"} <= set(greenhouse_tokens)
    assert all(len(spec.split(":")) == 3 for spec in workday_specs)
    assert all(spec.split(":")[1].startswith("wd") for spec in workday_specs)
    assert "mastercard:wd1:Mastercard" in workday_specs
    assert "td:wd1:TD" in workday_specs
    assert len(records) == len(workday_specs) + len(greenhouse_tokens)


def test_bank_portal_jobs_isolates_single_portal_failure(monkeypatch):
    def fake_workday_jobs(site_spec: str, **kwargs):
        if site_spec.startswith("rbc:"):
            raise ValueError("rbc temporarily unavailable")
        return [_record("workday", site_spec.split(":")[0], board=site_spec)]

    monkeypatch.setattr(discovery, "workday_jobs", fake_workday_jobs)
    monkeypatch.setattr(discovery, "greenhouse_jobs", lambda token, **kwargs: [])

    records = discovery.bank_portal_jobs()
    assert any(r.external_id == "bmo" for r in records)
    assert not any(r.external_id == "rbc" for r in records)


def test_canadian_gov_jobs_parses_portal_listings_and_skips_unsafe_links(monkeypatch):
    pages = {
        "jobs.gc.ca": (
            '<a href="/jobs/preview/12345">Fraud Analyst</a>'
            '<a href="javascript:alert(1)">Bad link</a>'
        ),
        "cityofottawa.hua.hrsmart.com": (
            '<a href="https://cityofottawa.hua.hrsmart.com/hr/ats/Posting/view/555">'
            "Collections Officer</a>"
        ),
        "www.gojobs.gov.on.ca": (
            '<a href="https://www.gojobs.gov.on.ca/Preview.aspx?JobID=777">'
            "Risk Investigator</a>"
        ),
        "gatineau.cvmanager.com": (
            '<a href="https://gatineau.cvmanager.com/cvm5/display.asp?id=888">'
            "Agent de recouvrement</a>"
        ),
        "www.quebecemploi.gouv.qc.ca": (
            '<a href="https://www.quebecemploi.gouv.qc.ca/offre-emploi/999">'
            "Analyste fraude</a>"
        ),
    }
    seen_timeouts: list[float] = []

    def fake_get(url: str, **kwargs):
        seen_timeouts.append(float(kwargs.get("timeout", 0)))
        host = url.split("/")[2]
        return _FakeHTTPResponse(pages.get(host, "<html></html>"))

    monkeypatch.setattr(discovery.httpx, "get", fake_get)
    records = discovery.canadian_gov_jobs(timeout=999.0)
    by_source = {r.source: r for r in records}
    assert {"gc_jobs", "ottawa_careers", "ops_careers", "gatineau_careers", "quebec_emploi"} <= set(by_source)
    assert by_source["gc_jobs"].external_id == "12345"
    assert by_source["ottawa_careers"].external_id == "555"
    assert by_source["ops_careers"].external_id == "777"
    assert by_source["gatineau_careers"].external_id == "888"
    assert by_source["quebec_emploi"].external_id == "999"
    for record in records:
        assert record.url.startswith("https://")
        assert "javascript:" not in record.url
    assert seen_timeouts and all(t <= 20.0 for t in seen_timeouts)


def test_board_fetchers_parse_fixtures_with_bounded_timeouts(monkeypatch):
    fixtures = {
        "ca.indeed.com": load_ats_fixture("indeed_search.html"),
        "www.linkedin.com": load_ats_fixture("linkedin_jobs.html"),
        "www.glassdoor.ca": load_ats_fixture("glassdoor_jobs.html"),
        "jobs.agora.com": load_ats_fixture("agora_job.html"),
    }
    seen: list[tuple[str, float]] = []

    def fake_get(url: str, **kwargs):
        seen.append((url, float(kwargs.get("timeout", 0))))
        host = url.split("/")[2]
        return _FakeHTTPResponse(fixtures[host])

    monkeypatch.setattr(discovery.httpx, "get", fake_get)

    indeed_records = discovery.indeed_jobs("fraud analyst", location="Ottawa, ON", timeout=999.0)
    assert len(indeed_records) == 3
    assert indeed_records[0].source == "indeed"
    assert indeed_records[0].external_id == "a1b2c3d4e5f6a7b8"
    assert indeed_records[0].url == "https://ca.indeed.com/viewjob?jk=a1b2c3d4e5f6a7b8"

    linkedin_records = discovery.linkedin_jobs("fraud analyst", location="Ottawa, ON", timeout=999.0)
    assert len(linkedin_records) == 2
    assert linkedin_records[0].source == "linkedin"
    assert linkedin_records[0].url == "https://www.linkedin.com/jobs/view/3976001234/"

    glassdoor_records = discovery.glassdoor_jobs("fraud analyst", location="Ottawa, ON", timeout=999.0)
    assert len(glassdoor_records) == 2
    assert glassdoor_records[0].source == "glassdoor"
    assert glassdoor_records[0].external_id == "1001234"

    agora_records = discovery.agora_company_jobs("https://jobs.agora.com/jobs", timeout=999.0)
    assert len(agora_records) == 1
    assert agora_records[0].source == "agora"
    assert agora_records[0].external_id == "AG-9001"
    assert agora_records[0].url == "https://jobs.agora.com/jobs/AG-9001"

    assert seen and all(timeout <= 20.0 for _url, timeout in seen)


def test_board_fetchers_fail_closed_on_blocked_or_unsafe_responses(monkeypatch):
    def fake_get(url: str, **kwargs):
        return _FakeHTTPResponse("<html>Verify you are human</html>", status_code=403)

    monkeypatch.setattr(discovery.httpx, "get", fake_get)
    assert discovery.indeed_jobs("fraud") == []
    assert discovery.linkedin_jobs("fraud") == []
    assert discovery.glassdoor_jobs("fraud") == []
    assert discovery.agora_company_jobs() == []

    with pytest.raises((ValueError, Exception)):
        discovery.agora_company_jobs("https://evil.example/careers")
    with pytest.raises((ValueError, Exception)):
        discovery.indeed_jobs("fraud", country="../evil")


def test_discover_run_wires_new_board_fetchers_and_discovers_portal_sources(monkeypatch, tmp_path):
    called: list[tuple[str, str]] = []

    monkeypatch.setattr(discovery, "indeed_jobs", lambda q, **kw: called.append(("indeed", q)) or [])
    monkeypatch.setattr(discovery, "linkedin_jobs", lambda q, **kw: called.append(("linkedin", q)) or [])
    monkeypatch.setattr(discovery, "glassdoor_jobs", lambda q, **kw: called.append(("glassdoor", q)) or [])
    monkeypatch.setattr(discovery, "agora_company_jobs", lambda u, **kw: called.append(("agora", u)) or [])
    monkeypatch.setattr(discovery, "bank_portal_jobs", lambda **kw: called.append(("bank_portals", "ca")) or [])
    monkeypatch.setattr(discovery, "canadian_gov_jobs", lambda **kw: called.append(("canadian_gov", "ca")) or [])

    from app.config import Settings

    settings = Settings(
        _env_file=None,
        greenhouse_board_tokens="",
    )
    run = discovery.discover_run(
        settings,
        extra_sources=[
            ("indeed", "fraud"),
            ("linkedin", "aml"),
            ("glassdoor", "credit"),
            ("agora", "https://jobs.agora.com/jobs"),
            ("bank_portals", "ca"),
            ("canadian_gov", "ca"),
        ],
    )
    assert run.records == []
    assert ("indeed", "fraud") in called
    assert ("linkedin", "aml") in called
    assert ("glassdoor", "credit") in called
    assert ("agora", "https://jobs.agora.com/jobs") in called
    assert ("bank_portals", "ca") in called
    assert ("canadian_gov", "ca") in called
    assert len(run.complete_boards) == 6
    assert set(discovery._FETCHERS) >= {"indeed", "linkedin", "glassdoor", "agora"}


# ------------------------------------------------------------------ parser hardening


def test_workday_parser_maps_both_attachments_and_wizard_metadata():
    html = """<!DOCTYPE html><html><body>
      <form>
        <label for="resume">Resume / CV</label>
        <input id="resume" type="file" data-automation-id="resumeUpload" />
        <label for="letter">Cover Letter</label>
        <input id="letter" type="file" data-automation-id="coverLetterUpload" />
        <div class="error-message" role="alert">Please complete this field</div>
        <button type="button" data-automation-id="bottom-navigation-next-button">
          Save and Continue
        </button>
      </form>
    </body></html>"""
    ref = WorkdayJobRef(tenant="rbc", company="RBC", posting_id="R-12345")
    form = parse_workday_form(html, ref)
    controls = {c.key: c for c in form.controls}
    assert controls["resume"].control_type is ControlType.FILE
    assert controls["cover_letter"].control_type is ControlType.FILE
    assert form.metadata.get("max_wizard_steps") == 10
    assert form.metadata.get("wizard_detected") is True
    assert any("Please complete this field" in err for err in form.metadata.get("validation_errors", []))


def test_canadian_gov_form_includes_dual_attachments_and_wizard_metadata():
    controls = {c.key: c for c in make_canadian_gov_controls("gc_jobs")}
    assert controls["resume"].control_type is ControlType.FILE
    assert controls["cover_letter"].control_type is ControlType.FILE
    form = fetch_canadian_gov_form("gc_jobs", GCJobsJobRef("12345"))
    assert form.metadata.get("max_wizard_steps") == 10
    assert any(c.key == "cover_letter" for c in form.controls)


# ------------------------------------------------------------------ browser wizard + audits + auth hook


class _ReusableServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True


def _start_html_server(pages: dict[str, str]) -> tuple[_ReusableServer, str]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            return

        def do_GET(self):
            body = (pages.get(self.path) or "<html><body>not found</body></html>").encode("utf-8")
            self.send_response(200 if self.path in pages else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = _ReusableServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


DUAL_ATTACHMENT_WIZARD = """<!DOCTYPE html><html><body>
  <h1 id="heading">Step 1</h1>
  <form id="app">
    <div id="step-1">
      <label for="first_name">First Name</label>
      <input id="first_name" name="first_name" type="text" />
      <button type="button" data-automation-id="bottom-navigation-next-button" onclick="goStep(2)">
        Next
      </button>
    </div>
    <div id="step-2" style="display:none">
      <label for="resume">Resume</label>
      <input id="resume" name="resume" type="file" />
      <label for="cover_letter">Cover Letter</label>
      <input id="cover_letter" name="cover_letter" type="file" />
      <button type="submit" id="submit_app">Submit Application</button>
    </div>
  </form>
  <script>
    function goStep(n) {
      document.getElementById('step-1').style.display = n === 1 ? 'block' : 'none';
      document.getElementById('step-2').style.display = n === 2 ? 'block' : 'none';
      document.getElementById('heading').innerText = 'Step ' + n;
    }
    document.getElementById('app').addEventListener('submit', function(e) { e.preventDefault(); });
  </script>
</body></html>"""

VALIDATION_ERROR_WIZARD = """<!DOCTYPE html><html><body>
  <h1>Step 1</h1>
  <form id="app">
    <label for="first_name">First Name</label>
    <input id="first_name" name="first_name" type="text" />
    <button type="button" data-automation-id="bottom-navigation-next-button" onclick="showError()">
      Next
    </button>
    <div id="err" class="error-message" role="alert" style="display:none">
      Last name is required
    </div>
  </form>
  <script>
    function showError() { document.getElementById('err').style.display = 'block'; }
  </script>
</body></html>"""

LOOPING_WIZARD = """<!DOCTYPE html><html><body>
  <h1 id="heading">Step 1</h1>
  <form id="app">
    <input id="step_token" name="step_token" type="hidden" value="0" />
    <button type="button" data-automation-id="bottom-navigation-next-button" onclick="nextStep()">
      Next
    </button>
  </form>
  <script>
    let step = 1;
    function nextStep() {
      step += 1;
      document.getElementById('heading').innerText = 'Step ' + step;
      const input = document.createElement('input');
      input.type = 'text';
      input.name = 'step_' + step;
      input.id = 'step_' + step;
      document.body.appendChild(input);
    }
  </script>
</body></html>"""

LOGIN_AND_APP = """<!DOCTYPE html><html><body>
  <form id="login">
    <input type="email" name="email" />
    <input type="password" name="password" />
    <button type="submit">Sign In</button>
  </form>
  <form id="app">
    <label for="first_name">First Name</label>
    <input id="first_name" name="first_name" type="text" />
  </form>
  <script>
    document.getElementById('login').addEventListener('submit', function(e) {
      e.preventDefault();
      document.cookie = 'portal_sid=ok123; path=/';
    });
  </script>
</body></html>"""


@pytest.fixture(scope="module")
def a3_server():
    server, base_url = _start_html_server(
        {
            "/wizard.html": DUAL_ATTACHMENT_WIZARD,
            "/validation.html": VALIDATION_ERROR_WIZARD,
            "/loop.html": LOOPING_WIZARD,
            "/login.html": LOGIN_AND_APP,
        }
    )
    yield base_url
    server.shutdown()
    server.server_close()


def test_browser_filler_attaches_both_documents_with_dom_readback_and_question_audits(a3_server, tmp_path):
    resume = tmp_path / "avery_quinn_resume.pdf"
    resume.write_bytes(b"%PDF-1.4 resume")
    cover = tmp_path / "avery_quinn_cover_letter.txt"
    cover.write_text("Dear hiring manager,\n", encoding="utf-8")

    result = asyncio.run(
        fill_application_form(
            url=f"{a3_server}/wizard.html",
            answers={"first_name": "Avery"},
            files={"resume": resume, "cover_letter": cover},
            required_fields={"first_name", "resume", "cover_letter"},
            labels={"first_name": "First Name"},
            headless=True,
            headed_pause_ms=0,
            allow_multistep_advance=True,
            job_id="job-123",
            platform="workday",
            answer_sources={"first_name": "verified_profile"},
            truth_guard_statuses={"first_name": "passed"},
        )
    )
    assert result.success is True, result.error
    assert result.wizard_steps_completed == 2
    assert {record.key for record in result.files_attached} == {"resume", "cover_letter"}
    assert result.field_reports["resume"].read_back_value == "avery_quinn_resume.pdf"
    assert result.field_reports["cover_letter"].read_back_value == "avery_quinn_cover_letter.txt"
    assert result.field_reports["first_name"].wizard_step == 1
    assert result.field_reports["resume"].wizard_step == 2
    assert isinstance(result, FormFillResult)
    assert BrowserFillResult is FormFillResult

    audits = {entry["field_key"]: entry for entry in result.question_audits}
    expected_fields = {
        "job_id",
        "platform",
        "field_key",
        "question_label",
        "control_type",
        "required",
        "answer_value",
        "answer_source",
        "truth_guard_status",
        "dom_verified",
        "wizard_step",
        "error_code",
    }
    assert set(audits["first_name"]) == expected_fields
    assert audits["first_name"]["job_id"] == "job-123"
    assert audits["first_name"]["platform"] == "workday"
    assert audits["first_name"]["question_label"] == "First Name"
    assert audits["first_name"]["required"] is True
    assert audits["first_name"]["answer_source"] == "verified_profile"
    assert audits["first_name"]["truth_guard_status"] == "passed"
    assert audits["first_name"]["dom_verified"] is True
    assert audits["first_name"]["wizard_step"] == 1
    assert audits["first_name"]["error_code"] is None
    assert audits["resume"]["dom_verified"] is True
    assert audits["resume"]["wizard_step"] == 2
    assert audits["cover_letter"]["dom_verified"] is True
    assert audits["cover_letter"]["control_type"] == "file"


def test_browser_filler_detects_per_step_validation_errors(a3_server):
    result = asyncio.run(
        fill_application_form(
            url=f"{a3_server}/validation.html",
            answers={"first_name": "Avery"},
            required_fields={"first_name"},
            headless=True,
            headed_pause_ms=0,
            allow_multistep_advance=True,
        )
    )
    assert result.success is False
    assert result.wizard_steps_completed == 1
    assert result.error and "validation" in result.error.lower()
    assert any("Last name is required" in err for err in result.wizard_validation_errors)


def test_browser_filler_wizard_loop_guard_is_capped_at_ten_steps(a3_server):
    result = asyncio.run(
        fill_application_form(
            url=f"{a3_server}/loop.html",
            answers={},
            required_fields=set(),
            headless=True,
            headed_pause_ms=0,
            allow_multistep_advance=True,
            max_wizard_steps=50,
        )
    )
    assert result.wizard_steps_completed == 10
    assert result.error and "limit" in result.error.lower()


def test_browser_filler_hooks_portal_auth_manager_on_login_wall(a3_server):
    calls: list[dict] = []

    class FakePortalAuthManager:
        def __init__(self, result: PortalAuthResult) -> None:
            self.result = result

        async def ensure_authenticated_session(self, page, portal_key, target_url, profile, resume_path):
            calls.append(
                {
                    "portal_key": portal_key,
                    "target_url": target_url,
                    "url": page.url,
                    "profile": profile,
                    "resume_path": resume_path,
                }
            )
            return self.result

    ok = asyncio.run(
        fill_application_form(
            url=f"{a3_server}/login.html",
            answers={"first_name": "Avery"},
            required_fields={"first_name"},
            headless=True,
            headed_pause_ms=0,
            portal_key="rbc",
            portal_account="user@example.com",
            portal_auth_manager=FakePortalAuthManager(
                PortalAuthResult(
                    portal_key="rbc",
                    action="logged_in",
                    credential_ref_id="ref-1",
                    storage_state_path=None,
                )
            ),
            profile=SimpleNamespace(contact={"email": "user@example.com"}),
            resume_path=None,
        )
    )
    assert ok.success is True, ok.error
    assert calls and calls[0]["portal_key"] == "rbc"
    assert calls[0]["target_url"] == f"{a3_server}/login.html"

    handoff = asyncio.run(
        fill_application_form(
            url=f"{a3_server}/login.html",
            answers={"first_name": "Avery"},
            required_fields={"first_name"},
            headless=True,
            headed_pause_ms=0,
            portal_key="rbc",
            portal_account="user@example.com",
            portal_auth_manager=FakePortalAuthManager(
                PortalAuthResult(
                    portal_key="rbc",
                    action="handoff_required",
                    handoff_reason="mfa_required",
                )
            ),
            profile=SimpleNamespace(contact={"email": "user@example.com"}),
            resume_path=None,
        )
    )
    assert handoff.success is False
    assert handoff.fields_filled == 0
    assert handoff.error and "portal_auth_blocked: mfa_required" in handoff.error


def test_shared_browser_disconnect_fails_closed():
    """Shared browser crashes/disconnects (e.g. midnite Ashby) return browser_disconnected fail-closed."""
    from app.browser_filler import _is_browser_closed_error, fill_application_form

    assert _is_browser_closed_error(
        Exception("Locator.count: Target page, context or browser has been closed")
    )
    assert _is_browser_closed_error("Browser has been closed")
    assert not _is_browser_closed_error("Timeout 5000ms exceeded")

    class DeadContextBrowser:
        def is_connected(self) -> bool:
            return True

        async def new_context(self, **kwargs):
            raise RuntimeError("Target page, context or browser has been closed")

    res_init = asyncio.run(
        fill_application_form(
            url="https://jobs.ashbyhq.com/midnite/fraud-risk-payments-manager/application",
            answers={"first_name": "Avery"},
            required_fields={"first_name"},
            headless=True,
            headed_pause_ms=0,
            browser=DeadContextBrowser(),
        )
    )
    assert res_init.success is False
    assert res_init.submitted is False
    assert res_init.error and res_init.error.startswith("browser_disconnected: context_init:")

    class MidFillClosedLocator:
        async def count(self) -> int:
            raise RuntimeError("Locator.count: Target page, context or browser has been closed")

        @property
        def first(self):
            return self

        def nth(self, idx: int):
            return self

    class MidFillClosedPage:
        url = "https://jobs.ashbyhq.com/midnite/fraud-risk-payments-manager/application"
        main_frame = None
        frames = []

        async def goto(self, *args, **kwargs):
            return None

        async def wait_for_load_state(self, *args, **kwargs):
            return None

        async def wait_for_timeout(self, *args, **kwargs):
            return None

        def locator(self, selector: str):
            return MidFillClosedLocator()

        def get_by_label(self, *args, **kwargs):
            return MidFillClosedLocator()

        def get_by_placeholder(self, *args, **kwargs):
            return MidFillClosedLocator()

        async def evaluate(self, *args, **kwargs):
            return ""

    class MidFillClosedContext:
        async def add_init_script(self, *args, **kwargs):
            return None

        async def new_page(self):
            return MidFillClosedPage()

        async def close(self):
            return None

    class MidFillClosedBrowser:
        def is_connected(self) -> bool:
            return True

        async def new_context(self, **kwargs):
            return MidFillClosedContext()

    res_mid = asyncio.run(
        fill_application_form(
            url="https://jobs.ashbyhq.com/midnite/fraud-risk-payments-manager/application",
            answers={"first_name": "Avery"},
            required_fields={"first_name"},
            headless=True,
            headed_pause_ms=0,
            browser=MidFillClosedBrowser(),
        )
    )
    assert res_mid.success is False
    assert res_mid.submitted is False
    assert res_mid.error and res_mid.error.startswith("browser_disconnected:")


def test_ashby_optional_unmatched_cover_letter_does_not_fail_fill(tmp_path: Path):
    """Optional unmatched cover_letter file is skipped when required_fields excludes it, and fails when required."""
    from app.browser_filler import fill_application_form

    html_file = tmp_path / "ashby_no_cover_letter.html"
    html_file.write_text(
        """
        <html><body>
          <form>
            <label for="first_name">First Name</label>
            <input id="first_name" name="first_name" type="text" required />
            <label for="resume">Resume</label>
            <input id="resume" name="resume" type="file" required />
          </form>
        </body></html>
        """,
        encoding="utf-8",
    )
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4\n%test\n")
    cover = tmp_path / "cover.pdf"
    cover.write_bytes(b"%PDF-1.4\n%cover\n")

    # Optional cover_letter not in required_fields -> does not mark unmatched or fail
    res_opt = asyncio.run(
        fill_application_form(
            url=html_file.as_uri(),
            answers={"first_name": "Avery"},
            files={"resume": resume, "cover_letter": cover},
            required_fields={"first_name", "resume"},
            headless=True,
            headed_pause_ms=0,
        )
    )
    assert res_opt.success is True, res_opt.error
    assert "cover_letter" not in res_opt.unmatched_fields
    assert "cover_letter" not in res_opt.field_reports

    # Required cover_letter missing input -> still fails closed
    res_req = asyncio.run(
        fill_application_form(
            url=html_file.as_uri(),
            answers={"first_name": "Avery"},
            files={"resume": resume, "cover_letter": cover},
            required_fields={"first_name", "resume", "cover_letter"},
            headless=True,
            headed_pause_ms=0,
        )
    )
    assert res_req.success is False
    assert "cover_letter" in res_req.unmatched_fields
    assert res_req.field_reports["cover_letter"].error_code == "file_input_not_found"
