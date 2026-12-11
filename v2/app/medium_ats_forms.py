"""Read-only extraction and modeling for medium-tier ATS application forms.

Covers BambooHR, Teamtailor, Rippling, Pinpoint, and JazzHR career portals.
All HTTP access is strictly read-only GET; failures raise :class:`FormFetchError`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from app.form_engine import ControlType, FormControl, detect_handoff, parse_controls
from app.greenhouse_form import FormFetchError, RealForm
from app.prior_employment import tag_prior_employer
from app.redirect_validator import (
    RedirectOriginError,
    extract_public_https_host,
    host_matches_domain,
    safe_https_get,
)

MEDIUM_ATS_PLATFORMS = frozenset({"bamboohr", "teamtailor", "rippling", "pinpoint", "jazzhr"})
_PLATFORM_DOMAINS: dict[str, tuple[str, ...]] = {
    "bamboohr": ("bamboohr.com",),
    "teamtailor": ("teamtailor.com",),
    "rippling": ("rippling.com",),
    "pinpoint": ("pinpointhq.com",),
    "jazzhr": ("applytojob.com", "jazzhr.com", "jazz.co"),
}
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,120}$")
MAX_PAGE_BYTES = 4_000_000
USER_AGENT = "Mozilla/5.0 (compatible; HunterXJob/2; read-only form check)"


def _valid_slug(value: str | None) -> bool:
    return bool(value and _SLUG_RE.match(value) and ".." not in value)


def _valid_id(value: str | None) -> bool:
    return bool(value and _ID_RE.match(value) and value not in {".", ".."} and ".." not in value)


def _is_platform_host(platform: str, host: str | None) -> bool:
    if not host:
        return False
    if platform == "bamboohr":
        return host != "bamboohr.com" and host_matches_domain(host, "bamboohr.com")
    if platform == "teamtailor":
        return host != "teamtailor.com" and host_matches_domain(host, "teamtailor.com")
    if platform == "rippling":
        return host_matches_domain(host, "rippling.com")
    if platform == "pinpoint":
        return host != "pinpointhq.com" and host_matches_domain(host, "pinpointhq.com")
    if platform == "jazzhr":
        return (
            (host != "applytojob.com" and host_matches_domain(host, "applytojob.com"))
            or host_matches_domain(host, "jazzhr.com")
            or host_matches_domain(host, "jazz.co")
        )
    return False


@dataclass(frozen=True, slots=True)
class MediumATSJobRef:
    platform: str
    company: str
    posting_id: str
    url: str = ""

    def __post_init__(self) -> None:
        if self.platform not in MEDIUM_ATS_PLATFORMS:
            raise ValueError(f"unsupported medium ATS platform: {self.platform!r}")
        if not _valid_slug(self.company):
            raise ValueError(f"invalid {self.platform} company slug: {self.company!r}")
        if not _valid_id(self.posting_id):
            raise ValueError(f"invalid {self.platform} posting id: {self.posting_id!r}")
        if self.url:
            host = extract_public_https_host(self.url)
            if not _is_platform_host(self.platform, host):
                raise ValueError(f"invalid {self.platform} URL: {self.url!r}")

    @property
    def apply_url(self) -> str:
        if self.url:
            return self.url
        if self.platform == "bamboohr":
            return f"https://{self.company}.bamboohr.com/careers/{self.posting_id}"
        if self.platform == "teamtailor":
            return f"https://{self.company}.teamtailor.com/jobs/{self.posting_id}"
        if self.platform == "rippling":
            return f"https://ats.rippling.com/{self.company}/jobs/{self.posting_id}"
        if self.platform == "pinpoint":
            return f"https://{self.company}.pinpointhq.com/postings/{self.posting_id}"
        return f"https://{self.company}.applytojob.com/apply/{self.posting_id}"

    @property
    def page_url(self) -> str:
        return self.apply_url

    @property
    def vault_scopes(self) -> list[str]:
        co = self.company.lower()
        return [f"{self.platform}:{co}", f"{self.platform}:{co}:{self.posting_id}"]


def parse_medium_ats_ref(platform: str, url: str) -> MediumATSJobRef | None:
    if platform not in MEDIUM_ATS_PLATFORMS:
        return None
    host = extract_public_https_host(url)
    if not host:
        return None
    parsed = urlparse((url or "").strip())
    parts = [p for p in parsed.path.split("/") if p]

    company = ""
    posting_id = ""
    if platform == "bamboohr" and host != "bamboohr.com" and host_matches_domain(host, "bamboohr.com"):
        company = host.removesuffix(".bamboohr.com")
        if len(parts) >= 2 and parts[0].lower() == "careers":
            posting_id = parts[1]
    elif platform == "teamtailor" and host != "teamtailor.com" and host_matches_domain(host, "teamtailor.com"):
        company = host.removesuffix(".teamtailor.com")
        if len(parts) >= 2 and parts[0].lower() == "jobs":
            posting_id = parts[1]
    elif platform == "rippling" and host_matches_domain(host, "rippling.com"):
        if len(parts) >= 4 and parts[0].lower() == "careers" and parts[2].lower() in {"job", "jobs"}:
            company, posting_id = parts[1], parts[3]
        elif len(parts) >= 3 and parts[1].lower() in {"job", "jobs"}:
            company, posting_id = parts[0], parts[2]
    elif platform == "pinpoint" and host != "pinpointhq.com" and host_matches_domain(host, "pinpointhq.com"):
        company = host.removesuffix(".pinpointhq.com")
        if len(parts) >= 2 and parts[0].lower() == "postings":
            posting_id = parts[1]
    elif platform == "jazzhr" and (
        (host != "applytojob.com" and host_matches_domain(host, "applytojob.com"))
        or host_matches_domain(host, "jazzhr.com")
        or host_matches_domain(host, "jazz.co")
    ):
        lowered_parts = [p.lower() for p in parts]
        if host != "applytojob.com" and host_matches_domain(host, "applytojob.com"):
            company = host.removesuffix(".applytojob.com")
            if "apply" in lowered_parts:
                idx = lowered_parts.index("apply")
                if idx + 1 < len(parts):
                    posting_id = parts[idx + 1]
        elif "apply" in lowered_parts:
            idx = lowered_parts.index("apply")
            if idx >= 1 and idx + 1 < len(parts):
                company = parts[idx - 1]
                posting_id = parts[idx + 1]

    if _valid_slug(company) and _valid_id(posting_id):
        try:
            return MediumATSJobRef(platform=platform, company=company, posting_id=posting_id, url=url.strip())
        except ValueError:
            return None
    return None


def medium_ats_ref_for_job(platform: str, job: Any) -> MediumATSJobRef | None:
    if platform not in MEDIUM_ATS_PLATFORMS:
        return None
    url = getattr(job, "url", "") or ""
    ref = parse_medium_ats_ref(platform, url)
    if ref is not None:
        return ref
    source = (getattr(job, "source", "") or "").lower()
    if source == platform or getattr(job, "platform", "") == platform:
        co = getattr(job, "board", None) or getattr(job, "company", None) or ""
        pid = getattr(job, "external_id", None) or ""
        safe_url = url.strip() if _is_platform_host(platform, extract_public_https_host(url)) else ""
        if _valid_slug(co) and _valid_id(pid):
            try:
                return MediumATSJobRef(platform=platform, company=co, posting_id=pid, url=safe_url)
            except ValueError:
                return None
    return None


def default_medium_ats_controls() -> list[FormControl]:
    """Standard application controls shared across BambooHR, Teamtailor, Rippling, Pinpoint, JazzHR."""
    return [
        FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="first_name", section="personal", vault_keys=["first_name", "full_name"]),
        FormControl(key="last_name", label="Last Name", control_type=ControlType.TEXT, required=True, name="last_name", section="personal", vault_keys=["last_name", "full_name"]),
        FormControl(key="email", label="Email", control_type=ControlType.EMAIL, required=True, name="email", section="personal", vault_keys=["email"]),
        FormControl(key="phone", label="Phone", control_type=ControlType.TEL, required=False, name="phone", section="personal", vault_keys=["phone", "mobile_phone"]),
        FormControl(key="resume", label="Resume / CV", control_type=ControlType.FILE, required=True, name="resume", section="attachments", vault_keys=["resume"]),
        FormControl(key="cover_letter", label="Cover Letter", control_type=ControlType.TEXTAREA, required=False, name="cover_letter", section="attachments", vault_keys=["cover_letter"]),
    ]


def parse_medium_ats_form(platform: str, html: str, ref: MediumATSJobRef, title: str = "") -> RealForm:
    controls = parse_controls(html)
    warnings: list[str] = []
    if not controls:
        controls = default_medium_ats_controls()
        warnings.append(f"parsed 0 HTML controls from {platform}; using standard ATS contact and resume controls")
    handoff = detect_handoff(html, ref.apply_url)
    tag_prior_employer(controls, ref.company)
    return RealForm(
        platform=platform,
        source=platform,
        url=ref.apply_url,
        title=title or f"{ref.company} - {ref.posting_id}",
        controls=controls,
        vault_scopes=ref.vault_scopes,
        warnings=warnings,
        handoff=handoff,
    )


def fetch_medium_ats_form(
    platform: str,
    ref: MediumATSJobRef,
    *,
    job_title: str = "",
    client: httpx.Client | None = None,
    timeout: float = 20.0,
) -> RealForm:
    """Fetch and parse an application form for BambooHR, Teamtailor, Rippling, Pinpoint, or JazzHR."""
    if not ref.apply_url.startswith("https://"):
        raise FormFetchError("form_unavailable", f"{platform} URL must be https://")
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        resp = safe_https_get(
            http,
            ref.apply_url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
            allowed_domains=_PLATFORM_DOMAINS[platform],
        )
        if resp.status_code in (404, 410):
            raise FormFetchError("form_unavailable", f"{platform} posting not found: HTTP {resp.status_code}")
        if resp.status_code == 403:
            raise FormFetchError("blocked_by_bot_check", f"{platform} blocked request: HTTP 403")
        if resp.is_redirect:
            raise FormFetchError("form_fetch_failed", f"{platform} redirected the apply page (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            raise FormFetchError("form_fetch_failed", f"HTTP {resp.status_code} from {platform}")
        if len(resp.content) > MAX_PAGE_BYTES:
            raise FormFetchError("form_fetch_failed", f"{platform} apply page is unexpectedly large")
        return parse_medium_ats_form(platform, resp.text, ref, title=job_title)
    except RedirectOriginError as exc:
        raise FormFetchError("form_fetch_failed", f"{platform} unsafe redirect blocked: {exc}") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FormFetchError("form_fetch_failed", f"network error from {platform}: {exc}") from exc
    finally:
        if owns_client:
            http.close()
