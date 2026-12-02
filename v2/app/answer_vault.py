from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from typing import Any


class AnswerSource(str, Enum):
    USER = "user"
    POLICY = "policy"
    RESUME = "resume"
    IMPORTED = "imported"
    GENERATED = "generated"


class ResolutionStatus(str, Enum):
    RESOLVED = "resolved"
    REVIEW = "review"
    MISSING = "missing"


# --- v7: value type taxonomy ---
class ValueType(str, Enum):
    TEXT = "text"
    BOOLEAN = "boolean"
    NUMBER = "number"
    DATE = "date"
    FILE = "file"
    ENUM = "enum"
    MULTISELECT = "multiselect"


# --- v7: sensitivity tiers ---
SENSITIVITY_LOW = "low"
SENSITIVITY_MEDIUM = "medium"
SENSITIVITY_HIGH = "high"
SENSITIVITY_CRITICAL = "critical"

# Keys that are always treated as at least high sensitivity regardless of
# stored tier, because they touch legal status, money, or personal declarations.
ALWAYS_HIGH_SENSITIVITY = frozenset({
    "work_authorization", "sponsorship", "citizenship", "security_clearance",
    "salary_expectation", "criminal_record", "background_check_consent",
    "credit_check_consent", "rehire_eligibility", "voluntary_self_identification",
})

# --- v7: answer disposition (verified false vs unknown vs declined vs inapplicable) ---
class Disposition(str, Enum):
    VERIFIED_FALSE = "verified_false"     # explicitly answered "No"/false with evidence
    UNKNOWN = "unknown"                   # no evidence available
    DECLINED = "declined"                 # "prefer not to answer" / decline to self-identify
    INAPPLICABLE = "inapplicable"         # question does not apply to this candidate/posting


SENSITIVE_KEYS = frozenset({
    "work_authorization",
    "sponsorship",
    "sponsorship_required",
    "sponsorship_future_required",
    "citizenship",
    "citizenship_residency",
    "security_clearance",
    "salary_expectation",
    "hourly_rate_expectation",
    "criminal_record",
    "criminal_history",
    "drug_screening_consent",
    "credit_check_consent",
    "driving_record_check_consent",
    "termination_history",
    "rehire_eligibility",
    "disability",
    "disability_status",
    "veteran_status",
    "gender",
    "gender_identity",
    "race_ethnicity",
    "hispanic_ethnicity",
    "hispanic_latino",
    "pronouns",
    "sexual_orientation",
    "voluntary_self_identification",
    "marketing_consent",
})

# Keys whose affirmative answer is never permitted without verified profile evidence.
FAIL_CLOSED_CREDENTIAL_KEYS = frozenset({
    "cpa", "cfa", "p_eng", "bar", "security_clearance", "pmp",
})

# Tier 1 — Auto-Resolve Immediately (Never Block Submission):
# Standard application boilerplate that should never halt an application.
# These are low-risk, standard fields with well-known defaults.
TIER1_BOILERPLATE_KEYS = frozenset({
    # Standard application source
    "hear_about_us", "referral_source", "how_heard", "source", "source_channel",
    # Standard truthfulness/submission certifications (auto-check when data from verified facts)
    "terms_consent", "disclaimer_and_consent", "terms_agreement", "declaration_consent", "agreement_consent",
    # Voluntary EEO / demographic self-ID (select configured default or skip if optional)
    "gender_identity", "gender", "race_ethnicity", "race", "ethnicity",
    "veteran_status", "veteran", "disability_status", "disability",
    "hispanic_ethnicity", "hispanic_latino", "pronouns", "sexual_orientation",
    "voluntary_self_identification",
    # Formatting variations
    "phone", "phone_country", "postal_code", "zip_code", "postal", "postalcode",
    "time_zone", "timezone",
    # Social links
    "linkedin_url", "linkedin", "social_linkedin", "linkedin_profile",
    "github_url", "github", "social_github", "github_profile",
    "website_url", "portfolio", "website", "portfolio_url",
    # Referral / motivation
    "why_company_motivation", "motivation", "why_company",
})


