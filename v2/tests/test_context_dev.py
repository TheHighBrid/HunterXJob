"""Context.dev public-page fallback tests. Zero live API calls."""
import json
import stat
from types import SimpleNamespace

import httpx
import pytest

from app import context_dev
from app.config import Settings
from app.context_dev import (
    ContextDevError,
    IdentityMismatch,
    append_audit,
    enrich_record,
    needs_recovery,
    public_url,
    scrape_url,
)
from app.discovery import JobRecord, discover_run

KEY = "offline-test-key"
REAL_CLIENT = httpx.Client
REAL_TRANSPORT = httpx.MockTransport
OPTIONS = SimpleNamespace(
    context_dev_cache_hours=6,
    context_dev_timeout_seconds=20,
    context_dev_budget_seconds=25,
    context_dev_zdr=False,
)

LONG = (
    "Investigate fraud alerts, follow AML and compliance controls, document evidence, support "
    "credit-card disputes, communicate with customers in English and French, partner with banking "
    "operations and payment-risk teams, and improve the controls that keep clients safe in Canada."
)
ENV_VARS = (
    "CONTEXT_DEV_ENABLED",
    "CONTEXT_DEV_API_KEY",
    "CONTEXT_API_KEY",
    "CONTEXT_DEV_CACHE_HOURS",
    "CONTEXT_DEV_TIMEOUT_SECONDS",
    "CONTEXT_DEV_BUDGET_SECONDS",
    "CONTEXT_DEV_MAX_CALLS_PER_RUN",
    "CONTEXT_DEV_ZDR",
    "CONTEXT_DEV_AUDIT_PATH",
)


@pytest.fixture(autouse=True)
def _clean_context_env(monkeypatch):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def _client(callback):
    return REAL_CLIENT(transport=REAL_TRANSPORT(callback))


def _record(**overrides):
    values = {
        "source": "ashby",
        "external_id": "req-1",
        "title": "Fraud Analyst",
        "company": "Acme Bank",
        "location": "Ottawa, Ontario, Canada",
        "remote": False,
        "url": "https://jobs.example.com/acme/requisition/111111",
        "description": LONG,
        "board": "acme",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _partial_callback(record, *, employer="Acme Bank", title="Fraud Analyst"):
    def callback(request):
        body = json.loads(request.content)
        assert body["url"] == record.url
        return httpx.Response(
            200,
            json={
                "url": record.url,
                "request_id": "fixture",
                "json": {
                    "requested": True,
                    "success": True,
                    "data": {
                        "job_title": title,
                        "employer": employer,
                        "location": "Ottawa, ON",
                        "work_mode": "remote",
                        "qualifications": ["French and English required"],
                        "source_excerpts": {"mandatory_requirements": "French and English required"},
                    },
                },
                "markdown": {"requested": True, "success": True, "data": "Full public listing"},
            },
        )

    return callback


def _install_client(monkeypatch, callback):
    calls = []

    def wrapped(request):
        calls.append(request)
        return callback(request)

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: _client(wrapped))
    return calls


# --- read-only client -------------------------------------------------------------------------


def test_partial_outputs_keep_successful_markdown_and_exact_request_shape():
    seen = []

    def callback(request):
        body = json.loads(request.content)
        seen.append(body)
        assert request.headers["authorization"] == f"Bearer {KEY}"
        return httpx.Response(
            200,
            json={
                "url": body["url"],
                "isPartial": True,
                "request_id": "fixture",
                "json": {"requested": True, "success": False, "error_code": "EXTRACTION_FAILED", "data": None},
                "markdown": {"requested": True, "success": True, "data": "Live description"},
            },
        )

    with _client(callback) as http:
        output = scrape_url(
            "https://jobs.example.com/123",
            formats={"json": True, "markdown": True},
            api_key=KEY,
            json_schema={"type": "object", "properties": {}},
            client=http,
        )
    assert output["is_partial"] is True
    assert output["outputs"]["json"]["error_code"] == "EXTRACTION_FAILED"
    assert output["outputs"]["markdown"]["data"] == "Live description"
    assert seen[0]["maxAgeMs"] == 21_600_000
    assert seen[0]["timeoutOpts"]["milliseconds"] == 20000
    assert seen[0]["zdr"] == "disabled"


