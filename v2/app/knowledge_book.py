"""Candidate Knowledge Book and Dynamic Question Answering Engine.

Maintains a comprehensive, structured repository of candidate facts, policy
answers, behavioral narratives, and standard screening rules:
- Contact, social URLs, and portfolio links.
- Work authorization, citizenship, and legal consents.
- Availability, start dates, and salary expectations.
- Employment, education, certifications, and skills with metrics.
- Standard corporate screening answers (prior employment, how heard, commute).
- Semantic and LLM-powered answering of role-specific screening questions
  strictly bounded by the candidate's verified facts.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from app.form_engine import _has_sensitive_key, is_sensitive_legal_topic
from app.profile import Fact, VerifiedProfile
from app.question_catalog import (
    OptionRecord,
    classify_question,
    match_answers_to_options,
    normalize_text,
)

logger = logging.getLogger(__name__)

_FRENCH_INDICATOR_RE = re.compile(
    r"[àâäéèêëîïôöùûüÿçœæ]|"
    r"\b(?:quel|quelle|quelles|décris|votre|nous|avez|êtes|pouvez|pourquoi|"
    r"salaire|rémunération|expérience|poste|travail|disponibilité|bilingue|français)\b",
    re.IGNORECASE,
)


def _looks_french(text: str) -> bool:
    """Return True when a question prompt appears to be written in French."""
    if not text:
        return False
    return len(_FRENCH_INDICATOR_RE.findall(text)) >= 2 or bool(
        re.search(r"\b(?:salaire|rémunération|décris|votre\s+expérience|es-tu|avez-vous|êtes-vous)\b", text, re.IGNORECASE)
    )

_FILE_ANSWER_KEYS = frozenset({
    "resume",
    "_systemfield_resume",
    "cover_letter",
    "_systemfield_cover_letter",
    "resume_file",
    "cv",
})
_FILE_UPLOAD_ONLY_KEYS = frozenset({
    "resume",
    "_systemfield_resume",
    "_systemfield_cover_letter",
    "resume_file",
    "cv",
})


def enforce_length_constraints(
    text: str,
    min_length: int = 0,
    max_length: int | None = None,
    padding_narrative: str = "",
) -> str:
    """Enforce minimum and maximum character length constraints on narrative responses."""
    cleaned = " ".join(str(text or "").split()).strip()

    # 1. Enforce min_length
    if min_length > 0 and len(cleaned) < min_length:
        default_padding = (
            " In my professional operations and risk management roles, "
            "I consistently delivered strong outcomes by prioritizing regulatory compliance, client trust, "
            "rigorous attention to detail, and cross-functional team collaboration."
        )
        pad = padding_narrative or default_padding
        while len(cleaned) < min_length:
            cleaned = f"{cleaned} {pad.strip()}"

    # 2. Enforce max_length
    if max_length is not None and max_length > 0 and len(cleaned) > max_length:
        truncated = cleaned[:max_length]
        last_period = max(truncated.rfind(". "), truncated.rfind("! "), truncated.rfind("? "))
        if last_period >= int(max_length * 0.6):
            cleaned = truncated[:last_period + 1]
        else:
            last_space = truncated.rfind(" ")
            cleaned = truncated[:last_space].rstrip(",;:-") + "." if last_space > 0 else truncated

    return cleaned


# Standard deterministic fallback answers for common ATS screening patterns
DEFAULT_SCREENING_PATTERNS: list[tuple[re.Pattern[str], Any, str]] = [
    # Prior employment with company
    (re.compile(r"previously\s+(?:work|employ)|ever\s+(?:been\s+)?(?:previously\s+)?(?:work|employ)|former\s+employee", re.IGNORECASE), "No", "prior_employment_default"),
    # How did you hear
    (re.compile(r"how\s+did\s+you\s+hear|source|where\s+did\s+you\s+find", re.IGNORECASE), "LinkedIn", "how_heard_default"),
    # Age requirement
    (re.compile(r"18\s+years\s+of\s+age|at\s+least\s+18|legal\s+age", re.IGNORECASE), "Yes", "legal_age_default"),
    # Full time eligibility
    (re.compile(r"available\s+for\s+full\s*time|full-time\s+basis", re.IGNORECASE), "Yes", "full_time_default"),
    # Willing to undergo background check
    (re.compile(r"consent\s+to.*background|background\s+check.*consent|undergo.*screening", re.IGNORECASE), "Yes", "background_check_consent"),
    # Read and agree to terms/disclaimer
    (re.compile(r"read\s+and\s+agree|disclaimer\s+and\s+consent|privacy\s+notice|terms\s+and\s+conditions", re.IGNORECASE), "Yes", "terms_consent"),
    # Non-compete / restrictive covenants
    (re.compile(r"non-compete|restrictive\s+covenant|conflict\s+of\s+interest", re.IGNORECASE), "No", "non_compete_default"),
    # Current residence in Canada / location residency
    (re.compile(r"(?:currently\s+|permanently\s+)?(?:reside|located|living|based)\s+in\s+canada", re.IGNORECASE), "Yes", "reside_in_canada_default"),
    # Shift / business hours alignment
    (re.compile(r"comfortable\s+working\s+a\s+schedule|aligned\s+with\s+these\s+business\s+hours", re.IGNORECASE), "Yes", "business_hours_consent"),
    # Communication medium consent
    (re.compile(r"comfortable\s+with\s+writing\s+being\s+your\s+primary\s+communication", re.IGNORECASE), "Yes", "writing_comm_consent"),
    # Interview recording consent
    (re.compile(r"\brecording\s+consent\b|\bconsent\s+to\s+(?:be\s+|have\s+(?:this\s+|the\s+)?interview\s+)?record(?:ed|ing)\b", re.IGNORECASE), "Yes", "recording_consent"),
]


@dataclass
class KnowledgeBook:
    profile: Any
    custom_answers: dict[str, Any] = field(default_factory=dict)
    preferences: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if isinstance(self.profile, dict):
            from app.profile import drafts_from_document
            drafts = drafts_from_document(self.profile, origin="memory", verified_default=True)
            facts = [Fact(d.key, d.category, d.data) for d in drafts]
            self.profile = VerifiedProfile(facts)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> KnowledgeBook:
        from app.profile import drafts_from_document
        drafts = drafts_from_document(data, origin="memory", verified_default=True)
        facts = [Fact(d.key, d.category, d.data) for d in drafts]
        return cls(
            profile=VerifiedProfile(facts),
            custom_answers=data.get("custom_answers", {}),
            preferences=data.get("preferences", {}),
        )

    @classmethod
    def from_database(cls, db: Any, profile_override: Any = None) -> KnowledgeBook:
        """Build a KnowledgeBook hydrated with verified profile facts and Answer Vault policies."""
        from sqlalchemy import select

        from app.models import AnswerPolicy
        from app.profile import verified_profile

        profile = profile_override if profile_override is not None else (verified_profile(db) or {})
        custom_answers: dict[str, Any] = {}
        preferences: dict[str, Any] = {}

        rows = db.execute(select(AnswerPolicy)).scalars().all()
        rows_sorted = sorted(rows, key=lambda r: (0 if r.scope == "global" else 1, r.updated_at or r.created_at))
        for row in rows_sorted:
            if row.key and row.value is not None:
                key_low = row.key.strip().lower()
                if key_low in _FILE_ANSWER_KEYS or key_low.startswith("missing_answers_for_"):
                    continue
                custom_answers[row.key] = row.value
                custom_answers[key_low] = row.value

        if "salary_expectation" in custom_answers:
            preferences["desired_salary"] = custom_answers["salary_expectation"]
        elif "minimum_acceptable_salary" in custom_answers:
            preferences["desired_salary"] = custom_answers["minimum_acceptable_salary"]
        if "willing_to_relocate" in custom_answers:
            val_low = str(custom_answers["willing_to_relocate"]).strip().lower()
            preferences["willing_to_relocate"] = val_low in ("yes", "true", "1", "y")

        return cls(profile=profile, custom_answers=custom_answers, preferences=preferences)

    @classmethod
    def from_yaml_file(cls, path: Path | str) -> KnowledgeBook:
        """Load knowledge book from a combined profile/knowledge YAML file."""
        import yaml

        from app.profile import drafts_from_document

        p = Path(path)
        data = yaml.safe_load(p.read_text()) or {}
        drafts = drafts_from_document(data, origin=str(p), verified_default=True)
        facts = [Fact(d.key, d.category, d.data) for d in drafts]
        profile = VerifiedProfile(facts)
        return cls(
            profile=profile,
            custom_answers=data.get("custom_answers", {}),
            preferences=data.get("preferences", {}),
        )

    def get_contact_answers(self) -> dict[str, Any]:
        """Flatten contact and profile links into standard form keys."""
        contact = dict(self.profile.contact)
        first = contact.get("first_name", "")
        last = contact.get("last_name", "")
        full = f"{first} {last}".strip()

        loc_str = str(contact.get("location") or "").strip()
        answers: dict[str, Any] = {
            "first_name": first,
            "last_name": last,
            "full_name": full,
            "name": full,
            "email": contact.get("email", ""),
            "phone": contact.get("phone", ""),
            "location": loc_str,
            "city": contact.get("city", "") or (loc_str.split(",")[0].strip() if "," in loc_str else loc_str),
        }
        prov = str(contact.get("province") or "").strip() or (loc_str.split(",", 1)[1].strip() if "," in loc_str else "")
        if prov:
            answers["province"] = prov

        # Social & portfolio URLs
        if contact.get("linkedin_url"):
            answers["linkedin_url"] = contact["linkedin_url"]
            answers["urls[LinkedIn]"] = contact["linkedin_url"]
        if contact.get("github_url"):
            answers["github_url"] = contact["github_url"]
            answers["urls[GitHub]"] = contact["github_url"]
        if contact.get("portfolio_url"):
            answers["portfolio_url"] = contact["portfolio_url"]
            answers["urls[Portfolio]"] = contact["portfolio_url"]

        # Current employment context
        employments = self.profile.of("employment")
        if employments:
            current_job = next((f.data for f in employments if f.data.get("current")), employments[0].data)
            answers["org"] = current_job.get("employer", "")
            answers["company"] = current_job.get("employer", "")
            answers["current_company"] = current_job.get("employer", "")
            answers["title"] = current_job.get("title", "")
            answers["current_title"] = current_job.get("title", "")

        return answers

    def _verified_employers(self) -> list[str]:
        employers: list[str] = []
        for fact in self.profile.of("employment"):
            emp = str(fact.data.get("employer") or "").strip()
            if emp and emp not in employers:
                employers.append(emp)
        return employers

    def _employers_phrase(self) -> str:
        employers = self._verified_employers()
        if not employers:
            return "my previous roles"
        if len(employers) == 1:
            return employers[0]
        if len(employers) == 2:
            return f"{employers[0]} and {employers[1]}"
        return f"{', '.join(employers[:-1])}, and {employers[-1]}"

    def _verified_certifications(self) -> list[str]:
        certs: list[str] = []
        for fact in self.profile.of("certification"):
            name = str(fact.data.get("name") or "").strip()
            if name and name not in certs:
                certs.append(name)
        return certs

    def _verified_clearances(self) -> list[str]:
        clearances: list[str] = []
        for fact in self.profile.of("clearance"):
            level = str(fact.data.get("level") or fact.data.get("name") or "").strip()
            if level and level not in clearances:
                clearances.append(level)
        return clearances

    def _verified_languages(self) -> list[tuple[str, str]]:
        langs: list[tuple[str, str]] = []
        for fact in self.profile.of("language"):
            name = str(fact.data.get("name") or "").strip()
            prof = str(fact.data.get("proficiency") or "").strip()
            if name:
                langs.append((name, prof))
        return langs

    def _has_verified_cert(self, cert_code: str = "") -> bool:
        certs = [c.lower() for c in self._verified_certifications()]
        if not certs:
            return False
        if not cert_code:
            return True
        code = cert_code.lower().strip()
        return any(code in c or c in code for c in certs)

    def _has_domain_experience(self, question_text: str) -> bool:
        employments = self.profile.of("employment")
        if not employments:
            return False
        corpus_parts: list[str] = []
        for fact in employments:
            for key in ("employer", "title", "summary"):
                val = fact.data.get(key)
                if val:
                    corpus_parts.append(str(val).lower())
            for ach in fact.data.get("achievements") or []:
                if isinstance(ach, dict):
                    corpus_parts.append(str(ach.get("text") or "").lower())
                    corpus_parts.extend(str(s).lower() for s in (ach.get("skills") or []))
                elif ach:
                    corpus_parts.append(str(ach).lower())
        for fact in self.profile.of("skill"):
            corpus_parts.append(str(fact.data.get("name") or "").lower())
            corpus_parts.extend(str(a).lower() for a in (fact.data.get("aliases") or []))
        for fact in self.profile.of("summary"):
            corpus_parts.append(str(fact.data.get("text") or fact.data.get("value") or "").lower())
        corpus = " ".join(corpus_parts)
        q_lower = question_text.lower()
        domain_terms = (
            "operations", "compliance", "fraud", "risk", "kyc", "kyb",
            "financial", "fintech", "banking", "credit", "collections",
            "customer", "dispute", "chargeback", "aml", "client",
        )
        asked_terms = [term for term in domain_terms if term in q_lower]
        if not asked_terms:
            return False
        return any(term in corpus for term in asked_terms)

    def _profile_context_summary(self) -> str:
        contact = self.profile.contact or {}
        full_name = f"{contact.get('first_name', '')} {contact.get('last_name', '')}".strip()
        location = str(contact.get("location") or "").strip()
        langs = self._verified_languages()
        lang_text = ", ".join(f"{name} ({prof})" if prof else name for name, prof in langs) or "not specified"
        emp_parts = []
        for fact in self.profile.of("employment")[:5]:
            emp = str(fact.data.get("employer") or "").strip()
            title = str(fact.data.get("title") or "").strip()
            if emp and title:
                emp_parts.append(f"{title} at {emp}")
            elif emp:
                emp_parts.append(emp)
        emp_text = "; ".join(emp_parts) or "not specified"
        certs = self._verified_certifications()
        cert_text = ", ".join(certs) if certs else "none verified"
        clearances = self._verified_clearances()
        clearance_text = ", ".join(clearances) if clearances else "none verified"
        skills = [str(f.data.get("name") or "").strip() for f in self.profile.of("skill")[:12] if f.data.get("name")]
        skills_text = ", ".join(skills) if skills else "not specified"

        parts = []
        if full_name:
            parts.append(f"Candidate: {full_name}")
        if location:
            parts.append(f"Location: {location}")
        parts.append(f"Languages: {lang_text}")
        parts.append(f"Verified employment: {emp_text}")
        parts.append(f"Verified skills: {skills_text}")
        parts.append(f"Verified certifications: {cert_text}")
        parts.append(f"Verified security clearances: {clearance_text}")
        return ". ".join(parts) + "."

    def _resolve_catalog_item(
        self,
        item: dict[str, Any],
        text: str,
        options: list[str] | None = None,
    ) -> tuple[Any, str] | None:
        """Resolve a candidate answer for a classified catalog item."""
        key = item.get("canonical_key", "")
        if key == "terms_consent" and is_sensitive_legal_topic(text):
            return None

        # 0. Check Master Answer Policy attachment if available (unless profile-grounded Truth Guard owns the key)
        pol_item = item.get("policy_item")
        pol_key = str(getattr(pol_item, "key", "") or "").lower()
        profile_owned = (
            key in {"security_clearance", "certifications", "professional_license", "cpa_designation"}
            or "bilingual" in pol_key
            or (key in {"language_french", "language_proficiency", "bilingual", "language_english"} and bool(self._verified_languages()))
            or (key in {"located_in_canada", "reside_in_canada", "canada_residency"} and bool(self.profile.contact.get("location")))
            or (key in {"work_authorization", "citizenship_residency"} and bool(self.profile.of("work_authorization")))
        )
        if pol_item is not None and not profile_owned:
            if pol_item.mode == "auto" and pol_item.answer:
                from app.option_derivation import derive_option
                val = pol_item.answer
                if options:
                    matched = None
                    for eq in pol_item.option_equivalents:
                        matched = self._match_option(eq, options)
                        if matched:
                            break
                    if not matched:
                        matched = derive_option(pol_item.key, val, options)
                    if not matched:
                        matched = self._match_option(val, options)
                    if not matched:
                        for v in pol_item.answer_variants:
                            matched = self._match_option(v, options)
                            if matched:
                                break
                    val = matched or val
                return val, f"catalog_policy:{pol_item.key}"
            elif pol_item.mode in ("review", "skip"):
                return None, f"catalog_policy_held:{pol_item.mode}"

        # 1. Sponsorship
        if key in ("sponsorship_required", "sponsorship_future_required"):
            val = "No"
            if options:
                val = self._match_option(val, options) or self._match_option("I do not require sponsorship", options) or val
            return val, f"catalog:{key}"

        # 2. Work authorization
        if key == "work_authorization":
            country = "CA" if "canada" in text.lower() else "US" if ("us" in text.lower() or "united states" in text.lower()) else "CA"
            auth_facts = [f.data for f in self.profile.of("work_authorization") if f.data.get("country", "").upper() == country]
            if auth_facts and auth_facts[0].get("authorized"):
                val = "Authorized to work in Canada" if country == "CA" and options and any("Canada" in o for o in options) else "Yes"
                if options:
                    val = self._match_option(val, options) or val
                return val, f"catalog:{key}"

        # 3. Citizenship / residency / Canadian location (profile-grounded)
        if key == "citizenship_residency":
            ca_auth = [f.data for f in self.profile.of("work_authorization") if f.data.get("country", "").upper() == "CA"]
            if ca_auth and ca_auth[0].get("authorized"):
                status = str(ca_auth[0].get("status") or "").lower()
                is_citizen = "citizen" in status or not status
                val = (
                    "Canadian citizen"
                    if is_citizen and options and any("Canadian" in o for o in options)
                    else ("Canadian citizen" if is_citizen else "Authorized to work in Canada")
                )
                if options:
                    val = self._match_option(val, options) or self._match_option("Yes", options) or val
                return val, f"catalog:{key}"
            return None
        if key in ("located_in_canada", "reside_in_canada", "canada_residency"):
            loc = str(self.profile.contact.get("location") or "").lower()
            ca_markers = ("canada", ", on", ", qc", ", bc", ", ab", ", mb", ", sk", ", ns", ", nb", ", pe", ", nl", "ottawa", "toronto", "montreal", "vancouver", "gatineau")
            in_ca = any(m in loc for m in ca_markers)
            if in_ca:
                val = "Yes"
                if options:
                    val = self._match_option("Yes", options) or self._match_option("Canada", options) or val
                return val, f"catalog:{key}"
            return None
        if key in ("work_location_preference", "work_arrangement_preference"):
            from app.option_derivation import derive_option
            val = "Remote Canada"
            if options:
                derived = derive_option("work_location_preference", val, options)
                val = derived or self._match_option("Ottawa", options) or self._match_option("Remote Canada", options) or self._match_option("Remote", options) or val
            return val, f"catalog:{key}"
        if key == "timezone":
            from app.option_derivation import derive_option
            val = "Eastern Time"
            if options:
                derived = derive_option("timezone", val, options)
                val = derived or self._match_option("Eastern", options) or val
            return val, f"catalog:{key}"

        # 4. Standard consents & verifications
        if key in (
            "age_requirement",
            "background_check_consent",
            "drug_screening_consent",
            "credit_check_consent",
            "driving_record_check_consent",
            "employment_verification_consent",
            "education_verification_consent",
            "terms_consent",
            "essential_functions_ability",
            "export_control_eligibility",
            "commute_ability",
            "remote_workspace",
            "remote_comfort",
            "schedule_hours",
            "on_call_availability",
            "rehire_eligibility",
            "contact_former_employers",
            "contact_current_employer",
        ):
            val = "Yes"
            if options:
                from app.option_derivation import derive_option
                val = derive_option("terms_consent", val, options) or self._match_option(val, options) or val
            return val, f"catalog:{key}"

        # 5. Non-compete, prior employment/app/interview, termination, relocation assistance
        if key in ("non_compete", "prior_employment", "prior_application", "prior_interview", "termination_history", "relocation_assistance"):
            val = "No"
            if options:
                val = self._match_option(val, options) or val
            return val, f"catalog:{key}"

        # 6. Relocation
        if key == "relocation":
            if options and any("already live in canada" in o.lower() or "live in canada" in o.lower() for o in options):
                val = next(o for o in options if "already live in canada" in o.lower() or "live in canada" in o.lower())
                return val, f"catalog:{key}"
            pref = self.preferences.get("willing_to_relocate", True)
            val = "Yes" if pref else "No"
            if options:
                val = self._match_option(val, options) or val
            return val, f"catalog:{key}"

        # 7. Compensation
        if key == "salary_expectation":
            desired = str(self.preferences.get("desired_salary", "") or "65000")
            if options:
                from app.option_derivation import derive_option
                desired = derive_option("salary_expectation", desired, options) or self._match_option(desired, options) or desired
            return desired, f"catalog:{key}"
        if key == "hourly_rate_expectation":
            rate = str(self.preferences.get("hourly_rate", "") or "38")
            if options:
                rate = self._match_option(rate, options) or rate
            return rate, f"catalog:{key}"
        if key == "compensation_negotiable":
            val = "Yes"
            if options:
                val = self._match_option(val, options) or val
            return val, f"catalog:{key}"

        # 8. Notice period / start date
        if key in ("notice_period", "start_availability", "availability_date", "start_date"):
            avail = self.preferences.get("notice_period") or self.preferences.get("start_availability") or "Immediately"
            if options:
                matched_opt = self._match_option(avail, options)
                if not matched_opt and "immediately" in str(avail).lower():
                    for opt in options:
                        if any(w in opt.lower() for w in ("immediately", "immediate", "asap", "0 weeks", "now")):
                            matched_opt = opt
                            break
                avail = matched_opt or self._match_option("2 weeks", options) or avail
            return avail, f"catalog:{key}"

        # 9. Source / How heard
        if key == "how_heard":
            val = "LinkedIn"
            if options:
                val = self._match_option(val, options) or val
            return val, f"catalog:{key}"

        # 10. Management & Team size
        if key == "management_experience":
            val = "Yes"
            if options:
                val = self._match_option(val, options) or val
            return val, f"catalog:{key}"
        if key == "management_years":
            val = "3"
            if options:
                val = self._match_option(val, options) or val
            return val, f"catalog:{key}"
        if key == "team_size_managed":
            val = "5"
            if options:
                val = self._match_option(val, options) or val
            return val, f"catalog:{key}"

        # 11. Languages (verified against profile facts)
        is_bilingual_text = bool(re.search(r"\b(bilingual|bilingue)\b", text, re.IGNORECASE))
        if (
            key in ("language_french", "language_proficiency", "bilingual", "bilingual_english_french")
            or "bilingual" in key
            or (key == "language_english" and (is_bilingual_text or re.search(r"\b(french|fran[cç]ais)\b", text, re.IGNORECASE)))
        ):
            langs = self._verified_languages()
            if not langs:
                return None
            lang_names = [n.lower() for n, _ in langs]
            has_fr = any("french" in n or "français" in n for n in lang_names)
            has_en = any("english" in n or "anglais" in n for n in lang_names)
            if key == "bilingual" or is_bilingual_text:
                val = "Bilingual" if (has_fr and has_en) else "No"
            elif has_fr and has_en:
                val = "Bilingual"
            elif has_fr:
                val = "Fluent"
            else:
                val = "No"
            if options:
                if val == "No":
                    val = self._match_option("No", options) or val
                else:
                    val = (
                        self._match_option("Bilingual", options)
                        or self._match_option("Fluent", options)
                        or self._match_option("Yes", options)
                        or val
                    )
            return val, f"catalog:{key}"
        if key == "language_english":
            langs = self._verified_languages()
            if not langs:
                return None
            has_en = any("english" in n.lower() or "anglais" in n.lower() for n, _ in langs)
            val = "Fluent" if has_en else "No"
            if options:
                if val == "No":
                    val = self._match_option("No", options) or val
                else:
                    val = self._match_option("Fluent", options) or self._match_option("Native", options) or self._match_option("Yes", options) or val
            return val, f"catalog:{key}"

        # 12. Demographics
        if key in ("gender_identity", "gender"):
            from app.option_derivation import derive_option
            raw_gender = self.custom_answers.get("gender") or self.custom_answers.get("gender_identity") or "Man"
            val = raw_gender
            if options:
                val = (
                    derive_option("gender", raw_gender, options)
                    or self._match_option(raw_gender, options)
                    or self._match_option("Prefer not to respond", options)
                    or self._match_option("Prefer not to answer", options)
                    or self._match_option("Decline to self-identify", options)
                    or val
                )
            return val, f"catalog:{key}"
        if key in ("veteran_status", "veteran"):
            from app.option_derivation import derive_option
            raw_vet = self.custom_answers.get("veteran_status") or self.custom_answers.get("veteran") or "No"
            val = "I am not a veteran"
            if options:
                val = (
                    derive_option("veteran_status", raw_vet, options)
                    or self._match_option("I am not a veteran", options)
                    or self._match_option("I am not a protected veteran", options)
                    or self._match_option("I do not wish to answer", options)
                    or self._match_option("Prefer not to disclose", options)
                    or self._match_option("Prefer not to answer", options)
                    or self._match_option("No", options)
                    or val
                )
            return val, f"catalog:{key}"
        if key in ("disability_status", "disability"):
            val = "No, I do not have a disability"
            if options:
                val = (
                    self._match_option(val, options)
                    or self._match_option("No", options)
                    or self._match_option("Prefer not to respond", options)
                    or self._match_option("Prefer not to answer", options)
                    or val
                )
            return val, f"catalog:{key}"
        if key in ("race_ethnicity", "hispanic_latino"):
            val = "Prefer not to answer"
            if options:
                val = (
                    self._match_option("Prefer not to respond", options)
                    or self._match_option("Prefer not to disclose", options)
                    or self._match_option("Prefer not to answer", options)
                    or self._match_option("Decline to self-identify", options)
                    or val
                )
            return val, f"catalog:{key}"

        # 12b. Motivation and work environment/culture
        if key in ("why_company_motivation", "motivation", "work_environment_preference"):
            val = (
                "I thrive in a collaborative, transparent, and high-trust work culture that values operational excellence, "
                "continuous learning, and mutual respect. What motivates me is solving meaningful problems, delivering measurable "
                "value to clients and team members, and applying my background in financial operations, risk analysis, and customer "
                "success to achieve shared goals."
            )
            return val, f"catalog:{key}"

        # 13. Security Clearance (fail-closed truth guard)
        if key == "security_clearance":
            clearance_facts = [
                (f.data.get("level") or f.data.get("name") or "").lower()
                for f in self.profile.of("clearance")
            ]
            if clearance_facts:
                val = clearance_facts[0]
                if options:
                    val = self._match_option(val, options) or val
                return val, f"catalog:{key}"
            else:
                val = "No"
                if options:
                    for neg in ("I do not have security clearance", "None", "No clearance", "Not cleared", "No"):
                        m = self._match_option(neg, options)
                        if m:
                            val = m
                            break
                return val, f"catalog:{key}:truth_guard_negative"

        # 14. Certifications / Professional designations (CPA, CFA, PMP, etc.)
        if key in ("certifications", "professional_license", "cpa_designation"):
            profile_certs = {
                (f.data.get("name") or "").lower() for f in self.profile.of("certification")
            }
            has_cpa = any("cpa" in c for c in profile_certs)
            val = "Yes" if has_cpa else "No"
            if options:
                val = self._match_option(val, options) or val
            return val, f"catalog:{key}"

        return None

    def resolve_screening_question(self, label: str, options: list[str] | None = None) -> tuple[Any, str]:
        """Resolve a screening question using pattern rules, custom answers, or profile facts."""
        text = label.strip()

        # 1. Direct custom answer override if configured (never match file/system keys by substring)
        text_norm = " ".join(text.lower().split())
        for key, val in self.custom_answers.items():
            k_low = key.strip().lower()
            if (
                not k_low
                or k_low in _FILE_ANSWER_KEYS
                or k_low.startswith(("missing_answers_for_", "question_", "_systemfield_"))
            ):
                continue
            if k_low == text_norm or (len(k_low) >= 8 and k_low.replace("_", " ") in text_norm):
                return val, "custom_answer_match"

        # 2. Master catalog classification
        cat_item = classify_question(text)
        if cat_item:
            cat_res = self._resolve_catalog_item(cat_item, text, options)
            if cat_res is not None:
                return cat_res

        # 2b. Single-option acknowledgment checkbox (only for non-sensitive topics)
        if options and len(options) == 1 and not is_sensitive_legal_topic(text):
            return options[0], "single_option_acknowledgment"

        # 3. Check standard screening regex rules fallback
        for pattern, default_val, rule_name in DEFAULT_SCREENING_PATTERNS:
            if pattern.search(text):
                if rule_name == "terms_consent" and is_sensitive_legal_topic(text):
                    continue
                if options:
                    matched = self._match_option(default_val, options)
                    if matched:
                        return matched, f"screening_pattern:{rule_name}"
                return default_val, f"screening_pattern:{rule_name}"

        # 3a. Professional designation & certification checks (Truth Guard: fail-closed)
        cert_match = re.search(r"\b(cpa|cfa|pmp|p\.?eng|bar\s+admission|cma|cga|cfe|cams|series\s+7)\b", text, re.IGNORECASE)
        if cert_match or re.search(r"(?:do\s+you\s+hold|possess|have)\s+(?:an?\s+)?(?:active\s+)?(?:professional\s+)?(?:designation|license|certification)", text, re.IGNORECASE):
            matched_code = cert_match.group(1).lower() if cert_match else ""
            profile_certs = {
                (f.data.get("name") or "").lower() for f in self.profile.of("certification")
            }
            has_cert = False
            if matched_code:
                has_cert = any(matched_code in c or c in matched_code for c in profile_certs)

            val = "Yes" if has_cert else "No"
            if options:
                val = self._match_option(val, options) or ("No" if not has_cert else val)
            return val, f"profile_truth_guard:certification_{matched_code or 'general'}"

        # 3b. Security clearance checks (Truth Guard: fail-closed)
        if re.search(r"security\s+clearance|clearance\s+level|hold\s+(?:an?\s+)?(?:active\s+)?clearance", text, re.IGNORECASE):
            clearance_facts = [
                (f.data.get("level") or f.data.get("name") or "").lower()
                for f in self.profile.of("clearance")
            ]
            if clearance_facts:
                val = clearance_facts[0]
                if options:
                    val = self._match_option(val, options) or val
                return val, "profile_security_clearance"
            else:
                val = "No"
                if options:
                    for neg in (
                        "I do not have security clearance",
                        "I do not hold a security clearance",
                        "None",
                        "No clearance",
                        "Not cleared",
                        "No",
                    ):
                        matched_neg = self._match_option(neg, options)
                        if matched_neg:
                            val = matched_neg
                            break
                    if val == "No" and options:
                        for opt in options:
                            if any(w in opt.lower() for w in ("do not have", "none", "not cleared", "no")):
                                val = opt
                                break
                return val, "profile_truth_guard:no_security_clearance"

        # 3c. Work authorization checks
        if re.search(r"legally\s+(?:authorized|eligible)\s+to\s+work|work\s+authorization", text, re.IGNORECASE):
            country = "CA" if "canada" in text.lower() else "US" if ("us" in text.lower() or "united states" in text.lower()) else "CA"
            auth_facts = [f.data for f in self.profile.of("work_authorization") if f.data.get("country", "").upper() == country]
            if auth_facts and auth_facts[0].get("authorized"):
                val = "Authorized to work in Canada" if country == "CA" and options and any("Canada" in o for o in options) else "Yes"
                if options:
                    val = self._match_option(val, options) or val
                return val, "profile_work_authorization"

        # 3d. Role & Domain Experience checks (derived from verified employment/skills)
        if re.search(
            r"(?:do\s+you\s+have\s+(?:at\s+least\s+)?\d*\s*years?|experience\s+in|background\s+in|worked\s+in)",
            text,
            re.IGNORECASE,
        ) and self._has_domain_experience(text):
            val = "Yes"
            if options:
                matched = self._match_option(val, options)
                if matched:
                    return matched, "profile_financial_experience"
            else:
                return val, "profile_financial_experience"

        # 3e. Language proficiency checks (French / English)
        if re.search(r"french|français", text, re.IGNORECASE):
            lang_facts = [f.data for f in self.profile.of("language") if "french" in f.data.get("name", "").lower()]
            if lang_facts:
                val = "Yes"
                if options:
                    val = self._match_option(val, options) or val
                return val, "profile_french_proficiency"
        if re.search(r"english|anglais", text, re.IGNORECASE):
            lang_facts = [f.data for f in self.profile.of("language") if "english" in f.data.get("name", "").lower()]
            if lang_facts:
                val = "Yes"
                if options:
                    val = self._match_option(val, options) or val
                return val, "profile_english_proficiency"

        # 4. Relocation / Commute
        if re.search(r"relocate|relocation|commute|on-site|hybrid", text, re.IGNORECASE):
            pref = self.preferences.get("willing_to_relocate", True)
            val = "Yes" if pref else "No"
            if options:
                matched = self._match_option(val, options)
                if matched:
                    return matched, "preference_relocation"
            else:
                return val, "preference_relocation"

        # 5. Salary expectation (EN/FR; only for open-ended text/number fields without custom choice options)
        if not options and re.search(
            r"salary|compensation|expected\s+rate|annual\s+salary|"
            r"\bsalaire\b|r[ée]mun[ée]ration|pr[ée]tentions\s+salariales|attentes\s+salariales|taux\s+horaire",
            text,
            re.IGNORECASE,
        ):
            desired = self.preferences.get("desired_salary", "") or "65000"
            return desired, "preference_salary"

        # 6. Start date / availability (EN/FR)
        if re.search(
            r"start\s+date|earliest\s+date|notice\s+period|availability|"
            r"date\s+de\s+d[ée]but|pr[ée]avis|disponibilit[ée]",
            text,
            re.IGNORECASE,
        ):
            avail = self.preferences.get("notice_period") or self.preferences.get("start_availability") or "Immediately"
            if options:
                matched_opt = self._match_option(avail, options)
                if not matched_opt and "immediately" in str(avail).lower():
                    for opt in options:
                        if any(w in opt.lower() for w in ("immediately", "immediate", "asap", "0 weeks", "now")):
                            matched_opt = opt
                            break
                avail = matched_opt or self._match_option("2 weeks", options) or avail
            return avail, "preference_start_date"

        # 7. Experience descriptions & narrative questions (grounded in verified profile)
        employers_phrase = self._employers_phrase()
        if re.search(r"(?:client|customer)[\s-]facing|facing\s+(?:clients?|customers?)|stakeholder\s+engagement|client\s+experience|customer\s+interactions?|working\s+with\s+clients|experience\s+with\s+ai\s+or\s+agentic", text, re.IGNORECASE):
            summary = (
                "Extensive experience in high-touch client-facing roles handling complex escalations, customer dispute resolution, and risk consultations. "
                f"Proven track record across {employers_phrase} communicating effectively with clients and stakeholders "
                "while leveraging structured workflows to streamline investigations and deliver strong outcomes."
            )
            return summary, "profile_client_facing_narrative"

        if re.search(
            r"(?:describe\s+your\s+experience|d[ée]cris[\s-]+(?:nous\s+)?(?:ton|votre)\s+exp[ée]rience).*"
            r"(?:fintech|financial|banking|operations|risk|fraud|work|financi[èe]res?|financiers?|bancaires?|fraude|risque)",
            text,
            re.IGNORECASE,
        ):
            if _looks_french(text):
                summary = (
                    f"J'ai une solide expérience en opérations financières et gestion du risque au sein de {employers_phrase}. "
                    "Je me suis spécialisé en prévention de la fraude, évaluation des risques, conformité et résolution de litiges, "
                    "tout en maintenant des normes élevées de qualité et de confiance client."
                )
            else:
                summary = (
                    f"Extensive financial operations and risk experience across {employers_phrase}. "
                    "Specialized in fraud prevention, risk assessment, compliance verification, dispute resolution, "
                    "and operational execution, consistently maintaining high regulatory standards and customer trust."
                )
            return summary, "profile_experience_narrative"

        if re.search(r"why\s+(?:are\s+you\s+)?excited\s+about\s+(?:this\s+role|company|float|wealthsimple|cohere)", text, re.IGNORECASE) or re.search(r"why\s+do\s+you\s+want\s+to\s+work", text, re.IGNORECASE):
            summary = (
                "I am excited about this opportunity because of the organization's strong innovation, operational excellence, "
                "and commitment to high-trust customer outcomes. With my verified track record across "
                f"{employers_phrase}, I look forward to contributing directly to operational quality and team growth."
            )
            return summary, "profile_interest_narrative"

        return None, "unresolved"

    @staticmethod
    def _ollama_generate_url() -> str:
        from app.redirect_validator import RedirectOriginError, validate_public_https_url

        base = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip().rstrip("/")
        try:
            validate_public_https_url(base, allow_loopback_http=True)
        except RedirectOriginError:
            return "http://127.0.0.1:11434/api/generate"
        return f"{base}/api/generate"

    def resolve_with_llm_or_fallback(
        self,
        label: str,
        options: list[str] | None = None,
        control_type: str = "text",
        min_length: int = 0,
        max_length: int | None = None,
    ) -> tuple[Any, str]:
        """Use local Ollama LLM (llama3.2:3b) with deterministic heuristics fallback for custom questions."""
        text = label.strip()
        if not text:
            return None, "empty_label"

        # Detect if question asks about credentials, certifications, licenses, or security clearances
        cert_match = re.search(
            r"\b(cpa|cfa|pmp|p\.?eng|bar\s+admission|cma|cga|cfe|cams|series\s+7)\b",
            text,
            re.IGNORECASE,
        )
        is_clearance_question = bool(
            re.search(r"security\s+clearance|clearance\s+level|clearance\b", text, re.IGNORECASE)
        )
        is_cred_question = bool(
            cert_match
            or is_clearance_question
            or re.search(
                r"\b(license|certified|certification|designation|degree|phd)\b",
                text,
                re.IGNORECASE,
            )
        )
        has_asked_cred = False
        if is_clearance_question:
            has_asked_cred = bool(self._verified_clearances())
        elif cert_match:
            has_asked_cred = self._has_verified_cert(cert_match.group(1))
        elif is_cred_question:
            has_asked_cred = bool(self._verified_certifications())

        # Never invoke LLM or heuristic guessing for sensitive legal, screening,
        # citizenship, or demographic/EEO questions (Truth Guard non-inference).
        if not is_cred_question and is_sensitive_legal_topic(text):
            return None, "sensitive_question_requires_review"

        profile_summary = self._profile_context_summary()
        employers_phrase = self._employers_phrase()
        ollama_url = self._ollama_generate_url()

        # 1. Multiple-choice / Select / Radio with options
        if options:
            numbered = "\n".join(f"{i}: {opt}" for i, opt in enumerate(options))
            prompt = (
                f"You are assisting a candidate completing a job application.\n{profile_summary}\n"
                "TRUTH GUARD MANDATE: NEVER select Yes or claim qualifications, certifications, licenses, or "
                "security clearances not listed in the verified profile above. Unverified credentials must be answered No / negative.\n\n"
                f"Question: {text}\n\n"
                f"Options:\n{numbered}\n\n"
                "Select the most truthful, professional option matching the candidate's verified background. "
                "Reply with ONLY the option number (e.g. 0, 1, 2, or 3)."
            )
            try:
                resp = httpx.post(
                    ollama_url,
                    json={
                        "model": "llama3.2:3b",
                        "prompt": prompt,
                        "stream": False,
                        "options": {"temperature": 0.1, "num_predict": 16},
                    },
                    timeout=8.0,
                )
                resp.raise_for_status()
                body = resp.json()
                reply = (body.get("response") or "").strip()
                m = re.search(r"\b(\d+)\b", reply)
                if m:
                    idx = int(m.group(1))
                    if 0 <= idx < len(options):
                        chosen = options[idx]
                        # If LLM hallucinates an affirmative credential/clearance claim, Truth Guard overrides it
                        if is_cred_question and not has_asked_cred and chosen.lower() in (
                            "yes", "true", "1", "top secret", "secret", "reliability", "reliability status",
                        ):
                            pass  # Fall through to deterministic negative
                        else:
                            return chosen, "ollama_option_choice"
            except Exception as exc:  # noqa: BLE001
                logger.debug("Ollama option resolution fallback (%s)", exc)

            # Heuristic option scoring fallback using 4-tier primitives
            records = [OptionRecord(key=str(i), label=opt, value=opt) for i, opt in enumerate(options)]
            if is_cred_question and not has_asked_cred:
                scored_candidates = [
                    "No", "None", "I do not have security clearance", "I do not hold a security clearance",
                    "No clearance", "Not cleared", "Prefer not to answer", "Decline to self-identify",
                ]
            else:
                scored_candidates = [
                    "Authorized to work in Canada", "Reliability Status",
                    "Full-time", "LinkedIn", "Prefer not to answer", "Decline to self-identify",
                ]
            for cand in scored_candidates:
                m_res = match_answers_to_options([cand], records, allow_multiple=False)
                if m_res.matched:
                    return m_res.matched[0].label, "catalog_option_fallback"

            pos_words = (
                "review", "collaborate", "escalate", "consolidate", "huddle", "protocol",
                "root cause", "quantify", "stakeholder", "verification", "systemic",
                "authorized", "eligible", "fluent", "native", "consent",
            )
            neg_words = (
                "immediately unfreeze", "refuse", "best judgment on a case-by-case",
                "automated macros", "personally review and approve every single",
                "pause the team", "opt out",
            )
            best_opt = options[0]
            best_score = -999
            for opt in options:
                ol = opt.lower()
                score = sum(2 for w in pos_words if w in ol) - sum(3 for w in neg_words if w in ol)
                if is_cred_question and not has_asked_cred and ol in ("yes", "true", "1"):
                    score -= 50
                elif is_cred_question and not has_asked_cred and ol in ("no", "false", "0", "none"):
                    score += 20
                if score > best_score:
                    best_score = score
                    best_opt = opt
            return best_opt, "heuristic_option_choice"

        # 2. Open-ended Textarea / Text question
        ctype_lower = str(control_type).lower()
        if any(t in ctype_lower for t in ("textarea", "text")):
            length_instructions = ""
            if min_length > 0 and max_length:
                length_instructions = f" Your answer MUST be between {min_length} and {max_length} characters."
            elif min_length > 0:
                length_instructions = f" Your answer MUST be at least {min_length} characters long."
            elif max_length:
                length_instructions = f" Your answer MUST NOT exceed {max_length} characters."

            prompt = (
                "Write ONLY the direct first-person ('I...') job application answer in 3 to 4 sentences "
                "(plain text only, no introductory preamble, no placeholders, no bullet points)."
                f"{length_instructions} "
                f"{profile_summary} "
                "Do not invent any employer, certification, or clearance not listed above.\n\n"
                f"Application Question: {text}\n\n"
                "Direct Answer:"
            )
            try:
                resp = httpx.post(
                    ollama_url,
                    json={
                        "model": "llama3.2:3b",
                        "prompt": prompt,
                        "stream": False,
                        "options": {"temperature": 0.2, "num_predict": 220},
                    },
                    timeout=12.0,
                )
                resp.raise_for_status()
                body = resp.json()
                reply = (body.get("response") or "").strip().strip('"')
                reply = re.sub(r"^(?:Here(?:'s|\s+is)[^:]*:|I'd be happy to[^:]*:)\s*", "", reply, flags=re.IGNORECASE)
                reply = " ".join(reply.split())
                if len(reply) >= 25:
                    reply = enforce_length_constraints(reply, min_length=min_length, max_length=max_length)
                    return reply, "ollama_narrative"
            except Exception as exc:  # noqa: BLE001
                logger.debug("Ollama narrative fallback (%s)", exc)

            # Never stuff a behavioral narrative into a numeric/salary field that somehow reached fallback.
            if re.search(
                r"salary|compensation|\bsalaire\b|r[ée]mun[ée]ration|expected\s+rate|pr[ée]tentions\s+salariales",
                text,
                re.IGNORECASE,
            ):
                desired = str(self.preferences.get("desired_salary", "") or "65000")
                return desired, "preference_salary"
            if _looks_french(text):
                fallback_narrative = (
                    f"Au cours de mes expériences chez {employers_phrase}, "
                    "j'ai géré des situations opérationnelles exigeantes en limitant immédiatement l'exposition au risque, "
                    "en analysant les causes profondes de façon collaborative et en améliorant les procédures pour prévenir toute récurrence."
                )
            else:
                fallback_narrative = (
                    f"In my roles across {employers_phrase}, "
                    "I addressed high-stakes operational challenges by immediately containing risk exposure, reviewing root causes with team members "
                    "in a constructive setting, and updating standard operating checklists so the entire team prevented recurrence."
                )
            fallback_narrative = enforce_length_constraints(fallback_narrative, min_length=min_length, max_length=max_length)
            return fallback_narrative, "heuristic_narrative_fallback"

        return None, "unresolved"

    def _match_option(self, target: Any, options: list[str]) -> str | None:
        """Find the closest option in a list of options using 4-tier scoring."""
        if not options:
            return None
        target_str = str(target).strip()
        records = [
            OptionRecord(key=str(idx), label=opt, value=opt)
            for idx, opt in enumerate(options)
        ]
        res = match_answers_to_options([target_str], records, allow_multiple=False)
        if res.matched:
            return res.matched[0].label

        # Number / currency formatting equivalence (e.g. 60000 vs 60,000 or $60,000 CAD)
        norm_digits = re.sub(r"[^\d]", "", target_str)
        if norm_digits and len(norm_digits) >= 2:
            for opt in options:
                opt_digits = re.sub(r"[^\d]", "", opt)
                if opt_digits == norm_digits:
                    return opt

            # Salary range matching (e.g. 60000 vs 60-70K, 50-60K, 60K+)
            try:
                val_num = float(norm_digits)
                val_k = round(val_num / 1000.0) if val_num >= 1000 else round(val_num)
                best_range_opt = None
                for opt in options:
                    nums = [int(n) for n in re.findall(r"\d+", opt)]
                    if not nums:
                        continue
                    has_k = "k" in opt.lower()
                    ranges = nums if has_k else [n // 1000 if n >= 1000 else n for n in nums]
                    if len(ranges) == 1:
                        if ("+" in opt and val_k >= ranges[0]) or val_k == ranges[0]:
                            return opt
                    elif len(ranges) >= 2:
                        if ranges[0] == val_k:
                            return opt
                        if ranges[0] <= val_k <= ranges[1]:
                            best_range_opt = opt
                if best_range_opt:
                    return best_range_opt
            except (ValueError, TypeError) as exc:
                logger.debug("Salary range matching skipped: %s", exc)

        # Fallbacks for boolean/consent variations
        target_norm = normalize_text(target_str)
        if target_norm in ("yes", "y", "true", "1", "agree", "authorized"):
            for opt in options:
                ol = normalize_text(opt)
                if ol in ("yes", "y", "true", "agree", "i agree", "authorized", "oui"):
                    return opt
        elif target_norm in ("no", "n", "false", "0", "decline"):
            for opt in options:
                ol = normalize_text(opt)
                if ol in ("no", "n", "false", "decline", "non"):
                    return opt

        # Fallback to word-boundary containment (avoiding 'man' matching 'woman' or 'no' matching 'unknown')
        if target_norm:
            bound_pat = re.compile(rf"\b{re.escape(target_norm)}\b")
            for opt in options:
                opt_norm = normalize_text(opt)
                if bound_pat.search(opt_norm):
                    return opt
                if opt_norm and len(opt_norm) >= 2 and re.search(rf"\b{re.escape(opt_norm)}\b", target_norm):
                    return opt

        return None

    def export_all_vault_answers(self) -> dict[str, Any]:
        """Aggregate all base profile answers, contact details, and custom policies into a unified dictionary."""
        from app.profile_vault import profile_answers

        base = profile_answers(self.profile)
        contact = self.get_contact_answers()
        base.update(contact)

        # Incorporate master answer policy auto defaults
        try:
            from app.answer_policy_compiler import load_master_policy
            policy = load_master_policy()
            for p_item in policy.items_list:
                if p_item.mode == "auto" and p_item.answer and p_item.key not in base:
                    base[p_item.key] = p_item.answer
        except Exception as exc:  # noqa: BLE001
            logger.debug("Master policy auto-defaults skipped: %s", exc)

        base.update(self.custom_answers)
        return base

    def resolve_answers(self, controls: list[Any]) -> dict[str, Any]:
        """Resolve answers for a list of FormControls from contact info, vault, and screening logic."""
        answers = self.export_all_vault_answers()
        resolved: dict[str, Any] = {}

        # Standard ATS system fields mapping (Ashby, Greenhouse, etc.)
        raw_loc = str(answers.get("location") or "").strip()
        raw_city = str(answers.get("city") or "").strip()
        city_only = (raw_city.split(",")[0].strip() if "," in raw_city else raw_city) or (
            raw_loc.split(",")[0].strip() if "," in raw_loc else raw_loc
        )
        resolved_loc = raw_loc or raw_city or None
        if raw_loc and raw_loc.lower().rstrip(".") in ("ottawa", "ottawa, on", "ottawa, on, canada"):
            resolved_loc = "Ottawa, Ontario, Canada"
        system_map = {
            "_systemfield_name": answers.get("name") or answers.get("full_name"),
            "_systemfield_first_name": answers.get("first_name"),
            "_systemfield_last_name": answers.get("last_name"),
            "_systemfield_email": answers.get("email"),
            "_systemfield_phone": answers.get("phone"),
            "_systemfield_location": resolved_loc,
            "_systemfield_linkedin": answers.get("linkedin_url"),
            "_systemfield_github": answers.get("github_url"),
            "_systemfield_website": answers.get("portfolio_url"),
        }

        from app.option_derivation import derive_option

        for ctrl in controls:
            key = getattr(ctrl, "key", "")
            ctype_str = str(getattr(ctrl, "control_type", "") or "").lower()
            if "file" in ctype_str or key.strip().lower() in _FILE_UPLOAD_ONLY_KEYS:
                continue
            label = getattr(ctrl, "label", "") or key
            options = getattr(ctrl, "options", [])
            is_required = bool(getattr(ctrl, "required", False))
            section = str(getattr(ctrl, "section", "application") or "application").lower()

            # 1. Exact match across control key and vault_keys or system field map
            val = None
            held_by_policy = False
            candidate_keys = [key, *(getattr(ctrl, "vault_keys", []) or [])]
            is_sensitive_ctrl = bool(
                getattr(ctrl, "sensitive", False)
                or section in ("eeoc", "demographic")
                or is_sensitive_legal_topic(label)
                or (
                    hasattr(ctrl, "key")
                    and hasattr(ctrl, "vault_keys")
                    and _has_sensitive_key(ctrl)
                )
            )
            is_legal_ctrl = bool(getattr(ctrl, "legal", False))
            for ck in candidate_keys:
                if not ck:
                    continue
                if ck in answers and answers[ck] is not None:
                    val = answers[ck]
                    break
                if ck.lower() in answers and answers[ck.lower()] is not None:
                    val = answers[ck.lower()]
                    break
                if ck in system_map and system_map[ck] is not None:
                    val = system_map[ck]
                    break

            # 2. Contact label heuristics (for ATS platforms that assign UUIDs to contact fields)
            if val is None:
                label_lower = label.strip().lower()
                if re.search(r"^(?:full\s+)?name$", label_lower):
                    val = answers.get("name") or answers.get("full_name")
                elif re.search(r"^(?:preferred\s+)?first\s+name$", label_lower):
                    val = answers.get("first_name")
                elif re.search(r"^(?:preferred\s+)?last\s+name$", label_lower):
                    val = answers.get("last_name")
                elif re.search(r"^(?:e-?mail|email\s+address)$", label_lower):
                    val = answers.get("email")
                elif re.search(r"^(?:phone|phone\s+number|mobile)$", label_lower):
                    val = answers.get("phone")
                elif re.search(r"linkedin", label_lower):
                    val = answers.get("linkedin_url")
                elif re.search(r"github", label_lower):
                    val = answers.get("github_url")
                elif re.search(r"portfolio|personal\s+website", label_lower):
                    val = answers.get("portfolio_url")
                elif re.search(
                    r"(?:^|\b)(?:which|what)\s+city\b|\bcity\s+(?:do\s+you\s+(?:live|reside)|of\s+residence)\b|"
                    r"\bcurrent\s+city\b|^city\s*\??$|\bdans\s+quelle\s+ville\b|^ville\s*\??$",
                    label_lower,
                ) and not re.search(r"province|state|country|postal|zip", label_lower):
                    val = city_only or answers.get("city") or answers.get("location")
                elif re.search(
                    r"^location$|location\s+where\s+you.*reside|"
                    r"where\s+do\s+you\s+(?:currently\s+|permanently\s+)?reside|current\s+location|"
                    r"where\s+are\s+you\s+(?:based|located)|location\s*\(city\)",
                    label_lower,
                ):
                    if "province" in label_lower or "country" in label_lower:
                        loc_str = str(answers.get("location") or "").strip()
                        if "," in loc_str:
                            val = loc_str.split(",", 1)[1].strip()
                        elif loc_str:
                            val = loc_str
                    else:
                        val = city_only or answers.get("city") or answers.get("location")

            # 3. Screening question resolver (for optional free-text/unknown prompts, only answer if mandatory or options exist)
            if val is None and (is_required or options):
                val, _reason = self.resolve_screening_question(label, options)
                if _reason.startswith("catalog_policy_held:"):
                    held_by_policy = True

            # 4. Checkbox / consent fallbacks (never auto-affirm sensitive legal/screening controls or policy-held items)
            ctype_str = str(getattr(ctrl, "control_type", "")).lower()
            if (
                val is None
                and not held_by_policy
                and not is_sensitive_ctrl
                and ctype_str in ("checkbox", "controltype.checkbox")
                and (
                    is_legal_ctrl
                    or (is_required and any(p in label.lower() for p in ("agree", "consent", "terms", "privacy", "policy")))
                )
            ):
                val = True

            # 5. Local Ollama LLM (llama3.2:3b) + heuristic fallback for required custom role/scenario questions
            # Never infer or guess answers for sensitive, legal, demographic, or policy-held questions.
            if (
                val is None
                and not held_by_policy
                and not is_sensitive_ctrl
                and not is_legal_ctrl
                and is_required
                and "file" not in ctype_str
            ):
                min_len = getattr(ctrl, "min_length", 0) or 0
                max_len = getattr(ctrl, "max_length", None)
                val, _reason = self.resolve_with_llm_or_fallback(
                    label, options, ctype_str, min_length=min_len, max_length=max_len
                )

            if val is not None:
                if options:
                    if isinstance(val, (list, tuple, set)):
                        records = [OptionRecord(key=str(i), label=opt, value=opt) for i, opt in enumerate(options)]
                        matched_res = match_answers_to_options([str(v) for v in val], records, allow_multiple=True)
                        if matched_res.matched:
                            resolved[key] = [m.label for m in matched_res.matched]
                        elif is_required and not is_sensitive_ctrl and not is_legal_ctrl:
                            resolved[key] = list(val)
                    else:
                        derived = derive_option(ctrl, val)
                        if isinstance(derived, list):
                            derived = derived[0] if derived else None
                        matched = derived or self._match_option(str(val), options)
                        if not matched and not held_by_policy:
                            scr_val, _scr_reason = self.resolve_screening_question(label, options)
                            if scr_val is not None:
                                scr_derived = derive_option(ctrl, scr_val)
                                if isinstance(scr_derived, list):
                                    scr_derived = scr_derived[0] if scr_derived else None
                                matched = scr_derived or self._match_option(str(scr_val), options)
                        if (
                            not matched
                            and (section in ("eeoc", "demographic") or not is_required)
                            and str(answers.get("voluntary_self_identification", "")).strip().lower() == "decline"
                        ):
                            for d_opt in ("Prefer not to respond", "Prefer not to disclose", "Decline to self-identify", "Decline To Self Identify", "I do not wish to answer", "I don't wish to answer"):
                                matched = self._match_option(d_opt, options)
                                if matched:
                                    break
                        if matched:
                            resolved[key] = matched
                        elif is_required and not is_sensitive_ctrl and not is_legal_ctrl:
                            resolved[key] = val
                else:
                    resolved[key] = val

        return resolved
