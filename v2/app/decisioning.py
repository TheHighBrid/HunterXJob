from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

from app.evidence_index import EvidenceIndex
from app.targeting import Priority, TargetingDecision


class Decision(str, Enum):
    REJECT = "reject"
    REVIEW = "review"
    SHORTLIST = "shortlist"


@dataclass(frozen=True, slots=True)
class JobFacts:
    title: str
    company: str
    location: str
    description: str
    remote: bool = False
    url: str = ""


@dataclass(frozen=True, slots=True)
class DecisionContext:
    target_locations: tuple[str, ...] = ()
    target_keywords: tuple[str, ...] = ()
    excluded_locations: tuple[str, ...] = ()
    excluded_titles: tuple[str, ...] = ()
    blacklisted_companies: tuple[str, ...] = ()
    shortlist_threshold: float = 60.0


@dataclass(frozen=True, slots=True)
class DimensionScore:
    name: str
    score: float
    weight: float
    evidence: tuple[str, ...] = ()

    @property
    def weighted_points(self) -> float:
        return round((self.score / 5.0) * self.weight, 2)


@dataclass(frozen=True, slots=True)
class DecisionReport:
    decision: Decision
    reason: str
    score: float
    dimensions: tuple[DimensionScore, ...] = ()
    matched_keywords: tuple[str, ...] = ()
    review_flags: tuple[str, ...] = ()
    vetoes: tuple[str, ...] = ()


_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


def _normalize(value: str) -> str:
    return " ".join(_WORD_RE.findall(value.lower()))


def _contains_any(value: str, candidates: Iterable[str]) -> bool:
    normalized = _normalize(value)
    if not normalized:
        return False
    for candidate in candidates:
        normalized_candidate = _normalize(candidate)
        if not normalized_candidate:
            continue
        if re.search(rf"(?<!\w){re.escape(normalized_candidate)}(?!\w)", normalized):
            return True
    return False


def _keyword_matches(text: str, keywords: Iterable[str]) -> tuple[str, ...]:
    normalized = _normalize(text)
    if not normalized:
        return ()
    return tuple(
        dict.fromkeys(
            keyword
            for keyword in keywords
            if keyword.strip() and (normalized_keyword := _normalize(keyword)) and normalized_keyword in normalized
        )
    )


def _bounded_score(value: float) -> float:
    return round(max(0.0, min(5.0, value)), 2)


_OTTAWA_NCR_TERMS = (
    "ottawa", "gatineau", "national capital region", "région de la capitale nationale",
    "outaouais", "kanata", "nepean", "gloucester", "hull", "orleans", "orléans",
)
_REMOTE_TERMS = ("remote", "telework", "télétravail", "travail à distance", "à distance", "work from home", "wfh", "anywhere")
_HYBRID_ON_SITE_TERMS = (
    "hybrid", "hybride", "on-site", "onsite", "sur place", "en présentiel",
    "in-person", "in office", "office-based", "non-remote", "non remote", "not remote",
)
_ONTARIO_US_RE = re.compile(r"\bontario\s*,\s*california\b", re.IGNORECASE)

_CANADA_GEO_RE = re.compile(
    r"\b(?:canada|ontario|quebec|québec|british\s+columbia|alberta|manitoba|saskatchewan|"
    r"nova\s+scotia|new\s+brunswick|newfoundland|prince\s+edward\s+island|"
    r"ottawa|gatineau|toronto|montreal|montréal|vancouver|calgary|edmonton|winnipeg|"
    r"waterloo|kitchener|mississauga|brampton|halifax|victoria)\b"
    r"|(?:^|[,\s(])(?:ON|QC|BC|AB|MB|SK|NS|NB|NL|PE)(?:$|[,\s)])",
    re.IGNORECASE,
)
_FOREIGN_GEO_RE = re.compile(
    r"\b(?:united\s+states|u\.s\.a?\.?|usa|san\s+francisco|new\s+york|nyc|california|texas|"
    r"seattle|chicago|boston|austin|denver|atlanta|miami|los\s+angeles|united\s+kingdom|"
    r"great\s+britain|england|london,\s*uk|ireland|dublin|germany|berlin|france|paris|"
    r"singapore|india|bangalore|bengaluru|australia|sydney|melbourne|mexico|brazil)\b"
    r"|(?:^|[,\s(-])U\.?S\.?(?:$|[,\s)-])",
    re.IGNORECASE,
)

