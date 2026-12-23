from __future__ import annotations

import html
import logging
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.dedup import canonical_id, fingerprint, link_if_duplicate
from app.models import Job
from app.redirect_validator import RedirectOriginError, validate_public_https_url
from app.scheduler import (
    advance_cursor,
    classify_error_code,
    cursor_allows_poll,
    is_circuit_open,
    record_failure,
    record_success,
    retry_with_backoff,
)
from app.targeting import all_seed_queries

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class JobRecord:
    source: str
    external_id: str
    title: str
    company: str
    location: str
    remote: bool
    url: str
    description: str
    board: str = ""

    @property
    def canonical_id(self) -> str:
        return canonical_id(self.source, self.board, self.external_id)


#: Board slugs/tokens as accepted by the public ATS APIs (also enforced on phone edits).
BOARD_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


def _slug(value: str) -> str:
    if not BOARD_SLUG_RE.match(value or ""):
        raise ValueError(f"invalid board slug {value!r}")
    return value


def _safe_httpx_get(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    timeout: float = 30.0,
    headers: dict[str, str] | None = None,
    max_redirects: int = 3,
    allow_loopback_http: bool = False,
) -> httpx.Response:
    """Issue a read-only GET via ``httpx.get`` with bounded SSRF-safe redirects."""
    current = (url or "").strip()
    validate_public_https_url(current, allow_loopback_http=allow_loopback_http)
    for hop in range(max_redirects + 1):
        kwargs: dict[str, Any] = {"timeout": timeout, "follow_redirects": False}
        if params is not None and hop == 0:
            kwargs["params"] = params
        if headers is not None:
            kwargs["headers"] = headers
        response = httpx.get(current, **kwargs)
        if response.status_code not in {301, 302, 303, 307, 308}:
            return response
        location = (response.headers.get("location") or "").strip()
        if not location:
            return response
        if hop >= max_redirects:
            raise RedirectOriginError(f"exceeded maximum redirect limit ({max_redirects})")
        current = urljoin(current, location)
        validate_public_https_url(current, allow_loopback_http=allow_loopback_http)
    raise RedirectOriginError(f"exceeded maximum redirect limit ({max_redirects})")


def _safe_httpx_post(
    url: str,
    *,
    json: Any = None,
    timeout: float = 30.0,
    headers: dict[str, str] | None = None,
    allow_loopback_http: bool = False,
) -> httpx.Response:
    """Issue a POST via ``httpx.post`` after SSRF validation without following redirects."""
    current = (url or "").strip()
    validate_public_https_url(current, allow_loopback_http=allow_loopback_http)
    kwargs: dict[str, Any] = {"json": json, "timeout": timeout, "follow_redirects": False}
    if headers is not None:
        kwargs["headers"] = headers
    response = httpx.post(current, **kwargs)
    if 300 <= response.status_code < 400:
        raise RedirectOriginError(f"POST redirect refused ({response.status_code}) from {current}")
    return response


def clean_html(value: str) -> str:
    value = html.unescape(value or "")
    value = re.sub(r"<br\s*/?>", "\n", value, flags=re.IGNORECASE)
    value = re.sub(r"</(?:p|li|h\d)>", "\n", value, flags=re.IGNORECASE)
    value = re.sub(r"<[^>]+>", " ", value)
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r" *\n *", "\n", value)
    value = re.sub(r"\n\s*\n+", "\n", value)
    return value.strip()


MAX_DISCOVERY_BYTES = 4_000_000

_SENSITIVE_QUERY_RE = re.compile(
    r"([?&](?:app_key|app_id|api_key|apikey|token|key|secret|password)=)[^&\s'\"]+",
    re.IGNORECASE,
)
_REMOTE_TERM_RE = re.compile(r"\b(?:remote|télétravail|work from home|wfh)\b", re.IGNORECASE)
_NEGATED_REMOTE_RE = re.compile(
    r"\b(?:not|non|no|pas\s+de|aucun)\s+(?:a\s+)?(?:remote|télétravail|work\s+from\s+home|wfh)\b",
    re.IGNORECASE,
)


def _sanitize_error_text(exc_or_msg: BaseException | str) -> str:
    """Redact secret query parameters (e.g. Adzuna app_id/app_key) from error text."""
    return _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", str(exc_or_msg))


def _is_safe_rel_path(path: str) -> bool:
    """Return True when ``path`` is a relative '/...' path with no traversal, query, fragment, or control chars."""
    if not path.startswith("/") or path.startswith("//"):
        return False
    if any(ord(ch) < 32 or ch.isspace() for ch in path):
        return False
    if "\\" in path or "?" in path or "#" in path:
        return False
    return ".." not in path.split("/")


def _is_safe_path_segment(value: str) -> bool:
    """Return True when ``value`` is safe to interpolate as a single URL path segment."""
    if not value or value in {".", ".."}:
        return False
    if any(ord(ch) < 32 or ch.isspace() for ch in value):
        return False
    return not any(ch in value for ch in ("/", "\\", "?", "#"))


