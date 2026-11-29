"""Truthful resume tailoring for ATS optimization.

Aligns resume content with job requirements by reordering experience,
emphasizing relevant achievements, and matching truthful keywords
from verified facts. Never fabricates credentials, metrics, or history.
"""
from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class TailoringResult:
    """Result of resume tailoring operation."""
    tailored_resume_json: str
    changes_made: list[str]
    keywords_added: list[str]
    keywords_matched: list[str]


def _normalize_text(text: str) -> str:
    if not text:
        return ""
    return re.sub(r"[^\w\s]", " ", text.lower()).strip()


def _extract_phrases(text: str, max_phrase_length: int = 3) -> set[str]:
    """Extract meaningful phrases (1-3 words) from text."""
    if not text:
        return set()
    words = _normalize_text(text).split()
    phrases = set()
    for i in range(len(words)):
        for length in range(1, max_phrase_length + 1):
            if i + length <= len(words):
                phrase = " ".join(words[i:i+length])
                if len(phrase) >= 3:
                    phrases.add(phrase)
    return phrases


def _find_relevant_keywords(job_description: str, resume_text: str, max_keywords: int = 20) -> list[str]:
    """Find keywords from job description that exist in resume (truthful matching).

    Extracts multi-word phrases from job description and checks if they
    appear in the resume text. Only returns truthful matches.
    """
    job_phrases = _extract_phrases(job_description)
    resume_lower = resume_text.lower()

    # Only return phrases that exist in BOTH (truthful)
    matched = [p for p in job_phrases if p in resume_lower]

    # Prioritize longer, more specific terms
    sorted_phrases = sorted(matched, key=lambda x: (-len(x), x))
    return sorted_phrases[:max_keywords]


def _reorder_experience_for_relevance(
    experience: list[dict],
    job_description: str,
    matched_keywords: list[str],
) -> list[dict]:
    """Reorder experience entries to put most relevant first."""
    if not experience:
        return experience

    job_lower = job_description.lower()

    def relevance_score(exp: dict) -> float:
        """Calculate relevance of an experience entry to the job."""
        score = 0.0
        text_parts = []

        # Collect all text from experience entry
        for key in ("title", "company", "description", "bullets", "achievements", "technologies", "skills"):
            val = exp.get(key)
            if val:
                if isinstance(val, list):
                    text_parts.extend(str(v) for v in val)
                else:
                    text_parts.append(str(val))

        exp_text = " ".join(text_parts).lower()

        # Score based on keyword matches
        for kw in matched_keywords:
            if kw in exp_text:
                score += 2.0

        # Bonus for title relevance
        title = exp.get("title", "").lower()
        if any(kw in title for kw in matched_keywords):
            score += 5.0

        # Bonus for recent experience (assuming list is chronological)
        # This is a simple heuristic - in reality we'd use dates
        return score

    # Sort by relevance descending
    sorted_exp = sorted(experience, key=relevance_score, reverse=True)
    return sorted_exp


def _enhance_bullets_with_keywords(
    experience: list[dict],
    matched_keywords: list[str],
    max_bullets_per_role: int = 6,
) -> list[dict]:
    """Enhance bullet points by ensuring keyword-rich ones come first."""
    enhanced = deepcopy(experience)

    for exp in enhanced:
        bullets = exp.get("bullets", [])
        if not bullets:
            continue

        # Score each bullet for keyword density
        def bullet_score(bullet: str) -> int:
            bullet_lower = bullet.lower()
            return sum(1 for kw in matched_keywords if kw in bullet_lower)

        # Sort bullets by keyword score descending
        scored_bullets = [(bullet_score(b), b) for b in bullets]
        scored_bullets.sort(key=lambda x: -x[0])

        # Keep top bullets
        enhanced_bullets = [b for _, b in scored_bullets[:max_bullets_per_role]]
        exp["bullets"] = enhanced_bullets

    return enhanced


def _add_matched_skills_section(
    resume_json: dict,
    matched_keywords: list[str],
) -> dict:
    """Add or update skills section with matched keywords."""
    resume = deepcopy(resume_json)

    # Filter matched keywords to skill-like terms (not generic words)
    generic_words = {
        "and", "or", "the", "for", "with", "from", "this", "that", "have", "has", "had",
        "will", "can", "you", "your", "our", "we", "are", "was", "were", "been",
        "experience", "years", "work", "working", "team", "role", "job", "position",
        "including", "such", "also", "any", "all", "using", "use", "used", "able",
    }

    skill_keywords = [kw for kw in matched_keywords if kw not in generic_words and len(kw) > 3]

    if "skills" not in resume:
        resume["skills"] = []

    existing_skills = {s.lower() for s in resume["skills"] if isinstance(s, str)}

    for kw in skill_keywords:
        if kw not in existing_skills and len(resume["skills"]) < 25:
            # Properly capitalize multi-word phrases
            capitalized = " ".join(w.capitalize() for w in kw.split())
            resume["skills"].append(capitalized)
            existing_skills.add(kw)

    return resume