def test_one_retry_only_for_transient_status():
    calls = []

    def callback(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"markdown": {"requested": True, "success": True, "data": "OK"}})

    with _client(callback) as http:
        result = scrape_url("https://jobs.example.com", formats={"markdown": True}, api_key=KEY, client=http)
    assert len(calls) == 2 and result["outputs"]["markdown"]["data"] == "OK"

    calls.clear()
    with _client(lambda request: (calls.append(1), httpx.Response(401))[1]) as http, pytest.raises(
        ContextDevError, match="HTTP 401"
    ):
        scrape_url("https://jobs.example.com", formats={"markdown": True}, api_key=KEY, client=http)
    assert len(calls) == 1


def test_service_outage_is_a_non_definitive_error():
    calls = []

    def unavailable(request):
        calls.append(1)
        return httpx.Response(503)

    with _client(unavailable) as http, pytest.raises(ContextDevError, match="HTTP 503"):
        scrape_url("https://jobs.example.com", formats={"markdown": True}, api_key=KEY, client=http)
    assert len(calls) == 2

    def connect_error(request):
        raise httpx.ConnectError("offline", request=request)

    with _client(connect_error) as http, pytest.raises(ContextDevError, match="transport failure"):
        scrape_url("https://jobs.example.com", formats={"markdown": True}, api_key=KEY, client=http)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/private",
        "http://127.0.0.1/",
        "https://10.0.0.7",
        "file:///etc/passwd",
        "https://user:pass@host.com",
        "https://x.internal/test",
    ],
)
def test_internal_urls_are_refused(url):
    with pytest.raises(ValueError):
        public_url(url)


def test_zdr_and_highlights_conflict():
    with pytest.raises(ValueError, match="ZDR"):
        scrape_url(
            "https://example.com",
            api_key=KEY,
            formats={"highlights": True},
            highlights_query="topic",
            zdr=True,
        )


def test_missing_key_is_refused_before_any_request():
    with pytest.raises(ContextDevError, match="CONTEXT_DEV_API_KEY"):
        scrape_url("https://jobs.example.com", formats={"markdown": True}, api_key="")


# --- enrichment and identity matching ---------------------------------------------------------


def test_only_missing_job_fields_are_enriched():
    record = _record(title="Fraud Analyst (Remote)", company="Acme Bank", location="", description="")
    output = None
    with _client(_partial_callback(record)) as http:
        output = enrich_record(record, api_key=KEY, settings=OPTIONS, client=http)
    assert record.title == "Fraud Analyst (Remote)"
    assert record.company == "Acme Bank" and record.location == "Ottawa, ON"
    assert record.remote is True and "French and English required" in record.description
    assert output["extracted"]["source_excerpts"]["mandatory_requirements"] == "French and English required"
    assert set(output["recovered_fields"]) == {"location", "remote", "description"}


def test_complete_posting_is_not_rewritten():
    record = _record(description=LONG)
    with _client(_partial_callback(record)) as http:
        output = enrich_record(record, api_key=KEY, settings=OPTIONS, client=http)
    assert record.description == LONG
    assert record.location == "Ottawa, Ontario, Canada"
    assert record.remote is False
    assert output["recovered_fields"] == []


def test_empty_listing_leaves_record_pending():
    record = _record(description="short")
    empty = {
        "url": record.url,
        "json": {"requested": True, "success": True, "data": {"location": "", "qualifications": []}},
        "markdown": {"requested": True, "success": True, "data": ""},
    }
    with _client(lambda request: httpx.Response(200, json=empty)) as http:
        output = enrich_record(record, api_key=KEY, settings=OPTIONS, client=http)
    assert record.location == "Ottawa, Ontario, Canada"
    assert record.description == "short"
    assert output["recovered_fields"] == []


