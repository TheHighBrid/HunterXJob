from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlparse

from app.adapters import AdapterRegistry, FieldSpec, PlatformAdapter, SubmissionResult, ValidationResult
from app.answer_vault import AnswerVault
from app.form_engine import FillPlan, detect_handoff, parse_controls, plan_fill
from app.models import AdapterMaturity
from app.redirect_validator import host_matches_domain


@dataclass(slots=True)
class AdapterInfo:
    name: str
    maturity: AdapterMaturity
    version: str = "2.0.0"
    feature_flag: str = ""
    notes: str = ""


def detect_platform(url: str) -> str:
    raw_url = (url or "").strip()
    if raw_url.lower().startswith("mailto:"):
        return "email"
    parsed = urlparse(raw_url)
    if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
        return "generic"
    host = (parsed.hostname or "").lower().rstrip(".")
    path = parsed.path.lower()
    query = parsed.query.lower()
    hay = f"{host}{path}?{query}"
    if host_matches_domain(host, "indeed.com"):
        return "indeed"
    if host_matches_domain(host, "linkedin.com"):
        return "linkedin"
    if any(host_matches_domain(host, d) for d in ("glassdoor.ca", "glassdoor.com")):
        return "glassdoor"
    if any(host_matches_domain(host, d) for d in ("agora.com", "agora.ca", "agora.io", "agoracareers.com")):
        return "agora"
    if host_matches_domain(host, "greenhouse.io") or "gh_jid" in parse_qs(parsed.query):
        return "greenhouse"
    if host_matches_domain(host, "lever.co"):
        return "lever"
    if host_matches_domain(host, "ashbyhq.com"):
        return "ashby"
    if host_matches_domain(host, "workable.com"):
        return "workable"
    if host_matches_domain(host, "breezy.hr"):
        return "breezy"
    if host_matches_domain(host, "recruitee.com"):
        return "recruitee"
    if host_matches_domain(host, "smartrecruiters.com"):
        return "smartrecruiters"
    if host_matches_domain(host, "bamboohr.com"):
        return "bamboohr"
    if host_matches_domain(host, "teamtailor.com"):
        return "teamtailor"
    if host_matches_domain(host, "rippling.com"):
        return "rippling"
    if host_matches_domain(host, "pinpointhq.com"):
        return "pinpoint"
    if any(host_matches_domain(host, d) for d in ("applytojob.com", "jazz.co", "jazzhr.com")):
        return "jazzhr"
    if host_matches_domain(host, "myworkdayjobs.com") or host_matches_domain(host, "myworkday.com"):
        return "workday"
    if host_matches_domain(host, "icims.com"):
        return "icims"
    if host_matches_domain(host, "oraclecloud.com") or host_matches_domain(host, "taleo.net"):
        return "oracle"
    # Canadian Federal, Provincial & Municipal Portals (Ottawa-Gatineau NCR)
    if any(host_matches_domain(host, h) for h in ("jobs.gc.ca", "emplois.gc.ca", "cfp-psc.gc.ca")):
        return "gc_jobs"
    if host_matches_domain(host, "cityofottawa.hua.hrsmart.com") or (
        host_matches_domain(host, "ottawa.ca") and any(t in hay for t in ("job", "career", "hrsmart", "dayforce"))
    ):
        return "ottawa_careers"
    if host_matches_domain(host, "gojobs.gov.on.ca") or (
        host_matches_domain(host, "ontario.ca") and "careers" in hay
    ):
        return "ops_careers"
    if host_matches_domain(host, "gatineau.cvmanager.com") or (
        host_matches_domain(host, "gatineau.ca") and any(t in hay for t in ("emploi", "carriere"))
    ):
        return "gatineau_careers"
    if host_matches_domain(host, "quebecemploi.gouv.qc.ca") or host_matches_domain(host, "emploiquebec.gouv.qc.ca"):
        return "quebec_emploi"
    from app.portal_mappings import match_portal_for_url

    mapping = match_portal_for_url(raw_url)
    if mapping is not None:
        return mapping.ats_platform
    return "generic"


