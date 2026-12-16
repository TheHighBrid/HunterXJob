import asyncio
import http.server
import threading
from pathlib import Path

import pytest

from app.browser_filler import fill_application_form

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class _FixtureHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(FIXTURES_DIR), **kwargs)

    def log_message(self, format, *args):  # pylint: disable=redefined-builtin
        # Silence standard server logging
        pass


@pytest.fixture(scope="module")
def fixture_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
    host, port = server.server_address
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://{host}:{port}"
    server.shutdown()
    server.server_close()


def test_browser_filler_fills_all_fields_and_attaches_file(fixture_server, tmp_path):
    # Create a dummy resume PDF
    resume_file = tmp_path / "john_doe_resume.pdf"
    resume_file.write_bytes(b"%PDF-1.4 dummy pdf content for testing")

    url = f"{fixture_server}/sample_form.html"
    answers = {
        "first_name": "John",
        "last_name": "Doe",
        "email": "john.doe@example.com",
        "phone": "+1-555-0199",
        "cover_letter": "I am deeply interested in this software engineering opportunity.",
        "work_authorization": "Authorized to work in Canada",
    }
    files = {
        "resume": resume_file,
    }
    labels = {
        "work_authorization": "Work authorization",
    }
    screenshot = tmp_path / "screenshot.png"
    trace = tmp_path / "trace.zip"

    result = asyncio.run(
        fill_application_form(
            url=url,
            answers=answers,
            files=files,
            labels=labels,
            screenshot_path=screenshot,
            trace_path=trace,
            headless=True,
        )
    )

    assert result.success is True
    assert result.fields_attempted == 7
    assert result.fields_filled == 7
    assert len(result.unmatched_fields) == 0

    # Verify individual field reports
    assert result.field_reports["first_name"].read_back_value == "John"
    assert result.field_reports["last_name"].read_back_value == "Doe"
    assert result.field_reports["email"].read_back_value == "john.doe@example.com"
    assert result.field_reports["phone"].read_back_value == "+1-555-0199"
    assert "software engineering" in result.field_reports["cover_letter"].read_back_value
    assert result.field_reports["work_authorization"].read_back_value == "Authorized to work in Canada"

    # Verify file attachment
    assert len(result.files_attached) == 1
    assert result.files_attached[0].file_name == "john_doe_resume.pdf"
    assert result.files_attached[0].bytes == len(b"%PDF-1.4 dummy pdf content for testing")

    # Verify screenshot and trace
    assert screenshot.is_file()
    assert result.screenshot_sha256 is not None
    assert trace.is_file()
    assert result.trace_sha256 is not None


def test_browser_filler_handles_missing_fields(fixture_server, tmp_path):
    url = f"{fixture_server}/sample_form.html"
    answers = {
        "first_name": "Alice",
        "non_existent_field_xyz": "Some value",
    }

    result = asyncio.run(
        fill_application_form(
            url=url,
            answers=answers,
            headless=True,
        )
    )

    assert result.success is False
    assert result.fields_attempted == 2
    assert result.fields_filled == 1
    assert "non_existent_field_xyz" in result.unmatched_fields
    assert result.field_reports["first_name"].matched is True
    assert result.field_reports["non_existent_field_xyz"].matched is False
    assert "Could not locate" in (result.field_reports["non_existent_field_xyz"].error or "")


def test_browser_filler_handles_dropdown_fuzzy_matching(fixture_server, tmp_path):
    url = f"{fixture_server}/sample_form.html"
    answers = {
        "first_name": "Bob",
        # Substring of "Authorized to work in Canada"
        "work_authorization": "Canada",
    }

    result = asyncio.run(
        fill_application_form(
            url=url,
            answers=answers,
            headless=True,
        )
    )

    assert result.field_reports["work_authorization"].matched is True
    assert result.field_reports["work_authorization"].read_back_value == "Authorized to work in Canada"


