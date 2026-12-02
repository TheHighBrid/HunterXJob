"""Read-only extraction of a real Greenhouse application form.

The public Greenhouse Job Board API exposes the application questions for a
posting at ``GET /v1/boards/{board}/jobs/{id}?questions=true``. This module
turns that payload into :class:`~app.form_engine.FormControl` objects so the
dry-run pipeline plans against the employer's actual form instead of a
sample.

Safety contract:

* Only HTTP GET requests are made, only to ``boards-api.greenhouse.io``,
  and redirects are not followed.
* Nothing is submitted, uploaded, or posted. There is no code path in this
  module that writes to Greenhouse.
* If the real form cannot be fetched or parsed, :class:`FormFetchError` is
  raised with a review reason code. Callers must surface it; there is no
  silent fallback to a sample form.
"""
from __future__ import annotations

import asyncio
import contextlib
import re
import unicodedata
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from app import fixture_origin
from app.answer_vault import SENSITIVE_KEYS
from app.form_engine import (
    AUTH_PATTERNS,
    LEGAL_PATTERNS,
    SENSITIVE_PATTERNS,
    ControlType,
    FormControl,
)
from app.prior_employment import PRIOR_EMPLOYMENT_RE, tag_prior_employer

GREENHOUSE_API_HOST = "boards-api.greenhouse.io"
GREENHOUSE_EMBED_HOST = "job-boards.greenhouse.io"


def api_base() -> str:
    """Scheme and host for the public boards API (a loopback fixture server only under Gate 1)."""
    return fixture_origin.active_origin() or f"https://{GREENHOUSE_API_HOST}"


def embed_base() -> str:
    """Scheme and host for the hosted embed form (a loopback fixture server only under Gate 1)."""
    return fixture_origin.active_origin() or f"https://{GREENHOUSE_EMBED_HOST}"


def is_api_request(url: httpx.URL) -> bool:
    """True only for a request to the boards API origin (exact scheme, host, and port)."""
    base = httpx.URL(api_base())
    return url.scheme == base.scheme and url.host == base.host and url.port == base.port


_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
_JOB_ID_RE = re.compile(r"^[0-9]{1,20}$")


class FormFetchError(RuntimeError):
    """The real application form could not be obtained.

    ``reason_code`` is a review-queue reason: ``form_unavailable`` when the
    posting is gone or unsupported, ``form_fetch_failed`` for transport or
    parsing failures.
    """

    def __init__(self, reason_code: str, detail: str) -> None:
        super().__init__(f"{reason_code}: {detail}")
        self.reason_code = reason_code
        self.detail = detail


@dataclass(frozen=True, slots=True)
class GreenhouseJobRef:
    board: str
    job_id: str

    def __post_init__(self) -> None:
        if not _TOKEN_RE.match(self.board or ""):
            raise ValueError(f"invalid Greenhouse board token: {self.board!r}")
        if not _JOB_ID_RE.match(self.job_id or ""):
            raise ValueError(f"invalid Greenhouse job id: {self.job_id!r}")

    @property
    def api_url(self) -> str:
        return f"{api_base()}/v1/boards/{self.board}/jobs/{self.job_id}"

    @property
    def embed_url(self) -> str:
        return f"{embed_base()}/embed/job_app?for={self.board}&token={self.job_id}"

    @property
    def vault_scopes(self) -> list[str]:
        return [f"greenhouse:{self.board}", f"greenhouse:{self.board}:{self.job_id}"]


@dataclass(slots=True)
class RealForm:
    """An application form obtained from the live employer posting."""

    platform: str
    source: str
    url: str
    title: str
    controls: list[FormControl]
    vault_scopes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    handoff: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    fetched_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def summary(self) -> dict[str, Any]:
        sections: dict[str, int] = {}
        for control in self.controls:
            sections[control.section] = sections.get(control.section, 0) + 1
        return {
            "platform": self.platform,
            "source": self.source,
            "url": self.url,
            "title": self.title,
            "fetched_at": self.fetched_at,
            "fields_total": len(self.controls),
            "fields_required": sum(1 for control in self.controls if control.required),
            "sections": sections,
            "warnings": list(self.warnings),
            "handoff": self.handoff,
            "metadata": dict(self.metadata),
        }


def _valid_token(value: str | None) -> bool:
    return bool(value and _TOKEN_RE.match(value))


def _valid_job_id(value: str | None) -> bool:
    return bool(value and _JOB_ID_RE.match(value))


