"""Resolve the real application form for a job before a dry-run.

There is deliberately no sample-form fallback here: if the employer's real
form cannot be obtained, :class:`FormFetchError` propagates and the pipeline
routes the application to review.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, Protocol

import httpx

from app.adapter_runtime import platform_for_job
from app.ashby_form import ASHBY_READ_OPS, AshbyJobRef, ashby_ref_for_job, fetch_ashby_form
from app.breezy_form import BreezyJobRef, breezy_ref_for_job, fetch_breezy_form
from app.canadian_gov_portals import (
    GatineauCareersJobRef,
    GCJobsJobRef,
    OPSCareersJobRef,
    OttawaCareersJobRef,
    QuebecEmploiJobRef,
    canadian_gov_ref_for_job,
    fetch_canadian_gov_form,
)
from app.config import Settings
from app.glassdoor_form import (
    GlassdoorJobRef,
    fetch_glassdoor_form,
    glassdoor_ref_for_job,
)
from app.greenhouse_browser import (
    DomSnapshot,
    form_from_dom,
    inspect_hosted_form,
    inspect_page,
    reconcile,
)
from app.greenhouse_form import (
    FormFetchError,
    GreenhouseJobRef,
    RealForm,
    fetch_greenhouse_form,
    ref_for_job,
)
from app.indeed_form import IndeedJobRef, fetch_indeed_form, indeed_ref_for_job
from app.lever_form import LeverJobRef, fetch_lever_form, lever_ref_for_job
from app.linkedin_form import LinkedInJobRef, fetch_linkedin_form, linkedin_ref_for_job
from app.medium_ats_forms import (
    MEDIUM_ATS_PLATFORMS,
    MediumATSJobRef,
    fetch_medium_ats_form,
    medium_ats_ref_for_job,
)
from app.recruitee_form import RecruiteeJobRef, fetch_recruitee_form, recruitee_ref_for_job
from app.smartrecruiters_form import (
    SmartRecruitersJobRef,
    fetch_smartrecruiters_form,
    smartrecruiters_ref_for_job,
)
from app.redirect_validator import extract_public_https_host
from app.universal_portal_extractor import (
    AgoraJobRef,
    UniversalJobRef,
    agora_ref_for_job,
    fetch_agora_form,
    fetch_generic_form,
    generic_ref_for_job,
)
from app.workable_form import WorkableJobRef, fetch_workable_form, workable_ref_for_job
from app.workday_form import (
    WorkdayJobRef,
    fetch_workday_form,
    workday_ref_for_job,
)

JobRef = (
    GreenhouseJobRef
    | LeverJobRef
    | AshbyJobRef
    | SmartRecruitersJobRef
    | WorkdayJobRef
    | WorkableJobRef
    | BreezyJobRef
    | RecruiteeJobRef
    | MediumATSJobRef
    | GCJobsJobRef
    | OttawaCareersJobRef
    | OPSCareersJobRef
    | GatineauCareersJobRef
    | QuebecEmploiJobRef
    | IndeedJobRef
    | LinkedInJobRef
    | GlassdoorJobRef
    | AgoraJobRef
    | UniversalJobRef
)
SUPPORTED_PLATFORMS = (
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "workday",
    "workable",
    "breezy",
    "recruitee",
    "bamboohr",
    "teamtailor",
    "rippling",
    "pinpoint",
    "jazzhr",
    "gc_jobs",
    "ottawa_careers",
    "ops_careers",
    "gatineau_careers",
    "quebec_emploi",
    "indeed",
    "linkedin",
    "glassdoor",
    "agora",
    "generic",
)


class FormProvider(Protocol):
    def fetch(self, job: Any) -> RealForm: ...


def default_inspector(ref: JobRef, timeout_ms: int, trace_dir: str | None = None) -> DomSnapshot:
    """Read-only page inspection for a posting's hosted application form."""
    if isinstance(ref, GreenhouseJobRef):
        return inspect_hosted_form(ref, timeout_ms=timeout_ms, trace_dir=trace_dir)
    if isinstance(ref, LeverJobRef):
        return inspect_page(ref.apply_url, timeout_ms=timeout_ms, trace_dir=trace_dir)
    if isinstance(ref, SmartRecruitersJobRef):
        return inspect_page(ref.apply_url, timeout_ms=timeout_ms, trace_dir=trace_dir)
    if isinstance(ref, WorkdayJobRef):
        return inspect_page(ref.apply_url, timeout_ms=timeout_ms, trace_dir=trace_dir)
    if isinstance(
        ref,
        (
            WorkableJobRef,
            BreezyJobRef,
            RecruiteeJobRef,
            MediumATSJobRef,
            GCJobsJobRef,
            OttawaCareersJobRef,
            OPSCareersJobRef,
            GatineauCareersJobRef,
            QuebecEmploiJobRef,
            IndeedJobRef,
            LinkedInJobRef,
            GlassdoorJobRef,
            AgoraJobRef,
            UniversalJobRef,
        ),
    ):
        return inspect_page(ref.apply_url, timeout_ms=timeout_ms, trace_dir=trace_dir)
    if isinstance(ref, AshbyJobRef):
        return inspect_page(ref.page_url, timeout_ms=timeout_ms, graphql_ops=ASHBY_READ_OPS, trace_dir=trace_dir)
    raise FormFetchError("form_unavailable", f"unsupported form reference type: {type(ref).__name__}")


