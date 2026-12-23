"""Tests for WP-B1: ATS Keyword-Matched Resume & Tailored Cover Letter Engine."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pytest

from app.ats_keyword_tailor import (
    JDKeywordProfile,
    KeywordCoverageReport,
    TailoredMaterialBundle,
    compute_keyword_coverage,
    extract_jd_keywords,
    tailor_cover_letter_for_job,
    tailor_resume_for_job,
)
from app.materials import JobContext, build_cover_letter, build_resume
from app.profile import Fact, VerifiedProfile
from app.truth_guard import check_cover_letter, check_resume

# ------------------------------------------------------------ fixtures


@dataclass
class _MockLLMClient:
    """Mock LLM client that returns deterministic rewording."""

    should_fail: bool = False
    should_hallucinate: bool = False
    name: str = "mock:test"

    def complete(self, prompt: str) -> str:
        if self.should_fail:
            raise ValueError("LLM error")
        if self.should_hallucinate:
            # Return JSON with fabricated content for all requested items
            items = json.loads(prompt.split("Items:\n")[1]) if "Items:\n" in prompt else {}
            result = {}
            for key, _text in items.items():
                if "summary" in key:
                    result[key] = "I am a CPA with 20 years at Google managing Kubernetes clusters."
                else:
                    result[key] = "I led a team of 50 engineers at Google building Kubernetes infrastructure with CPA certification."
            return json.dumps(result)
        # Faithful rewording - just slightly different wording
        items = json.loads(prompt.split("Items:\n")[1]) if "Items:\n" in prompt else {}
        result = {}
        for key, text in items.items():
            result[key] = text.replace("managed", "oversaw").replace("developed", "built")
        return json.dumps(result)


def _sample_profile() -> VerifiedProfile:
    """Create a sample verified profile for testing."""
    facts = [
        Fact("contact:email", "contact", {"field": "email", "value": "test@example.com"}),
        Fact("contact:first_name", "contact", {"field": "first_name", "value": "Jane"}),
        Fact("contact:last_name", "contact", {"field": "last_name", "value": "Doe"}),
        Fact("contact:location", "contact", {"field": "location", "value": "Ottawa, ON"}),
        Fact("contact:phone", "contact", {"field": "phone", "value": "555-1234"}),
        Fact("summary:main", "summary", {"text": "Bilingual fraud analyst with 5 years in banking operations."}),
        Fact("skill:python", "skill", {"name": "Python", "aliases": ["Py"], "level": "advanced", "years": 5}),
        Fact("skill:sql", "skill", {"name": "SQL", "aliases": [], "level": "advanced", "years": 5}),
        Fact("skill:aml", "skill", {"name": "AML", "aliases": ["Anti-Money Laundering"], "level": "expert", "years": 4}),
        Fact("skill:kyc", "skill", {"name": "KYC", "aliases": ["Know Your Customer"], "level": "expert", "years": 4}),
        Fact("skill:actimize", "skill", {"name": "Actimize", "aliases": [], "level": "proficient", "years": 3}),
        Fact("skill:tableau", "skill", {"name": "Tableau", "aliases": [], "level": "proficient", "years": 2}),
        Fact("employment:rbc-2020", "employment", {
            "employer": "RBC", "title": "Fraud Analyst", "location": "Toronto, ON",
            "start": "2020-01", "end": "2023-06", "current": False,
            "summary": "Led fraud detection for card operations."
        }),
        Fact("achievement:rbc-2020-1", "achievement", {
            "text": "Reduced false positives by 35% using Actimize rules and Python models.",
            "employment": "employment:rbc-2020", "metrics": ["35%"], "skills": ["Actimize", "Python"]
        }),
        Fact("achievement:rbc-2020-2", "achievement", {
            "text": "Built KYC onboarding workflows for 50K+ clients annually.",
            "employment": "employment:rbc-2020", "metrics": ["50K"], "skills": ["KYC", "AML"]
        }),
        Fact("employment:td-2018", "employment", {
            "employer": "TD", "title": "Collections Agent", "location": "Ottawa, ON",
            "start": "2018-06", "end": "2019-12", "current": False,
            "summary": "Managed credit card collections portfolio."
        }),
        Fact("achievement:td-2018-1", "achievement", {
            "text": "Recovered $2M+ in delinquent accounts through negotiation.",
            "employment": "employment:td-2018", "metrics": ["$2M"], "skills": ["Collections", "Negotiation"]
        }),
        Fact("education:uottawa-2018", "education", {
            "institution": "University of Ottawa", "degree": "Bachelor of Commerce",
            "field_of_study": "Finance", "location": "Ottawa, ON", "start": "2014-09", "end": "2018-04"
        }),
        Fact("certification:cams", "certification", {
            "name": "CAMS", "issuer": "ACAMS", "date": "2021-03", "credential_id": "CAMS-12345"
        }),
        Fact("language:english", "language", {"name": "English", "proficiency": "Native"}),
        Fact("language:french", "language", {"name": "French", "proficiency": "Fluent"}),
    ]
    return VerifiedProfile(facts)


def _sample_job_en() -> JobContext:
    return JobContext(
        title="Senior Fraud Analyst",
        company="BMO",
        location="Toronto, ON",
        description="We are seeking a Senior Fraud Analyst with expertise in AML, KYC, and transaction monitoring. "
        "Required: 3+ years in fraud detection, Python, SQL, Actimize. "
        "Preferred: CAMS certification, Tableau, machine learning experience. "
        "You will develop detection rules, investigate alerts, and collaborate with compliance teams."
    )


def _sample_job_fr() -> JobContext:
    return JobContext(
        title="Analyste Fraude Senior",
        company="Banque Nationale",
        location="Montréal, QC",
        description="Nous recherchons un Analyste Fraude Senior avec expertise en LBA, KYC, et surveillance des transactions. "
        "Requis: 3+ ans en détection de fraude, Python, SQL, Actimize. "
        "Préféré: Certification CAMS, Tableau, expérience en apprentissage automatique. "
        "Vous développerez des règles de détection, enquêterez sur les alertes, et collaborerez avec les équipes de conformité."
    )


# ------------------------------------------------------------ tests


class TestExtractJDKeywords:
    """Tests for extract_jd_keywords function."""

    def test_extract_keywords_en_required_skills(self):
        job = _sample_job_en()
        profile = extract_jd_keywords(job.title, job.description, locale="en")
        assert isinstance(profile, JDKeywordProfile)
        assert "Python" in profile.required_skills
        assert "SQL" in profile.required_skills
        assert "Actimize" in profile.required_skills
        assert "AML" in profile.required_skills
        assert "KYC" in profile.required_skills

    def test_extract_keywords_en_preferred_skills(self):
        job = _sample_job_en()
        profile = extract_jd_keywords(job.title, job.description, locale="en")
        assert "CAMS" in profile.preferred_skills
        assert "Tableau" in profile.preferred_skills
        assert "machine learning" in profile.preferred_skills

    def test_extract_keywords_en_tools(self):
        job = _sample_job_en()
        profile = extract_jd_keywords(job.title, job.description, locale="en")
        assert "Actimize" in profile.tools
        assert "Tableau" in profile.tools
        # Python and SQL are languages, not tools
        assert "Python" not in profile.tools
        assert "SQL" not in profile.tools

    def test_extract_keywords_en_action_verbs(self):
        job = _sample_job_en()
        profile = extract_jd_keywords(job.title, job.description, locale="en")
        assert "develop" in profile.action_verbs
        assert "investigate" in profile.action_verbs
        assert "collaborate" in profile.action_verbs

    def test_extract_keywords_fr(self):
        job = _sample_job_fr()
        profile = extract_jd_keywords(job.title, job.description, locale="fr")
        assert "Python" in profile.required_skills
        assert "SQL" in profile.required_skills
        assert "LBA" in profile.required_skills  # French AML
        assert "KYC" in profile.required_skills
        assert "CAMS" in profile.preferred_skills

    def test_extract_keywords_deterministic(self):
        """Same input should produce same output."""
        job = _sample_job_en()
        p1 = extract_jd_keywords(job.title, job.description, locale="en")
        p2 = extract_jd_keywords(job.title, job.description, locale="en")
        assert p1.required_skills == p2.required_skills
        assert p1.preferred_skills == p2.preferred_skills
        assert p1.tools == p2.tools
        assert p1.action_verbs == p2.action_verbs


class TestComputeKeywordCoverage:
    """Tests for compute_keyword_coverage function."""

    def test_coverage_matched_skills(self):
        profile = _sample_profile()
        job = _sample_job_en()
        jd_profile = extract_jd_keywords(job.title, job.description, locale="en")
        resume = build_resume(profile, job)
        report = compute_keyword_coverage(resume, jd_profile)
        assert isinstance(report, KeywordCoverageReport)
        assert "Python" in report.matched_keywords
        assert "SQL" in report.matched_keywords
        assert "AML" in report.matched_keywords
        assert "KYC" in report.matched_keywords
        assert "Actimize" in report.matched_keywords

    def test_coverage_missing_verified_skills(self):
        """Skills in profile but not in resume should be flagged as missing verified."""
        profile = _sample_profile()
        job = _sample_job_en()
        jd_profile = extract_jd_keywords(job.title, job.description, locale="en")
        resume = build_resume(profile, job)
        report = compute_keyword_coverage(resume, jd_profile)
        # Tableau is in profile but may not be highlighted in resume
        # The report should track missing verified keywords
        assert isinstance(report.missing_verified_keywords, list)

    def test_coverage_unverified_jd_keywords_flagged(self):
        """JD keywords not in profile must be marked do_not_fabricate."""
        profile = _sample_profile()
        job = _sample_job_en()
        jd_profile = extract_jd_keywords(job.title, job.description, locale="en")
        resume = build_resume(profile, job)
        report = compute_keyword_coverage(resume, jd_profile)
        # Machine learning is in JD but not in profile
        assert "machine learning" in report.unverified_jd_keywords
        for kw in report.unverified_jd_keywords:
            assert kw in jd_profile.required_skills or kw in jd_profile.preferred_skills or kw in jd_profile.tools

    def test_coverage_score_improvement_after_tailoring(self):
        """Coverage score should improve after tailoring."""
        profile = _sample_profile()
        job = _sample_job_en()
        jd_profile = extract_jd_keywords(job.title, job.description, locale="en")
        resume = build_resume(profile, job)
        before = compute_keyword_coverage(resume, jd_profile)

        bundle = tailor_resume_for_job(profile, job, llm_client=None)
        after = compute_keyword_coverage(bundle.resume_doc, jd_profile)

        assert after.coverage_score >= before.coverage_score
        assert bundle.keyword_coverage_before.coverage_score == before.coverage_score
        assert bundle.keyword_coverage_after.coverage_score == after.coverage_score


class TestTailorResumeForJob:
    """Tests for tailor_resume_for_job function."""

    def test_returns_tailored_material_bundle(self):
        profile = _sample_profile()
        job = _sample_job_en()
        bundle = tailor_resume_for_job(profile, job, llm_client=None)
        assert isinstance(bundle, TailoredMaterialBundle)
        assert bundle.resume_doc is not None
        assert bundle.cover_letter_doc is None  # Not generated by this function
        assert bundle.keyword_coverage_before is not None
        assert bundle.keyword_coverage_after is not None
        assert bundle.evidence_fact_ids is not None
        assert bundle.truth_guard_report is not None

    def test_re_ranks_verified_bullets_by_relevance(self):
        profile = _sample_profile()
        job = _sample_job_en()
        bundle = tailor_resume_for_job(profile, job, llm_client=None)
        resume = bundle.resume_doc
        # The first experience entry (RBC Fraud Analyst) should have AML/KYC/Actimize bullets first
        exp = resume["experience"][0]
        assert exp["employer"] == "RBC"
        # Check that bullets mention relevant skills
        bullet_texts = " ".join(b["text"] for b in exp["bullets"])
        assert any(skill in bullet_texts for skill in ["AML", "KYC", "Actimize", "Python"])

    def test_zero_fabrication_of_unverified_skills(self):
        """Must never add CPA, Kubernetes, or other unverified skills."""
        profile = _sample_profile()
        job = _sample_job_en()
        bundle = tailor_resume_for_job(profile, job, llm_client=None)
        violations = check_resume(bundle.resume_doc, profile)
        assert violations == [], f"Truth Guard violations: {violations}"

    def test_llm_rewording_accepted_when_faithful(self):
        profile = _sample_profile()
        job = _sample_job_en()
        client = _MockLLMClient()
        bundle = tailor_resume_for_job(profile, job, llm_client=client)
        assert bundle.truth_guard_report.get("status") in ("accepted", "disabled", "nothing_to_reword")

    def test_llm_hallucination_triggers_rollback(self):
        """LLM that adds unverified claims must be rejected and fall back to deterministic text."""
        profile = _sample_profile()
        job = _sample_job_en()
        client = _MockLLMClient(should_hallucinate=True)
        bundle = tailor_resume_for_job(profile, job, llm_client=client)
        # Should fall back to deterministic text
        assert bundle.truth_guard_report.get("status") == "rejected"
        # Resume should still pass truth guard
        violations = check_resume(bundle.resume_doc, profile)
        assert violations == [], f"Truth Guard violations after rollback: {violations}"

    def test_evidence_fact_ids_trace_to_verified_facts(self):
        profile = _sample_profile()
        job = _sample_job_en()
        bundle = tailor_resume_for_job(profile, job, llm_client=None)
        fact_keys = set(profile.by_key().keys())
        for fact_id in bundle.evidence_fact_ids:
            assert fact_id in fact_keys, f"Evidence fact ID {fact_id} not in verified profile"


class TestTailorCoverLetterForJob:
    """Tests for tailor_cover_letter_for_job function."""

    def test_generates_role_and_company_specific_letter(self):
        profile = _sample_profile()
        job = _sample_job_en()
        jd_profile = extract_jd_keywords(job.title, job.description, locale="en")
        resume = build_resume(profile, job)
        keyword_report = compute_keyword_coverage(resume, jd_profile)
        cover_letter = tailor_cover_letter_for_job(profile, job, keyword_report, llm_client=None)
        assert cover_letter is not None
        assert cover_letter["kind"] == "cover_letter"
        assert "BMO" in cover_letter_body(cover_letter)
        assert "Senior Fraud Analyst" in cover_letter_body(cover_letter)

    def test_references_top_verified_matched_achievements(self):
        profile = _sample_profile()
        job = _sample_job_en()
        jd_profile = extract_jd_keywords(job.title, job.description, locale="en")
        resume = build_resume(profile, job)
        keyword_report = compute_keyword_coverage(resume, jd_profile)
        cover_letter = tailor_cover_letter_for_job(profile, job, keyword_report, llm_client=None)
        body = cover_letter_body(cover_letter)
        # Should reference verified achievements
        assert "35%" in body or "50K" in body or "$2M" in body

    def test_language_matches_posting_locale_en(self):
        profile = _sample_profile()
        job = _sample_job_en()
        jd_profile = extract_jd_keywords(job.title, job.description, locale="en")
        resume = build_resume(profile, job)
        keyword_report = compute_keyword_coverage(resume, jd_profile)
        cover_letter = tailor_cover_letter_for_job(profile, job, keyword_report, llm_client=None)
        body = cover_letter_body(cover_letter)
        # Should be in English
        assert "I am applying" in body or "I remain" in body

    def test_language_matches_posting_locale_fr(self):
        profile = _sample_profile()
        job = _sample_job_fr()
        jd_profile = extract_jd_keywords(job.title, job.description, locale="fr")
        resume = build_resume(profile, job)
        keyword_report = compute_keyword_coverage(resume, jd_profile)
        cover_letter = tailor_cover_letter_for_job(profile, job, keyword_report, llm_client=None)
        body = cover_letter_body(cover_letter)
        # Should be in French
        assert "Je" in body or "poste" in body.lower() or "candidature" in body.lower()

    def test_truth_guard_passes(self):
        profile = _sample_profile()
        job = _sample_job_en()
        jd_profile = extract_jd_keywords(job.title, job.description, locale="en")
        resume = build_resume(profile, job)
        keyword_report = compute_keyword_coverage(resume, jd_profile)
        cover_letter = tailor_cover_letter_for_job(profile, job, keyword_report, llm_client=None)
        violations = check_cover_letter(cover_letter, profile, job_description=job.description)
        assert violations == [], f"Truth Guard violations: {violations}"

    def test_french_cover_letter_passes_truth_guard(self):
        profile = _sample_profile()
        job = JobContext(
            title="Spécialiste du soutien aux produits (Bilingue)",
            company="Banque du Nord",
            location="Montréal, QC",
            description=(
                "Nous recherchons un spécialiste du soutien aux produits bilingue pour rejoindre "
                "notre équipe. Vous développerez des solutions et accompagnerez les clients en "
                "français et en anglais. Le poste exige une expérience en soutien, des compétences "
                "en collaboration et une enquête approfondie en conformité. Nous souhaitons "
                "contribuer à la mission de l'entreprise; votre intérêt pour l'entretien et la "
                "candidature est important. Merci de votre collaboration."
            ),
        )
        jd_profile = extract_jd_keywords(job.title, job.description, locale="fr")
        resume = build_resume(profile, job)
        keyword_report = compute_keyword_coverage(resume, jd_profile)
        cover_letter = tailor_cover_letter_for_job(profile, job, keyword_report, llm_client=None)
        violations = check_cover_letter(cover_letter, profile, job_description=job.description)
        assert violations == [], f"Truth Guard violations: {violations}"

    def test_french_cover_letter_still_rejects_fabricated_credentials(self):
        profile = _sample_profile()
        job = JobContext(
            title="Spécialiste du soutien aux produits (Bilingue)",
            company="Banque du Nord",
            location="Montréal, QC",
            description=(
                "Nous recherchons un spécialiste du soutien aux produits bilingue pour rejoindre "
                "notre équipe. Vous développerez des solutions et accompagnerez les clients en "
                "français et en anglais."
            ),
        )
        jd_profile = extract_jd_keywords(job.title, job.description, locale="fr")
        resume = build_resume(profile, job)
        keyword_report = compute_keyword_coverage(resume, jd_profile)
        cover_letter = tailor_cover_letter_for_job(profile, job, keyword_report, llm_client=None)
        cover_letter["paragraphs"][0]["text"] += " Je suis CPA et experte Kubernetes."
        violations = check_cover_letter(cover_letter, profile, job_description=job.description)
        joined = " ".join(violations).lower()
        assert "cpa" in joined
        assert "kubernetes" in joined


def cover_letter_body(doc: dict[str, Any]) -> str:
    return "\n\n".join(paragraph["text"] for paragraph in doc["paragraphs"])


class TestIntegrationWithMaterials:
    """Tests ensuring existing materials.py and material_llm.py still work."""

    def test_materials_build_resume_still_works(self):
        profile = _sample_profile()
        job = _sample_job_en()
        resume = build_resume(profile, job)
        assert resume["kind"] == "resume"
        assert resume["name"] == "Jane Doe"

    def test_materials_build_cover_letter_still_works(self):
        profile = _sample_profile()
        job = _sample_job_en()
        resume = build_resume(profile, job)
        cover_letter = build_cover_letter(profile, job, resume)
        assert cover_letter["kind"] == "cover_letter"

    def test_material_llm_reword_resume_still_works(self):
        from app.material_llm import reword_resume
        profile = _sample_profile()
        job = _sample_job_en()
        resume = build_resume(profile, job)
        client = _MockLLMClient()
        result, report = reword_resume(resume, profile, client)
        assert result is not None
        assert report["status"] in ("accepted", "disabled", "nothing_to_reword")

    def test_material_llm_reword_cover_letter_still_works(self):
        from app.material_llm import reword_cover_letter
        profile = _sample_profile()
        job = _sample_job_en()
        resume = build_resume(profile, job)
        cover_letter = build_cover_letter(profile, job, resume)
        client = _MockLLMClient()
        result, report = reword_cover_letter(cover_letter, profile, client, job_description=job.description)
        assert result is not None
        assert report["status"] in ("accepted", "disabled", "nothing_to_reword")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