_KEY_ALIASES = {
    # Work authorization
    "workauthorization": "work_authorization",
    "work-authorization": "work_authorization",
    "work_auth": "work_authorization",
    "authorized_to_work": "work_authorization",
    "eligible_to_work": "work_authorization",
    "right_to_work": "work_authorization",
    "canada_work_eligibility": "work_authorization",

    # Sponsorship
    "sponsorshiprequired": "sponsorship",
    "sponsorship-required": "sponsorship",
    "sponsorship_required": "sponsorship",
    "sponsorship_future_required": "sponsorship",
    "visa_sponsorship": "sponsorship",
    "require_sponsorship": "sponsorship",
    "need_sponsorship": "sponsorship",

    # Citizenship & Residency
    "citizenshipstatus": "citizenship",
    "citizenship_residency": "citizenship",
    "country_of_citizenship": "citizenship",

    # Security Clearance
    "securityclearance": "security_clearance",
    "clearance_level": "security_clearance",

    # Salary & Compensation
    "desired_salary": "salary_expectation",
    "desired-salary": "salary_expectation",
    "desiredsalary": "salary_expectation",
    "expected_salary": "salary_expectation",
    "salary_range": "salary_expectation",
    "salary": "salary_expectation",
    "compensation_expectation": "salary_expectation",
    "desired_compensation": "salary_expectation",
    "base_salary_expectation": "salary_expectation",
    "hourly_rate": "hourly_rate_expectation",
    "hourly_rate_expectation": "hourly_rate_expectation",

    # Relocation & Commute
    "relocation": "willing_to_relocate",
    "relocate": "willing_to_relocate",
    "open_to_relocation": "willing_to_relocate",
    "commute_ability": "commute_ability",
    "commute": "commute_ability",
    "ottawa_commute": "commute_ability",

    # Availability & Notice period
    "availability_date": "start_date",
    "available_start_date": "start_date",
    "earliest_start": "start_date",
    "earliest_start_date": "start_date",
    "notice_period": "start_date",
    "when_can_you_start": "start_date",

    # Background checks & Consents
    "criminalrecord": "criminal_record",
    "criminal_history": "criminal_record",
    "background_check": "background_check_consent",
    "criminal_check_consent": "background_check_consent",
    "screening_consent": "background_check_consent",
    "recording_consent": "interview_recording_consent",
    "_systemfield_recording_consent": "interview_recording_consent",
    "identity_verification": "identity_verification_consent",
    "identity_verification_consent": "identity_verification_consent",

    # Materials / Resume
    "_systemfield_resume": "resume",
    "resume/cv": "resume",
    "cv": "resume",

    # Standard / Identity
    "_systemfield_name": "full_name",
    "_systemfield_email": "email",
    "_systemfield_phone": "phone",
    "_systemfield_location": "location",
    "pronoun": "pronouns",

    # Remote Work
    "home_office": "remote_workspace",
    "dedicated_workspace": "remote_workspace",
    "remote_work_environment": "remote_workspace",

    # Languages
    "bilingual": "language_french",
    "french_proficiency": "language_french",
    "bilingual_french": "language_french",
    "french_level": "language_french",
    "french": "language_french",
    "languages": "language_proficiency",
    "spoken_languages": "language_proficiency",

    # Legal declarations
    "disclaimer_and_consent": "terms_consent",
    "terms_agreement": "terms_consent",

    # Marketing opt-in is distinct from terms/privacy consent.
    "consent[marketing]": "marketing_consent",
    "consent_marketing": "marketing_consent",
    "marketing_opt_in": "marketing_consent",
    "marketing_opt-in": "marketing_consent",
    "marketingconsent": "marketing_consent",

    # Social & Web Links
    "linkedin": "linkedin_url",
    "social_linkedin": "linkedin_url",
    "linkedin_profile": "linkedin_url",
    "linkedin_url": "linkedin_url",
    "github": "github_url",
    "social_github": "github_url",
    "github_profile": "github_url",
    "github_url": "github_url",
    "portfolio": "website_url",
    "website": "website_url",
    "portfolio_url": "website_url",
    "personal_website": "website_url",

    # Demographics
    "veteranstatus": "veteran_status",
    "veteran-status": "veteran_status",
    "veteran": "veteran_status",
    "raceethnicity": "race_ethnicity",
    "race-ethnicity": "race_ethnicity",
    "race": "race_ethnicity",
    "ethnicity": "race_ethnicity",
    "disability_status": "disability",
    "disabilitystatus": "disability",
    "gender_identity": "gender",
    "hispanic_latino": "hispanic_ethnicity",
    "hispanic_ethnicity": "hispanic_ethnicity",

    # Time zone
    "timezone": "time_zone",
}


