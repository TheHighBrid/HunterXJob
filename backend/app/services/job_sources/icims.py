"""iCIMS Job Board API adapter.

iCIMS has a REST API for job search but often requires specific configuration.
This is a basic implementation.
"""
from __future__ import annotations

import re

import httpx

from app.services.job_sources.base import JobPostingDTO, JobSourceAdapter

# iCIMS career sites typically use this pattern
_BASE_URL = "https://{company}.icims.com/jobs/search"


def _strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


class ICIMSourceAdapter(JobSourceAdapter):
    """Fetches jobs from iCIMS career sites.

    Note: iCIMS APIs are often tenant-specific. This implementation
    attempts to use the public search endpoint.
    """

    def __init__(self, company_subdomains: list[str], timeout: float = 20.0):
        """company_subdomains: list of iCIMS company subdomains."""
        self.company_subdomains = company_subdomains
        self.timeout = timeout

    def search(self, query: str = "", location: str = "") -> list[JobPostingDTO]:
        results: list[JobPostingDTO] = []
        with httpx.Client(timeout=self.timeout) as client:
            for company in self.company_subdomains:
                url = _BASE_URL.format(company=company)
                try:
                    # iCIMS often uses a POST with search parameters
                    api_url = f"https://{company}.icims.com/api/v1/companies/{company}/jobs"
                    resp = client.post(
                        api_url,
                        json={"search": query, "location": location, "limit": 100},
                    )
                    resp.raise_for_status()
                except httpx.HTTPError:
                    # Try the public search page
                    try:
                        resp = client.get(url, params={"search": query, "location": location})
                        resp.raise_for_status()
                        # Would need HTML parsing here
                    except httpx.HTTPError:
                        continue

                data = resp.json()
                for job in data.get("jobs", []):
                    dto = self._parse_job(company, job)
                    if location and location.lower() not in dto.location.lower():
                        continue
                    results.append(dto)
        return results

    @staticmethod
    def _parse_job(company: str, job: dict) -> JobPostingDTO:
        location = ""
        loc_obj = job.get("location")
        if isinstance(loc_obj, dict):
            location = loc_obj.get("city", "") or loc_obj.get("state", "") or loc_obj.get("country", "") or ""
        elif isinstance(loc_obj, str):
            location = loc_obj

        description_html = job.get("description", "") or ""
        description = _strip_html(description_html)

        remote = job.get("remote", False) or "remote" in description.lower() or "remote" in location.lower()

        return JobPostingDTO(
            source="icims",
            external_id=str(job.get("id", "")),
            title=job.get("title", ""),
            company=company,
            location=location,
            remote=remote,
            description=description,
            url=job.get("applyUrl", "") or f"https://{company}.icims.com/jobs/{job.get('id')}/login",
            extra={"company": company},
        )