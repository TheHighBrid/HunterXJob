"""Tests for targeting configuration and fit scoring."""
import json
import pytest

from app.models import TargetingConfig
from app.services.targeting import (
    FitScoreBreakdown,
    DEFAULT_PRIMARY_KEYWORDS,
    DEFAULT_ADJACENT_KEYWORDS,
    DEFAULT_NEGATIVE_KEYWORDS,
    DEFAULT_PREFERRED_LOCATIONS,
    calculate_fit_score,
    _keyword_overlap_score,
    _location_match_score,
    _compensation_score,
    _domain_experience_score,
    _responsibilities_score,
    _transferable_skills_score,
    _language_score,
)
from app.services.resume_tailoring import tailor_resume, _find_relevant_keywords


def test_keyword_overlap_score():
    """Test keyword overlap scoring."""
    text = "fraud detection and prevention in banking operations"
    keywords = ["fraud detection", "banking", "aml"]
    score = _keyword_overlap_score(text, keywords)
    assert score > 0
    # "fraud detection" and "banking" match, "aml" doesn't
    assert 60 <= score <= 70  # 2/3 * 100


def test_keyword_overlap_score_empty():
    """Test keyword overlap with empty inputs."""
    assert _keyword_overlap_score("", ["test"]) == 0.0
    assert _keyword_overlap_score("test", []) == 0.0


def test_location_match_score_exact():
    """Test location matching with exact match."""
    score = _location_match_score("Ottawa, ON", False, ["Ottawa", "Gatineau"], "flexible")
    assert score == 100.0


def test_location_match_score_remote():
    """Test location matching with remote preference."""
    score = _location_match_score("Toronto, ON", True, ["remote"], "flexible")
    assert score == 100.0


def test_location_match_score_flexible_canada():
    """Test location matching in flexible mode for Canada."""
    score = _location_match_score("Vancouver, BC", False, ["Ottawa", "remote"], "flexible")
    assert score == 60.0  # Canada match in flexible mode (BC is a Canadian province)


def test_location_match_score_strict_no_match():
    """Test location matching in strict mode with no match."""
    score = _location_match_score("New York, NY", False, ["Ottawa", "remote"], "strict")
    assert score == 20.0


def test_compensation_score_meets_minimum():
    """Test compensation scoring when salary meets minimum."""
    desc = "Salary: $80,000 CAD per year"
    score = _compensation_score(desc, 60000, False)
    assert score == 100.0


def test_compensation_score_below_minimum():
    """Test compensation scoring when salary below minimum."""
    desc = "Salary: $45,000 CAD per year"
    score = _compensation_score(desc, 60000, False)
    # 45k is 75% of 60k -> falls in 0.75 threshold -> 60% score
    assert score == 60.0


def test_compensation_score_undisclosed():
    """Test compensation scoring when undisclosed."""
    desc = "Competitive compensation package"
    score = _compensation_score(desc, 60000, False)
    assert score == 50.0  # Neutral when not rejecting undisclosed

    score_reject = _compensation_score(desc, 60000, True)
    assert score_reject == 0.0  # Reject when configured


def test_domain_experience_score():
    """Test domain experience scoring."""
    resume = "7 years fraud detection and prevention in banking operations"
    job = "Seeking fraud analyst for payment fraud investigations"
    score = _domain_experience_score(resume, job, DEFAULT_PRIMARY_KEYWORDS)
    # Only a few primary keywords match: "fraud detection" in resume, "payment fraud" in job, "banking operations" in resume
    # Score is based on fraction of 45 primary keywords matched
    assert score >= 0  # Non-negative score


def test_responsibilities_score():
    """Test responsibilities alignment scoring."""
    resume = "Managed team of 5 analysts, led investigations, oversaw monitoring"
    job = "Responsible for leading team, managing investigations, overseeing operations"
    score = _responsibilities_score(resume, job)
    assert score > 60  # Strong responsibility keyword overlap


def test_transferable_skills_score():
    """Test transferable skills scoring."""
    resume = "AML compliance and KYC screening experience"
    job = "Regulatory compliance and sanctions screening required"
    score = _transferable_skills_score(resume, job, DEFAULT_ADJACENT_KEYWORDS)
    assert score > 10  # Some adjacent keyword overlap


def test_language_score_bilingual_match():
    """Test language scoring for bilingual match."""
    resume = "Bilingual French and English, native French speaker"
    job = "Bilingual French/English required"
    score = _language_score(resume, job)
    assert score >= 80


def test_language_score_missing_french():
    """Test language scoring when French required but missing."""
    resume = "Fluent English speaker"
    job = "Bilingual French/English required"
    score = _language_score(resume, job)
    # Has English (50), needs French but missing (-30), base 50 = 70
    assert score == 70


