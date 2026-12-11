"""Phase 4 security tests: secret redaction, cross-origin redirects, and session isolation."""

from __future__ import annotations

import stat
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.credential_store import (
    REDACTED_MARKER,
    CredentialStore,
    clear_session_state,
    isolated_profile_dir,
    redact_mapping,
    redact_secrets,
    storage_state_path,
    write_restricted_storage_state,
)
from app.redirect_validator import (
    RedirectOriginError,
    allowed_origins_for_tenant,
    extract_public_https_host,
    host_matches_domain,
    is_private_or_reserved_host,
    normalize_origin,
    require_allowed_origin,
    safe_https_get,
    validate_public_https_url,
    validate_redirect_chain,
    validate_redirect_origin,
    validate_upload_origin,
)

# ------------------------------------------------------------------ secret redaction


def test_redact_secrets_scrubs_headers_tokens_urls_and_literals():
    raw = (
        "POST https://alice:SuperSecretPass9@jobs.ashbyhq.com/login\n"
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig\n"
        "X-API-Key: hunterx-secret-api-key-1234\n"
        "Cookie: session=abc123xyz\n"
        "Set-Cookie: sid=deadbeef\n"
        "Error storing my-custom-password-value"
    )
    scrubbed = redact_secrets(raw, extra_secrets=("my-custom-password-value",))
    assert "SuperSecretPass9" not in scrubbed
    assert "eyJhbGciOiJIUzI1NiJ9" not in scrubbed
    assert "hunterx-secret-api-key-1234" not in scrubbed
    assert "abc123xyz" not in scrubbed
    assert "deadbeef" not in scrubbed
    assert "my-custom-password-value" not in scrubbed
    assert scrubbed.count(REDACTED_MARKER) >= 6


def test_redact_mapping_scrubs_nested_sensitive_keys_and_strings():
    payload = {
        "portal": "ashby",
        "password": "my-real-password",  # nosec B105
        "auth": {"api_key": "key-999", "mfa_token": "445566", "note": "Bearer tok_xyz"},  # nosec B105
        "headers": ["Authorization: Bearer abc.def", "Accept: application/json"],
        "count": 3,
    }
    redacted = redact_mapping(payload)
    assert redacted["portal"] == "ashby"
    assert redacted["password"] == REDACTED_MARKER
    assert redacted["auth"]["api_key"] == REDACTED_MARKER
    assert redacted["auth"]["mfa_token"] == REDACTED_MARKER
    assert "tok_xyz" not in redacted["auth"]["note"]
    assert "abc.def" not in redacted["headers"][0]
    assert redacted["headers"][1] == "Accept: application/json"
    assert redacted["count"] == 3


def test_credential_store_redacts_password_from_errors(monkeypatch):
    store = CredentialStore()

    def failing_security(*args):
        if args[0] == "add-generic-password":
            return SimpleNamespace(returncode=1, stdout="", stderr="failed with SuperSecret!123")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(store, "_security", failing_security)
    with pytest.raises(RuntimeError) as exc_info:
        store.store_password("ashby", "candidate@example.com", "SuperSecret!123")
    assert "SuperSecret!123" not in str(exc_info.value)
    assert REDACTED_MARKER in str(exc_info.value)


# ------------------------------------------------------------------ redirect & upload validation


def test_normalize_origin_rejects_insecure_and_malformed_urls():
    assert normalize_origin("HTTPS://Jobs.AshbyHQ.com:443/acme/jobs/1") == "https://jobs.ashbyhq.com"
    assert normalize_origin("https://jobs.ashbyhq.com:8443/path") == "https://jobs.ashbyhq.com:8443"
    assert normalize_origin("http://127.0.0.1:8080/form", allow_loopback_http=True) == "http://127.0.0.1:8080"

    for bad in (
        "",
        "   ",
        "http://jobs.ashbyhq.com/login",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "data:text/html,<script>",
        "https://user:pass@jobs.ashbyhq.com/login",
        "https://jobs.ashbyhq.com/\nnewline",
    ):
        with pytest.raises(RedirectOriginError):
            normalize_origin(bad)


def test_redirect_validator_blocks_cross_origin_and_lookalike_hosts():
    assert "https://jobs.ashbyhq.com" in allowed_origins_for_tenant("ashby")
    assert require_allowed_origin("https://jobs.ashbyhq.com/cohere/123", tenant="ashby") == "https://jobs.ashbyhq.com"
    assert (
        require_allowed_origin("https://job-boards.greenhouse.io/gitlab/jobs/1", tenant="greenhouse")
        == "https://job-boards.greenhouse.io"
    )

    # Lookalike / subdomain spoofing must fail closed
    for evil in (
        "https://jobs.ashbyhq.com.evil.example/login",
        "https://evil-ashbyhq.com/jobs.ashbyhq.com",
        "https://phish.example/redirect",
        "http://jobs.ashbyhq.com/login",
    ):
        res = validate_redirect_origin(evil, tenant="ashby")
        assert res.allowed is False
        with pytest.raises(RedirectOriginError):
            require_allowed_origin(evil, tenant="ashby")

    # Unverified wave-3 bank tenants have empty allowlists and must fail closed
    assert allowed_origins_for_tenant("td") == ()
    assert validate_redirect_origin("https://jobs.td.com/apply", tenant="td").allowed is False

    # Passing both expected_origin and tenant requires matching BOTH
    with pytest.raises(RedirectOriginError):
        require_allowed_origin(
            "https://jobs.ashbyhq.com/acme",
            tenant="ashby",
            expected_origin="https://boards.greenhouse.io",
        )