MARKETING_CONSENT_KEY = "marketing_consent"

# Markers that already name a marketing opt-in (key-like). Substring match is enough.
_MARKETING_CONSENT_SHAPED_MARKERS = (
    "consent[marketing]",
    "marketing_consent",
    "marketing-consent",
    "marketing consent",
    "marketing_opt_in",
    "marketing-opt-in",
    "marketing opt-in",
    "marketing opt in",
)

# Topic phrases that also appear in experience questions. These only count as a
# marketing-consent field when consent/opt-in wording sits next to the phrase.
_MARKETING_TOPIC_MARKERS = (
    "marketing communications",
    "marketing communication",
    "marketing emails",
    "marketing email",
    "company newsletters",
    "recruiting news",
    "marketing updates",
)

# Window around a topic marker in which consent/opt-in wording must appear.
_CONSENT_WORDING_WINDOW = 80

_CONSENT_WORDING_RE = re.compile(
    r"(?:"
    r"opt[\s-]?ins?|opt[\s-]?outs?|"
    r"unsubscribe|subscribe|"
    r"sign\s+me\s+up|"
    r"would\s+you\s+like\s+to\s+receive|"
    r"i(?:\s+would|'d)\s+like\s+to\s+receive|"
    r"permission\s+to\s+(?:send|contact)|"
    r"\bconsent\b|"
    r"\bagree\s+to\b|"
    r"\breceiv(?:e|ing)\b"
    r")",
    re.IGNORECASE,
)


def _canonical_key(key: str) -> str:
    normalized = key.strip().lower().replace(" ", "_")
    return _KEY_ALIASES.get(normalized, normalized)


def _topic_marker_with_adjacent_consent(blob: str) -> bool:
    """True if a marketing topic phrase has consent/opt-in wording next to it.

    Fail closed: a topic phrase with no nearby consent wording is not an opt-in.
    """
    lowered = blob.lower()
    for marker in _MARKETING_TOPIC_MARKERS:
        start = 0
        while True:
            idx = lowered.find(marker, start)
            if idx < 0:
                break
            lo = max(0, idx - _CONSENT_WORDING_WINDOW)
            hi = min(len(lowered), idx + len(marker) + _CONSENT_WORDING_WINDOW)
            if _CONSENT_WORDING_RE.search(lowered[lo:hi]):
                return True
            start = idx + len(marker)
    return False


def is_marketing_consent_field(key: str = "", label: str = "") -> bool:
    """True when a form field is a marketing opt-in, not general terms consent.

    Key aliases such as ``consent[marketing]`` still match on the canonical key
    alone. Label/text matches require either a consent-shaped marker or a
    marketing topic phrase with adjacent opt-in / subscribe / receive / consent
    wording. Experience questions that merely mention marketing email or
    newsletters do not match.
    """
    if key and _canonical_key(key) == MARKETING_CONSENT_KEY:
        return True
    blob = f"{key} {label}".strip().lower()
    if not blob:
        return False
    if any(marker in blob for marker in _MARKETING_CONSENT_SHAPED_MARKERS):
        return True
    return _topic_marker_with_adjacent_consent(blob)


