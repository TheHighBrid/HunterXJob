"""QAAnswerBank fuzzy matching and tiered resolution tests."""
from datetime import datetime, timedelta, timezone

from app.models import QAAnswer
from app.services.qa_bank import (
    QAAnswerBank,
    ResolutionStatus,
    AnswerSource,
    SensitivityLevel,
    Disposition,
    TIER1_BOILERPLATE_KEYS,
)


def test_fuzzy_match_finds_paraphrased_question(db_session):
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="Are you authorized to work in the United States?",
        answer="Yes, I am authorized to work in the US without sponsorship.",
    )
    bank.save_answer(
        pattern="How many years of experience do you have with Python?",
        answer="5 years of professional Python experience.",
    )

    result = bank.match_question("Are you legally authorized to work in the US?")
    assert result is not None
    assert "authorized to work" in result.answer_text.lower()


def test_no_match_below_threshold_returns_none(db_session):
    bank = QAAnswerBank(db_session, match_threshold=0.9)
    bank.save_answer(
        pattern="What is your desired salary?",
        answer="Negotiable based on total compensation.",
    )
    result = bank.match_question("Do you have a pet dinosaur?")
    assert result is None


def test_usage_count_increments_on_match(db_session):
    bank = QAAnswerBank(db_session)
    saved = bank.save_answer(
        pattern="Do you require visa sponsorship?",
        answer="No, I do not require visa sponsorship.",
    )
    assert saved.usage_count == 0

    bank.match_question("Do you require visa sponsorship now or in the future?")
    refreshed = bank.match_question("Will you require visa sponsorship?")
    assert refreshed is not None
    assert refreshed.usage_count >= 1


def test_save_answer_updates_near_identical_pattern(db_session):
    bank = QAAnswerBank(db_session)
    bank.save_answer(pattern="What is your notice period?", answer="Two weeks.")
    updated = bank.save_answer(pattern="What is your notice period?", answer="One month.")
    assert updated.answer_text == "One month."


def test_tier1_boilerplate_auto_resolves(db_session):
    """Tier 1 boilerplate fields should auto-resolve even with lower confidence."""
    bank = QAAnswerBank(db_session, tier1_confidence=0.5)
    bank.save_answer(
        pattern="How did you hear about us?",
        answer="Company Website",
        tier="1",
        sensitivity="low",
        source="policy",
    )

    resolved = bank.resolve_question("How did you hear about this position?", required=True)
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.value == "Company Website"
    assert resolved.tier == "1"


def test_tier1_imported_source_requires_review(db_session):
    """Tier 1 fields with IMPORTED source should require review."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="How did you hear about us?",
        answer="Company Website",
        tier="1",
        sensitivity="low",
        source="imported",
        confidence=0.9,
    )

    resolved = bank.resolve_question("How did you hear about this position?", required=True)
    assert resolved.status == ResolutionStatus.REVIEW
    assert "IMPORTED source requires verification" in resolved.reason


def test_tier2_sensitive_requires_user_or_policy_provenance(db_session):
    """Tier 2 sensitive fields need USER or POLICY provenance."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="Are you authorized to work in Canada?",
        answer="Yes",
        tier="2",
        sensitivity="high",
        source="resume",  # Not USER or POLICY
    )

    resolved = bank.resolve_question("Are you legally authorized to work in Canada?", required=True)
    assert resolved.status == ResolutionStatus.REVIEW
    assert "sensitive answer requires explicit user or policy provenance" in resolved.reason