def parse_greenhouse_ref(
    url: str,
    *,
    board_hint: str | None = None,
    job_id_hint: str | None = None,
) -> GreenhouseJobRef | None:
    """Identify the Greenhouse board token and job id for a posting.

    Recognizes hosted board URLs (``boards.greenhouse.io/{token}/jobs/{id}``
    and ``job-boards.greenhouse.io/...``), embed URLs
    (``/embed/job_app?for={token}&token={id}``), and employer career pages
    carrying ``gh_jid`` when the board token is known from discovery.
    """
    parsed = urlparse(url or "")
    host = parsed.netloc.lower()
    query = parse_qs(parsed.query)
    path_parts = [part for part in parsed.path.split("/") if part]

    if host.endswith("greenhouse.io"):
        if path_parts[:2] == ["embed", "job_app"]:
            token = (query.get("for") or [None])[0]
            job_id = (query.get("token") or [None])[0]
            if _valid_token(token) and _valid_job_id(job_id):
                return GreenhouseJobRef(token, job_id)
        if len(path_parts) >= 3 and path_parts[1] == "jobs":
            token, job_id = path_parts[0], path_parts[2]
            if _valid_token(token) and _valid_job_id(job_id):
                return GreenhouseJobRef(token, job_id)

    gh_jid = (query.get("gh_jid") or [None])[0]
    job_id = gh_jid if _valid_job_id(gh_jid) else job_id_hint
    if _valid_token(board_hint) and _valid_job_id(job_id):
        return GreenhouseJobRef(board_hint, job_id)  # type: ignore[arg-type]
    return None


def ref_for_job(job: Any) -> GreenhouseJobRef | None:
    """Build a ref from a discovered ``Job`` row.

    Greenhouse discovery stores the board token in ``company`` and the job id
    in ``external_id``; those are only trusted when ``source`` is greenhouse.
    """
    from_greenhouse = (getattr(job, "source", "") or "") == "greenhouse"
    return parse_greenhouse_ref(
        getattr(job, "url", "") or "",
        board_hint=getattr(job, "company", None) if from_greenhouse else None,
        job_id_hint=getattr(job, "external_id", None) if from_greenhouse else None,
    )


# --- question classification -------------------------------------------------

_STANDARD_FIELDS = {
    "first_name": ControlType.TEXT,
    "last_name": ControlType.TEXT,
    "preferred_name": ControlType.TEXT,
    "email": ControlType.EMAIL,
    "phone": ControlType.TEL,
    "resume": ControlType.FILE,
    "resume_text": ControlType.TEXTAREA,
    "cover_letter": ControlType.FILE,
    "cover_letter_text": ControlType.TEXTAREA,
}

_COUNTRY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ca", re.compile(
        r"\bcanad|\bontario\b|\bquebec\b|\bqu[ée]bec\b|\bbritish columbia\b|\balberta\b|\bmanitoba\b|"
        r"\bsaskatchewan\b|\bnova scotia\b|\bnew brunswick\b|\bnewfoundland\b|\bprince edward island\b|"
        r",\s*(?:on|qc|bc|ab|mb|sk|ns|nb|nl|pe)\b",
        re.IGNORECASE,
    )),
    ("us", re.compile(r"\bunited states\b|\bu\.s\.(?:a\.)?|\busa\b|\bus\b", re.IGNORECASE)),
    ("uk", re.compile(r"\bunited kingdom\b|\bu\.k\.|\buk\b|\bengland\b|\bbritain\b", re.IGNORECASE)),
)

_RESIDENCE_RE = re.compile(
    r"country of residence|current country|current location|your country|where you (?:currently )?(?:live|reside)",
    re.IGNORECASE,
)
_CONDITIONAL_RE = re.compile(
    r"\bif (?:you answered|yes|no|so|other|\"other\"|\u201cyes|\u201cother)|if [\"\u201c]?other[\"\u201d]? is selected",
    re.IGNORECASE,
)
_ROLE_LOCATION_RE = re.compile(
    r"this location|this (?:position|role|job)|"
    r"(?:the|this) (?:position|role|job)(?:\s+you\s+are\s+applying\s+for)?\s+is\s+located|"
    r"where (?:this|the) (?:position|role|job)",
    re.IGNORECASE,
)


def detect_country(text: str) -> str | None:
    """Return a single country code mentioned in ``text``, or None if zero or several."""
    hits = {code for code, pattern in _COUNTRY_PATTERNS if pattern.search(text or "")}
    return hits.pop() if len(hits) == 1 else None


def _country_scoped(base: str, label: str, job_location: str) -> str | None:
    """Scope a work-authorization style key to the country the question is about.

    A single global "Yes" must never be reused across countries, so the key
    always names the country explicitly. Questions that do not identify a
    country unambiguously get no shared key and therefore go to review unless
    the owner answered that specific question.
    """
    if _RESIDENCE_RE.search(label):
        return f"{base}_residence_country"
    country = detect_country(label)
    if country is None and _ROLE_LOCATION_RE.search(label):
        country = detect_country(job_location)
    return f"{base}_{country}" if country else None