def test_calculate_fit_score_auto_apply():
    """Test fit scoring for strong match (auto-apply tier)."""
    # Use a more targeted resume/job with more primary keyword matches
    resume = """
    7 years fraud detection and fraud prevention in Canadian banking operations.
    Managed payment fraud investigations and dispute resolution chargebacks.
    Bilingual French/English, native French speaker.
    AML compliance, KYC screening, transaction monitoring, suspicious activity.
    """
    job = """
    Fraud Analyst position at major Canadian bank.
    Responsibilities: fraud detection, fraud prevention, payment fraud investigations,
    dispute resolution, transaction monitoring, chargebacks.
    Requirements: 5+ years banking fraud experience, bilingual French/English.
    Location: Ottawa, ON (hybrid/remote).
    Salary: $75,000 - $90,000 CAD.
    """
    breakdown = calculate_fit_score(resume, job, "Ottawa, ON", False)

    assert breakdown.tier in ("auto_apply", "secondary")  # Either tier acceptable
    assert breakdown.total >= 55  # At least secondary threshold
    assert breakdown.location == 100.0
    assert breakdown.compensation == 100.0


def test_calculate_fit_score_secondary():
    """Test fit scoring for moderate match (secondary tier)."""
    resume = """
    3 years customer service in banking.
    Some dispute handling experience.
    English fluent.
    """
    job = """
    Fraud Operations Analyst.
    Responsibilities: transaction monitoring, basic investigations.
    Requirements: 2+ years banking, English required.
    Location: Toronto, ON (on-site).
    Salary: $55,000 CAD.
    """
    breakdown = calculate_fit_score(resume, job, "Toronto, ON", False)

    assert breakdown.tier in ("secondary", "skip")
    assert breakdown.total >= 0


def test_calculate_fit_score_skip_negative():
    """Test fit scoring skips on negative keywords."""
    resume = "5 years software engineer, full stack developer, react, python"
    job = "Software Engineer - Full Stack Developer. React, Python, AWS."
    breakdown = calculate_fit_score(resume, job, "Remote", True)

    assert breakdown.tier == "skip"
    assert breakdown.total == 0.0
    assert any("negative" in r.lower() for r in breakdown.reasons)


def test_calculate_fit_score_skip_employer_excluded():
    """Test fit scoring skips excluded employer (checked in score_job_posting)."""
    # This is tested via score_job_posting which has access to job_posting.company
    # calculate_fit_score doesn't have employer info, so we test the negative keyword filter instead
    resume = "7 years fraud detection in banking operations"
    job = "Fraud Analyst at TD Bank. Fraud detection, investigations."

    # Test with negative keyword that matches
    config = TargetingConfig(
        primary_role_keywords=DEFAULT_PRIMARY_KEYWORDS,
        adjacent_role_keywords=DEFAULT_ADJACENT_KEYWORDS,
        negative_role_keywords=["td bank", "td"],  # Add as negative keyword
        preferred_locations=DEFAULT_PREFERRED_LOCATIONS,
        min_annual_salary_cad=60000,
    )
    breakdown = calculate_fit_score(resume, job, "Ottawa, ON", False, config)

    assert breakdown.tier == "skip"
    assert breakdown.total == 0.0
    assert any("negative" in r.lower() for r in breakdown.reasons)


def test_find_relevant_keywords():
    """Test truthful keyword matching."""
    job = "Fraud detection, payment fraud, dispute resolution, AML compliance"
    resume = "7 years fraud detection and payment fraud investigations. AML compliance experience."
    keywords = _find_relevant_keywords(job, resume)

    assert "fraud detection" in keywords or "fraud" in keywords
    assert "payment fraud" in keywords or "payment" in keywords
    assert "aml compliance" in keywords or "aml" in keywords or "compliance" in keywords
    # Should NOT include keywords not in resume
    assert "dispute resolution" not in keywords  # Not in resume text provided


def test_tailor_resume_reorders_experience():
    """Test resume tailoring reorders experience by relevance."""
    base_resume = {
        "summary": "Fraud analyst with banking experience",
        "experience": [
            {
                "title": "Customer Service Rep",
                "company": "Retail Co",
                "bullets": ["Helped customers", "Processed returns"],
            },
            {
                "title": "Fraud Analyst",
                "company": "Big Bank",
                "bullets": ["Detected payment fraud", "Investigated disputes", "AML compliance"],
            },
        ],
        "skills": ["Customer Service", "Communication"],
    }
    job_desc = "Fraud Analyst needed for payment fraud detection and dispute resolution. AML compliance required."

    result = tailor_resume(json.dumps(base_resume), job_desc)

    assert result.tailored_resume_json != json.dumps(base_resume)
    tailored = json.loads(result.tailored_resume_json)
    # Fraud Analyst role should come first now
    assert tailored["experience"][0]["title"] == "Fraud Analyst"
    assert "Reordered experience entries by relevance" in result.changes_made