# Role families clearly outside Mohamed's financial operations, fraud/AML, collections,
# disputes, risk/compliance, and bilingual customer/banking support background.
_NON_TARGET_ROLE_PATTERNS = (
    re.compile(
        r"\b(?:software|full[- ]?stack|front[- ]?end|back[- ]?end|web|mobile|ios|android|cloud|"
        r"devops|sre|platform|infrastructure|systems?|network|embedded|firmware|cybersecurity|"
        r"application|qa|quality\s+assurance|test|sdet|machine\s+learning|ml|ai|llm)\s+"
        r"(?:engineer(?:ing)?|developer|architect|programmer|scientist)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bfull[- ]?stack\s+development\b|\bsite\s+reliability\b", re.IGNORECASE),
    re.compile(
        r"\b(?:staff|principal|distinguished|fellow)\s+(?:software\s+)?(?:engineer|developer|architect|designer)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:product|technical\s+product|product\s+growth)\s+(?:manager|management|owner|lead|director|specialist)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:chef|gestionnaire|directeur|responsable)\s+de\s+produit\b|\bstratégie\s+produit\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:développeur|ingénieur|architecte)\s+(?:logiciel|full.?stack|front.?end|back.?end|web|mobile|cloud|infonuagique)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:product|ux|ui|graphic|visual|brand|motion|web)\s+(?:designer|design|researcher)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:marketing|public\s+relations|copywriter|content\s+writer|seo|demand\s+gen|"
        r"brand|growth\s+marketing|product\s+marketing|lifecycle\s+marketing)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:account\s+executive|account\s+manager|business\s+development|sales|sales\s+development|sales\s+engineer|"
        r"sales\s+representative|shopping\s+centre|solutions\s+architect|solutions\s+engineer|"
        r"revenue\s+enablement|sales\s+enablement|operations\s+enablement|bdr|sdr|"
        r"ventes?|représentant(?:e)?\s+(?:des\s+)?ventes|développement\s+des\s+affaires)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:senior|sr\.?|staff|lead|principal|junior)?\s*"
        r"(?:developer|engineering\s+manager|data\s+scientist|machine\s+learning|ml\s+engineer|"
        r"qa\s+engineer|quality\s+engineer|développeur|scientifique\s+des\s+données)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:recruiter|talent\s+acquisition|people\s+partner|people\s+operations|hris|human\s+resources|"
        r"general\s+counsel|legal\s+counsel|paralegal|attorney)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:strategic\s+finance|fp&a|financial\s+planning|corporate\s+accounting|accounting\s+manager|"
        r"gl\s+operations|intercompany|tax\s+(?:manager|analyst|accountant)|payroll\s+(?:manager|specialist|administrator)|"
        r"it\s+operations|security\s+risk|financial\s+model\s+risk|"
        r"product\s+support\s+manager|manager,?\s+product\s+support)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:chief\s+\w+\s+officer|ceo|cto|cfo|coo|cpo|cro|cmo|ciso|svp|evp|vice\s+president)\b",
        re.IGNORECASE,
    ),
)

_TITLE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "fraud": ("fincrime", "financial crime", "fraud", "loss mitigation", "investigations", "investigation", "trust safety", "fraude", "criminalité financière", "crime financier", "enquête financière", "enquêtes financières", "scam", "trust & safety", "trust and safety"),
    "fraude": ("fraud", "fincrime", "financial crime", "fraude", "rétrofacturation", "contestation"),
    "aml": ("kyc", "kyb", "edd", "cdd", "sanctions", "fintrac", "anti-money laundering", "financial crime", "fincrime", "lba", "lcb", "blanchiment"),
    "kyc": ("aml", "kyb", "edd", "cdd", "onboarding", "verification", "compliance", "connaissance du client"),
    "compliance": ("aml", "kyc", "regulatory", "fintrac", "sanctions", "governance", "risk", "risque", "conformité", "lba", "lcb"),
    "conformité": ("compliance", "aml", "kyc", "réglementaire", "risque", "lba", "lcb"),
    "collections": ("collection", "collections", "recovery", "accounts receivable", "account receivable", "accounts payable", "account payable", "receivables", "recevables", "revenue integrity", "a r", "a p", "default", "delinquency", "past due", "recouvrement"),
    "accounts receivable": ("account receivable", "accounts receivable", "receivables", "recevables", "a r", "revenue integrity", "billing", "collections", "collection", "recouvrement"),
    "accounts payable": ("account payable", "accounts payable", "a p", "payables", "comptes fournisseurs", "comptes payables"),
    "loss mitigation": ("loss mitigation", "fraud", "collections", "recovery", "credit", "risk"),
    "investigations": ("investigations", "investigation", "investigator", "enquêtes", "enquête", "enquêteur", "fraud"),
    "recouvrement": ("collections", "collection", "recovery", "crédit", "credit"),
    "credit": ("lending", "underwriting", "adjudication", "loan", "collections", "risk", "crédit", "prêt", "souscription"),
    "loan": ("lending", "credit", "underwriting", "mortgage", "adjudication", "collections", "prêt", "crédit"),
    "disputes": ("dispute", "chargeback", "chargebacks", "claims", "escalation", "resolution", "rétrofacturation", "contestation", "litiges"),
    "chargeback": ("disputes", "dispute", "claims", "fraud", "rétrofacturation", "contestation", "fraude"),
    "risk": ("fraud", "aml", "kyc", "compliance", "credit", "trust", "risque", "risques", "fraude", "conformité", "loss mitigation"),
    "customer support": ("customer care", "customer experience", "customer service", "client support", "client care", "member support", "member experience", "service à la clientèle"),
    "customer service": ("customer care", "customer experience", "customer support", "client service", "client care", "service à la clientèle"),
    "customer operations": ("client operations", "member operations", "banking operations", "payment operations", "operations associate", "operations specialist", "opérations bancaires"),
    "bilingual": ("french", "français", "bilingue", "fr/en", "en/fr"),
    "french": ("bilingual", "français", "bilingue", "fr/en", "en/fr"),
    "bilingue": ("bilingual", "french", "français", "fr/en", "en/fr"),
}