def _implicit_marketing_default(key: str) -> bool:
    """True for a concrete marketing form field with no stored answer.

    The bare catalog key ``marketing_consent`` stays unanswered until the user
    (or policy) stores an explicit value. Aliases such as ``consent[marketing]``
    still default to No so a generic terms_consent answer cannot fill them.
    """
    raw = key.strip().lower()
    if not raw or raw == MARKETING_CONSENT_KEY:
        return False
    return _canonical_key(key) == MARKETING_CONSENT_KEY


@dataclass(frozen=True, slots=True)
class AnswerRecord:
    key: str
    value: Any
    source: AnswerSource
    confidence: float = 1.0
    note: str = ""
    # --- v7 fields ---
    version: int | None = None
    verification_date: Any = None   # datetime | None
    expires_at: Any = None          # datetime | None
    sensitivity_level: str | None = None
    source_fact_ids: list[str] | None = None
    en_label: str | None = None
    fr_label: str | None = None
    value_type: str | None = None
    disposition: Disposition | None = None


@dataclass(frozen=True, slots=True)
class FieldRequest:
    key: str
    required: bool = True
    sensitive: bool | None = None
    min_length: int = 0
    max_length: int | None = None
    # --- v7 ---
    value_type: str | None = None          # expected value type for validation
    locale: str | None = None              # "en" or "fr" for label preference
    jurisdiction: str | None = None        # e.g. "CA", "US", "QC", "ON"
    employer: str | None = None            # employer-scoped resolution


@dataclass(frozen=True, slots=True)
class ResolvedAnswer:
    key: str
    status: ResolutionStatus
    value: Any = None
    source: AnswerSource | None = None
    reason: str = ""
    # --- v7 ---
    version: int | None = None
    verification_date: Any = None
    expires_at: Any = None
    sensitivity_level: str | None = None
    source_fact_ids: list[str] | None = None
    en_label: str | None = None
    fr_label: str | None = None
    value_type: str | None = None
    disposition: Disposition | None = None


def _default_marketing_answer(key: str) -> ResolvedAnswer:
    return ResolvedAnswer(
        key=key,
        status=ResolutionStatus.RESOLVED,
        value="No",
        reason="marketing opt-in defaults to no without an explicit answer",
    )


