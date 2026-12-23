"""Semantic field intent mapping and Answer Policy Vault classification.

Classifies every form field into one of four execution classes:

* ``auto-resolvable`` — low-risk, verified profile/boilerplate fact.
* ``policy-resolvable`` — backed by an explicit Master Answer Policy item or
  trusted USER/POLICY Vault record.
* ``review-required`` — missing, conflicting, expired, low-confidence,
  untrusted-provenance, or semantically unknown field.
* ``prohibited-automation`` — CAPTCHA / anti-bot / MFA / login / identity
  verification / employer assessment boundaries.  The system must pause for a
  declared human action and must never automate or bypass these controls.

The module is pure and side-effect free so adapters can call it before every
form fill and submission boundary.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from app.answer_vault import (
    TIER1_BOILERPLATE_KEYS,
    AnswerRecord,
    AnswerSource,
    _canonical_key,
)
from app.question_catalog import normalize_text


class AnswerPolicyClass(str, Enum):
    AUTO_RESOLVABLE = "auto-resolvable"
    POLICY_RESOLVABLE = "policy-resolvable"
    REVIEW_REQUIRED = "review-required"
    PROHIBITED_AUTOMATION = "prohibited-automation"


class FieldIntent(str, Enum):
    IDENTITY = "identity"
    CONTACT = "contact"
    ADDRESS = "address"
    LINKS = "links"
    DOCUMENTS = "documents"
    WORK_AUTHORIZATION = "work_authorization"
    COMPENSATION = "compensation"
    AVAILABILITY = "availability"
    LOCATION_PREFERENCES = "location_preferences"
    LANGUAGES = "languages"
    SKILLS = "skills"
    EDUCATION = "education"
    EMPLOYMENT = "employment"
    DEMOGRAPHICS = "demographics"
    LEGAL_ATTESTATION = "legal_attestation"
    BACKGROUND_CHECK = "background_check"
    OPEN_QUESTION = "open_question"
    AUTH_CHALLENGE = "auth_challenge"
    HUMAN_VERIFICATION = "human_verification"
    EMPLOYER_ASSESSMENT = "employer_assessment"
    UNKNOWN = "unknown"


# Reason codes are stable, operator-visible identifiers for Agent 4 UI state.
REASON_PROHIBITED_CAPTCHA = "PROHIBITED_CAPTCHA_OR_ANTI_BOT"
REASON_PROHIBITED_MFA = "PROHIBITED_MFA_OR_OTP"
REASON_PROHIBITED_LOGIN = "PROHIBITED_LOGIN_OR_ACCOUNT_AUTH"
REASON_PROHIBITED_IDENTITY = "PROHIBITED_IDENTITY_VERIFICATION"
REASON_PROHIBITED_ASSESSMENT = "PROHIBITED_EMPLOYER_ASSESSMENT"
REASON_AUTO_RESOLVABLE = "ANSWER_AUTO_RESOLVABLE"
REASON_POLICY_RESOLVABLE = "ANSWER_POLICY_RESOLVABLE"
REASON_POLICY_MODE_REVIEW = "ANSWER_POLICY_MODE_REVIEW_REQUIRED"
REASON_MISSING_REVIEW = "ANSWER_MISSING_REVIEW_REQUIRED"
REASON_EMPTY_REVIEW = "ANSWER_EMPTY_REVIEW_REQUIRED"
REASON_EXPIRED_REVIEW = "ANSWER_EXPIRED_REVIEW_REQUIRED"
REASON_LOW_CONFIDENCE_REVIEW = "ANSWER_LOW_CONFIDENCE_REVIEW_REQUIRED"
REASON_PROVENANCE_REVIEW = "ANSWER_UNTRUSTED_PROVENANCE_REVIEW_REQUIRED"
REASON_GENERATED_REVIEW = "ANSWER_GENERATED_REQUIRED_FIELD_REVIEW"
REASON_UNKNOWN_INTENT_REVIEW = "ANSWER_UNKNOWN_SEMANTIC_INTENT_REVIEW"

_PROHIBITED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        REASON_PROHIBITED_CAPTCHA,
        re.compile(
            r"\b(captcha|recaptcha|hcaptcha|turnstile|verify you are human|i am not a robot|"
            r"human verification|anti[- ]?bot|bot challenge|challenge token)\b",
            re.IGNORECASE,
        ),
    ),
    (
        REASON_PROHIBITED_MFA,
        re.compile(
            r"\b(mfa|2fa|two[- ]?factor|multi[- ]?factor|authenticator|one[- ]?time code|"
            r"verification code|security code|passcode|otp)\b",
            re.IGNORECASE,
        ),
    ),
    (
        REASON_PROHIBITED_IDENTITY,
        re.compile(
            r"\b(identity verification|verify your identity|id verification|selfie verification|"
            r"liveness check|document verification|proof of identity)\b",
            re.IGNORECASE,
        ),
    ),
    (
        REASON_PROHIBITED_LOGIN,
        re.compile(
            r"\b(password|sign[- ]?in|log[- ]?in|login|sso|single sign[- ]?on|"
            r"account credentials|create (?:an )?account|register account)\b",
            re.IGNORECASE,
        ),
    ),
    (
        REASON_PROHIBITED_ASSESSMENT,
        re.compile(
            r"\b(assessment|hirevue|codility|hackerrank|leetcode|coding challenge|"
            r"technical test|personality test|skills test|proctored exam)\b",
            re.IGNORECASE,
        ),
    ),
)

_KEY_INTENTS: dict[str, FieldIntent] = {
    "full_name": FieldIntent.IDENTITY,
    "first_name": FieldIntent.IDENTITY,
    "last_name": FieldIntent.IDENTITY,
    "preferred_name": FieldIntent.IDENTITY,
    "email": FieldIntent.CONTACT,
    "phone": FieldIntent.CONTACT,
    "phone_country": FieldIntent.CONTACT,
    "location": FieldIntent.ADDRESS,
    "city": FieldIntent.ADDRESS,
    "province": FieldIntent.ADDRESS,
    "postal_code": FieldIntent.ADDRESS,
    "address": FieldIntent.ADDRESS,
    "linkedin_url": FieldIntent.LINKS,
    "github_url": FieldIntent.LINKS,
    "website_url": FieldIntent.LINKS,
    "resume": FieldIntent.DOCUMENTS,
    "cover_letter": FieldIntent.DOCUMENTS,
    "work_authorization": FieldIntent.WORK_AUTHORIZATION,
    "sponsorship": FieldIntent.WORK_AUTHORIZATION,
    "citizenship": FieldIntent.WORK_AUTHORIZATION,
    "security_clearance": FieldIntent.WORK_AUTHORIZATION,
    "salary_expectation": FieldIntent.COMPENSATION,
    "hourly_rate_expectation": FieldIntent.COMPENSATION,
    "start_date": FieldIntent.AVAILABILITY,
    "notice_period": FieldIntent.AVAILABILITY,
    "willing_to_relocate": FieldIntent.LOCATION_PREFERENCES,
    "commute_ability": FieldIntent.LOCATION_PREFERENCES,
    "remote_workspace": FieldIntent.LOCATION_PREFERENCES,
    "language_french": FieldIntent.LANGUAGES,
    "language_proficiency": FieldIntent.LANGUAGES,
    "skills": FieldIntent.SKILLS,
    "education": FieldIntent.EDUCATION,
    "employment_history": FieldIntent.EMPLOYMENT,
    "current_company": FieldIntent.EMPLOYMENT,
    "criminal_record": FieldIntent.BACKGROUND_CHECK,
    "background_check_consent": FieldIntent.BACKGROUND_CHECK,
    "credit_check_consent": FieldIntent.BACKGROUND_CHECK,
    "drug_screening_consent": FieldIntent.BACKGROUND_CHECK,
    "terms_consent": FieldIntent.LEGAL_ATTESTATION,
    "privacy_consent": FieldIntent.LEGAL_ATTESTATION,
    "voluntary_self_identification": FieldIntent.DEMOGRAPHICS,
    "gender": FieldIntent.DEMOGRAPHICS,
    "pronouns": FieldIntent.DEMOGRAPHICS,
    "race_ethnicity": FieldIntent.DEMOGRAPHICS,
    "veteran_status": FieldIntent.DEMOGRAPHICS,
    "disability": FieldIntent.DEMOGRAPHICS,
}

_LABEL_INTENT_PATTERNS: tuple[tuple[FieldIntent, re.Pattern[str]], ...] = (
    (FieldIntent.LEGAL_ATTESTATION, re.compile(
        r"\b(i agree|terms|privacy|consent|certify|acknowledge|accurate|true and complete|"
        r"disclaimer|declaration|signature)\b",
        re.IGNORECASE,
    )),
    (FieldIntent.BACKGROUND_CHECK, re.compile(
        r"\b(criminal|convict|background check|credit check|drug screen|police check|"
        r"non[- ]?compete|export control|employment agreement|rehire|terminated)\b",
        re.IGNORECASE,
    )),
    (FieldIntent.DEMOGRAPHICS, re.compile(
        r"\b(gender|race|ethnicity|disability|veteran|hispanic|sexual orientation|pronoun|"
        r"self[- ]?identif)\b",
        re.IGNORECASE,
    )),
    (FieldIntent.WORK_AUTHORIZATION, re.compile(
        r"\b(work authorization|authorized to work|eligible to work|right to work|sponsorship|"
        r"visa|citizen|permanent resident|work permit|security clearance|residency)\b",
        re.IGNORECASE,
    )),
    (FieldIntent.COMPENSATION, re.compile(
        r"\b(salary|compensation|hourly rate|remuneration|pay expectation|wage)\b",
        re.IGNORECASE,
    )),
    (FieldIntent.AVAILABILITY, re.compile(
        r"\b(start date|notice period|when can you start|availability|available to start|preavis)\b",
        re.IGNORECASE,
    )),
    (FieldIntent.LOCATION_PREFERENCES, re.compile(
        r"\b(relocat|commute|on[- ]?site|hybrid|remote work|work from home|willing to travel)\b",
        re.IGNORECASE,
    )),
    (FieldIntent.DOCUMENTS, re.compile(
        r"\b(resume|cv|cover letter|upload (?:a )?(?:file|document)|attachment)\b",
        re.IGNORECASE,
    )),
    (FieldIntent.OPEN_QUESTION, re.compile(
        r"\b(why (?:do you want|are you interested|this role|our company)|tell us|describe|"
        r"explain|how did you|what interests you|cover letter|additional information)\b",
        re.IGNORECASE,
    )),
    (FieldIntent.CONTACT, re.compile(r"\b(email|e-mail|courriel|phone|telephone|mobile)\b", re.IGNORECASE)),
    (FieldIntent.ADDRESS, re.compile(r"\b(address|postal code|zip code|city|province|state|country)\b", re.IGNORECASE)),
    (FieldIntent.LINKS, re.compile(r"\b(linkedin|github|portfolio|website|url)\b", re.IGNORECASE)),
    (FieldIntent.IDENTITY, re.compile(r"\b(first name|last name|full name|given name|surname)\b", re.IGNORECASE)),
    (FieldIntent.LANGUAGES, re.compile(r"\b(language|french|english|bilingual|fluency)\b", re.IGNORECASE)),
    (FieldIntent.SKILLS, re.compile(r"\b(skill|proficiency|experience with|software)\b", re.IGNORECASE)),
    (FieldIntent.EDUCATION, re.compile(r"\b(degree|education|university|college|diploma|school)\b", re.IGNORECASE)),
    (FieldIntent.EMPLOYMENT, re.compile(r"\b(employer|employment|job title|current company|worked here)\b", re.IGNORECASE)),
)

_AUTO_RESOLVABLE_INTENTS = frozenset({
    FieldIntent.IDENTITY,
    FieldIntent.CONTACT,
    FieldIntent.ADDRESS,
    FieldIntent.LINKS,
    FieldIntent.DOCUMENTS,
    FieldIntent.AVAILABILITY,
    FieldIntent.LOCATION_PREFERENCES,
    FieldIntent.LANGUAGES,
    FieldIntent.SKILLS,
    FieldIntent.EDUCATION,
    FieldIntent.EMPLOYMENT,
})

_SENSITIVE_INTENTS = frozenset({
    FieldIntent.WORK_AUTHORIZATION,
    FieldIntent.COMPENSATION,
    FieldIntent.DEMOGRAPHICS,
    FieldIntent.LEGAL_ATTESTATION,
    FieldIntent.BACKGROUND_CHECK,
})


@dataclass(frozen=True, slots=True)
class FieldDescriptor:
    key: str = ""
    label: str = ""
    name: str = ""
    control_type: str = ""
    required: bool = True
    section: str = ""


@dataclass(frozen=True, slots=True)
class FieldIntentMapping:
    canonical_key: str
    intent: FieldIntent
    prohibited_reason_code: str | None = None
    sensitive: bool = False
    legal: bool = False
    prohibited: bool = False

    @property
    def is_auto_eligible_intent(self) -> bool:
        return self.intent in _AUTO_RESOLVABLE_INTENTS and not self.sensitive and not self.legal


@dataclass(frozen=True, slots=True)
class AnswerClassification:
    canonical_key: str
    intent: FieldIntent
    policy_class: AnswerPolicyClass
    reason_code: str
    prohibited: bool = False
    sensitive: bool = False
    legal: bool = False
    auto_apply_allowed: bool = False
    requires_human_review: bool = False

    @property
    def operator_state(self) -> str:
        return {
            AnswerPolicyClass.AUTO_RESOLVABLE: "answer_auto_resolvable",
            AnswerPolicyClass.POLICY_RESOLVABLE: "answer_policy_resolvable",
            AnswerPolicyClass.REVIEW_REQUIRED: "answer_review_required",
            AnswerPolicyClass.PROHIBITED_AUTOMATION: "prohibited_automation_handoff",
        }[self.policy_class]


def _descriptor_text(descriptor: FieldDescriptor) -> str:
    return " ".join(
        part for part in (
            normalize_text(descriptor.key),
            normalize_text(descriptor.name),
            normalize_text(descriptor.label),
            normalize_text(descriptor.section),
        ) if part
    )


def map_field_intent(descriptor: FieldDescriptor) -> FieldIntentMapping:
    """Map a raw form field to a stable semantic intent.

    Prohibited automation controls are detected first and can never be
    reclassified by a policy or Vault answer.
    """
    text = _descriptor_text(descriptor)
    for reason_code, pattern in _PROHIBITED_PATTERNS:
        if pattern.search(text):
            intent = (
                FieldIntent.AUTH_CHALLENGE
                if reason_code == REASON_PROHIBITED_LOGIN
                else FieldIntent.HUMAN_VERIFICATION
                if reason_code in {REASON_PROHIBITED_CAPTCHA, REASON_PROHIBITED_MFA, REASON_PROHIBITED_IDENTITY}
                else FieldIntent.EMPLOYER_ASSESSMENT
            )
            return FieldIntentMapping(
                canonical_key=_canonical_key(descriptor.key or descriptor.name or descriptor.label or "unknown"),
                intent=intent,
                prohibited_reason_code=reason_code,
                prohibited=True,
                sensitive=True,
            )

    canonical = _canonical_key(descriptor.key or descriptor.name or "") if (descriptor.key or descriptor.name) else ""
    intent = _KEY_INTENTS.get(canonical)
    if intent is None:
        for candidate, pattern in _LABEL_INTENT_PATTERNS:
            if pattern.search(text):
                intent = candidate
                break
    if intent is None:
        intent = FieldIntent.UNKNOWN
    if not canonical:
        canonical = re.sub(r"[^a-z0-9]+", "_", normalize_text(descriptor.label or "unknown")).strip("_") or "unknown"
    sensitive = intent in _SENSITIVE_INTENTS
    legal = intent in {FieldIntent.LEGAL_ATTESTATION, FieldIntent.BACKGROUND_CHECK}
    return FieldIntentMapping(
        canonical_key=canonical,
        intent=intent,
        sensitive=sensitive,
        legal=legal,
    )


def _expired(record: AnswerRecord, now: datetime | None) -> bool:
    if record.expires_at is None:
        return False
    try:
        expires = record.expires_at
        if isinstance(expires, str):
            expires = datetime.fromisoformat(expires)
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            current = current.replace(tzinfo=UTC)
        return expires <= current
    except (TypeError, ValueError):
        return True


def _trusted_record(record: AnswerRecord) -> bool:
    return record.source in {AnswerSource.USER, AnswerSource.POLICY}


def classify_answer_policy(
    descriptor: FieldDescriptor,
    *,
    vault_record: AnswerRecord | None = None,
    policy_answer: Any = None,
    policy_mode: str | None = None,
    now: datetime | None = None,
) -> AnswerClassification:
    """Classify a field for execution using semantic intent, policy, and Vault state."""
    mapping = map_field_intent(descriptor)
    if mapping.prohibited:
        return AnswerClassification(
            canonical_key=mapping.canonical_key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.PROHIBITED_AUTOMATION,
            reason_code=mapping.prohibited_reason_code or REASON_PROHIBITED_CAPTCHA,
            prohibited=True,
            sensitive=True,
            auto_apply_allowed=False,
            requires_human_review=False,
        )

    key = mapping.canonical_key
    if policy_answer is not None and str(policy_answer).strip():
        mode = (policy_mode or "auto").strip().lower()
        if mode in {"review", "confirm", "human"}:
            return AnswerClassification(
                canonical_key=key,
                intent=mapping.intent,
                policy_class=AnswerPolicyClass.REVIEW_REQUIRED,
                reason_code=REASON_POLICY_MODE_REVIEW,
                sensitive=mapping.sensitive,
                legal=mapping.legal,
                requires_human_review=True,
            )
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.POLICY_RESOLVABLE,
            reason_code=REASON_POLICY_RESOLVABLE,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
            auto_apply_allowed=False,
        )

    if vault_record is None:
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.REVIEW_REQUIRED,
            reason_code=REASON_MISSING_REVIEW,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
            requires_human_review=True,
        )

    value = vault_record.value
    if value is None or (isinstance(value, str) and not value.strip()):
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.REVIEW_REQUIRED,
            reason_code=REASON_EMPTY_REVIEW,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
            requires_human_review=True,
        )
    if _expired(vault_record, now):
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.REVIEW_REQUIRED,
            reason_code=REASON_EXPIRED_REVIEW,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
            requires_human_review=True,
        )

    is_boilerplate = key in TIER1_BOILERPLATE_KEYS
    minimum_confidence = 0.5 if is_boilerplate else 1.0 if mapping.sensitive or mapping.legal else 0.8
    if vault_record.confidence < minimum_confidence:
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.REVIEW_REQUIRED,
            reason_code=REASON_LOW_CONFIDENCE_REVIEW,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
            requires_human_review=True,
        )

    if vault_record.source is AnswerSource.GENERATED and descriptor.required and not is_boilerplate:
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.REVIEW_REQUIRED,
            reason_code=REASON_GENERATED_REVIEW,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
            requires_human_review=True,
        )
    if (mapping.sensitive or mapping.legal) and not is_boilerplate and not _trusted_record(vault_record):
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.REVIEW_REQUIRED,
            reason_code=REASON_PROVENANCE_REVIEW,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
            requires_human_review=True,
        )
    if mapping.intent is FieldIntent.UNKNOWN:
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.REVIEW_REQUIRED,
            reason_code=REASON_UNKNOWN_INTENT_REVIEW,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
            requires_human_review=True,
        )
    if mapping.is_auto_eligible_intent and _trusted_record(vault_record):
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.AUTO_RESOLVABLE,
            reason_code=REASON_AUTO_RESOLVABLE,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
            auto_apply_allowed=True,
        )
    if _trusted_record(vault_record):
        return AnswerClassification(
            canonical_key=key,
            intent=mapping.intent,
            policy_class=AnswerPolicyClass.POLICY_RESOLVABLE,
            reason_code=REASON_POLICY_RESOLVABLE,
            sensitive=mapping.sensitive,
            legal=mapping.legal,
        )
    return AnswerClassification(
        canonical_key=key,
        intent=mapping.intent,
        policy_class=AnswerPolicyClass.REVIEW_REQUIRED,
        reason_code=REASON_PROVENANCE_REVIEW,
        sensitive=mapping.sensitive,
        legal=mapping.legal,
        requires_human_review=True,
    )


def assert_automation_allowed(classification: AnswerClassification) -> None:
    """Raise when a classification forbids automation (prohibited boundary)."""
    if classification.policy_class is AnswerPolicyClass.PROHIBITED_AUTOMATION:
        raise PermissionError(classification.reason_code)


__all__ = [
    "AnswerClassification",
    "AnswerPolicyClass",
    "FieldDescriptor",
    "FieldIntent",
    "FieldIntentMapping",
    "assert_automation_allowed",
    "classify_answer_policy",
    "map_field_intent",
]
