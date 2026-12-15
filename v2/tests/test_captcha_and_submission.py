import asyncio

from playwright.async_api import async_playwright

from app import submission_engine
from app.captcha_bridge import CaptchaChallenge, MockCaptchaSolver, detect_captcha, inject_captcha_token
from app.evidence import record_evidence
from app.models import Application, Job, PipelineStage
from app.submission_engine import execute_live_submission
from tests.profile_helpers import memory_db


def test_captcha_detection_and_token_injection():
    async def _test():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()

            # HTML with reCAPTCHA widget
            await page.set_content("""
            <html>
            <body>
              <form id="apply">
                <input name="email" value="test@example.com">
                <div class="g-recaptcha" data-sitekey="6Le-test-sitekey-xyz123"></div>
                <textarea name="g-recaptcha-response" id="g-recaptcha-response" style="display:none;"></textarea>
              </form>
            </body>
            </html>
            """)

            # 1. Detect CAPTCHA
            challenge = await detect_captcha(page)
            assert challenge.detected is True
            assert challenge.captcha_type == "recaptcha"
            assert challenge.sitekey == "6Le-test-sitekey-xyz123"
            assert challenge.resolved is False

            # 2. Solve and inject
            solver = MockCaptchaSolver(token="dummy-recaptcha-response-token-999")  # noqa: S106  # nosec B106
            token = await solver.solve(challenge.captcha_type, challenge.sitekey, page.url)
            assert token == "dummy-recaptcha-response-token-999"  # noqa: S105  # nosec B105

            injected = await inject_captcha_token(page, challenge, token)
            assert injected is True
            assert challenge.resolved is True

            # 3. Verify DOM has the token
            updated_challenge = await detect_captcha(page)
            assert updated_challenge.resolved is True
            assert updated_challenge.response_token == "dummy-recaptcha-response-token-999"  # noqa: S105  # nosec B105

            await browser.close()

    asyncio.run(_test())


def test_live_submission_dry_run_prevention():
    async def _test():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()

            await page.set_content("""
            <html><body>
              <form id="apply">
                <input name="first_name" value="Alex">
                <button type="submit" id="submit_app">Submit Application</button>
              </form>
            </body></html>
            """)

            # When allow_live_submit=False, submit button is never clicked
            result = await execute_live_submission(page, allow_live_submit=False)
            assert result.status == "dry_run_prevented"
            assert result.success is False
            assert "locked" in (result.error or "")

            await browser.close()

    asyncio.run(_test())


def test_live_submission_blocked_by_unresolved_captcha():
    async def _test():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()

            await page.set_content("""
            <html><body>
              <form id="apply">
                <div class="g-recaptcha" data-sitekey="test-sitekey"></div>
                <textarea name="g-recaptcha-response"></textarea>
                <button type="submit" id="submit_app">Submit Application</button>
              </form>
            </body></html>
            """)

            # No solver provided: fails closed
            result = await execute_live_submission(page, allow_live_submit=True, captcha_solver=None)
            assert result.status == "blocked"
            assert result.success is False
            assert result.captcha_detected is True
            assert result.captcha_resolved is False

            await browser.close()

    asyncio.run(_test())


