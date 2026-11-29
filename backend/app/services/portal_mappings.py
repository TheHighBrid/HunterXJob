"""Canadian bank and fintech career portal mappings to ATS adapters.

Maps official career portals to their underlying ATS platform so the
same adapter logic can be reused. No new adapter code needed.

Tier 3: Canadian Banks & Fintechs
Tier 4: Government & Public Sector
Tier 5: Discovery Sources (route to official portals)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PortalMapping:
    """Mapping from a career portal to its ATS adapter."""
    portal_name: str
    portal_url: str
    ats_platform: str  # greenhouse, lever, workday, ashby, icims, smartrecruiters, etc.
    ats_config: dict[str, Any]  # Platform-specific config (board_token, subdomain, tenant:site, etc.)
    notes: str = ""
    requires_auth: bool = False
    auth_type: str = ""  # "account", "sso", "mfa", etc.


# =============================================================================
# TIER 3: Canadian Banks & Fintechs
# =============================================================================
CANADIAN_BANK_MAPPINGS: dict[str, PortalMapping] = {
    # Major Banks (Big 5) - Most use Workday
    "td": PortalMapping(
        portal_name="TD Bank",
        portal_url="https://jobs.td.com",
        ats_platform="workday",
        ats_config={"tenant": "td", "site": "TD"},
        notes="TD Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "rbc": PortalMapping(
        portal_name="RBC",
        portal_url="https://jobs.rbc.com",
        ats_platform="workday",
        ats_config={"tenant": "rbc", "site": "RBC"},
        notes="RBC Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "bmo": PortalMapping(
        portal_name="BMO",
        portal_url="https://careers.bmo.com",
        ats_platform="workday",
        ats_config={"tenant": "bmo", "site": "BMO"},
        notes="BMO Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "scotiabank": PortalMapping(
        portal_name="Scotiabank",
        portal_url="https://careers.scotiabank.com",
        ats_platform="workday",
        ats_config={"tenant": "scotiabank", "site": "Scotiabank"},
        notes="Scotiabank Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "cibc": PortalMapping(
        portal_name="CIBC",
        portal_url="https://careers.cibc.com",
        ats_platform="workday",
        ats_config={"tenant": "cibc", "site": "CIBC"},
        notes="CIBC Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "national_bank": PortalMapping(
        portal_name="National Bank of Canada",
        portal_url="https://carrieres.nbc.ca",
        ats_platform="workday",
        ats_config={"tenant": "nbc", "site": "NBC"},
        notes="National Bank Careers - Workday tenant (French/English)",
        requires_auth=True,
        auth_type="account",
    ),
    "desjardins": PortalMapping(
        portal_name="Desjardins",
        portal_url="https://emplois.desjardins.com",
        ats_platform="workday",
        ats_config={"tenant": "desjardins", "site": "Desjardins"},
        notes="Desjardins Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    # Digital Banks & Fintechs
    "tangerine": PortalMapping(
        portal_name="Tangerine",
        portal_url="https://careers.tangerine.ca",
        ats_platform="greenhouse",
        ats_config={"board_token": "tangerine"},
        notes="Tangerine Careers - Greenhouse",
    ),
    "eq_bank": PortalMapping(
        portal_name="EQ Bank",
        portal_url="https://careers.eqbank.ca",
        ats_platform="greenhouse",
        ats_config={"board_token": "eqbank"},
        notes="EQ Bank Careers - Greenhouse",
    ),
    "wealthsimple": PortalMapping(
        portal_name="Wealthsimple",
        portal_url="https://careers.wealthsimple.com",
        ats_platform="greenhouse",
        ats_config={"board_token": "wealthsimple"},
        notes="Wealthsimple Careers - Greenhouse",
    ),
    "payments_canada": PortalMapping(
        portal_name="Payments Canada",
        portal_url="https://careers.payments.ca",
        ats_platform="workday",
        ats_config={"tenant": "paymentscanada", "site": "PaymentsCanada"},
        notes="Payments Canada - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "interac": PortalMapping(
        portal_name="Interac",
        portal_url="https://careers.interac.ca",
        ats_platform="greenhouse",
        ats_config={"board_token": "interac"},
        notes="Interac Careers - Greenhouse",
    ),
    "mastercard": PortalMapping(
        portal_name="Mastercard",
        portal_url="https://mastercard.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "mastercard", "site": "Mastercard"},
        notes="Mastercard Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
    "visa": PortalMapping(
        portal_name="Visa",
        portal_url="https://visa.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "visa", "site": "Visa"},
        notes="Visa Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
    "manulife": PortalMapping(
        portal_name="Manulife",
        portal_url="https://manulife.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "manulife", "site": "Manulife"},
        notes="Manulife Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
    "sun_life": PortalMapping(
        portal_name="Sun Life",
        portal_url="https://sunlife.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "sunlife", "site": "SunLife"},
        notes="Sun Life Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
    "canada_life": PortalMapping(
        portal_name="Canada Life",
        portal_url="https://canadalife.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "canadalife", "site": "CanadaLife"},
        notes="Canada Life Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
}


# =============================================================================
# TIER 4: Government & Public Sector (Ottawa-Gatineau NCR)
# =============================================================================
GOVERNMENT_PORTAL_MAPPINGS: dict[str, PortalMapping] = {
    "gc_jobs": PortalMapping(
        portal_name="Government of Canada Jobs (GC Jobs)",
        portal_url="https://jobs.gc.ca",
        ats_platform="generic",  # Custom portal - use generic with specific selectors
        ats_config={"base_url": "https://jobs.gc.ca"},
        notes="Federal public service - custom portal with bilingual forms",
        requires_auth=True,
        auth_type="account",
    ),
    "cra": PortalMapping(
        portal_name="Canada Revenue Agency",
        portal_url="https://www.canada.ca/en/revenue-agency/corporate/careers.html",
        ats_platform="generic",
        ats_config={"base_url": "https://www.canada.ca/en/revenue-agency/corporate/careers.html"},
        notes="CRA careers - links to GC Jobs",
        requires_auth=True,
        auth_type="account",
    ),
    "city_ottawa": PortalMapping(
        portal_name="City of Ottawa",
        portal_url="https://ottawa.ca/en/city-hall/jobs-city-ottawa",
        ats_platform="generic",
        ats_config={"base_url": "https://cityofottawa.hua.hrsmart.com"},
        notes="City of Ottawa - HRSmart/HRSmart variant",
        requires_auth=True,
        auth_type="account",
    ),
    "ops_careers": PortalMapping(
        portal_name="Ontario Public Service (OPS)",
        portal_url="https://www.gojobs.gov.on.ca",
        ats_platform="generic",
        ats_config={"base_url": "https://www.gojobs.gov.on.ca"},
        notes="Ontario Public Service - GoJobs portal",
        requires_auth=True,
        auth_type="account",
    ),
    "gatineau_careers": PortalMapping(
        portal_name="Ville de Gatineau",
        portal_url="https://www.gatineau.ca/emplois",
        ats_platform="generic",
        ats_config={"base_url": "https://gatineau.cvmanager.com"},
        notes="Gatineau careers - CVManager",
        requires_auth=True,
        auth_type="account",
    ),
    "quebec_emploi": PortalMapping(
        portal_name="Québec Emploi / Emploi-Québec",
        portal_url="https://www.emploiquebec.gouv.qc.ca",
        ats_platform="generic",
        ats_config={"base_url": "https://quebecemploi.gouv.qc.ca"},
        notes="Quebec provincial job portal",
        requires_auth=False,
        auth_type="",
    ),
    "bank_of_canada": PortalMapping(
        portal_name="Bank of Canada",
        portal_url="https://www.bankofcanada.ca/careers",
        ats_platform="workday",
        ats_config={"tenant": "bankofcanada", "site": "BankOfCanada"},
        notes="Bank of Canada Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
}


# =============================================================================
# TIER 5: Discovery Sources (Route to Official Portals)
# =============================================================================
DISCOVERY_SOURCE_MAPPINGS: dict[str, PortalMapping] = {
    "canada_job_bank": PortalMapping(
        portal_name="Canada Job Bank",
        portal_url="https://www.jobbank.gc.ca",
        ats_platform="generic",
        ats_config={"base_url": "https://www.jobbank.gc.ca"},
        notes="Federal job board - routes to employer career sites",
        requires_auth=False,
        auth_type="",
    ),
    "indeed": PortalMapping(
        portal_name="Indeed Canada",
        portal_url="https://ca.indeed.com",
        ats_platform="generic",
        ats_config={"base_url": "https://ca.indeed.com"},
        notes="Job aggregator - routes to employer career sites",
        requires_auth=False,
        auth_type="",
    ),
    "linkedin_jobs": PortalMapping(
        portal_name="LinkedIn Jobs",
        portal_url="https://www.linkedin.com/jobs",
        ats_platform="generic",
        ats_config={"base_url": "https://www.linkedin.com/jobs"},
        notes="Professional network job board - routes to employer career sites",
        requires_auth=False,
        auth_type="",
    ),
    "glassdoor": PortalMapping(
        portal_name="Glassdoor Canada",
        portal_url="https://www.glassdoor.ca",
        ats_platform="generic",
        ats_config={"base_url": "https://www.glassdoor.ca"},
        notes="Company reviews + job board - routes to employer career sites",
        requires_auth=False,
        auth_type="",
    ),
    "eluta": PortalMapping(
        portal_name="Eluta.ca",
        portal_url="https://www.eluta.ca",
        ats_platform="generic",
        ats_config={"base_url": "https://www.eluta.ca"},
        notes="Canadian job search engine - routes to employer career sites",
        requires_auth=False,
        auth_type="",
    ),
}


# =============================================================================
# Combined registry and helper functions
# =============================================================================
ALL_PORTAL_MAPPINGS: dict[str, PortalMapping] = {
    **CANADIAN_BANK_MAPPINGS,
    **GOVERNMENT_PORTAL_MAPPINGS,
    **DISCOVERY_SOURCE_MAPPINGS,
}


def get_portal_mapping(portal_key: str) -> PortalMapping | None:
    """Get portal mapping by key."""
    return ALL_PORTAL_MAPPINGS.get(portal_key)


def get_portals_by_ats(ats_platform: str) -> list[PortalMapping]:
    """Get all portals using a specific ATS platform."""
    return [m for m in ALL_PORTAL_MAPPINGS.values() if m.ats_platform == ats_platform]


def get_tier3_mappings() -> dict[str, PortalMapping]:
    """Get Tier 3 (Canadian Banks & Fintechs) mappings."""
    return CANADIAN_BANK_MAPPINGS


def get_tier4_mappings() -> dict[str, PortalMapping]:
    """Get Tier 4 (Government & Public Sector) mappings."""
    return GOVERNMENT_PORTAL_MAPPINGS


def get_tier5_mappings() -> dict[str, PortalMapping]:
    """Get Tier 5 (Discovery Sources) mappings."""
    return DISCOVERY_SOURCE_MAPPINGS


def generate_workday_tenant_sites_config() -> str:
    """Generate WORKDAY_TENANT_SITES config string from mappings."""
    workday_mappings = get_portals_by_ats("workday")
    pairs = [f"{m.ats_config.get('tenant', '')}:{m.ats_config.get('site', '')}" for m in workday_mappings]
    return ";".join(pairs)


def generate_greenhouse_board_tokens_config() -> str:
    """Generate GREENHOUSE_BOARD_TOKENS config string from mappings."""
    greenhouse_mappings = get_portals_by_ats("greenhouse")
    tokens = [m.ats_config.get("board_token", "") for m in greenhouse_mappings]
    return ",".join(tokens)


def generate_ashby_orgs_config() -> str:
    """Generate ASHBY_ORGS config string from mappings."""
    ashby_mappings = get_portals_by_ats("ashby")
    orgs = [m.ats_config.get("org_name", "") for m in ashby_mappings]
    return ",".join(orgs)