_MANDATORY_CREDENTIAL_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "CPA": (
        re.compile(r"\bcpa\s+(?:designation\s+)?(?:is\s+)?required\b", re.IGNORECASE),
        re.compile(r"\b(?:must|should)\s+(?:hold|have|possess)\s+(?:an?\s+)?(?:active\s+)?cpa\b", re.IGNORECASE),
        re.compile(r"\bactive\s+cpa\b", re.IGNORECASE),
        re.compile(r"\bholding\s+(?:a\s+)?cpa\b", re.IGNORECASE),
        re.compile(r"\bdesignated\s+cpa\b", re.IGNORECASE),
        re.compile(r"\bcpa\s+(?:or\s+equivalent)\s+required\b", re.IGNORECASE),
        re.compile(r"\bcpa\s+designation\s+\(or\s+equivalent\)\b", re.IGNORECASE),
        re.compile(r"\btitre\s+(?:de\s+)?cpa\s+(?:exigé|requis)\b", re.IGNORECASE),
    ),
    "CFA": (
        re.compile(r"\bcfa\s+(?:(?:charter|charterholder|designation)\s+)?(?:is\s+)?required\b", re.IGNORECASE),
        re.compile(r"\b(?:must|should)\s+(?:hold|have|possess)\s+(?:an?\s+)?cfa\b", re.IGNORECASE),
    ),
    "P.Eng": (
        re.compile(r"\bp\.?\s*eng\.?\s+(?:(?:license|licence|designation)\s+)?(?:is\s+)?required\b", re.IGNORECASE),
        re.compile(r"\b(?:must|should)\s+(?:hold|be\s+a)\s+(?:licensed\s+)?p\.?\s*eng\b", re.IGNORECASE),
    ),
    "Bar": (
        re.compile(r"\b(?:active\s+)?(?:bar\s+admission|member\s+of\s+the\s+bar|law\s+society|barreau)\s+(?:is\s+)?(?:required|exigé)\b", re.IGNORECASE),
    ),
    "Top Secret": (
        re.compile(r"\b(?:active\s+)?top\s+secret\s+(?:security\s+)?clearance\s+(?:is\s+)?(?:required|mandatory)\b", re.IGNORECASE),
        re.compile(r"\bmust\s+(?:currently\s+)?hold\s+(?:an?\s+)?(?:active\s+)?(?:top\s+secret|secret)\s+(?:security\s+)?clearance\b", re.IGNORECASE),
        re.compile(r"\bcote\s+(?:de\s+sécurité\s+)?(?:très\s+secret|secret)\s+(?:active\s+)?(?:exigée|requise)\b", re.IGNORECASE),
    ),
}
_MANDATORY_CPA_PATTERNS = _MANDATORY_CREDENTIAL_PATTERNS["CPA"]


def detect_required_credentials(text: str) -> tuple[str, ...]:
    """Return canonical credential names explicitly required in job text."""
    if not text:
        return ()
    found: list[str] = []
    for cred, patterns in _MANDATORY_CREDENTIAL_PATTERNS.items():
        if any(pat.search(text) for pat in patterns):
            found.append(cred)
    return tuple(found)


