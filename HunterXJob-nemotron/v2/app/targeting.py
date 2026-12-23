"""Phase 3: Precision targeting and role filtering.

Priority A: banking and payments fraud prevention, fraud detection, fraud
investigations, card fraud operations, disputes and chargebacks, fraud team
leadership.
Priority B: collections, lending/credit operations, financial investigations
and risk operations where mandatory requirements match verified history.
AML/regulatory/security considered when mandatory requirements are evidenced.
Filters out roadmap ownership, product strategy, Product Manager roles; retains
"Product Fraud" analyst roles if fraud operations are the actual job.

Seed queries EN/FR. Ottawa-Gatineau priority; remote elsewhere in Canada when
the posting explicitly allows the candidate's location. US roles stay
exceptional and review-only. CAD 60,000+ target.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from enum import Enum


class Priority(str, Enum):
    A = "A"   # fraud operations (primary target)
    B = "B"   # collections, lending, credit, risk operations
    C = "C"   # AML/regulatory/security when mandatory requirements evidenced
    EXCLUDED = "excluded"  # product manager, roadmap ownership, etc.
    REVIEW_ONLY = "review_only"  # US roles, ambiguous cases


@dataclass(slots=True)
class TargetingDecision:
    priority: Priority
    reason: str
    vetoes: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    match_score: float = 0.0


# --- Priority A: fraud operations ------------------------------------------

_PRIORITY_A_TERMS = (
    # Fraud prevention / detection / investigations
    "fraud analyst", "fraud investigator", "fraud operations", "fraud prevention",
    "fraud detection", "fraud investigations", "card fraud", "fraud specialist",
    "fraud agent", "fraud risk", "fraud strategy", "loss mitigation",
    "fraud team", "fraud lead", "fraud manager", "fraud operations analyst",
    "financial crime", "fincrime", "trust & safety", "trust and safety",
    # Disputes and chargebacks
    "chargeback analyst", "chargebacks", "disputes analyst", "disputes",
    "chargeback operations", "dispute resolution", "claims",
    # Payments risk / card fraud operations
    "payments risk", "card fraud operations", "payment fraud", "transaction risk",
    # Fraud team leadership
    "fraud team leadership", "head of fraud", "fraud operations manager",
    # French Priority A terms
    "analyste en fraude", "analyste fraude", "enquêteur en fraude", "enquêteur fraude",
    "prévention de la fraude", "détection de la fraude", "fraude bancaire", "fraude aux cartes",
    "fraude paiement", "fraude produit", "opérations de fraude", "équipe fraude",
    "gestionnaire de fraude", "chef d'équipe fraude", "chef d\u2019équipe fraude",
    "rétrofacturation", "rétrofacturations", "contestation de transactions",
    "contestations", "litiges", "analyste litiges", "gestion des litiges",
    "crime financier", "criminalité financière", "risque transactionnel", "risque paiement",
)

_PRIORITY_B_TERMS = (
    "collection", "collections", "collection agent", "collections supervisor", "collections manager",
    "credit representative", "accounts receivable", "account receivable", "accounts payable",
    "account payable", "revenue integrity", "receivables", "recevables",
    "comptes recevables", "comptes payables",
    "lending", "credit operations", "loan operations", "underwriting",
    "credit analyst", "lending operations", "credit and collections",
    "financial investigations", "risk operations", "risk analyst",
    "operational risk", "financial risk",
    # French Priority B terms
    "recouvrement", "superviseur recouvrement", "gestionnaire recouvrement",
    "opérations de crédit", "analyste de crédit", "analyste crédit",
    "opérations de prêt", "souscription", "enquêtes financières", "enquête financière",
    "opérations de risque", "risque opérationnel", "analyste de risque", "analyste risque",
    "gestion des risques",
)

_PRIORITY_C_TERMS = (
    "aml", "kyc", "anti-money laundering", "sanctions", "regulatory",
    "compliance analyst", "regulatory compliance", "security clearance",
    "security analyst", "infosec", "information security",
    # French Priority C terms
    "lba", "lcb", "lutte contre le blanchiment", "blanchiment d'argent",
    "blanchiment d\u2019argent", "connaissance du client", "conformité réglementaire",
    "analyste conformité", "analyste lba", "analyste kyc", "analyste aml",
    "cote de sécurité", "habilitation de sécurité", "analyste en sécurité",
)

_EXCLUDED_TITLE_PATTERNS = (
    # Roadmap ownership / product strategy / PM roles
    re.compile(r"\bproduct\s+(?:manager|management|owner|lead|director|specialist)\b", re.IGNORECASE),
    re.compile(r"\broadmap\s+owner\b", re.IGNORECASE),
    re.compile(r"\bproduct\s+strategy\b", re.IGNORECASE),
    re.compile(r"\btechnical\s+product\s+(?:manager|lead)\b", re.IGNORECASE),
    # French product / roadmap roles
    re.compile(r"\b(?:chef|gestionnaire|directeur|responsable)\s+de\s+produit\b", re.IGNORECASE),
    re.compile(r"\b(?:propriétaire|responsable)\s+(?:de\s+la\s+)?feuille\s+de\s+route\b", re.IGNORECASE),
    re.compile(r"\bstratégie\s+produit\b", re.IGNORECASE),
    # General software engineering (not fraud operations)
    re.compile(
        r"\b(?:software|full[- ]?stack|front[- ]?end|back[- ]?end|mobile|cloud|devops|sre|platform)\s+"
        r"(?:engineer|developer|architect)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bfull.?stack\s+developer\b", re.IGNORECASE),
    re.compile(
        r"\b(?:développeur|ingénieur|architecte)\s+"
        r"(?:logiciel|full.?stack|front.?end|back.?end|web|mobile|infonuagique|cloud)\b",
        re.IGNORECASE,
    ),
    # General developer / engineering management / data science / ML / QA roles
    re.compile(
        r"\b(?:senior|sr\.?|staff|lead|principal|junior)?\s*"
        r"(?:developer|engineering\s+manager|data\s+scientist|machine\s+learning|ml\s+engineer|"
        r"qa\s+engineer|quality\s+engineer|développeur|scientifique\s+des\s+données)\b",
        re.IGNORECASE,
    ),
    # Sales / business development / account executive roles (never target sales)
    re.compile(
        r"\b(?:sales|account\s+executive|account\s+manager|business\s+development|bdr|sdr|"
        r"ventes?|représentant(?:e)?\s+(?:des\s+)?ventes|développement\s+des\s+affaires)\b",
        re.IGNORECASE,
    ),
)

# "Product Fraud" analyst roles ARE relevant if fraud operations are the actual job
_PRODUCT_FRAUD_RE = re.compile(r"\b(?:product\s+fraud|fraude\s+produit)\b", re.IGNORECASE)

_FRAUD_OPERATIONS_RE = re.compile(
    r"\b(fraud|fraude|financial crime|crime financier|criminalité financière|fincrime|"
    r"chargeback|rétrofacturation|dispute|contestation|litige|payment risk|risque paiement|"
    r"card fraud|fraude aux cartes|trust & safety)\b",
    re.IGNORECASE,
)

_COMPENSATION_RE = re.compile(
    r"(?:(?:CAD|USD)\s*\$?\s*\d[\d,\s]*(?:\.\d{2})?\s*[kK]?"
    r"|\$\s*\d[\d,\s]*(?:\.\d{2})?\s*[kK]?"
    r"|\d[\d,\s]{2,}(?:\.\d{2})?\s*[kK]?\s*\$)"
    r"(?:\s*(?:-|to|à|\u2013|\u2014)\s*"
    r"(?:(?:CAD|USD)\s*\$?\s*\d[\d,\s]*(?:\.\d{2})?\s*[kK]?"
    r"|\$\s*\d[\d,\s]*(?:\.\d{2})?\s*[kK]?"
    r"|\d[\d,\s]{2,}(?:\.\d{2})?\s*[kK]?\s*\$?))?"
    r"(?:\s*(?:CAD|USD|/\s*(?:hr|hour|heure|h|yr|year|an)|per\s+(?:year|hour)|par\s+(?:an|année|heure)|annually))?",
    re.IGNORECASE,
)
_HOURLY_RATE_RE = re.compile(r"(?:/\s*(?:hr|hour|heure|h)\b|\b(?:per\s+hour|par\s+heure|hourly)\b)", re.IGNORECASE)
_SALARY_CONTEXT_RE = re.compile(
    r"(?:CAD|USD|/|\b(?:salary|compensation|pay|wage|salaire|rémunération|annually|per\s+year|par\s+(?:an|année)|hour|heure)\b|[kK]\b)",
    re.IGNORECASE,
)
_SALARY_FLOOR_CAD = 60000


# --- Flexible title/description regexes (EN/FR) ----------------------------

_PRIORITY_A_PATTERNS = (
    re.compile(r"\bfraud(?:e|es|ster)?\b", re.IGNORECASE),
    re.compile(r"\bloss\s+mitigation\b", re.IGNORECASE),
    re.compile(r"\btrust\s*(?:&|and)?\s*safety\b", re.IGNORECASE),
    re.compile(r"\b(?:chargebacks?|rétrofacturations?|disputes?|contestations?)\b", re.IGNORECASE),
    re.compile(r"\b(?:financial\s+crime|fincrime|crime\s+financier|criminalité\s+financière)\b", re.IGNORECASE),
)

_PRIORITY_B_PATTERNS = (
    re.compile(r"\bcollections?\b", re.IGNORECASE),
    re.compile(r"\brecouvrement\b", re.IGNORECASE),
    re.compile(r"\bcredit\b|\bcrédit\b", re.IGNORECASE),
    re.compile(r"\baccounts?\s+(?:receivable|payable)s?\b", re.IGNORECASE),
    re.compile(r"\b(?:a/r|a/p|receivables?|recevables?)\b", re.IGNORECASE),
    re.compile(r"\brevenue\s+integrity\b", re.IGNORECASE),
    re.compile(r"\bcomptes?\s+(?:clients?|fournisseurs?|recevables?|payables?|à\s+recevoir|à\s+payer)\b", re.IGNORECASE),
    re.compile(r"\binvestigations?\b", re.IGNORECASE),
    re.compile(r"\banalyste\b[^\n]{0,40}\brisques?\b|\brisques?\b[^\n]{0,40}\banalyste\b", re.IGNORECASE),
    re.compile(r"\b(?:risk|risques?)\s+(?:analyst|specialist|operations|manager|advisor|officer|strategy)\b", re.IGNORECASE),
)


# --- Seed queries (EN/FR) ---------------------------------------------------

SEED_QUERIES_EN = (
    "fraud analyst", "fraud investigator", "fraud operations",
    "chargeback analyst", "disputes analyst", "payments risk",
    "collections supervisor", "credit operations", "financial investigations",
    "risk operations", "AML analyst", "KYC analyst",
)

SEED_QUERIES_FR = (
    "analyste en fraude", "enquêteur en fraude", "prévention de la fraude",
    "contestation de transactions", "rétrofacturation", "recouvrement",
    "analyse AML", "analyse KYC", "enquête financière",
)

# --- Location rules ---------------------------------------------------------

_OTTAWA_GATINEAU_TERMS = (
    "ottawa", "gatineau", "national capital region", "région de la capitale nationale",
    "outaouais", "kanata", "nepean", "gloucester", "hull", "orléans", "orleans",
)

_EXPLICIT_CANADA_REMOTE_RE = re.compile(
    r"\b(?:remote[\s,/-]+canada|canada[\s-]*wide|across\s+canada|anywhere\s+in\s+canada|"
    r"partout\s+au\s+canada|télétravail\s+(?:au\s+)?canada)\b",
    re.IGNORECASE,
)

_FOREIGN_LOCATION_RE = re.compile(
    r"\b(?:united states|états-unis|u\.s\.a?\.?|usa|california|texas|new york|seattle|chicago|"
    r"boston|austin|denver|atlanta|miami|los angeles|united kingdom|royaume-uni|angleterre|london|londres|"
    r"ireland|dublin|germany|allemagne|berlin|france|paris|singapore|india|bangalore|bengaluru|"
    r"australia|sydney|melbourne|ontario, california)\b"
    r"|(?:^|[,\s(-])U\.?S\.?(?:$|[,\s)-])",
    re.IGNORECASE,
)

_ONTARIO_US_RE = re.compile(r"\bontario\s*,\s*california\b", re.IGNORECASE)

_CANADA_LOCATION_RE = re.compile(
    r"\b(?:canada|ontario|quebec|québec|british columbia|colombie-britannique|alberta|manitoba|"
    r"saskatchewan|nova scotia|nouvelle-écosse|new brunswick|nouveau-brunswick|newfoundland|prince edward island|"
    r"ottawa|gatineau|outaouais|région de la capitale nationale|kanata|nepean|gloucester|hull|orléans|orleans|"
    r"toronto|montreal|montréal|lévis|laval|"
    r"vancouver|calgary|edmonton|winnipeg|waterloo|kitchener|mississauga|brampton|halifax|victoria)\b"
    r"|(?:^|[,\s(])(?:ON|QC|BC|AB|MB|SK|NS|NB|NL|PE|NT|YT|NU)(?:$|[,\s)])",
    re.IGNORECASE,
)


_HYBRID_ONSITE_RE = re.compile(
    r"\b(?:hybrid|hybride|on[- ]?site|onsite|sur\s+place|en\s+présentiel|in[- ]person|in[- ]office|"
    r"non[- ]?remote|not\s+remote)\b",
    re.IGNORECASE,
)

_REMOTE_LOC_TERMS = (
    "remote", "telework", "télétravail", "travail à distance", "à distance",
    "work from home", "wfh", "anywhere", "100% remote", "fully remote", "100% télétravail",
)


def classify_role(
    title: str,
    description: str = "",
    company: str = "",
    location: str = "",
    remote: bool = False,
    salary_min: int | None = None,
    salary_max: int | None = None,
    salary_currency: str = "CAD",
    explicit_remote_allowed: bool = False,
    candidate_location: str = "Ottawa, Ontario, Canada",
    salary_floor_cad: int | None = None,
) -> TargetingDecision:
    """Classify a job posting by priority and targeting rules.

    Returns a TargetingDecision with priority, reason, vetoes, flags.
    """
    title_lower = (title or "").lower()
    desc_lower = (description or "").lower()
    combined = f"{title_lower} {desc_lower}".strip()
    location_lower = (location or "").lower()

    vetoes: list[str] = []
    flags: list[str] = []
    priority = Priority.EXCLUDED
    reason = ""
    match_score = 0.0

    # 1. Excluded title patterns (roadmap ownership, product strategy, PM)
    for pat in _EXCLUDED_TITLE_PATTERNS:
        if pat.search(title_lower):
            # Exception: "Product Fraud" / "Fraude produit" analyst roles are relevant
            if _PRODUCT_FRAUD_RE.search(title_lower) and _FRAUD_OPERATIONS_RE.search(combined):
                break  # fall through to priority classification
            return TargetingDecision(
                priority=Priority.EXCLUDED,
                reason=f"excluded role pattern: {title}",
                vetoes=["excluded_title"],
            )

    # 2. Priority A: fraud operations
    if any(term in combined for term in _PRIORITY_A_TERMS) or any(pat.search(combined) for pat in _PRIORITY_A_PATTERNS):
        priority = Priority.A
        reason = "Priority A: fraud operations role"
        match_score = 90.0
    # 3. Priority B: collections, lending, credit, risk
    elif any(term in combined for term in _PRIORITY_B_TERMS) or any(pat.search(combined) for pat in _PRIORITY_B_PATTERNS):
        priority = Priority.B
        reason = "Priority B: collections/lending/credit/risk operations"
        match_score = 70.0
    # 4. Priority C: AML/regulatory/security
    elif any(term in combined for term in _PRIORITY_C_TERMS):
        priority = Priority.C
        reason = "Priority C: AML/regulatory/security (mandatory requirements must be evidenced)"
        match_score = 50.0
        flags.append("mandatory_requirements_evidence_required")
    else:
        return TargetingDecision(
            priority=Priority.EXCLUDED,
            reason="no target role match",
            vetoes=["no_role_match"],
        )

    # 5. Location filtering
    is_remote = remote or any(term in location_lower or term in title_lower for term in _REMOTE_LOC_TERMS)
    if _HYBRID_ONSITE_RE.search(location_lower) or (
        _HYBRID_ONSITE_RE.search(desc_lower[:300]) and not any(t in desc_lower[:300] for t in ("100% remote", "fully remote", "100% télétravail"))
    ):
        is_remote = False

    is_ontario_us = bool(_ONTARIO_US_RE.search(location_lower))
    explicit_canada = bool(_CANADA_LOCATION_RE.search(location_lower)) and not is_ontario_us
    explicit_foreign = is_ontario_us or (
        bool(_FOREIGN_LOCATION_RE.search(location_lower)) and not explicit_canada
    )
    is_ottawa_ncr = any(term in location_lower for term in _OTTAWA_GATINEAU_TERMS)

    if is_remote:
        flags.append("remote_anywhere_eligible")
        if explicit_foreign:
            flags.append("remote_international")
    elif explicit_foreign:
        return TargetingDecision(
            priority=Priority.REVIEW_ONLY,
            reason=f"non-remote international location: {location}",
            vetoes=["international_non_canada"],
            flags=["review_only_us"],
            match_score=match_score,
        )

    if not is_remote and not is_ottawa_ncr and location_lower:
        # Non-remote, non-Ottawa role
        return TargetingDecision(
            priority=Priority.REVIEW_ONLY,
            reason=f"non-remote role outside Ottawa-Gatineau: {location}",
            vetoes=["non_remote_outside_ottawa"],
            flags=["review_only_location"],
            match_score=match_score,
        )

    canada_remote_explicit = explicit_remote_allowed or bool(
        _EXPLICIT_CANADA_REMOTE_RE.search(f"{location}\n{description}")
    )
    if is_remote and not canada_remote_explicit and location_lower and not any(
        term in location_lower for term in ("canada", "remote", "anywhere", "télétravail")
    ):
        # Remote but doesn't explicitly allow candidate's location
        flags.append("remote_eligibility_unknown")

    if is_ottawa_ncr:
        flags.append("ottawa_ncr_priority")

    # 6. Compensation gating (CAD 60,000+ target)
    if salary_min is None and salary_max is None and (description or title):
        parsed_min, parsed_max, parsed_currency = parse_salary(f"{title}\n{description}")
        if parsed_min is not None or parsed_max is not None:
            salary_min, salary_max = parsed_min, parsed_max
            if parsed_currency:
                salary_currency = parsed_currency

    effective_floor = salary_floor_cad
    if effective_floor is None:
        try:
            effective_floor = int(os.environ.get("MIN_SALARY_CAD", _SALARY_FLOOR_CAD))
        except ValueError:
            effective_floor = _SALARY_FLOOR_CAD

    if salary_max is not None and salary_max < effective_floor and salary_currency == "CAD":
        vetoes.append("compensation_below_floor")
        return TargetingDecision(
            priority=Priority.REVIEW_ONLY,
            reason=f"posted maximum {salary_max} {salary_currency} is below CAD {effective_floor:,} floor",
            vetoes=vetoes,
            flags=["compensation_below_floor"],
            match_score=match_score,
        )

    if salary_min is None and salary_max is None:
        flags.append("compensation_unknown")
    elif salary_min is not None and salary_min < effective_floor and salary_currency == "CAD":
        flags.append("compensation_below_floor_min")

    return TargetingDecision(
        priority=priority,
        reason=reason,
        vetoes=vetoes,
        flags=flags,
        match_score=match_score,
    )


def seed_queries(language: str = "en") -> tuple[str, ...]:
    """Return seed queries for discovery, EN or FR."""
    if language == "fr":
        return SEED_QUERIES_FR
    return SEED_QUERIES_EN


def all_seed_queries() -> tuple[str, ...]:
    """Return all seed queries (EN + FR)."""
    return SEED_QUERIES_EN + SEED_QUERIES_FR


# --- Compensation parsing ---------------------------------------------------

_SALARY_NUM_RE = re.compile(r"(\d[\d,\s]*(?:\.\d{1,2})?)\s*([kK])?")


def _parse_salary_values(group: str) -> list[int]:
    """Extract normalized annual integer salary values from a matched compensation span."""
    is_hourly = bool(_HOURLY_RATE_RE.search(group))
    values: list[int] = []
    for raw_num, suffix in _SALARY_NUM_RE.findall(group):
        cleaned = raw_num.replace(",", "").replace(" ", "").strip()
        if not cleaned:
            continue
        try:
            num = float(cleaned)
        except ValueError:
            continue
        if suffix:
            num *= 1000.0
        elif is_hourly and num <= 250:
            num *= 2080.0
        val = round(num)
        if val >= 1000:
            values.append(val)
    return values


_NON_SALARY_CONTEXT_RE = re.compile(
    r"\b(?:bonus|sign[- ]?on|signing|referral|stipend|portfolio|budget|revenue|volume|"
    r"loss|losses|transactions?|claims?|assets?|aum|funding|raised|valuation)\b",
    re.IGNORECASE,
)
_EXPLICIT_SALARY_WORD_RE = re.compile(
    r"\b(?:salary|compensation|pay|wage|salaire|rémunération|annually|per\s+year|"
    r"par\s+(?:an|année)|hourly|per\s+hour|par\s+heure)\b",
    re.IGNORECASE,
)


def _salary_clause(text: str, start: int, end: int) -> str:
    left_raw = text[max(0, start - 40):start]
    right_raw = text[end:min(len(text), end + 40)]
    left = re.split(r"[.!?\n;]", left_raw)[-1]
    right = re.split(r"[.!?\n;]", right_raw)[0]
    return f"{left}{text[start:end]}{right}"


def parse_salary(text: str) -> tuple[int | None, int | None, str | None]:
    """Parse a salary range from text. Returns (min, max, currency).

    Supports EN/FR ranges, shorthand 'k' values, single annual amounts, and
    hourly rates (annualized at 2,080 hours/year). Returns (None, None, None)
    if no salary found.
    """
    if not text:
        return None, None, None
    for match in _COMPENSATION_RE.finditer(text):
        group = match.group(0)
        clause = _salary_clause(text, match.start(), match.end())
        has_salary_ctx = bool(_SALARY_CONTEXT_RE.search(group) or _SALARY_CONTEXT_RE.search(clause))
        if not (has_salary_ctx or "$" in group):
            continue
        if _NON_SALARY_CONTEXT_RE.search(clause) and not _EXPLICIT_SALARY_WORD_RE.search(clause):
            continue
        currency = "USD" if ("USD" in group.upper() or re.search(r"\bUSD\b", clause, re.IGNORECASE)) else "CAD"
        values = _parse_salary_values(group)
        if not values:
            continue
        is_hourly = bool(_HOURLY_RATE_RE.search(group))
        if not is_hourly and max(values) < 10_000 and not has_salary_ctx:
            continue
        if len(values) >= 2:
            lo, hi = min(values[0], values[1]), max(values[0], values[1])
            return lo, hi, currency
        return values[0], values[0], currency
    return None, None, None


__all__ = [
    "Priority",
    "TargetingDecision",
    "all_seed_queries",
    "classify_role",
    "parse_salary",
    "seed_queries",
]