def test_live_submission_executes_and_verifies_confirmation(tmp_path):
    async def _test():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()

            screenshot_path = tmp_path / "post_submit_proof.png"

            # Application page with submit handler that displays confirmation
            await page.set_content("""
            <html><body>
              <form id="job-app">
                <input name="full_name" value="Taylor Swift">
                <div class="g-recaptcha" data-sitekey="sitekey-123"></div>
                <textarea name="g-recaptcha-response"></textarea>
                <button type="submit" id="submit_app">Submit Application</button>
              </form>
              <script>
                document.getElementById('job-app').addEventListener('submit', function(e) {
                  e.preventDefault();
                  document.body.innerHTML = `
                    <div class="confirmation-container">
                      <h1>Thank you for applying!</h1>
                      <p>Your application has been submitted successfully to the recruiting team.</p>
                      <p class="ref-num">Reference ID: APP-2026-X78910</p>
                    </div>
                  `;
                });
              </script>
            </body></html>
            """)

            solver = MockCaptchaSolver(token="valid-token-777")  # noqa: S106  # nosec B106

            result = await execute_live_submission(
                page,
                allow_live_submit=True,
                captcha_solver=solver,
                screenshot_path=screenshot_path,
            )

            assert result.status == "submitted"
            assert result.success is True
            assert result.captcha_detected is True
            assert result.captcha_resolved is True
            assert result.candidate_id == "APP-2026-X78910"
            assert "Thank you for applying" in (result.confirmation_text or "")
            assert screenshot_path.is_file()
            assert result.screenshot_sha256 is not None

            await browser.close()

    asyncio.run(_test())


def test_submission_evidence_ledger_integration():
    db = memory_db()
    job = Job(
        id="greenhouse:test:101",
        source="greenhouse",
        external_id="101",
        title="Lead Engineer",
        company="NovaCorp",
        url="https://boards.greenhouse.io/novacorp/jobs/101",
        stage=PipelineStage.ready_to_apply.value,
    )
    db.add(job)
    app = Application(id="app-101", job_id=job.id, stage=PipelineStage.ready_to_apply.value, adapter_name="greenhouse")
    db.add(app)
    db.commit()

    # Record real submission evidence
    evidence = record_evidence(
        db,
        app,
        kind="submission",
        confirmation_text="Thank you for applying! Your application has been submitted. Ref: APP-987654",
        candidate_id="APP-987654",
        final_url="https://boards.greenhouse.io/novacorp/jobs/101/confirmation",
        payload={"job_id": job.id, "applicant": "Test Applicant"},
    )

    assert evidence.kind == "submission"
    assert evidence.sufficient is True
    assert evidence.candidate_id == "APP-987654"
    assert app.stage == PipelineStage.submitted.value


def test_cloud_captcha_solver_protocol_and_live_submission(monkeypatch, tmp_path):
    """CloudCaptchaSolver implements CaptchaSolver.solve(type, sitekey, url) and works in execute_live_submission."""
    import httpx

    from app.captcha_bridge import CaptchaChallenge, CloudCaptchaSolver

    requests_seen = []

    class _FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            self.poll_count = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):
            requests_seen.append((url, json))
            if url.endswith("/createTask"):
                return _FakeResp({"errorId": 0, "taskId": "task-999"})
            self.poll_count += 1
            if self.poll_count == 1:
                return _FakeResp({"errorId": 0, "status": "processing"})
            return _FakeResp({
                "errorId": 0,
                "status": "ready",
                "solution": {"gRecaptchaResponse": "cloud-solved-token-42"},
            })

    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    solver_2cap = CloudCaptchaSolver(api_key="key-2cap", provider="2captcha", poll_interval_seconds=0.0)
    assert solver_2cap.base_url == "https://api.2captcha.com"
    solver_cap = CloudCaptchaSolver(api_key="key-cap", provider="capsolver", poll_interval_seconds=0.0)
    assert solver_cap.base_url == "https://api.capsolver.com"

    # Protocol call: solve(captcha_type, sitekey, page_url)
    turnstile_tok = asyncio.run(solver_2cap.solve("turnstile", "ts-sitekey", "https://example.com/apply"))
    assert turnstile_tok == "cloud-solved-token-42"
    assert requests_seen[0][1]["task"]["type"] == "TurnstileTaskProxyless"

    # CapSolver uses AntiTurnstileTaskProxyLess
    cap_tok = asyncio.run(solver_cap.solve("turnstile", "ts-sitekey", "https://example.com/apply"))
    assert cap_tok == "cloud-solved-token-42"
    assert any(req[1]["task"]["type"] == "AntiTurnstileTaskProxyLess" for req in requests_seen if "task" in req[1])

    # Backward-compatible CaptchaChallenge call
    compat_tok = asyncio.run(
        solver_2cap.solve(CaptchaChallenge(detected=True, captcha_type="hcaptcha", sitekey="hc-key"), "https://example.com/apply")
    )
    assert compat_tok == "cloud-solved-token-42"

    # End-to-end execute_live_submission with CloudCaptchaSolver
    async def _run_submit():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("""
            <html><body>
              <form id="job-app">
                <div class="g-recaptcha" data-sitekey="sitekey-cloud-1"></div>
                <textarea name="g-recaptcha-response"></textarea>
                <button type="submit" id="submit_app">Submit Application</button>
              </form>
              <script>
                document.getElementById('job-app').addEventListener('submit', function(e) {
                  e.preventDefault();
                  const tok = document.querySelector('[name="g-recaptcha-response"]').value;
                  document.body.innerHTML = tok === 'cloud-solved-token-42'
                    ? '<h1>Thank you for applying!</h1><p>Reference ID: CLOUD-2026-88</p>'
                    : '<h1>Missing CAPTCHA</h1>';
                });
              </script>
            </body></html>
            """)
            res = await execute_live_submission(
                page,
                allow_live_submit=True,
                captcha_solver=solver_2cap,
                screenshot_path=tmp_path / "cloud_post_submit.png",
            )
            await browser.close()
            return res

    sub_res = asyncio.run(_run_submit())
    assert sub_res.status == "submitted"
    assert sub_res.success is True
    assert sub_res.captcha_detected is True
    assert sub_res.captcha_resolved is True
    assert sub_res.candidate_id == "CLOUD-2026-88"