def _title_alignment_matches(title: str, target_keywords: tuple[str, ...]) -> tuple[str, ...]:
    """Match job title against target keywords and strictly related domain synonyms."""
    direct = _keyword_matches(title, target_keywords)
    if direct:
        return direct
    if len(target_keywords) <= 1:
        return ()

    norm_title = _normalize(title)
    expanded: list[str] = []
    seen: set[str] = set()
    for kw in target_keywords:
        for syn in _TITLE_SYNONYMS.get(_normalize(kw), ()):
            if syn not in seen and _contains_any(norm_title, (syn,)):
                seen.add(syn)
                expanded.append(syn)
    return tuple(expanded)


def _hard_veto(job: JobFacts, context: DecisionContext) -> tuple[DecisionReport | None, bool]:
    """Apply hard vetoes. Returns (veto report or None, whether the location is a named target)."""
    location = job.location or ""
    norm_location = _normalize(location)
    norm_title = _normalize(job.title or "")
    desc_sample = (job.description or "")[:800].lower()

    if _contains_any(job.company or "", context.blacklisted_companies):
        return DecisionReport(Decision.REJECT, "blacklisted company", 0.0, vetoes=("blacklisted_company",)), False
    if _contains_any(job.title or "", context.excluded_titles):
        return DecisionReport(Decision.REJECT, "excluded title", 0.0, vetoes=("excluded_title",)), False
    if any(p.search(job.title or "") for p in _NON_TARGET_ROLE_PATTERNS):
        return DecisionReport(
            Decision.REJECT,
            f"non-target role domain: {job.title}",
            0.0,
            vetoes=("excluded_title",),
        ), False

    # 1. Truth Guard Veto: Mandatory qualifications not held in profile (e.g. CPA required)
    desc_full = (job.description or "").lower()
    required_creds = detect_required_credentials(desc_full)
    if required_creds or (
        "cpa" in norm_title and any(w in norm_title for w in ("manager", "accountant", "controller", "internal controls", "audit"))
    ):
        cred_label = required_creds[0] if required_creds else "CPA"
        return DecisionReport(
            Decision.REJECT,
            f"mandatory {cred_label} designation required but not verified in candidate profile",
            0.0,
            vetoes=("unverified_mandatory_credential",),
        ), False

    # 2. Location & Workplace Type Analysis
    is_ontario_us = bool(_ONTARIO_US_RE.search(location))
    explicit_canada = (
        bool(_CANADA_GEO_RE.search(location) or "canada" in norm_title)
        and not is_ontario_us
    )
    excluded_location = _contains_any(location, context.excluded_locations)
    is_remote = (
        job.remote
        or any(term in norm_location or term in norm_title for term in _REMOTE_TERMS)
        or "100% remote" in desc_sample
        or "fully remote" in desc_sample
    )
    is_ottawa_ncr = any(term in norm_location for term in _OTTAWA_NCR_TERMS)
    ncr_targeted = any(
        _normalize(t) in {"ottawa", "gatineau", "national capital region", "région de la capitale nationale", "outaouais"}
        for t in context.target_locations
    )
    target_location = (
        _contains_any(location, context.target_locations)
        or (explicit_canada and is_remote)
        or (is_ottawa_ncr and ncr_targeted)
    )
    location_hybrid_early = any(term in norm_location or term in norm_title for term in _HYBRID_ON_SITE_TERMS)
    desc_hybrid_early = (
        any(term in desc_sample[:300] for term in _HYBRID_ON_SITE_TERMS)
        and "100% remote" not in desc_sample[:300]
        and "fully remote" not in desc_sample[:300]
    )
    if location_hybrid_early or desc_hybrid_early:
        is_remote = False

    if excluded_location and not target_location:
        return DecisionReport(Decision.REJECT, "excluded location", 0.0, vetoes=("excluded_location",)), target_location

    if is_remote and any(_normalize(i) in {"remote", "anywhere"} for i in context.target_locations):
        return None, True

    explicit_foreign = bool(_FOREIGN_GEO_RE.search(location)) and not explicit_canada
    if explicit_foreign:
        return DecisionReport(
            Decision.REJECT,
            f"non-remote international location: {location}",
            0.0,
            vetoes=("international_non_canada",),
        ), False

    location_hybrid = any(term in norm_location or term in norm_title for term in _HYBRID_ON_SITE_TERMS)
    desc_hybrid = any(term in desc_sample[:300] for term in _HYBRID_ON_SITE_TERMS) and not is_remote
    is_explicit_hybrid_or_onsite = location_hybrid or desc_hybrid

    # Check if a non-Ottawa location was explicitly targeted as a specific city (e.g. "Montréal")
    explicit_city_target = any(
        _normalize(target) in norm_location
        for target in context.target_locations
        if _normalize(target) not in ("canada", "remote canada", "remote", "anywhere")
    )

    # Candidate rule: In-person or hybrid work is allowed ONLY in Ottawa-Gatineau (or explicitly targeted city).
    # All other Canadian locations must be remote.
    if (not is_remote or is_explicit_hybrid_or_onsite) and not is_ottawa_ncr and not explicit_city_target and location:
        return DecisionReport(
            Decision.REJECT,
            f"non-remote or hybrid position outside Ottawa-Gatineau: {location}",
            0.0,
            vetoes=("non_remote_outside_ottawa",),
        ), False

    remote_targeted = is_remote and (explicit_canada or norm_location in ("", "remote", "anywhere")) and any(
        "remote" in _normalize(item) for item in context.target_locations if _normalize(item)
    )
    if not target_location and not remote_targeted:
        return DecisionReport(Decision.REJECT, "location not eligible", 0.0, vetoes=("location_not_eligible",)), target_location
    return None, target_location