class LiveFormProvider:
    """Fetch forms from live postings (read-only)."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.Client | None = None,
        inspector: Callable[[Any], DomSnapshot] | None = None,
    ) -> None:
        self.settings = settings
        self.client = client
        raw_timeout = getattr(settings, "greenhouse_browser_timeout", 45.0)
        if isinstance(raw_timeout, (int, float)) and not isinstance(raw_timeout, bool) and math.isfinite(raw_timeout) and raw_timeout > 0:
            timeout_ms = max(1000, int(raw_timeout * 1000))
        else:
            timeout_ms = 45000
        trace_dir = settings.browser_trace_dir or None
        self.inspector = inspector or (lambda ref: default_inspector(ref, timeout_ms, trace_dir))

    def fetch(self, job: Any) -> RealForm:
        platform = platform_for_job(job)
        if platform == "greenhouse":
            return self._greenhouse(job)
        if platform == "lever":
            return self._lever(job)
        if platform == "ashby":
            return self._ashby(job)
        if platform == "smartrecruiters":
            return self._smartrecruiters(job)
        if platform == "workday":
            return self._workday(job)
        if platform == "workable":
            return self._workable(job)
        if platform == "breezy":
            return self._breezy(job)
        if platform == "recruitee":
            return self._recruitee(job)
        if platform in MEDIUM_ATS_PLATFORMS:
            return self._medium_ats(job, platform)
        if platform in ("gc_jobs", "ottawa_careers", "ops_careers", "gatineau_careers", "quebec_emploi"):
            return self._canadian_gov(job, platform)
        if platform == "indeed":
            return self._indeed(job)
        if platform == "linkedin":
            return self._linkedin(job)
        if platform == "glassdoor":
            return self._glassdoor(job)
        if platform == "agora":
            return self._agora(job)
        if platform == "generic":
            return self._generic(job)
        raise FormFetchError(
            "form_unavailable",
            f"no real-form fetcher for platform '{platform}' yet; dry-run refused rather than planning against a sample form",
        )

    def _verify(self, form: RealForm, ref: JobRef, note: str = "") -> RealForm:
        setting = f"{form.platform.upper()}_BROWSER_VERIFY"
        enabled = bool(getattr(self.settings, setting.lower(), False))
        if not enabled:
            form.metadata["dom_verified"] = False
            form.warnings.append(f"not cross-checked against the rendered page ({setting}=false){note}")
            return form
        try:
            snapshot = self.inspector(ref)
        except FormFetchError as exc:
            raise FormFetchError("form_fetch_failed", f"browser verification is enabled but failed: {exc.detail}") from exc
        return reconcile(form, snapshot)

    def _greenhouse(self, job: Any) -> RealForm:
        ref = ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Greenhouse board token and job id for this posting")
        try:
            form = fetch_greenhouse_form(ref, client=self.client, timeout=self.settings.greenhouse_form_timeout)
        except FormFetchError as exc:
            if exc.reason_code == "form_fetch_failed" and self.settings.greenhouse_browser_fallback:
                form = form_from_dom(ref, self.inspector(ref))
                form.warnings.insert(0, f"Greenhouse API fetch failed ({exc.detail}); form read from the rendered page")
                return form
            raise
        return self._verify(
            form, ref,
            "; some boards require fields the API omits, such as employment/education history or a phone-country picker",
        )

    def _lever(self, job: Any) -> RealForm:
        ref = lever_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Lever company and posting id for this job")
        form = fetch_lever_form(ref, job_location=getattr(job, "location", "") or "", client=self.client,
                                timeout=self.settings.greenhouse_form_timeout)
        return self._verify(form, ref)

    def _ashby(self, job: Any) -> RealForm:
        ref = ashby_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Ashby organization and posting id for this job")
        form = fetch_ashby_form(ref, job_location=getattr(job, "location", "") or "", client=self.client,
                                timeout=self.settings.greenhouse_form_timeout)
        return self._verify(form, ref)

    def _smartrecruiters(self, job: Any) -> RealForm:
        ref = smartrecruiters_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the SmartRecruiters company and posting id for this job")
        form = fetch_smartrecruiters_form(ref, job_location=getattr(job, "location", "") or "", client=self.client,
                                         timeout=self.settings.greenhouse_form_timeout)
        return self._verify(form, ref)

    def _workday(self, job: Any) -> RealForm:
        ref = workday_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Workday tenant and posting id for this job")
        form = fetch_workday_form(ref, job_location=getattr(job, "location", "") or "", client=self.client,
                                  timeout=self.settings.greenhouse_form_timeout)
        return self._verify(form, ref)

    def _workable(self, job: Any) -> RealForm:
        ref = workable_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Workable company and shortcode for this job")
        form = fetch_workable_form(ref, client=self.client, timeout=self.settings.greenhouse_form_timeout)
        return self._verify(form, ref)

    def _breezy(self, job: Any) -> RealForm:
        ref = breezy_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Breezy company and position id for this job")
        form = fetch_breezy_form(ref, client=self.client, timeout=self.settings.greenhouse_form_timeout)
        return self._verify(form, ref)

    def _recruitee(self, job: Any) -> RealForm:
        ref = recruitee_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Recruitee company and offer slug for this job")
        form = fetch_recruitee_form(ref, client=self.client, timeout=self.settings.greenhouse_form_timeout)
        return self._verify(form, ref)

    def _medium_ats(self, job: Any, platform: str) -> RealForm:
        ref = medium_ats_ref_for_job(platform, job)
        if ref is None:
            raise FormFetchError("form_unavailable", f"could not identify the {platform} company and posting id for this job")
        form = fetch_medium_ats_form(
            platform,
            ref,
            job_title=getattr(job, "title", "") or "",
            client=self.client,
            timeout=self.settings.greenhouse_form_timeout,
        )
        return self._verify(form, ref)

    def _canadian_gov(self, job: Any, platform: str) -> RealForm:
        ref = canadian_gov_ref_for_job(platform, job)
        if ref is None:
            raise FormFetchError("form_unavailable", f"could not identify the {platform} posting id for this job")
        title = getattr(job, "title", "") or "Public Sector Role"
        form = fetch_canadian_gov_form(
            platform,
            ref,
            job_title=title,
            client=self.client,
            timeout=self.settings.greenhouse_form_timeout,
        )
        return self._verify(form, ref)

    def _apply_job_title(self, form: RealForm, job: Any) -> RealForm:
        job_title = (getattr(job, "title", "") or "").strip()
        if job_title and (not form.title or form.title == "Application"):
            form.title = job_title
        return form

    def _route_external_ats(self, form: RealForm, job: Any, source_platform: str) -> RealForm:
        """Follow a verified external ATS redirect from an aggregator while preserving job identity."""
        if form.handoff != "external_ats_redirect":
            return form
        metadata = dict(form.metadata or {})
        external_url = str(metadata.get("external_ats_url") or "").strip()
        external_platform = str(metadata.get("external_ats_platform") or "").strip().lower()
        if not external_url or extract_public_https_host(external_url) is None:
            return form
        # Prevent self-redirects and aggregator-to-aggregator loops.
        if external_platform in {"", "indeed", "linkedin", "glassdoor"}:
            return form
        if external_platform not in SUPPORTED_PLATFORMS:
            return form
        proxy_job = SimpleNamespace(
            id=getattr(job, "id", ""),
            url=external_url,
            platform=external_platform,
            source=external_platform,
            title=getattr(job, "title", "") or form.title,
            company=getattr(job, "company", ""),
            location=getattr(job, "location", "") or "",
            external_id="",
        )
        try:
            routed = self.fetch(proxy_job)
        except FormFetchError as exc:
            form.warnings.append(
                f"external ATS redirect to {external_platform} failed ({exc.reason_code}: {exc.detail}); keeping handoff"
            )
            return form
        routed.metadata = {
            **dict(routed.metadata or {}),
            "routed_from_platform": source_platform,
            "routed_from_url": form.url,
            "external_ats_url": external_url,
            "external_ats_platform": external_platform,
            "original_job_id": getattr(job, "id", ""),
        }
        routed.warnings = [
            f"routed from {source_platform} external redirect to {external_platform}",
            *list(routed.warnings or []),
        ]
        return routed

    def _indeed(self, job: Any) -> RealForm:
        ref = indeed_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Indeed job key for this posting")
        form = fetch_indeed_form(
            ref, client=self.client, timeout=self.settings.greenhouse_form_timeout
        )
        form = self._apply_job_title(form, job)
        routed = self._route_external_ats(form, job, "indeed")
        if routed is not form:
            return routed
        return self._verify(form, ref)

    def _linkedin(self, job: Any) -> RealForm:
        ref = linkedin_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the LinkedIn job id for this posting")
        form = fetch_linkedin_form(
            ref, client=self.client, timeout=self.settings.greenhouse_form_timeout
        )
        form = self._apply_job_title(form, job)
        routed = self._route_external_ats(form, job, "linkedin")
        if routed is not form:
            return routed
        return self._verify(form, ref)

    def _glassdoor(self, job: Any) -> RealForm:
        ref = glassdoor_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Glassdoor job id for this posting")
        form = fetch_glassdoor_form(
            ref, client=self.client, timeout=self.settings.greenhouse_form_timeout
        )
        form = self._apply_job_title(form, job)
        routed = self._route_external_ats(form, job, "glassdoor")
        if routed is not form:
            return routed
        return self._verify(form, ref)

    def _agora(self, job: Any) -> RealForm:
        ref = agora_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not identify the Agora posting id for this job")
        form = fetch_agora_form(
            ref, client=self.client, timeout=self.settings.greenhouse_form_timeout
        )
        return self._verify(self._apply_job_title(form, job), ref)

    def _generic(self, job: Any) -> RealForm:
        ref = generic_ref_for_job(job)
        if ref is None:
            raise FormFetchError("form_unavailable", "could not validate a public HTTPS company portal URL for this job")
        form = fetch_generic_form(
            ref, client=self.client, timeout=self.settings.greenhouse_form_timeout
        )
        return self._verify(self._apply_job_title(form, job), ref)
