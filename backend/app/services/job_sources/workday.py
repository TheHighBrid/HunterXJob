"""Workday Job Board API adapter.

Workday uses a more complex API that often requires tenant-specific configuration.
This is a basic implementation for public Workday career sites.
"""
from __future__ import annotations

import re

import httpx

from app.services.job_sources.base import JobPostingDTO, JobSourceAdapter

# Workday tenant career sites typically use this pattern
_BASE_URL = "https://{tenant}.myworkdayjobs.com/{site}/jobs"


def _strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


class WorkdaySourceAdapter(JobSourceAdapter):
    """Fetches jobs from Workday public career sites.

    Note: Workday APIs are tenant-specific and often require GraphQL queries.
    This implementation uses the public job listing pages where available.
    """

    def __init__(self, tenant_sites: list[tuple[str, str]], timeout: float = 30.0):
        """tenant_sites: list of (tenant, site) tuples, e.g., [('td', 'TD'), ('rbc', 'RBC')]."""
        self.tenant_sites = tenant_sites
        self.timeout = timeout

    def search(self, query: str = "", location: str = "") -> list[JobPostingDTO]:
        results: list[JobPostingDTO] = []
        with httpx.Client(timeout=self.timeout) as client:
            for tenant, site in self.tenant_sites:
                url = _BASE_URL.format(tenant=tenant, site=site)
                try:
                    resp = client.get(url)
                    resp.raise_for_status()
                except httpx.HTTPError:
                    continue

                # Workday returns HTML, need to parse or use API endpoint
                # This is a placeholder - real implementation would use GraphQL
                # For now, we'll try the API endpoint if available
                api_url = f"https://{tenant}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
                try:
                    api_resp = client.post(
                        api_url,
                        json={"appliedFacets": {}, "limit": 100, "offset": 0, "searchText": query},
                    )
                    api_resp.raise_for_status()
                    data = api_resp.json()
                    for job in data.get("jobPostings", []):
                        dto = self._parse_job(tenant, site, job)
                        if location and location.lower() not in dto.location.lower():
                            continue
                        results.append(dto)
                except httpx.HTTPError:
                    # Fallback: could parse HTML if needed
                    continue
        return results

    @staticmethod
    def _parse_job(tenant: str, site: str, job: dict) -> JobPostingDTO:
        location = job.get("locationsText", "") or ""
        remote = "remote" in location.lower() or job.get("remote", False)

        description_html = job.get("jobDescription", "") or ""
        description = _strip_html(description_html)

        return JobPostingDTO(
            source="workday",
            external_id=str(job.get("jobId", "")),
            title=job.get("title", ""),
            company=tenant,
            location=location,
            remote=remote,
            description=description,
            url=f"https://{tenant}.myworkdayjobs.com/en-US/{site}/job/{job.get('jobId', '')}",
            extra={"tenant": tenant, "site": site},
        )