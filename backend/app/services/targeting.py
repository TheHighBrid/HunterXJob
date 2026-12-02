"""Config-driven precision targeting and explainable fit scoring for job discovery.

Implements Phase 3: Configurable Precision Targeting & Truthful Tailoring.

Features:
- User-editable targeting configuration (TargetingConfig model)
- Explainable fit scoring with weighted components
- Role inclusion/exclusion with primary/adjacent/negative keywords
- Location and compensation filtering
- Truthful resume tailoring alignment
"""
from __future__ import annotations

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import JobPosting, Profile, ResumeVersion, TargetingConfig

logger = logging.getLogger(__name__)


# Default targeting configuration (used when no DB config exists)
DEFAULT_PRIMARY_KEYWORDS = [
    "fraud detection", "fraud prevention", "fraud operations", "fraud investigations",
    "fraud analyst", "fraud investigator", "financial fraud", "payment fraud",
    "banking operations", "financial operations", "financial services",
    "financial crime", "aml", "anti-money laundering", "kyc", "know your customer",
    "compliance operations", "compliance analyst",
    "payment disputes", "chargebacks", "dispute resolution", "transaction disputes",
    "transaction monitoring", "monitoring analyst", "suspicious activity",
    "credit operations", "lending operations", "collections", "collections analyst",
    "credit risk", "credit analyst", "underwriting", "loan operations",
    "financial services risk", "risk operations", "risk analyst", "operational risk",
    "supervisory", "team lead", "team leader", "bilingual", "french", "english",
    "trust and safety", "trust & safety", "safety operations",
    "business operations", "financial data analysis", "data analyst",
    "government investigations", "program integrity", "investigations",
]

DEFAULT_ADJACENT_KEYWORDS = [
    "aml", "kyc", "compliance", "regulatory", "sanctions", "screening",
    "trust and safety", "trust & safety", "content moderation", "policy enforcement",
    "operational risk", "payment risk", "transaction risk", "financial risk",
    "business operations", "operations analyst", "process improvement",
    "financial data analysis", "data analysis", "reporting", "analytics",
    "government", "public sector", "investigations", "audit", "internal audit",
    "forensic", "forensics", "evidence", "case management",
]

DEFAULT_NEGATIVE_KEYWORDS = [
    "software engineer", "software developer", "devops", "dev ops",
    "cloud architect", "cloud engineer", "site reliability", "sre",
    "ml engineer", "machine learning engineer", "ai engineer", "data scientist",
    "full stack", "fullstack", "frontend", "backend", "back end", "front end",
    "product designer", "ux designer", "ui designer", "user experience", "user interface",
    "mobile developer", "ios developer", "android developer", "react native",
    "data engineer", "data platform", "etl", "data pipeline",
    "infrastructure engineer", "platform engineer", "kubernetes", "k8s",
    "security engineer", "application security", "penetration tester",
    "systems administrator", "sysadmin", "network engineer",
]

DEFAULT_PREFERRED_LOCATIONS = ["Ottawa", "Gatineau", "remote", "canada"]


@dataclass
class FitScoreBreakdown:
    """Detailed breakdown of fit score components."""
    domain_experience: float = 0.0
    responsibilities: float = 0.0
    transferable_skills: float = 0.0
    language: float = 0.0
    location: float = 0.0
    compensation: float = 0.0
    total: float = 0.0
    tier: str = "skip"
    reasons: list[str] = None

    def __post_init__(self):
        if self.reasons is None:
            self.reasons = []


def _normalize_text(text: str) -> str:
    """Normalize text for keyword matching."""
    if not text:
        return ""
    return re.sub(r"[^\w\s]", " ", text.lower()).strip()


def _tokenize(text: str) -> list[str]:
    """Simple tokenization."""
    if not text:
        return []
    return [t for t in _normalize_text(text).split() if len(t) > 2]


