"""Pre-upload origin policy: loopback fixtures pinned to their own origin, never guessed by prefix."""

from __future__ import annotations

import pytest

from app.browser_filler import _is_loopback_url, _upload_origin_policy
from app.redirect_validator import RedirectOriginError, validate_upload_origin

FIXTURE = "http://127.0.0.1:39665/ats/greenhouse_apply.html"
GREENHOUSE = "https://job-boards.greenhouse.io/d2l/jobs/7696196"


def _check(page_url: str, nav_url: str, iframe_tenant: str | None = None) -> str:
    allow, expected = _upload_origin_policy(nav_url, iframe_tenant)
    return validate_upload_origin(
        page_url,
        allowed_origins=allow or None,
        expected_origin=expected,
        allow_loopback_http=True,
    )


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:8000/x", "http://localhost/x", "http://[::1]:9/x", "http://127.0.0.2/x", "http://LOCALHOST./x"],
)
def test_loopback_hosts_detected_by_parsed_host(url):
    assert _is_loopback_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1.evil.example/ats/greenhouse_apply.html",
        "https://localhost.evil.example/",
        "http://evil.example/127.0.0.1",
        "https://job-boards.greenhouse.io/x",
        "not a url",
        "",
    ],
)
def test_lookalike_and_real_hosts_are_not_loopback(url):
    assert _is_loopback_url(url) is False


def test_loopback_fixture_with_greenhouse_path_is_pinned_to_its_own_origin():
    allow, expected = _upload_origin_policy(FIXTURE, None)
    assert allow == ()
    assert expected == FIXTURE
    assert _check(FIXTURE, FIXTURE) == "http://127.0.0.1:39665"


def test_loopback_fixture_refuses_upload_after_moving_to_another_port():
    with pytest.raises(RedirectOriginError):
        _check("http://127.0.0.1:39666/ats/greenhouse_apply.html", FIXTURE)


def test_prefix_lookalike_of_loopback_is_refused():
    lookalike = "http://127.0.0.1.evil.example/ats/greenhouse_apply.html"
    allow, expected = _upload_origin_policy(lookalike, None)
    assert "https://boards.greenhouse.io" in allow
    assert expected is None
    with pytest.raises(RedirectOriginError):
        _check(lookalike, lookalike)


def test_real_greenhouse_page_keeps_tenant_allowlist():
    allow, expected = _upload_origin_policy(GREENHOUSE, None)
    assert "https://job-boards.greenhouse.io" in allow
    assert expected is None
    assert _check(GREENHOUSE, GREENHOUSE) == "https://job-boards.greenhouse.io"


def test_greenhouse_page_redirected_off_tenant_is_refused():
    with pytest.raises(RedirectOriginError):
        _check("https://evil.example/apply", GREENHOUSE)


def test_verified_iframe_tenant_is_never_overridden_by_loopback():
    allow, expected = _upload_origin_policy("http://127.0.0.1:1/embed", "greenhouse")
    assert "https://boards.greenhouse.io" in allow
    assert expected is None
