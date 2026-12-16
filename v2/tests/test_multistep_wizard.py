"""Tests for multi-step ATS wizard traversal, Workday data-automation-id parity, and Next-vs-Submit guards."""
from __future__ import annotations

import asyncio
import http.server
import threading

import pytest
from playwright.async_api import async_playwright

from app.browser_filler import fill_application_form
from app.submission_engine import execute_live_submission, is_wizard_next_text

WORKDAY_3_STEP_HTML = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Workday Multi-Step Application</title></head>
<body>
  <h1 id="step-heading">My Information</h1>
  <form id="wd-wizard">
    <div id="step-1" class="step-panel">
      <label for="fn">Legal First Name</label>
      <input id="fn" type="text" data-automation-id="legalNameSection_firstName" />

      <label for="ln">Legal Last Name</label>
      <input id="ln" type="text" data-automation-id="legalNameSection_lastName" />

      <label for="em">Email</label>
      <input id="em" type="email" data-automation-id="email" />

      <label for="ph">Phone</label>
      <input id="ph" type="tel" data-automation-id="phone-number" />

      <button type="button" id="btn-next-1" data-automation-id="bottom-navigation-next-button" onclick="goStep(2)">
        Save and Continue
      </button>
    </div>

    <div id="step-2" class="step-panel" style="display:none;">
      <label for="cv">Resume / CV</label>
      <input id="cv" type="file" data-automation-id="file-upload-input-ref" />

      <label for="auth">Are you legally authorized to work in Canada?</label>
      <select id="auth" data-automation-id="workAuth_authorized">
        <option value="">Select...</option>
        <option value="Yes">Yes</option>
        <option value="No">No</option>
      </select>

      <label for="spon">Will you require sponsorship?</label>
      <select id="spon" data-automation-id="workAuth_sponsorship">
        <option value="">Select...</option>
        <option value="No">No</option>
        <option value="Yes">Yes</option>
      </select>

      <button type="button" id="btn-next-2" data-automation-id="bottom-navigation-next-button" onclick="goStep(3)">
        Next
      </button>
    </div>

    <div id="step-3" class="step-panel" style="display:none;">
      <label for="agree">
        <input id="agree" type="checkbox" data-automation-id="agreementCheckbox" />
        I acknowledge and agree to the privacy terms
      </label>

      <button type="submit" id="btn-final-submit" data-automation-id="page-navigation-submit-button">
        Submit Application
      </button>
    </div>
  </form>

  <script>
    window.__submitted = false;
    function goStep(n) {
      document.querySelectorAll('.step-panel').forEach(p => p.style.display = 'none');
      document.getElementById('step-' + n).style.display = 'block';
      const titles = {1: 'My Information', 2: 'My Experience & Questions', 3: 'Review & Submit'};
      document.getElementById('step-heading').innerText = titles[n];
    }
    document.getElementById('wd-wizard').addEventListener('submit', function(e) {
      e.preventDefault();
      window.__submitted = true;
      document.body.innerHTML = `
        <div class="confirmation-banner">
          <h1>Thank you for applying!</h1>
          <p>Your application has been submitted successfully.</p>
          <p>Reference ID: WD-2026-99102</p>
        </div>
      `;
    });
  </script>
</body>
</html>
"""

STALLED_STEP_HTML = """<!DOCTYPE html>
<html>
<body>
  <h1>Step 1</h1>
  <form id="stalled-form">
    <input type="text" data-automation-id="legalNameSection_firstName" />
    <button type="button" data-automation-id="bottom-navigation-next-button" onclick="return false;">
      Save and Continue
    </button>
  </form>
</body>
</html>
"""

HTTP_STEP_1_HTML = """<!DOCTYPE html>
<html>
<body>
  <h1>Step 1: Contact</h1>
  <input type="text" name="first_name" id="first_name" />
  <input type="email" name="email" id="email" />
  <button type="button" data-automation-id="bottom-navigation-next-button" onclick="window.location.href='/step2.html'">
    Continue
  </button>
</body>
</html>
"""

HTTP_STEP_2_HTML = """<!DOCTYPE html>
<html>
<body>
  <h1>Step 2: Documents & Submit</h1>
  <form id="step2-form">
    <input type="file" name="resume" id="resume" />
    <button type="submit" id="submit_app">Submit Application</button>
  </form>
  <script>
    document.getElementById('step2-form').addEventListener('submit', function(e) {
      e.preventDefault();
      document.body.innerHTML = '<h1>Application submitted!</h1><p>Confirmation ID: HTTP-2026-4411</p>';
    });
  </script>