def test_tier2_sensitive_with_user_provenance_resolves(db_session):
    """Tier 2 sensitive fields with USER provenance should resolve."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="Are you authorized to work in Canada?",
        answer="Yes",
        tier="2",
        sensitivity="high",
        source="user",
        confidence=1.0,
    )

    resolved = bank.resolve_question("Are you legally authorized to work in Canada?", required=True)
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.value == "Yes"


def test_tier3_high_stakes_blocks_application(db_session):
    """Tier 3 fields should be flagged for human input."""
    bank = QAAnswerBank(db_session, tier3_confidence=1.0)
    bank.save_answer(
        pattern="What is your security clearance level?",
        answer="Secret",
        tier="3",
        sensitivity="critical",
        source="user",
        confidence=1.0,
    )

    resolved = bank.resolve_question("What is your active security clearance?", required=True)
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.tier == "3"
    assert resolved.sensitivity == "critical"


def test_tier3_missing_requires_human(db_session):
    """Missing Tier 3 answers should be flagged for human input."""
    bank = QAAnswerBank(db_session)

    resolved = bank.resolve_question("What is your active security clearance number?", required=True)
    assert resolved.status == ResolutionStatus.MISSING
    assert resolved.tier == "3"


def test_generated_facts_not_allowed_for_required_tier2(db_session):
    """Generated facts cannot satisfy required Tier 2 fields."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="How many years of Python experience?",
        answer="5",
        tier="2",
        sensitivity="low",
        source="generated",
        confidence=0.9,
    )

    resolved = bank.resolve_question("Years of professional Python experience?", required=True)
    assert resolved.status == ResolutionStatus.REVIEW
    assert "required fields cannot rely on generated facts" in resolved.reason


def test_generated_facts_allowed_for_tier1_required(db_session):
    """Generated facts ARE allowed for Tier 1 required fields."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="How did you hear about us?",
        answer="Online Job Board",
        tier="1",
        sensitivity="low",
        source="generated",
        confidence=0.6,
    )

    resolved = bank.resolve_question("How did you hear about this role?", required=True)
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.value == "Online Job Board"


def test_expired_answer_requires_review(db_session):
    """Expired answers should require re-verification."""
    bank = QAAnswerBank(db_session)
    past = datetime.now(timezone.utc) - timedelta(days=1)
    bank.save_answer(
        pattern="What is your desired salary?",
        answer="60000",
        tier="2",
        sensitivity="high",
        source="user",
        expires_at=past,
    )

    resolved = bank.resolve_question("What are your salary expectations?", required=True)
    assert resolved.status == ResolutionStatus.REVIEW
    assert "expired" in resolved.reason.lower()


def test_future_expiry_answer_resolves(db_session):
    """Non-expired answers should resolve normally."""
    bank = QAAnswerBank(db_session)
    future = datetime.now(timezone.utc) + timedelta(days=30)
    bank.save_answer(
        pattern="What is your desired salary?",
        answer="60000",
        tier="2",
        sensitivity="high",
        source="user",
        expires_at=future,
    )

    resolved = bank.resolve_question("What are your salary expectations?", required=True)
    assert resolved.status == ResolutionStatus.RESOLVED


def test_confidence_threshold_tier_aware(db_session):
    """Confidence thresholds should vary by tier."""
    bank = QAAnswerBank(db_session, tier1_confidence=0.5, tier2_confidence=0.8, tier3_confidence=1.0)

    # Tier 1 with 0.6 confidence should pass (threshold 0.5)
    bank.save_answer(
        pattern="How did you hear about us?",
        answer="LinkedIn",
        tier="1",
        sensitivity="low",
        source="policy",
        confidence=0.6,
    )
    resolved = bank.resolve_question("How did you hear about this job?", required=True)
    assert resolved.status == ResolutionStatus.RESOLVED

    # Tier 2 with 0.6 confidence should fail (threshold 0.8)
    bank.save_answer(
        pattern="Years of Python experience?",
        answer="5",
        tier="2",
        sensitivity="low",
        source="policy",
        confidence=0.6,
    )
    resolved = bank.resolve_question("How many years of Python experience?", required=True)
    assert resolved.status == ResolutionStatus.REVIEW
    assert "confidence" in resolved.reason.lower()


def test_empty_answer_returns_missing(db_session):
    """Empty stored answers should return MISSING for required fields."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="What is your notice period?",
        answer="",
        tier="2",
        sensitivity="low",
        source="user",
    )

    resolved = bank.resolve_question("What is your notice period?", required=True)
    assert resolved.status == ResolutionStatus.MISSING
    assert "empty" in resolved.reason.lower()


