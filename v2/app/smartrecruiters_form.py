"""Read-only extraction and modeling of SmartRecruiters application forms.

SmartRecruiters serves application forms at
``https://jobs.smartrecruiters.com/{company}/{posting_id}`` or
``https://jobs.smartrecruiters.com/{company}/{posting_id}/apply``.

Standard fields include first name, last name, email, phone, location,
resume file input, and additional information (cover letter/message), plus
employer-specific custom screening questions and privacy consent checkboxes.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

import httpx

from app.form_engine import (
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

SMARTRECRUITERS_HOSTS = ("jobs.smartrecruiters.com", "careers.smartrecruiters.com", "www.smartrecruiters.com")
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
MAX_PAGE_BYTES = 4_000_000


def _valid_slug(value: str | None) -> bool:
    return bool(value and _SLUG_RE.match(value) and ".." not in value)


@dataclass(frozen=True, slots=True)
class SmartRecruitersJobRef:
    company: str
    posting_id: str

    def __post_init__(self) -> None:
        if not _valid_slug(self.company):
            raise ValueError(f"invalid SmartRecruiters company slug: {self.company!r}")
        if not _ID_RE.match(self.posting_id or ""):
            raise ValueError(f"invalid SmartRecruiters posting id: {self.posting_id!r}")

    @property
    def page_url(self) -> str:
        return f"https://jobs.smartrecruiters.com/{self.company}/{self.posting_id}"

    @property
    def apply_url(self) -> str:
        return f"https://jobs.smartrecruiters.com/{self.company}/{self.posting_id}/apply"

    @property
    def api_url(self) -> str:
        return f"https://api.smartrecruiters.com/v1/companies/{self.company}/postings/{self.posting_id}"

    @property
    def vault_scopes(self) -> list[str]:
        co = self.company.lower()
        return [f"smartrecruiters:{co}", f"smartrecruiters:{co}:{self.posting_id}"]


def parse_smartrecruiters_ref(url: str) -> SmartRecruitersJobRef | None:
    host = extract_public_https_host(url)
    if not host or not host_matches_domain(host, "smartrecruiters.com"):
        return None
    parsed = urlparse((url or "").strip())
    parts = [p for p in parsed.path.split("/") if p]
    if parts and parts[-1].lower() == "apply":
        parts = parts[:-1]
    if len(parts) >= 2:
        company, posting_id = parts[0], parts[1]
        if _valid_slug(company) and _ID_RE.match(posting_id):
            return SmartRecruitersJobRef(company, posting_id)
    return None


def smartrecruiters_ref_for_job(job: Any) -> SmartRecruitersJobRef | None:
    ref = parse_smartrecruiters_ref(getattr(job, "url", "") or "")
    if ref is not None:
        return ref
    source = (getattr(job, "source", "") or "").lower()
    if source == "smartrecruiters":
        co = getattr(job, "board", None) or getattr(job, "company", None) or ""
        pid = getattr(job, "external_id", None) or ""
        if _valid_slug(co) and _ID_RE.match(pid):
            return SmartRecruitersJobRef(co, pid)
    return None


class _SmartRecruitersHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.controls: list[FormControl] = []
        self._current_tag: str | None = None
        self._current_label = ""
        self._collect_label = False
        self._options: list[str] = []
        self._option_values: dict[str, str] = {}
        self._in_select = False
        self._select_attrs: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = {k.lower(): (v or "") for k, v in attrs}
        self._current_tag = tag

        if tag == "label":
            self._collect_label = True
            self._current_label = ""
        elif tag == "select":
            self._in_select = True
            self._select_attrs = ad
            self._options = []
            self._option_values = {}
        elif tag == "option" and self._in_select:
            pass  # wait for text
        elif tag in ("input", "textarea"):
            name = ad.get("name") or ad.get("id") or ""
            input_type = ad.get("type", "text" if tag == "input" else "textarea").lower()
            required = "required" in ad or ad.get("aria-required") == "true"
            label = ad.get("placeholder") or ad.get("aria-label") or self._current_label or name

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

            key = _map_key(name, label, ctrl_type)
            clean_label = label.strip()
            is_legal = any(pat in clean_label.lower() for pat in LEGAL_PATTERNS) or "consent" in key or "privacy" in key
            is_sensitive = is_sensitive_legal_topic(clean_label) or is_sensitive_field(clean_label, key, False)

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
                        section="legal" if is_legal else "application",
                        vault_keys=[key],
                        confidence=0.9 if key in ("first_name", "last_name", "email", "phone", "resume") else 0.7,
                        accessible_label=clean_label or key,
                        constraints={"required": required},
                    )
                )

    def handle_endtag(self, tag: str) -> None:
        if tag == "label":
            self._collect_label = False
        elif tag == "select":
            self._in_select = False
            name = self._select_attrs.get("name") or self._select_attrs.get("id") or ""
            label = self._select_attrs.get("aria-label") or self._current_label or name
            required = "required" in self._select_attrs or self._select_attrs.get("aria-required") == "true"
            key = _map_key(name, label, ControlType.SELECT)
            clean_label = label.strip()
            is_legal = any(pat in clean_label.lower() for pat in LEGAL_PATTERNS)
            is_sensitive = is_sensitive_legal_topic(clean_label) or is_sensitive_field(clean_label, key, False)
            if key and not any(c.key == key for c in self.controls):
                self.controls.append(
                    FormControl(
                        key=key,
                        label=clean_label,
                        control_type=ControlType.SELECT,
                        required=required,
                        name=name,
                        options=list(self._options),
                        option_values=dict(self._option_values),
                        sensitive=is_sensitive,
                        legal=is_legal,
                        section="legal" if is_legal else "application",
                        vault_keys=[key],
                        accessible_label=clean_label or key,
                        option_ids=dict(self._option_values),
                        constraints={"required": required},
                    )
                )

    def handle_data(self, data: str) -> None:
        text = data.strip()
        if not text:
            return
        if self._collect_label:
            self._current_label = f"{self._current_label} {text}".strip()
        if self._in_select and self._current_tag == "option":
            self._options.append(text)
            self._option_values[text] = text


def _map_key(name: str, label: str, ctype: ControlType) -> str:
    hay = f"{name} {label}".lower()
    if ctype == ControlType.FILE or "resume" in hay or "cv" in hay:
        return "resume"
    if ("first" in hay and "name" in hay) or name == "firstName":
        return "first_name"
    if ("last" in hay and "name" in hay) or name == "lastName":
        return "last_name"
    if "email" in hay:
        return "email"
    if "phone" in hay or "mobile" in hay or name == "phoneNumber":
        return "phone"
    if ("cover" in hay and "letter" in hay) or "additionalinformation" in hay or "message" in hay:
        return "cover_letter"
    if "linkedin" in hay:
        return "linkedin"
    if "website" in hay or "portfolio" in hay:
        return "website"
    if "city" in hay or "location" in hay:
        return "location"
    screening_key = classify_legal_screening_key(hay)
    if screening_key is not None:
        return screening_key
    if "sponsorship" in hay or "visa" in hay:
        return "sponsorship"
    if "authorized to work" in hay or "work authorization" in hay or "legally authorized" in hay:
        return "work_authorization"
    if (
        not is_sensitive_legal_topic(hay)
        and (any(pat in hay for pat in LEGAL_PATTERNS) or "consent" in hay or "privacy" in hay)
    ):
        return "terms_consent"
    slug = re.sub(r"[^a-z0-9]+", "_", hay).strip("_")
    return slug[:50] or "custom_field"


def default_smartrecruiters_controls() -> list[FormControl]:
    """Standard controls present on SmartRecruiters application forms."""
    return [
        FormControl(key="first_name", label="First Name", control_type=ControlType.TEXT, required=True, name="firstName"),
        FormControl(key="last_name", label="Last Name", control_type=ControlType.TEXT, required=True, name="lastName"),
        FormControl(key="email", label="Email", control_type=ControlType.EMAIL, required=True, name="email"),
        FormControl(key="phone", label="Phone number", control_type=ControlType.TEL, required=False, name="phoneNumber"),
        FormControl(key="location", label="Location", control_type=ControlType.TEXT, required=False, name="location"),
        FormControl(key="resume", label="Resume / CV", control_type=ControlType.FILE, required=True, name="file"),
        FormControl(key="cover_letter", label="Message to Hiring Manager", control_type=ControlType.TEXTAREA, required=False, name="additionalInformation"),
        FormControl(key="terms_consent", label="Privacy Policy & Terms", control_type=ControlType.CHECKBOX, required=True, name="privacyPolicy", legal=True, section="legal"),
    ]


def parse_smartrecruiters_api_payload(payload: dict[str, Any], ref: SmartRecruitersJobRef) -> RealForm:
    """Transform SmartRecruiters public postings JSON payload into a RealForm."""
    if not isinstance(payload, dict):
        raise FormFetchError("form_fetch_failed", "SmartRecruiters returned an unexpected payload")
    title = str(payload.get("name") or payload.get("title") or f"{ref.company} - {ref.posting_id}").strip()
    controls = list(default_smartrecruiters_controls())
    existing_keys = {c.key for c in controls}

    for idx, q in enumerate(payload.get("questions") or payload.get("screeningQuestions") or []):
        if not isinstance(q, dict):
            continue
        q_label = str(q.get("label") or q.get("title") or q.get("question") or f"Question {idx + 1}").strip()
        q_type = str(q.get("type") or "text").lower()
        q_required = bool(q.get("required") or False)
        options = [str(o.get("label") or o.get("value") or o) if isinstance(o, dict) else str(o) for o in (q.get("options") or [])]

        ctype = ControlType.TEXT
        if q_type in ("textarea", "long_text", "paragraph"):
            ctype = ControlType.TEXTAREA
        elif q_type in ("select", "dropdown"):
            ctype = ControlType.SELECT
        elif q_type in ("radio", "single_choice"):
            ctype = ControlType.RADIO
        elif q_type in ("checkbox", "boolean"):
            ctype = ControlType.CHECKBOX

        key = _map_key(str(q.get("id") or q_label), q_label, ctype)
        if key not in existing_keys:
            existing_keys.add(key)
            is_legal = any(pat in q_label.lower() for pat in LEGAL_PATTERNS)
            is_sensitive = is_sensitive_legal_topic(q_label) or is_sensitive_field(q_label, key, False)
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
                    section="legal" if is_legal else "questions",
                    vault_keys=[key],
                    accessible_label=q_label,
                    option_ids={opt: opt for opt in options},
                    constraints={"required": q_required},
                )
            )

    tag_prior_employer(controls, ref.company)
    return RealForm(
        platform="smartrecruiters",
        source="smartrecruiters",
        url=ref.apply_url,
        title=title,
        controls=controls,
        vault_scopes=ref.vault_scopes,
        metadata={"company": ref.company, "posting_id": ref.posting_id, "api_source": "smartrecruiters_v1"},
    )


def parse_smartrecruiters_form(html: str, ref: SmartRecruitersJobRef, title: str = "") -> RealForm:
    parser = _SmartRecruitersHTMLParser()
    parser.feed(html or "")
    parser.close()
    warnings: list[str] = []
    controls = parser.controls
    if not controls:
        controls = default_smartrecruiters_controls()
        warnings.append("parsed 0 HTML controls from smartrecruiters; using standard ATS controls")
    handoff = detect_handoff(html or "", ref.apply_url)
    tag_prior_employer(controls, ref.company)
    return RealForm(
        platform="smartrecruiters",
        source="smartrecruiters",
        url=ref.apply_url,
        title=title or f"{ref.company} - {ref.posting_id}",
        controls=controls,
        vault_scopes=ref.vault_scopes,
        warnings=warnings,
        handoff=handoff,
    )


def _decode_json_dict(resp: httpx.Response, source_label: str) -> dict[str, Any]:
    if len(resp.content) > MAX_PAGE_BYTES:
        raise FormFetchError("form_fetch_failed", f"{source_label} payload is unexpectedly large")
    try:
        data = resp.json()
    except ValueError as exc:
        raise FormFetchError("form_fetch_failed", f"{source_label} returned a non-JSON response") from exc
    if not isinstance(data, dict):
        raise FormFetchError("form_fetch_failed", f"{source_label} returned an unexpected payload")
    return data


def fetch_smartrecruiters_form(
    ref: SmartRecruitersJobRef,
    *,
    job_location: str = "",
    client: httpx.Client | None = None,
    timeout: float = 20.0,
) -> RealForm:
    """Fetch and parse SmartRecruiters application form (with public API fallback on 403)."""
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        resp = safe_https_get(http, ref.apply_url, allowed_domains=("smartrecruiters.com",))
        if resp.status_code in (404, 410):
            raise FormFetchError("form_unavailable", f"posting not found: HTTP {resp.status_code}")
        if resp.status_code == 403:
            api_resp = safe_https_get(
                http,
                ref.api_url,
                headers={"Accept": "application/json"},
                allowed_domains=("smartrecruiters.com",),
            )
            if api_resp.is_redirect:
                raise FormFetchError("form_fetch_failed", f"SmartRecruiters redirected API request (HTTP {api_resp.status_code})")
            if api_resp.status_code == 200:
                return parse_smartrecruiters_api_payload(_decode_json_dict(api_resp, "SmartRecruiters"), ref)
            if api_resp.status_code in (404, 410):
                raise FormFetchError("form_unavailable", f"posting not found: HTTP {api_resp.status_code}")
            raise FormFetchError("blocked_by_bot_check", f"HTTP {resp.status_code} from SmartRecruiters")
        if resp.is_redirect:
            raise FormFetchError("form_fetch_failed", f"SmartRecruiters redirected the apply page (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            raise FormFetchError("form_fetch_failed", f"HTTP {resp.status_code} from SmartRecruiters")
        if len(resp.content) > MAX_PAGE_BYTES:
            raise FormFetchError("form_fetch_failed", "SmartRecruiters apply page is unexpectedly large")
        content_type = (resp.headers.get("content-type") or "").lower()
        stripped = resp.text.lstrip()
        if "application/json" in content_type or stripped.startswith("{") or stripped.startswith("["):
            return parse_smartrecruiters_api_payload(_decode_json_dict(resp, "SmartRecruiters"), ref)
        return parse_smartrecruiters_form(resp.text, ref)
    except RedirectOriginError as exc:
        raise FormFetchError("form_fetch_failed", f"SmartRecruiters unsafe redirect blocked: {exc}") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FormFetchError("form_fetch_failed", f"network error: {exc}") from exc
    finally:
        if owns_client:
            http.close()