def test_browser_filler_fills_lever_fixture(fixture_server, tmp_path):
    resume_file = tmp_path / "jane_doe_cv.pdf"
    resume_file.write_bytes(b"%PDF-1.4 dummy cv for lever test")

    url = f"{fixture_server}/ats/lever_apply.html"
    answers = {
        "name": "Jane Doe",
        "email": "jane.doe@example.com",
        "phone": "+1-555-9876",
        "org": "Acme Software Inc",
        "urls[LinkedIn]": "https://linkedin.com/in/janedoe",
    }
    files = {
        "resume": resume_file,
    }

    result = asyncio.run(
        fill_application_form(
            url=url,
            answers=answers,
            files=files,
            headless=True,
        )
    )

    assert result.success is True
    assert result.field_reports["name"].read_back_value == "Jane Doe"
    assert result.field_reports["email"].read_back_value == "jane.doe@example.com"
    assert result.field_reports["phone"].read_back_value == "+1-555-9876"
    assert result.field_reports["org"].read_back_value == "Acme Software Inc"
    assert result.field_reports["urls[LinkedIn]"].read_back_value == "https://linkedin.com/in/janedoe"
    assert len(result.files_attached) == 1
    assert result.files_attached[0].file_name == "jane_doe_cv.pdf"



def test_browser_filler_enforces_dom_constraints(fixture_server):
    url = f"{fixture_server}/constraints_form.html"
    answers = {
        # String exceeding 40 chars -> should be truncated <= 40 chars
        "short_answer": "This is an overly verbose answer that definitely exceeds forty characters in total length",
        # String shorter than 80 chars -> should be expanded to >= 80 chars
        "long_narrative": "Excited to apply.",
        # Bilingual boolean match ("Yes" matching "Oui, j'accepte les conditions")
        "french_consent": "Yes",
        # Checkbox boolean
        "remote_ready": "Yes",
    }
    labels = {
        "short_answer": "Brief Summary (Max 40 chars)",
        "long_narrative": "Detailed Motivation (Min 80 chars)",
    }

    result = asyncio.run(
        fill_application_form(
            url=url,
            answers=answers,
            labels=labels,
            headless=True,
        )
    )

    assert result.success is True
    # 1. Check truncation
    short_read = result.field_reports["short_answer"].read_back_value
    assert len(short_read) <= 40
    assert result.field_reports["short_answer"].matched is True

    # 2. Check expansion
    long_read = result.field_reports["long_narrative"].read_back_value
    assert len(long_read) >= 80
    assert result.field_reports["long_narrative"].matched is True

    # 3. Check dropdown match
    assert result.field_reports["french_consent"].matched is True
    assert "j'accepte" in result.field_reports["french_consent"].read_back_value

    # 4. Check checkbox
    assert result.field_reports["remote_ready"].read_back_value is True


def test_runtime_hot_reload_promoted_champion_selectors(fixture_server, tmp_path):
    """Verify runtime hot-reloading of promoted champion selectors without daemon restart."""
    from playwright.async_api import async_playwright

    from app.browser_filler import _fill_input_by_heuristics

    url = f"{fixture_server}/sample_form.html"

    async def run_test():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.goto(url)

            # 1. Custom promoted champion selector override
            custom_harness = {
                "selectors": {
                    "first_name": ["input#first_name", "input[name='first_name']"],
                    "custom_test_key": ["#email"],
                },
                "answer_policies": {
                    "bilingual": "Bilingual / Bilingue",
                },
            }

            # 2. Execute _fill_input_by_heuristics with champion harness
            report = await _fill_input_by_heuristics(
                page=page,
                key="first_name",
                value="PromotedMoe",
                harness=custom_harness,
            )
            assert report.matched is True
            assert report.read_back_value == "PromotedMoe"
            assert report.selector_used == "champion:input#first_name"

            # 3. Custom key targeting #email via promoted champion override
            report_custom = await _fill_input_by_heuristics(
                page=page,
                key="custom_test_key",
                value="moe.alem@example.com",
                harness=custom_harness,
            )
            assert report_custom.matched is True
            assert report_custom.read_back_value == "moe.alem@example.com"
            assert report_custom.selector_used == "champion:#email"

            await browser.close()

    asyncio.run(run_test())