_WORK_AUTH_RE = re.compile(
    r"(?:legally )?(?:eligible|authori[sz]ed|permitted|entitled) to work|work authori[sz]ation|right to work|work permit"
)
# Eligibility phrased as "without (requiring / the need for visa) sponsorship"
# is work authorization, not a "do you require sponsorship?" question.
_WITHOUT_SPONSORSHIP_RE = re.compile(
    r"without(?:\s+(?:requiring|needed|needing|the\s+need\s+for))?(?:\s+(?:a\s+)?(?:visa|work|employment))?\s+sponsorship"
)
# "Have you worked for <employer> before?" is employer-specific: never shared.
_PRIOR_EMPLOYMENT_RE = PRIOR_EMPLOYMENT_RE

# Ordered rules: (patterns that must all match, canonical key, max label length).
_KEY_RULES: tuple[tuple[tuple[re.Pattern[str], ...], str, int | None], ...] = (
    ((re.compile(r"linkedin"),), "linkedin_url", None),
    ((re.compile(r"github"),), "github_url", None),
    ((re.compile(r"portfolio|personal website|\bwebsite\b"),), "website_url", None),
    ((re.compile(r"pronoun"),), "pronouns", None),
    ((re.compile(r"preferred (?:full |first )?name|name you.?d prefer"),), "preferred_name", None),
    ((re.compile(r"^(?:your\s+)?legal\s+(?:first|given)\s+name$"),), "first_name", None),
    ((re.compile(r"^(?:your\s+)?legal\s+(?:last|family)\s+name$|^(?:your\s+)?legal\s+surname$"),), "last_name", None),
    ((re.compile(r"^(?:your\s+)?full[ -]?name$|^(?:first\s+and\s+last\s+name|legal\s+name)$"),), "full_name", None),
    # Salary acceptance / alignment (checked before salary expectation so alignment questions aren't trapped in amount)
    ((re.compile(r"(?:reviewed|aligned|expectations aligned|accept).*(?:salary|compensation|range)|(?:salary|compensation|range).*(?:aligned|alignment|acceptable|accept)"),), "salary_acceptance", None),
    ((re.compile(r"salary|compensation expectation|pay expectation|desired (?:pay|compensation)"),), "salary_expectation", None),
    ((re.compile(r"current (?:company|employer)"),), "current_company", 60),
    ((re.compile(r"current (?:job )?title|current role"),), "current_title", 60),
    # Availability / start date (not education or employment history start).
    ((re.compile(
        r"earliest (?:start|availability)|available to (?:start|onboard)|onboard with|when (?:can|could) you start|"
        r"start date|date you (?:can |could )?(?:start|be available)|available start|notice period"
    ),), "start_date", None),
    # Current work status (not employment agreements / prior-employer history).
    ((re.compile(
        r"employment status|currently employ(?:ed|ment)|are you (?:currently )?(?:employed|working)\b|"
        r"\bwork status\b|full[- ]time or part[- ]time"
    ),), "employment_status", 100),
    ((re.compile(
        r"background check|criminal (?:background|record) check|"
        r"consent (?:to|for) (?:a )?(?:background|criminal)|"
        r"(?:background|criminal).{0,40}consent"
    ),), "background_check_consent", None),
    ((re.compile(r"identity (?:verification|check)|verify your identity|verification.*interview"),), "identity_verification_consent", None),
    ((re.compile(
        r"terms (?:and|&) conditions|terms of (?:use|service)|"
        r"disclaimer|read and agree|acknowledge and agree|"
        r"below disclaimer and consent|applicant (?:declaration|agreement)|"
        r"certif(?:y|ication).*true and (?:accurate|complete)|"
        r"declaration and consent|privacy notice and consent"
    ),), "terms_consent", None),
    ((re.compile(
        r"which work location|work location.*(?:work|suit)|preferred work location|"
        r"work (?:arrangement|preference|model)|remote.*hybrid|hybrid.*remote|"
        r"remote within canada"
    ),), "work_location_preference", None),
    ((re.compile(
        r"education(?:al)? (?:level|attainment)|highest (?:level of )?education|"
        r"highest degree|degree (?:level|obtained)|level of education"
    ),), "education_level", None),
    ((re.compile(r"relocat"),), "willing_to_relocate", None),
    # Ottawa / NCR commute willingness (both patterns required).
    ((re.compile(r"commute|travel to|willing to (?:travel|drive)|distance to|hybrid|on[- ]?site"),
      re.compile(r"ottawa|gatineau|national capital|\bncr\b")), "ottawa_commute", None),
    ((re.compile(r"how did you hear|hear(?:d)? about"),), "referral_source", None),
    ((re.compile(r"(?:resid|located|\blive\b|based).*(?:canada|in ca\b)|(?:are you in|living in)\s+canada"),), "located_in_canada", None),
    ((re.compile(r"country"), re.compile(r"resid|located|\blive\b|based")), "country_of_residence", None),
    ((re.compile(r"time ?zone"),), "time_zone", None),
    # Experience and motivation
    ((re.compile(r"fintech|financial services?|banking experience"),), "financial_experience", None),
    ((re.compile(r"why\s+(?:are\s+you\s+(?:interested|excited)|(?:do\s+you\s+want\s+to\s+work)|wealthsimple|float|[a-z0-9_-]+)|what\s+interests\s+you\s+about"),), "why_company_motivation", None),
    ((re.compile(r"underwriting|credit policy|underwrite"),), "direct_underwriting", None),
    ((re.compile(r"smb lending|small business.*lending|commercial lending"),), "smb_lending", None),
    ((re.compile(r"how\s+you\s+use\s+sql|\bsql\b.*role|\buse\s+sql\b"),), "sql_skill", None),
    ((re.compile(r"card fraud|fraud (?:prevention|work|experience|investigation)"),), "fraud_experience", None),
    ((re.compile(r"require (?:any )?(?:type of )?accommodation"),), "accommodation_required", None),
    ((re.compile(r"who referred you|name of the person who referred you"),), "current_employee_referral", None),
)

