"""ATS Keyword-Matched Resume & Tailored Cover Letter Engine.

Deterministically extracts keywords from job postings, computes coverage against
verified profile facts, and tailors materials without fabricating any claims.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.material_llm import LLMClient, reword_cover_letter, reword_resume
from app.materials import (
    JobContext,
    _human_list,
    _keywords,
    _sentence,
    build_cover_letter,
    build_resume,
)
from app.profile import VerifiedProfile
from app.truth_guard import check_cover_letter, check_resume

# ------------------------------------------------------------ data structures


@dataclass(frozen=True, slots=True)
class JDKeywordProfile:
    """Structured keyword profile extracted from a job description."""

    required_skills: tuple[str, ...] = field(default_factory=tuple)
    preferred_skills: tuple[str, ...] = field(default_factory=tuple)
    domain_terms: tuple[str, ...] = field(default_factory=tuple)
    tools: tuple[str, ...] = field(default_factory=tuple)
    action_verbs: tuple[str, ...] = field(default_factory=tuple)

    @property
    def all_keywords(self) -> set[str]:
        """All keywords, deduplicated case-insensitively, preserving original case from required/preferred."""
        seen = set()
        result = set()
        # Priority order: required_skills, preferred_skills, tools, domain_terms
        for kw in (*self.required_skills, *self.preferred_skills, *self.tools, *self.domain_terms):
            lower = kw.lower()
            if lower not in seen:
                seen.add(lower)
                result.add(kw)
        return result


@dataclass(frozen=True, slots=True)
class KeywordCoverageReport:
    """Report on how well a resume covers JD keywords."""

    matched_keywords: tuple[str, ...] = field(default_factory=tuple)
    missing_verified_keywords: list[str] = field(default_factory=list)
    unverified_jd_keywords: tuple[str, ...] = field(default_factory=tuple)
    coverage_score: float = 0.0

    @property
    def total_jd_keywords(self) -> int:
        return len(self.matched_keywords) + len(self.unverified_jd_keywords)

    @property
    def match_rate(self) -> float:
        if self.total_jd_keywords == 0:
            return 1.0
        return len(self.matched_keywords) / self.total_jd_keywords


@dataclass(frozen=True, slots=True)
class TailoredMaterialBundle:
    """Bundle containing tailored resume, cover letter, and audit reports."""

    resume_doc: dict[str, Any]
    cover_letter_doc: dict[str, Any] | None
    keyword_coverage_before: KeywordCoverageReport
    keyword_coverage_after: KeywordCoverageReport
    evidence_fact_ids: tuple[str, ...]
    truth_guard_report: dict[str, Any]


# ------------------------------------------------------------ keyword extraction

# Canonical skill/tool vocabulary for deterministic extraction
_SKILL_VOCAB = frozenset({
    "python", "java", "javascript", "typescript", "golang", "rust", "ruby", "php", "scala", "kotlin",
    "swift", "c++", "c#", "sql", "nosql", "postgresql", "postgres", "mysql", "sqlite", "mongodb", "redis",
    "kafka", "spark", "hadoop", "airflow", "dbt", "snowflake", "bigquery", "redshift", "databricks",
    "tableau", "looker", "excel", "vba", "sas", "spss", "stata", "matlab", "pandas", "numpy",
    "tensorflow", "pytorch", "scikit-learn", "keras", "llm", "nlp", "kubernetes", "docker", "terraform",
    "ansible", "jenkins", "git", "github", "gitlab", "linux", "aws", "azure", "gcp", "react", "angular",
    "vue", "node.js", "django", "flask", "fastapi", "graphql", "salesforce", "sap",
    "oracle", "jira", "confluence", "servicenow", "zendesk", "hubspot", "workday", "quickbooks",
    "actimize", "mantas", "featurespace", "sentinel", "splunk", "powerbi", "figma",
    "aml", "kyc", "cdd", "edd", "sanctions", "ofac", "fintrac", "pci", "pci-dss", "sox", "gdpr", "hipaa",
    "agile", "scrum", "kanban", "sigma", "itil", "pmp", "cams", "cfe", "cpa", "cfa",
    "chargebacks", "chargeback", "underwriting", "collections", "accounting", "auditing", "audit",
    "forensics", "statistics", "modeling", "modelling", "machine learning", "deep learning",
    "fraud detection", "transaction monitoring", "risk assessment", "compliance", "investigation",
})

_ACTION_VERBS = frozenset({
    "develop", "build", "create", "design", "implement", "lead", "manage", "direct", "oversee",
    "analyze", "investigate", "research", "evaluate", "assess", "monitor", "detect", "identify",
    "collaborate", "partner", "coordinate", "communicate", "present", "report", "document",
    "optimize", "improve", "enhance", "streamline", "automate", "scale", "deploy", "maintain",
    "support", "resolve", "troubleshoot", "debug", "test", "validate", "verify", "audit",
    "negotiate", "recover", "collect", "process", "execute", "deliver", "drive", "enable",
})

_FR_SKILL_VOCAB = frozenset({
    "python", "java", "javascript", "typescript", "golang", "rust", "ruby", "php", "scala", "kotlin",
    "swift", "c++", "c#", "sql", "nosql", "postgresql", "postgres", "mysql", "sqlite", "mongodb", "redis",
    "kafka", "spark", "hadoop", "airflow", "dbt", "snowflake", "bigquery", "redshift", "databricks",
    "tableau", "looker", "excel", "vba", "sas", "spss", "stata", "matlab", "pandas", "numpy",
    "tensorflow", "pytorch", "scikit-learn", "keras", "llm", "nlp", "kubernetes", "docker", "terraform",
    "ansible", "jenkins", "git", "github", "gitlab", "linux", "aws", "azure", "gcp", "react", "angular",
    "vue", "node.js", "django", "flask", "fastapi", "graphql", "salesforce", "sap",
    "oracle", "jira", "confluence", "servicenow", "zendesk", "hubspot", "workday", "quickbooks",
    "actimize", "mantas", "featurespace", "sentinel", "splunk", "powerbi", "figma",
    "lba", "blanchiment", "kyc", "cdd", "edd", "sanctions", "ofac", "fintrac", "pci", "pci-dss", "sox", "gdpr", "hipaa",
    "agile", "scrum", "kanban", "sigma", "itil", "pmp", "cams", "cfe", "cpa", "cfa",
    "rétrofacturations", "souscription", "recouvrement", "comptabilité", "audit", "enquêtes", "statistiques", "modélisation", "apprentissage automatique", "apprentissage profond",
    "détection de fraude", "surveillance des transactions", "évaluation des risques", "conformité", "enquête",
})

_FR_ACTION_VERBS = frozenset({
    "développer", "construire", "créer", "concevoir", "implémenter", "diriger", "gérer", "superviser",
    "analyser", "enquêter", "rechercher", "évaluer", "surveiller", "détecter", "identifier",
    "collaborer", "partenariat", "coordonner", "communiquer", "présenter", "rapporter", "documenter",
    "optimiser", "améliorer", "rationaliser", "automatiser", "scaler", "déployer", "maintenir",
    "soutenir", "résoudre", "dépanner", "déboguer", "tester", "valider", "vérifier", "auditer",
    "négocier", "récupérer", "recueillir", "traiter", "exécuter", "livrer", "piloter", "permettre",
})

_REQUIRED_PATTERNS = [
    (re.compile(r"\b(?:required|require|must have|mandatory|essential)[:\s]+([^.]+)", re.IGNORECASE), "required"),
    (re.compile(r"\b(?:preferred|nice to have|desired|bonus|asset)[:\s]+([^.]+)", re.IGNORECASE), "preferred"),
]

_FR_REQUIRED_PATTERNS = [
    (re.compile(r"\b(?:requis|requise|obligatoire|essentiel|indispensable)[:\s]+([^.]+)", re.IGNORECASE), "required"),
    (re.compile(r"\b(?:préféré|souhaité|atout|bonus|apprécié)[:\s]+([^.]+)", re.IGNORECASE), "preferred"),
]


def _extract_from_patterns(text: str, patterns: list[tuple[re.Pattern, str]]) -> tuple[list[str], list[str]]:
    required = []
    preferred = []
    for pattern, kind in patterns:
        for match in pattern.finditer(text):
            segment = match.group(1)
            skills = _extract_skills_from_segment(segment)
            if kind == "required":
                required.extend(skills)
            else:
                preferred.extend(skills)
    return required, preferred


def _extract_skills_from_segment(text: str) -> list[str]:
    found = []
    text_lower = text.lower()
    vocab = _SKILL_VOCAB | _FR_SKILL_VOCAB
    for skill in vocab:
        if skill in text_lower:
            # Preserve original casing for known skills
            if skill == "python":
                found.append("Python")
            elif skill == "sql":
                found.append("SQL")
            elif skill == "aml":
                found.append("AML")
            elif skill == "kyc":
                found.append("KYC")
            elif skill == "cams":
                found.append("CAMS")
            elif skill == "actimize":
                found.append("Actimize")
            elif skill == "tableau":
                found.append("Tableau")
            elif skill == "lba":
                found.append("LBA")
            else:
                found.append(skill)
    return found


def _extract_all_skills(text: str, locale: str) -> list[str]:
    vocab = _SKILL_VOCAB if locale == "en" else (_SKILL_VOCAB | _FR_SKILL_VOCAB)
    found = []
    text_lower = text.lower()
    for skill in vocab:
        if skill in text_lower:
            if skill == "python":
                found.append("Python")
            elif skill == "sql":
                found.append("SQL")
            elif skill == "aml":
                found.append("AML")
            elif skill == "kyc":
                found.append("KYC")
            elif skill == "cams":
                found.append("CAMS")
            elif skill == "actimize":
                found.append("Actimize")
            elif skill == "tableau":
                found.append("Tableau")
            elif skill == "lba":
                found.append("LBA")
            else:
                found.append(skill)
    return found


def _extract_tools(text: str, locale: str) -> list[str]:
    tool_vocab = frozenset({
        "actimize", "mantas", "featurespace", "sentinel", "splunk", "tableau", "powerbi", "looker",
        "jira", "confluence", "servicenow", "zendesk", "hubspot", "workday", "quickbooks",
        "salesforce", "sap", "oracle", "git", "github", "gitlab", "jenkins", "ansible", "terraform",
        "docker", "kubernetes", "aws", "azure", "gcp", "linux", "excel", "vba", "figma",
    })
    found = []
    text_lower = text.lower()
    for tool in tool_vocab:
        if tool in text_lower:
            if tool == "actimize":
                found.append("Actimize")
            elif tool == "tableau":
                found.append("Tableau")
            elif tool == "powerbi":
                found.append("PowerBI")
            elif tool == "looker":
                found.append("Looker")
            elif tool == "jira":
                found.append("Jira")
            elif tool == "servicenow":
                found.append("ServiceNow")
            elif tool == "zendesk":
                found.append("Zendesk")
            elif tool == "hubspot":
                found.append("HubSpot")
            elif tool == "workday":
                found.append("Workday")
            elif tool == "quickbooks":
                found.append("QuickBooks")
            elif tool == "salesforce":
                found.append("Salesforce")
            elif tool == "sap":
                found.append("SAP")
            elif tool == "oracle":
                found.append("Oracle")
            elif tool == "github":
                found.append("GitHub")
            elif tool == "gitlab":
                found.append("GitLab")
            elif tool == "jenkins":
                found.append("Jenkins")
            elif tool == "ansible":
                found.append("Ansible")
            elif tool == "terraform":
                found.append("Terraform")
            elif tool == "docker":
                found.append("Docker")
            elif tool == "kubernetes":
                found.append("Kubernetes")
            elif tool == "aws":
                found.append("AWS")
            elif tool == "azure":
                found.append("Azure")
            elif tool == "gcp":
                found.append("GCP")
            elif tool == "linux":
                found.append("Linux")
            elif tool == "excel":
                found.append("Excel")
            elif tool == "figma":
                found.append("Figma")
            else:
                found.append(tool)
    return found


def _extract_action_verbs(text: str, locale: str) -> list[str]:
    verbs = _ACTION_VERBS if locale == "en" else (_ACTION_VERBS | _FR_ACTION_VERBS)
    found = []
    text_lower = text.lower()
    for verb in verbs:
        if verb in text_lower:
            found.append(verb)
    return found


def _extract_domain_terms(text: str, locale: str) -> list[str]:
    domain_vocab = frozenset({
        "aml", "kyc", "cdd", "edd", "sanctions", "ofac", "fintrac", "pci", "pci-dss", "sox", "gdpr", "hipaa",
        "fraud detection", "transaction monitoring", "risk assessment", "compliance", "investigation",
        "chargebacks", "chargeback", "underwriting", "collections", "accounting", "auditing", "audit",
        "forensics", "statistics", "modeling", "modelling", "machine learning", "deep learning",
        "lba", "blanchiment", "réglementation", "conformité", "enquête",
    })
    found = []
    text_lower = text.lower()
    for term in domain_vocab:
        if term in text_lower:
            found.append(term)
    return found


def extract_jd_keywords(job_title: str, job_description: str, locale: str = "en") -> JDKeywordProfile:
    """Deterministically extract keywords from job title and description."""
    full_text = f"{job_title}\n{job_description}"

    # Extract from explicit required/preferred sections
    patterns = _REQUIRED_PATTERNS if locale == "en" else _FR_REQUIRED_PATTERNS
    required_from_patterns, preferred_from_patterns = _extract_from_patterns(full_text, patterns)

    # Also extract skills from the first sentence (before any Required:/Requis: marker)
    # as these are typically core requirements
    first_sentence_end = full_text.find(".")
    if first_sentence_end == -1:
        first_sentence_end = len(full_text)
    first_sentence = full_text[:first_sentence_end]
    first_sentence_skills = _extract_all_skills(first_sentence, locale)

    # Extract all skills from full text
    all_skills = _extract_all_skills(full_text, locale)

    # Combine and deduplicate
    # First sentence skills are treated as required
    required_set = set(required_from_patterns) | set(first_sentence_skills) | (set(all_skills) & set(required_from_patterns))
    preferred_set = set(preferred_from_patterns) | (set(all_skills) - required_set)

    # If no explicit patterns matched, use heuristics: first half = required, second = preferred
    if not required_from_patterns and not preferred_from_patterns:
        mid = len(all_skills) // 2
        required_set = set(all_skills[:mid]) if mid > 0 else set(all_skills)
        preferred_set = set(all_skills[mid:])

    tools = _extract_tools(full_text, locale)
    action_verbs = _extract_action_verbs(full_text, locale)
    domain_terms = _extract_domain_terms(full_text, locale)

    return JDKeywordProfile(
        required_skills=tuple(sorted(required_set)),
        preferred_skills=tuple(sorted(preferred_set)),
        domain_terms=tuple(sorted(set(domain_terms))),
        tools=tuple(sorted(set(tools))),
        action_verbs=tuple(sorted(set(action_verbs))),
    )


# ------------------------------------------------------------ coverage computation

def _resume_keywords(resume_doc: dict[str, Any]) -> set[str]:
    """Extract all keywords present in a resume document."""
    keywords = set()
    # Skills
    for skill in resume_doc.get("skills", []):
        keywords.add(skill["text"].lower())
    # Experience bullets
    for exp in resume_doc.get("experience", []):
        for bullet in exp.get("bullets", []):
            keywords.update(_keywords(bullet["text"]))
    # Projects
    for proj in resume_doc.get("projects", []):
        for bullet in proj.get("bullets", []):
            keywords.update(_keywords(bullet["text"]))
    # Certifications
    for cert in resume_doc.get("certifications", []):
        keywords.update(_keywords(cert["text"]))
    return keywords


def _profile_verified_skills(profile: VerifiedProfile) -> set[str]:
    """Get all verified skill names from profile."""
    skills = set()
    for fact in profile.of("skill"):
        skills.add(fact.data["name"].lower())
        for alias in fact.data.get("aliases", []):
            skills.add(alias.lower())
    return skills


def compute_keyword_coverage(resume_doc: dict[str, Any], jd_profile: JDKeywordProfile) -> KeywordCoverageReport:
    """Calculate keyword coverage between resume and JD profile."""
    resume_kws = _resume_keywords(resume_doc)
    # Normalize JD keywords to lowercase for comparison
    jd_all_lower = {kw.lower() for kw in jd_profile.all_keywords}

    matched = []
    unverified = []

    for kw in jd_profile.all_keywords:
        if kw.lower() in resume_kws:
            matched.append(kw)
        else:
            unverified.append(kw)

    # Missing verified: skills in profile but not highlighted in resume
    # This is a placeholder - would need profile context to compute accurately
    missing_verified = []

    coverage_score = len(matched) / max(1, len(jd_all_lower))

    return KeywordCoverageReport(
        matched_keywords=tuple(sorted(matched)),
        missing_verified_keywords=sorted(missing_verified),
        unverified_jd_keywords=tuple(sorted(unverified)),
        coverage_score=coverage_score,
    )


# ------------------------------------------------------------ resume tailoring

def _select_relevant_bullets(profile: VerifiedProfile, job: JobContext, jd_profile: JDKeywordProfile) -> dict[str, list[dict[str, Any]]]:
    """Re-rank bullets by relevance to JD keywords."""
    from app.materials import matched_skills

    matched_skills(profile, job)
    # Score all achievements against JD keywords
    all_achievements = []
    for emp in profile.of("employment"):
        all_achievements.extend(profile.achievements_for(emp.key))
    for proj in profile.of("project"):
        all_achievements.extend(profile.achievements_for(proj.key))

    jd_kws = {kw.lower() for kw in jd_profile.all_keywords}

    scored_bullets = []
    for fact in all_achievements:
        text = fact.data["text"].lower()
        score = sum(1 for kw in jd_kws if kw in text)
        score += len(_keywords(fact.data["text"]) & jd_kws) * 2
        if score > 0:
            scored_bullets.append((score, fact))

    scored_bullets.sort(key=lambda x: -x[0])

    # Group by parent employment/project
    by_parent: dict[str, list[dict[str, Any]]] = {}
    for score, fact in scored_bullets:
        parent_key = fact.data.get("employment") or fact.data.get("project") or "other"
        if parent_key not in by_parent:
            by_parent[parent_key] = []
        if len(by_parent[parent_key]) < 4:  # MAX_BULLETS_PER_ROLE
            by_parent[parent_key].append({"text": fact.data["text"], "fact": fact.key, "score": score})

    return by_parent


def tailor_resume_for_job(
    profile: VerifiedProfile,
    job: JobContext,
    llm_client: LLMClient | None = None,
) -> TailoredMaterialBundle:
    """Tailor resume for a specific job using JD keyword matching."""
    # Build baseline resume
    base_resume = build_resume(profile, job)
    jd_profile = extract_jd_keywords(job.title, job.description, locale="en")
    coverage_before = compute_keyword_coverage(base_resume, jd_profile)

    # Re-rank bullets by relevance
    relevant_bullets = _select_relevant_bullets(profile, job, jd_profile)

    # Build tailored resume with re-ranked bullets
    tailored_resume = dict(base_resume)
    for exp in tailored_resume["experience"]:
        parent_key = exp["fact"]
        if parent_key in relevant_bullets:
            exp["bullets"] = relevant_bullets[parent_key]

    for proj in tailored_resume["projects"]:
        parent_key = proj["fact"]
        if parent_key in relevant_bullets:
            proj["bullets"] = relevant_bullets[parent_key]

    # Optional LLM rewording with truth guard audit
    if llm_client is not None:
        reworded_resume, llm_report = reword_resume(tailored_resume, profile, llm_client)
        if llm_report.get("status") == "accepted":
            tailored_resume = reworded_resume
            truth_guard_report = llm_report
        else:
            truth_guard_report = llm_report
    else:
        truth_guard_report = {"status": "disabled"}

    # Final truth guard check
    violations = check_resume(tailored_resume, profile)
    if violations:
        # Rollback to deterministic if any violation
        truth_guard_report = {"status": "rejected", "violations": violations[:20]}
        tailored_resume = base_resume  # Fallback to original

    coverage_after = compute_keyword_coverage(tailored_resume, jd_profile)

    # Collect evidence fact IDs
    evidence_facts = set()
    for exp in tailored_resume["experience"]:
        evidence_facts.add(exp["fact"])
        for bullet in exp["bullets"]:
            evidence_facts.add(bullet["fact"])
    for proj in tailored_resume["projects"]:
        evidence_facts.add(proj["fact"])
        for bullet in proj["bullets"]:
            evidence_facts.add(bullet["fact"])
    for skill in tailored_resume["skills"]:
        evidence_facts.add(skill["fact"])
    for cert in tailored_resume["certifications"]:
        evidence_facts.add(cert["fact"])
    for lang in tailored_resume["languages"]:
        evidence_facts.add(lang["fact"])
    for edu in tailored_resume["education"]:
        evidence_facts.add(edu["fact"])
    if tailored_resume.get("summary"):
        evidence_facts.add(tailored_resume["summary"]["fact"])
    for contact in tailored_resume["contact"]:
        evidence_facts.add(contact["fact"])

    return TailoredMaterialBundle(
        resume_doc=tailored_resume,
        cover_letter_doc=None,
        keyword_coverage_before=coverage_before,
        keyword_coverage_after=coverage_after,
        evidence_fact_ids=tuple(sorted(evidence_facts)),
        truth_guard_report=truth_guard_report,
    )


# ------------------------------------------------------------ cover letter tailoring

def _detect_locale(text: str) -> str:
    """Detect if text is primarily French or English."""
    fr_indicators = ["nous recherchons", "vous développerez", "enquête", "conformité", "expérience en", "analyste", "poste"]
    en_indicators = ["we are seeking", "you will", "investigation", "compliance", "experience in", "analyst", "position"]
    text_lower = text.lower()
    fr_count = sum(1 for ind in fr_indicators if ind in text_lower)
    en_count = sum(1 for ind in en_indicators if ind in text_lower)
    return "fr" if fr_count > en_count else "en"


def _build_cover_letter_fr(profile: VerifiedProfile, job: JobContext, resume: dict[str, Any]) -> dict[str, Any]:
    """Build a French cover letter from resume."""
    target = f"le poste de {job.title}" + (f" chez {job.company}" if job.company else "")
    paragraphs: list[dict[str, Any]] = []
    opening = f"Je poste pour {target}."
    summary = resume.get("summary")
    paragraphs.append({"text": f"{opening} {summary['text']}" if summary else opening,
                       "facts": [summary["fact"]] if summary else []})

    # Experience paragraphs
    for entry in resume["experience"][:2]:
        bullets = entry["bullets"][:2]
        if not bullets:
            continue
        verb = "comprend" if entry.get("current") else "comprenait"
        dates = entry["dates"].replace("Present", "présent")
        intro = f"En tant que {entry['title']} chez {entry['employer']} ({dates}), mon travail {verb} les éléments suivants."
        text = " ".join([intro, *[_sentence(bullet["text"]) for bullet in bullets]])
        paragraphs.append({"text": text, "facts": [entry["fact"], *[bullet["fact"] for bullet in bullets]]})

    matched = [item for item in resume["skills"] if item["matched"]][:5]
    if matched:
        paragraphs.append({
            "text": f"Les exigences de l'annonce correspondent à plusieurs de mes compétences clés : {_human_list([item['text'] for item in matched])}.",
            "facts": [item["fact"] for item in matched],
        })
    education = resume["education"][:1]
    if education:
        entry = education[0]
        field = f" en {entry['field_of_study']}" if entry.get("field_of_study") else ""
        paragraphs.append({"text": f"Je détiens un {entry['degree']}{field} de {entry['institution']}.", "facts": [entry["fact"]]})
    paragraphs.append({"text": f"Merci de considérer ma candidature. Je serais ravi de discuter de {target}.", "facts": []})
    contact = [item for item in resume["contact"] if item["fact"].endswith((":email", ":phone"))]
    return {
        "kind": "cover_letter",
        "name": resume["name"],
        "greeting": f"Madame, Monsieur l'équipe de recrutement de {job.company}," if job.company else "Madame, Monsieur l'équipe de recrutement,",
        "paragraphs": paragraphs,
        "closing": "Cordialement,",
        "signature": [resume["name"], *[item["text"] for item in contact]],
        "job": {"title": job.title, "company": job.company},
    }


def tailor_cover_letter_for_job(
    profile: VerifiedProfile,
    job: JobContext,
    keyword_report: KeywordCoverageReport,
    llm_client: LLMClient | None = None,
) -> dict[str, Any]:
    """Generate tailored cover letter referencing top matched achievements."""
    # Detect locale from job description
    locale = _detect_locale(job.description)

    # Build base resume for reference
    base_resume = build_resume(profile, job)

    # Build base cover letter in appropriate language
    if locale == "fr":
        base_cover = _build_cover_letter_fr(profile, job, base_resume)
    else:
        base_cover = build_cover_letter(profile, job, base_resume)

    # Enhance with keyword-matched achievements
    matched_skills = [item["text"] for item in base_resume["skills"] if item["matched"]][:5]

    # Find top achievements that match JD keywords
    jd_keywords = set(keyword_report.matched_keywords)
    top_achievements = []
    for exp in base_resume["experience"]:
        for bullet in exp["bullets"]:
            bullet_kws = _keywords(bullet["text"])
            overlap = len(bullet_kws & jd_keywords)
            if overlap > 0:
                top_achievements.append((overlap, bullet["text"], exp["title"], exp["employer"], bullet["fact"]))

    top_achievements.sort(key=lambda x: -x[0])
    top_achievements = top_achievements[:3]

    # Build enhanced cover letter
    enhanced_paragraphs = list(base_cover["paragraphs"])

    # Insert achievement paragraph after experience paragraphs
    if top_achievements:
        ach_texts = []
        ach_facts = []
        for _, text, title, employer, fact_id in top_achievements:
            if locale == "fr":
                ach_texts.append(f"En tant que {title} chez {employer}, j'ai {text[0].lower()}{text[1:]}")
            else:
                ach_texts.append(f"As {title} at {employer}, I {text[0].lower()}{text[1:]}")
            ach_facts.append(fact_id)

        ach_paragraph = {
            "text": " ".join(ach_texts),
            "facts": ach_facts,
        }
        # Insert before the skills paragraph (typically second to last)
        insert_idx = len(enhanced_paragraphs) - 2 if len(enhanced_paragraphs) > 2 else len(enhanced_paragraphs)
        enhanced_paragraphs.insert(insert_idx, ach_paragraph)

    # Add matched skills reference
    if matched_skills:
        if locale == "fr":
            skills_text = f"Les exigences de votre annonce correspondent à mes compétences clés en {', '.join(matched_skills[:5])}."
        else:
            skills_text = f"The requirements in your posting align with my core competencies in {', '.join(matched_skills[:5])}."
        skills_paragraph = {
            "text": skills_text,
            "facts": [item["fact"] for item in base_resume["skills"] if item["matched"]][:5],
        }
        insert_idx = len(enhanced_paragraphs) - 1
        enhanced_paragraphs.insert(insert_idx, skills_paragraph)

    tailored_cover = dict(base_cover)
    tailored_cover["paragraphs"] = enhanced_paragraphs

    # Optional LLM rewording with truth guard
    if llm_client is not None:
        reworded_cover, llm_report = reword_cover_letter(
            tailored_cover, profile, llm_client, job_description=job.description
        )
        if llm_report.get("status") == "accepted":
            tailored_cover = reworded_cover

    # Final truth guard check
    violations = check_cover_letter(tailored_cover, profile, job_description=job.description)
    if violations:
        # Rollback to base cover letter
        tailored_cover = base_cover

    return tailored_cover


# ------------------------------------------------------------ full bundle

def tailor_materials_for_job(
    profile: VerifiedProfile,
    job: JobContext,
    llm_client: LLMClient | None = None,
) -> TailoredMaterialBundle:
    """Convenience function to tailor both resume and cover letter."""
    resume_bundle = tailor_resume_for_job(profile, job, llm_client)
    extract_jd_keywords(job.title, job.description, locale="en")
    cover_letter = tailor_cover_letter_for_job(profile, job, resume_bundle.keyword_coverage_after, llm_client)

    return TailoredMaterialBundle(
        resume_doc=resume_bundle.resume_doc,
        cover_letter_doc=cover_letter,
        keyword_coverage_before=resume_bundle.keyword_coverage_before,
        keyword_coverage_after=resume_bundle.keyword_coverage_after,
        evidence_fact_ids=resume_bundle.evidence_fact_ids,
        truth_guard_report=resume_bundle.truth_guard_report,
    )