def test_inject_captcha_token_rejects_empty_token():
    from app.captcha_bridge import CaptchaChallenge

    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("<textarea name='g-recaptcha-response'></textarea>")
            challenge = CaptchaChallenge(detected=True, captcha_type="recaptcha", sitekey="k")
            assert await inject_captcha_token(page, challenge, "") is False
            assert await inject_captcha_token(page, challenge, "   ") is False
            assert challenge.resolved is False
            await browser.close()

    asyncio.run(_run())


def test_live_submission_ignores_pre_existing_posting_markers_and_req_id():
    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("""
            <html><body>
              <div class="job-header">
                <p>Thank you for your interest in joining Acme Corp!</p>
                <p>Reference ID: REQ-2026-99</p>
              </div>
              <form id="job-app">
                <input name="email" required value="">
                <button type="submit" id="submit_app">Submit Application</button>
              </form>
              <script>
                document.getElementById('job-app').addEventListener('submit', function(e) {
                  e.preventDefault();
                  // Validation failed: stays on the exact same form without confirmation
                });
              </script>
            </body></html>
            """)
            res = await execute_live_submission(page, allow_live_submit=True, timeout_ms=1000)
            assert res.status == "submission_uncertain"
            assert res.success is False
            assert res.candidate_id is None
            await browser.close()

    asyncio.run(_run())


def test_locate_final_submit_button_skips_empty_workday_next_and_apply_with_buttons():
    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("""
            <html><body>
              <button type="button" id="li-btn" onclick="window.__clicked='li'">Apply with LinkedIn</button>
              <form id="wd-next">
                <button type="submit" data-automation-id="bottom-navigation-next-button" onclick="window.__clicked='next'"></button>
              </form>
            </body></html>
            """)
            res = await execute_live_submission(page, allow_live_submit=True, timeout_ms=1000)
            assert res.status == "failed"
            assert res.success is False
            assert await page.evaluate("() => window.__clicked || null") is None
            await browser.close()

    asyncio.run(_run())