def _keyword_overlap_score(text: str, keywords: list[str]) -> float:
    """Calculate how many keywords appear in text (0-100).

    Uses phrase matching for multi-word keywords and word boundary matching for single words.
    """
    if not keywords or not text:
        return 0.0
    text_lower = text.lower()
    matches = 0
    for kw in keywords:
        kw_lower = kw.lower()
        # For multi-word keywords, check as phrase
        if " " in kw_lower:
            if kw_lower in text_lower:
                matches += 1
        else:
            # For single words, use word boundary matching
            import re
            if re.search(rf"\b{re.escape(kw_lower)}\b", text_lower):
                matches += 1
    return min(100.0, (matches / len(keywords)) * 100)


def _location_match_score(job_location: str, job_remote: bool, preferred_locations: list[str], location_mode: str) -> float:
    """Score location match (0-100)."""
    if not preferred_locations:
        return 50.0  # Neutral if no preference

    job_loc_lower = (job_location or "").lower()
    job_remote_str = "remote" if job_remote else ""

    # Check for remote preference
    if "remote" in [l.lower() for l in preferred_locations] and job_remote:
        return 100.0

    # Check for specific location matches (city, province, or "canada")
    canada_indicators = ["canada", "ca", "on", "ontario", "qc", "quebec", "bc", "british columbia",
                          "ab", "alberta", "mb", "manitoba", "sk", "saskatchewan",
                          "ns", "nova scotia", "nb", "new brunswick", "nl", "newfoundland",
                          "pe", "prince edward island", "yt", "yukon", "nt", "northwest territories",
                          "nu", "nunavut"]

    for pref in preferred_locations:
        pref_lower = pref.lower()
        if pref_lower in job_loc_lower or pref_lower in job_remote_str:
            return 100.0

    # Flexible mode: partial credit for any Canada location
    if location_mode == "flexible":
        for indicator in canada_indicators:
            if indicator in job_loc_lower:
                return 60.0

    return 20.0  # Low score for non-matching location


def _compensation_score(job_description: str, min_salary: int, reject_undisclosed: bool) -> float:
    """Score compensation match (0-100)."""
    if not job_description:
        return 0.0 if reject_undisclosed else 50.0

    desc_lower = job_description.lower()

    # Look for salary mentions - more flexible patterns
    salary_patterns = [
        r"\$?\s*(\d{2,3})[,\s]?000\s*(?:cad|usd|per year|annual|/year)",
        r"(\d{2,3})k\s*(?:cad|usd|per year|annual|/year)",
        r"salary.*?(\d{2,3})[,\s]?000",
        r"compensation.*?(\d{2,3})[,\s]?000",
        r"\$?\s*(\d{2,3}),?\d{3}\s*(?:cad|usd)",  # $75,000 CAD
    ]

    found_salaries = []
    for pattern in salary_patterns:
        matches = re.findall(pattern, desc_lower, re.IGNORECASE)
        for m in matches:
            try:
                # Handle both "75" (meaning 75000) and "75000" formats
                val = int(m)
                if val < 1000:  # e.g., "75" means 75000
                    val *= 1000
                found_salaries.append(val)
            except (ValueError, TypeError):
                continue

    if not found_salaries:
        return 0.0 if reject_undisclosed else 50.0

    max_found = max(found_salaries)
    if max_found >= min_salary:
        return 100.0
    elif max_found >= min_salary * 0.9:
        return 80.0
    elif max_found >= min_salary * 0.75:
        return 60.0
    elif max_found >= min_salary * 0.6:
        return 40.0
    return 20.0


def _domain_experience_score(resume_text: str, job_description: str, primary_keywords: list[str]) -> float:
    """Score domain experience match (0-100)."""
    if not resume_text or not job_description:
        return 0.0

    # Weight primary keywords heavily
    resume_score = _keyword_overlap_score(resume_text, primary_keywords)
    job_score = _keyword_overlap_score(job_description, primary_keywords)

    # Combined: how well resume matches what job is asking for
    return (resume_score * 0.6 + job_score * 0.4)


