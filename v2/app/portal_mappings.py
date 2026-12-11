"""Canadian bank, fintech, and public-sector career portal mappings for HunterXJob v2.

Maps official career portals to their underlying ATS platform so v2 adapters
and credential enrollment can reuse shared workflows.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit


@dataclass(frozen=True)
class PortalMapping:
    """Mapping from an employer career portal to its underlying ATS platform."""

    portal_key: str
    portal_name: str
    portal_url: str
    ats_platform: str
    ats_config: dict[str, Any]
    notes: str = ""
    requires_auth: bool = False
    auth_type: str = ""


CANADIAN_BANK_MAPPINGS: dict[str, PortalMapping] = {
    "td": PortalMapping(
        portal_key="td",
        portal_name="TD Bank",
        portal_url="https://jobs.td.com",
        ats_platform="workday",
        ats_config={"tenant": "td", "site": "TD"},
        notes="TD Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "rbc": PortalMapping(
        portal_key="rbc",
        portal_name="RBC",
        portal_url="https://jobs.rbc.com",
        ats_platform="workday",
        ats_config={"tenant": "rbc", "site": "RBC"},
        notes="RBC Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "bmo": PortalMapping(
        portal_key="bmo",
        portal_name="BMO",
        portal_url="https://careers.bmo.com",
        ats_platform="workday",
        ats_config={"tenant": "bmo", "site": "BMO"},
        notes="BMO Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "scotiabank": PortalMapping(
        portal_key="scotiabank",
        portal_name="Scotiabank",
        portal_url="https://careers.scotiabank.com",
        ats_platform="workday",
        ats_config={"tenant": "scotiabank", "site": "Scotiabank"},
        notes="Scotiabank Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "cibc": PortalMapping(
        portal_key="cibc",
        portal_name="CIBC",
        portal_url="https://careers.cibc.com",
        ats_platform="workday",
        ats_config={"tenant": "cibc", "site": "CIBC"},
        notes="CIBC Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "national_bank": PortalMapping(
        portal_key="national_bank",
        portal_name="National Bank of Canada",
        portal_url="https://carrieres.nbc.ca",
        ats_platform="workday",
        ats_config={"tenant": "nbc", "site": "NBC"},
        notes="National Bank Careers - Workday tenant (FR/EN)",
        requires_auth=True,
        auth_type="account",
    ),
    "desjardins": PortalMapping(
        portal_key="desjardins",
        portal_name="Desjardins",
        portal_url="https://emplois.desjardins.com",
        ats_platform="workday",
        ats_config={"tenant": "desjardins", "site": "Desjardins"},
        notes="Desjardins Careers - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "tangerine": PortalMapping(
        portal_key="tangerine",
        portal_name="Tangerine",
        portal_url="https://careers.tangerine.ca",
        ats_platform="greenhouse",
        ats_config={"board_token": "tangerine"},  # nosec B105
        notes="Tangerine Careers - Greenhouse",
    ),
    "eq_bank": PortalMapping(
        portal_key="eq_bank",
        portal_name="EQ Bank",
        portal_url="https://careers.eqbank.ca",
        ats_platform="greenhouse",
        ats_config={"board_token": "eqbank"},  # nosec B105
        notes="EQ Bank Careers - Greenhouse",
    ),
    "wealthsimple": PortalMapping(
        portal_key="wealthsimple",
        portal_name="Wealthsimple",
        portal_url="https://careers.wealthsimple.com",
        ats_platform="greenhouse",
        ats_config={"board_token": "wealthsimple"},  # nosec B105
        notes="Wealthsimple Careers - Greenhouse",
    ),
    "payments_canada": PortalMapping(
        portal_key="payments_canada",
        portal_name="Payments Canada",
        portal_url="https://careers.payments.ca",
        ats_platform="workday",
        ats_config={"tenant": "paymentscanada", "site": "PaymentsCanada"},
        notes="Payments Canada - Workday tenant",
        requires_auth=True,
        auth_type="account",
    ),
    "interac": PortalMapping(
        portal_key="interac",
        portal_name="Interac",
        portal_url="https://careers.interac.ca",
        ats_platform="greenhouse",
        ats_config={"board_token": "interac"},  # nosec B105
        notes="Interac Careers - Greenhouse",
    ),
    "mastercard": PortalMapping(
        portal_key="mastercard",
        portal_name="Mastercard",
        portal_url="https://mastercard.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "mastercard", "site": "Mastercard"},
        notes="Mastercard Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
    "visa": PortalMapping(
        portal_key="visa",
        portal_name="Visa",
        portal_url="https://visa.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "visa", "site": "Visa"},
        notes="Visa Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
    "manulife": PortalMapping(
        portal_key="manulife",
        portal_name="Manulife",
        portal_url="https://manulife.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "manulife", "site": "Manulife"},
        notes="Manulife Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
    "sun_life": PortalMapping(
        portal_key="sun_life",
        portal_name="Sun Life",
        portal_url="https://sunlife.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "sunlife", "site": "SunLife"},
        notes="Sun Life Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
    "canada_life": PortalMapping(
        portal_key="canada_life",
        portal_name="Canada Life",
        portal_url="https://canadalife.wd1.myworkdayjobs.com",
        ats_platform="workday",
        ats_config={"tenant": "canadalife", "site": "CanadaLife"},
        notes="Canada Life Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
}

GOVERNMENT_PORTAL_MAPPINGS: dict[str, PortalMapping] = {
    "gc_jobs": PortalMapping(
        portal_key="gc_jobs",
        portal_name="Government of Canada Jobs (GC Jobs)",
        portal_url="https://jobs.gc.ca",
        ats_platform="gc_jobs",
        ats_config={"base_url": "https://jobs.gc.ca"},
        notes="Federal public service - bilingual portal",
        requires_auth=True,
        auth_type="account",
    ),
    "cra": PortalMapping(
        portal_key="cra",
        portal_name="Canada Revenue Agency",
        portal_url="https://www.canada.ca/en/revenue-agency/corporate/careers.html",
        ats_platform="gc_jobs",
        ats_config={"base_url": "https://jobs.gc.ca"},
        notes="CRA careers - routes through GC Jobs",
        requires_auth=True,
        auth_type="account",
    ),
    "ottawa_careers": PortalMapping(
        portal_key="ottawa_careers",
        portal_name="City of Ottawa",
        portal_url="https://cityofottawa.hua.hrsmart.com",
        ats_platform="ottawa_careers",
        ats_config={"base_url": "https://cityofottawa.hua.hrsmart.com"},
        notes="City of Ottawa - HRSmart",
        requires_auth=True,
        auth_type="account",
    ),
    "ops_careers": PortalMapping(
        portal_key="ops_careers",
        portal_name="Ontario Public Service (OPS)",
        portal_url="https://www.gojobs.gov.on.ca",
        ats_platform="ops_careers",
        ats_config={"base_url": "https://www.gojobs.gov.on.ca"},
        notes="Ontario Public Service - GoJobs",
        requires_auth=True,
        auth_type="account",
    ),
    "gatineau_careers": PortalMapping(
        portal_key="gatineau_careers",
        portal_name="Ville de Gatineau",
        portal_url="https://gatineau.cvmanager.com",
        ats_platform="gatineau_careers",
        ats_config={"base_url": "https://gatineau.cvmanager.com"},
        notes="Gatineau careers - CVManager",
        requires_auth=True,
        auth_type="account",
    ),
    "quebec_emploi": PortalMapping(
        portal_key="quebec_emploi",
        portal_name="Québec Emploi",
        portal_url="https://www.quebecemploi.gouv.qc.ca",
        ats_platform="quebec_emploi",
        ats_config={"base_url": "https://www.quebecemploi.gouv.qc.ca"},
        notes="Quebec provincial job portal",
        requires_auth=False,
    ),
    "bank_of_canada": PortalMapping(
        portal_key="bank_of_canada",
        portal_name="Bank of Canada",
        portal_url="https://www.bankofcanada.ca/careers",
        ats_platform="workday",
        ats_config={"tenant": "bankofcanada", "site": "BankOfCanada"},
        notes="Bank of Canada Careers - Workday",
        requires_auth=True,
        auth_type="account",
    ),
}

ALL_PORTAL_MAPPINGS: dict[str, PortalMapping] = {
    **CANADIAN_BANK_MAPPINGS,
    **GOVERNMENT_PORTAL_MAPPINGS,
}


def get_portal_mapping(portal_key: str) -> PortalMapping | None:
    return ALL_PORTAL_MAPPINGS.get((portal_key or "").strip().lower())


def match_portal_for_url(url: str, company: str = "") -> PortalMapping | None:
    """Resolve a known portal mapping from a job URL or employer name."""
    lower_url = (url or "").strip().lower()
    lower_company = (company or "").strip().lower()
    parsed = urlsplit(lower_url) if lower_url else None
    scheme = (parsed.scheme or "").lower() if parsed else ""
    hostname = (parsed.hostname or "").lower().rstrip(".") if (parsed and scheme in {"", "http", "https"}) else ""
    req_path = parsed.path or "/" if parsed else "/"

    if hostname:
        for mapping in ALL_PORTAL_MAPPINGS.values():
            mapping_parts = urlsplit(mapping.portal_url.lower())
            host = (mapping_parts.hostname or "").rstrip(".")
            mapping_path = mapping_parts.path.rstrip("/")
            if (
                host
                and (hostname == host or hostname.endswith(f".{host}"))
                and (
                    not mapping_path
                    or req_path == mapping_path
                    or req_path.startswith(f"{mapping_path}/")
                )
            ):
                return mapping
            tenant = str(mapping.ats_config.get("tenant") or "").lower()
            if tenant and re.fullmatch(rf"{re.escape(tenant)}\.(?:wd\d+\.)?myworkdayjobs\.com", hostname):
                return mapping
    for key, mapping in ALL_PORTAL_MAPPINGS.items():
        if not lower_company:
            continue
        portal_name = mapping.portal_name.lower()
        if key == lower_company or re.search(rf"(?<![a-z0-9]){re.escape(portal_name)}(?![a-z0-9])", lower_company):
            return mapping
    return None


__all__ = [
    "ALL_PORTAL_MAPPINGS",
    "CANADIAN_BANK_MAPPINGS",
    "GOVERNMENT_PORTAL_MAPPINGS",
    "PortalMapping",
    "get_portal_mapping",
    "match_portal_for_url",
]