def test_cloud_captcha_solver_rejects_unsafe_base_url_and_page_url():
    import pytest

    from app.captcha_bridge import CloudCaptchaSolver
    from app.redirect_validator import RedirectOriginError

    for bad_base in (
        "http://169.254.169.254/latest",
        "http://api.2captcha.com",
        "https://user:pass@api.2captcha.com",
        "file:///etc/passwd",
    ):
        with pytest.raises(RedirectOriginError):
            CloudCaptchaSolver(api_key="test-key", base_url=bad_base)

    solver = CloudCaptchaSolver(api_key="test-key", provider="2captcha")
    assert asyncio.run(solver.solve("recaptcha", "sitekey", "file:///etc/passwd")) is None
    assert asyncio.run(solver.solve("recaptcha", "sitekey", "javascript:alert(1)")) is None
    assert asyncio.run(solver.solve("recaptcha", "sitekey", "https://user:pass@example.com/apply")) is None
    assert asyncio.run(solver.solve("recaptcha", "sitekey", "http://169.254.169.254/latest/meta-data")) is None
    assert asyncio.run(solver.solve("recaptcha", "sitekey", "https://10.0.0.1/apply")) is None
    assert asyncio.run(solver.solve("recaptcha", "sitekey", "https://192.168.1.50/apply")) is None


def test_inject_captcha_token_rejects_unsafe_selector_and_avoids_html_execution():
    from app.captcha_bridge import CaptchaChallenge

    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("<div id='captcha-box'></div><textarea name='g-recaptcha-response'></textarea>")

            bad_challenge = CaptchaChallenge(
                detected=True,
                captcha_type="recaptcha",
                sitekey="k",
                selector='div, [name="g-recaptcha-response"]',
            )
            assert await inject_captcha_token(page, bad_challenge, "tok-123") is False
            assert bad_challenge.resolved is False

            div_challenge = CaptchaChallenge(
                detected=True,
                captcha_type="recaptcha",
                sitekey="k",
                selector="#captcha-box",
            )
            payload = '<img src=x onerror="window.__xss=1">'
            assert await inject_captcha_token(page, div_challenge, payload) is True
            assert await page.evaluate("() => window.__xss || null") is None
            assert await page.evaluate("() => document.getElementById('captcha-box').childElementCount") == 0
            assert await page.evaluate("() => document.getElementById('captcha-box').textContent") == payload
            await browser.close()

    asyncio.run(_run())


def test_live_submission_dry_run_skips_captcha_solver():
    class _ForbiddenSolver:
        def __init__(self):
            self.calls = 0

        async def solve(self, captcha_type, sitekey, url):
            self.calls += 1
            return "should-never-be-called"

    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("""
            <html><body>
              <form id="apply">
                <div class="g-recaptcha" data-sitekey="sitekey-paid"></div>
                <textarea name="g-recaptcha-response"></textarea>
                <button type="submit" id="submit_app">Submit Application</button>
              </form>
            </body></html>
            """)
            solver = _ForbiddenSolver()
            res = await execute_live_submission(page, allow_live_submit=False, captcha_solver=solver)
            assert res.status == "dry_run_prevented"
            assert res.success is False
            assert solver.calls == 0
            await browser.close()

    asyncio.run(_run())


def test_live_submission_preserves_submitted_on_screenshot_error_and_records_trace(tmp_path):
    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            trace_file = tmp_path / "trace.zip"
            trace_file.write_bytes(b"trace-content-123")
            real_target = tmp_path / "real.png"
            real_target.write_bytes(b"original")
            symlink_shot = tmp_path / "symlink_shot.png"
            symlink_shot.symlink_to(real_target)

            await page.set_content("""
            <html><body>
              <form id="job-app">
                <button type="submit" id="submit_app">Submit Application</button>
              </form>
              <script>
                document.getElementById('job-app').addEventListener('submit', function(e) {
                  e.preventDefault();
                  document.body.innerHTML = '<h1>Thank you for applying!</h1><p>Reference ID: TRACE-2026-1</p>';
                });
              </script>
            </body></html>
            """)
            res = await execute_live_submission(
                page,
                allow_live_submit=True,
                screenshot_path=symlink_shot,
                trace_path=trace_file,
                timeout_ms=2000,
            )
            assert res.status == "submitted"
            assert res.success is True
            assert res.candidate_id == "TRACE-2026-1"
            assert res.screenshot_path is None
            assert res.screenshot_sha256 is None
            assert real_target.read_bytes() == b"original"
            assert res.trace_path == str(trace_file)
            assert res.trace_sha256 is not None
            await browser.close()

    asyncio.run(_run())