_SECTOR_TERMS = (
    "bank", "banking", "financial", "fintech", "payments", "credit", "fraud", "aml", "kyc", "compliance",
    "banque", "bancaire", "financier", "financière", "paiements", "crédit", "fraude", "conformité", "lba", "lcb",
)
_LANGUAGE_TERMS = (
    "bilingual", "french", "français", "english and french", "fr/en", "en/fr",
    "bilingue", "anglais et français", "français et anglais",
)
_IC_TITLE_TERMS = (
    "analyst", "officer", "specialist", "associate", "coordinator", "representative", "advisor", "investigator",
    "analyste", "agent", "spécialiste", "conseiller", "enquêteur",
)


def _seniority(title: str) -> tuple[float, list[str]]:
    if _contains_any(title, ("director", "directeur", "vice president", "vp", "head of", "chef de service", "principal")):
        return 1.5, ["seniority may exceed target level"]
    if _contains_any(title, ("manager", "gestionnaire", "lead", "chef d équipe")) and not _contains_any(title, _IC_TITLE_TERMS):
        return 2.5, []
    return 4.5, []


def _dimensions(
    job: JobFacts,
    context: DecisionContext,
    matched_keywords: tuple[str, ...],
    title_keywords: tuple[str, ...],
    target_location: bool,
) -> tuple[tuple[DimensionScore, ...], list[str]]:
    """Score the six dimensions. Returns (dimensions, review flags)."""
    description = job.description or ""
    combined = f"{job.title or ''}\n{description}\n{job.company or ''}\n{job.location or ''}"

    title_score = min(3.2, 2.0 + 0.6 * max(0, len(title_keywords) - 1)) if title_keywords else 0.0
    desc_ratio = len(matched_keywords) / max(1, min(5, len(context.target_keywords)))
    role_score = _bounded_score(title_score + desc_ratio * 1.8)

    sector_hits = _keyword_matches(combined, _SECTOR_TERMS)
    language_hits = _keyword_matches(combined, _LANGUAGE_TERMS)
    seniority_score, seniority_flags = _seniority(job.title or "")
    description_words = len(_WORD_RE.findall(description))

    review_flags = list(seniority_flags)
    if description_words < 25:
        review_flags.append("job description is too thin for a confident decision")

    dimensions = (
        DimensionScore("role_relevance", role_score, 45.0, title_keywords or matched_keywords),
        DimensionScore("location_fit", 5.0 if target_location else 4.0, 20.0, (job.location or "",)),
        DimensionScore("sector_fit", _bounded_score(1.0 + min(4.0, len(sector_hits) * 0.8)), 15.0, sector_hits),
        DimensionScore("language_fit", 5.0 if language_hits else 3.0, 10.0, language_hits),
        DimensionScore("seniority_fit", seniority_score, 5.0, tuple(seniority_flags)),
        DimensionScore(
            "evidence_quality",
            _bounded_score(1.0 + min(4.0, description_words / 75.0)),
            5.0,
            (f"{description_words} description words",),
        ),
    )
    return dimensions, review_flags


