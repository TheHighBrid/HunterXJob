"""SmartRecruiters Job Board API adapter.

SmartRecruiters has a public API but often has DataDome anti-bot protection
on the pre-form navigation. This adapter provides basic discovery.
"""
from __future__ import annotations

import re

import httpx

from app.services.job_sources.base import JobPostingDTO, JobSourceAdapter

_BASE_URL = "https://api.smartrecruiters.com/v1/companies/{company_id}/postings"


def _strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


class SmartRecruitersSourceAdapter(JobSourceAdapter):
    """Fetches jobs from SmartRecruiters public API."""

    def __init__(self, company_ids: list[str], timeout: float = 20.0):
        """company_ids: list of SmartRecruiters company identifiers."""
        self.company_ids = company_ids
        self.timeout = timeout

    def search(self, query: str = "", location: str = "") -> list[JobPostingDTO]:
        results: list[JobPostingDTO] = []
        with httpx.Client(timeout=self.timeout) as client:
            for company_id in self.company_ids:
                url = _BASE_URL.format(company_id=company_id)
                try:
                    resp = client.get(url, params={"limit": 100, "offset": 0})
                    resp.raise_for_status()
                except httpx.HTTPError:
                    continue

                data = resp.json()
                for job in data.get("content", []):
                    dto = self._parse_job(company_id, job)
                    if query and query.lower() not in dto.title.lower():
                        continue
                    if location and location.lower() not in dto.location.lower():
                        continue
                    results.append(dto)
        return results

    @staticmethod
    def _parse_job(company_id: str, job: dict) -> JobPostingDTO:
        location = ""
        loc_obj = job.get("location")
        if isinstance(loc_obj, dict):
            location = loc_obj.get("city", "") or loc_obj.get("country", "") or loc_obj.get("region", "") or ""
        elif isinstance(loc_obj, str):
            location = loc_obj

        description_html = job.get("jobDescription", "") or job.get("description", "") or ""
        description = _strip_html(description_html)

        remote = job.get("remote", False) or "remote" in description.lower() or "remote" in location.lower()

        return JobPostingDTO(
            source="smartrecruiters",
            external_id=str(job.get("id", "")),
            title=job.get("name", "") or job.get("title", ""),
            company=company_id,
            location=location,
            remote=remote,
            description=description,
            url=job.get("url", "") or job.get("applyUrl", ""),
            extra={"company_id": company_id},
        )