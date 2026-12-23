"""Read-only extraction and parsing of Workable application forms.

Workable hosts postings at ``https://apply.workable.com/{company}/j/{shortcode}/``
and the application flow at ``/apply``. Workable's public API at
``https://apply.workable.com/api/v3/accounts/{company}/jobs/{shortcode}`` returns
the job description, location, and the full schema of standard and custom application
questions.

Safety contract:
* Only read-only HTTP GET requests; redirects are not followed.
* Nothing is submitted, uploaded or posted.
* Failures raise :class:`FormFetchError`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

from app.form_engine import (
    AUTH_PATTERNS,
    LEGAL_PATTERNS,
    ControlType,
    FormControl,
    classify_legal_screening_key,
    is_sensitive_legal_topic,
)
from app.greenhouse_form import FormFetchError, RealForm, is_sensitive_field
from app.redirect_validator import (
    RedirectOriginError,
    extract_public_https_host,
    host_matches_domain,
    safe_https_get,
)

WORKABLE_HOST = "apply.workable.com"
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
_SHORTCODE_RE = re.compile(r"^[A-Za-z0-9_-]{1,50}$")
MAX_JSON_BYTES = 4_000_000
USER_AGENT = "Mozilla/5.0 (compatible; HunterXJob/2; read-only form check)"


def _valid_slug(value: str | None) -> bool:
    return bool(value and _SLUG_RE.match(value) and ".." not in value)


@dataclass(frozen=True, slots=True)
class WorkableJobRef:
    company: str
    shortcode: str

    def __post_init__(self) -> None:
        if not _valid_slug(self.company):
            raise ValueError(f"invalid Workable company slug: {self.company!r}")
        if not _SHORTCODE_RE.match(self.shortcode or ""):
            raise ValueError(f"invalid Workable shortcode: {self.shortcode!r}")

    @property
    def apply_url(self) -> str:
        return f"https://{WORKABLE_HOST}/{self.company}/j/{self.shortcode}/apply"

    @property
    def page_url(self) -> str:
        return f"https://{WORKABLE_HOST}/{self.company}/j/{self.shortcode}/"

    @property
    def api_url(self) -> str:
        return f"https://{WORKABLE_HOST}/api/v3/accounts/{self.company}/jobs/{self.shortcode}"

    @property
    def vault_scopes(self) -> list[str]:
        comp = self.company.lower()
        return [f"workable:{comp}", f"workable:{comp}:{self.shortcode}"]


def parse_workable_ref(url: str) -> WorkableJobRef | None:
    """Parse a Workable URL into a WorkableJobRef."""
    host = extract_public_https_host(url)
    if not host or not host_matches_domain(host, "workable.com"):
        return None
    parsed = urlparse((url or "").strip())

    # Path pattern: /{company}/j/{shortcode}/...
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 3 and parts[1].lower() == "j":
        company, shortcode = parts[0], parts[2]
        if _valid_slug(company) and _SHORTCODE_RE.match(shortcode):
            return WorkableJobRef(company=company, shortcode=shortcode)

    # Subdomain pattern: {company}.workable.com/j/{shortcode}
    if host != "workable.com" and host_matches_domain(host, "workable.com"):
        subdomain = host.removesuffix(".workable.com")
        if len(parts) >= 2 and parts[0].lower() == "j" and _valid_slug(subdomain):
            shortcode = parts[1]
            if _SHORTCODE_RE.match(shortcode):
                return WorkableJobRef(company=subdomain, shortcode=shortcode)

    return None


def workable_ref_for_job(job: Any) -> WorkableJobRef | None:
    url = getattr(job, "url", "") or ""
    ref = parse_workable_ref(url)
    if ref:
        return ref
    source = getattr(job, "source", "") or ""
    external_id = getattr(job, "external_id", "") or ""
    board = getattr(job, "board", "") or getattr(job, "company", "") or ""
    if source == "workable" and board and external_id:
        try:
            return WorkableJobRef(company=board, shortcode=external_id)
        except ValueError:
            return None
    return None


def _classify_question_type(q_type: str) -> ControlType:
    t = (q_type or "").lower()
    if t in ("free_text", "string", "text", "short_text"):
        return ControlType.TEXT
    if t in ("paragraph", "long_text", "textarea"):
        return ControlType.TEXTAREA
    if t in ("choice", "dropdown", "select"):
        return ControlType.SELECT
    if t in ("multiple_choice", "multi_choice", "radio"):
        return ControlType.RADIO
    if t in ("boolean", "yes_no", "checkbox"):
        return ControlType.CHECKBOX
    if t in ("number", "numeric", "integer"):
        return ControlType.NUMBER
    if t == "date":
        return ControlType.DATE
    if t in ("file", "attachment"):
        return ControlType.FILE
    return ControlType.TEXT


def parse_workable_payload(payload: dict[str, Any], ref: WorkableJobRef) -> RealForm:
    """Transform Workable API response into a RealForm."""
    if not isinstance(payload, dict):
        raise FormFetchError("form_fetch_failed", "Workable returned an unexpected payload")
    title = str(payload.get("title") or payload.get("name") or "Position")
    controls: list[FormControl] = [
        # Standard contact fields
        FormControl(
            key="first_name",
            label="First Name",
            control_type=ControlType.TEXT,
            required=True,
            name="firstname",
            section="personal",
            vault_keys=["first_name", "full_name"],
        ),
        FormControl(
            key="last_name",
            label="Last Name",
            control_type=ControlType.TEXT,
            required=True,
            name="lastname",
            section="personal",
            vault_keys=["last_name", "full_name"],
        ),
        FormControl(
            key="email",
            label="Email Address",
            control_type=ControlType.EMAIL,
            required=True,
            name="email",
            section="personal",
            vault_keys=["email"],
        ),
        FormControl(
            key="phone",
            label="Phone Number",
            control_type=ControlType.TEL,
            required=False,
            name="phone",
            section="personal",
            vault_keys=["phone", "mobile_phone"],
        ),
        FormControl(
            key="location",
            label="Address / Location",
            control_type=ControlType.AUTOCOMPLETE,
            required=False,
            name="address",
            section="personal",
            vault_keys=["location", "city", "address"],
        ),
        FormControl(
            key="resume",
            label="Resume / CV",
            control_type=ControlType.FILE,
            required=True,
            name="resume",
            section="attachments",
            vault_keys=["resume"],
        ),
        FormControl(
            key="cover_letter",
            label="Cover Letter",
            control_type=ControlType.FILE,
            required=False,
            name="cover_letter",
            section="attachments",
            vault_keys=["cover_letter"],
        ),
    ]

    # Parse custom screening questions if present in payload
    questions = payload.get("questions") or payload.get("application_questions") or []
    for idx, q in enumerate(questions):
        if not isinstance(q, dict):
            continue
        q_id = str(q.get("id") or f"question_{idx}")
        q_title = str(q.get("title") or q.get("body") or f"Question {idx+1}").strip()
        q_type_str = str(q.get("type") or "free_text")
        q_required = bool(q.get("required") or False)
        raw_choices = q.get("choices") or q.get("options") or []
        options = [str(c.get("label") if isinstance(c, dict) else c) for c in raw_choices if c]

        c_type = _classify_question_type(q_type_str)
        lower_title = q_title.lower()
        screening_key = classify_legal_screening_key(q_title)
        clean_key = screening_key or re.sub(r"[^a-z0-9_]+", "_", lower_title.strip()).strip("_")[:50]
        field_key = f"q_{clean_key}" if clean_key else f"q_{q_id}"
        is_sensitive = is_sensitive_legal_topic(q_title) or is_sensitive_field(q_title, clean_key or None, False)
        is_legal = any(pat in lower_title for pat in LEGAL_PATTERNS) or any(pat in lower_title for pat in AUTH_PATTERNS)

        controls.append(
            FormControl(
                key=field_key,
                label=q_title,
                control_type=c_type,
                required=q_required,
                options=options,
                name=f"questions[{q_id}]",
                sensitive=is_sensitive,
                legal=is_legal,
                section="questions",
                vault_keys=[field_key, clean_key] if clean_key else [field_key],
                option_values={opt: opt for opt in options},
                accessible_label=q_title,
                option_ids={opt: opt for opt in options},
                constraints={"required": q_required},
            )
        )

    return RealForm(
        platform="workable",
        source="workable",
        url=ref.apply_url,
        title=title,
        controls=controls,
        vault_scopes=ref.vault_scopes,
        metadata={"company": ref.company, "shortcode": ref.shortcode},
    )


def _decode_json_dict(resp: httpx.Response, source_label: str) -> dict[str, Any]:
    if len(resp.content) > MAX_JSON_BYTES:
        raise FormFetchError("form_fetch_failed", f"{source_label} payload is unexpectedly large")
    try:
        data = resp.json()
    except ValueError as exc:
        raise FormFetchError("form_fetch_failed", f"{source_label} returned a non-JSON response") from exc
    if not isinstance(data, dict):
        raise FormFetchError("form_fetch_failed", f"{source_label} returned an unexpected payload")
    return data


def fetch_workable_form(
    ref: WorkableJobRef,
    *,
    client: httpx.Client | None = None,
    timeout: float = 30.0,
) -> RealForm:
    """Fetch Workable job application schema via public read-only API or widget endpoint."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=False)

    try:
        # 1. Try public v3 API
        resp = safe_https_get(http, ref.api_url, headers=headers, allowed_domains=("workable.com",))
        if resp.is_redirect:
            raise FormFetchError("form_fetch_failed", f"Workable unsafe redirect blocked (HTTP {resp.status_code})")
        if resp.status_code == 200:
            return parse_workable_payload(_decode_json_dict(resp, "Workable"), ref)

        # 2. Fallback to v1 widget endpoint
        widget_url = f"https://{WORKABLE_HOST}/api/v1/widget/accounts/{ref.company}/jobs/{ref.shortcode}"
        resp_widget = safe_https_get(http, widget_url, headers=headers, allowed_domains=("workable.com",))
        if resp_widget.is_redirect:
            raise FormFetchError("form_fetch_failed", f"Workable unsafe redirect blocked (HTTP {resp_widget.status_code})")
        if resp_widget.status_code == 200:
            return parse_workable_payload(_decode_json_dict(resp_widget, "Workable"), ref)

        statuses = (resp.status_code, resp_widget.status_code)
        if 403 in statuses:
            raise FormFetchError("blocked_by_bot_check", "Workable request blocked: HTTP 403")
        if 404 in statuses or 410 in statuses:
            code = resp.status_code if resp.status_code in (404, 410) else resp_widget.status_code
            raise FormFetchError("job_closed", f"Workable posting {ref.shortcode} returned HTTP {code}")

        raise FormFetchError("form_fetch_failed", f"Workable returned HTTP {resp.status_code}")
    except RedirectOriginError as exc:
        raise FormFetchError("form_fetch_failed", f"Workable unsafe redirect blocked: {exc}") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FormFetchError("form_unavailable", f"network error fetching Workable posting: {exc}") from exc
    finally:
        if owns_client:
            http.close()
