from __future__ import annotations

import json
import logging
import math
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.answer_vault import (
    SENSITIVITY_CRITICAL,
    SENSITIVITY_HIGH,
    SENSITIVITY_LOW,
    SENSITIVITY_MEDIUM,
    AnswerRecord,
    AnswerSource,
    AnswerVault,
    ValueType,
)
from app.models import AnswerPolicy
from app.profile import verified_profile
from app.profile_vault import profile_records

logger = logging.getLogger(__name__)

_VALID_SENSITIVITY_LEVELS = frozenset({
    SENSITIVITY_LOW,
    SENSITIVITY_MEDIUM,
    SENSITIVITY_HIGH,
    SENSITIVITY_CRITICAL,
})
_VALID_VALUE_TYPES = frozenset(vt.value for vt in ValueType)


def _normalize_sensitivity_level(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    if not cleaned:
        return None
    if cleaned not in _VALID_SENSITIVITY_LEVELS:
        raise ValueError(f"invalid sensitivity_level {value!r}; expected one of {sorted(_VALID_SENSITIVITY_LEVELS)}")
    return cleaned


def _normalize_value_type(value: Any) -> str | None:
    if value is None:
        return None
    raw = value.value if isinstance(value, ValueType) else str(value)
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    if cleaned not in _VALID_VALUE_TYPES:
        raise ValueError(f"invalid value_type {value!r}; expected one of {sorted(_VALID_VALUE_TYPES)}")
    return cleaned


def _normalize_version(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"invalid version {value!r}; expected integer >= 1")
    return value


def _parse_dt(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.strip())
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    raise TypeError(f"expected datetime or ISO-8601 string, got {type(value).__name__}")


def _parse_fact_ids(value: Any) -> list[str] | None:
    if value is None or value == "":
        return None
    if isinstance(value, list):
        items = [str(item).strip() for item in value if str(item).strip()]
        return items or None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        if stripped.startswith("["):
            try:
                loaded = json.loads(stripped)
                if isinstance(loaded, list):
                    items = [str(item).strip() for item in loaded if str(item).strip()]
                    return items or None
            except ValueError:
                pass
        items = [part.strip() for part in stripped.split(",") if part.strip()]
        return items or None
    return None


# Stored policy keys that also populate classifier vault keys when those keys
# were not set more specifically.
_POLICY_KEY_ALIASES: dict[str, tuple[str, ...]] = {
    # Start date & notice period
    "start_date": ("availability_date", "available_start_date", "earliest_start", "earliest_start_date", "notice_period", "when_can_you_start", "start_availability"),
    "availability_date": ("start_date", "available_start_date", "earliest_start", "notice_period", "start_availability"),
    "start_availability": ("start_date", "availability_date", "available_start_date", "earliest_start", "notice_period"),
    "available_start_date": ("start_date", "availability_date", "notice_period"),
    "earliest_start": ("start_date", "availability_date", "notice_period"),
    "notice_period": ("start_date", "availability_date", "available_start_date"),

    # Work authorization & residency
    "work_authorization": ("work_authorization_ca", "authorized_to_work", "work_auth", "canada_work_eligibility", "eligible_to_work"),
    "work_authorization_ca": ("work_authorization", "authorized_to_work", "canada_work_eligibility", "canadian_work_authorization", "eligible_to_work"),
    "canadian_work_authorization": ("work_authorization_ca", "canada_work_eligibility", "work_authorization", "authorized_to_work"),
    "work_authorization_us": ("us_work_authorization",),
    "us_work_authorization": ("work_authorization_us",),
    "authorized_to_work": ("work_authorization", "work_authorization_ca"),
    "canada_work_eligibility": ("work_authorization_ca", "work_authorization"),
    "citizenship_ca": ("citizenship", "citizenship_residency", "country_of_citizenship"),
    "citizenship": ("citizenship_ca", "citizenship_residency"),

    # Sponsorship
    "sponsorship_required": ("sponsorship", "sponsorship_ca", "visa_sponsorship", "require_sponsorship", "sponsorship_future_required"),
    "sponsorship": ("sponsorship_required", "sponsorship_ca", "visa_sponsorship", "require_sponsorship"),
    "sponsorship_ca": ("sponsorship_required_ca", "sponsorship_required", "sponsorship", "visa_sponsorship"),
    "sponsorship_required_ca": ("sponsorship_ca", "sponsorship_required", "sponsorship", "visa_sponsorship"),
    "sponsorship_us": ("sponsorship_required_us",),
    "sponsorship_required_us": ("sponsorship_us",),
    "visa_sponsorship": ("sponsorship_required", "sponsorship"),

    # Salary & Compensation
    "salary_expectation": ("desired_salary", "expected_salary", "salary_range", "compensation_expectation", "desired_compensation", "base_salary_expectation"),
    "desired_salary": ("salary_expectation", "expected_salary", "salary_range"),
    "expected_salary": ("salary_expectation", "desired_salary", "salary_range"),
    "salary_range": ("salary_expectation", "desired_salary"),

    # Relocation & Commute
    "willing_to_relocate": ("relocation", "open_to_relocation", "relocate"),
    "relocation": ("willing_to_relocate", "open_to_relocation"),
    "commute_ability": ("ottawa_commute", "hybrid_availability"),
    "ottawa_commute": ("commute_ability",),

    # Language proficiency
    "language_french": ("french_proficiency", "bilingual_french", "language_proficiency"),
    "language_proficiency": ("language_french", "french_proficiency", "bilingual"),
    "french_proficiency": ("language_french", "language_proficiency"),

    # Remote workspace
    "remote_workspace": ("home_office", "dedicated_workspace", "remote_setup", "high_speed_internet"),
    "home_office": ("remote_workspace",),

    # Consents & Screenings
    "background_check_consent": ("background_check", "criminal_check_consent", "screening_consent"),
    "criminal_check_consent": ("background_check_consent", "background_check"),
    "interview_recording_consent": ("recording_consent",),
    "recording_consent": ("interview_recording_consent",),
    "terms_consent": ("disclaimer_and_consent", "terms_agreement", "declaration_consent", "agreement_consent"),
    "disclaimer_and_consent": ("terms_consent", "terms_agreement"),
    "agreement_consent": ("terms_consent", "terms_agreement"),

    # Salary acceptance
    "salary_acceptance": ("working_conditions_acceptance",),

    # Location & Residence
    "located_in_canada": ("reside_in_canada", "canadian_citizen", "country_of_residence", "work_authorization_ca"),
    "reside_in_canada": ("located_in_canada", "canadian_citizen", "country_of_residence", "work_authorization_ca"),
    "canadian_citizen": ("located_in_canada", "reside_in_canada", "citizenship_ca"),
    "country_of_residence": ("located_in_canada", "reside_in_canada"),

    # Motivation & Experience
    "why_company_motivation": ("motivation", "why_company"),
    "financial_experience": ("banking_experience_years", "fraud_experience", "collections_experience"),
    "referral_source": ("hear_about_us", "how_heard", "source", "source_channel"),
    "hear_about_us": ("referral_source", "how_heard", "source", "source_channel"),
    "how_heard": ("referral_source", "hear_about_us", "source"),

    # Social links
    "linkedin_url": ("linkedin", "social_linkedin", "linkedin_profile"),
    "linkedin": ("linkedin_url", "social_linkedin"),
    "github_url": ("github", "social_github"),
    "github": ("github_url",),
    "website_url": ("portfolio", "website", "portfolio_url"),
    "portfolio": ("website_url", "portfolio_url"),

    # Demographics
    "gender_identity": ("gender", "gender_select"),
    "gender": ("gender_identity",),
    "race_ethnicity": ("race", "ethnicity", "race_select"),
    "race": ("race_ethnicity",),
    "veteran_status": ("veteran", "military_status"),
    "veteran": ("veteran_status",),
    "disability_status": ("disability",),
    "disability": ("disability_status",),

    # Time zone
    "time_zone": ("timezone",),
    "timezone": ("time_zone",),

    # Employment & MELATO
    "currently_employed_any": ("currently_employed", "employed", "current_employment_status"),
    "currently_employed": ("currently_employed_any",),
    "currently_employed_elsewhere": ("employed_elsewhere", "other_employment"),
    "current_company": ("company", "employer"),
    "current_role": ("current_title", "title", "position"),
    "current_title": ("current_role", "title"),

    # Location & Commute
    "onsite_or_hybrid_local": ("ottawa_commute", "commute_ability", "local_commute"),
    "onsite_or_hybrid_nonlocal": ("relocation", "nonlocal_commute"),
    "work_arrangement_local": ("work_arrangement", "work_model"),
    "work_arrangement_nonlocal": ("remote_only", "work_location_preference"),
    "work_location_preference": ("work_arrangement_nonlocal", "work_arrangement", "remote_only"),
    "postal_code": ("zip_code", "postal", "postalcode"),

    # Languages & Bilingual
    "bilingual_status": ("bilingual", "bilingual_french", "language_proficiency"),
    "native_language": ("first_language", "language_french"),
    "english_proficiency": ("language_english", "english"),

    # Skills & Qualifications
    "excel_skill": ("excel", "ms_excel"),
    "salesforce_skill": ("salesforce", "sfdc"),
    "netsuite_skill": ("netsuite", "oracle_netsuite"),
    "google_ad_manager_skill": ("google_ad_manager", "gam"),
}


def load_vault(db: Session, scope: str | Iterable[str] = "global", *, profile: bool = True) -> AnswerVault:
    """Load answers for ``global`` plus the given scope(s).

    Verified profile facts (contact, current role, work authorization by
    country, employment/education history, bilingual language proficiency)
    come first; stored answers then override them. Scopes are applied from
    least to most specific, so an employer- or job-scoped answer overrides a
    global answer with the same key.

    Policy aliases (e.g. ``availability_date`` → ``start_date``) fill classifier
    keys only when that key is still unset after the primary records load.
    Sensitive consents such as ``background_check_consent`` are never inferred
    from the profile; they must be stored explicitly as user or policy answers.
    """
    scopes = [scope] if isinstance(scope, str) else list(scope)
    ordered = ["global", *[item for item in scopes if item != "global"]]
    rows = list(db.execute(select(AnswerPolicy).where(AnswerPolicy.scope.in_(ordered))).scalars())
    rank = {name: index for index, name in enumerate(ordered)}
    rows.sort(key=lambda row: rank.get(row.scope, 0))
    records: list[AnswerRecord] = []
    if profile:
        records.extend(profile_records(verified_profile(db)))
    aliases: list[AnswerRecord] = []
    for row in rows:
        source_str = (row.source or "user").lower()
        if source_str in {"user", "mobile_interactive_review", "interactive_review", "owner", "manual"}:
            source = AnswerSource.USER
        elif source_str in {"policy", "master_policy"}:
            source = AnswerSource.POLICY
        elif source_str == "resume":
            source = AnswerSource.RESUME
        elif source_str == "generated":
            source = AnswerSource.GENERATED
        else:
            try:
                source = AnswerSource(row.source)
            except ValueError:
                source = AnswerSource.IMPORTED
        parsed_fact_ids = _parse_fact_ids(row.source_fact_ids)
        record = AnswerRecord(
            key=row.key, value=row.value, source=source, confidence=row.confidence, note=row.note,
            # --- v7 fields ---
            version=row.version,
            verification_date=row.verification_date,
            expires_at=row.expires_at,
            sensitivity_level=row.sensitivity_level,
            source_fact_ids=parsed_fact_ids,
            en_label=row.en_label,
            fr_label=row.fr_label,
            value_type=row.value_type,
        )
        records.append(record)
        for alias in _POLICY_KEY_ALIASES.get(row.key.strip().lower(), ()):
            aliases.append(AnswerRecord(
                key=alias, value=row.value, source=source, confidence=row.confidence,
                note=row.note or f"fallback from {row.key}",
                # Aliases inherit v7 metadata from the source row.
                version=row.version,
                verification_date=row.verification_date,
                expires_at=row.expires_at,
                sensitivity_level=row.sensitivity_level,
                source_fact_ids=parsed_fact_ids,
                en_label=row.en_label,
                fr_label=row.fr_label,
                value_type=row.value_type,
            ))
    # Primary keys (profile + explicit policy) win; aliases fill gaps only.
    vault = AnswerVault(records)
    for alias in aliases:
        if not vault.has(alias.key):
            vault.put(alias)
    return vault


def upsert_answer(
    db: Session,
    *,
    key: str,
    value: str,
    source: str = "user",
    scope: str = "global",
    confidence: float = 1.0,
    sensitive: bool = False,
    note: str = "",
    # --- v7 fields ---
    version: int | None = None,
    verification_date: Any = None,
    expires_at: Any = None,
    sensitivity_level: str | None = None,
    source_fact_ids: list[str] | None = None,
    en_label: str | None = None,
    fr_label: str | None = None,
    value_type: str | None = None,
) -> AnswerPolicy:
    raw_key = key or ""
    if any(ord(ch) < 32 for ch in raw_key):
        raise ValueError("key must not contain control characters")
    key = raw_key.strip()
    if not key:
        raise ValueError("key must not be empty")
    raw_scope = scope or ""
    if any(ord(ch) < 32 for ch in raw_scope):
        raise ValueError("scope must not contain control characters")
    scope = raw_scope.strip() or "global"
    if not math.isfinite(confidence) or not (0.0 <= confidence <= 1.0):
        raise ValueError("confidence must be between 0 and 1")
    normalized_version = _normalize_version(version)
    normalized_sensitivity = _normalize_sensitivity_level(sensitivity_level)
    normalized_value_type = _normalize_value_type(value_type)
    parsed_verification_dt = _parse_dt(verification_date)
    parsed_expires_at = _parse_dt(expires_at)
    normalized_fact_ids = _parse_fact_ids(source_fact_ids)
    serialized_fact_ids = json.dumps(normalized_fact_ids) if normalized_fact_ids else None

    row = db.execute(
        select(AnswerPolicy).where(AnswerPolicy.key == key, AnswerPolicy.scope == scope)
    ).scalar_one_or_none()
    if row is None:
        row = AnswerPolicy(
            key=key, value=value, source=source, scope=scope,
            confidence=confidence, sensitive=sensitive, note=note,
            version=normalized_version, verification_date=parsed_verification_dt, expires_at=parsed_expires_at,
            sensitivity_level=normalized_sensitivity,
            source_fact_ids=serialized_fact_ids,
            en_label=en_label, fr_label=fr_label, value_type=normalized_value_type,
        )
        db.add(row)
    else:
        row.value = value
        row.source = source
        row.confidence = confidence
        row.sensitive = sensitive
        row.note = note
        if normalized_version is not None:
            row.version = normalized_version
        if parsed_verification_dt is not None:
            row.verification_date = parsed_verification_dt
        if parsed_expires_at is not None:
            row.expires_at = parsed_expires_at
        if normalized_sensitivity is not None:
            row.sensitivity_level = normalized_sensitivity
        if serialized_fact_ids is not None:
            row.source_fact_ids = serialized_fact_ids
        if en_label is not None:
            row.en_label = en_label
        if fr_label is not None:
            row.fr_label = fr_label
        if normalized_value_type is not None:
            row.value_type = normalized_value_type
    db.commit()
    db.refresh(row)
    return row


def seed_answer_vault_from_policy(
    db: Session,
    *,
    force: bool = False,
    include_master_policy: bool = True,
) -> dict[str, int]:
    """Seed the Answer Vault database from user seed JSON and master answer policy.

    Safe, idempotent upsert:
    - 1. Direct user-authorized seed records from HunterXJob_Vault_Seed_POST_api_answers.json
    - 2. Canonical auto-answers from HunterXJob_Master_Answer_Policy_v3.yaml
    """
    from app.answer_policy_compiler import get_seed_records, load_master_policy

    seeded_json = 0
    seeded_policy = 0

    # 1. Seed direct user records from JSON
    seed_records = get_seed_records()
    for entry in seed_records:
        k = entry.get("key")
        val = entry.get("value")
        if not k or val is None:
            continue
        scope = entry.get("scope", "global")
        # Check existing
        existing = db.execute(
            select(AnswerPolicy).where(AnswerPolicy.key == k, AnswerPolicy.scope == scope)
        ).scalar_one_or_none()
        if existing is None or force:
            upsert_answer(
                db,
                key=k,
                value=str(val),
                source=entry.get("source", "user"),
                scope=scope,
                confidence=float(entry.get("confidence", 1.0)),
                sensitive=bool(entry.get("sensitive", False)),
                note=str(entry.get("note", "seeded from answers vault")),
                # --- v7 fields from seed entry ---
                version=entry.get("version"),
                verification_date=entry.get("verification_date"),
                expires_at=entry.get("expires_at"),
                sensitivity_level=entry.get("sensitivity_level"),
                source_fact_ids=entry.get("source_fact_ids"),
                en_label=entry.get("en_label"),
                fr_label=entry.get("fr_label"),
                value_type=entry.get("value_type"),
            )
            seeded_json += 1

    # 2. Seed canonical auto-answers from master policy
    if include_master_policy:
        try:
            policy = load_master_policy()
            for item in policy.items_list:
                if item.mode != "auto" or not item.answer:
                    continue
                existing = db.execute(
                    select(AnswerPolicy).where(AnswerPolicy.key == item.key, AnswerPolicy.scope == "global")
                ).scalar_one_or_none()
                if existing is None or force:
                    upsert_answer(
                        db,
                        key=item.key,
                        value=item.answer,
                        source="policy",
                        scope="global",
                        confidence=1.0,
                        sensitive=item.sensitive,
                        note=item.notes or f"master policy v{policy.schema_version}: {item.category}",
                    )
                    seeded_policy += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not load master policy for seeding: %s", exc)

    return {"json_seeded": seeded_json, "policy_seeded": seeded_policy, "total": seeded_json + seeded_policy}
