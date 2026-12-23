"""Read-only extraction and modeling of Indeed postings and Indeed Apply forms.

Indeed serves postings at ``https://{country}.indeed.com/viewjob?jk={job_key}``.
Employers either collect applications inline via Indeed Apply / SmartApply or
redirect candidates to an external ATS. External redirects are surfaced as a
structured fail-closed handoff rather than inlined.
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

INDEED_DOMAINS = ("indeed.com",)
_JOB_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_COUNTRY_RE = re.compile(r"^[a-z]{2,5}$")
MAX_PAGE_BYTES = 4_000_000
_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
_COMPANY_PATTERNS = (
    r'data-testid=["\']inlineHeader-companyName["\'][^>]*>(.*?)</',
    r'data-testid=["\']company-name["\'][^>]*>(.*?)</',
)


@dataclass(slots=True)
class IndeedPosting:
    external_id: str
    title: str
    company: str
    location: str
    url: str
    description: str = ""
    remote: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


def _canonical_indeed_origin(base_url: str) -> str:
    raw = (base_url or "").strip()
    try:
        validate_public_https_url(raw)
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower().rstrip(".")
        if host_matches_domain(host, "indeed.com"):
            return f"{parsed.scheme}://{parsed.netloc}"
    except (RedirectOriginError, ValueError):
        pass
    return "https://ca.indeed.com"


class _IndeedSearchParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.beacons: list[dict[str, Any]] = []
        self._active: dict[str, Any] | None = None
        self._depth = 0
        self._active_depth = 0
        self._capture: dict[str, Any] | None = None
        self._h2_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        is_void = t in _VOID_TAGS
        if not is_void:
            self._depth += 1
        if self._active is None and t == "div" and "job_seen_beacon" in ad.get("class", ""):
            self._active = {
                "jk": ad.get("data-jk", ""),
                "href": "",
                "title": [],
                "company": [],
                "location": [],
                "description": [],
            }
            self._active_depth = self._depth
            return
        if self._active is None:
            return
        if t == "h2" and "jobtitle" in ad.get("class", "").lower():
            self._h2_depth = self._depth
            self._capture = {"field": "title", "tag": t, "depth": self._depth}
            return
        if t == "a" and self._h2_depth and self._depth >= self._h2_depth:
            if ad.get("data-jk"):
                self._active["jk"] = self._active["jk"] or ad["data-jk"]
            if ad.get("href"):
                self._active["href"] = self._active["href"] or ad["href"]
            return
        if t == "a" and ad.get("data-jk"):
            self._active["jk"] = self._active["jk"] or ad["data-jk"]
        testid = ad.get("data-testid", "")
        if t == "span" and testid == "company-name":
            self._capture = {"field": "company", "tag": t, "depth": self._depth}
        elif t == "div" and testid == "text-location":
            self._capture = {"field": "location", "tag": t, "depth": self._depth}
        elif t == "div" and testid == "job-snippet":
            self._capture = {"field": "description", "tag": t, "depth": self._depth}

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        if self._capture is not None and self._capture["tag"] == t and self._capture["depth"] == self._depth:
            self._capture = None
        if self._h2_depth and t == "h2" and self._h2_depth == self._depth:
            self._h2_depth = 0
        if self._active is not None and t == "div" and self._depth == self._active_depth:
            self.beacons.append(self._active)
            self._active = None
            self._active_depth = 0
        self._depth = max(0, self._depth - 1)

    def handle_data(self, data: str) -> None:
        if self._active is None:
            return
        text = " ".join(data.split())
        if not text:
            return
        if self._capture is not None:
            self._active[self._capture["field"]].append(text)
        elif self._h2_depth:
            self._active["title"].append(text)

    def close(self) -> None:
        super().close()
        if self._active is not None:
            self.beacons.append(self._active)
            self._active = None


def _is_remote_text(*values: str) -> bool:
    blob = " ".join(v for v in values if v).lower()
    if not re.search(r"\bremote\b", blob):
        return False
    return not bool(re.search(r"\b(?:not|no|non)[- ]remote\b", blob))


def extract_indeed_postings(html: str, *, base_url: str = "https://ca.indeed.com") -> list[IndeedPosting]:
    """Extract postings from a rendered Indeed search results page."""
    parser = _IndeedSearchParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001
        return []
    origin = _canonical_indeed_origin(base_url)
    postings: list[IndeedPosting] = []
    seen: set[str] = set()
    for beacon in parser.beacons:
        jk = str(beacon.get("jk") or "").strip()
        if not jk:
            query = parse_qs(urlparse(beacon.get("href") or "").query)
            jk = (query.get("jk") or [""])[0].strip()
        if not jk or not _JOB_KEY_RE.match(jk) or jk in seen:
            continue
        title = " ".join(beacon.get("title") or []).strip()
        if not title:
            continue
        seen.add(jk)
        company = " ".join(beacon.get("company") or []).strip()
        location = " ".join(beacon.get("location") or []).strip()
        description = " ".join(beacon.get("description") or []).strip()
        postings.append(
            IndeedPosting(
                external_id=jk,
                title=title,
                company=company,
                location=location,
                url=f"{origin}/viewjob?jk={jk}",
                description=description,
                remote=_is_remote_text(location, title),
                metadata={"source": "indeed"},
            )
        )
    return postings


@dataclass(frozen=True, slots=True)
class IndeedJobRef:
    job_key: str
    country: str = "ca"

    def __post_init__(self) -> None:
        if not _JOB_KEY_RE.match(self.job_key or ""):
            raise ValueError(f"invalid Indeed job key: {self.job_key!r}")
        country = (self.country or "ca").lower()
        if not _COUNTRY_RE.match(country):
            raise ValueError(f"invalid Indeed country code: {self.country!r}")
        object.__setattr__(self, "country", country)

    @property
    def page_url(self) -> str:
        return f"https://{self.country}.indeed.com/viewjob?jk={self.job_key}"

    @property
    def apply_url(self) -> str:
        return self.page_url

    @property
    def vault_scopes(self) -> list[str]:
        return [f"indeed:{self.country}", f"indeed:{self.job_key.lower()}"]


def parse_indeed_ref(url: str) -> IndeedJobRef | None:
    host = extract_public_https_host(url)
    if not host or not host_matches_domain(host, "indeed.com"):
        return None
    parsed = urlparse((url or "").strip())
    query = parse_qs(parsed.query)
    job_key = (query.get("jk") or [""])[0].strip()
    if not job_key:
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) >= 2 and parts[0].lower() in {"viewjob", "m"} and parts[1].lower() != "viewjob":
            job_key = parts[1]
    if not job_key:
        return None
    labels = host.split(".")
    country = labels[0] if len(labels) >= 3 else "www"
    try:
        return IndeedJobRef(job_key=job_key, country=country)
    except ValueError:
        return None


def indeed_ref_for_job(job: Any) -> IndeedJobRef | None:
    ref = parse_indeed_ref(str(getattr(job, "url", "") or ""))
    if ref is not None:
        return ref
    source = (str(getattr(job, "source", "") or "") or str(getattr(job, "platform", "") or "")).lower()
    if source != "indeed":
        return None
    board = (str(getattr(job, "board", "") or "")).strip().lower()
    country = board if _COUNTRY_RE.match(board) else "ca"
    external_id = str(getattr(job, "external_id", None) or "").strip()
    if not external_id:
        return None
    try:
        return IndeedJobRef(job_key=external_id, country=country)
    except ValueError:
        return None


def _indeed_title(html: str, title: str) -> str:
    if title:
        return title
    og = extract_opengraph(html)
    return og.get("title") or og.get("h1") or "Indeed application"


def _is_smart_apply(html: str) -> bool:
    lowered = (html or "").lower()
    return (
        "ia-indeedapply" in lowered
        or 'id="indeed-apply-form"' in lowered
        or "id='indeed-apply-form'" in lowered
        or "smartapply" in lowered
    )


def parse_indeed_form(html: str, ref: IndeedJobRef, title: str = "") -> RealForm:
    warnings: list[str] = []
    resolved_title = _indeed_title(html, title)
    company = extract_company_from_html(html, _COMPANY_PATTERNS)
    metadata: dict[str, Any] = {
        "job_key": ref.job_key,
        "country": ref.country,
        "company": company,
    }
    handoff = detect_handoff(html or "", ref.apply_url)
    if handoff is not None:
        warnings.append(f"Indeed page requires handoff: {handoff}")
        return RealForm(
            platform="indeed",
            source="indeed",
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
            html, own_domains=INDEED_DOMAINS
        )
        if found:
            metadata["apply_mode"] = "external_ats"
            metadata["external_ats_url"] = external_url
            metadata["external_ats_platform"] = external_platform
            warnings.append("Indeed posting redirects applications to an external ATS")
            return RealForm(
                platform="indeed",
                source="indeed",
                url=ref.apply_url,
                title=resolved_title,
                controls=[],
                vault_scopes=ref.vault_scopes,
                warnings=warnings,
                handoff="external_ats_redirect",
                metadata=metadata,
            )
        warnings.append("no Indeed Apply controls were found on this posting")
        return RealForm(
            platform="indeed",
            source="indeed",
            url=ref.apply_url,
            title=resolved_title,
            controls=[],
            vault_scopes=ref.vault_scopes,
            warnings=warnings,
            handoff=None,
            metadata=metadata,
        )

    metadata["apply_mode"] = "smart_apply" if _is_smart_apply(html) else "indeed_apply"
    tag_prior_employer(controls, company)
    return RealForm(
        platform="indeed",
        source="indeed",
        url=ref.apply_url,
        title=resolved_title,
        controls=controls,
        vault_scopes=ref.vault_scopes,
        warnings=warnings,
        handoff=None,
        metadata=metadata,
    )


def fetch_indeed_form(
    ref: IndeedJobRef,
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
            allowed_domains=INDEED_DOMAINS,
        )
        classified = classify_http_liveness_error(
            resp.status_code,
            platform="Indeed",
            location=resp.headers.get("location") or "",
            body_text=resp.text or "",
        )
        if classified is not None:
            raise FormFetchError(classified[0], classified[1])
        if resp.status_code in (401, 429):
            raise FormFetchError("blocked_by_bot_check", f"Indeed blocked request: HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise FormFetchError("form_fetch_failed", f"HTTP {resp.status_code} from Indeed")
        if len(resp.content) > MAX_PAGE_BYTES:
            raise FormFetchError("form_fetch_failed", "Indeed apply page is unexpectedly large")
        return parse_indeed_form(resp.text, ref)
    except RedirectOriginError as exc:
        raise FormFetchError("form_fetch_failed", f"Indeed unsafe redirect blocked: {exc}") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FormFetchError("form_fetch_failed", f"network error from Indeed: {exc}") from exc
    finally:
        if owns_client:
            http.close()


__all__ = [
    "IndeedJobRef",
    "IndeedPosting",
    "extract_indeed_postings",
    "fetch_indeed_form",
    "indeed_ref_for_job",
    "parse_indeed_form",
    "parse_indeed_ref",
]