def test_live_submission_rejects_spam_error_banner_and_hash_only_url_change():
    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("""
            <html><body>
              <form id="job-app">
                <button type="submit" id="submit_app">Submit Application</button>
              </form>
              <script>
                document.getElementById('job-app').addEventListener('submit', function(e) {
                  e.preventDefault();
                  location.hash = 'confirmation';
                  document.body.innerHTML = '<div class="error">Flagged as possible spam. Thank you for your interest.</div>';
                });
              </script>
            </body></html>
            """)
            res = await execute_live_submission(page, allow_live_submit=True, timeout_ms=1000)
            assert res.status == "submission_uncertain"
            assert res.success is False
            await browser.close()

    asyncio.run(_run())


def test_detect_captcha_checks_hcaptcha_when_invisible_recaptcha_present():
    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("""
            <html><body>
              <div class="g-recaptcha" data-size="invisible" data-sitekey="inv-sitekey"></div>
              <textarea name="g-recaptcha-response"></textarea>
              <div class="h-captcha" data-sitekey="hc-sitekey-real"></div>
              <textarea name="h-captcha-response"></textarea>
            </body></html>
            """)
            challenge = await detect_captcha(page)
            assert challenge.detected is True
            assert challenge.captcha_type == "hcaptcha"
            assert challenge.sitekey == "hc-sitekey-real"
            await browser.close()

    asyncio.run(_run())


def test_detect_captcha_extracts_iframe_sitekey_without_cross_provider_leak():
    async def _test():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()
            await page.set_content("""
            <html><body>
              <iframe src="https://www.google.com/recaptcha/api2/anchor?k=iframe-recaptcha-key-42"></iframe>
              <textarea name="g-recaptcha-response"></textarea>
              <div class="cf-turnstile" data-sitekey="turnstile-other-key"></div>
            </body></html>
            """)
            challenge = await detect_captcha(page)
            assert challenge.detected is True
            assert challenge.captcha_type == "recaptcha"
            assert challenge.sitekey == "iframe-recaptcha-key-42"
            await browser.close()

    asyncio.run(_test())


def test_live_submission_interactive_captcha_poll_is_bounded(monkeypatch):
    class _FakeLoc:
        async def count(self):
            return 1

        def nth(self, _idx):
            return self

        async def inner_text(self):
            return "Submit application"

        async def evaluate(self, *_args):
            return "button"

        async def get_attribute(self, _name):
            return None

        @property
        def first(self):
            return self

        async def is_visible(self):
            return True

        async def is_enabled(self):
            return True

        async def scroll_into_view_if_needed(self):
            return None

        async def hover(self):
            return None

        async def click(self):
            return None

    class _FakePage:
        url = "https://jobs.example.com/apply"

        def locator(self, _sel):
            return _FakeLoc()

        async def evaluate(self, _js, *_args):
            return "Application form still open"

        async def bring_to_front(self):
            return None

    async def _fast_sleep(_sec):
        return None

    async def _no_pre_captcha(_page):
        return CaptchaChallenge(detected=False)

    async def _always_visible_popup(_page):
        return True

    monkeypatch.setattr(submission_engine, "_HARD_MAX_POLL_TICKS", 5)
    monkeypatch.setattr(submission_engine, "detect_captcha", _no_pre_captcha)
    monkeypatch.setattr(submission_engine, "is_captcha_challenge_visible", _always_visible_popup)
    monkeypatch.setattr(submission_engine.asyncio, "sleep", _fast_sleep)

    async def _test():
        res = await execute_live_submission(_FakePage(), allow_live_submit=True)
        assert res.status == "submission_uncertain"
        assert res.success is False
        assert res.captcha_detected is True

    asyncio.run(_test())