def _responsibilities_score(resume_text: str, job_description: str) -> float:
    """Score responsibilities/role alignment (0-100)."""
    if not resume_text or not job_description:
        return 0.0

    # Extract responsibility-like phrases from job description
    resp_keywords = [
        "responsible for", "manage", "lead", "oversee", "supervise", "direct",
        "analyze", "investigate", "monitor", "review", "assess", "evaluate",
        "develop", "implement", "execute", "deliver", "coordinate", "collaborate",
        "report", "present", "communicate", "train", "mentor", "coach",
    ]

    resume_matches = sum(1 for kw in resp_keywords if kw in resume_text.lower())
    job_matches = sum(1 for kw in resp_keywords if kw in job_description.lower())

    if job_matches == 0:
        return 50.0  # Neutral if no responsibility keywords in JD

    return min(100.0, (resume_matches / max(job_matches, 1)) * 100)


def _transferable_skills_score(resume_text: str, job_description: str, adjacent_keywords: list[str]) -> float:
    """Score transferable skills match (0-100)."""
    if not resume_text or not job_description:
        return 0.0

    # Check for adjacent keywords in both
    resume_adj = _keyword_overlap_score(resume_text, adjacent_keywords)
    job_adj = _keyword_overlap_score(job_description, adjacent_keywords)

    return (resume_adj * 0.5 + job_adj * 0.5)


def _language_score(resume_text: str, job_description: str) -> float:
    """Score language match (0-100)."""
    # Check for bilingual requirements
    job_lower = job_description.lower()
    resume_lower = resume_text.lower()

    needs_french = any(kw in job_lower for kw in ["french", "bilingual", "français", "francais"])
    needs_english = any(kw in job_lower for kw in ["english", "bilingual"])

    has_french = any(kw in resume_lower for kw in ["french", "bilingual", "français", "native french", "fluent french"])
    has_english = any(kw in resume_lower for kw in ["english", "fluent english", "native english"])

    score = 0
    if needs_french and has_french:
        score += 50
    elif needs_french and not has_french:
        score -= 30

    if needs_english and has_english:
        score += 50
    elif needs_english and not has_english:
        score -= 30

    if not needs_french and not needs_english:
        score = 50  # Neutral

    return max(0, min(100, score + 50))  # Base 50, adjust


def calculate_fit_score(
    resume_text: str,
    job_description: str,
    job_location: str = "",
    job_remote: bool = False,
    config: TargetingConfig | None = None,
) -> FitScoreBreakdown:
    """Calculate explainable fit score with detailed breakdown.

    Returns FitScoreBreakdown with component scores and overall tier.
    """
    # Use default config if none provided
    if config is None:
        config = TargetingConfig(
            primary_role_keywords=DEFAULT_PRIMARY_KEYWORDS,
            adjacent_role_keywords=DEFAULT_ADJACENT_KEYWORDS,
            negative_role_keywords=DEFAULT_NEGATIVE_KEYWORDS,
            preferred_locations=DEFAULT_PREFERRED_LOCATIONS,
            min_annual_salary_cad=60000,
            location_mode="flexible",
            weight_domain_experience=0.30,
            weight_responsibilities=0.25,
            weight_transferable_skills=0.20,
            weight_language=0.10,
            weight_location=0.10,
            weight_compensation=0.05,
            auto_apply_threshold=70,
            secondary_threshold=55,
        )
    else:
        # Ensure weights have defaults if not set (for DB-loaded configs)
        config.weight_domain_experience = config.weight_domain_experience or 0.30
        config.weight_responsibilities = config.weight_responsibilities or 0.25
        config.weight_transferable_skills = config.weight_transferable_skills or 0.20
        config.weight_language = config.weight_language or 0.10
        config.weight_location = config.weight_location or 0.10
        config.weight_compensation = config.weight_compensation or 0.05
        config.auto_apply_threshold = config.auto_apply_threshold or 70
        config.secondary_threshold = config.secondary_threshold or 55

    # Hard negative filter check first
    job_text_lower = (job_description or "").lower()
    title_lower = ""  # We don't have title here but could pass it
    for neg_kw in config.negative_role_keywords:
        if neg_kw.lower() in job_text_lower:
            return FitScoreBreakdown(
                total=0.0,
                tier="skip",
                reasons=[f"Negative keyword match: '{neg_kw}'"],
            )

    # Calculate component scores
    weights = {
        "domain_experience": config.weight_domain_experience,
        "responsibilities": config.weight_responsibilities,
        "transferable_skills": config.weight_transferable_skills,
        "language": config.weight_language,
        "location": config.weight_location,
        "compensation": config.weight_compensation,
    }

    domain_exp = _domain_experience_score(resume_text, job_description, config.primary_role_keywords)
    resp = _responsibilities_score(resume_text, job_description)
    transferable = _transferable_skills_score(resume_text, job_description, config.adjacent_role_keywords)
    lang = _language_score(resume_text, job_description)
    loc = _location_match_score(job_location, job_remote, config.preferred_locations, config.location_mode)
    comp = _compensation_score(job_description, config.min_annual_salary_cad, config.reject_undisclosed_salary)

    # Weighted total
    total = (
        domain_exp * weights["domain_experience"] +
        resp * weights["responsibilities"] +
        transferable * weights["transferable_skills"] +
        lang * weights["language"] +
        loc * weights["location"] +
        comp * weights["compensation"]
    )

    total = round(total, 1)

    # Determine tier
    if total >= config.auto_apply_threshold:
        tier = "auto_apply"
    elif total >= config.secondary_threshold:
        tier = "secondary"
    else:
        tier = "skip"

    reasons = []
    if domain_exp < 50:
        reasons.append(f"Low domain experience match ({domain_exp:.0f})")
    if resp < 40:
        reasons.append(f"Responsibility alignment weak ({resp:.0f})")
    if loc < 50:
        reasons.append(f"Location mismatch ({loc:.0f})")
    if comp < 50:
        reasons.append(f"Compensation below minimum ({comp:.0f})")

    return FitScoreBreakdown(
        domain_experience=round(domain_exp, 1),
        responsibilities=round(resp, 1),
        transferable_skills=round(transferable, 1),
        language=round(lang, 1),
        location=round(loc, 1),
        compensation=round(comp, 1),
        total=total,
        tier=tier,
        reasons=reasons,
    )