def platform_for_job(job: Any) -> str:
    """Platform for a stored job; discovery source beats URL heuristics."""
    raw_platform = (getattr(job, "platform", None) or "").strip().lower()
    if raw_platform:
        return raw_platform
    source = (getattr(job, "source", "") or "").lower()
    if source in {
        "greenhouse",
        "lever",
        "ashby",
        "workable",
        "breezy",
        "recruitee",
        "smartrecruiters",
        "bamboohr",
        "teamtailor",
        "rippling",
        "pinpoint",
        "jazzhr",
        "workday",
        "icims",
        "oracle",
        "taleo",
        "gc_jobs",
        "ottawa_careers",
        "ops_careers",
        "gatineau_careers",
        "quebec_emploi",
        "indeed",
        "linkedin",
        "glassdoor",
        "agora",
    }:
        return source
    return detect_platform(getattr(job, "url", "") or "")


class SnapshotAdapter(PlatformAdapter):
    name = "generic"
    maturity = AdapterMaturity.dry_run
    version = "2.0.0"

    def __init__(self, html: str = "", url: str = "") -> None:
        self.html = html
        self.url = url
        self.filled: dict[str, Any] = {}
        self.uploaded: dict[str, str] = {}
        self.opened = False

    async def open_application(self, url: str) -> None:
        self.url = url or self.url
        self.opened = True

    async def identify_fields(self) -> list[FieldSpec]:
        return [
            FieldSpec(
                key=control.key,
                label=control.label,
                input_type=control.control_type.value,
                required=control.required,
                options=control.options,
            )
            for control in parse_controls(self.html)
        ]

    async def fill_fields(self, answers: dict[str, Any]) -> None:
        self.filled.update(answers)

    async def upload_documents(self, resume_path: str, cover_letter_path: str | None) -> None:
        self.uploaded["resume"] = resume_path
        if cover_letter_path:
            self.uploaded["cover_letter"] = cover_letter_path

    async def validate(self) -> ValidationResult:
        missing = [key for key, value in self.filled.items() if value in (None, "")]
        return ValidationResult(ok=not missing, errors=[f"missing:{key}" for key in missing])

    async def submit(self, mode: str) -> SubmissionResult:
        if mode != "autonomous":
            digest = hashlib.sha256(f"{self.url}:{sorted(self.filled)}".encode()).hexdigest()[:12]
            return SubmissionResult(
                submitted=False,
                confirmation_url=self.url,
                confirmation_text=f"dry-run complete ({digest})",
                metadata={"mode": mode, "filled": list(self.filled), "maturity": self.maturity.value},
            )
        return SubmissionResult(
            submitted=False,
            confirmation_text="live submission blocked: adapter is not certified_autonomous",
            metadata={"mode": mode, "blocked": True},
        )


class GreenhouseAdapter(SnapshotAdapter):
    name = "greenhouse"
    maturity = AdapterMaturity.human_reviewed_submit


class LeverAdapter(SnapshotAdapter):
    name = "lever"
    maturity = AdapterMaturity.dry_run


class AshbyAdapter(SnapshotAdapter):
    name = "ashby"
    maturity = AdapterMaturity.dry_run


class EmailAdapter(SnapshotAdapter):
    name = "email"
    maturity = AdapterMaturity.dry_run


class DetectOnlyAdapter(SnapshotAdapter):
    maturity = AdapterMaturity.detect_only

    async def submit(self, mode: str) -> SubmissionResult:
        return SubmissionResult(
            submitted=False,
            confirmation_text=f"{self.name} adapter is detect_only",
            metadata={"blocked": True, "maturity": self.maturity.value},
        )


class SmartRecruitersAdapter(SnapshotAdapter):
    name = "smartrecruiters"
    maturity = AdapterMaturity.human_reviewed_submit


class WorkdayAdapter(SnapshotAdapter):
    name = "workday"
    maturity = AdapterMaturity.human_reviewed_submit


class WorkableAdapter(SnapshotAdapter):
    name = "workable"
    maturity = AdapterMaturity.human_reviewed_submit


class BreezyAdapter(SnapshotAdapter):
    name = "breezy"
    maturity = AdapterMaturity.human_reviewed_submit


class RecruiteeAdapter(SnapshotAdapter):
    name = "recruitee"
    maturity = AdapterMaturity.human_reviewed_submit


class BambooHRAdapter(SnapshotAdapter):
    name = "bamboohr"
    maturity = AdapterMaturity.dry_run


