"""Q&A answer bank: fuzzy-match recurring application questions to stored answers.

Recurring application questions ("Are you authorized to work in the US?",
"Years of experience with Python?") are stored as pattern -> answer pairs and
reused/refined across applications rather than regenerated from scratch every
time. Matching uses difflib.SequenceMatcher (stdlib only, no extra deps).

v7 extensions:
- Three-tier risk classification (Tier 1 boilerplate, Tier 2 semantic vault, Tier 3 high-stakes)
- Sensitivity levels (low, medium, high, critical)
- Value types (text, boolean, number, date, enum, multiselect, file)
- Disposition tracking (verified_false, unknown, declined, inapplicable)
- Provenance (user, policy, resume, imported, generated)
- Confidence scoring with tier-aware thresholds
- Expiry and version tracking
- Multilingual label support (EN/FR)
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from difflib import SequenceMatcher
from enum import Enum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import QAAnswer

logger = logging.getLogger(__name__)


class ResolutionStatus(str, Enum):
    RESOLVED = "resolved"
    REVIEW = "review"
    MISSING = "missing"


class AnswerSource(str, Enum):
    USER = "user"
    POLICY = "policy"
    RESUME = "resume"
    IMPORTED = "imported"
    GENERATED = "generated"


class SensitivityLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ValueType(str, Enum):
    TEXT = "text"
    BOOLEAN = "boolean"
    NUMBER = "number"
    DATE = "date"
    ENUM = "enum"
    MULTISELECT = "multiselect"
    FILE = "file"


class Disposition(str, Enum):
    VERIFIED_FALSE = "verified_false"
    UNKNOWN = "unknown"
    DECLINED = "declined"
    INAPPLICABLE = "inapplicable"


# Tier 1 — Auto-Resolve Immediately (Never Block Submission):
# Standard application boilerplate that should never halt an application.
TIER1_BOILERPLATE_KEYS = frozenset({
    # Standard application source
    "hear_about_us", "referral_source", "how_heard", "source", "source_channel",
    # Standard truthfulness/submission certifications
    "terms_consent", "disclaimer_and_consent", "terms_agreement", "declaration_consent", "agreement_consent",
    # Voluntary EEO / demographic self-ID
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


# Keys that are always treated as at least high sensitivity
ALWAYS_HIGH_SENSITIVITY = frozenset({
    "work_authorization", "sponsorship", "citizenship", "security_clearance",
    "salary_expectation", "criminal_record", "background_check_consent",
    "credit_check_consent", "rehire_eligibility", "voluntary_self_identification",
})


# Canonical key aliases for fuzzy matching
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


def _canonical_key(key: str) -> str:
    normalized = key.strip().lower().replace(" ", "_")
    return _KEY_ALIASES.get(normalized, normalized)


def _normalize(text: str) -> str:
    return " ".join(text.lower().strip().split())


def _similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, _normalize(a), _normalize(b)).ratio()


@dataclass(frozen=True, slots=True)
class ResolvedAnswer:
    """Result of resolving a question through the tiered answer bank."""
    key: str
    status: ResolutionStatus
    value: Any = None
    source: AnswerSource | None = None
    reason: str = ""
    tier: str = "2"
    sensitivity: str = "low"
    value_type: str = "text"
    disposition: Disposition | None = None
    confidence: float = 1.0
    version: int = 1
    verification_date: datetime | None = None
    expires_at: datetime | None = None
    source_fact_ids: list[str] | None = None
    en_label: str | None = None
    fr_label: str | None = None


class QAAnswerBank:
    """Wraps DB-backed Q&A pattern -> answer storage with fuzzy lookup and tiered resolution."""

    def __init__(
        self,
        db: Session,
        match_threshold: float = 0.6,
        tier1_confidence: float = 0.5,
        tier2_confidence: float = 0.8,
        tier3_confidence: float = 1.0,
    ):
        self.db = db
        self.match_threshold = match_threshold
        self.tier1_confidence = tier1_confidence
        self.tier2_confidence = tier2_confidence
        self.tier3_confidence = tier3_confidence

    def _get_min_confidence(self, tier: str) -> float:
        if tier == "1":
            return self.tier1_confidence
        elif tier == "3":
            return self.tier3_confidence
        return self.tier2_confidence

    def _is_tier1(self, key: str) -> bool:
        return _canonical_key(key) in TIER1_BOILERPLATE_KEYS

    def _get_sensitivity(self, key: str, record_sensitivity: str | None) -> str:
        canonical = _canonical_key(key)
        if canonical in ALWAYS_HIGH_SENSITIVITY:
            return SensitivityLevel.HIGH.value
        return record_sensitivity or SensitivityLevel.LOW.value

    def _parse_source_facts(self, facts_json: str) -> list[str]:
        try:
            return json.loads(facts_json) if facts_json else []
        except json.JSONDecodeError:
            return []

    @staticmethod
    def _word_root(word: str) -> str:
        """Simple root word extraction for matching (e.g., authorized -> authoriz)."""
        # Remove common suffixes - order matters! Longer suffixes first.
        for suffix in ("ization", "isation", "ization", "ations", "itions", "ations", "izing", "ising", "ation", "ation", "ized", "ised", "ment", "ness", "able", "ible", "tion", "sion", "ance", "ence", "ity", "ive", "ous", "ful", "less", "ly", "ed", "ing", "er", "est", "s", "es"):
            if word.endswith(suffix) and len(word) > len(suffix) + 2:
                return word[:-len(suffix)]
        return word

    def _determine_disposition(self, value: Any) -> Disposition | None:
        if value is None:
            return None
        val_str = str(value).strip().lower()
        if val_str in {"declined", "prefer not to answer", "préfère ne pas répondre", "prefer not to say"}:
            return Disposition.DECLINED
        if val_str in {"no", "false", "0", "n", "non"}:
            return Disposition.VERIFIED_FALSE
        return None

    def _is_expired(self, expires_at: datetime | None) -> bool:
        if expires_at is None:
            return False
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return expires_at <= datetime.now(timezone.utc)

    def resolve_question(
        self,
        question_text: str,
        required: bool = True,
        min_length: int = 0,
        max_length: int | None = None,
        value_type: str | None = None,
        locale: str | None = None,
    ) -> ResolvedAnswer:
        """Resolve a question through the tiered answer bank.

        Returns a ResolvedAnswer with status indicating whether the answer
        can be used directly (RESOLVED), needs human review (REVIEW), or
        is missing (MISSING).
        """
        # Determine tier for the question (inferred from question text)
        question_canonical = _canonical_key(question_text)
        inferred_tier = "3" if any(kw in question_canonical for kw in ("security_clearance", "clearance_level", "license", "certification", "criminal", "background_check", "credit_check")) else ("1" if self._is_tier1(question_canonical) else "2")

        candidates = self.db.execute(select(QAAnswer)).scalars().all()
        if not candidates:
            return ResolvedAnswer(
                key=question_canonical,
                status=ResolutionStatus.MISSING if required else ResolutionStatus.REVIEW,
                reason="no answers in vault",
                tier=inferred_tier,
            )

        # First try fuzzy matching
        best: QAAnswer | None = None
        best_score = 0.0
        for candidate in candidates:
            score = _similarity(question_text, candidate.question_pattern)
            if score > best_score:
                best_score = score
                best = candidate

        # If fuzzy match fails, try canonical key matching
        if best is None or best_score < self.match_threshold:
            for candidate in candidates:
                candidate_canonical = _canonical_key(candidate.question_pattern)
                if candidate_canonical == question_canonical:
                    best = candidate
                    best_score = 1.0  # Perfect canonical match
                    break

        # If still no match, try alias-based substring matching
        if best is None or best_score < self.match_threshold:
            for candidate in candidates:
                candidate_canonical = _canonical_key(candidate.question_pattern)
                # Check if any canonical alias value appears in both
                for canonical in set(_KEY_ALIASES.values()):
                    if canonical in question_canonical and canonical in candidate_canonical:
                        best = candidate
                        best_score = 0.95
                        break
                if best is not None:
                    break

        # If still no match, try keyword-based matching for key concepts
        if best is None or best_score < self.match_threshold:
            question_keywords = set(_normalize(question_text).split())
            for candidate in candidates:
                candidate_keywords = set(_normalize(candidate.question_pattern).split())
                # Check for significant keyword overlap (at least 2 meaningful keywords)
                meaningful_question = {w for w in question_keywords if len(w) > 3}
                meaningful_candidate = {w for w in candidate_keywords if len(w) > 3}
                overlap = meaningful_question & meaningful_candidate
                if len(overlap) >= 2:
                    best = candidate
                    best_score = 0.85
                    break

        # If still no match, try root-word matching (e.g., authorized/authorization)
        if best is None or best_score < self.match_threshold:
            question_roots = {self._word_root(w) for w in _normalize(question_text).split() if len(w) > 3}
            for candidate in candidates:
                candidate_roots = {self._word_root(w) for w in _normalize(candidate.question_pattern).split() if len(w) > 3}
                overlap = question_roots & candidate_roots
                if len(overlap) >= 2:
                    best = candidate
                    best_score = 0.8
                    break

        if best is None or best_score < self.match_threshold:
            return ResolvedAnswer(
                key=question_canonical,
                status=ResolutionStatus.MISSING if required else ResolutionStatus.REVIEW,
                reason=f"no match above threshold ({best_score:.2f} < {self.match_threshold})",
                tier=inferred_tier,
            )

        # Update usage count
        best.usage_count += 1
        self.db.add(best)
        self.db.commit()
        self.db.refresh(best)

        canonical_key = _canonical_key(best.question_pattern)
        tier = best.tier or ("1" if self._is_tier1(canonical_key) else "2")
        sensitivity = self._get_sensitivity(canonical_key, best.sensitivity)
        min_confidence = self._get_min_confidence(tier)
        source = AnswerSource(best.source) if best.source else AnswerSource.USER
        disposition = Disposition(best.disposition) if best.disposition else self._determine_disposition(best.answer_text)
        source_facts = self._parse_source_facts(best.source_fact_ids)

        # Expiry check
        if self._is_expired(best.expires_at):
            return ResolvedAnswer(
                key=canonical_key,
                status=ResolutionStatus.REVIEW,
                source=source,
                reason=f"answer expired on {best.expires_at}; re-verification required",
                tier=tier,
                sensitivity=sensitivity,
                value_type=best.value_type,
                disposition=disposition,
                confidence=best.confidence,
                version=best.version,
                verification_date=best.verification_date,
                expires_at=best.expires_at,
                source_fact_ids=source_facts,
                en_label=best.en_label or None,
                fr_label=best.fr_label or None,
            )

        # Empty value check
        if best.answer_text is None or (isinstance(best.answer_text, str) and not best.answer_text.strip()):
            return ResolvedAnswer(
                key=canonical_key,
                status=ResolutionStatus.MISSING if required else ResolutionStatus.REVIEW,
                source=source,
                reason="required answer is empty" if required else "stored answer is empty",
                tier=tier,
                sensitivity=sensitivity,
                value_type=best.value_type,
                disposition=disposition,
                confidence=best.confidence,
                version=best.version,
                verification_date=best.verification_date,
                expires_at=best.expires_at,
                source_fact_ids=source_facts,
                en_label=best.en_label or None,
                fr_label=best.fr_label or None,
            )

        # Tier 1 boilerplate: auto-resolve for trusted sources, review for IMPORTED
        if tier == "1":
            if source == AnswerSource.IMPORTED:
                return ResolvedAnswer(
                    key=canonical_key,
                    status=ResolutionStatus.REVIEW,
                    source=source,
                    reason="Tier 1 boilerplate key with IMPORTED source requires verification",
                    tier=tier,
                    sensitivity=sensitivity,
                    value_type=best.value_type,
                    disposition=disposition,
                    confidence=best.confidence,
                    version=best.version,
                    verification_date=best.verification_date,
                    expires_at=best.expires_at,
                    source_fact_ids=source_facts,
                    en_label=best.en_label or None,
                    fr_label=best.fr_label or None,
                )
            # Tier 1: accept lower confidence, allow GENERATED for required fields
            if best.confidence < min_confidence:
                return ResolvedAnswer(
                    key=canonical_key,
                    status=ResolutionStatus.REVIEW,
                    source=source,
                    reason=f"confidence {best.confidence:.2f} is below {min_confidence:.2f}",
                    tier=tier,
                    sensitivity=sensitivity,
                    value_type=best.value_type,
                    disposition=disposition,
                    confidence=best.confidence,
                    version=best.version,
                    verification_date=best.verification_date,
                    expires_at=best.expires_at,
                    source_fact_ids=source_facts,
                    en_label=best.en_label or None,
                    fr_label=best.fr_label or None,
                )
        else:
            # Tier 2/3: sensitive provenance check
            if sensitivity in {SensitivityLevel.HIGH.value, SensitivityLevel.CRITICAL.value} and not self._is_tier1(canonical_key):
                if source not in {AnswerSource.USER, AnswerSource.POLICY}:
                    return ResolvedAnswer(
                        key=canonical_key,
                        status=ResolutionStatus.REVIEW,
                        source=source,
                        reason="sensitive answer requires explicit user or policy provenance",
                        tier=tier,
                        sensitivity=sensitivity,
                        value_type=best.value_type,
                        disposition=disposition,
                        confidence=best.confidence,
                        version=best.version,
                        verification_date=best.verification_date,
                        expires_at=best.expires_at,
                        source_fact_ids=source_facts,
                        en_label=best.en_label or None,
                        fr_label=best.fr_label or None,
                    )

            # Confidence check
            if best.confidence < min_confidence:
                return ResolvedAnswer(
                    key=canonical_key,
                    status=ResolutionStatus.REVIEW,
                    source=source,
                    reason=f"confidence {best.confidence:.2f} is below {min_confidence:.2f}",
                    tier=tier,
                    sensitivity=sensitivity,
                    value_type=best.value_type,
                    disposition=disposition,
                    confidence=best.confidence,
                    version=best.version,
                    verification_date=best.verification_date,
                    expires_at=best.expires_at,
                    source_fact_ids=source_facts,
                    en_label=best.en_label or None,
                    fr_label=best.fr_label or None,
                )

            # Generated facts cannot satisfy required fields for Tier 2/3
            if source == AnswerSource.GENERATED and required:
                return ResolvedAnswer(
                    key=canonical_key,
                    status=ResolutionStatus.REVIEW,
                    source=source,
                    reason="required fields cannot rely on generated facts",
                    tier=tier,
                    sensitivity=sensitivity,
                    value_type=best.value_type,
                    disposition=disposition,
                    confidence=best.confidence,
                    version=best.version,
                    verification_date=best.verification_date,
                    expires_at=best.expires_at,
                    source_fact_ids=source_facts,
                    en_label=best.en_label or None,
                    fr_label=best.fr_label or None,
                )

        # Length constraints
        if min_length > 0 and isinstance(best.answer_text, str) and len(best.answer_text.strip()) < min_length:
            return ResolvedAnswer(
                key=canonical_key,
                status=ResolutionStatus.REVIEW,
                source=source,
                reason=f"answer length {len(best.answer_text.strip())} is below minimum requirement {min_length}",
                tier=tier,
                sensitivity=sensitivity,
                value_type=best.value_type,
                disposition=disposition,
                confidence=best.confidence,
                version=best.version,
                verification_date=best.verification_date,
                expires_at=best.expires_at,
                source_fact_ids=source_facts,
                en_label=best.en_label or None,
                fr_label=best.fr_label or None,
            )

        if max_length is not None and isinstance(best.answer_text, str) and len(best.answer_text.strip()) > max_length:
            return ResolvedAnswer(
                key=canonical_key,
                status=ResolutionStatus.REVIEW,
                source=source,
                reason=f"answer length {len(best.answer_text.strip())} exceeds maximum limit {max_length}",
                tier=tier,
                sensitivity=sensitivity,
                value_type=best.value_type,
                disposition=disposition,
                confidence=best.confidence,
                version=best.version,
                verification_date=best.verification_date,
                expires_at=best.expires_at,
                source_fact_ids=source_facts,
                en_label=best.en_label or None,
                fr_label=best.fr_label or None,
            )

        # Success - return resolved answer
        return ResolvedAnswer(
            key=canonical_key,
            status=ResolutionStatus.RESOLVED,
            value=best.answer_text,
            source=source,
            reason="answer accepted",
            tier=tier,
            sensitivity=sensitivity,
            value_type=best.value_type,
            disposition=disposition,
            confidence=best.confidence,
            version=best.version,
            verification_date=best.verification_date,
            expires_at=best.expires_at,
            source_fact_ids=source_facts,
            en_label=best.en_label or None,
            fr_label=best.fr_label or None,
        )

    def match_question(self, question_text: str) -> QAAnswer | None:
        """Return the best-matching stored QAAnswer for `question_text`, or None.

        Kept for backward compatibility with existing callers.
        """
        candidates = self.db.execute(select(QAAnswer)).scalars().all()
        if not candidates:
            return None

        best: QAAnswer | None = None
        best_score = 0.0
        for candidate in candidates:
            score = _similarity(question_text, candidate.question_pattern)
            if score > best_score:
                best_score = score
                best = candidate

        if best is not None and best_score >= self.match_threshold:
            best.usage_count += 1
            self.db.add(best)
            self.db.commit()
            self.db.refresh(best)
            return best
        return None

    def save_answer(
        self,
        pattern: str,
        answer: str,
        tone_variant: str = "neutral",
        tier: str = "2",
        sensitivity: str = "low",
        value_type: str = "text",
        source: str = "user",
        confidence: float = 1.0,
        source_fact_ids: list[str] | None = None,
        verification_date: datetime | None = None,
        expires_at: datetime | None = None,
        version: int = 1,
        en_label: str = "",
        fr_label: str = "",
        disposition: str = "",
    ) -> QAAnswer:
        """Store a new pattern -> answer, or update an existing near-identical pattern."""
        existing = self.match_question(pattern)
        if existing is not None and _similarity(pattern, existing.question_pattern) >= 0.9:
            existing.answer_text = answer
            existing.tone_variant = tone_variant
            existing.tier = tier
            existing.sensitivity = sensitivity
            existing.value_type = value_type
            existing.source = source
            existing.confidence = confidence
            existing.source_fact_ids = json.dumps(source_fact_ids or [])
            existing.verification_date = verification_date
            existing.expires_at = expires_at
            existing.version = version
            existing.en_label = en_label
            existing.fr_label = fr_label
            existing.disposition = disposition
            self.db.add(existing)
            self.db.commit()
            self.db.refresh(existing)
            return existing

        qa = QAAnswer(
            question_pattern=pattern,
            answer_text=answer,
            tone_variant=tone_variant,
            tier=tier,
            sensitivity=sensitivity,
            value_type=value_type,
            source=source,
            confidence=confidence,
            source_fact_ids=json.dumps(source_fact_ids or []),
            verification_date=verification_date,
            expires_at=expires_at,
            version=version,
            en_label=en_label,
            fr_label=fr_label,
            disposition=disposition,
        )
        self.db.add(qa)
        self.db.commit()
        self.db.refresh(qa)
        return qa