</body>
</html>
"""


@pytest.fixture(scope="module")
def wizard_server(tmp_path_factory):
    root = tmp_path_factory.mktemp("wizard_fixtures")
    (root / "wd_3step.html").write_text(WORKDAY_3_STEP_HTML, encoding="utf-8")
    (root / "stalled.html").write_text(STALLED_STEP_HTML, encoding="utf-8")
    (root / "step1.html").write_text(HTTP_STEP_1_HTML, encoding="utf-8")
    (root / "step2.html").write_text(HTTP_STEP_2_HTML, encoding="utf-8")

    class _Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(root), **kwargs)

        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    host, port = server.server_address
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()


def test_is_wizard_next_text_classification():
    for next_label in (
        "Save and Continue",
        "Save & Continue",
        "Next",
        "Next Step",
        "Next: Experience",
        "Continue",
        "Continue to Review",
        "Review",
        "Suivant",
        "Enregistrer et continuer",
        "Continuer",
        "Next →",
    ):
        assert is_wizard_next_text(next_label) is True, next_label

    for non_next_label in (
        "",
        "Submit",
        "Submit Application",
        "Review and Submit",
        "Save and Submit",
        "Soumettre la demande",
        "Postuler",
        "Next job",
        "Continue reading",
    ):
        assert is_wizard_next_text(non_next_label) is False, non_next_label


def test_execute_live_submission_refuses_wizard_next_button():
    async def _test():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content(
                """
                <html><body>
                  <form id="wd">
                    <input type="text" name="first_name" value="Avery" />
                    <button type="submit" data-automation-id="bottom-navigation-next-button">
                      Save and Continue
                    </button>
                  </form>
                </body></html>
                """
            )
            res = await execute_live_submission(page, allow_live_submit=True)
            assert res.success is False
            assert res.status == "failed"
            assert "wizard step button" in (res.error or "").lower()
            await browser.close()

    asyncio.run(_test())


def test_execute_live_submission_allows_workday_final_submit_label():
    async def _test():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content(
                """
                <html><body>
                  <form id="wd-final">
                    <button type="submit" data-automation-id="bottom-navigation-next-button">Submit</button>
                  </form>
                  <script>
                    document.getElementById('wd-final').addEventListener('submit', function(e) {
                      e.preventDefault();
                      document.body.innerHTML = '<h1>Thank you for applying!</h1><p>Reference ID: WD-FINAL-101</p>';
                    });
                  </script>
                </body></html>
                """
            )
            res = await execute_live_submission(page, allow_live_submit=True)
            assert res.success is True
            assert res.status == "submitted"
            assert res.candidate_id == "WD-FINAL-101"
            await browser.close()

    asyncio.run(_test())


def test_multistep_workday_wizard_dry_run_fills_all_steps_without_submitting(wizard_server, tmp_path):
    resume_file = tmp_path / "avery_quinn_cv.pdf"
    resume_file.write_bytes(b"%PDF-1.4\n%workday wizard test\n%%EOF\n")
    pre_shot = tmp_path / "pre_submit.png"

    answers = {
        "first_name": "Avery",
        "last_name": "Quinn",
        "email": "avery.quinn@example.com",
        "phone": "+1 613 555 0142",
        "authorized_to_work": "Yes",
        "require_sponsorship": "No",
        "terms_agreement": True,
    }
    required = ["first_name", "last_name", "email", "authorized_to_work", "require_sponsorship", "terms_agreement", "resume"]

    result = asyncio.run(
        fill_application_form(
            url=f"{wizard_server}/wd_3step.html",
            answers=answers,
            files={"resume": resume_file},
            required_fields=required,
            screenshot_path=pre_shot,
            headless=True,
            headed_pause_ms=0,
            allow_live_submit=False,
            allow_multistep_advance=True,
        )
    )

    assert result.success is True
    assert result.submitted is False
    assert result.wizard_steps_completed == 3
    assert result.unmatched_fields == []
    assert result.field_reports["first_name"].read_back_value == "Avery"
    assert result.field_reports["last_name"].read_back_value == "Quinn"
    assert result.field_reports["email"].read_back_value == "avery.quinn@example.com"
    assert result.field_reports["authorized_to_work"].read_back_value == "Yes"
    assert result.field_reports["require_sponsorship"].read_back_value == "No"
    assert result.field_reports["terms_agreement"].read_back_value is True
    assert len(result.files_attached) == 1
    assert result.files_attached[0].file_name == "avery_quinn_cv.pdf"
    assert pre_shot.is_file()
    assert result.screenshot_sha256 is not None


def test_multistep_workday_wizard_live_submission_completes_all_steps(wizard_server, tmp_path):
    resume_file = tmp_path / "avery_quinn_cv.pdf"
    resume_file.write_bytes(b"%PDF-1.4\n%workday live wizard test\n%%EOF\n")
    pre_shot = tmp_path / "pre_submit.png"
    post_shot = tmp_path / "post_submit.png"

    answers = {
        "first_name": "Avery",
        "last_name": "Quinn",
        "email": "avery.quinn@example.com",
        "phone": "+1 613 555 0142",
        "authorized_to_work": "Yes",
        "require_sponsorship": "No",
        "terms_agreement": True,
    }
    required = ["first_name", "last_name", "email", "authorized_to_work", "require_sponsorship", "terms_agreement", "resume"]

    result = asyncio.run(
        fill_application_form(
            url=f"{wizard_server}/wd_3step.html",
            answers=answers,
            files={"resume": resume_file},
            required_fields=required,
            screenshot_path=pre_shot,
            post_submit_screenshot_path=post_shot,
            headless=True,
            headed_pause_ms=0,
            allow_live_submit=True,
        )
    )

    assert result.success is True
    assert result.submitted is True
    assert result.wizard_steps_completed == 3
    assert result.candidate_id == "WD-2026-99102"
    assert "Thank you for applying" in (result.confirmation_text or "")
    assert pre_shot.is_file()
    assert post_shot.is_file()
    assert result.post_submit_screenshot_sha256 is not None


def test_default_dry_run_does_not_advance_multistep_wizard(wizard_server):
    result = asyncio.run(
        fill_application_form(
            url=f"{wizard_server}/wd_3step.html",
            answers={"first_name": "Avery", "authorized_to_work": "Yes"},
            required_fields=["first_name", "authorized_to_work"],
            headless=True,
            headed_pause_ms=0,
            allow_live_submit=False,
        )
    )

    assert result.wizard_steps_completed == 1
    assert result.submitted is False
    assert result.field_reports["first_name"].matched is True
    assert "authorized_to_work" in result.unmatched_fields


def test_stalled_wizard_step_stops_cleanly(wizard_server):
    result = asyncio.run(
        fill_application_form(
            url=f"{wizard_server}/stalled.html",
            answers={"first_name": "Avery"},
            headless=True,
            headed_pause_ms=0,
            allow_live_submit=False,
            allow_multistep_advance=True,
        )
    )

    assert result.wizard_steps_completed == 1
    assert "did not advance" in (result.error or "").lower()


def test_multipage_http_navigation_wizard_submits_with_upload_origin_check(wizard_server, tmp_path):
    resume_file = tmp_path / "avery_http_cv.pdf"
    resume_file.write_bytes(b"%PDF-1.4\n%http multipage wizard\n%%EOF\n")

    result = asyncio.run(
        fill_application_form(
            url=f"{wizard_server}/step1.html",
            answers={"first_name": "Avery", "email": "avery@example.com"},
            files={"resume": resume_file},
            required_fields=["first_name", "email", "resume"],
            headless=True,
            headed_pause_ms=0,
            allow_live_submit=True,
        )
    )

    assert result.success is True
    assert result.submitted is True
    assert result.wizard_steps_completed == 2
    assert result.candidate_id == "HTTP-2026-4411"
    assert len(result.files_attached) == 1


def test_workday_container_wrapped_automation_ids_and_radios(tmp_path):
    html_file = tmp_path / "wd_wrapped.html"
    html_file.write_text(
        """<!DOCTYPE html>