def test_file_alias_does_not_block_live_submit(fixture_server, tmp_path):
    """Ensure _systemfield_resume alongside attached files[resume] never blocks allow_live_submit."""
    from app.submission_engine import SubmissionResult

    resume_pdf = tmp_path / "resume.pdf"
    resume_pdf.write_bytes(b"%PDF-1.4\n%test\n%%EOF\n")

    async def fake_submit(**kwargs):
        return SubmissionResult(
            success=True,
            status="submitted",
            confirmation_text="Submitted ok",
            final_url=f"{fixture_server}/sample_form.html",
        )

    result = asyncio.run(
        fill_application_form(
            url=f"{fixture_server}/sample_form.html",
            answers={"first_name": "Avery", "email": "avery@example.com", "_systemfield_resume": str(tmp_path / "stale.pdf")},
            files={"resume": resume_pdf},
            required_fields=["first_name", "email"],
            headless=True,
            headed_pause_ms=0,
            allow_live_submit=True,
            live_submit_fn=fake_submit,
        )
    )
    assert result.submitted is True
    assert result.success is True
    assert "_systemfield_resume" not in result.unmatched_fields
    assert len(result.files_attached) == 1


def test_fill_input_by_heuristics_returns_report_for_file_input(tmp_path):
    """File inputs matched by _fill_input_by_heuristics return a FieldFillReport instead of None."""
    from playwright.async_api import async_playwright

    from app.browser_filler import _fill_input_by_heuristics

    async def run_test():
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("<form><input type='file' name='resume' id='resume' /></form>")
            report = await _fill_input_by_heuristics(
                page=page,
                key="resume",
                value=str(tmp_path / "resume.pdf"),
                label="Resume",
            )
            assert report is not None
            assert report.key == "resume"
            assert report.control_type == "file"
            assert report.matched is False
            assert "files parameter" in (report.error or "")
            await browser.close()

    asyncio.run(run_test())


def test_browser_filler_blocks_private_and_metadata_ssrf_urls():
    """Initial private/reserved/metadata/plaintext-remote URLs fail closed before browser launch."""
    for bad_url in (
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.1/apply",
        "https://metadata.google.internal/computeMetadata/v1/",
        "http://192.168.1.10/apply",
        "https://[::ffff:127.0.0.1]/apply",
    ):
        res = asyncio.run(
            fill_application_form(
                url=bad_url,
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
                headed_pause_ms=0,
            )
        )
        assert res.success is False
        assert res.error and res.error.startswith("navigation_origin_blocked:")


def test_browser_filler_route_guard_blocks_cross_loopback_subresources_and_navigations():
    """Playwright context.route aborts cross-origin loopback/private subresources and redirects."""
    forbidden_hits: list[str] = []

    class ForbiddenHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            return

        def do_GET(self):
            forbidden_hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"secret")

    forbidden_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ForbiddenHandler)
    forbidden_port = forbidden_srv.server_address[1]
    threading.Thread(target=forbidden_srv.serve_forever, daemon=True).start()

    class FixtureHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # pylint: disable=redefined-builtin
            return

        def do_GET(self):
            if self.path == "/form":
                body = f"""<!doctype html><html><body>
                  <img src="http://127.0.0.1:{forbidden_port}/beacon.png" />
                  <form>
                    <input name="first_name" type="text" />
                  </form>
                  <script>
                    fetch("http://127.0.0.1:{forbidden_port}/exfil").catch(() => {{}});
                  </script>
                </body></html>""".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/redirect-secret":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{forbidden_port}/steal")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        res_form = asyncio.run(
            fill_application_form(
                url=f"{base}/form",
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
                headed_pause_ms=0,
            )
        )
        assert res_form.success is True
        assert forbidden_hits == []

        res_redir = asyncio.run(
            fill_application_form(
                url=f"{base}/redirect-secret",
                answers={"first_name": "Jane"},
                required_fields={"first_name"},
                headless=True,
                headed_pause_ms=0,
            )
        )
        assert res_redir.success is False
        assert res_redir.error and res_redir.error.startswith("navigation_origin_blocked:")
        assert forbidden_hits == []
    finally:
        srv.shutdown()
        srv.server_close()
        forbidden_srv.shutdown()
        forbidden_srv.server_close()