def _decide(total: float, review_flags: list[str], threshold: float) -> tuple[Decision, str]:
    if review_flags:
        return Decision.REVIEW, "eligible with review flags"
    if total >= threshold:
        return Decision.SHORTLIST, "passed deterministic eligibility"
    return Decision.REVIEW, "below shortlist threshold"


def evaluate_job(job: JobFacts, context: DecisionContext) -> DecisionReport:
    """Evaluate a normalized job without an LLM.

    Hard vetoes run first. Remaining jobs receive a transparent six-dimension
    score so callers can explain why a role advanced instead of exposing only
    an opaque number.
    """
    veto, target_location = _hard_veto(job, context)
    if veto is not None:
        return veto

    title_keywords = _title_alignment_matches(job.title or "", context.target_keywords)
    if not title_keywords:
        return DecisionReport(
            Decision.REJECT,
            f"title lacks target-role alignment: {job.title}",
            0.0,
            vetoes=("no_role_overlap",),
        )

    matched_keywords = _keyword_matches(f"{job.title or ''}\n{job.description or ''}", context.target_keywords)
    if not matched_keywords:
        matched_keywords = title_keywords

    dimensions, review_flags = _dimensions(job, context, matched_keywords, title_keywords, target_location)
    total = round(sum(item.weighted_points for item in dimensions), 2)
    decision, reason = _decide(total, review_flags, context.shortlist_threshold)
    return DecisionReport(
        decision=decision,
        reason=reason,
        score=total,
        dimensions=dimensions,
        matched_keywords=matched_keywords,
        review_flags=tuple(review_flags),
    )


# ------------------------------------------------------------------ Phase 3 fit rubric

_FIT_RUBRIC = (
    ("relevant_duties", 35, "Duties match verified role experience"),
    ("verified_qualifications", 25, "Qualifications verified in profile facts"),
    ("domain", 20, "Domain experience (fraud, collections, AML, etc.)"),
    ("seniority", 10, "Seniority matches verified level"),
    ("preferences", 10, "Preferences supported by the posting"),
)


@dataclass(frozen=True, slots=True)
class FitScore:
    """100-point fit score from the Phase 3 rubric.

    Never presented as an interview probability — only alignment with
    verified experience.
    """
    total: float
    breakdown: dict[str, float]
    ready: bool          # 80+ and all policy gates pass
    review: bool         # 65-79
    archive: bool        # below 65
    vetoes: tuple[str, ...]
    flags: tuple[str, ...]
    evidence_note: str


_FIT_STOP_WORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "you", "your",
    "are", "our", "will", "all", "have", "has", "not", "can", "into",
    "les", "des", "une", "pour", "avec", "dans", "sur", "par", "est", "sont",
    "vous", "votre", "nos", "notre", "qui", "que", "aux", "pas", "plus",
})

_BILINGUAL_CONCEPT_MAP: dict[str, str] = {
    # French -> canonical English concept
    "fraude": "fraud",
    "fraudes": "fraud",
    "rétrofacturation": "chargeback",
    "rétrofacturations": "chargeback",
    "contestation": "dispute",
    "contestations": "dispute",
    "litige": "dispute",
    "litiges": "dispute",
    "recouvrement": "collections",
    "crédit": "credit",
    "prêt": "lending",
    "prêts": "lending",
    "souscription": "underwriting",
    "conformité": "compliance",
    "réglementaire": "regulatory",
    "enquête": "investigation",
    "enquêtes": "investigation",
    "enquêteur": "investigation",
    "paiement": "payments",
    "paiements": "payments",
    "carte": "card",
    "cartes": "card",
    "banque": "banking",
    "bancaire": "banking",
    "bancaires": "banking",
    "financier": "financial",
    "financière": "financial",
    "risque": "risk",
    "risques": "risk",
    "client": "customer",
    "clients": "customer",
    "clientèle": "customer",
    "bilingue": "bilingual",
    "français": "french",
    "française": "french",
    "anglais": "english",
    "données": "data",
    "analyse": "analysis",
    "analyste": "analyst",
    "analyser": "analysis",
    "opérations": "operations",
    "gestion": "management",
    "gérer": "management",
    "contrôle": "control",
    "contrôles": "control",
    "alerte": "alert",
    "alertes": "alert",
    "surveillance": "monitoring",
    "surveiller": "monitoring",
    "blanchiment": "aml",
    "lba": "aml",
    "lcb": "aml",
    "sécurité": "security",
    "réclamation": "claims",
    "réclamations": "claims",
    "procédure": "procedure",
    "procédures": "procedure",
    "documenter": "documentation",
    "preuve": "evidence",
    "preuves": "evidence",
    "équipe": "team",
    "traiter": "resolution",
    "résoudre": "resolution",
    "soutenir": "support",
    "collaborer": "collaboration",
    # English inflection normalization
    "chargebacks": "chargeback",
    "disputes": "dispute",
    "investigate": "investigation",
    "investigated": "investigation",
    "investigating": "investigation",
    "investigations": "investigation",
    "investigator": "investigation",
    "payment": "payments",
    "transactions": "transaction",
    "controls": "control",
    "alerts": "alert",
    "monitor": "monitoring",
    "monitored": "monitoring",
    "manage": "management",
    "managed": "management",
    "managing": "management",
    "analyze": "analysis",
    "analyzed": "analysis",
    "resolve": "resolution",
    "resolved": "resolution",
    "resolving": "resolution",
    "document": "documentation",
    "documented": "documentation",
    "escalations": "escalation",
    "procedures": "procedure",
    "supported": "support",
    "supporting": "support",
    "bank": "banking",
    "cards": "card",
    "customers": "customer",
    "cardholders": "cardholder",
    "cardholder": "cardholder",
    "reviews": "review",
    "reviewing": "review",
}


