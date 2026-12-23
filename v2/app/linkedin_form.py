"""Read-only extraction and modeling of LinkedIn postings and Easy Apply flows.

LinkedIn serves postings at ``https://www.linkedin.com/jobs/view/{job_id}/``.
Easy Apply is a multi-step modal; every step's controls are extracted with the
step number recorded in ``constraints["step"]``. Auth walls and anti-bot
challenges fail closed into a structured handoff.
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
)
from app.universal_portal_extractor import (
    USER_AGENT,
    extract_company_from_html,
    extract_opengraph,
    extract_portal_controls,
    find_external_apply_url,
)

LINKEDIN_DOMAINS = ("linkedin.com",)
_JOB_ID_RE = re.compile(r"^[0-9]{5,20}$")
MAX_PAGE_BYTES = 4_000_000
_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})


@dataclass(slots=True)
class LinkedInPosting:
    external_id: str
    title: str
    company: str
    location: str
    url: str
    description: str = ""
    remote: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


class _LinkedInSearchParser(HTMLParser):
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
            classes = ad.get("class", "").split()
            urn = ad.get("data-entity-urn", "")
            if "jobs-search-results__list-item" in classes or "base-search-card" in classes or "urn:li:jobPosting:" in urn:
                self._active = {
                    "urn": urn,
                    "href": "",
                    "title": [],
                    "company": [],
                    "location": [],
                    "description": [],
                }
                self._active_depth = self._depth
        if self._active is None:
            return
        if t == "a" and "base-card__full-link" in ad.get("class", "") and ad.get("href"):
            self._active["href"] = self._active["href"] or ad["href"]
        elif t == "a" and ad.get("href") and "/jobs/view/" in ad.get("href", "") and not self._active["href"]:
            self._active["href"] = ad["href"]
        classes = ad.get("class", "").lower().split()
        if t == "h3" and ("base-search-card__title" in classes or not self._active["title"]):
            self._capture = {"field": "title", "tag": t, "depth": self._depth}
        elif t == "h4" and "base-search-card__subtitle" in classes:
            self._capture = {"field": "company", "tag": t, "depth": self._depth}
        elif t == "span" and "job-search-card__location" in classes:
            self._capture = {"field": "location", "tag": t, "depth": self._depth}
        elif t == "p" and "job-search-card__snippet" in classes:
            self._capture = {"field": "description", "tag": t, "depth": self._depth}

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


def _linkedin_job_id(href: str, urn: str = "") -> str:
    if urn:
        match = re.search(r"urn:li:jobPosting:(\d+)", urn)
        if match:
            return match.group(1)
    match = re.search(r"/jobs/view/(?:[^/?#]*-)?(\d+)", href or "")
    if match:
        return match.group(1)
    return ""


def _is_remote_text(*values: str) -> bool:
    blob = " ".join(v for v in values if v).lower()
    return bool(re.search(r"\bremote\b", blob)) and not bool(
        re.search(r"\b(?:not|no|non)[- ]remote\b", blob)
    )


def extract_linkedin_postings(html: str) -> list[LinkedInPosting]:
    """Extract postings from a rendered LinkedIn jobs search page."""
    parser = _LinkedInSearchParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001
        return []
    postings: list[LinkedInPosting] = []
    seen: set[str] = set()
    for item in parser.items:
        job_id = _linkedin_job_id(item.get("href", ""), item.get("urn", ""))
        if not job_id or not _JOB_ID_RE.match(job_id):
            query = parse_qs(urlparse(item.get("href", "")).query)
            job_id = (query.get("currentJobId") or [""])[0].strip()
        if not job_id or not _JOB_ID_RE.match(job_id) or job_id in seen:
            continue
        title = " ".join(item.get("title") or []).strip()
        if not title:
            continue
        seen.add(job_id)
        company = " ".join(item.get("company") or []).strip()
        location = " ".join(item.get("location") or []).strip()
        description = " ".join(item.get("description") or []).strip()
        postings.append(
            LinkedInPosting(
                external_id=job_id,
                title=title,
                company=company,
                location=location,
                url=f"https://www.linkedin.com/jobs/view/{job_id}/",
                description=description,
                remote=_is_remote_text(location, title),
                metadata={"source": "linkedin"},
            )
        )
    return postings


@dataclass(frozen=True, slots=True)
class LinkedInJobRef:
    job_id: str

    def __post_init__(self) -> None:
        if not _JOB_ID_RE.match(self.job_id or ""):
            raise ValueError(f"invalid LinkedIn job id: {self.job_id!r}")

    @property
    def page_url(self) -> str:
        return f"https://www.linkedin.com/jobs/view/{self.job_id}/"

    @property
    def apply_url(self) -> str:
        return self.page_url

    @property
    def vault_scopes(self) -> list[str]:
        return [f"linkedin:{self.job_id}"]


def parse_linkedin_ref(url: str) -> LinkedInJobRef | None:
    host = extract_public_https_host(url)
    if not host or not host_matches_domain(host, "linkedin.com"):
        return None
    parsed = urlparse((url or "").strip())
    match = re.search(r"/jobs/view/(?:[^/?#]*-)?(\d+)", parsed.path)
    job_id = match.group(1) if match else ""
    if not job_id:
        query = parse_qs(parsed.query)
        job_id = (query.get("currentJobId") or [""])[0].strip()
    if not job_id:
        return None
    try:
        return LinkedInJobRef(job_id)
    except ValueError:
        return None


def linkedin_ref_for_job(job: Any) -> LinkedInJobRef | None:
    ref = parse_linkedin_ref(str(getattr(job, "url", "") or ""))
    if ref is not None:
        return ref
    source = (str(getattr(job, "source", "") or "") or str(getattr(job, "platform", "") or "")).lower()
    if source != "linkedin":
        return None
    external_id = str(getattr(job, "external_id", None) or "").strip()
    if not external_id:
        return None
    try:
        return LinkedInJobRef(external_id)
    except ValueError:
        return None


class _ModalControlParser(HTMLParser):
    """Collect Easy Apply section blocks in document order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self._section_stack: list[dict[str, Any]] = []
        self.sections: list[tuple[int | None, str]] = []
        self.has_modal = False
        self.step_texts: list[str] = []
        self._in_step_text = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        classes = ad.get("class", "").lower()
        if "jobs-easy-apply-modal" in classes or (ad.get("role", "").lower() == "dialog" and "apply" in ad.get("aria-label", "").lower()):
            self.has_modal = True
        if t == "span" and "step" in ad.get("class", "").lower():
            self._in_step_text = True
        if t == "section" and "data-easy-apply-step" in ad:
            raw = self.get_starttag_text() or ""
            self._section_stack.append(
                {"step": ad.get("data-easy-apply-step", ""), "depth": 1, "parts": [raw]}
            )
            return
        if self._section_stack:
            top = self._section_stack[-1]
            if t == "section":
                top["depth"] += 1
            top["parts"].append(self.get_starttag_text() or f"<{t}>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "span":
            self._in_step_text = False
        if not self._section_stack:
            return
        top = self._section_stack[-1]
        top["parts"].append(f"</{t}>")
        if t == "section":
            top["depth"] -= 1
            if top["depth"] == 0:
                self._section_stack.pop()
                step_raw = str(top.get("step") or "")
                step = int(step_raw) if step_raw.isdigit() else None
                self.sections.append((step, "".join(top["parts"])))

    def handle_data(self, data: str) -> None:
        if self._section_stack:
            self._section_stack[-1]["parts"].append(data)
        if self._in_step_text:
            self.step_texts.append(data)


def _extract_step_controls(html: str) -> tuple[list[FormControl], int, bool]:
    parser = _ModalControlParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:  # noqa: BLE001
        parser = _ModalControlParser()
        parser.has_modal = "jobs-easy-apply-modal" in (html or "").lower()
    sections = parser.sections
    if not sections:
        controls = extract_portal_controls(html)
        return controls, 1 if controls else 0, False
    controls: list[FormControl] = []
    seen: set[str] = set()
    steps: set[int] = set()
    for idx, (step, fragment) in enumerate(sections, start=1):
        step_number = step if step is not None else idx
        step_controls = extract_portal_controls(fragment.replace('data-easy-apply-step="', 'data-step="'))
        for control in step_controls:
            if control.key in seen:
                continue
            seen.add(control.key)
            control.constraints["step"] = step_number
            controls.append(control)
            steps.add(step_number)
    if not steps:
        steps = {idx for idx, _ in enumerate(sections, start=1)}
    step_count = max(len(steps), max(steps) if steps else 0)
    return controls, step_count, step_count > 1


def _linkedin_title(html: str, title: str) -> str:
    if title:
        return title
    og = extract_opengraph(html)
    return og.get("title") or og.get("h1") or "LinkedIn application"


def parse_linkedin_form(html: str, ref: LinkedInJobRef, title: str = "") -> RealForm:
    warnings: list[str] = []
    resolved_title = _linkedin_title(html, title)
    company = extract_company_from_html(
        html,
        (
            r'class=["\'][^"\']*job-search-card__subtitle[^"\']*["\'][^>]*>(.*?)</',
            r'class=["\'][^"\']*topcard__org-name-link[^"\']*["\'][^>]*>(.*?)</',
        ),
    )
    metadata: dict[str, Any] = {
        "job_id": ref.job_id,
        "company": company,
    }
    handoff = detect_handoff(html or "", ref.apply_url)
    if handoff is not None:
        warnings.append(f"LinkedIn page requires handoff: {handoff}")
        metadata["handoff_reason"] = handoff
        return RealForm(
            platform="linkedin",
            source="linkedin",
            url=ref.apply_url,
            title=resolved_title,
            controls=[],
            vault_scopes=ref.vault_scopes,
            warnings=warnings,
            handoff=handoff,
            metadata=metadata,
        )

    controls, step_count, multi_step = _extract_step_controls(html)
    if not controls:
        found, external_url, external_platform = find_external_apply_url(
            html, own_domains=LINKEDIN_DOMAINS
        )
        if found:
            metadata["apply_mode"] = "external_ats"
            metadata["external_ats_url"] = external_url
            metadata["external_ats_platform"] = external_platform
            warnings.append("LinkedIn posting redirects applications to an external ATS")
            return RealForm(
                platform="linkedin",
                source="linkedin",
                url=ref.apply_url,
                title=resolved_title,
                controls=[],
                vault_scopes=ref.vault_scopes,
                warnings=warnings,
                handoff="external_ats_redirect",
                metadata=metadata,
            )
        warnings.append("no LinkedIn Easy Apply controls were found on this posting")
        return RealForm(
            platform="linkedin",
            source="linkedin",
            url=ref.apply_url,
            title=resolved_title,
            controls=[],
            vault_scopes=ref.vault_scopes,
            warnings=warnings,
            handoff=None,
            metadata=metadata,
        )

    metadata["apply_mode"] = "easy_apply"
    metadata["step_count"] = step_count
    metadata["multi_step"] = multi_step
    if multi_step:
        warnings.append(f"multi-step Easy Apply wizard detected ({step_count} steps)")
    tag_prior_employer(controls, company)
    return RealForm(
        platform="linkedin",
        source="linkedin",
        url=ref.apply_url,
        title=resolved_title,
        controls=controls,
        vault_scopes=ref.vault_scopes,
        warnings=warnings,
        handoff=None,
        metadata=metadata,
    )


def fetch_linkedin_form(
    ref: LinkedInJobRef,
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
            allowed_domains=LINKEDIN_DOMAINS,
        )
        classified = classify_http_liveness_error(
            resp.status_code,
            platform="LinkedIn",
            location=resp.headers.get("location") or "",
            body_text=resp.text or "",
        )
        if classified is not None:
            raise FormFetchError(classified[0], classified[1])
        if resp.status_code in (401, 429, 999):
            raise FormFetchError("blocked_by_bot_check", f"LinkedIn blocked request: HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise FormFetchError("form_fetch_failed", f"HTTP {resp.status_code} from LinkedIn")
        if len(resp.content) > MAX_PAGE_BYTES:
            raise FormFetchError("form_fetch_failed", "LinkedIn apply page is unexpectedly large")
        return parse_linkedin_form(resp.text, ref)
    except RedirectOriginError as exc:
        raise FormFetchError("form_fetch_failed", f"LinkedIn unsafe redirect blocked: {exc}") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FormFetchError("form_fetch_failed", f"network error from LinkedIn: {exc}") from exc
    finally:
        if owns_client:
            http.close()


__all__ = [
    "LinkedInJobRef",
    "LinkedInPosting",
    "extract_linkedin_postings",
    "fetch_linkedin_form",
    "linkedin_ref_for_job",
    "parse_linkedin_form",
    "parse_linkedin_ref",
]