def _decode_json_payload(response: Any, *, source: str) -> Any:
    """Decode JSON response with an upper payload-size bound."""
    headers = getattr(response, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        raw_len = headers.get("content-length")
        if raw_len is not None:
            try:
                content_length = int(raw_len)
            except (TypeError, ValueError):
                content_length = None
            if content_length is not None and content_length > MAX_DISCOVERY_BYTES:
                raise ValueError(f"{source} response exceeded {MAX_DISCOVERY_BYTES} bytes")
    content = getattr(response, "content", None)
    if isinstance(content, (bytes, bytearray)) and len(content) > MAX_DISCOVERY_BYTES:
        raise ValueError(f"{source} response exceeded {MAX_DISCOVERY_BYTES} bytes")
    return response.json()


def _is_remote_text(header_text: str, desc_head: str = "") -> bool:
    """Return True when title/location/remoteType or unnegated description head signals remote work."""
    if _REMOTE_TERM_RE.search(header_text or ""):
        return True
    return bool(desc_head and _REMOTE_TERM_RE.search(desc_head) and not _NEGATED_REMOTE_RE.search(desc_head))


def _safe_public_url(candidate: Any, fallback: str) -> str:
    """Return ``candidate`` when it is a safe public HTTPS URL, else validated ``fallback``."""
    for raw in (str(candidate or "").strip(), fallback):
        if raw:
            try:
                validate_public_https_url(raw)
                return raw
            except RedirectOriginError:
                continue
    return fallback


def greenhouse_jobs(token: str, timeout: float = 30.0) -> list[JobRecord]:
    slug = _slug(token)
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    response = _safe_httpx_get(url, timeout=timeout)
    response.raise_for_status()
    payload = _decode_json_payload(response, source="greenhouse")
    items = payload.get("jobs", []) if isinstance(payload, dict) else []
    records: list[JobRecord] = []
    for item in items:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        ext_id = str(item["id"]).strip()
        if not ext_id:
            continue
        location = (item.get("location") or {}).get("name", "") if isinstance(item.get("location"), dict) else ""
        fallback_url = (
            f"https://boards.greenhouse.io/{slug}/jobs/{ext_id}"
            if _is_safe_path_segment(ext_id)
            else f"https://boards.greenhouse.io/{slug}"
        )
        records.append(JobRecord(
            source="greenhouse",
            external_id=ext_id,
            title=str(item.get("title") or ""),
            company=token,
            location=location,
            remote="remote" in location.lower(),
            url=_safe_public_url(item.get("absolute_url"), fallback_url),
            description=clean_html(str(item.get("content") or "")),
            board=token.lower(),
        ))
    return records


def lever_jobs(company: str, timeout: float = 30.0) -> list[JobRecord]:
    slug = _slug(company)
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    response = _safe_httpx_get(url, timeout=timeout)
    response.raise_for_status()
    payload = _decode_json_payload(response, source="lever")
    items = payload if isinstance(payload, list) else []
    records: list[JobRecord] = []
    for item in items:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        ext_id = str(item.get("id") or "").strip()
        if not ext_id:
            continue
        categories = item.get("categories") if isinstance(item.get("categories"), dict) else {}
        location = str(categories.get("location", ""))
        description = "\n".join([
            clean_html(str(item.get("description", ""))),
            clean_html(str(item.get("additional", ""))),
        ]).strip()
        fallback_url = (
            f"https://jobs.lever.co/{slug}/{ext_id}"
            if _is_safe_path_segment(ext_id)
            else f"https://jobs.lever.co/{slug}"
        )
        records.append(JobRecord(
            source="lever",
            external_id=ext_id,
            title=str(item.get("text", "")),
            company=company,
            location=location,
            remote="remote" in location.lower() or str(item.get("workplaceType") or "").lower() == "remote",
            url=_safe_public_url(item.get("hostedUrl"), fallback_url),
            description=description,
            board=company.lower(),
        ))
    return records


ASHBY_BOARD_API = "https://api.ashbyhq.com/posting-api/job-board/{org}"


def _ashby_location(item: dict[str, Any]) -> str:
    names = [str(item.get("location") or "").strip()]
    names += [str(extra.get("location") or "").strip() for extra in item.get("secondaryLocations") or [] if isinstance(extra, dict)]
    unique: list[str] = []
    for name in names:
        if name and name not in unique:
            unique.append(name)
    return "; ".join(unique)


def ashby_record(org: str, item: dict[str, Any]) -> JobRecord | None:
    """Normalize one posting from Ashby's public job-board API (None for unlisted postings)."""
    if item.get("isListed") is False or not item.get("id"):
        return None
    ext_id = str(item["id"]).strip()
    if not ext_id:
        return None
    location = _ashby_location(item)
    remote = bool(item.get("isRemote")) or str(item.get("workplaceType") or "").lower() == "remote" or "remote" in location.lower()
    description = str(item.get("descriptionPlain") or "").strip() or clean_html(str(item.get("descriptionHtml") or ""))
    fallback_url = (
        f"https://jobs.ashbyhq.com/{org}/{ext_id}"
        if _is_safe_path_segment(org) and _is_safe_path_segment(ext_id)
        else "https://jobs.ashbyhq.com"
    )
    return JobRecord(
        source="ashby",
        external_id=ext_id,
        title=str(item.get("title") or "").strip(),
        company=org,
        location=location,
        remote=remote,
        url=_safe_public_url(item.get("jobUrl"), fallback_url),
        description=description,
        board=org.lower(),
    )


def ashby_jobs(org: str, timeout: float = 30.0) -> list[JobRecord]:
    """Read-only GET of an organization's public Ashby job board."""
    url = ASHBY_BOARD_API.format(org=_slug(org))
    response = _safe_httpx_get(
        url,
        params={"includeCompensation": "false"},
        timeout=timeout,
        headers={"Accept": "application/json"},
    )
    response.raise_for_status()
    payload = _decode_json_payload(response, source="ashby")
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise ValueError("Ashby job board response has no jobs list")
    records = [ashby_record(org, item) for item in payload["jobs"] if isinstance(item, dict)]
    return [record for record in records if record is not None]


def workable_jobs(company: str, timeout: float = 30.0) -> list[JobRecord]:
    slug = _slug(company)
    url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}"
    response = _safe_httpx_get(url, timeout=timeout, headers={"Accept": "application/json"})
    response.raise_for_status()
    payload = _decode_json_payload(response, source="workable")
    items = payload.get("jobs", []) if isinstance(payload, dict) else []
    records: list[JobRecord] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        city = item.get("city") or ""
        country = item.get("country") or ""
        location = f"{city}, {country}".strip(", ")
        telecommuting = bool(item.get("telecommuting") or False)
        raw_code = item.get("shortcode") if item.get("shortcode") is not None else item.get("id")
        shortcode = str(raw_code or "").strip()
        if not shortcode:
            continue
        fallback_url = (
            f"https://apply.workable.com/{slug}/j/{shortcode}/"
            if _is_safe_path_segment(shortcode)
            else f"https://apply.workable.com/{slug}/"
        )
        records.append(JobRecord(
            source="workable",
            external_id=shortcode,
            title=str(item.get("title") or ""),
            company=company,
            location=location,
            remote=telecommuting or "remote" in location.lower(),
            url=_safe_public_url(item.get("url"), fallback_url),
            description=clean_html(str(item.get("description") or "")),
            board=company.lower(),
        ))
    return records


