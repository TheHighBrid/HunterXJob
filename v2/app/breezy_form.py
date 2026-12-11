"""Read-only extraction and parsing of Breezy HR application forms.

Breezy HR hosts employer career portals at ``https://{company}.breezy.hr/p/{position_id}``
and application forms at ``/apply``. Breezy HR exposes posting metadata and application
fields at ``https://{company}.breezy.hr/p/{position_id}/json`` or direct HTML form controls.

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

BREEZY_HOST_SUFFIX = "breezy.hr"
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
_POS_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,60}$")
MAX_JSON_BYTES = 4_000_000
USER_AGENT = "Mozilla/5.0 (compatible; HunterXJob/2; read-only form check)"


def _valid_slug(value: str | None) -> bool:
    return bool(value and _SLUG_RE.match(value) and ".." not in value)


@dataclass(frozen=True, slots=True)
class BreezyJobRef:
    company: str
    position_id: str

    def __post_init__(self) -> None:
        if not _valid_slug(self.company):
            raise ValueError(f"invalid Breezy HR company slug: {self.company!r}")
        if not _POS_ID_RE.match(self.position_id or ""):
            raise ValueError(f"invalid Breezy HR position id: {self.position_id!r}")

    @property
    def apply_url(self) -> str:
        return f"https://{self.company}.{BREEZY_HOST_SUFFIX}/p/{self.position_id}/apply"

    @property
    def page_url(self) -> str:
        return f"https://{self.company}.{BREEZY_HOST_SUFFIX}/p/{self.position_id}"

    @property
    def json_url(self) -> str:
        return f"https://{self.company}.{BREEZY_HOST_SUFFIX}/p/{self.position_id}/json"

    @property
    def vault_scopes(self) -> list[str]:
        comp = self.company.lower()
        return [f"breezy:{comp}", f"breezy:{comp}:{self.position_id}"]


def parse_breezy_ref(url: str) -> BreezyJobRef | None:
    """Parse a Breezy HR URL into a BreezyJobRef."""
    host = extract_public_https_host(url)
    if not host or host == BREEZY_HOST_SUFFIX or not host_matches_domain(host, BREEZY_HOST_SUFFIX):
        return None
    parsed = urlparse((url or "").strip())

    # company is subdomain (e.g. acme.breezy.hr)
    parts_host = host.removesuffix(f".{BREEZY_HOST_SUFFIX}")
    if not parts_host or "." in parts_host:
        return None
    company = parts_host

    parts_path = [p for p in parsed.path.split("/") if p]
    if len(parts_path) >= 2 and parts_path[0].lower() == "p":
        position_id = parts_path[1]
        if _valid_slug(company) and _POS_ID_RE.match(position_id):
            return BreezyJobRef(company=company, position_id=position_id)

    return None


def breezy_ref_for_job(job: Any) -> BreezyJobRef | None:
    url = getattr(job, "url", "") or ""
    ref = parse_breezy_ref(url)
    if ref:
        return ref
    source = getattr(job, "source", "") or ""
    external_id = getattr(job, "external_id", "") or ""
    board = getattr(job, "board", "") or getattr(job, "company", "") or ""
    if source == "breezy" and board and external_id:
        try:
            return BreezyJobRef(company=board, position_id=external_id)
        except ValueError:
            return None
    return None


def parse_breezy_payload(payload: dict[str, Any], ref: BreezyJobRef) -> RealForm:
    """Transform Breezy HR position payload into a RealForm."""
    if not isinstance(payload, dict):
        raise FormFetchError("form_fetch_failed", "Breezy returned an unexpected payload")
    title = str(payload.get("name") or payload.get("title") or "Position")
    controls: list[FormControl] = [
        FormControl(
            key="name",
            label="Full Name",
            control_type=ControlType.TEXT,
            required=True,
            name="name",
            section="personal",
            vault_keys=["full_name", "first_name", "last_name"],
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
            name="phone_number",
            section="personal",
            vault_keys=["phone", "mobile_phone"],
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
            control_type=ControlType.TEXTAREA,
            required=False,
            name="cover_letter",
            section="attachments",
            vault_keys=["cover_letter"],
        ),
    ]

    # Parse custom screening questionnaire if provided in payload
    questionnaire = payload.get("questionnaire") or payload.get("questions") or []
    for idx, q in enumerate(questionnaire):
        if not isinstance(q, dict):
            continue
        q_id = str(q.get("id") or f"breezy_q_{idx}")
        q_title = str(q.get("name") or q.get("question") or q.get("text") or f"Question {idx+1}").strip()
        q_required = bool(q.get("required") or False)
        q_type = str(q.get("type") or "text").lower()
        options = [str(opt) for opt in q.get("options") or [] if opt]

        c_type = ControlType.TEXT
        if q_type in ("textarea", "multiline"):
            c_type = ControlType.TEXTAREA
        elif q_type in ("dropdown", "select"):
            c_type = ControlType.SELECT
        elif q_type in ("radio", "choice"):
            c_type = ControlType.RADIO
        elif q_type in ("checkbox", "boolean"):
            c_type = ControlType.CHECKBOX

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
                name=f"question_{q_id}",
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
        platform="breezy",
        source="breezy",
        url=ref.apply_url,
        title=title,
        controls=controls,
        vault_scopes=ref.vault_scopes,
        metadata={"company": ref.company, "position_id": ref.position_id},
    )


def fetch_breezy_form(
    ref: BreezyJobRef,
    *,
    client: httpx.Client | None = None,
    timeout: float = 30.0,
) -> RealForm:
    """Fetch Breezy HR application schema via JSON API."""
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=False)

    try:
        resp = safe_https_get(http, ref.json_url, headers=headers, allowed_domains=(BREEZY_HOST_SUFFIX,))
        if resp.is_redirect:
            raise FormFetchError("form_fetch_failed", f"Breezy unsafe redirect blocked (HTTP {resp.status_code})")
        if resp.status_code == 200:
            if len(resp.content) > MAX_JSON_BYTES:
                raise FormFetchError("form_fetch_failed", "Breezy payload is unexpectedly large")
            try:
                data = resp.json()
            except ValueError as exc:
                raise FormFetchError("form_fetch_failed", "Breezy returned a non-JSON response") from exc
            return parse_breezy_payload(data, ref)

        if resp.status_code in (404, 410):
            raise FormFetchError("job_closed", f"Breezy posting {ref.position_id} returned HTTP {resp.status_code}")
        if resp.status_code == 403:
            raise FormFetchError("blocked_by_bot_check", f"Breezy request blocked: HTTP {resp.status_code}")
        raise FormFetchError("form_fetch_failed", f"Breezy returned HTTP {resp.status_code}")
    except RedirectOriginError as exc:
        raise FormFetchError("form_fetch_failed", f"Breezy unsafe redirect blocked: {exc}") from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise FormFetchError("form_unavailable", f"network error fetching Breezy HR posting: {exc}") from exc
    finally:
        if owns_client:
            http.close()
