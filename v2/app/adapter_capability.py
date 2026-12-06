"""Phase 4: Adapter capability record per tenant.

Maintains a capability record per tenant: public discovery, authenticated
status, draft fill, review, submit, and receipt verification. Records official
entry and allowed redirect origins, supported flow, test evidence, last
verification date, and restrictions.

A candidate login does not grant employer-side API permissions. Public APIs
for discovery, applicant browser flows, and authorized test tenants cover
different use cases.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class DiscoveryMode(str, Enum):
    PUBLIC_API = "public_api"
    PUBLIC_FEED = "public_feed"
    SAVED_SEARCH = "saved_search"
    ALERTS = "alerts"
    NONE = "none"


class AuthStatus(str, Enum):
    NONE = "none"
    CANDIDATE_LOGIN = "candidate_login"
    # Enum identifier for portal token auth, not a credential.
    PORTAL_TOKEN = "portal_token"  # noqa: S105  # nosec B105
    EMPLOYER_API = "employer_api"  # NOT granted by candidate login


class SubmitMode(str, Enum):
    NONE = "none"
    DRY_RUN = "dry_run"
    ASSISTED = "assisted"       # owner performs submit
    AUTOMATIC = "automatic"     # only after verified flow + shadow + authorization


class ReceiptVerification(str, Enum):
    NONE = "none"
    SCREENSHOT_HASH = "screenshot_hash"
    CONFIRMATION_TEXT = "confirmation_text"
    CANDIDATE_ID = "candidate_id"
    FULL = "full"


@dataclass(slots=True)
class TenantCapability:
    """Capability record for one tenant/portal."""

    tenant: str
    # What the portal supports
    public_discovery: DiscoveryMode = DiscoveryMode.NONE
    authenticated_status: AuthStatus = AuthStatus.NONE
    draft_fill: bool = False
    review: bool = False
    submit: SubmitMode = SubmitMode.NONE
    receipt_verification: ReceiptVerification = ReceiptVerification.NONE

    # Official entry and allowed redirect origins
    official_entry_url: str | None = None
    allowed_redirect_origins: list[str] = field(default_factory=list)

    # Supported flow description
    supported_flow: str = ""

    # Test evidence
    test_evidence: str | None = None
    last_verification_date: str | None = None
    restrictions: list[str] = field(default_factory=list)

    # Operating mode (set by owner, not inferred)
    operating_mode: SubmitMode = SubmitMode.NONE

    # Feature flags (from app.flags)
    feature_flag: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "tenant": self.tenant,
            "public_discovery": self.public_discovery.value,
            "authenticated_status": self.authenticated_status.value,
            "draft_fill": self.draft_fill,
            "review": self.review,
            "submit": self.submit.value,
            "receipt_verification": self.receipt_verification.value,
            "official_entry_url": self.official_entry_url,
            "allowed_redirect_origins": self.allowed_redirect_origins,
            "supported_flow": self.supported_flow,
            "test_evidence": self.test_evidence,
            "last_verification_date": self.last_verification_date,
            "restrictions": self.restrictions,
            "operating_mode": self.operating_mode.value,
            "feature_flag": self.feature_flag,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TenantCapability:
        return cls(
            tenant=data["tenant"],
            public_discovery=DiscoveryMode(data.get("public_discovery", "none")),
            authenticated_status=AuthStatus(data.get("authenticated_status", "none")),
            draft_fill=bool(data.get("draft_fill", False)),
            review=bool(data.get("review", False)),
            submit=SubmitMode(data.get("submit", "none")),
            receipt_verification=ReceiptVerification(data.get("receipt_verification", "none")),
            official_entry_url=data.get("official_entry_url"),
            allowed_redirect_origins=data.get("allowed_redirect_origins", []),
            supported_flow=data.get("supported_flow", ""),
            test_evidence=data.get("test_evidence"),
            last_verification_date=data.get("last_verification_date"),
            restrictions=data.get("restrictions", []),
            operating_mode=SubmitMode(data.get("operating_mode", "none")),
            feature_flag=data.get("feature_flag", ""),
        )


# --- Wave 1-4 capability definitions (hypotheses until verified) ---

TENANT_CAPABILITIES: dict[str, TenantCapability] = {
    # Wave 1
    "ashby": TenantCapability(
        tenant="ashby",
        public_discovery=DiscoveryMode.PUBLIC_API,
        authenticated_status=AuthStatus.CANDIDATE_LOGIN,
        draft_fill=True,
        review=True,
        submit=SubmitMode.ASSISTED,
        receipt_verification=ReceiptVerification.FULL,
        official_entry_url="https://jobs.ashbyhq.com",
        allowed_redirect_origins=["https://jobs.ashbyhq.com"],
        supported_flow="Public GraphQL form fetch (GET only) + headed browser fill + manual submit hold",
        test_evidence="ashby_form_engineer.json fixture",
        last_verification_date="2026-10-28",
        restrictions=["reCAPTCHA submit boundary requires manual handoff"],
        operating_mode=SubmitMode.DRY_RUN,
        feature_flag="adapter.ashby",
    ),
    "lever": TenantCapability(
        tenant="lever",
        public_discovery=DiscoveryMode.PUBLIC_FEED,
        authenticated_status=AuthStatus.CANDIDATE_LOGIN,
        draft_fill=True,
        review=True,
        submit=SubmitMode.ASSISTED,
        receipt_verification=ReceiptVerification.SCREENSHOT_HASH,
        official_entry_url="https://jobs.lever.co",
        allowed_redirect_origins=["https://jobs.lever.co"],
        supported_flow="Server-rendered /apply page GET + form extraction + dry-run",
        test_evidence="lever_apply.html fixture",
        last_verification_date="2026-10-28",
        restrictions=["hCaptcha submit boundary"],
        operating_mode=SubmitMode.DRY_RUN,
        feature_flag="adapter.lever",
    ),
    "greenhouse": TenantCapability(
        tenant="greenhouse",
        public_discovery=DiscoveryMode.PUBLIC_API,
        authenticated_status=AuthStatus.CANDIDATE_LOGIN,
        draft_fill=True,
        review=True,
        submit=SubmitMode.ASSISTED,
        receipt_verification=ReceiptVerification.CONFIRMATION_TEXT,
        official_entry_url="https://boards.greenhouse.io",
        allowed_redirect_origins=["https://boards.greenhouse.io", "https://job-boards.greenhouse.io"],
        supported_flow="Public boards API GET + embed page verification + dry-run",
        test_evidence="greenhouse fixtures (asana, gitlab, d2l)",
        last_verification_date="2026-10-28",
        restrictions=["Browser verify optional"],
        operating_mode=SubmitMode.DRY_RUN,
        feature_flag="adapter.greenhouse",
    ),
    # Wave 2
    "smartrecruiters": TenantCapability(
        tenant="smartrecruiters",
        public_discovery=DiscoveryMode.PUBLIC_FEED,
        authenticated_status=AuthStatus.NONE,
        draft_fill=True,
        review=False,
        submit=SubmitMode.NONE,
        receipt_verification=ReceiptVerification.NONE,
        official_entry_url="https://jobs.smartrecruiters.com",
        allowed_redirect_origins=["https://jobs.smartrecruiters.com"],
        supported_flow="Real-form extraction and browser-fill (dry-run only)",
        test_evidence=None,
        last_verification_date=None,
        restrictions=["No live submit verification yet"],
        operating_mode=SubmitMode.NONE,
        feature_flag="adapter.smartrecruiters",
    ),
    # Wave 3 - Banks (pending verification)
    "td": TenantCapability(
        tenant="td",
        public_discovery=DiscoveryMode.PUBLIC_FEED,
        authenticated_status=AuthStatus.NONE,
        draft_fill=False,
        review=False,
        submit=SubmitMode.NONE,
        receipt_verification=ReceiptVerification.NONE,
        official_entry_url=None,
        allowed_redirect_origins=[],
        supported_flow="Public listings and official alerts only; authenticated functions TBD",
        test_evidence=None,
        last_verification_date=None,
        restrictions=["Requires tenant verification and permission to auto-apply"],
        operating_mode=SubmitMode.NONE,
        feature_flag="adapter.td",
    ),
    "rbc": TenantCapability(
        tenant="rbc",
        public_discovery=DiscoveryMode.PUBLIC_FEED,
        authenticated_status=AuthStatus.NONE,
        draft_fill=False,
        review=False,
        submit=SubmitMode.NONE,
        receipt_verification=ReceiptVerification.NONE,
        official_entry_url=None,
        allowed_redirect_origins=[],
        supported_flow="Public listings and official alerts only; authenticated functions TBD",
        test_evidence=None,
        last_verification_date=None,
        restrictions=["Requires tenant verification and permission to auto-apply"],
        operating_mode=SubmitMode.NONE,
        feature_flag="adapter.rbc",
    ),
    "bmo": TenantCapability(
        tenant="bmo",
        public_discovery=DiscoveryMode.PUBLIC_FEED,
        authenticated_status=AuthStatus.NONE,
        draft_fill=False,
        review=False,
        submit=SubmitMode.NONE,
        receipt_verification=ReceiptVerification.NONE,
        official_entry_url=None,
        allowed_redirect_origins=[],
        supported_flow="Public listings and official alerts only; authenticated functions TBD",
        test_evidence=None,
        last_verification_date=None,
        restrictions=["Requires tenant verification and permission to auto-apply"],
        operating_mode=SubmitMode.NONE,
        feature_flag="adapter.bmo",
    ),
    "scotiabank": TenantCapability(
        tenant="scotiabank",
        public_discovery=DiscoveryMode.PUBLIC_FEED,
        authenticated_status=AuthStatus.NONE,
        draft_fill=False,
        review=False,
        submit=SubmitMode.NONE,
        receipt_verification=ReceiptVerification.NONE,
        official_entry_url=None,
        allowed_redirect_origins=[],
        supported_flow="Public listings and official alerts only; authenticated functions TBD",
        test_evidence=None,
        last_verification_date=None,
        restrictions=["Requires tenant verification and permission to auto-apply"],
        operating_mode=SubmitMode.NONE,
        feature_flag="adapter.scotiabank",
    ),
    # Wave 4 - Government (pending verification)
    "gc_jobs": TenantCapability(
        tenant="gc_jobs",
        public_discovery=DiscoveryMode.PUBLIC_FEED,
        authenticated_status=AuthStatus.CANDIDATE_LOGIN,
        draft_fill=False,
        review=False,
        submit=SubmitMode.ASSISTED,
        receipt_verification=ReceiptVerification.NONE,
        official_entry_url="https://jobs.gc.ca",
        allowed_redirect_origins=["https://jobs.gc.ca", "https://emploisfp-psjobs.cfp-psc.gc.ca"],
        supported_flow="Federal recruitment, PSEA citizenship preference, SLE bilingual profiling",
        test_evidence=None,
        last_verification_date=None,
        restrictions=["Personal attestations and assessments routed to candidate"],
        operating_mode=SubmitMode.NONE,
        feature_flag="adapter.gc_jobs",
    ),
    "ottawa_careers": TenantCapability(
        tenant="ottawa_careers",
        public_discovery=DiscoveryMode.PUBLIC_FEED,
        authenticated_status=AuthStatus.CANDIDATE_LOGIN,
        draft_fill=False,
        review=False,
        submit=SubmitMode.ASSISTED,
        receipt_verification=ReceiptVerification.NONE,
        official_entry_url="https://ottawa.ca",
        allowed_redirect_origins=["https://ottawa.ca", "https://cityofottawa.hua.hrsmart.com"],
        supported_flow="Municipal NCR bilingual opportunities & HRsmart form extraction",
        test_evidence=None,
        last_verification_date=None,
        restrictions=["Restricted submission in assisted mode"],
        operating_mode=SubmitMode.NONE,
        feature_flag="adapter.ottawa_careers",
    ),
}


def get_capability(tenant: str) -> TenantCapability | None:
    """Get the capability record for a tenant."""
    return TENANT_CAPABILITIES.get(tenant)


def list_capabilities() -> dict[str, TenantCapability]:
    """List all tenant capability records."""
    return dict(TENANT_CAPABILITIES)


def is_submit_allowed(tenant: str) -> bool:
    """Return True if automatic submit is enabled for this tenant."""
    cap = TENANT_CAPABILITIES.get(tenant)
    if cap is None:
        return False
    return cap.operating_mode == SubmitMode.AUTOMATIC


def set_operating_mode(tenant: str, mode: SubmitMode) -> None:
    """Set the operating mode for a tenant (owner action only)."""
    cap = TENANT_CAPABILITIES.get(tenant)
    if cap is not None:
        cap.operating_mode = mode


__all__ = [
    "TENANT_CAPABILITIES",
    "AuthStatus",
    "DiscoveryMode",
    "ReceiptVerification",
    "SubmitMode",
    "TenantCapability",
    "get_capability",
    "is_submit_allowed",
    "list_capabilities",
    "set_operating_mode",
]