def breezy_jobs(company: str, timeout: float = 30.0) -> list[JobRecord]:
    slug = _slug(company)
    url = f"https://{slug}.breezy.hr/json"
    response = _safe_httpx_get(url, timeout=timeout, headers={"Accept": "application/json"})
    response.raise_for_status()
    payload = _decode_json_payload(response, source="breezy")
    items = payload if isinstance(payload, list) else []
    records: list[JobRecord] = []
    for item in items:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        loc_obj = item.get("location") if isinstance(item.get("location"), dict) else {}
        loc_name = str(loc_obj.get("name") or "")
        is_remote = bool(loc_obj.get("is_remote") or "remote" in loc_name.lower())
        pos_id = str(item.get("id") or "").strip()
        if not pos_id:
            continue
        fallback_url = (
            f"https://{slug}.breezy.hr/p/{pos_id}"
            if _is_safe_path_segment(pos_id)
            else f"https://{slug}.breezy.hr"
        )
        records.append(JobRecord(
            source="breezy",
            external_id=pos_id,
            title=str(item.get("name") or item.get("title") or ""),
            company=company,
            location=loc_name,
            remote=is_remote,
            url=_safe_public_url(item.get("url"), fallback_url),
            description=clean_html(str(item.get("description") or "")),
            board=company.lower(),
        ))
    return records


def recruitee_jobs(company: str, timeout: float = 30.0) -> list[JobRecord]:
    slug_company = _slug(company)
    url = f"https://{slug_company}.recruitee.com/api/offers"
    response = _safe_httpx_get(url, timeout=timeout, headers={"Accept": "application/json"})
    response.raise_for_status()
    payload = _decode_json_payload(response, source="recruitee")
    items = payload.get("offers", []) if isinstance(payload, dict) else []
    records: list[JobRecord] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_slug = item.get("slug") if item.get("slug") is not None else item.get("id")
        slug = str(raw_slug or "").strip()
        if not slug:
            continue
        location = str(item.get("location") or item.get("city") or "")
        remote = bool(item.get("remote") or "remote" in location.lower())
        fallback_url = (
            f"https://{slug_company}.recruitee.com/o/{slug}"
            if _is_safe_path_segment(slug)
            else f"https://{slug_company}.recruitee.com"
        )
        records.append(JobRecord(
            source="recruitee",
            external_id=slug,
            title=str(item.get("title") or ""),
            company=company,
            location=location,
            remote=remote,
            url=_safe_public_url(item.get("careers_url"), fallback_url),
            description=clean_html(str(item.get("description") or "")),
            board=company.lower(),
        ))
    return records


def smartrecruiters_jobs(company: str, timeout: float = 30.0) -> list[JobRecord]:
    """Read-only GET of a company's public SmartRecruiters postings API."""
    slug = _slug(company)
    url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
    response = _safe_httpx_get(url, timeout=timeout, headers={"Accept": "application/json"})
    response.raise_for_status()
    payload = _decode_json_payload(response, source="smartrecruiters")
    items = payload.get("content", []) if isinstance(payload, dict) else []
    records: list[JobRecord] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_id = item.get("id") if item.get("id") is not None else item.get("uuid")
        ext_id = str(raw_id or "").strip()
        if not ext_id:
            continue
        loc_obj = item.get("location") if isinstance(item.get("location"), dict) else {}
        loc_parts = [str(loc_obj.get(k) or "").strip() for k in ("city", "region", "country") if loc_obj.get(k)]
        location = ", ".join(loc_parts)
        is_remote = bool(loc_obj.get("remote")) or "remote" in location.lower()
        comp_name = str((item.get("company") or {}).get("name") or company) if isinstance(item.get("company"), dict) else company
        fallback_url = (
            f"https://jobs.smartrecruiters.com/{slug}/{ext_id}"
            if _is_safe_path_segment(ext_id)
            else f"https://jobs.smartrecruiters.com/{slug}"
        )
        posting_url = _safe_public_url(item.get("postingUrl"), fallback_url)
        job_ad = item.get("jobAd") if isinstance(item.get("jobAd"), dict) else {}
        sections = job_ad.get("sections") if isinstance(job_ad.get("sections"), dict) else {}
        desc_parts = [
            clean_html(str((sections.get(sec) or {}).get("text") or ""))
            for sec in ("companyDescription", "jobDescription", "qualifications", "additionalInformation")
            if isinstance(sections.get(sec), dict)
        ]
        description = "\n".join(p for p in desc_parts if p).strip() or clean_html(str(item.get("description") or ""))
        records.append(JobRecord(
            source="smartrecruiters",
            external_id=ext_id,
            title=str(item.get("name") or item.get("title") or "").strip(),
            company=comp_name,
            location=location,
            remote=is_remote,
            url=posting_url,
            description=description,
            board=slug.lower(),
        ))
    return records


def generic_feed_jobs(feed_url: str, timeout: float = 30.0) -> list[JobRecord]:
    """Read-only GET of a configured JSON job feed URL (public https:// or loopback http:// only)."""
    cleaned_url = (feed_url or "").strip()
    validate_public_https_url(cleaned_url, allow_loopback_http=True)
    parts = urlsplit(cleaned_url)
    host = (parts.hostname or "").lower().rstrip(".")
    is_loopback_feed = host in {"127.0.0.1", "localhost", "::1"}
    response = _safe_httpx_get(
        cleaned_url,
        timeout=timeout,
        headers={"Accept": "application/json"},
        max_redirects=0,
        allow_loopback_http=True,
    )
    response.raise_for_status()
    payload = _decode_json_payload(response, source="generic")
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        raw_items = payload.get("jobs") or payload.get("items") or payload.get("results") or []
        items = raw_items if isinstance(raw_items, list) else []
    else:
        items = []
    board = host or "feed"
    records: list[JobRecord] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        ext_id = str(item.get("id") or item.get("external_id") or item.get("url") or "")
        job_url = str(item.get("url") or item.get("apply_url") or "").strip()
        if not ext_id or not job_url:
            continue
        try:
            validate_public_https_url(job_url, allow_loopback_http=is_loopback_feed)
        except RedirectOriginError:
            continue
        location = str(item.get("location") or "")
        records.append(JobRecord(
            source="generic",
            external_id=ext_id,
            title=str(item.get("title") or item.get("name") or "").strip(),
            company=str(item.get("company") or board).strip(),
            location=location,
            remote=bool(item.get("remote")) or "remote" in location.lower(),
            url=job_url,
            description=clean_html(str(item.get("description") or "")),
            board=board,
        ))
    return records