def _canonical_terms(text: str) -> set[str]:
    terms: set[str] = set()
    for raw in _WORD_RE.findall((text or "").lower()):
        if len(raw) < 3 or raw in _FIT_STOP_WORDS:
            continue
        terms.add(_BILINGUAL_CONCEPT_MAP.get(raw, raw))
    return terms


def compute_fit_score(
    job: JobFacts,
    context: DecisionContext,
    report: DecisionReport,
    targeting: TargetingDecision,
    evidence: EvidenceIndex,
) -> FitScore:
    """Compute the 100-point fit score from the Phase 3 rubric.

    Uses the deterministic evaluation report, targeting decision, and
    evidence index. Hard vetoes from targeting, mandatory unverified
    credentials, or the deterministic gate result in ready=False.
    """
    breakdown: dict[str, float] = {}
    vetoes: list[str] = list(dict.fromkeys([*report.vetoes, *targeting.vetoes]))
    flags: list[str] = list(targeting.flags)
    combined = f"{job.title or ''}\n{job.description or ''}".lower()

    # Verify any mandatory credentials required by the posting against EvidenceIndex.
    required_creds = detect_required_credentials(combined)
    unverified_creds = [cred for cred in required_creds if not evidence.has_verified_credential(cred)]
    if unverified_creds:
        if "unverified_mandatory_credential" not in vetoes:
            vetoes.append("unverified_mandatory_credential")
    elif required_creds and "unverified_mandatory_credential" in vetoes:
        vetoes = [v for v in vetoes if v != "unverified_mandatory_credential"]

    # Hard vetoes override everything.
    hard_reject_vetoes = {
        "excluded_title",
        "blacklisted_company",
        "unverified_mandatory_credential",
        "compensation_below_floor",
    }
    if targeting.priority is Priority.EXCLUDED or any(v in hard_reject_vetoes for v in vetoes):
        return FitScore(
            total=0.0,
            breakdown={k: 0.0 for k, _, _ in _FIT_RUBRIC},
            ready=False,
            review=False,
            archive=True,
            vetoes=tuple(vetoes),
            flags=tuple(flags),
            evidence_note=targeting.reason,
        )
    if targeting.priority is Priority.REVIEW_ONLY or any(
        v in {"international_non_canada", "excluded_location", "non_remote_outside_ottawa", "location_not_eligible"}
        for v in vetoes
    ):
        return FitScore(
            total=min(targeting.match_score, 64.0),
            breakdown={k: 0.0 for k, _, _ in _FIT_RUBRIC},
            ready=False,
            review=True,
            archive=False,
            vetoes=tuple(vetoes),
            flags=tuple(flags),
            evidence_note=targeting.reason or report.reason,
        )

    # 1. Relevant duties (35 points): duties match verified role experience (EN/FR).
    duty_score = 0.0
    role_evidence_text = " ".join(
        f"{r.title} {' '.join(r.achievements)} {' '.join(r.skills)}"
        for r in evidence.roles
    )
    duty_terms = _canonical_terms(combined)
    evidence_terms = _canonical_terms(role_evidence_text)
    overlap = duty_terms & evidence_terms
    if overlap:
        duty_score = min(35.0, 12.0 + len(overlap) * 2.2)
    breakdown["relevant_duties"] = round(duty_score, 1)

    # 2. Verified qualifications (25 points): qualifications in profile facts.
    qual_score = 0.0
    # Language match
    needs_french = any(t in combined for t in ("bilingual", "bilingue", "french", "français", "fr/en", "en/fr"))
    has_french = bool(evidence.language_proficiency("french") or evidence.language_proficiency("français"))
    if needs_french:
        if has_french:
            qual_score += 8.0
        else:
            flags.append("missing_required_language")
    elif evidence.languages:
        qual_score += 8.0
    # Certification match
    if evidence.certifications:
        qual_score += 8.0
    # Skills match (including EN/FR canonical terms)
    combined_skills = _canonical_terms(" ".join(evidence.skills))
    job_skills = duty_terms & combined_skills
    if job_skills:
        qual_score += min(9.0, len(job_skills) * 1.5)
    breakdown["verified_qualifications"] = round(qual_score, 1)

    # 3. Domain (20 points): domain experience from evidence index.
    domain_score = 0.0
    domain_terms = (
        "fraud", "fraude", "dispute", "chargeback", "rétrofacturation", "contestation",
        "collections", "recouvrement", "aml", "kyc", "lba", "lcb",
        "payments", "paiements", "banking", "banque", "risk", "risque",
        "compliance", "conformité", "investigation", "enquête",
        "underwriting", "souscription", "credit", "crédit", "operations", "opérations",
    )
    domain_years = evidence.years_in_domain(domain_terms)
    if domain_years >= 3:
        domain_score = 20.0
    elif domain_years >= 1:
        domain_score = 12.0
    elif domain_years > 0:
        domain_score = 6.0
    breakdown["domain"] = round(domain_score, 1)

    # 4. Seniority (10 points): matches verified level (EN/FR).
    seniority_score = 0.0
    if (evidence.seniority_level == "senior" and any(
        t in combined for t in ("senior", "principal", "lead", "manager", "director", "chef", "gestionnaire", "directeur")
    )) or (evidence.seniority_level == "mid_senior" and any(
        t in combined for t in (
            "senior", "lead", "manager", "supervisor", "analyst", "specialist", "investigator", "associate", "officer",
            "principal", "chef", "gestionnaire", "superviseur", "analyste", "spécialiste", "enquêteur", "agent", "conseiller",
        )
    )) or (evidence.seniority_level == "mid" and any(
        t in combined for t in (
            "analyst", "specialist", "associate", "coordinator", "investigator", "officer",
            "analyste", "spécialiste", "agent", "conseiller", "enquêteur",
        )
    )):
        seniority_score = 10.0
    elif evidence.seniority_level == "junior":
        seniority_score = 8.0
    breakdown["seniority"] = round(seniority_score, 1)

    # 5. Preferences (10 points): preferences supported by the posting.
    pref_score = 0.0
    if targeting.priority is Priority.A:
        pref_score += 5.0
    if targeting.priority in {Priority.A, Priority.B}:
        pref_score += 3.0
    if "ottawa_ncr_priority" in targeting.flags or (
        "remote_eligibility_unknown" not in targeting.flags
        and (
            ("canada" in (job.location or "").lower() or bool(_CANADA_GEO_RE.search(job.location or "")))
            and not _ONTARIO_US_RE.search(job.location or "")
        )
    ):
        pref_score += 2.0
    breakdown["preferences"] = round(pref_score, 1)

    total = round(sum(breakdown.values()), 1)

    # Determine readiness bands.
    ready = total >= 80.0 and not vetoes
    review = 65.0 <= total < 80.0
    archive = total < 65.0

    # Apply targeting vetoes to readiness.
    if targeting.vetoes:
        ready = False
        if total >= 80.0:
            review = True
            archive = False

    verified_fact_sample = ",".join(evidence.source_fact_ids[:5])
    evidence_note = (
        f"{targeting.reason}; "
        f"domain_years={domain_years}; "
        f"verified_roles={len(evidence.roles)}; "
        f"total_years={evidence.total_verified_years}; "
        f"fact_ids=[{verified_fact_sample}]"
    )

    return FitScore(
        total=total,
        breakdown=breakdown,
        ready=ready,
        review=review,
        archive=archive,
        vetoes=tuple(vetoes),
        flags=tuple(flags),
        evidence_note=evidence_note,
    )


__all__ = [
    "Decision",
    "DecisionContext",
    "DecisionReport",
    "DimensionScore",
    "FitScore",
    "JobFacts",
    "compute_fit_score",
    "detect_required_credentials",
    "evaluate_job",
]

