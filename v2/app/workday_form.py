"""Read-only extraction and modeling of Workday application forms.

Workday serves hosted job postings and application forms at
``https://{tenant}.wd{n}.myworkdayjobs.com/en-US/{company}/job/...`` or
``https://{tenant}.myworkdayjobs.com/...``.

Standard fields include legal name (first/last), email, phone, location/address,
resume attachment, cover letter, work authorization questions, and terms agreement.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse, urlunparse

import httpx

from app.form_engine import (
    AUTH_PATTERNS,
    LEGAL_PATTERNS,
    ControlType,
    FormControl,
    classify_legal_screening_key,
    detect_handoff,
    is_sensitive_legal_topic,
)
from app.greenhouse_form import (
    FormFetchError,
    RealForm,
    is_sensitive_field,
)
from app.prior_employment import tag_prior_employer
from app.redirect_validator import (
    RedirectOriginError,
    extract_public_https_host,
    host_matches_domain,
    safe_https_get,
)

WORKDAY_DOMAINS = ("myworkdayjobs.com",)
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
MAX_PAGE_BYTES = 4_000_000


def _valid_slug(value: str | None) -> bool:
    return bool(value and _SLUG_RE.match(value) and ".." not in value)


def _valid_id(value: str | None) -> bool:
    return bool(value and _ID_RE.match(value) and value not in {".", ".."} and ".." not in value)


@dataclass(frozen=True, slots=True)
class WorkdayJobRef:
    tenant: str
    company: str
    posting_id: str
    url: str = ""
    host: str = ""

    def __post_init__(self) -> None:
        if not _valid_slug(self.tenant):
            raise ValueError(f"invalid Workday tenant: {self.tenant!r}")
        if not _valid_slug(self.company):
            raise ValueError(f"invalid Workday company/site: {self.company!r}")
        if not _valid_id(self.posting_id):
            raise ValueError(f"invalid Workday posting id: {self.posting_id!r}")
        if self.host:
            cleaned_host = self.host.strip().lower().rstrip(".")
            if any(ch.isspace() or ch in "@:/" for ch in cleaned_host) or not any(
                host_matches_domain(cleaned_host, d) for d in WORKDAY_DOMAINS
            ):
                raise ValueError(f"invalid Workday host: {self.host!r}")
        if self.url and extract_public_https_host(self.url) is None:
            raise ValueError(f"invalid Workday URL: {self.url!r}")

    @property
    def effective_host(self) -> str:
        return self.host or f"{self.tenant}.myworkdayjobs.com"

    @property
    def page_url(self) -> str:
        if self.url:
            return self.url
        return f"https://{self.effective_host}/en-US/{self.company}/job/{self.posting_id}"

    @property
    def apply_url(self) -> str:
        parsed = urlparse(self.page_url)
        path = parsed.path.rstrip("/")
        if not path.lower().endswith("/apply"):
            path = f"{path}/apply"
        return urlunparse(parsed._replace(path=path))

    @property
    def cxs_job_url(self) -> str:
        # Workday CXS needs the full external path (/job/<location>/<slug>_<id>), not just the id.
        if self.url:
            ext = _safe_cxs_external_path(self.url, company=self.company)
            if ext is not None:
                return f"https://{self.effective_host}/wday/cxs/{self.tenant}/{self.company}/{ext}"
        return f"https://{self.effective_host}/wday/cxs/{self.tenant}/{self.company}/job/{self.posting_id}"

    @property
    def vault_scopes(self) -> list[str]:
        t = self.tenant.lower()
        return [f"workday:{t}", f"workday:{t}:{self.posting_id}"]


def _safe_cxs_external_path(url: str, *, company: str = "") -> str | None:
    """Extract a traversal-safe Workday external job path (``job/...``) from ``url``."""
    parts = [p for p in urlparse(url).path.split("/") if p]
    if parts and parts[-1].lower() == "apply":
        parts = parts[:-1]
    if "job" not in parts:
        return None
    idx = parts.index("job")
    if company.lower() == "job" and idx + 1 < len(parts) and parts[idx + 1] == "job":
        idx += 1
    tail = parts[idx:]
    if len(tail) < 2:
        return None
    for seg in tail:
        decoded = unquote(seg)
        if not decoded or decoded in (".", "..") or "/" in decoded or "\\" in decoded:
            return None
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in decoded):
            return None
    return "/".join(tail)


def parse_workday_ref(url: str) -> WorkdayJobRef | None:
    host = extract_public_https_host(url)
    if not host or not any(host_matches_domain(host, domain) for domain in WORKDAY_DOMAINS):
        return None
    parsed = urlparse((url or "").strip())
    # Tenant from host: e.g. company.wd3.myworkdayjobs.com -> tenant is company
    host_parts = host.split(".")
    tenant = host_parts[0]

    # Path parsing: /en-US/{company}/job/{location}/{title}_{posting_id}
    path_parts = [p for p in parsed.path.split("/") if p and p.lower() != "apply"]
    company = tenant
    for part in path_parts:
        if part.lower() not in ("en-us", "en-ca", "fr-ca", "fr-fr", "job"):
            company = part
            break

    posting_id = ""
    if path_parts:
        last = path_parts[-1]
        posting_id = last.split("_")[-1] if "_" in last else last

    if not posting_id:
        posting_id = "job"

    try:
        return WorkdayJobRef(tenant=tenant, company=company, posting_id=posting_id, url=url.strip(), host=host)
    except ValueError:
        return None


def workday_ref_for_job(job: Any) -> WorkdayJobRef | None:
    url = (getattr(job, "url", "") or "").strip()
    ref = parse_workday_ref(url)
    if ref is not None:
        return ref
    from app.portal_mappings import match_portal_for_url

    url_host = extract_public_https_host(url) or ""
    mapping = match_portal_for_url(url, getattr(job, "company", "") or "")
    if mapping is not None and mapping.ats_platform == "workday":
        tenant = str(mapping.ats_config.get("tenant") or mapping.portal_key)
        site = str(mapping.ats_config.get("site") or tenant)
        mapping_host = extract_public_https_host(mapping.portal_url) or ""
        cluster_host = mapping_host if any(host_matches_domain(mapping_host, d) for d in WORKDAY_DOMAINS) else ""
        safe_mapped_url = (
            url
            if url_host and (
                (mapping_host and host_matches_domain(url_host, mapping_host))
                or any(host_matches_domain(url_host, d) for d in WORKDAY_DOMAINS)
            )
            else ""
        )
        parsed_parts = [p for p in urlparse(url).path.split("/") if p and p.lower() != "apply"]
        raw_last = parsed_parts[-1] if parsed_parts else ""
        pid_from_url = raw_last.split("_")[-1] if "_" in raw_last else raw_last
        pid = getattr(job, "external_id", None) or (pid_from_url if _valid_id(pid_from_url) else "") or "job"
        try:
            return WorkdayJobRef(tenant=tenant, company=site, posting_id=pid, url=safe_mapped_url, host=cluster_host)
        except ValueError:
            pass
    source = (getattr(job, "source", "") or "").lower()
    if source == "workday":
        raw_board = str(getattr(job, "board", None) or "").strip()
        cluster_host = ""
        if raw_board.count(":") == 2:
            tenant, cluster, site = raw_board.split(":", 2)
            if re.fullmatch(r"[A-Za-z0-9-]+", cluster) and _valid_slug(tenant):
                cluster_host = f"{tenant}.{cluster}.myworkdayjobs.com"
        elif ":" in raw_board:
            tenant, site = raw_board.split(":", 1)
        else:
            tenant = raw_board or str(getattr(job, "company", None) or "").strip() or "company"
            site = tenant
        safe_url = url if url_host and any(host_matches_domain(url_host, d) for d in WORKDAY_DOMAINS) else ""
        pid = getattr(job, "external_id", None) or "job"
        try:
            return WorkdayJobRef(tenant=tenant, company=site, posting_id=pid, url=safe_url, host=cluster_host)
        except ValueError:
            return None
    return None


_VOID_TAGS = frozenset({"input", "br", "hr", "img", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"})
_WIZARD_MARKER_RE = re.compile(
    r"bottom-navigation-next-button|page-navigation-next-button|save\s*&\s*continue|save\s+and\s+continue",
    re.IGNORECASE,
)
_ERROR_CLASS_MARKERS = ("error-message", "field-error", "validation-error", "error-text")


class _WorkdayHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.controls: list[FormControl] = []
        self.validation_errors: list[str] = []
        self._current_tag: str | None = None
        self._current_label = ""
        self._collect_label = False
        self._options: list[str] = []
        self._in_select = False
        self._select_attrs: dict[str, str] = {}
        self._error_depth = 0
        self._error_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {k.lower(): (v or "") for k, v in attrs}
        self._current_tag = tag

        if self._error_depth > 0:
            if tag not in _VOID_TAGS:
                self._error_depth += 1
            return
        classes = ad.get("class", "").lower()
        is_error = (
            any(marker in classes for marker in _ERROR_CLASS_MARKERS)
            or ad.get("role", "").lower() == "alert"
            or "error" in ad.get("data-automation-id", "").lower()
        )
        if is_error:
            self._error_depth = 1
            self._error_buf = []
            return

        if tag == "label":
            self._collect_label = True
            self._current_label = ""
        elif tag == "select":
            self._in_select = True
            self._select_attrs = ad
            self._options = []
        elif tag in ("input", "textarea"):
            data_auto = ad.get("data-automation-id", "")
            name = ad.get("name") or ad.get("id") or data_auto
            input_type = ad.get("type", "text" if tag == "input" else "textarea").lower()
            required = "required" in ad or ad.get("aria-required") == "true"
            label = ad.get("aria-label") or ad.get("placeholder") or self._current_label or data_auto or name

            ctrl_type = ControlType.TEXT
            if input_type == "email":
                ctrl_type = ControlType.EMAIL
            elif input_type in ("tel", "phone"):
                ctrl_type = ControlType.TEL
            elif input_type == "file":
                ctrl_type = ControlType.FILE
            elif input_type == "checkbox":
                ctrl_type = ControlType.CHECKBOX
            elif input_type == "radio":
                ctrl_type = ControlType.RADIO
            elif tag == "textarea":
                ctrl_type = ControlType.TEXTAREA

            key = _map_workday_key(data_auto, name, label, ctrl_type)
            clean_label = label.strip()
            is_legal = any(p in clean_label.lower() for p in LEGAL_PATTERNS) or "agreement" in data_auto
            is_auth = any(p in clean_label.lower() for p in AUTH_PATTERNS) or "workauth" in data_auto.lower()
            is_sensitive = is_auth or is_sensitive_legal_topic(clean_label) or is_sensitive_field(clean_label, key, False)

            if key and not any(c.key == key for c in self.controls):
                self.controls.append(
                    FormControl(
                        key=key,
                        label=clean_label,
                        control_type=ctrl_type,
                        required=required,
                        name=name,
                        input_type=input_type,
                        sensitive=is_sensitive,
                        legal=is_legal,
                        section="authorization" if is_auth else ("legal" if is_legal else "application"),
                        vault_keys=[key],
                        confidence=0.9 if key in ("first_name", "last_name", "email", "phone", "resume") else 0.7,
                        accessible_label=clean_label or key,
                        constraints={"required": required},
                    )
                )

    def handle_endtag(self, tag: str) -> None:
        if self._error_depth > 0:
            if tag not in _VOID_TAGS:
                self._error_depth -= 1
            if self._error_depth == 0:
                text = " ".join(" ".join(self._error_buf).split())
                if text and text not in self.validation_errors:
                    self.validation_errors.append(text)
                self._error_buf = []
            return
        if tag == "label":
            self._collect_label = False
        elif tag == "select":
            self._in_select = False
            data_auto = self._select_attrs.get("data-automation-id", "")
            name = self._select_attrs.get("name") or data_auto
            label = self._select_attrs.get("aria-label") or self._current_label or name
            required = "required" in self._select_attrs or self._select_attrs.get("aria-required") == "true"
            key = _map_workday_key(data_auto, name, label, ControlType.SELECT)
            clean_label = label.strip()
            is_legal = any(p in clean_label.lower() for p in LEGAL_PATTERNS) or "agreement" in data_auto
            is_auth = any(p in clean_label.lower() for p in AUTH_PATTERNS) or "workauth" in data_auto.lower()
            is_sensitive = is_auth or is_sensitive_legal_topic(clean_label) or is_sensitive_field(clean_label, key, False)
            options = list(self._options)
            if key and not any(c.key == key for c in self.controls):
                self.controls.append(
                    FormControl(
                        key=key,
                        label=clean_label,
                        control_type=ControlType.SELECT,
                        required=required,
                        name=name,
                        options=options,
                        option_values={opt: opt for opt in options},
                        sensitive=is_sensitive,
                        legal=is_legal,
                        section="authorization" if is_auth else ("legal" if is_legal else "application"),
                        vault_keys=[key],
                        accessible_label=clean_label or key,
                        option_ids={opt: opt for opt in options},
                        constraints={"required": required},
                    )
                )

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if not text:
            return
        if self._error_depth > 0:
            self._error_buf.append(data)
            return
        if self._collect_label:
            self._current_label = f"{self._current_label} {text}".strip()
        if self._in_select and self._current_tag == "option":
            self._options.append(text)


def _map_workday_key(data_auto: str, name: str, label: str, ctype: ControlType) -> str:
    hay = f"{data_auto} {name} {label}".lower()
    if "cover-letter" in hay or "coverletter" in hay or "cover letter" in hay or "lettre de présentation" in hay:
        return "cover_letter"
    if ctype == ControlType.FILE or "file-upload" in hay or "resume" in hay:
        return "resume"
    if "firstname" in hay or "legalnamesection_firstname" in hay:
        return "first_name"
    if "lastname" in hay or "legalnamesection_lastname" in hay:
        return "last_name"
    if "email" in hay:
        return "email"
    if "phone" in hay:
        return "phone"
    if "addressline1" in hay or "address_line" in hay:
        return "address_line1"
    if "city" in hay:
        return "city"
    if "postalcode" in hay or "postal_code" in hay or "zip" in hay:
        return "postal_code"
    if "country" in hay:
        return "country"
    if "authorized" in hay or "workauth_authorized" in hay or "legally authorized" in hay:
        return "authorized_to_work"
    if "sponsorship" in hay or "workauth_sponsorship" in hay or "require sponsorship" in hay:
        return "require_sponsorship"
    screening_key = classify_legal_screening_key(hay)
    if screening_key is not None:
        return screening_key
    if (
        not is_sensitive_legal_topic(hay)
        and ("agreement" in hay or "terms" in hay or "privacy" in hay or any(p in hay for p in LEGAL_PATTERNS))
    ):
        return "terms_agreement"
    slug = re.sub(r"[^a-z0-9]+", "_", hay).strip("_")
    return slug[:50] or "custom_field"


def default_workday_controls() -> list[FormControl]:
    """Standard controls present on Workday application forms."""
    return [
        FormControl(key="first_name", label="Legal First Name", control_type=ControlType.TEXT, required=True, name="legalNameSection_firstName"),
        FormControl(key="last_name", label="Legal Last Name", control_type=ControlType.TEXT, required=True, name="legalNameSection_lastName"),
        FormControl(key="email", label="Email Address", control_type=ControlType.EMAIL, required=True, name="email"),
        FormControl(key="phone", label="Phone Number", control_type=ControlType.TEL, required=False, name="phoneNumber"),
        FormControl(key="city", label="City", control_type=ControlType.TEXT, required=False, name="addressSection_city"),
        FormControl(key="resume", label="Resume / CV", control_type=ControlType.FILE, required=True, name="resumeUpload"),
        FormControl(key="cover_letter", label="Cover Letter", control_type=ControlType.FILE, required=False, name="coverLetterUpload"),
        FormControl(key="authorized_to_work", label="Are you legally authorized to work in Canada?", control_type=ControlType.SELECT, required=True, options=["Yes", "No"], name="workAuth_authorized", sensitive=True, section="authorization"),
        FormControl(key="require_sponsorship", label="Will you now or in the future require visa sponsorship?", control_type=ControlType.SELECT, required=True, options=["Yes", "No"], name="workAuth_sponsorship", sensitive=True, section="authorization"),
        FormControl(key="terms_agreement", label="I acknowledge and agree to the terms", control_type=ControlType.CHECKBOX, required=True, name="agreementCheckbox", legal=True, section="legal"),
    ]


def parse_workday_cxs_payload(payload: dict[str, Any], ref: WorkdayJobRef) -> RealForm:
    """Transform a Workday CXS job detail JSON payload into a RealForm."""
    if not isinstance(payload, dict):
        raise FormFetchError("form_fetch_failed", "Workday returned an unexpected payload")
    info = payload.get("jobPostingInfo") if isinstance(payload.get("jobPostingInfo"), dict) else payload
    title = str(info.get("title") or f"{ref.company} - {ref.posting_id}").strip()
    raw_external_url = str(info.get("externalUrl") or "").strip()
    ext_host = extract_public_https_host(raw_external_url)
    ref_host = extract_public_https_host(ref.apply_url)
    ext_allowed = bool(
        ext_host
        and (
            any(host_matches_domain(ext_host, d) for d in WORKDAY_DOMAINS)
            or (ref_host and host_matches_domain(ext_host, ref_host))
        )
    )
    apply_url = raw_external_url if ext_allowed else ref.apply_url
    controls = list(default_workday_controls())
    existing_keys = {c.key for c in controls}

    for idx, q in enumerate(info.get("questionnaire") or payload.get("questions") or []):
        if not isinstance(q, dict):
            continue
        q_label = str(q.get("label") or q.get("question") or q.get("title") or f"Question {idx + 1}").strip()
        q_type = str(q.get("type") or "text").lower()
        q_required = bool(q.get("required") or False)
        options = [str(o.get("label") or o.get("descriptor") or o) if isinstance(o, dict) else str(o) for o in (q.get("options") or [])]

        ctype = ControlType.TEXT
        if q_type in ("textarea", "long_text", "paragraph"):
            ctype = ControlType.TEXTAREA
        elif q_type in ("select", "dropdown"):
            ctype = ControlType.SELECT
        elif q_type in ("radio", "single_choice"):
            ctype = ControlType.RADIO
        elif q_type in ("checkbox", "boolean"):
            ctype = ControlType.CHECKBOX

        key = _map_workday_key(str(q.get("id") or ""), str(q.get("name") or ""), q_label, ctype)
        if key not in existing_keys:
            existing_keys.add(key)
            is_legal = any(p in q_label.lower() for p in LEGAL_PATTERNS)
            is_auth = any(p in q_label.lower() for p in AUTH_PATTERNS)
            is_sensitive = is_auth or is_sensitive_legal_topic(q_label) or is_sensitive_field(q_label, key, False)
            controls.append(
                FormControl(
                    key=key,
                    label=q_label,
                    control_type=ctype,
                    required=q_required,
                    name=str(q.get("id") or key),
                    options=options,
                    option_values={opt: opt for opt in options},
                    sensitive=is_sensitive,
                    legal=is_legal,
                    section="authorization" if is_auth else ("legal" if is_legal else "questions"),
                    vault_keys=[key],
                    accessible_label=q_label,
                    option_ids={opt: opt for opt in options},
                    constraints={"required": q_required},
                )
            )

    tag_prior_employer(controls, ref.company)
    return RealForm(
        platform="workday",
        source="workday",
        url=apply_url,
        title=title,
        controls=controls,
        vault_scopes=ref.vault_scopes,
        metadata={"tenant": ref.tenant, "company": ref.company, "posting_id": ref.posting_id, "api_source": "workday_cxs"},
    )


def parse_workday_form(html: str, ref: WorkdayJobRef, title: str = "") -> RealForm:
    parser = _WorkdayHTMLParser()
    parser.feed(html or "")
    parser.close()
    warnings: list[str] = []
    controls = parser.controls
    if not controls:
        controls = default_workday_controls()
        warnings.append("parsed 0 HTML controls from workday; using standard ATS controls")
    handoff = detect_handoff(html or "", ref.apply_url)
    tag_prior_employer(controls, ref.company)
    wizard_detected = bool(_WIZARD_MARKER_RE.search(html or ""))
    return RealForm(
        platform="workday",
        source="workday",
        url=ref.apply_url,
        title=title or f"{ref.company} - {ref.posting_id}",
        controls=controls,
        vault_scopes=ref.vault_scopes,
        warnings=warnings,
        handoff=handoff,
        metadata={
            "tenant": ref.tenant,
            "company": ref.company,
            "posting_id": ref.posting_id,
            "max_wizard_steps": 10,
            "wizard_detected": wizard_detected,
            "validation_errors": list(parser.validation_errors),
        },
    )


def _decode_json_dict(resp: httpx.Response, source_label: str) -> dict[str, Any]:
    try:
        data = resp.json()
    except ValueError as exc:
        raise FormFetchError("form_fetch_failed", f"{source_label} returned a non-JSON response") from exc
    if not isinstance(data, dict):
        raise FormFetchError("form_fetch_failed", f"{source_label} returned an unexpected payload")
    return data


_EXPIRED_REDIRECT_MARKERS = (
    "error",
    "notfound",
    "not-found",
    "jobnotfound",
    "job-not-found",
    "expired",
    "closed",
    "removed",
    "unavailable",
    "invalid",
    "404",
    "410",
)
_LOGIN_REDIRECT_MARKERS = ("login", "signin", "sign-in", "sso", "oauth", "/auth")
_EXPIRED_BODY_MARKERS = (
    "job is no longer available",
    "job no longer available",
    "position has been filled",
    "position is closed",
    "job posting has expired",
    "posting has expired",
    "no longer accepting applications",
    "not accepting applications",
    "page not found",
    "job not found",
    "does not exist",
    "has been removed",
    "n'est plus disponible",
    "n'accepte plus",
)
_BOT_BODY_MARKERS = (
    "captcha",
    "verify you are human",
    "cloudflare",
    "unusual traffic",
    "bot check",
    "challenge-platform",
)


def classify_http_liveness_error(
    status_code: int,
    *,
    platform: str,
    location: str = "",
    body_text: str = "",
) -> tuple[str, str] | None:
    """Classify 404/410, 403, and redirect (including HTTP 303) responses fail-closed."""
    if status_code in (404, 410):
        return ("form_unavailable", f"{platform} posting not found: HTTP {status_code}")

    if status_code == 403:
        lowered_body = (body_text or "").lower()
        if any(m in lowered_body for m in _BOT_BODY_MARKERS):
            return ("blocked_by_bot_check", f"{platform} blocked request: HTTP {status_code}")
        if any(m in lowered_body for m in _EXPIRED_BODY_MARKERS):
            return ("form_unavailable", f"{platform} posting unavailable: HTTP 403 expired marker")
        return ("blocked_by_bot_check", f"{platform} blocked request: HTTP {status_code}")

    if status_code in (301, 302, 303, 307, 308):
        lowered_loc = (location or "").strip().lower()
        if any(marker in lowered_loc for marker in _EXPIRED_REDIRECT_MARKERS):
            return (
                "form_unavailable",
                f"{platform} posting unavailable (HTTP {status_code} redirect)",
            )
        if any(marker in lowered_loc for marker in _LOGIN_REDIRECT_MARKERS):
            return (
                "login_required",
                f"{platform} redirected to sign-in (HTTP {status_code})",
            )
        if status_code == 303:
            return (
                "form_unavailable",
                f"{platform} returned HTTP 303 redirect (posting may be closed or moved)",
            )
        return (
            "form_fetch_failed",
            f"{platform} redirected the apply page (HTTP {status_code})",
        )

    return None


def validate_redirect_target_before_classify(
    base_url: str,
    resp: httpx.Response,
    *,
    allowed_domains: tuple[str, ...] | None = None,
) -> None:
    """Validate redirect ``Location`` for SSRF/domain safety before classifying HTTP 3xx."""
    if not resp.is_redirect:
        return
    location = (resp.headers.get("location") or "").strip()
    if not location:
        return
    from urllib.parse import urljoin, urlsplit

    from app.redirect_validator import host_matches_domain, validate_public_https_url

    target = urljoin((base_url or "").strip(), location)
    validate_public_https_url(target, allow_loopback_http=False)
    if allowed_domains:
        host = (urlsplit(target).hostname or "").lower().rstrip(".")
        if not any(host_matches_domain(host, domain) for domain in allowed_domains if domain):
            raise RedirectOriginError(f"redirect host {host!r} outside allowed domains")


def single_hop_https_get(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    allowed_domains: tuple[str, ...] | None = None,
) -> httpx.Response:
    """Issue a single-hop public-HTTPS GET and SSRF-validate any redirect target without following it."""
    from urllib.parse import urlsplit

    from app.redirect_validator import host_matches_domain, validate_public_https_url

    current = (url or "").strip()
    validate_public_https_url(current, allow_loopback_http=False)
    if allowed_domains:
        host = (urlsplit(current).hostname or "").lower().rstrip(".")
        if not any(host_matches_domain(host, domain) for domain in allowed_domains if domain):
            raise RedirectOriginError(f"host {host!r} outside allowed domains")
    resp = client.get(current, headers=headers, follow_redirects=False)
    validate_redirect_target_before_classify(current, resp, allowed_domains=allowed_domains)
    return resp


def fetch_workday_form(
    ref: WorkdayJobRef,
    *,
    job_location: str = "",
    client: httpx.Client | None = None,
    timeout: float = 20.0,
) -> RealForm:
    """Fetch and parse Workday application form."""
    owns_client = client is None
    http = client or httpx.Client(
        timeout=timeout,
        follow_redirects=False,
        headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    ref_host = extract_public_https_host(ref.apply_url)
    allowed_domains = tuple(dict.fromkeys([*WORKDAY_DOMAINS, *([ref_host] if ref_host else [])]))
    try:
        resp = single_hop_https_get(http, ref.apply_url, allowed_domains=allowed_domains)
        classified = classify_http_liveness_error(
            resp.status_code,
            platform="Workday",
            location=resp.headers.get("location") or "",
            body_text=resp.text or "",
        )
        if classified is not None:
            raise FormFetchError(classified[0], classified[1])
        if resp.status_code == 429:
            controls = default_workday_controls()
            tag_prior_employer(controls, ref.company)
            return RealForm(
                platform="workday",
                source="workday",
                url=ref.apply_url,
                title=f"{ref.company} - {ref.posting_id}",
                controls=controls,
                vault_scopes=ref.vault_scopes,
                warnings=["HTTP 429 from Workday pre-fetch; using standard Workday controls for browser fill"],
                metadata={"tenant": ref.tenant, "company": ref.company, "posting_id": ref.posting_id, "fallback": "429"},
            )
        if resp.status_code >= 400:
            raise FormFetchError("form_fetch_failed", f"HTTP {resp.status_code} from Workday")
        if len(resp.content) > MAX_PAGE_BYTES:
            raise FormFetchError("form_fetch_failed", "Workday apply page is unexpectedly large")
        content_type = (resp.headers.get("content-type") or "").lower()
        stripped = resp.text.lstrip()
        if "application/json" in content_type or stripped.startswith("{") or stripped.startswith("["):
            return parse_workday_cxs_payload(_decode_json_dict(resp, "Workday"), ref)
        return parse_workday_form(resp.text, ref)
    except RedirectOriginError as exc:
        raise FormFetchError("form_fetch_failed", f"Workday unsafe redirect blocked: {exc}") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FormFetchError("form_fetch_failed", f"network error: {exc}") from exc
    finally:
        if owns_client:
            http.close()


@dataclass
class WizardStepSnapshot:
    """Non-PII metadata snapshot of a single Workday/ATS multi-step wizard page."""

    step_index: int
    step_label: str = ""
    progress_automation_id: str = ""
    dom_signature: str = ""
    field_automation_ids: list[str] = field(default_factory=list)
    matched_keys: list[str] = field(default_factory=list)
    validation_errors: list[str] = field(default_factory=list)
    url_path: str = ""
    timestamp_utc: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_index": int(self.step_index),
            "step_label": str(self.step_label or "")[:120],
            "progress_automation_id": str(self.progress_automation_id or "")[:120],
            "dom_signature": str(self.dom_signature or "")[:512],
            "field_automation_ids": [str(x)[:120] for x in self.field_automation_ids[:60]],
            "matched_keys": [str(x)[:120] for x in self.matched_keys[:60]],
            "validation_errors": [str(x)[:200] for x in self.validation_errors[:20]],
            "url_path": str(self.url_path or "")[:240],
            "timestamp_utc": str(self.timestamp_utc or "")[:64],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> WizardStepSnapshot:
        if not isinstance(raw, dict):
            raise ValueError("WizardStepSnapshot payload must be a dict")
        return cls(
            step_index=int(raw.get("step_index", 1)),
            step_label=str(raw.get("step_label") or ""),
            progress_automation_id=str(raw.get("progress_automation_id") or ""),
            dom_signature=str(raw.get("dom_signature") or ""),
            field_automation_ids=[str(x) for x in (raw.get("field_automation_ids") or [])],
            matched_keys=[str(x) for x in (raw.get("matched_keys") or [])],
            validation_errors=[str(x) for x in (raw.get("validation_errors") or [])],
            url_path=str(raw.get("url_path") or ""),
            timestamp_utc=str(raw.get("timestamp_utc") or ""),
        )


@dataclass
class WorkdayWizardState:
    """Non-PII persisted state across multi-page Workday application wizard steps."""

    url_origin: str = ""
    job_id: str = ""
    platform: str = "workday"
    steps: list[WizardStepSnapshot] = field(default_factory=list)
    completed: bool = False
    blocked_reason: str = ""

    def has_signature(self, dom_signature: str) -> bool:
        sig = (dom_signature or "").strip()
        if not sig:
            return False
        return any((step.dom_signature or "").strip() == sig for step in self.steps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "url_origin": str(self.url_origin or "")[:200],
            "job_id": str(self.job_id or "")[:120],
            "platform": str(self.platform or "workday")[:40],
            "steps": [step.to_dict() for step in self.steps],
            "completed": bool(self.completed),
            "blocked_reason": str(self.blocked_reason or "")[:240],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> WorkdayWizardState:
        if not isinstance(raw, dict):
            raise ValueError("WorkdayWizardState payload must be a dict")
        steps_raw = raw.get("steps") or []
        if not isinstance(steps_raw, list):
            raise ValueError("WorkdayWizardState.steps must be a list")
        return cls(
            url_origin=str(raw.get("url_origin") or ""),
            job_id=str(raw.get("job_id") or ""),
            platform=str(raw.get("platform") or "workday"),
            steps=[WizardStepSnapshot.from_dict(item) for item in steps_raw],
            completed=bool(raw.get("completed", False)),
            blocked_reason=str(raw.get("blocked_reason") or ""),
        )

    def save_json(self, path: str | Path) -> Path:
        """Atomically persist wizard state JSON with 0o600 permissions, refusing symlinks."""
        import json
        import os
        import tempfile

        target = Path(path)
        if target.is_symlink() or target.parent.is_symlink():
            raise ValueError(f"Refusing symlink wizard state path: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n"
        fd, tmp_name = tempfile.mkstemp(prefix=".wd_wizard_", suffix=".tmp", dir=str(target.parent))
        tmp_path = Path(tmp_name)
        try:
            os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.replace(tmp_path, target)
            return target
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    @classmethod
    def load_json(cls, path: str | Path) -> WorkdayWizardState:
        """Load and validate a persisted wizard state JSON, refusing symlinks."""
        import json

        target = Path(path)
        if target.is_symlink():
            raise ValueError(f"Refusing symlink wizard state path: {target}")
        raw = json.loads(target.read_text(encoding="utf-8"))
        return cls.from_dict(raw)