WORKDAY_SPEC_RE = re.compile(r"^[A-Za-z0-9_-]+:wd\d+:[A-Za-z0-9_.-]+$")
DEFAULT_DISCOVERY_QUERIES: tuple[str, ...] = (
    "fraud",
    "collections",
    "accounts receivable",
    "accounts payable",
    "loss mitigation",
    "credit",
    "disputes",
    "fraude",
    "recouvrement",
    "risques",
)


_WORKDAY_HEADERS = {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}


def _fetch_workday_detail(
    tenant: str,
    cluster: str,
    site: str,
    ext_path: str,
    timeout: float,
) -> tuple[dict[str, Any], bool]:
    """Best-effort fetch of Workday CXS job detail. Returns ``(info_dict, rate_limited)``."""
    if not _is_safe_rel_path(ext_path):
        return {}, False
    expected_host = f"{tenant}.{cluster}.myworkdayjobs.com".lower()
    detail_url = f"https://{expected_host}/wday/cxs/{tenant}/{site}{ext_path}"
    try:
        validate_public_https_url(detail_url)
        if (urlsplit(detail_url).hostname or "").lower() != expected_host:
            return {}, False
        resp = _safe_httpx_get(detail_url, timeout=timeout, headers=_WORKDAY_HEADERS, max_redirects=0)
        if resp.status_code == 429:
            return {}, True
        if resp.status_code != 200:
            return {}, False
        payload = _decode_json_payload(resp, source="workday-detail")
        info = payload.get("jobPostingInfo") if isinstance(payload, dict) else None
        return (info if isinstance(info, dict) else {}), False
    except (httpx.HTTPError, RedirectOriginError, ValueError, TypeError):
        return {}, False


def workday_jobs(
    site_spec: str,
    queries: Iterable[str] | None = None,
    timeout: float = 30.0,
    limit_per_query: int = 20,
    query_delay: float = 0.35,
    fetch_details: bool = True,
) -> list[JobRecord]:
    """Fetch public job postings from a Workday CXS JSON endpoint."""
    if not WORKDAY_SPEC_RE.match(site_spec or ""):
        raise ValueError(f"invalid workday site spec {site_spec!r}")
    tenant, cluster, site = site_spec.split(":", 2)
    endpoint = f"https://{tenant}.{cluster}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
    validate_public_https_url(endpoint)
    base_url = f"https://{tenant}.{cluster}.myworkdayjobs.com/{site}"
    seen_ids: set[str] = set()
    records: list[JobRecord] = []
    detail_rate_limited = False
    query_list = list(queries) if queries else list(DEFAULT_DISCOVERY_QUERIES)
    for idx, term in enumerate(query_list):
        if idx > 0 and query_delay > 0:
            time.sleep(query_delay)
        resp = _safe_httpx_post(
            endpoint,
            json={"appliedFacets": {}, "limit": limit_per_query, "offset": 0, "searchText": term},
            timeout=timeout,
            headers=_WORKDAY_HEADERS,
        )
        if resp.status_code == 429 and records:
            logger.warning("Workday %s rate-limited (429) on query %r; keeping %d records", site_spec, term, len(records))
            break
        resp.raise_for_status()
        payload = _decode_json_payload(resp, source="workday")
        raw_postings = payload.get("jobPostings", []) if isinstance(payload, dict) else []
        if not isinstance(raw_postings, list):
            continue
        for item in raw_postings:
            if not isinstance(item, dict):
                continue
            ext_path = str(item.get("externalPath") or "").strip()
            raw_bullets = item.get("bulletFields")
            bullets = [str(b) for b in raw_bullets if b] if isinstance(raw_bullets, list) else []
            ext_id = bullets[0] if bullets else ext_path
            if not ext_id or ext_id in seen_ids:
                continue
            job_url = f"{base_url}{ext_path}" if _is_safe_rel_path(ext_path) else base_url
            try:
                validate_public_https_url(job_url)
            except RedirectOriginError:
                continue
            seen_ids.add(ext_id)
            title = str(item.get("title") or "").strip()
            location = str(item.get("locationsText") or "").strip()
            remote_type = str(item.get("remoteType") or "").strip()
            description = " | ".join(x for x in [title, location, *bullets] if x)

            if fetch_details and not detail_rate_limited and _is_safe_rel_path(ext_path):
                if query_delay > 0:
                    time.sleep(min(0.15, query_delay))
                info, detail_rate_limited = _fetch_workday_detail(tenant, cluster, site, ext_path, timeout)
                if detail_rate_limited:
                    logger.warning("Workday %s detail endpoint rate-limited (429); skipping further detail fetches", site_spec)
                if info:
                    full_desc = clean_html(str(info.get("jobDescription") or ""))
                    if full_desc:
                        description = full_desc
                    locs: list[str] = []
                    primary_loc = str(info.get("location") or "").strip()
                    if primary_loc:
                        locs.append(primary_loc)
                    raw_extras = info.get("additionalLocations")
                    if isinstance(raw_extras, list):
                        for extra in raw_extras:
                            extra_s = str(extra or "").strip()
                            if extra_s and extra_s not in locs:
                                locs.append(extra_s)
                    if locs:
                        location = "; ".join(locs)
                    remote_type = str(info.get("remoteType") or remote_type).strip()

            is_remote = _is_remote_text(f"{location} {title} {remote_type}", description[:300])
            records.append(
                JobRecord(
                    source="workday",
                    external_id=ext_id,
                    title=title,
                    company=tenant,
                    location=location,
                    remote=is_remote,
                    url=job_url,
                    description=description,
                    board=f"{tenant}:{site}".lower(),
                )
            )
    return records


