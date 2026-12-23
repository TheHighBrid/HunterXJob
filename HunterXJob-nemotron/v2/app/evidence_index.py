"""Local evidence index from the candidate-approved résumé and profile.

Stores verified job families, dated roles, skills, achievements, seniority,
examples, and language evidence. Uses redacted snippets and source fact IDs
for ranking and writing. Requires approval for new metrics, qualifications,
certifications, titles, dates, eligibility, and claims.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.profile import VerifiedProfile

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_MONTH_RE = re.compile(r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}\b|\d{4}-\d{2}", re.IGNORECASE)


@dataclass(slots=True)
class RoleEvidence:
    """One dated role with verified facts."""
    employer: str
    title: str
    location: str | None
    start: str | None
    end: str | None
    is_current: bool
    years: float
    achievements: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    source_fact_id: str | None = None


@dataclass(slots=True)
class LanguageEvidence:
    language: str
    proficiency: str | None
    source_fact_id: str | None = None


@dataclass(slots=True)
class CertificationEvidence:
    name: str
    level: str | None
    verified: bool
    source_fact_id: str | None = None


def _parse_role_bound(value: str | None, *, default_now: datetime | None = None) -> datetime | None:
    if not value:
        return default_now
    normalized = str(value).strip().lower()
    if normalized in {"present", "current", "now", "today"}:
        return default_now or datetime.now(UTC)
    if m := re.match(r"^(\d{4})[-/](\d{2})(?:[-/]\d{2})?$", normalized):
        try:
            return datetime(int(m.group(1)), int(m.group(2)), 1, tzinfo=UTC)
        except ValueError:
            return None
    if re.match(r"^\d{4}$", normalized):
        return datetime(int(normalized), 1, 1, tzinfo=UTC)
    month_match = _MONTH_RE.search(normalized)
    if month_match:
        for fmt in ("%b %Y", "%B %Y"):
            try:
                return datetime.strptime(month_match.group(0), fmt).replace(tzinfo=UTC)
            except ValueError:
                continue
    return None


def _merged_years(intervals: list[tuple[datetime, datetime]]) -> float:
    if not intervals:
        return 0.0
    ordered = sorted(intervals, key=lambda pair: pair[0])
    merged: list[tuple[datetime, datetime]] = [ordered[0]]
    for start, end in ordered[1:]:
        prev_start, prev_end = merged[-1]
        if start <= prev_end:
            merged[-1] = (prev_start, max(prev_end, end))
        else:
            merged.append((start, end))
    days = sum(max(0, (end - start).days) for start, end in merged)
    return round(days / 365.25, 2)


@dataclass(slots=True)
class EvidenceIndex:
    """Local evidence index built from verified profile facts.

    All entries trace back to source fact IDs. No inference, no LLM
    generation — only verified facts.
    """
    roles: list[RoleEvidence] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    certifications: list[CertificationEvidence] = field(default_factory=list)
    languages: list[LanguageEvidence] = field(default_factory=list)
    seniority_level: str = "mid"
    total_verified_years: float = 0.0
    domains: list[str] = field(default_factory=list)
    source_fact_ids: list[str] = field(default_factory=list)
    built_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    profile_sha256: str | None = None

    def years_in_domain(self, domain_terms: tuple[str, ...], *, now: datetime | None = None) -> float:
        """Estimate years of experience in a domain without double-counting overlaps."""
        ref_now = now or datetime.now(UTC)
        intervals: list[tuple[datetime, datetime]] = []
        for role in self.roles:
            role_text = f"{role.title} {role.employer} {' '.join(role.achievements)} {' '.join(role.skills)}".lower()
            if any(term.lower() in role_text for term in domain_terms):
                start = _parse_role_bound(role.start)
                end = _parse_role_bound(role.end, default_now=ref_now)
                if start and end and end >= start:
                    intervals.append((start, end))
        return _merged_years(intervals)

    def has_verified_credential(self, name: str) -> bool:
        """Return True if a certification with the given name is verified."""
        target = name.strip().lower()
        if not target:
            return False
        pat = re.compile(rf"(?<!\w){re.escape(target)}(?!\w)", re.IGNORECASE)
        return any(
            cert.verified and (cert.name.strip().lower() == target or bool(pat.search(cert.name)))
            for cert in self.certifications
        )

    def language_proficiency(self, language: str) -> str | None:
        """Return the verified proficiency for a language, or None."""
        for lang in self.languages:
            if lang.language.lower() == language.lower():
                return lang.proficiency
        return None

    def to_redacted_snippet(self, max_chars: int = 200) -> str:
        """Return a redacted summary snippet for ranking/display (no PII)."""
        parts = []
        for role in self.roles[:3]:
            parts.append(f"{role.title} at {role.employer} ({role.years:.1f} yrs)")
        for cert in self.certifications[:3]:
            if cert.verified:
                parts.append(f"cert: {cert.name}")
        for lang in self.languages[:3]:
            parts.append(f"{lang.language}: {lang.proficiency}")
        snippet = " | ".join(parts)
        return snippet[:max_chars]


def build_evidence_index(profile: VerifiedProfile, *, now: datetime | None = None) -> EvidenceIndex:
    """Build an EvidenceIndex from a VerifiedProfile.

    Only verified facts are included. Unverified résumé parse entries are
    excluded until the owner approves them.
    """
    ref_now = now or datetime.now(UTC)
    facts = profile.by_key()

    roles: list[RoleEvidence] = []
    skills: list[str] = []
    certifications: list[CertificationEvidence] = []
    languages: list[LanguageEvidence] = []
    domains: set[str] = set()
    source_fact_ids: list[str] = []
    role_intervals: list[tuple[datetime, datetime]] = []

    for fact in facts.values():
        if getattr(fact, "verified", True) is False:
            continue
        source_fact_ids.append(fact.key)
        category = fact.category
        data = fact.data

        if category == "employment":
            start = data.get("start")
            end = data.get("end")
            years = 0.0
            s_dt = _parse_role_bound(start)
            e_dt = _parse_role_bound(end, default_now=ref_now)
            if s_dt and e_dt and e_dt >= s_dt:
                years = (e_dt - s_dt).days / 365.25
                role_intervals.append((s_dt, e_dt))
            is_current = (not end) or str(end).strip().lower() in {"present", "current", "now", "today"}
            linked_achievements = []
            linked_skills = list(data.get("skills", []) or [])
            for ach in profile.achievements_for(fact.key):
                text = str(ach.data.get("text", "")).strip()
                if text:
                    linked_achievements.append(text)
                for sk in ach.data.get("skills", []) or []:
                    if sk not in linked_skills:
                        linked_skills.append(sk)
            raw_achievements = list(data.get("achievements", []) or [])
            achievements = raw_achievements + [a for a in linked_achievements if a not in raw_achievements]
            roles.append(RoleEvidence(
                employer=data.get("employer", ""),
                title=data.get("title", ""),
                location=data.get("location"),
                start=start,
                end=end,
                is_current=is_current,
                years=round(years, 2),
                achievements=achievements,
                skills=linked_skills,
                source_fact_id=fact.key,
            ))
            domains.add(data.get("employer", "").lower())
            for skill in linked_skills:
                if skill not in skills:
                    skills.append(skill)

        elif category == "certification":
            certifications.append(CertificationEvidence(
                name=data.get("name", ""),
                level=data.get("level") or data.get("issuer"),
                verified=True,
                source_fact_id=fact.key,
            ))
            domains.add(data.get("name", "").lower())

        elif category == "language":
            languages.append(LanguageEvidence(
                language=data.get("name") or data.get("language", ""),
                proficiency=data.get("proficiency") or data.get("level"),
                source_fact_id=fact.key,
            ))

        elif category == "skill":
            skill_name = data.get("name") or data.get("skill", "")
            if skill_name and skill_name not in skills:
                skills.append(skill_name)

    # Detect financial/fraud domain from roles and skills (EN & FR)
    all_text = " ".join(
        f"{r.title} {r.employer} {' '.join(r.achievements)} {' '.join(r.skills)}"
        for r in roles
    ).lower()
    domain_aliases: dict[str, tuple[str, ...]] = {
        "fraud": ("fraud", "fraude"),
        "dispute": ("dispute", "litige", "contestation"),
        "chargeback": ("chargeback", "rétrofacturation"),
        "collections": ("collections", "recouvrement"),
        "aml": ("aml", "lba", "lcb", "blanchiment"),
        "kyc": ("kyc", "connaissance du client"),
        "payments": ("payments", "payment", "paiement", "paiements"),
        "banking": ("banking", "bank", "banque", "bancaire"),
        "risk": ("risk", "risque"),
        "compliance": ("compliance", "conformité"),
        "investigation": ("investigation", "enquête"),
        "underwriting": ("underwriting", "souscription"),
        "credit": ("credit", "crédit"),
        "operations": ("operations", "opérations"),
    }
    for canonical, terms in domain_aliases.items():
        if any(term in all_text for term in terms):
            domains.add(canonical)

    total_years = _merged_years(role_intervals)
    # Determine seniority level from verified role titles (never achievement text)
    title_text = " ".join(r.title for r in roles).lower()
    if re.search(r"\b(?:director|vp|vice\s+president|head\s+of|directeur|chef\s+de\s+service)\b", title_text):
        seniority_level = "senior"
    elif re.search(r"\b(?:manager|lead|senior|sr\.?|principal|gestionnaire|chef)\b", title_text):
        seniority_level = "mid_senior"
    elif total_years >= 5:
        seniority_level = "mid"
    else:
        seniority_level = "junior"

    return EvidenceIndex(
        roles=roles,
        skills=skills,
        certifications=certifications,
        languages=languages,
        seniority_level=seniority_level,
        total_verified_years=total_years,
        domains=sorted(domains),
        source_fact_ids=source_fact_ids,
        profile_sha256=getattr(profile, "sha256", None) or getattr(profile, "content_sha256", None),
    )


def compute_domain_years(index: EvidenceIndex, domain: str, *, now: datetime | None = None) -> float:
    """Convenience: years of verified experience in a domain."""
    domain_terms = {
        "fraud": ("fraud", "fraude", "fincrime", "financial crime", "crime financier", "criminalité financière", "trust & safety"),
        "disputes": ("dispute", "chargeback", "chargebacks", "claims", "rétrofacturation", "contestation", "litige"),
        "collections": ("collection", "recovery", "accounts receivable", "delinquency", "recouvrement"),
        "aml": ("aml", "kyc", "kyb", "edd", "cdd", "sanctions", "lba", "lcb", "blanchiment"),
        "payments": ("payments", "payment operations", "card", "transaction", "paiement", "paiements", "cartes"),
        "banking": ("banking", "bank", "financial", "fintech", "banque", "bancaire", "financier"),
        "risk": ("risk", "risk operations", "risk management", "risque", "risques"),
        "compliance": ("compliance", "regulatory", "governance", "conformité", "réglementaire"),
    }.get(domain, (domain,))
    return index.years_in_domain(tuple(domain_terms), now=now)