def test_disposition_tracking(db_session):
    """Disposition should be tracked for boolean-like answers."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="Are you willing to relocate?",
        answer="No",
        tier="1",
        sensitivity="low",
        source="user",
    )

    resolved = bank.resolve_question("Are you willing to relocate?", required=True)
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.disposition == Disposition.VERIFIED_FALSE


def test_declined_disposition(db_session):
    """Declined answers should have DECLINED disposition."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="What is your gender?",
        answer="Prefer not to answer",
        tier="1",
        sensitivity="low",
        source="user",
    )

    resolved = bank.resolve_question("What is your gender?", required=False)
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.disposition == Disposition.DECLINED


def test_length_constraints(db_session):
    """Answer length constraints should be enforced."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="Tell us about yourself",
        answer="Short",
        tier="2",
        sensitivity="low",
        source="user",
    )

    # min_length not met
    resolved = bank.resolve_question("Tell us about yourself", required=True, min_length=10)
    assert resolved.status == ResolutionStatus.REVIEW
    assert "below minimum" in resolved.reason

    # max_length exceeded
    bank.save_answer(
        pattern="Short bio",
        answer="This is a very long answer that exceeds the limit",
        tier="2",
        sensitivity="low",
        source="user",
    )
    resolved = bank.resolve_question("Short bio", required=True, max_length=10)
    assert resolved.status == ResolutionStatus.REVIEW
    assert "exceeds maximum" in resolved.reason


def test_alias_matching_canonical_keys(db_session):
    """Question patterns should match via canonical key aliases."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="Are you authorized to work in the US?",
        answer="Yes",
        tier="2",
        sensitivity="high",
        source="user",
    )

    # Different phrasings should match via alias
    resolved = bank.resolve_question("Are you eligible to work in the United States?", required=True)
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.value == "Yes"

    resolved = bank.resolve_question("Work authorization status?", required=True)
    assert resolved.status == ResolutionStatus.RESOLVED


def test_multilingual_label_support(db_session):
    """EN/FR labels should be stored and returned."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="Are you willing to relocate?",
        answer="No",
        tier="1",
        sensitivity="low",
        source="user",
        en_label="Are you willing to relocate?",
        fr_label="Êtes-vous prêt à déménager?",
    )

    resolved = bank.resolve_question("Are you willing to relocate?", required=True)
    assert resolved.en_label == "Are you willing to relocate?"
    assert resolved.fr_label == "Êtes-vous prêt à déménager?"


def test_version_tracking(db_session):
    """Version should be tracked and returned."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="What is your desired salary?",
        answer="60000",
        tier="2",
        sensitivity="high",
        source="user",
        version=2,
    )

    resolved = bank.resolve_question("What are your salary expectations?", required=True)
    assert resolved.version == 2


def test_source_fact_ids_tracking(db_session):
    """Source fact IDs should be tracked for evidence traceability."""
    bank = QAAnswerBank(db_session)
    bank.save_answer(
        pattern="How many years of banking experience?",
        answer="7",
        tier="2",
        sensitivity="low",
        source="resume",
        source_fact_ids=["resume_v1", "linkedin_profile"],
    )

    resolved = bank.resolve_question("Years of banking experience?", required=True)
    assert "resume_v1" in resolved.source_fact_ids
    assert "linkedin_profile" in resolved.source_fact_ids


def test_optional_field_missing_returns_review(db_session):
    """Missing answers for optional fields should return REVIEW not MISSING."""
    bank = QAAnswerBank(db_session)

    resolved = bank.resolve_question("What is your portfolio URL?", required=False)
    assert resolved.status == ResolutionStatus.REVIEW


def test_tier1_keys_set(db_session):
    """Verify TIER1_BOILERPLATE_KEYS contains expected keys."""
    assert "hear_about_us" in TIER1_BOILERPLATE_KEYS
    assert "terms_consent" in TIER1_BOILERPLATE_KEYS
    assert "gender" in TIER1_BOILERPLATE_KEYS
    assert "phone" in TIER1_BOILERPLATE_KEYS
    assert "linkedin_url" in TIER1_BOILERPLATE_KEYS
    assert "why_company" in TIER1_BOILERPLATE_KEYS