def adzuna_jobs(
    country: str,
    app_id: str,
    app_key: str,
    queries: Iterable[str] | None = None,
    timeout: float = 30.0,
    results_per_page: int = 25,
    query_delay: float = 0.25,
) -> list[JobRecord]:
    """Fetch public job postings from the Adzuna search API using EN/FR seed queries."""
    cc = _slug(country).lower()
    if not re.fullmatch(r"[a-z]{2}", cc):
        raise ValueError(f"invalid adzuna country code {country!r}")
    if not app_id or not app_key:
        return []
    seen_ids: set[str] = set()
    records: list[JobRecord] = []
    query_list = list(queries) if queries else list(all_seed_queries())
    for idx, term in enumerate(query_list):
        if idx > 0 and query_delay > 0:
            time.sleep(query_delay)
        try:
            resp = _safe_httpx_get(
                f"https://api.adzuna.com/v1/api/jobs/{cc}/search/1",
                params={
                    "app_id": app_id,
                    "app_key": app_key,
                    "what": term,
                    "results_per_page": results_per_page,
                    "content-type": "application/json",
                },
                timeout=timeout,
                headers={"Accept": "application/json"},
                max_redirects=0,
            )
            if resp.status_code == 429 and records:
                logger.warning("Adzuna %s rate-limited (429) on query %r; keeping %d records", cc, term, len(records))
                break
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise httpx.HTTPStatusError(
                _sanitize_error_text(exc),
                request=exc.request,
                response=exc.response,
            ) from None
        except httpx.RequestError as exc:
            raise httpx.RequestError(_sanitize_error_text(exc), request=exc.request) from None
        payload = _decode_json_payload(resp, source="adzuna")
        raw_results = payload.get("results", []) if isinstance(payload, dict) else []
        if not isinstance(raw_results, list):
            continue
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            ext_id = str(item.get("id") or "").strip()
            job_url = str(item.get("redirect_url") or "").strip()
            if not ext_id or not job_url or ext_id in seen_ids:
                continue
            try:
                validate_public_https_url(job_url)
            except RedirectOriginError:
                continue
            seen_ids.add(ext_id)
            title = clean_html(str(item.get("title") or ""))
            company = str((item.get("company") or {}).get("display_name") or "").strip()
            location = str((item.get("location") or {}).get("display_name") or "").strip()
            desc = clean_html(str(item.get("description") or ""))
            is_remote = _is_remote_text(f"{title} {location}", desc[:300])
            records.append(
                JobRecord(
                    source="adzuna",
                    external_id=ext_id,
                    title=title,
                    company=company or f"adzuna-{cc}",
                    location=location,
                    remote=is_remote,
                    url=job_url,
                    description=desc,
                    board=cc,
                )
            )
    return records


_BOARD_HTML_TIMEOUT_CEILING = 20.0
_BOARD_HTML_HEADERS = {
    "Accept": "text/html,application/xhtml+xml",
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "en-CA,en;q=0.9,fr-CA;q=0.8",
}
_BLOCKED_HTML_MARKERS = (
    "verify you are human",
    "captcha",
    "authwall",
    "unusual traffic",
    "security check",
    "are you a robot",
)


def _bounded_timeout(timeout: float, *, default: float = 20.0, ceiling: float = _BOARD_HTML_TIMEOUT_CEILING) -> float:
    try:
        value = float(timeout)
    except (TypeError, ValueError):
        value = default
    if value <= 0:
        value = default
    return min(max(value, 1.0), ceiling)


def _looks_blocked_html(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _BLOCKED_HTML_MARKERS)


def _safe_board_html_get(url: str, *, timeout: float, params: dict[str, Any] | None = None) -> str | None:
    bounded = _bounded_timeout(timeout)
    resp = _safe_httpx_get(
        url,
        params=params,
        timeout=bounded,
        headers=_BOARD_HTML_HEADERS,
        max_redirects=0,
    )
    if resp.status_code == 303:
        from app.workday_form import classify_http_liveness_error

        classified = classify_http_liveness_error(
            resp.status_code,
            platform="board",
            location=resp.headers.get("location") or "",
            body_text=getattr(resp, "text", "") or "",
        )
        reason = classified[0] if classified else "form_unavailable"
        logger.warning("board fetch returned HTTP 303 (%s): %s", urlsplit(url).hostname, reason)
        return None
    if resp.status_code in {403, 429} or resp.status_code >= 400:
        from app.workday_form import classify_http_liveness_error

        classified = classify_http_liveness_error(
            resp.status_code,
            platform="board",
            location=resp.headers.get("location") or "",
            body_text=getattr(resp, "text", "") or "",
        )
        reason = classified[0] if classified else f"http_{resp.status_code}"
        logger.warning("board fetch blocked or failed (%s): HTTP %s (%s)", urlsplit(url).hostname, resp.status_code, reason)
        return None
    text = getattr(resp, "text", "") or ""
    if len(text.encode("utf-8")) > MAX_DISCOVERY_BYTES:
        logger.warning("board fetch exceeded size limit: %s", urlsplit(url).hostname)
        return None
    if _looks_blocked_html(text):
        logger.warning("board fetch returned anti-bot challenge: %s", urlsplit(url).hostname)
        return None
    return text


def indeed_jobs(
    query: str = "fraud",
    location: str = "Ottawa, ON",
    *,
    country: str = "ca",
    timeout: float = 20.0,
) -> list[JobRecord]:
    """Read-only Indeed search page fetch and posting extraction."""
    from app.indeed_form import extract_indeed_postings

    cc = (country or "").strip().lower()
    if not re.fullmatch(r"[a-z]{2,5}", cc):
        raise ValueError(f"invalid indeed country code {country!r}")
    q = (query or "").strip()
    if not q:
        return []
    base_url = f"https://{cc}.indeed.com"
    text = _safe_board_html_get(
        f"{base_url}/jobs",
        params={"q": q, "l": (location or "").strip()},
        timeout=timeout,
    )
    if text is None:
        return []
    records: list[JobRecord] = []
    for posting in extract_indeed_postings(text, base_url=base_url):
        fallback_url = f"{base_url}/viewjob?jk={posting.external_id}"
        records.append(
            JobRecord(
                source="indeed",
                external_id=posting.external_id,
                title=posting.title,
                company=posting.company or "Indeed",
                location=posting.location,
                remote=posting.remote,
                url=_safe_public_url(posting.url, fallback_url),
                description=clean_html(posting.description),
                board=cc,
            )
        )
    return records