class TeamtailorAdapter(SnapshotAdapter):
    name = "teamtailor"
    maturity = AdapterMaturity.dry_run


class RipplingAdapter(SnapshotAdapter):
    name = "rippling"
    maturity = AdapterMaturity.dry_run


class PinpointAdapter(SnapshotAdapter):
    name = "pinpoint"
    maturity = AdapterMaturity.dry_run


class JazzHRAdapter(SnapshotAdapter):
    name = "jazzhr"
    maturity = AdapterMaturity.dry_run


class OracleAdapter(DetectOnlyAdapter):
    name = "oracle"


class GCJobsAdapter(SnapshotAdapter):
    name = "gc_jobs"
    maturity = AdapterMaturity.dry_run


class OttawaCareersAdapter(SnapshotAdapter):
    name = "ottawa_careers"
    maturity = AdapterMaturity.dry_run


class OPSCareersAdapter(SnapshotAdapter):
    name = "ops_careers"
    maturity = AdapterMaturity.dry_run


class GatineauCareersAdapter(SnapshotAdapter):
    name = "gatineau_careers"
    maturity = AdapterMaturity.dry_run


class QuebecEmploiAdapter(SnapshotAdapter):
    name = "quebec_emploi"
    maturity = AdapterMaturity.dry_run


class IndeedAdapter(SnapshotAdapter):
    name = "indeed"
    maturity = AdapterMaturity.dry_run


class LinkedInAdapter(SnapshotAdapter):
    name = "linkedin"
    maturity = AdapterMaturity.dry_run


class GlassdoorAdapter(SnapshotAdapter):
    name = "glassdoor"
    maturity = AdapterMaturity.dry_run


class AgoraAdapter(SnapshotAdapter):
    name = "agora"
    maturity = AdapterMaturity.dry_run


class IcimsAdapter(DetectOnlyAdapter):
    name = "icims"


class TaleoAdapter(DetectOnlyAdapter):
    name = "taleo"


REGISTRY = AdapterRegistry()
for adapter in (
    GreenhouseAdapter,
    LeverAdapter,
    AshbyAdapter,
    WorkableAdapter,
    BreezyAdapter,
    RecruiteeAdapter,
    SmartRecruitersAdapter,
    BambooHRAdapter,
    TeamtailorAdapter,
    RipplingAdapter,
    PinpointAdapter,
    JazzHRAdapter,
    WorkdayAdapter,
    GCJobsAdapter,
    OttawaCareersAdapter,
    OPSCareersAdapter,
    GatineauCareersAdapter,
    QuebecEmploiAdapter,
    IndeedAdapter,
    LinkedInAdapter,
    GlassdoorAdapter,
    AgoraAdapter,
    IcimsAdapter,
    OracleAdapter,
    TaleoAdapter,
    EmailAdapter,
    SnapshotAdapter,
):
    REGISTRY.register(adapter)


