"""Phase 3: Precision targeting and role filtering.

Priority A: banking and payments fraud prevention, fraud detection, fraud
investigations, card fraud operations, disputes and chargebacks, fraud team
leadership.
Priority B: collections, lending/credit operations, financial investigations
and risk operations where mandatory requirements match verified history.
AML/regulatory/security considered when mandatory requirements are evidenced.
Filters out roadmap ownership, product strategy, Product Manager roles; retains
"Product Fraud" analyst roles if fraud operations are the actual job.

Seed queries EN/FR. Ottawa–Gatineau priority; remote elsewhere in Canada when
the posting explicitly allows the candidate's location. US roles stay
exceptional and review-only. CAD 60,000+ target.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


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
    "fraud detection", "fraud investigations", "card fraud", "fraud operations",
    "fraud team", "fraud lead", "fraud manager", "fraud operations analyst",
    "financial crime", "fincrime", "trust & safety", "trust and safety",
    # Disputes and chargebacks
    "chargeback analyst", "chargebacks", "disputes analyst", "disputes",
    "chargeback operations", "dispute resolution", "claims",
    # Payments risk / card fraud operations
    "payments risk", "card fraud operations", "payment fraud", "transaction risk",
    # Fraud team leadership
    "fraud team leadership", "head of fraud", "fraud operations manager",
)

_PRIORITY_B_TERMS = (
    "collections", "collections supervisor", "collections manager",
    "lending", "credit operations", "loan operations", "underwriting",
    "credit analyst", "lending operations", "credit and collections",
    "financial investigations", "risk operations", "risk analyst",
    "operational risk", "financial risk",
)

_PRIORITY_C_TERMS = (
    "aml", "kyc", "anti-money laundering", "sanctions", "regulatory",
    "compliance analyst", "regulatory compliance", "security clearance",
    "security analyst", "infosec", "information security",
)

_EXCLUDED_TITLE_PATTERNS = (
    # Roadmap ownership / product strategy / PM roles
    re.compile(r"\bproduct\s+(?:manager|management|owner|lead|director|specialist)\b", re.I),
    re.compile(r"\broadmap\s+owner\b", re.I),
    re.compile(r"\bproduct\s+strategy\b", re.I),
    re.compile(r"\btechnical\s+product\s+(?:manager|lead)\b", re.I),
    # General software engineering (not fraud operations)
    re.compile(r"\bsoftware\s+(?:engineer|developer|architect)\b", re.I),
    re.compile(r"\bfull.?stack\s+developer\b", re.I),
)

# "Product Fraud" analyst roles ARE relevant if fraud operations are the actual job
_PRODUCT_FRAUD_RE = re.compile(r"\bproduct\s+fraud\b", re.I)

_FRAUD_OPERATIONS_RE = re.compile(
    r"\b(fraud|financial crime|fincrime|chargeback|dispute|payment risk|card fraud|trust & safety)\b",
    re.I,
)

_COMPENSATION_RE = re.compile(
    r"(?:CAD|\$|USD|\$?\s*\d[\d,]*(?:\.\d{2})?)\s*(?:-|to|–|—)\s*(?:CAD|\$|USD|\$?\s*\d[\d,]*(?:\.\d{2})?)",
    re.I,
)
_SALARY_FLOOR_CAD = 60000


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
    "ottawa", "gatineau", "national capital region", "kanata", "nepean",
    "gloucester", "hull", "orléans", "orleans",
)

_FOREIGN_LOCATION_RE = re.compile(
    r"\b(?:united states|u\.s\.a?\.?|usa|california|texas|new york|seattle|chicago|"
    r"boston|austin|denver|atlanta|miami|los angeles|united kingdom|london|"
    r"ireland|dublin|germany|berlin|france|paris|singapore|india|bangalore|bengaluru|"
    r"australia|sydney|melbourne|ontario, california)\b",
    re.I,
)

_CANADA_LOCATION_RE = re.compile(
    r"\b(?:canada|ontario|quebec|québec|british columbia|alberta|manitoba|"
    r"saskatchewan|nova scotia|new brunswick|newfoundland|prince edward island|"
    r"ottawa|gatineau|toronto|montreal|montréal|vancouver|calgary|edmonton|"
    r"winnipeg|waterloo|kitchener|mississauga|brampton|halifax|victoria)\b",
    re.I,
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
            # Exception: "Product Fraud" analyst roles are relevant
            if _PRODUCT_FRAUD_RE.search(title_lower) and _FRAUD_OPERATIONS_RE.search(combined):
                break  # fall through to priority classification
            return TargetingDecision(
                priority=Priority.EXCLUDED,
                reason=f"excluded role pattern: {title}",
                vetoes=["excluded_title"],
            )

    # 2. Priority A: fraud operations
    if any(term in combined for term in _PRIORITY_A_TERMS):
        priority = Priority.A
        reason = "Priority A: fraud operations role"
        match_score = 90.0
    # 3. Priority B: collections, lending, credit, risk
    elif any(term in combined for term in _PRIORITY_B_TERMS):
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
    is_remote = remote or any(term in location_lower or term in title_lower for term in (
        "remote", "telework", "work from home", "wfh", "anywhere", "100% remote", "fully remote"
    ))
    explicit_foreign = bool(_FOREIGN_LOCATION_RE.search(location_lower)) and not bool(
        _CANADA_LOCATION_RE.search(location_lower)
    )
    is_ottawa_ncr = any(term in location_lower for term in _OTTAWA_GATINEAU_TERMS)

    if explicit_foreign:
        # US roles: exceptional, review-only
        return TargetingDecision(
            priority=Priority.REVIEW_ONLY,
            reason=f"non-Canadian location: {location} — US roles are exceptional and review-only",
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

    if is_remote and not explicit_remote_allowed and location_lower and not any(
        term in location_lower for term in ("canada", "remote", "anywhere")
    ):
        # Remote but doesn't explicitly allow candidate's location
        flags.append("remote_eligibility_unknown")

    if is_ottawa_ncr:
        flags.append("ottawa_ncr_priority")

    # 6. Compensation gating (CAD 60,000+ target)
    if salary_max is not None and salary_max < _SALARY_FLOOR_CAD and salary_currency == "CAD":
        vetoes.append("compensation_below_floor")
        return TargetingDecision(
            priority=Priority.REVIEW_ONLY,
            reason=f"posted maximum {salary_max} {salary_currency} is below CAD 60,000 floor",
            vetoes=vetoes,
            flags=["compensation_below_floor"],
            match_score=match_score,
        )

    if salary_min is None and salary_max is None:
        flags.append("compensation_unknown")
    elif salary_min is not None and salary_min < _SALARY_FLOOR_CAD and salary_currency == "CAD":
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

def parse_salary(text: str) -> tuple[int | None, int | None, str | None]:
    """Parse a salary range from text. Returns (min, max, currency).

    Returns (None, None, None) if no salary found.
    """
    if not text:
        return None, None, None
    match = _COMPENSATION_RE.search(text)
    if not match:
        return None, None, None
    group = match.group(0)
    # Determine currency
    currency = "CAD"
    if "USD" in group.upper() or "$" in group:
        # Default to CAD for Canadian context; USD if explicitly marked
        if "USD" in group.upper():
            currency = "USD"
    # Extract numbers
    numbers = re.findall(r"[\d,]+(?:\.\d{2})?", group)
    if len(numbers) >= 2:
        try:
            lo = int(numbers[0].replace(",", "").split(".")[0])
            hi = int(numbers[1].replace(",", "").split(".")[0])
            return lo, hi, currency
        except (ValueError, IndexError):
            pass
    if len(numbers) == 1:
        try:
            v = int(numbers[0].replace(",", "").split(".")[0])
            return v, v, currency
        except (ValueError, IndexError):
            pass
    return None, None, currency


__all__ = [
    "Priority",
    "TargetingDecision",
    "classify_role",
    "seed_queries",
    "all_seed_queries",
    "parse_salary",
]