def load_active_targeting_config(db: Session) -> TargetingConfig | None:
    """Load the active targeting configuration from database."""
    stmt = select(TargetingConfig).where(TargetingConfig.is_active.is_(True))
    return db.execute(stmt).scalars().first()


def create_default_targeting_config(db: Session) -> TargetingConfig:
    """Create and save a default targeting configuration."""
    config = TargetingConfig(
        name="default",
        is_active=True,
        primary_role_keywords=DEFAULT_PRIMARY_KEYWORDS,
        adjacent_role_keywords=DEFAULT_ADJACENT_KEYWORDS,
        negative_role_keywords=DEFAULT_NEGATIVE_KEYWORDS,
        preferred_locations=DEFAULT_PREFERRED_LOCATIONS,
        location_mode="flexible",
        min_annual_salary_cad=60000,
        reject_undisclosed_salary=False,
        excluded_employers=[],
        review_employers=[],
        weight_domain_experience=0.30,
        weight_responsibilities=0.25,
        weight_transferable_skills=0.20,
        weight_language=0.10,
        weight_location=0.10,
        weight_compensation=0.05,
        auto_apply_threshold=70,
        secondary_threshold=55,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


def ensure_targeting_config(db: Session) -> TargetingConfig:
    """Ensure a targeting config exists, create default if not."""
    config = load_active_targeting_config(db)
    if config is None:
        config = create_default_targeting_config(db)
    return config


def score_job_posting(
    db: Session,
    job_posting: JobPosting,
    resume_text: str,
) -> FitScoreBreakdown:
    """Score a job posting against the base resume using active targeting config."""
    config = ensure_targeting_config(db)
    breakdown = calculate_fit_score(
        resume_text=resume_text,
        job_description=job_posting.description,
        job_location=job_posting.location,
        job_remote=job_posting.remote,
        config=config,
    )

    # Check employer exclusion
    if job_posting.company and job_posting.company.strip().lower() in config.excluded_employers:
        breakdown.tier = "skip"
        breakdown.total = 0.0
        breakdown.reasons.append(f"Employer excluded: {job_posting.company}")

    # Flag for review if employer in review list
    if job_posting.company and job_posting.company.strip().lower() in config.review_employers:
        breakdown.reasons.append(f"Employer flagged for review: {job_posting.company}")

    return breakdown