def linkedin_jobs(
    keywords: str = "fraud",
    location: str = "Ottawa, Ontario, Canada",
    *,
    timeout: float = 20.0,
) -> list[JobRecord]:
    """Read-only LinkedIn public jobs search page fetch and posting extraction."""
    from app.linkedin_form import extract_linkedin_postings

    kw = (keywords or "").strip()
    if not kw:
        return []
    text = _safe_board_html_get(
        "https://www.linkedin.com/jobs/search",
        params={"keywords": kw, "location": (location or "").strip()},
        timeout=timeout,
    )
    if text is None:
        return []
    records: list[JobRecord] = []
    for posting in extract_linkedin_postings(text):
        fallback_url = f"https://www.linkedin.com/jobs/view/{posting.external_id}/"
        records.append(
            JobRecord(
                source="linkedin",
                external_id=posting.external_id,
                title=posting.title,
                company=posting.company or "LinkedIn",
                location=posting.location,
                remote=posting.remote,
                url=_safe_public_url(posting.url, fallback_url),
                description=clean_html(posting.description),
                board="linkedin",
            )
        )
    return records


def glassdoor_jobs(
    keywords: str = "fraud",
    location: str = "Ottawa, ON",
    *,
    base_url: str = "https://www.glassdoor.ca",
    timeout: float = 20.0,
) -> list[JobRecord]:
    """Read-only Glassdoor public jobs search page fetch and posting extraction."""
    from app.glassdoor_form import extract_glassdoor_postings

    cleaned_base = (base_url or "").strip().rstrip("/")
    validate_public_https_url(cleaned_base)
    host = (urlsplit(cleaned_base).hostname or "").lower().rstrip(".")
    if not (host == "glassdoor.ca" or host.endswith(".glassdoor.ca") or host == "glassdoor.com" or host.endswith(".glassdoor.com")):
        raise ValueError(f"invalid Glassdoor base URL: {base_url!r}")
    kw = (keywords or "").strip()
    if not kw:
        return []
    text = _safe_board_html_get(
        f"{cleaned_base}/Job/index.htm",
        params={"keyword": kw, "location": (location or "").strip()},
        timeout=timeout,
    )
    if text is None:
        return []
    records: list[JobRecord] = []
    for posting in extract_glassdoor_postings(text, base_url=cleaned_base):
        fallback_url = f"{cleaned_base}/partner/jobListing.htm?jobListingId={posting.external_id}"
        description = clean_html(posting.description)
        if posting.salary:
            description = f"{description}\n{posting.salary}".strip()
        records.append(
            JobRecord(
                source="glassdoor",
                external_id=posting.external_id,
                title=posting.title,
                company=posting.company or "Glassdoor",
                location=posting.location,
                remote=posting.remote,
                url=_safe_public_url(posting.url, fallback_url),
                description=description,
                board="glassdoor",
            )
        )
    return records


def agora_company_jobs(
    careers_url: str = "https://jobs.agora.com/jobs",
    *,
    timeout: float = 20.0,
) -> list[JobRecord]:
    """Read-only fetch of an Agora company careers page via the universal extractor."""
    from app.redirect_validator import host_matches_domain
    from app.universal_portal_extractor import AGORA_DOMAINS, extract_portal_postings

    cleaned = (careers_url or "").strip()
    validate_public_https_url(cleaned)
    host = (urlsplit(cleaned).hostname or "").lower().rstrip(".")
    if not any(host_matches_domain(host, domain) for domain in AGORA_DOMAINS):
        raise ValueError(f"agora_company_jobs requires an Agora portal URL: {careers_url!r}")
    text = _safe_board_html_get(cleaned, timeout=timeout)
    if text is None:
        return []
    records: list[JobRecord] = []
    for posting in extract_portal_postings(
        text,
        base_url=cleaned,
        source="agora",
        default_company="Agora",
    ):
        ext_id = posting.external_id.strip()
        if not ext_id:
            continue
        records.append(
            JobRecord(
                source="agora",
                external_id=ext_id,
                title=posting.title,
                company=posting.company or "Agora",
                location=posting.location,
                remote=posting.remote,
                url=_safe_public_url(posting.url, cleaned),
                description=clean_html(posting.description),
                board=host or "agora",
            )
        )
    return records


def bank_portal_jobs(
    timeout: float = 20.0,
    queries: Iterable[str] | None = None,
    *,
    mappings: dict[str, Any] | None = None,
) -> list[JobRecord]:
    """Discover jobs from configured Canadian bank/fintech portals."""
    from app.portal_mappings import CANADIAN_BANK_MAPPINGS, get_portal_mapping

    portal_mappings: dict[str, Any] = dict(mappings) if mappings is not None else dict(CANADIAN_BANK_MAPPINGS)
    if "bank_of_canada" not in portal_mappings:
        boc = get_portal_mapping("bank_of_canada")
        if boc is not None:
            portal_mappings["bank_of_canada"] = boc

    bounded = _bounded_timeout(timeout)
    records: list[JobRecord] = []
    for portal_key, mapping in portal_mappings.items():
        platform = str(getattr(mapping, "ats_platform", "") or "").strip().lower()
        cfg = getattr(mapping, "ats_config", {}) or {}
        try:
            if platform == "workday":
                tenant = str(cfg.get("tenant") or getattr(mapping, "portal_key", portal_key)).strip()
                site = str(cfg.get("site") or tenant).strip()
                cluster = str(cfg.get("cluster") or "").strip()
                if not cluster:
                    portal_host = (urlsplit(str(getattr(mapping, "portal_url", ""))).hostname or "").lower()
                    host_match = re.fullmatch(
                        rf"{re.escape(tenant.lower())}\.(wd\d+)\.myworkdayjobs\.com",
                        portal_host or "",
                    )
                    cluster = host_match.group(1) if host_match else "wd1"
                if not (tenant and site and cluster) or not re.fullmatch(r"[A-Za-z0-9_-]+", tenant):
                    continue
                spec = f"{tenant}:{cluster}:{site}"
                records.extend(workday_jobs(spec, queries=queries, timeout=bounded))
            elif platform == "greenhouse":
                token = str(cfg.get("board_token") or getattr(mapping, "portal_key", portal_key)).strip()
                if not token:
                    continue
                records.extend(greenhouse_jobs(token, timeout=bounded))
        except SOURCE_FAILURES as exc:
            logger.warning(
                "bank portal discovery failed for %s: %s",
                portal_key,
                _sanitize_error_text(exc),
            )
            continue
    return records