def tailor_resume(
    base_resume_json: str,
    job_description: str,
    job_title: str = "",
) -> TailoringResult:
    """Tailor a base resume for a specific job description.

    Only reorders, emphasizes, and matches truthful keywords.
    Never fabricates credentials, metrics, or employment history.
    """
    if not base_resume_json:
        return TailoringResult(
            tailored_resume_json="{}",
            changes_made=["No base resume provided"],
            keywords_added=[],
            keywords_matched=[],
        )

    try:
        resume = json.loads(base_resume_json)
    except json.JSONDecodeError:
        return TailoringResult(
            tailored_resume_json=base_resume_json,
            changes_made=["Invalid resume JSON"],
            keywords_added=[],
            keywords_matched=[],
        )

    if not resume:
        return TailoringResult(
            tailored_resume_json="{}",
            changes_made=["Empty resume"],
            keywords_added=[],
            keywords_matched=[],
        )

    # Get full resume text for keyword matching
    resume_text_parts = []
    if resume.get("summary"):
        resume_text_parts.append(resume["summary"])
    for exp in resume.get("experience", []):
        resume_text_parts.append(exp.get("title", ""))
        resume_text_parts.append(exp.get("company", ""))
        resume_text_parts.extend(exp.get("bullets", []) or [])
        resume_text_parts.extend(exp.get("achievements", []) or [])
        resume_text_parts.extend(exp.get("technologies", []) or [])
        resume_text_parts.extend(exp.get("skills", []) or [])
    resume_text = " ".join(resume_text_parts)

    # Combine job title and description for keyword extraction
    full_job_text = f"{job_title} {job_description}".strip()

    # Find truthful keyword matches
    matched_keywords = _find_relevant_keywords(full_job_text, resume_text)

    changes_made = []

    # 1. Reorder experience for relevance
    original_exp = resume.get("experience", [])
    if original_exp:
        reordered = _reorder_experience_for_relevance(original_exp, full_job_text, matched_keywords)
        if reordered != original_exp:
            resume["experience"] = reordered
            changes_made.append("Reordered experience entries by relevance")

    # 2. Enhance bullet points
    enhanced = _enhance_bullets_with_keywords(resume.get("experience", []), matched_keywords)
    if enhanced != resume.get("experience", []):
        resume["experience"] = enhanced
        changes_made.append("Prioritized keyword-rich bullet points")

    # 3. Add matched skills
    resume = _add_matched_skills_section(resume, matched_keywords)
    changes_made.append(f"Added {len(matched_keywords)} matched keywords to skills")

    return TailoringResult(
        tailored_resume_json=json.dumps(resume, ensure_ascii=False),
        changes_made=changes_made,
        keywords_added=matched_keywords[:10],  # Top 10 for reporting
        keywords_matched=matched_keywords,
    )


def create_tailored_resume_version(
    db_session: Any,
    base_resume: Any,
    job_posting: Any,
) -> Any:
    """Create a tailored resume version for a specific job posting.

    Args:
        db_session: Database session
        base_resume: ResumeVersion ORM object (base resume)
        job_posting: JobPosting ORM object

    Returns:
        New ResumeVersion ORM object (tailored)
    """
    from app.models import ResumeVersion

    result = tailor_resume(
        base_resume_json=base_resume.resume_json,
        job_description=job_posting.description,
        job_title=job_posting.title,
    )

    tailored = ResumeVersion(
        resume_json=result.tailored_resume_json,
        pdf_path=None,  # Will be rendered on demand
        tailored_for_job_id=job_posting.id,
        match_score=base_resume.match_score,  # Inherit base match score
        is_base=False,
    )

    db_session.add(tailored)
    db_session.commit()
    db_session.refresh(tailored)

    logger.info(
        f"Created tailored resume {tailored.id} for job {job_posting.id}: "
        f"{len(result.keywords_matched)} keywords matched, "
        f"changes: {', '.join(result.changes_made)}"
    )

    return tailored