def test_conflicting_employer_is_refused_without_mutation():
    record = _record(location="", description="short")
    client = _client(_partial_callback(record, employer="Northwind Ltd"))
    with client as http, pytest.raises(IdentityMismatch, match="employer"):
        enrich_record(record, api_key=KEY, settings=OPTIONS, client=http)
    assert record.location == "" and record.description == "short"


def test_employer_containment_counts_as_same_company():
    record = _record(company="Acme", location="", description="short")
    with _client(_partial_callback(record, employer="Acme Bank")) as http:
        output = enrich_record(record, api_key=KEY, settings=OPTIONS, client=http)
    assert "location" in output["recovered_fields"]


def test_conflicting_role_is_refused_without_mutation():
    record = _record(location="", description="short")
    client = _client(_partial_callback(record, title="Software Engineer"))
    with client as http, pytest.raises(IdentityMismatch, match="role"):
        enrich_record(record, api_key=KEY, settings=OPTIONS, client=http)
    assert record.location == ""


def test_conflicting_requisition_is_refused_without_mutation():
    record = _record(location="", description="short")

    def callback(request):
        response = _partial_callback(record)(request)
        payload = response.json()
        payload["url"] = "https://jobs.example.com/acme/requisition/222222"
        return httpx.Response(200, json=payload)

    with _client(callback) as http, pytest.raises(IdentityMismatch, match="requisition"):
        enrich_record(record, api_key=KEY, settings=OPTIONS, client=http)
    assert record.location == ""


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({}, False),
        ({"description": "short"}, True),
        ({"description": "a" * 130}, True),
        ({"location": ""}, True),
        ({"company": ""}, True),
        ({"title": ""}, True),
        ({"url": ""}, False),
    ],
)
def test_needs_recovery_rules(overrides, expected):
    assert needs_recovery(_record(**overrides)) is expected


# --- audit trail ------------------------------------------------------------------------------


def test_audit_is_private_and_has_no_secrets(tmp_path):
    record = _record(location="", description="short")
    audit = tmp_path / "context_dev.jsonl"
    with _client(_partial_callback(record)) as http:
        result = enrich_record(record, api_key=KEY, settings=OPTIONS, client=http)
    append_audit(result, str(audit))
    append_audit(result, str(audit))
    assert stat.S_IMODE(audit.stat().st_mode) == 0o600
    lines = audit.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    event = json.loads(lines[0])
    assert KEY not in audit.read_text(encoding="utf-8")
    assert "authorization" not in json.dumps(event).lower()
    assert event["recovered_fields"] == ["location", "remote", "description"]
    assert event["identity"]["employer"] == "Acme Bank"
    assert event["formats"]["json"] == {"requested": True, "success": True, "error_code": None}
    assert "data" not in event["formats"]["markdown"]


# --- discovery integration --------------------------------------------------------------------


def _partial_record(index=1, **overrides):
    values = {
        "source": "ashby",
        "external_id": f"req-{index}",
        "title": "Fraud Analyst",
        "company": "Acme",
        "location": "",
        "remote": False,
        "url": f"https://jobs.example.com/acme/requisition/11111{index}",
        "description": "short",
        "board": "acme",
    }
    values.update(overrides)
    return JobRecord(**values)


def _echo_callback(request):
    body = json.loads(request.content)
    return httpx.Response(
        200,
        json={
            "url": body["url"],
            "json": {
                "requested": True,
                "success": True,
                "data": {
                    "job_title": "Fraud Analyst",
                    "employer": "Acme",
                    "location": "Ottawa, ON",
                    "work_mode": "onsite",
                },
            },
            "markdown": {"requested": True, "success": True, "data": "Full public listing"},
        },
    )


def _run_discovery(monkeypatch, records, tmp_path, **overrides):
    from app import discovery

    monkeypatch.setitem(discovery._FETCHERS, "ashby", lambda board: records)
    settings_kwargs = {
        "context_dev_enabled": True,
        "context_dev_api_key": KEY,
        "context_dev_audit_path": str(tmp_path / "context_dev.jsonl"),
    }
    settings_kwargs.update(overrides)
    return discover_run(Settings(_env_file=None, **settings_kwargs), extra_sources=[("ashby", "acme")])