class _GovListingParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._active: list[dict[str, Any]] = []
        self.items: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "a":
            ad = {k.lower(): (v or "") for k, v in attrs}
            self._active.append({"href": ad.get("href", "").strip(), "text": [], "depth": 0})
        elif self._active:
            self._active[-1]["depth"] += 1

    def handle_data(self, data: str) -> None:
        if self._active:
            self._active[-1]["text"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if not self._active:
            return
        t = tag.lower()
        if t == "a":
            item = self._active.pop()
            self.items.append(
                {
                    "href": item["href"],
                    "text": " ".join(" ".join(item["text"]).split()),
                }
            )
        elif self._active and self._active[-1]["depth"] > 0:
            self._active[-1]["depth"] -= 1


_GOV_PORTAL_PARSERS: dict[str, tuple[Any, str]] = {
    "gc_jobs": ("parse_gc_jobs_ref", "poster_id"),
    "ottawa_careers": ("parse_ottawa_ref", "job_id"),
    "ops_careers": ("parse_ops_ref", "job_id"),
    "gatineau_careers": ("parse_gatineau_ref", "position_id"),
    "quebec_emploi": ("parse_quebec_emploi_ref", "offer_id"),
}


def canadian_gov_jobs(
    timeout: float = 20.0,
    *,
    portal_keys: Iterable[str] | None = None,
) -> list[JobRecord]:
    """Discover public-sector postings from Canadian government career portals."""
    from app import canadian_gov_portals as cgp
    from app.portal_mappings import get_portal_mapping

    keys = list(portal_keys) if portal_keys is not None else list(_GOV_PORTAL_PARSERS)
    bounded = _bounded_timeout(timeout)
    records: list[JobRecord] = []
    for portal_key in keys:
        parser_spec = _GOV_PORTAL_PARSERS.get(portal_key)
        mapping = get_portal_mapping(portal_key)
        if parser_spec is None or mapping is None:
            continue
        parser_name, id_attr = parser_spec
        parser = getattr(cgp, parser_name, None)
        if parser is None:
            continue
        cfg = getattr(mapping, "ats_config", {}) or {}
        base_url = str(cfg.get("base_url") or getattr(mapping, "portal_url", "")).strip().rstrip("/")
        if not base_url:
            continue
        listing_url = f"{base_url}/jobs?lang=en" if portal_key == "gc_jobs" else base_url
        try:
            validate_public_https_url(listing_url)
            html_text = _safe_board_html_get(listing_url, timeout=bounded)
        except SOURCE_FAILURES as exc:
            logger.warning(
                "government portal discovery failed for %s: %s",
                portal_key,
                _sanitize_error_text(exc),
            )
            continue
        if not html_text:
            continue
        listing_parser = _GovListingParser()
        try:
            listing_parser.feed(html_text)
            listing_parser.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("government portal listing parse failed for %s: %s", portal_key, exc)
            continue
        seen_ids: set[str] = set()
        for item in listing_parser.items:
            href = item.get("href", "")
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
                continue
            resolved = urljoin(base_url + "/", href)
            try:
                validate_public_https_url(resolved)
            except RedirectOriginError:
                continue
            ref = parser(resolved)
            if ref is None:
                continue
            ext_id = str(getattr(ref, id_attr, "") or "").strip()
            if not ext_id or ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            apply_url = str(getattr(ref, "apply_url", "") or resolved)
            title = item.get("text") or f"{mapping.portal_name} job {ext_id}"
            location = "Canada" if portal_key == "gc_jobs" else (
                "Québec, QC" if portal_key == "quebec_emploi" else "Ottawa, ON"
            )
            records.append(
                JobRecord(
                    source=portal_key,
                    external_id=ext_id,
                    title=title,
                    company=mapping.portal_name,
                    location=location,
                    remote=_is_remote_text(f"{title} {location}"),
                    url=_safe_public_url(resolved, apply_url),
                    description="",
                    board=portal_key,
                )
            )
    return records


#: A failing board must not stop discovery of the others.
SOURCE_FAILURES: tuple[type[Exception], ...] = (
    httpx.HTTPError,
    TimeoutError,
    ConnectionError,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
)


@dataclass(slots=True)
class DiscoveryRun:
    """Postings found plus which boards were fetched completely (for feed-absence hints)."""

    records: list[JobRecord] = field(default_factory=list)
    complete_boards: list[tuple[str, str]] = field(default_factory=list)
    skipped_boards: list[tuple[str, str, str]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    #: Postings whose missing fields were filled by the opt-in Context.dev fallback.
    recovered: list[dict[str, Any]] = field(default_factory=list)


def configured_sources(settings: Settings) -> list[tuple[str, str]]:
    sources = [("greenhouse", token) for token in settings.greenhouse_board_list]
    sources += [("lever", company) for company in settings.lever_company_list]
    sources += [("ashby", org) for org in settings.ashby_org_list]
    sources += [("workable", company) for company in settings.workable_company_list]
    sources += [("breezy", company) for company in settings.breezy_company_list]
    sources += [("recruitee", company) for company in settings.recruitee_company_list]
    sources += [("smartrecruiters", company) for company in settings.smartrecruiters_company_list]
    sources += [("workday", spec) for spec in settings.workday_site_list]
    sources += [("adzuna", country) for country in settings.adzuna_country_list]
    sources += [("generic", feed_url) for feed_url in settings._csv(settings.generic_feed_urls)]
    return sources


_FETCHERS = {
    "greenhouse": greenhouse_jobs,
    "lever": lever_jobs,
    "ashby": ashby_jobs,
    "workable": workable_jobs,
    "breezy": breezy_jobs,
    "recruitee": recruitee_jobs,
    "smartrecruiters": smartrecruiters_jobs,
    "generic": generic_feed_jobs,
    "indeed": indeed_jobs,
    "linkedin": linkedin_jobs,
    "glassdoor": glassdoor_jobs,
    "agora": agora_company_jobs,
}


def _context_dev_recover(run: DiscoveryRun, settings: Settings) -> None:
    """Fill missing fields on incomplete postings within the configured budget.

    ATS APIs stay the primary source: only empty fields are filled, the call
    budget bounds cost, and any failure leaves the posting untouched and
    unresolved (never closed, never authorized).
    """
    from app.context_dev import ContextDevError, append_audit, enrich_record, needs_recovery

    if settings.context_dev_max_calls_per_run <= 0:
        return
    key = settings.context_dev_api_key or settings.context_api_key
    if not key:
        run.errors.append("context_dev: enabled but CONTEXT_DEV_API_KEY is not configured")
        return
    pending = [record for record in run.records if needs_recovery(record)]
    for record in pending[: settings.context_dev_max_calls_per_run]:
        try:
            result = enrich_record(record, api_key=key, settings=settings)
            append_audit(result, settings.context_dev_audit_path)
        except (ContextDevError, ValueError, OSError) as exc:
            # Transport, policy and account errors are NOT evidence a posting closed.
            logger.warning("context_dev fallback unavailable for %s (%s)", record.url, type(exc).__name__)
            run.errors.append(f"context_dev:{record.source}:{record.external_id}: {type(exc).__name__}")
            continue
        if result["recovered_fields"]:
            run.recovered.append(
                {
                    "source": record.source,
                    "external_id": record.external_id,
                    "fields": result["recovered_fields"],
                    "source_url": result["source_url"],
                    "final_url": result["final_url"],
                }
            )


def discover_run(
    settings: Settings,
    *,
    extra_sources: Iterable[tuple[str, str]] | None = None,
    db: Session | None = None,
    now: datetime | None = None,
    max_retries: int = 2,
    base_delay: float = 0.1,
    max_delay: float = 10.0,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> DiscoveryRun:
    """Fetch postings from every configured board with retries, pacing, and circuit breakers."""
    run = DiscoveryRun()
    sources = list(configured_sources(settings))
    if extra_sources:
        sources.extend(extra_sources)
    for source, board in sources:
        cursor_key = f"{source}:{board.lower()}"
        if db is not None:
            if is_circuit_open(db, source, now=now):
                run.skipped_boards.append((source, board.lower(), "circuit_open"))
                continue
            if not cursor_allows_poll(db, cursor_key, now=now):
                run.skipped_boards.append((source, board.lower(), "paced"))
                continue
        try:
            found = retry_with_backoff(
                lambda s=source, b=board: (
                    workday_jobs(b, queries=settings.workday_search_query_list or None)
                    if s == "workday"
                    else (
                        adzuna_jobs(b, settings.adzuna_app_id, settings.adzuna_app_key)
                        if s == "adzuna"
                        else (
                            bank_portal_jobs()
                            if s == "bank_portals"
                            else (
                                canadian_gov_jobs()
                                if s == "canadian_gov"
                                else (
                                    indeed_jobs(b)
                                    if s == "indeed"
                                    else (
                                        linkedin_jobs(b)
                                        if s == "linkedin"
                                        else (
                                            glassdoor_jobs(b)
                                            if s == "glassdoor"
                                            else (
                                                agora_company_jobs(b)
                                                if s == "agora"
                                                else _FETCHERS[s](b)
                                            )
                                        )
                                    )
                                )
                            )
                        )
                    )
                ),
                max_retries=max_retries,
                base_delay=base_delay,
                max_delay=max_delay,
                sleep_fn=sleep_fn,
            )
        except SOURCE_FAILURES as exc:
            safe_exc = _sanitize_error_text(exc)
            message = f"{source}:{board}: {type(exc).__name__}: {safe_exc}"
            logger.warning("discovery failed for %s", message)
            run.errors.append(message)
            if db is not None:
                error_code, retryable = classify_error_code(exc)
                record_failure(
                    db,
                    source,
                    error_code,
                    "discover",
                    retryable=retryable,
                    now=now,
                    normalized_error=f"{type(exc).__name__}: {safe_exc}",
                )
                advance_cursor(db, cursor_key, success=False, now=now)
            continue
        run.records.extend(found)
        run.complete_boards.append((source, board.lower()))
        if db is not None:
            record_success(db, source, now=now)
            token = found[0].external_id if found else "empty:0"
            advance_cursor(db, cursor_key, cursor_token=token, success=True, now=now)
    if settings.context_dev_enabled:
        _context_dev_recover(run, settings)
    return run


def discover_all(settings: Settings, errors: list[str] | None = None) -> list[JobRecord]:
    """Fetch postings from every configured board.

    Per-board failures are logged and, when ``errors`` is given, appended to it
    as ``"<source>:<board>: <error>"`` so callers can record them.
    """
    run = discover_run(settings)
    if errors is not None:
        errors.extend(run.errors)
    return run.records


@dataclass(slots=True)
class UpsertResult:
    added: int = 0
    updated: int = 0
    duplicates: int = 0


def _find_existing(db: Session, record: JobRecord) -> Job | None:
    found = db.execute(select(Job).where(Job.canonical_id == record.canonical_id)).scalar_one_or_none()
    if found is not None:
        return found
    return db.execute(
        select(Job).where(Job.source == record.source, Job.external_id == record.external_id)
    ).scalar_one_or_none()


def upsert_records(db: Session, records: Iterable[JobRecord]) -> UpsertResult:
    """Insert new postings (linking duplicates of already-known roles) and refresh known ones."""
    result = UpsertResult()
    now = datetime.now(UTC)
    for record in records:
        existing = _find_existing(db, record)
        if existing:
            description_changed = existing.description != record.description
            for name, value in asdict(record).items():
                setattr(existing, name, value)
            existing.canonical_id = record.canonical_id
            existing.last_seen_at = now
            if description_changed or existing.dedup_key is None:
                fingerprint(existing)
            result.updated += 1
            continue
        job = Job(**asdict(record), canonical_id=record.canonical_id, last_seen_at=now, liveness_failures=0)
        fingerprint(job)
        db.add(job)
        db.flush()
        result.added += 1
        if link_if_duplicate(db, job) is not None:
            result.duplicates += 1
    db.commit()
    return result


def upsert_jobs(db: Session, records: Iterable[JobRecord]) -> int:
    return upsert_records(db, records).added