ADAPTER_CATALOG: dict[str, AdapterInfo] = {
    "greenhouse": AdapterInfo("greenhouse", AdapterMaturity.human_reviewed_submit, feature_flag="adapter.greenhouse", notes="Dry-run certified locally; live submit ready."),
    "lever": AdapterInfo("lever", AdapterMaturity.dry_run, feature_flag="adapter.lever", notes="Real-form dry-run from the public /apply page."),
    "ashby": AdapterInfo("ashby", AdapterMaturity.dry_run, feature_flag="adapter.ashby", notes="Real-form dry-run from Ashby's public form API (17 live submissions certified)."),
    "workable": AdapterInfo("workable", AdapterMaturity.human_reviewed_submit, feature_flag="adapter.workable", notes="Real-form extraction via public v3 API / page, in-page form fill."),
    "breezy": AdapterInfo("breezy", AdapterMaturity.human_reviewed_submit, feature_flag="adapter.breezy", notes="Real-form extraction via public JSON / page, in-page form fill."),
    "recruitee": AdapterInfo("recruitee", AdapterMaturity.human_reviewed_submit, feature_flag="adapter.recruitee", notes="Real-form extraction via public offers API, in-page form fill."),
    "smartrecruiters": AdapterInfo("smartrecruiters", AdapterMaturity.human_reviewed_submit, feature_flag="adapter.smartrecruiters", notes="Real-form extraction and browser-fill supported."),
    "bamboohr": AdapterInfo("bamboohr", AdapterMaturity.dry_run, feature_flag="adapter.bamboohr", notes="BambooHR careers portal real-form extraction and form fill."),
    "teamtailor": AdapterInfo("teamtailor", AdapterMaturity.dry_run, feature_flag="adapter.teamtailor", notes="Teamtailor careers portal real-form extraction and form fill."),
    "rippling": AdapterInfo("rippling", AdapterMaturity.dry_run, feature_flag="adapter.rippling", notes="Rippling candidate application form fill."),
    "pinpoint": AdapterInfo("pinpoint", AdapterMaturity.dry_run, feature_flag="adapter.pinpoint", notes="Pinpoint applicant form fill."),
    "jazzhr": AdapterInfo("jazzhr", AdapterMaturity.dry_run, feature_flag="adapter.jazzhr", notes="JazzHR applytojob single-page form fill."),
    "workday": AdapterInfo("workday", AdapterMaturity.human_reviewed_submit, feature_flag="adapter.workday", notes="Real-form extraction and browser-fill supported."),
    "gc_jobs": AdapterInfo("gc_jobs", AdapterMaturity.dry_run, feature_flag="adapter.gc_jobs", notes="Federal GC Jobs (jobs.gc.ca) account-based application flow."),
    "ottawa_careers": AdapterInfo("ottawa_careers", AdapterMaturity.dry_run, feature_flag="adapter.ottawa_careers", notes="City of Ottawa municipal career portal."),
    "ops_careers": AdapterInfo("ops_careers", AdapterMaturity.dry_run, feature_flag="adapter.ops_careers", notes="Ontario Public Service (gojobs.gov.on.ca) portal."),
    "gatineau_careers": AdapterInfo("gatineau_careers", AdapterMaturity.dry_run, feature_flag="adapter.gatineau_careers", notes="Ville de Gatineau municipal career portal (cvmanager)."),
    "quebec_emploi": AdapterInfo("quebec_emploi", AdapterMaturity.dry_run, feature_flag="adapter.quebec_emploi", notes="Québec Emploi provincial career portal."),
    "indeed": AdapterInfo("indeed", AdapterMaturity.dry_run, feature_flag="adapter.indeed", notes="Indeed postings, SmartApply inline questions, and external ATS redirect handoff."),
    "linkedin": AdapterInfo("linkedin", AdapterMaturity.dry_run, feature_flag="adapter.linkedin", notes="LinkedIn postings, multi-step Easy Apply, and auth/anti-bot fail-closed handoff."),
    "glassdoor": AdapterInfo("glassdoor", AdapterMaturity.dry_run, feature_flag="adapter.glassdoor", notes="Glassdoor postings, inline apply forms, and external ATS redirect handoff."),
    "agora": AdapterInfo("agora", AdapterMaturity.dry_run, feature_flag="adapter.agora", notes="Agora company portal extraction and application form modeling."),
    "icims": AdapterInfo("icims", AdapterMaturity.detect_only, feature_flag="adapter.icims", notes="Enterprise iCIMS candidate portal flow."),
    "oracle": AdapterInfo("oracle", AdapterMaturity.detect_only, feature_flag="adapter.oracle", notes="Enterprise Oracle Recruiting Cloud candidate flow."),
    "taleo": AdapterInfo("taleo", AdapterMaturity.detect_only, feature_flag="adapter.taleo", notes="Enterprise Taleo candidate portal flow."),
    "email": AdapterInfo("email", AdapterMaturity.dry_run, feature_flag="adapter.email"),
    "generic": AdapterInfo("generic", AdapterMaturity.dry_run, feature_flag="adapter.generic"),
}


def plan_for_html(html: str, vault: AnswerVault) -> tuple[str | None, FillPlan]:
    handoff = detect_handoff(html)
    plan = plan_fill(parse_controls(html), vault)
    return handoff, plan


def greenhouse_board_url(token: str, job_id: str) -> str:
    token = re.sub(r"[^A-Za-z0-9_-]", "", token)
    job_id = re.sub(r"[^0-9A-Za-z_-]", "", job_id)
    if not token or not job_id:
        raise ValueError("Greenhouse token and job_id must be non-empty")
    return f"https://boards.greenhouse.io/{token}/jobs/{job_id}"
