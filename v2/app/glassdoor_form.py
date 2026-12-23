"""Read-only extraction and modeling of Glassdoor postings and apply flows.

Glassdoor serves postings under ``glassdoor.ca`` / ``glassdoor.com`` and either
hosts an apply form or redirects to the employer's ATS. External redirects fail
closed into a structured handoff.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from app.form_engine import FormControl, detect_handoff
from app.greenhouse_form import FormFetchError, RealForm
from app.prior_employment import tag_prior_employer
from app.redirect_validator import (
    RedirectOriginError,
    extract_public_https_host,
    host_matches_domain,
    safe_https_get,
    validate_public_https_url,
)
from app.universal_portal_extractor import (
    USER_AGENT,
    extract_company_from_html,
    extract_opengraph,
    extract_portal_controls,
    find_external_apply_url,
)

GLASSDOOR_DOMAINS = ("glassdoor.ca", "glassdoor.com")
_JOB_ID_RE = re.compile(r"^[0-9]{4,20}$")
MAX_PAGE_BYTES = 4_000_000
_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})


@dataclass(slots=True)
class GlassdoorPosting:
    external_id: str
    title: str
    company: str
    location: str
    url: str
    description: str = ""
    salary: str = ""
    remote: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


def _canonical_glassdoor_origin(base_url: str) -> str:
    raw = (base_url or "").strip()
    try:
        validate_public_https_url(raw)
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower().rstrip(".")
        if any(host_matches_domain(host, domain) for domain in GLASSDOOR_DOMAINS):
            return f"{parsed.scheme}://{parsed.netloc}"
    except (RedirectOriginError, ValueError):
        pass
    return "https://www.glassdoor.ca"


class _GlassdoorSearchParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, Any]] = []
        self._active: dict[str, Any] | None = None
        self._depth = 0
        self._active_depth = 0
        self._capture: dict[str, Any] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        is_void = t in _VOID_TAGS
        if not is_void:
            self._depth += 1
        if self._active is None and t == "li":
            classes = ad.get("class", "").lower()
            if "react-job-listing" in classes or "jobslist" in classes or ad.get("data-job-id"):
                self._active = {
                    "job_id": ad.get("data-job-id", ""),
                    "company": ad.get("data-employer-name", ""),
                    "href": "",
                    "title": [],
                    "location": [],
                    "description": [],
                    "salary": [],
                }
                self._active_depth = self._depth
        if self._active is None:
            return
        if t == "a" and "joblink" in ad.get("class", "").lower() and ad.get("href"):
            self._active["href"] = self._active["href"] or ad["href"]
        elif t == "a" and ad.get("href") and "/job-listing/" in ad.get("href", "") and not self._active["href"]:
            self._active["href"] = ad["href"]
        classes = ad.get("class", "").lower().split()
        if any("job-title" in c or "jobtitle" in c for c in classes):
            self._capture = {"field": "title", "tag": t, "depth": self._depth}
        elif any("location" in c for c in classes) and not any("header" in c for c in classes):
            self._capture = {"field": "location", "tag": t, "depth": self._depth}
        elif any("job-snippet" in c or "description" in c for c in classes):
            self._capture = {"field": "description", "tag": t, "depth": self._depth}
        elif any("salary" in c for c in classes):
            self._capture = {"field": "salary", "tag": t, "depth": self._depth}

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        if self._capture is not None and self._capture["tag"] == t and self._capture["depth"] == self._depth:
            self._capture = None
        if self._active is not None and t == "li" and self._depth == self._active_depth:
            self.items.append(self._active)
            self._active = None
            self._active_depth = 0
        self._depth = max(0, self._depth - 1)

    def handle_data(self, data: str) -> None:
        if self._active is None or self._capture is None:
            return
        text = " ".join(data.split())
        if text:
            self._active[self._capture["field"]].append(text)

    def close(self) -> None:
        super().close()
        if self._active is not None:
            self.items.append(self._active)
            self._active = None


def _job_id_from_href(href: str) -> str:
    parsed = urlparse(href or "")
    query = parse_qs(parsed.query)
    id_query = (query.get("jobListingId") or [""])[0].strip()
    if id_query and _JOB_ID_RE.match(id_query):
        return id_query
    match = re.search(r"_KO,\d+,(\d+)\.htm", parsed.path or "")
    if match:
        return match.group(1)
    match = re.search(r"-(\d+)\.htm$", parsed.path or "")
    if match:
        return match.group(1)
    return ""


def _is_remote_text(*values: str) -> bool:
    blob = " ".join(v for v in values if v).lower()
    return bool(re.search(r"\bremote\b", blob)) and not bool(
        re.search(r"\b(?:not|no|non)[- ]remote\b", blob)
    )


def extract_glassdoor_postings(
    html: str, *, base_url: str = "https://www.glassdoor.ca"
) -> list[GlassdoorPosting]:
    """Extract postings from a rendered Glassdoor search results page."""
    parser = _GlassdoorSearchParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001
        return []
    origin = _canonical_glassdoor_origin(base_url)
    postings: list[GlassdoorPosting] = []
    seen: set[str] = set()
    for item in parser.items:
        job_id = str(item.get("job_id") or "").strip() or _job_id_from_href(item.get("href", ""))
        if not job_id or not _JOB_ID_RE.match(job_id) or job_id in seen:
            continue
        title = " ".join(item.get("title") or []).strip()
        if not title:
            continue
        seen.add(job_id)
        company = str(item.get("company") or "").strip()
        location = " ".join(item.get("location") or []).strip()
        description = " ".join(item.get("description") or []).strip()
        salary = " ".join(item.get("salary") or []).strip()
        postings.append(
            GlassdoorPosting(
                external_id=job_id,
                title=title,
                company=company,
                location=location,
                url=f"{origin}/partner/jobListing.htm?jobListingId={job_id}",
                description=description,
                salary=salary,
                remote=_is_remote_text(location, title),
                metadata={"source": "glassdoor"},
            )
        )
    return postings


@dataclass(frozen=True, slots=True)
class GlassdoorJobRef:
    job_id: str

    def __post_init__(self) -> None:
        if not _JOB_ID_RE.match(self.job_id or ""):
            raise ValueError(f"invalid Glassdoor job id: {self.job_id!r}")

    @property
    def page_url(self) -> str:
        return f"https://www.glassdoor.ca/partner/jobListing.htm?jobListingId={self.job_id}"

    @property
    def apply_url(self) -> str:
        return self.page_url

    @property
    def vault_scopes(self) -> list[str]:
        return [f"glassdoor:{self.job_id}"]


def parse_glassdoor_ref(url: str) -> GlassdoorJobRef | None:
    host = extract_public_https_host(url)
    if not host or not any(host_matches_domain(host, d) for d in GLASSDOOR_DOMAINS):
        return None
    parsed = urlparse((url or "").strip())
    query = parse_qs(parsed.query)
    job_id = (query.get("jobListingId") or [""])[0].strip()
    if not job_id:
        match = re.search(r"_KO,\d+,(\d+)\.htm", parsed.path or "")
        if match:
            job_id = match.group(1)
    if not job_id:
        match = re.search(r"(?:^|/|_)(\d{4,20})\.htm$", parsed.path or "")
        if match:
            job_id = match.group(1)
    if not job_id:
        return None
    try:
        return GlassdoorJobRef(job_id)
    except ValueError:
        return None


def glassdoor_ref_for_job(job: Any) -> GlassdoorJobRef | None:
    ref = parse_glassdoor_ref(str(getattr(job, "url", "") or ""))
    if ref is not None:
        return ref
    source = (str(getattr(job, "source", "") or "") or str(getattr(job, "platform", "") or "")).lower()
    if source != "glassdoor":
        return None
    external_id = str(getattr(job, "external_id", None) or "").strip()
    if not external_id:
        return None
    try:
        return GlassdoorJobRef(external_id)
    except ValueError:
        return None


def _glassdoor_title(html: str, title: str) -> str:
    if title:
        return title
    og = extract_opengraph(html)
    return og.get("title") or og.get("h1") or "Glassdoor application"


def parse_glassdoor_form(html: str, ref: GlassdoorJobRef, title: str = "") -> RealForm:
    warnings: list[str] = []
    resolved_title = _glassdoor_title(html, title)
    company = extract_company_from_html(
        html,
        (
            r'data-employer-name=["\']([^"\']+)["\']',
            r'class=["\'][^"\']*employer-name[^"\']*["\'][^>]*>(.*?)</',
        ),
    )
    metadata: dict[str, Any] = {
        "job_id": ref.job_id,
        "company": company,
    }
    handoff = detect_handoff(html or "", ref.apply_url)
    if handoff is not None:
        warnings.append(f"Glassdoor page requires handoff: {handoff}")
        return RealForm(
            platform="glassdoor",
            source="glassdoor",
            url=ref.apply_url,
            title=resolved_title,
            controls=[],
            vault_scopes=ref.vault_scopes,
            warnings=warnings,
            handoff=handoff,
            metadata=metadata,
        )

    controls: list[FormControl] = extract_portal_controls(html)
    if not controls:
        found, external_url, external_platform = find_external_apply_url(
            html, own_domains=GLASSDOOR_DOMAINS
        )
        if found:
            metadata["apply_mode"] = "external_ats"
            metadata["external_ats_url"] = external_url
            metadata["external_ats_platform"] = external_platform
            warnings.append("Glassdoor posting redirects applications to an external ATS")
            return RealForm(
                platform="glassdoor",
                source="glassdoor",
                url=ref.apply_url,
                title=resolved_title,
                controls=[],
                vault_scopes=ref.vault_scopes,
                warnings=warnings,
                handoff="external_ats_redirect",
                metadata=metadata,
            )
        warnings.append("no Glassdoor apply controls were found on this posting")
        return RealForm(
            platform="glassdoor",
            source="glassdoor",
            url=ref.apply_url,
            title=resolved_title,
            controls=[],
            vault_scopes=ref.vault_scopes,
            warnings=warnings,
            handoff=None,
            metadata=metadata,
        )

    metadata["apply_mode"] = "glassdoor_apply"
    tag_prior_employer(controls, company)
    return RealForm(
        platform="glassdoor",
        source="glassdoor",
        url=ref.apply_url,
        title=resolved_title,
        controls=controls,
        vault_scopes=ref.vault_scopes,
        warnings=warnings,
        handoff=None,
        metadata=metadata,
    )


def fetch_glassdoor_form(
    ref: GlassdoorJobRef,
    *,
    client: httpx.Client | None = None,
    timeout: float = 20.0,
) -> RealForm:
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        from app.workday_form import classify_http_liveness_error, single_hop_https_get

        resp = single_hop_https_get(
            http,
            ref.apply_url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            allowed_domains=GLASSDOOR_DOMAINS,
        )
        classified = classify_http_liveness_error(
            resp.status_code,
            platform="Glassdoor",
            location=resp.headers.get("location") or "",
            body_text=resp.text or "",
        )
        if classified is not None:
            raise FormFetchError(classified[0], classified[1])
        if resp.status_code in (401, 429):
            raise FormFetchError("blocked_by_bot_check", f"Glassdoor blocked request: HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise FormFetchError("form_fetch_failed", f"HTTP {resp.status_code} from Glassdoor")
        if len(resp.content) > MAX_PAGE_BYTES:
            raise FormFetchError("form_fetch_failed", "Glassdoor apply page is unexpectedly large")
        return parse_glassdoor_form(resp.text, ref)
    except RedirectOriginError as exc:
        raise FormFetchError("form_fetch_failed", f"Glassdoor unsafe redirect blocked: {exc}") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FormFetchError("form_fetch_failed", f"network error from Glassdoor: {exc}") from exc
    finally:
        if owns_client:
            http.close()


__all__ = [
    "GlassdoorJobRef",
    "GlassdoorPosting",
    "extract_glassdoor_postings",
    "fetch_glassdoor_form",
    "glassdoor_ref_for_job",
    "parse_glassdoor_form",
    "parse_glassdoor_ref",
]