def test_redirect_chain_and_upload_origin_block_open_redirect_bounces():
    ok = validate_redirect_chain(
        [
            "https://boards.greenhouse.io/acme/jobs/1",
            "https://job-boards.greenhouse.io/embed/job_app?for=acme",
        ],
        tenant="greenhouse",
    )
    assert ok == ["https://boards.greenhouse.io", "https://job-boards.greenhouse.io"]

    with pytest.raises(RedirectOriginError):
        validate_redirect_chain([], tenant="greenhouse")

    # Even if final URL returns to greenhouse, an untrusted middle hop must block
    with pytest.raises(RedirectOriginError):
        validate_redirect_chain(
            [
                "https://boards.greenhouse.io/acme/jobs/1",
                "https://tracker.evil.example/steal?next=greenhouse",
                "https://boards.greenhouse.io/acme/jobs/1",
            ],
            tenant="greenhouse",
        )

    assert validate_upload_origin("https://jobs.lever.co/acme/123/apply", tenant="lever") == "https://jobs.lever.co"
    for bad_page in ("about:blank", "https://evil.example/upload", "http://jobs.lever.co/apply"):
        with pytest.raises(RedirectOriginError):
            validate_upload_origin(bad_page, tenant="lever")


def test_credential_store_blocks_cross_origin_and_redirect_chain(monkeypatch):
    store = CredentialStore()

    def fake_security(*args):
        if args[0] == "find-generic-password":
            return SimpleNamespace(returncode=0, stdout="pw-val\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(store, "_security", fake_security)

    # Storing with a portal enforces TenantCapability allowlist
    with pytest.raises(RedirectOriginError):
        store.store_password(
            "ashby",
            "user@example.com",
            "pw-val",
            portal="ashby",
            sign_in_origin="https://evil.example",
        )

    ref = store.store_password(
        "ashby",
        "user@example.com",
        "pw-val",
        portal="ashby",
        sign_in_origin="HTTPS://Jobs.AshbyHQ.com:443/login",
        expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    )
    assert ref.sign_in_origin == "https://jobs.ashbyhq.com"

    # Normalized matching works for canonical HTTPS URLs
    assert (
        store.retrieve_password(
            "ashby",
            "user@example.com",
            sign_in_origin="https://jobs.ashbyhq.com/cohere/apply",
            redirect_chain=["https://jobs.ashbyhq.com/login"],
        )
        == "pw-val"
    )

    # Untrusted hop in redirect chain blocks retrieval
    with pytest.raises(RedirectOriginError):
        store.retrieve_password(
            "ashby",
            "user@example.com",
            sign_in_origin="https://jobs.ashbyhq.com",
            redirect_chain=["https://jobs.ashbyhq.com", "https://phish.example/capture"],
        )

    # Revoke expired credentials cleanly without touching valid ones
    store.store_password(
        "lever",
        "old@example.com",
        "old-pw",
        portal="lever",
        sign_in_origin="https://jobs.lever.co",
        expires_at=(datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
    )
    revoked = store.revoke_expired()
    assert revoked == [("lever", "old@example.com")]
    assert len(store.list_credentials()) == 1


# ------------------------------------------------------------------ session isolation


def test_session_isolation_permissions_and_signout(tmp_path):
    base = tmp_path / "sessions"
    dir_a1 = isolated_profile_dir(base, "ashby", "alice@example.com")
    dir_a2 = isolated_profile_dir(base, "ashby", "bob@example.com")
    dir_l1 = isolated_profile_dir(base, "lever", "alice@example.com")

    assert dir_a1 != dir_a2
    assert dir_a1 != dir_l1
    assert dir_a2 != dir_l1

    for d in (base, dir_a1.parent, dir_a1):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700

    state_file = write_restricted_storage_state(base, "ashby", "alice@example.com", '{"cookies": []}')
    assert state_file == storage_state_path(base, "ashby", "alice@example.com")
    assert stat.S_IMODE(state_file.stat().st_mode) == 0o600

    # Sign-out removes only Alice's Ashby profile
    assert clear_session_state(base, "ashby", "alice@example.com") is True
    assert not dir_a1.exists()
    assert dir_a2.exists()
    assert dir_l1.exists()
    assert clear_session_state(base, "ashby", "alice@example.com") is False

    # Path traversal attempts are rejected
    for bad_input in ("../escape", "a/b", "a\\b", "bad\x00name", "..."):
        with pytest.raises(ValueError):
            isolated_profile_dir(base, bad_input, "alice@example.com")
        with pytest.raises(ValueError):
            isolated_profile_dir(base, "ashby", bad_input)


def test_validate_public_https_url_and_safe_https_get_block_ssrf():
    import httpx

    assert is_private_or_reserved_host("169.254.169.254") is True
    assert is_private_or_reserved_host("127.0.0.1") is True
    assert is_private_or_reserved_host("::ffff:127.0.0.1") is True
    assert is_private_or_reserved_host("metadata.internal") is True
    assert is_private_or_reserved_host("careers.example.com") is False

    assert host_matches_domain("boards.greenhouse.io", "greenhouse.io") is True
    assert host_matches_domain("greenhouse.io", "greenhouse.io") is True
    assert host_matches_domain("evilgreenhouse.io", "greenhouse.io") is False
    assert host_matches_domain("greenhouse.io.evil.com", "greenhouse.io") is False
    assert extract_public_https_host("HTTPS://Boards.Greenhouse.io:443/acme/jobs/1") == "boards.greenhouse.io"
    assert extract_public_https_host("http://boards.greenhouse.io/acme/jobs/1") is None
    assert extract_public_https_host("https://169.254.169.254/latest") is None

    assert validate_public_https_url("HTTPS://Careers.Example.com:443/jobs/1") == "https://careers.example.com"
    assert validate_public_https_url("http://127.0.0.1:8080/apply", allow_loopback_http=True) == "http://127.0.0.1:8080"

    for bad_url in (
        "http://careers.example.com/jobs/1",
        "https://127.0.0.1/admin",
        "https://169.254.169.254/latest/meta-data/",
        "https://10.0.0.5/internal",
        "https://[::1]/",
        "https://localhost/health",
        "https://service.internal/secret",
        "https://user:pass@careers.example.com/jobs/1",
        "javascript:alert(1)",
    ):
        with pytest.raises(RedirectOriginError):
            validate_public_https_url(bad_url)

    # Valid multi-hop HTTPS redirect succeeds
    def ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "https://careers.example.org/final"})
        return httpx.Response(200, text="ok")

    with httpx.Client(transport=httpx.MockTransport(ok_handler)) as client:
        resp = safe_https_get(client, "https://careers.example.com/start")
        assert resp.status_code == 200
        assert resp.text == "ok"

    # SSRF redirect to link-local / loopback / HTTP downgrade is blocked before issuing hop
    visited: list[str] = []

    def ssrf_handler(request: httpx.Request) -> httpx.Response:
        visited.append(str(request.url))
        if request.url.host == "evil.example":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        return httpx.Response(200, text="SECRET")

    with httpx.Client(transport=httpx.MockTransport(ssrf_handler)) as client, pytest.raises(RedirectOriginError):
        safe_https_get(client, "https://evil.example/job")
    assert visited == ["https://evil.example/job"]

    # Too many redirects fails closed
    with (
        httpx.Client(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    302, headers={"Location": f"https://loop.example/hop/{int(r.url.path.rsplit('/', 1)[-1]) + 1}"}
                )
            )
        ) as client,
        pytest.raises(RedirectOriginError, match="maximum redirect"),
    ):
        safe_https_get(client, "https://loop.example/hop/0", max_redirects=3)

    # CGNAT and IPv6 zone-ID SSRF bypasses are blocked, as are negative redirect limits
    assert is_private_or_reserved_host("100.64.0.1") is True
    assert is_private_or_reserved_host("fe80::1%25eth0") is True
    for bad_ip_url in ("https://100.64.0.1/admin", "https://[fe80::1%25eth0]/"):
        with pytest.raises(RedirectOriginError):
            validate_public_https_url(bad_ip_url)

    with (
        httpx.Client(transport=httpx.MockTransport(ok_handler)) as client,
        pytest.raises(RedirectOriginError, match="non-negative"),
    ):
        safe_https_get(client, "https://careers.example.com/start", max_redirects=-1)

    # allowed_domains pins initial request and every redirect hop to the ATS domain
    with httpx.Client(transport=httpx.MockTransport(ok_handler)) as client:
        with pytest.raises(RedirectOriginError, match="outside allowed domains"):
            safe_https_get(client, "https://careers.example.com/start", allowed_domains=("example.com",))
        with pytest.raises(RedirectOriginError, match="no allowed domains"):
            safe_https_get(client, "https://careers.example.com/start", allowed_domains=())
        resp_same = safe_https_get(
            client,
            "https://careers.example.com/start",
            allowed_domains=("example.com", "example.org"),
        )
        assert resp_same.status_code == 200


def test_storage_state_and_profile_dir_reject_symlinks(tmp_path):
    base = tmp_path / "sessions"
    outside_file = tmp_path / "outside.json"
    outside_file.write_text("ORIGINAL", encoding="utf-8")

    state_target = storage_state_path(base, "ashby", "alice@example.com")
    state_target.symlink_to(outside_file)

    with pytest.raises(ValueError, match="symlink"):
        write_restricted_storage_state(base, "ashby", "alice@example.com", '{"cookies": []}')
    assert outside_file.read_text(encoding="utf-8") == "ORIGINAL"

    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    sym_base = tmp_path / "sym_sessions"
    sym_base.symlink_to(outside_dir)
    with pytest.raises(ValueError, match="symlink"):
        isolated_profile_dir(sym_base, "ashby", "alice@example.com")