# Spoken / bilingual language questions. Programming-language prompts must not match.
_LANGUAGE_RE = re.compile(
    r"bilingual(?:ism)?|"
    r"(?:canadian )?french.{0,60}english|english.{0,60}(?:canadian )?french|"
    r"level of language skill|spoken languages?|language proficiency|"
    r"(?:fluen(?:t|cy)|proficien(?:t|cy)) in (?:french|english|fran[cç]ais)|"
    r"speak (?:french|english|fran[cç]ais) fluently|"
    r"english and french|french and english"
)
_PROGRAMMING_LANG_RE = re.compile(
    r"scripting language|programming language|python|javascript|typescript|"
    r"\bjava\b|c\+\+|\bruby\b|golang|\bsql\b|llm ecosystem"
)
_CITIZENSHIP_RE = re.compile(r"\bcitizen(?:ship)?\b")
# "Who referred you / employee's name" asks for a person, not a source.
_REFERRER_NAME_RE = re.compile(
    r"referr(?:er|al)'?s? (?:full )?name|name of (?:the |your )?(?:referr\w*|employee)|"
    r"employee'?s? (?:full )?name|who referred you|referred by|"
    r"referred you.{0,80}\b(?:their |full )?name\b"
)


def _rule_key(text: str) -> str | None:
    for patterns, key, max_length in _KEY_RULES:
        if max_length is not None and len(text) > max_length:
            continue
        if all(pattern.search(text) for pattern in patterns):
            return key
    return None


def classify_question(label: str, job_location: str = "") -> str | None:
    """Map a custom question label to a canonical answer-vault key.

    Deterministic patterns only. Returns None for employer-specific or
    unrecognized questions; those must be answered per question.
    """
    text = " ".join((label or "").split()).lower()
    # Conditional follow-ups ("if you answered yes...") depend on another
    # answer and are never shared across questions.
    if not text or _CONDITIONAL_RE.search(text):
        return None
    if _WITHOUT_SPONSORSHIP_RE.search(text) and _WORK_AUTH_RE.search(text):
        return _country_scoped("work_authorization", text, job_location)
    if "sponsor" in text:
        return _country_scoped("sponsorship", text, job_location)
    if _WORK_AUTH_RE.search(text):
        return _country_scoped("work_authorization", text, job_location)
    if _CITIZENSHIP_RE.search(text):
        return _country_scoped("citizenship", text, job_location)
    if _PRIOR_EMPLOYMENT_RE.search(text):
        return None
    if _REFERRER_NAME_RE.search(text):
        return None
    if _LANGUAGE_RE.search(text) and not _PROGRAMMING_LANG_RE.search(text):
        return "language_proficiency"
    return _rule_key(text)


_ALLOWED_LEGAL_KEYS = frozenset({
    "background_check_consent",
    "identity_verification_consent",
    "terms_consent",
    "general_consent",
    "privacy_consent",
    "disclaimer_consent",
    "agreement_consent",
    "drug_screening_consent",
    "credit_check_consent",
})


def shared_answer_key(label: str, job_location: str = "") -> str | None:
    """Canonical vault key for a form question.

    Recognized standard candidate declarations and consents share an explicit
    policy answer from the vault. Employer-specific or unknown legal terms
    are returned for vault resolution (Tier 2/3) rather than failing closed.
    """
    classified = classify_question(label, job_location)
    if _looks_like(label, LEGAL_PATTERNS):
        # Allow standard legal consents to resolve via vault; only truly unknown
        # employer-specific legal terms return None for manual review.
        return classified
    return classified


_DEMOGRAPHIC_KEYS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"gender", re.IGNORECASE), "gender"),
    (re.compile(r"sexual orientation", re.IGNORECASE), "sexual_orientation"),
    (re.compile(r"hispanic|latin", re.IGNORECASE), "hispanic_ethnicity"),
    (re.compile(r"race|ethnic", re.IGNORECASE), "race_ethnicity"),
    (re.compile(r"disab", re.IGNORECASE), "disability"),
    (re.compile(r"veteran", re.IGNORECASE), "veteran_status"),
    (re.compile(r"pronoun", re.IGNORECASE), "pronouns"),
)