def test_trusted_origins_for_target_includes_portal_origins_and_isolates_loopback():
    from app.browser_filler import _trusted_origins_for_target

    is_loopback, expected, allowed = _trusted_origins_for_target(
        "https://jobs.rbc.com/ca/en/job/R-123",
        portal_key="rbc",
    )
    assert is_loopback is False
    assert expected == "https://jobs.rbc.com"
    assert "https://jobs.rbc.com" in allowed
    assert "https://rbc.wd3.myworkdayjobs.com" in allowed
    assert "https://evil.example" not in allowed

    is_lb, lb_expected, lb_allowed = _trusted_origins_for_target(
        "http://127.0.0.1:8123/apply",
        portal_key="rbc",
    )
    assert is_lb is True
    assert lb_expected == "http://127.0.0.1:8123"
    assert lb_allowed == ["http://127.0.0.1:8123"]


def test_browser_filler_and_local_ai_reject_symlinks_oversized_and_bad_json(fixture_server, tmp_path, monkeypatch):
    import httpx

    from app.ai import AIError, LocalAI
    from app.browser_filler import _file_record
    from app.config import Settings

    real_file = tmp_path / "secret.txt"
    real_file.write_text("secret", encoding="utf-8")
    sym_resume = tmp_path / "resume_link.pdf"
    sym_resume.symlink_to(real_file)

    with pytest.raises(ValueError, match="symlink"):
        _file_record(sym_resume, "resume")

    sym_trace = tmp_path / "trace_link.zip"
    sym_trace.symlink_to(real_file)
    res_trace = asyncio.run(
        fill_application_form(
            url=f"{fixture_server}/sample_form.html",
            answers={"first_name": "Jane"},
            trace_path=sym_trace,
            headless=True,
        )
    )
    assert res_trace.success is False
    assert "symlink" in (res_trace.error or "")

    res_attach = asyncio.run(
        fill_application_form(
            url=f"{fixture_server}/sample_form.html",
            answers={"first_name": "Jane"},
            files={"resume": sym_resume},
            headless=True,
            headed_pause_ms=0,
        )
    )
    assert res_attach.success is False
    assert "resume" in res_attach.unmatched_fields
    assert res_attach.files_attached == []

    ai = LocalAI(Settings(_env_file=None, ollama_base_url="http://127.0.0.1:11434", ai_max_retries=0))
    monkeypatch.setattr(
        httpx,
        "post",
        lambda *a, **kw: httpx.Response(
            200,
            request=httpx.Request("POST", "http://127.0.0.1:11434/api/generate"),
            content=b'{"response": "' + b"a" * 2_000_010 + b'"}',
        ),
    )
    with pytest.raises(AIError, match="maximum size"):
        ai.generate("hi")

    monkeypatch.setattr(
        httpx,
        "post",
        lambda *a, **kw: httpx.Response(
            200,
            request=httpx.Request("POST", "http://127.0.0.1:11434/api/generate"),
            json={"response": '["not", "an", "object"]'},
        ),
    )
    with pytest.raises(AIError, match="non-object"):
        ai.evaluate_job("resume", "job")