<html>
<body>
  <form id="wd-wrapped">
    <div id="step-1" class="step-panel">
      <div data-automation-id="legalNameSection_firstName">
        <input type="text" />
      </div>
      <div data-automation-id="workAuth_authorized">
        <label><input type="radio" name="auth_q" value="Yes" /> Yes</label>
        <label><input type="radio" name="auth_q" value="No" /> No</label>
      </div>
      <button type="button" data-automation-id="bottom-navigation-next-button" onclick="document.getElementById('step-1').style.display='none';document.getElementById('step-2').style.display='block';">
        Save and Continue
      </button>
    </div>
    <div id="step-2" class="step-panel" style="display:none;">
      <div data-automation-id="agreementCheckbox">
        <input type="checkbox" />
      </div>
      <button type="submit" data-automation-id="bottom-navigation-next-button">Submit</button>
    </div>
  </form>
  <script>
    document.getElementById('wd-wrapped').addEventListener('submit', function(e) {
      e.preventDefault();
      document.body.innerHTML = '<h1>Application submitted!</h1><p>Reference ID: WD-WRAP-77</p>';
    });
  </script>
</body>
</html>""",
        encoding="utf-8",
    )

    result = asyncio.run(
        fill_application_form(
            url=f"file://{html_file}",
            answers={
                "first_name": "Avery",
                "authorized_to_work": "Yes",
                "terms_agreement": True,
            },
            required_fields=["first_name", "authorized_to_work", "terms_agreement"],
            headless=True,
            headed_pause_ms=0,
            allow_live_submit=True,
        )
    )

    assert result.success is True
    assert result.submitted is True
    assert result.wizard_steps_completed == 2
    assert result.candidate_id == "WD-WRAP-77"
    assert result.field_reports["first_name"].read_back_value == "Avery"
    assert result.field_reports["authorized_to_work"].read_back_value is True
    assert result.field_reports["terms_agreement"].read_back_value is True