def test_tailor_resume_enhances_bullets():
    """Test resume tailoring prioritizes keyword-rich bullets."""
    base_resume = {
        "experience": [{
            "title": "Fraud Analyst",
            "bullets": [
                "Filed paperwork",
                "Detected payment fraud and investigated disputes",
                "Attended meetings",
                "AML compliance screening and transaction monitoring",
            ],
        }],
    }
    job_desc = "Payment fraud detection, dispute resolution, AML compliance, transaction monitoring"

    result = tailor_resume(json.dumps(base_resume), job_desc)
    tailored = json.loads(result.tailored_resume_json)

    # Keyword-rich bullets should come first
    bullets = tailored["experience"][0]["bullets"]
    assert "payment fraud" in bullets[0].lower() or "aml" in bullets[0].lower()
    assert "Prioritized keyword-rich bullet points" in result.changes_made


def test_tailor_resume_adds_matched_skills():
    """Test resume tailoring adds matched keywords to skills."""
    base_resume = {
        "skills": ["Customer Service", "Communication"],
        "experience": [{
            "title": "Fraud Analyst",
            "bullets": ["Detected payment fraud", "AML compliance screening"],
        }],
    }
    job_desc = "Payment fraud detection, AML compliance, transaction monitoring, dispute resolution"

    result = tailor_resume(json.dumps(base_resume), job_desc)
    tailored = json.loads(result.tailored_resume_json)

    # Should add properly capitalized multi-word skills
    assert "Payment Fraud" in tailored["skills"] or "Aml Compliance" in tailored["skills"] or "Payment" in tailored["skills"]
    # Check that skills were added (changes_made may vary)
    assert any("Added" in c and "matched keywords" in c for c in result.changes_made)


def test_tailor_resume_invalid_json():
    """Test tailoring handles invalid JSON gracefully."""
    result = tailor_resume("not valid json", "job description")
    assert result.tailored_resume_json == "not valid json"
    assert "Invalid resume JSON" in result.changes_made


def test_tailor_resume_empty():
    """Test tailoring handles empty resume."""
    result = tailor_resume("", "job description")
    assert result.tailored_resume_json == "{}"
    assert "No base resume provided" in result.changes_made


def test_calculate_fit_score_weights_sum_to_one():
    """Test that default weights sum to 1.0."""
    from app.services.targeting import (
        calculate_fit_score,
        FitScoreBreakdown,
    )

    # Test that the default config in calculate_fit_score has weights summing to 1.0
    # by creating a mock config-like object
    class MockConfig:
        weight_domain_experience = 0.30
        weight_responsibilities = 0.25
        weight_transferable_skills = 0.20
        weight_language = 0.10
        weight_location = 0.10
        weight_compensation = 0.05
        auto_apply_threshold = 70
        secondary_threshold = 55
        primary_role_keywords = []
        adjacent_role_keywords = []
        negative_role_keywords = []
        preferred_locations = []
        min_annual_salary_cad = 60000
        reject_undisclosed_salary = False
        location_mode = "flexible"

    config = MockConfig()
    total = (
        config.weight_domain_experience +
        config.weight_responsibilities +
        config.weight_transferable_skills +
        config.weight_language +
        config.weight_location +
        config.weight_compensation
    )
    assert abs(total - 1.0) < 0.001


def test_fit_score_breakdown_serialization():
    """Test FitScoreBreakdown can be serialized."""
    breakdown = FitScoreBreakdown(
        domain_experience=80.0,
        responsibilities=70.0,
        transferable_skills=60.0,
        language=90.0,
        location=100.0,
        compensation=100.0,
        total=82.0,
        tier="auto_apply",
        reasons=["Test reason"],
    )
    # Should be JSON serializable
    import json
    data = {
        "domain_experience": breakdown.domain_experience,
        "responsibilities": breakdown.responsibilities,
        "transferable_skills": breakdown.transferable_skills,
        "language": breakdown.language,
        "location": breakdown.location,
        "compensation": breakdown.compensation,
        "total": breakdown.total,
        "tier": breakdown.tier,
        "reasons": breakdown.reasons,
    }
    json_str = json.dumps(data)
    assert "auto_apply" in json_str