def _demographic_key(label: str) -> str | None:
    for pattern, key in _DEMOGRAPHIC_KEYS:
        if pattern.search(label or ""):
            return key
    return None


def _looks_like(text: str, patterns: Iterable[str]) -> bool:
    lowered = (text or "").lower()
    return any(pattern in lowered for pattern in patterns)


def _is_sensitive_key(key: str | None) -> bool:
    if not key:
        return False
    return key in SENSITIVE_KEYS or key.startswith(
        ("work_authorization", "sponsorship", "citizenship", "background_check")
    )


_TYPE_MAP = {
    "input_text": ControlType.TEXT,
    "input_date": ControlType.DATE,
    "date": ControlType.DATE,
    "textarea": ControlType.TEXTAREA,
    "input_file": ControlType.FILE,
    "input_hidden": ControlType.HIDDEN,
    "multi_value_single_select": ControlType.SELECT,
    "multi_value_multi_select": ControlType.MULTISELECT,
}


def _field_control_type(name: str, raw_type: str, section: str) -> ControlType:
    control_type = _TYPE_MAP.get(raw_type, ControlType.UNKNOWN)
    if name in _STANDARD_FIELDS and control_type is ControlType.TEXT:
        control_type = _STANDARD_FIELDS[name]
    if section == "location" and name == "location":
        control_type = ControlType.AUTOCOMPLETE
    return control_type