def test_discovery_off_by_default_never_contacts_context_dev(monkeypatch, tmp_path):
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: pytest.fail("opt-out must never call out"))
    record = _partial_record()
    run = _run_discovery(monkeypatch, [record], tmp_path, context_dev_enabled=False)
    assert run.records == [record] and not run.errors and not run.recovered


def test_discovery_recovers_partial_posting_and_audits(monkeypatch, tmp_path):
    record = _partial_record()
    calls = _install_client(monkeypatch, _partial_callback(record))
    run = _run_discovery(monkeypatch, [record], tmp_path)
    assert len(calls) == 1
    assert not run.errors
    assert record.location == "Ottawa, ON"
    assert record.description.startswith("short\n")
    assert record.remote is True
    assert run.recovered == [
        {
            "source": "ashby",
            "external_id": "req-1",
            "fields": ["location", "remote", "description"],
            "source_url": record.url,
            "final_url": record.url,
        }
    ]
    assert (tmp_path / "context_dev.jsonl").exists()


def test_discovery_skips_complete_postings(monkeypatch, tmp_path):
    complete = _partial_record(
        external_id="req-complete", location="Ottawa, ON", description=LONG
    )
    calls = _install_client(monkeypatch, lambda request: pytest.fail("complete posting must not be fetched"))
    run = _run_discovery(monkeypatch, [complete], tmp_path)
    assert calls == [] and not run.errors and not run.recovered


def test_discovery_budget_caps_calls(monkeypatch, tmp_path):
    records = [_partial_record(index) for index in range(3)]
    calls = _install_client(monkeypatch, _echo_callback)
    run = _run_discovery(monkeypatch, records, tmp_path, context_dev_max_calls_per_run=2)
    assert len(calls) == 2
    assert len(run.recovered) == 2
    assert records[2].location == ""


def test_discovery_enabled_without_key_records_error(monkeypatch, tmp_path):
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: pytest.fail("no key must never call out"))
    record = _partial_record()
    run = _run_discovery(monkeypatch, [record], tmp_path, context_dev_api_key="")
    assert run.records == [record]
    assert any("CONTEXT_DEV_API_KEY is not configured" in error for error in run.errors)
    assert not run.recovered


def test_legacy_context_api_key_alias_is_accepted(monkeypatch, tmp_path):
    record = _partial_record()
    calls = _install_client(monkeypatch, _partial_callback(record))
    run = _run_discovery(monkeypatch, [record], tmp_path, context_dev_api_key="", context_api_key=KEY)
    assert len(calls) == 1 and not run.errors and record.location == "Ottawa, ON"


def test_discovery_failure_keeps_posting_pending(monkeypatch, tmp_path):
    record = _partial_record()
    _install_client(monkeypatch, lambda request: httpx.Response(503))
    run = _run_discovery(monkeypatch, [record], tmp_path)
    assert run.records == [record]
    assert record.location == "" and record.description == "short"
    assert any("context_dev:ashby:req-1: ContextDevError" in error for error in run.errors)
    assert not run.recovered
    assert not (tmp_path / "context_dev.jsonl").exists()


def test_identity_mismatch_keeps_posting_pending(monkeypatch, tmp_path):
    record = _partial_record()
    _install_client(monkeypatch, _partial_callback(record, employer="Northwind Ltd"))
    run = _run_discovery(monkeypatch, [record], tmp_path)
    assert record.location == ""
    assert any("context_dev:ashby:req-1: IdentityMismatch" in error for error in run.errors)
    assert not run.recovered


def test_context_dev_module_has_no_submission_or_closure_paths():
    with open(context_dev.__file__, encoding="utf-8") as handle:
        source = handle.read()
    code = "\n".join(line for line in source.splitlines() if not line.strip().startswith("#")).lower()
    for word in ("pipelinestage", "liveness", "submit_", "submitapplication", ".stage"):
        assert word not in code
