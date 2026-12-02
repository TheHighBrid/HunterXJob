"""Workable public Job Board API adapter (no scraping, no ToS issue).

API docs: https://developers.workable.com/docs/job-board-api
Endpoint: https://{subdomain}.workable.com/api/v3/jobs
"""
from __future__ import annotations

import re

import httpx

from app.services.job_sources.base import JobPostingDTO, JobSourceAdapter

_BASE_URL = "https://{subdomain}.workable.com/api/v3/jobs"


def _strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


class WorkableSourceAdapter(JobSourceAdapter):
    """Fetches jobs from Workable public API."""

    def __init__(self, subdomains: list[str], timeout: float = 20.0):
        """subdomains: list of company subdomain names (e.g., ['company1', 'company2'])."""
        self.subdomains = subdomains
        self.timeout = timeout

    def search(self, query: str = "", location: str = "") -> list[JobPostingDTO]:
        results: list[JobPostingDTO] = []
        with httpx.Client(timeout=self.timeout) as client:
            for subdomain in self.subdomains:
                url = _BASE_URL.format(subdomain=subdomain)
                try:
                    resp = client.get(url)
                    resp.raise_for_status()
                except httpx.HTTPError:
                    continue

                data = resp.json()
                for job in data.get("jobs", []):
                    dto = self._parse_job(subdomain, job)
                    if query and query.lower() not in dto.title.lower():
                        continue
                    if location and location.lower() not in dto.location.lower():
                        continue
                    results.append(dto)
        return results

    @staticmethod
    def _parse_job(subdomain: str, job: dict) -> JobPostingDTO:
        location = ""
        loc_obj = job.get("location")
        if isinstance(loc_obj, dict):
            location = loc_obj.get("city", "") or loc_obj.get("country", "") or ""
        elif isinstance(loc_obj, str):
            location = loc_obj

        description_html = job.get("description", "") or ""
        description = _strip_html(description_html)

        remote = job.get("remote", False) or "remote" in description.lower() or "remote" in location.lower()

        return JobPostingDTO(
            source="workable",
            external_id=str(job.get("id")),
            title=job.get("title", ""),
            company=subdomain,
            location=location,
            remote=remote,
            description=description,
            url=job.get("application_url", "") or job.get("shortlink", ""),
            extra={"subdomain": subdomain},
        )