def _field_options(field_data: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    options: list[str] = []
    option_values: dict[str, str] = {}
    for value in field_data.get("values") or []:
        option_label = " ".join(str(value.get("label", "")).split())
        if option_label:
            options.append(option_label)
            option_values[option_label] = str(value.get("value", ""))
    return options, option_values


def _canonical_key(name: str, label: str, section: str, job_location: str) -> str | None:
    if section == "eeoc":
        return name or _demographic_key(label)
    if name in _STANDARD_FIELDS or section == "location":
        return name
    return shared_answer_key(label, job_location)


def _is_sensitive_field(label: str, canonical: str | None, voluntary: bool) -> bool:
    return (
        voluntary
        or _is_sensitive_key(canonical)
        or _looks_like(label, SENSITIVE_PATTERNS)
        or _looks_like(label, AUTH_PATTERNS)
    )


def _control_from_field(
    field_data: dict[str, Any],
    *,
    label: str,
    required: bool,
    section: str,
    job_location: str,
    position: int,
) -> FormControl:
    raw_name = str(field_data.get("name") or "")
    name = raw_name.removesuffix("[]")
    raw_type = str(field_data.get("type") or "")
    control_type = _field_control_type(name, raw_type, section)
    options, option_values = _field_options(field_data)
    canonical = _canonical_key(name, label, section, job_location)
    voluntary = section == "eeoc"
    vault_keys = [name]
    if canonical and canonical != name:
        vault_keys.append(canonical)
    return FormControl(
        key=name or f"field_{position}",
        label=" ".join(label.split()),
        control_type=control_type,
        required=required,
        options=options,
        name=raw_name,
        input_type=raw_type,
        evidence=[f"greenhouse_api:{section}", f"type={raw_type}", f"name={raw_name}"],
        confidence=0.2 if control_type is ControlType.UNKNOWN else 0.9,
        sensitive=_is_sensitive_field(label, canonical, voluntary),
        legal=not voluntary and _looks_like(label, LEGAL_PATTERNS),
        section=section,
        vault_keys=vault_keys,
        option_values=option_values,
        # --- v7: form control normalization ---
        accessible_label=" ".join(label.split()),
        locale=None,
        help_text="",
        option_ids={label: str(opt_id) for opt_id, label in option_values.items()} if option_values else {},
        constraints={"required": required} if required else {},
    )


def _question_controls(questions: Iterable[dict[str, Any]], section: str, job_location: str, start: int) -> list[FormControl]:
    controls: list[FormControl] = []
    for question in questions or []:
        label = str(question.get("label") or "")
        fields = question.get("fields") or []
        for index, field_data in enumerate(fields):
            # Greenhouse groups alternatives under one question (e.g. a résumé
            # file OR pasted résumé text). Requiredness belongs to the primary
            # field; alternatives are optional.
            controls.append(_control_from_field(
                field_data,
                label=label,
                required=bool(question.get("required")) and index == 0,
                section=section,
                job_location=job_location,
                position=start + len(controls),
            ))
    return controls


def _demographic_controls(block: dict[str, Any] | None) -> list[FormControl]:
    controls: list[FormControl] = []
    for question in (block or {}).get("questions") or []:
        qid = str(question.get("id") or len(controls))
        label = " ".join(str(question.get("label") or "").split())
        raw_type = str(question.get("type") or "")
        control_type = _TYPE_MAP.get(raw_type, ControlType.UNKNOWN)
        options: list[str] = []
        option_values: dict[str, str] = {}
        for option in question.get("answer_options") or []:
            option_label = " ".join(str(option.get("label", "")).split())
            if option_label:
                options.append(option_label)
                option_values[option_label] = str(option.get("id", ""))
        key = f"demographic_{qid}"
        canonical = _demographic_key(label)
        controls.append(FormControl(
            key=key,
            label=label,
            control_type=control_type,
            required=bool(question.get("required")),
            options=options,
            name=qid,
            input_type=raw_type,
            evidence=["greenhouse_api:demographic", f"type={raw_type}", f"id={qid}"],
            confidence=0.2 if control_type is ControlType.UNKNOWN else 0.9,
            sensitive=True,
            legal=False,
            section="demographic",
            vault_keys=[key, canonical] if canonical else [key],
            option_values=option_values,
            # --- v7: form control normalization ---
            accessible_label=label,
            locale=None,
            help_text="",
            option_ids={label: str(opt_id) for opt_id, label in option_values.items()} if option_values else {},
            constraints={"required": bool(question.get("required"))},
        ))
    return controls


_GDPR_CONSENTS = (
    ("requires_consent", "gdpr_consent_given", "Consent to the employer's candidate data processing notice"),
    ("requires_processing_consent", "gdpr_processing_consent_given", "Consent to processing of application data"),
    ("requires_retention_consent", "gdpr_retention_consent_given", "Consent to retention of application data"),
)


def _data_compliance_controls(entries: Iterable[dict[str, Any]] | None, has_demographics: bool) -> list[FormControl]:
    controls: list[FormControl] = []
    for entry in entries or []:
        wanted = [(name, label) for flag, name, label in _GDPR_CONSENTS if entry.get(flag)]
        if has_demographics and entry.get("demographic_data_consent_applies"):
            wanted.append(("gdpr_demographic_data_consent_given", "Consent to processing of voluntary demographic data"))
        for name, label in wanted:
            controls.append(FormControl(
                key=name,
                label=label,
                control_type=ControlType.CHECKBOX,
                required=True,
                name=name,
                input_type="checkbox",
                evidence=[f"greenhouse_api:data_compliance:{entry.get('type', '')}"],
                confidence=0.9,
                sensitive=False,
                legal=True,
                section="data_compliance",
                vault_keys=[name],
                # --- v7: form control normalization ---
                accessible_label=label,
                locale=None,
                help_text="",
                option_ids={},
                constraints={"required": True},
            ))
    return controls


def parse_greenhouse_payload(payload: dict[str, Any], ref: GreenhouseJobRef) -> RealForm:
    """Convert a ``?questions=true`` job payload into a :class:`RealForm`."""
    if not isinstance(payload, dict) or not isinstance(payload.get("questions"), list):
        raise FormFetchError("form_fetch_failed", "Greenhouse response did not include application questions")
    if not payload["questions"]:
        raise FormFetchError("form_fetch_failed", "Greenhouse returned an empty question list")

    job_location = str((payload.get("location") or {}).get("name") or "")
    controls = _question_controls(payload["questions"], "application", job_location, 0)
    controls += _question_controls(payload.get("location_questions") or [], "location", job_location, len(controls))
    for block in payload.get("compliance") or []:
        controls += _question_controls(block.get("questions") or [], "eeoc", job_location, len(controls))
    demographic = _demographic_controls(payload.get("demographic_questions"))
    controls += demographic
    controls += _data_compliance_controls(payload.get("data_compliance"), bool(demographic))

    seen: set[str] = set()
    for control in controls:
        if control.key in seen:
            raise FormFetchError("form_fetch_failed", f"duplicate field name {control.key!r} in Greenhouse payload")
        seen.add(control.key)

    warnings: list[str] = []
    deadline = payload.get("application_deadline")
    if deadline:
        warnings.append(f"application deadline: {deadline}")
    if any(control.control_type is ControlType.UNKNOWN for control in controls):
        warnings.append("form contains field types this engine does not support")

    tag_prior_employer(controls, ref.board)
    abs_url = str(payload.get("absolute_url") or "").strip()
    target_url = abs_url if abs_url and "greenhouse.io" in abs_url else ref.embed_url
    return RealForm(
        platform="greenhouse",
        source="greenhouse_api",
        url=target_url,
        title=str(payload.get("title") or ""),
        controls=controls,
        vault_scopes=ref.vault_scopes,
        warnings=warnings,
        metadata={
            "board": ref.board,
            "job_id": ref.job_id,
            "api_url": ref.api_url,
            "embed_url": ref.embed_url,
            "job_location": job_location,
            "company_name": payload.get("company_name"),
            "updated_at": payload.get("updated_at"),
        },
    )


def fetch_greenhouse_payload(ref: GreenhouseJobRef, *, client: httpx.Client | None = None, timeout: float = 20.0) -> dict[str, Any]:
    """GET the public job payload with questions. Never writes anything."""
    owns_client = client is None
    http = client or httpx.Client(timeout=timeout, follow_redirects=False, headers={"Accept": "application/json"})
    try:
        request = http.build_request("GET", ref.api_url, params={"questions": "true"})
        if request.method != "GET" or not is_api_request(request.url):
            raise FormFetchError("form_fetch_failed", "refusing non-GET or off-host form request")
        try:
            response = http.send(request)
        except httpx.HTTPError as exc:
            raise FormFetchError("form_fetch_failed", f"could not reach Greenhouse: {exc.__class__.__name__}: {exc}") from exc
        if response.status_code == 404:
            raise FormFetchError("form_unavailable", "posting not found on the Greenhouse board (closed or removed)")
        if response.status_code != 200:
            raise FormFetchError("form_fetch_failed", f"Greenhouse returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise FormFetchError("form_fetch_failed", "Greenhouse returned a non-JSON response") from exc
        if not isinstance(data, dict):
            raise FormFetchError("form_fetch_failed", "Greenhouse returned an unexpected payload")
        return data
    finally:
        if owns_client:
            http.close()


def fetch_greenhouse_form(ref: GreenhouseJobRef, *, client: httpx.Client | None = None, timeout: float = 20.0) -> RealForm:
    return parse_greenhouse_payload(fetch_greenhouse_payload(ref, client=client, timeout=timeout), ref)


# --- browser-side DOM widget helpers (no network, no submission) --------------------------------
#
# Greenhouse's React controls use ids such as ``question_123[]`` or React ``useId`` values like
# ``:r1:``. A raw ``#id`` selector built from those raises a DOMException in the browser, so ids
# are either escaped exactly like CSSOM ``CSS.escape`` or resolved with ``getElementById``.

#: Page function that resolves an element by exact DOM id, with no selector parsing at all.
ELEMENT_BY_ID_JS = "(id) => document.getElementById(id)"


def _css_escape_char(char: str, index: int, value: str) -> str:
    code = ord(char)
    if code == 0:
        return "\ufffd"
    if 0x01 <= code <= 0x1F or code == 0x7F:
        return f"\\{code:x} "
    if char.isdigit() and char.isascii() and (index == 0 or (index == 1 and value[0] == "-")):
        return f"\\{code:x} "
    if code >= 0x80 or char in "-_" or (char.isascii() and char.isalnum()):
        return char
    return "\\" + char


def css_escape(value: str) -> str:
    """Python mirror of CSSOM ``CSS.escape`` (https://drafts.csswg.org/cssom/#serialize-an-identifier)."""
    if value == "-":
        return "\\-"
    return "".join(_css_escape_char(char, index, value) for index, char in enumerate(value))


def css_id_selector(element_id: str) -> str:
    """``#id`` selector that is valid for any DOM id, including ``question_1[]`` and ``:r1:``."""
    if not element_id:
        raise ValueError("an element id is required")
    return "#" + css_escape(element_id)


def id_attribute_selector(element_id: str) -> str:
    """``[id="..."]`` selector with the string value escaped (quotes and backslashes)."""
    escaped = element_id.replace("\\", "\\\\").replace('"', '\\"')
    return f'[id="{escaped}"]'


def split_idrefs(value: str | None) -> list[str]:
    """IDREF list from ``aria-labelledby`` / ``aria-describedby`` / ``aria-controls``."""
    return (value or "").split()


async def resolve_element_by_id(page: Any, element_id: str) -> Any | None:
    """Element with exactly this id via ``document.getElementById``, or None. Never raises."""
    if not element_id:
        return None
    try:
        handle = await page.evaluate_handle(ELEMENT_BY_ID_JS, element_id)
        return handle.as_element()
    except Exception:  # noqa: BLE001 - a detached page or a bad id must fail closed, not crash
        return None


# --- Greenhouse delayed location autocomplete ---------------------------------------------------

_PROVINCES = {
    "on": "ontario", "qc": "quebec", "bc": "british columbia", "ab": "alberta", "mb": "manitoba",
    "sk": "saskatchewan", "ns": "nova scotia", "nb": "new brunswick", "nl": "newfoundland and labrador",
    "pe": "prince edward island", "pei": "prince edward island", "yt": "yukon",
    "nt": "northwest territories", "nu": "nunavut",
}
_LOCATION_READBACK_JS = """(el) => {
  const own = (el.value || '').trim();
  if (own) return own;
  const shell = el.closest('.select__control, .select-shell, .select__container, [class*="container"]');
  const single = shell && shell.querySelector('[class*="single-value"]');
  return ((single || el).textContent || '').trim();
}"""


def _location_tokens(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().casefold()
    tokens: list[str] = []
    for raw in re.split(r"[^a-z0-9]+", folded):
        if raw:
            tokens.extend(_PROVINCES.get(raw, raw).split())
    return tokens


def choose_location_option(answer: str, options: list[str]) -> str | None:
    """The single option that confidently matches ``answer``, else None (fail closed).

    Every answer token must appear as a whole token in the option ("Nottawa" never matches
    "Ottawa"; "Ottawa, KS, USA" never matches "Ottawa, Ontario, Canada"). Among matches the one
    with the fewest extra tokens wins; a tie is ambiguous and returns None.
    """
    wanted = _location_tokens(answer)
    if not wanted:
        return None
    ranked: list[tuple[int, str]] = []
    for option in options:
        tokens = _location_tokens(option)
        if tokens == wanted:
            return option
        if all(token in tokens for token in wanted):
            ranked.append((len(tokens) - len(wanted), option))
    ranked.sort(key=lambda item: item[0])
    if not ranked or (len(ranked) > 1 and ranked[0][0] == ranked[1][0]):
        return None
    return ranked[0][1]


@dataclass(slots=True)
class LocationFillResult:
    status: str  # "filled" or "review"
    reason: str | None = None
    query: str = ""
    selected: str | None = None
    readback: str = ""
    options: list[str] = field(default_factory=list)


async def _type_location_query(combobox: Any, query: str, key_delay_ms: int) -> None:
    # Focus is best effort; typing below still targets the element.
    with contextlib.suppress(Exception):
        await combobox.click()
    await combobox.fill("")
    typer = getattr(combobox, "press_sequentially", None) or combobox.type
    await typer(query, delay=key_delay_ms)


async def _location_listbox(page: Any, combobox: Any) -> Any | None:
    for attr in ("aria-controls", "aria-owns"):
        for element_id in split_idrefs(await combobox.get_attribute(attr)):
            listbox = await resolve_element_by_id(page, element_id)
            if listbox is not None:
                return listbox
    for candidate in await page.query_selector_all('[role="listbox"]'):
        if await candidate.is_visible():
            return candidate
    return None


async def _location_options(page: Any, combobox: Any) -> list[tuple[str, Any]]:
    listbox = await _location_listbox(page, combobox)
    if listbox is None:
        return []
    options: list[tuple[str, Any]] = []
    for handle in await listbox.query_selector_all('[role="option"]'):
        if (await handle.get_attribute("aria-disabled") or "").lower() == "true":
            continue
        label = " ".join((await handle.inner_text() or "").split())
        if label:
            options.append((label, handle))
    return options


async def _poll_location_options(page: Any, combobox: Any, interval_s: float, attempts: int,
                                 sleep: Callable[[float], Awaitable[Any]]) -> list[tuple[str, Any]]:
    options = await _location_options(page, combobox)
    for _ in range(attempts):
        if options:
            break
        await sleep(interval_s)
        options = await _location_options(page, combobox)
    return options


async def fill_greenhouse_location(
    page: Any,
    combobox: Any,
    answer: str,
    *,
    key_delay_ms: int = 25,
    poll_interval_ms: int = 250,
    poll_attempts: int = 12,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> LocationFillResult:
    """Type into a delayed Greenhouse location autocomplete, pick a real option, verify readback.

    Keys are typed one by one (``key_delay_ms``) so the debounced geocoder fires, then the
    listbox named by ``aria-controls`` is polled at most ``poll_attempts`` times. If the full
    answer yields nothing, the city prefix is tried once. No option is ever synthesized: no
    options, an ambiguous list, or a readback that differs from the chosen option all return
    ``status="review"`` with the half-typed query cleared.
    """
    if poll_attempts < 1 or poll_interval_ms < 0 or key_delay_ms < 0:
        raise ValueError("poll_attempts must be >= 1 and delays must be >= 0")
    answer = " ".join(str(answer or "").split())
    if not answer:
        return LocationFillResult("review", "location_no_answer")
    city = answer.split(",")[0].strip()
    queries = [answer] + ([city] if city and city != answer else [])
    options: list[tuple[str, Any]] = []
    query = answer
    for query in queries:
        await _type_location_query(combobox, query, key_delay_ms)
        options = await _poll_location_options(page, combobox, poll_interval_ms / 1000, poll_attempts, sleep)
        if options:
            break
    labels = [label for label, _ in options]
    choice = choose_location_option(answer, labels)
    if choice is None:
        await combobox.fill("")
        reason = "location_no_options" if not labels else "location_no_confident_match"
        return LocationFillResult("review", reason, query=query, options=labels)
    await options[labels.index(choice)][1].click()
    readback = " ".join(str(await combobox.evaluate(_LOCATION_READBACK_JS) or "").split())
    if _location_tokens(readback) != _location_tokens(choice):
        return LocationFillResult("review", "location_readback_mismatch", query=query, selected=choice,
                                  readback=readback, options=labels)
    return LocationFillResult("filled", query=query, selected=choice, readback=readback, options=labels)


# Shared with the Lever and Ashby extractors so every platform classifies questions the same way.
demographic_key = _demographic_key
looks_like = _looks_like
is_sensitive_field = _is_sensitive_field
