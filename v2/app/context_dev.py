"""Read-only, opt-in Context.dev fallback for incomplete public job postings.

The fallback only fills fields that the source feed left empty. It never
authorizes an application, never replaces a fact that the source already
published, and never classifies a posting as closed: a failed scrape is an
unknown, not evidence that the job disappeared.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

API_URL = "https://api.context.dev/v1/web/scrape"
FORMATS = ("html", "markdown", "screenshot", "images", "bytes", "parse", "json", "highlights", "product")
SCALARS = (
    "job_title",
    "employer",
    "location",
    "work_mode",
    "employment_type",
    "salary",
    "currency",
    "language_requirements",
    "posting_date",
    "closing_date",
    "application_url",
)
JOB_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        **{field: {"type": ["string", "null"]} for field in SCALARS},
        "responsibilities": {"type": "array", "items": {"type": "string"}},
        "qualifications": {"type": "array", "items": {"type": "string"}},
        "source_excerpts": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                key: {"type": ["string", "null"]}
                for key in ("salary", "remote_eligibility", "mandatory_requirements")
            },
        },
    },
}
JOB_INSTRUCTIONS = (
    "Extract only explicitly published facts. Capture short verbatim excerpts supporting salary, "
    "remote eligibility, and mandatory requirements. Missing scalars must be null; missing lists []. "
    "Do not guess dates, salary, location or remote eligibility. A sign-in wall is not an active posting."
)

#: A description below these bounds is too thin to score or dry-run a posting.
MIN_DESCRIPTION_CHARS = 120
MIN_DESCRIPTION_WORDS = 25

_RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})
_REMOTE_MODES = frozenset({"remote", "fully remote", "télétravail", "teletravail", "100% remote"})
_CORPORATE_SUFFIXES = frozenset(
    {"inc", "incorporated", "ltd", "limited", "llc", "corp", "corporation", "co", "company", "group", "the"}
)
_TITLE_STOPWORDS = frozenset(
    {
        "a", "an", "and", "at", "bilingual", "de", "des", "du", "en", "et", "for", "in", "la", "le",
        "les", "of", "on", "or", "the", "to", "with", "remote", "hybrid", "contract", "full", "time",
        "part", "permanent", "temporary", "analyst", "specialist", "associate", "manager", "lead",
        "senior", "junior", "sr", "jr", "i", "ii", "iii", "iv",
    }
)
_REQUISITION_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d{4,}")
logger = logging.getLogger(__name__)


class ContextDevError(RuntimeError):
    """Non-definitive upstream failure. Never use to mark a job as closed."""


class IdentityMismatch(ContextDevError):
    """The retrieved page does not belong to the posting being repaired."""


def public_url(url: str) -> str:
    """Guard against sending internal URLs or credentials to a hosted API."""
    parts = urlsplit(url)
    host = (parts.hostname or "").rstrip(".").lower()
    if parts.scheme not in {"http", "https"} or not host or parts.username or parts.password:
        raise ValueError("a public HTTP(S) URL without credentials is required")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(
        (".localhost", ".local", ".internal", ".test")
    ):
        raise ValueError("private destinations are prohibited")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        if "." not in host:
            raise ValueError("a public fully qualified hostname is required") from None
    else:
        if not ip.is_global:
            raise ValueError("private destinations are prohibited")
    if parts.port not in (None, 80, 443):
        raise ValueError("nonstandard target ports are prohibited")
    return url


def needs_recovery(record: Any) -> bool:
    """True when a discovered posting is missing decision-critical content."""
    if not (getattr(record, "url", "") or "").strip():
        return False
    if not all(
        (getattr(record, name, "") or "").strip() for name in ("title", "company", "location")
    ):
        return True
    description = (getattr(record, "description", "") or "").strip()
    return len(description) < MIN_DESCRIPTION_CHARS or len(description.split()) < MIN_DESCRIPTION_WORDS


def _build_body(
    url: str,
    *,
    formats: dict[str, bool],
    json_schema: dict[str, Any] | None,
    instructions: str | None,
    parse_params: dict[str, Any] | None,
    highlights_query: str | None,
    highlights_max_characters: int,
    dedupe_product_images: bool,
    max_age_ms: int,
    timeout_seconds: float,
    zdr: bool,
    country: str | None,
) -> dict[str, Any]:
    requested = {name: True for name, enabled in formats.items() if enabled}
    if not requested or set(requested) - set(FORMATS):
        raise ValueError("select at least one supported format")
    if requested.get("json") and (not isinstance(json_schema, dict) or json_schema.get("type") != "object"):
        raise ValueError("JSON output requires an object JSON Schema")
    if json_schema is not None and len(json.dumps(json_schema)) > 50_000:
        raise ValueError("JSON Schema exceeds 50,000 characters")
    if instructions and len(instructions) > 2000:
        raise ValueError("JSON instructions exceed 2,000 characters")
    if requested.get("parse") and not parse_params:
        raise ValueError("parse output requires parseParams")
    if requested.get("highlights") and (not highlights_query or not 100 <= highlights_max_characters <= 20_000):
        raise ValueError("highlights require a query and valid character limit")
    if requested.get("highlights") and zdr:
        raise ValueError("highlights cannot be combined with ZDR")
    if not 0 <= max_age_ms <= 31_536_000_000:
        raise ValueError("invalid maxAgeMs")
    body: dict[str, Any] = {
        "url": url,
        "formats": requested,
        "maxAgeMs": max_age_ms,
        "timeoutOpts": {"milliseconds": int(timeout_seconds * 1000)},
        "zdr": "enabled" if zdr else "disabled",
    }
    if country:
        if len(country) != 2 or not country.isalpha():
            raise ValueError("country must be two letters")
        body["sharedParams"] = {"country": country.upper()}
    if requested.get("json"):
        body["jsonParams"] = {"schema": json_schema}
        if instructions:
            body["jsonParams"]["instructions"] = instructions
    if requested.get("parse"):
        body["parseParams"] = parse_params
    if requested.get("highlights"):
        body["highlightsParams"] = {"query": highlights_query, "maxCharacters": highlights_max_characters}
    if requested.get("product"):
        body["productParams"] = {"dedupeImages": dedupe_product_images}
    return body


def _read_outputs(payload: dict[str, Any], requested: dict[str, bool]) -> dict[str, dict[str, Any]]:
    outputs: dict[str, dict[str, Any]] = {}
    for name in FORMATS:
        item = payload.get("parsed" if name == "parse" else name)
        if isinstance(item, dict):
            success = item.get("success")
            outputs[name] = {
                "requested": bool(item.get("requested")),
                "success": success,
                "data": item.get("data") if success is True else None,
                "error_code": item.get("error_code"),
                "message": item.get("message"),
            }
            if name == "parse":
                outputs[name]["type"] = item.get("type")
        else:
            outputs[name] = {
                "requested": bool(requested.get(name)),
                "success": False if requested.get(name) else None,
                "data": None,
            }
    return outputs


def _post(
    http: httpx.Client,
    body: dict[str, Any],
    *,
    api_key: str,
    timeout_seconds: float,
    total_budget_seconds: float,
    retries: int,
) -> dict[str, Any]:
    start = time.monotonic()
    last: Exception | None = None
    for attempt in range(max(0, min(retries, 1)) + 1):
        remaining = total_budget_seconds - (time.monotonic() - start)
        if remaining <= 0:
            raise ContextDevError("caller time budget exhausted") from last
        try:
            response = http.post(
                API_URL,
                json=body,
                timeout=min(timeout_seconds, remaining),
                headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            )
            if response.status_code in _RETRYABLE_STATUS and attempt < retries:
                continue
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict):
                raise ContextDevError("Context.dev returned invalid JSON")
            requested = body["formats"]
            outputs = _read_outputs(payload, requested)
            return {
                "source_url": body["url"],
                "final_url": payload.get("url", body["url"]),
                "retrieved_at": datetime.now(UTC).isoformat(),
                "request_id": payload.get("request_id"),
                "is_partial": bool(payload.get("isPartial"))
                or any(
                    output["success"] is False for output in outputs.values() if output["requested"]
                ),
                "outputs": outputs,
            }
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last = exc
            if attempt >= retries:
                raise ContextDevError(f"transport failure: {type(exc).__name__}") from exc
        except httpx.HTTPStatusError as exc:
            raise ContextDevError(f"HTTP {exc.response.status_code}") from exc
    raise ContextDevError("scrape failed")


def scrape_url(
    url: str,
    *,
    formats: dict[str, bool],
    api_key: str,
    json_schema: dict[str, Any] | None = None,
    instructions: str | None = None,
    parse_params: dict[str, Any] | None = None,
    highlights_query: str | None = None,
    highlights_max_characters: int = 2000,
    dedupe_product_images: bool = False,
    max_age_ms: int = 21_600_000,
    timeout_seconds: float = 20.0,
    total_budget_seconds: float = 25.0,
    retries: int = 1,
    zdr: bool = False,
    country: str | None = None,
    client: httpx.Client | None = None,
) -> dict[str, Any]:
    """POST /web/scrape and expose requested/success/data for every output independently."""
    public_url(url)
    if not api_key:
        raise ContextDevError("CONTEXT_DEV_API_KEY is not configured")
    body = _build_body(
        url,
        formats=formats,
        json_schema=json_schema,
        instructions=instructions,
        parse_params=parse_params,
        highlights_query=highlights_query,
        highlights_max_characters=highlights_max_characters,
        dedupe_product_images=dedupe_product_images,
        max_age_ms=max_age_ms,
        timeout_seconds=timeout_seconds,
        zdr=zdr,
        country=country,
    )
    owned = client is None
    http = client or httpx.Client(follow_redirects=False)
    try:
        return _post(
            http,
            body,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            total_budget_seconds=total_budget_seconds,
            retries=retries,
        )
    finally:
        if owned:
            http.close()


def _employer_key(value: str) -> frozenset[str]:
    words = [word for word in re.split(r"[^a-z0-9]+", (value or "").lower()) if word]
    return frozenset(word for word in words if word not in _CORPORATE_SUFFIXES)


def _same_employer(published: str, retrieved: str) -> bool:
    """Conservative: names match only when one token set contains the other."""
    left, right = _employer_key(published), _employer_key(retrieved)
    if not left or not right:
        return True
    return left <= right or right <= left


def _title_tokens(value: str) -> frozenset[str]:
    words = [word for word in re.split(r"[^a-z0-9]+", (value or "").lower()) if word]
    return frozenset(word for word in words if word not in _TITLE_STOPWORDS)


def _same_role(published: str, retrieved: str) -> bool:
    left, right = _title_tokens(published), _title_tokens(retrieved)
    if not left or not right:
        return True
    return bool(left & right)


def _requisition_ids(value: str) -> frozenset[str]:
    return frozenset(_REQUISITION_RE.findall((value or "").lower()))


def _same_requisition(published_url: str, final_url: str) -> bool:
    left, right = _requisition_ids(published_url), _requisition_ids(final_url)
    if not left or not right:
        return True
    return bool(left & right)


def _verify_identity(record: Any, values: dict[str, Any], final_url: str) -> dict[str, Any]:
    """Refuse content that cannot be tied to the same employer, role and requisition."""
    employer = values.get("employer")
    if isinstance(employer, str) and employer.strip() and not _same_employer(record.company, employer):
        raise IdentityMismatch("retrieved employer does not match the posting")
    title = values.get("job_title")
    if isinstance(title, str) and title.strip() and not _same_role(record.title, title):
        raise IdentityMismatch("retrieved role does not match the posting")
    if not _same_requisition(record.url, final_url):
        raise IdentityMismatch("retrieved page is a different requisition")
    return {
        "employer": employer if isinstance(employer, str) else None,
        "job_title": title if isinstance(title, str) else None,
        "final_url": final_url,
    }


def _extracted_values(result: dict[str, Any]) -> dict[str, Any]:
    item = result["outputs"]["json"]
    if item["success"] is True and isinstance(item["data"], dict):
        return item["data"]
    return {}


def _description_text(values: dict[str, Any], outputs: dict[str, dict[str, Any]]) -> str:
    lines = [
        line.strip()
        for name in ("responsibilities", "qualifications")
        for line in (values.get(name) if isinstance(values.get(name), list) else [])
        if isinstance(line, str) and line.strip()
    ]
    if lines:
        return "\n".join(lines)
    markdown = outputs["markdown"]
    if markdown["success"] is True and isinstance(markdown["data"], str):
        return markdown["data"].strip()
    return ""


def _apply_values(record: Any, values: dict[str, Any], outputs: dict[str, dict[str, Any]]) -> list[str]:
    """Fill only empty fields and report exactly which ones changed."""
    recovered: list[str] = []
    was_incomplete = needs_recovery(record)
    for attribute, source in (("title", "job_title"), ("company", "employer"), ("location", "location")):
        value = values.get(source)
        if isinstance(value, str) and value.strip() and not (getattr(record, attribute, "") or "").strip():
            setattr(record, attribute, value.strip())
            recovered.append(attribute)
    work_mode = values.get("work_mode")
    if (
        was_incomplete
        and isinstance(work_mode, str)
        and work_mode.strip().lower() in _REMOTE_MODES
        and not getattr(record, "remote", False)
    ):
        record.remote = True
        recovered.append("remote")
    if len((getattr(record, "description", "") or "").strip()) < MIN_DESCRIPTION_CHARS:
        additional = _description_text(values, outputs)
        if additional:
            record.description = (
                (getattr(record, "description", "") or "").strip() + "\n" + additional
            ).strip()[:12_000]
            recovered.append("description")
    return recovered


def enrich_record(
    record: Any,
    *,
    api_key: str,
    settings: Any,
    client: httpx.Client | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    """Fill missing description/job fields, never replace verified source facts."""
    result = scrape_url(
        record.url,
        formats={"json": True, "markdown": True},
        api_key=api_key,
        json_schema=JOB_SCHEMA,
        instructions=JOB_INSTRUCTIONS,
        max_age_ms=0 if refresh else int(settings.context_dev_cache_hours * 3_600_000),
        timeout_seconds=settings.context_dev_timeout_seconds,
        total_budget_seconds=settings.context_dev_budget_seconds,
        retries=1,
        zdr=settings.context_dev_zdr,
        client=client,
    )
    values = _extracted_values(result)
    result["identity"] = _verify_identity(record, values, result["final_url"])
    result["extracted"] = values
    result["recovered_fields"] = _apply_values(record, values, result["outputs"])
    return result


def append_audit(result: dict[str, Any], path: str) -> None:
    """Append public metadata and per-format status without secrets or page dumps."""
    dest = Path(path).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    event = {
        key: result.get(key)
        for key in ("source_url", "final_url", "retrieved_at", "request_id", "is_partial")
    }
    event["identity"] = result.get("identity")
    event["recovered_fields"] = result.get("recovered_fields", [])
    event["formats"] = {
        name: {key: info.get(key) for key in ("requested", "success", "error_code")}
        for name, info in result["outputs"].items()
    }
    event["extracted"] = result.get("extracted", {})
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