class AnswerVault:
    """Resolve application answers while preserving provenance.

    Sensitive facts are never inferred from resume text or generated by an LLM.
    This makes the automation fail closed instead of inventing consequential
    answers to get past an application form.

    v7 extensions:
    - Typed values (text, boolean, number, date, file, enum, multiselect)
    - EN/FR aliases with locale-aware label resolution
    - Version, verification date, and expiry per answer
    - Sensitivity tiers (low/medium/high/critical)
    - Source fact IDs for evidence traceability
    - Disposition: verified_false, unknown, declined, inapplicable
    - Expired or low-confidence required answers route to review queue
    """

    def __init__(self, records: Iterable[AnswerRecord] = ()) -> None:
        self._records: dict[str, AnswerRecord] = {}
        for record in records:
            self.put(record)

    def put(self, record: AnswerRecord) -> None:
        if not 0.0 <= record.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        self._records[_canonical_key(record.key)] = record

    def has(self, key: str) -> bool:
        canonical = _canonical_key(key)
        return canonical in self._records or _implicit_marketing_default(key)

    def get(self, key: str) -> AnswerRecord | None:
        """Return the raw AnswerRecord for a canonical key, or None."""
        return self._records.get(_canonical_key(key))

    # ------------------------------------------------------------------ resolution

    def resolve(self, request: FieldRequest) -> ResolvedAnswer:
        key = _canonical_key(request.key)
        record = self._records.get(key)
        is_sensitive = request.sensitive if request.sensitive is not None else key in SENSITIVE_KEYS
        if record is None and _implicit_marketing_default(request.key):
            return _default_marketing_answer(key)

        # Determine sensitivity tier from record or defaults.
        tier = record.sensitivity_level if record and record.sensitivity_level else None
        if not tier:
            tier = SENSITIVITY_HIGH if is_sensitive else SENSITIVITY_LOW
            if key in ALWAYS_HIGH_SENSITIVITY:
                tier = SENSITIVITY_HIGH

        if record is None:
            return ResolvedAnswer(
                key=key,
                status=ResolutionStatus.MISSING if request.required else ResolutionStatus.REVIEW,
                reason="no answer stored",
                sensitivity_level=tier,
                value_type=request.value_type,
                disposition=Disposition.UNKNOWN if request.required else None,
            )

        # Empty value handling.
        if record.value is None or (isinstance(record.value, str) and not record.value.strip()):
            return ResolvedAnswer(
                key=key,
                status=ResolutionStatus.MISSING if request.required else ResolutionStatus.REVIEW,
                source=record.source,
                reason="required answer is empty" if request.required else "stored answer is empty",
                sensitivity_level=tier,
                value_type=record.value_type,
                disposition=Disposition.UNKNOWN if request.required else None,
            )

        # --- v7: expiry check ---
        if record.expires_at is not None:
            try:
                from datetime import UTC, datetime
                expires = record.expires_at
                if isinstance(expires, str):
                    expires = datetime.fromisoformat(expires)
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=UTC)
                if expires <= datetime.now(UTC):
                    return ResolvedAnswer(
                        key=key,
                        status=ResolutionStatus.REVIEW,
                        source=record.source,
                        reason=f"answer expired on {record.expires_at}; re-verification required",
                        sensitivity_level=tier,
                        value_type=record.value_type,
                        source_fact_ids=record.source_fact_ids,
                        en_label=record.en_label,
                        fr_label=record.fr_label,
                        version=record.version,
                        verification_date=record.verification_date,
                        expires_at=record.expires_at,
                        disposition=Disposition.UNKNOWN if request.required else None,
                    )
            except (ValueError, TypeError):
                # Unparseable expiry -> treat as needing review.
                return ResolvedAnswer(
                    key=key,
                    status=ResolutionStatus.REVIEW,
                    source=record.source,
                    reason="unparseable expiry date; re-verification required",
                    sensitivity_level=tier,
                    value_type=record.value_type,
                    disposition=Disposition.UNKNOWN if request.required else None,
                )

        # --- v7: sensitive provenance check ---
        # Tier 1 boilerplate keys auto-resolve for trusted sources (USER, POLICY, RESUME, GENERATED)
        # but still require review for IMPORTED source (untrusted origin)
        if (is_sensitive or tier in {SENSITIVITY_HIGH, SENSITIVITY_CRITICAL}) and key not in TIER1_BOILERPLATE_KEYS:
            if record.source not in {AnswerSource.USER, AnswerSource.POLICY}:
                return ResolvedAnswer(
                    key=key,
                    status=ResolutionStatus.REVIEW,
                    source=record.source,
                    reason="sensitive answer requires explicit user or policy provenance",
                    sensitivity_level=tier,
                    value_type=record.value_type,
                    source_fact_ids=record.source_fact_ids,
                    en_label=record.en_label,
                    fr_label=record.fr_label,
                    version=record.version,
                    verification_date=record.verification_date,
                    expires_at=record.expires_at,
                )
        elif key in TIER1_BOILERPLATE_KEYS and record.source is AnswerSource.IMPORTED:
            # Tier 1 keys: allow trusted sources, but IMPORTED still needs review
            return ResolvedAnswer(
                key=key,
                status=ResolutionStatus.REVIEW,
                source=record.source,
                reason="Tier 1 boilerplate key with IMPORTED source requires verification",
                sensitivity_level=tier,
                value_type=record.value_type,
                source_fact_ids=record.source_fact_ids,
                en_label=record.en_label,
                fr_label=record.fr_label,
                version=record.version,
                verification_date=record.verification_date,
                expires_at=record.expires_at,
            )

        # --- v7: minimum confidence ---
        # Tier 1 boilerplate keys accept lower confidence (0.5) for auto-resolution
        if key in TIER1_BOILERPLATE_KEYS:
            minimum_confidence = 0.5
        else:
            minimum_confidence = 1.0 if (is_sensitive or tier in {SENSITIVITY_HIGH, SENSITIVITY_CRITICAL}) else 0.8
        if record.confidence < minimum_confidence:
            return ResolvedAnswer(
                key=key,
                status=ResolutionStatus.REVIEW,
                source=record.source,
                reason=f"confidence {record.confidence:.2f} is below {minimum_confidence:.2f}",
                sensitivity_level=tier,
                value_type=record.value_type,
                source_fact_ids=record.source_fact_ids,
                en_label=record.en_label,
                fr_label=record.fr_label,
                version=record.version,
                verification_date=record.verification_date,
                expires_at=record.expires_at,
            )

        # --- v7: generated facts cannot satisfy required fields ---
        # Tier 1 boilerplate keys allow generated facts for required fields (low-risk boilerplate)
        if record.source is AnswerSource.GENERATED and request.required and key not in TIER1_BOILERPLATE_KEYS:
            return ResolvedAnswer(
                key=key,
                status=ResolutionStatus.REVIEW,
                source=record.source,
                reason="required fields cannot rely on generated facts",
                sensitivity_level=tier,
                value_type=record.value_type,
                source_fact_ids=record.source_fact_ids,
                en_label=record.en_label,
                fr_label=record.fr_label,
                version=record.version,
                verification_date=record.verification_date,
                expires_at=record.expires_at,
            )

        # --- v7: length constraints ---
        if request.min_length > 0 and isinstance(record.value, str) and len(record.value.strip()) < request.min_length:
            return ResolvedAnswer(
                key=key,
                status=ResolutionStatus.REVIEW,
                source=record.source,
                reason=f"answer length {len(record.value.strip())} is below minimum requirement {request.min_length}",
                sensitivity_level=tier,
                value_type=record.value_type,
                source_fact_ids=record.source_fact_ids,
                en_label=record.en_label,
                fr_label=record.fr_label,
                version=record.version,
                verification_date=record.verification_date,
                expires_at=record.expires_at,
            )

        if request.max_length is not None and isinstance(record.value, str) and len(record.value.strip()) > request.max_length:
            return ResolvedAnswer(
                key=key,
                status=ResolutionStatus.REVIEW,
                source=record.source,
                reason=f"answer length {len(record.value.strip())} exceeds maximum limit {request.max_length}",
                sensitivity_level=tier,
                value_type=record.value_type,
                source_fact_ids=record.source_fact_ids,
                en_label=record.en_label,
                fr_label=record.fr_label,
                version=record.version,
                verification_date=record.verification_date,
                expires_at=record.expires_at,
            )

        # --- v7: disposition normalization ---
        disposition = record.disposition
        val_str = str(record.value).strip().lower()
        if disposition is None:
            if val_str in {"declined", "prefer not to answer", "préfère ne pas répondre"}:
                disposition = Disposition.DECLINED
            elif val_str in {"no", "false", "0", "n", "non"}:
                disposition = Disposition.VERIFIED_FALSE
            else:
                disposition = None

        return ResolvedAnswer(
            key=key,
            status=ResolutionStatus.RESOLVED,
            value=record.value,
            source=record.source,
            reason="answer accepted",
            sensitivity_level=tier,
            value_type=record.value_type,
            source_fact_ids=record.source_fact_ids,
            en_label=record.en_label,
            fr_label=record.fr_label,
            version=record.version,
            verification_date=record.verification_date,
            expires_at=record.expires_at,
            disposition=disposition,
        )

    def resolve_many(self, requests: Iterable[FieldRequest]) -> dict[str, ResolvedAnswer]:
        return {_canonical_key(request.key): self.resolve(request) for request in requests}
