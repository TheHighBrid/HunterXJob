"""Recruitee public API adapter (no scraping, no ToS issue).

API docs: https://recruitee.com/api/docs
Endpoint: https://{company_id}.recruitee.com/api/v1/offers
"""
from __future__ import annotations

import re

import httpx

from app.services.job_sources.base import JobPostingDTO, JobSourceAdapter

_BASE_URL = "https://{company_id}.recruitee.com/api/v1/offers"


def _strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


class RecruiteeSourceAdapter(JobSourceAdapter):
    """Fetches jobs from Recruitee public API."""

    def __init__(self, company_ids: list[str], timeout: float = 20.0):
        """company_ids: list of Recruitee company subdomain names."""
        self.company_ids = company_ids
        self.timeout = timeout

    def search(self, query: str = "", location: str = "") -> list[JobPostingDTO]:
        results: list[JobPostingDTO] = []
        with httpx.Client(timeout=self.timeout) as client:
            for company_id in self.company_ids:
                url = _BASE_URL.format(company_id=company_id)
                try:
                    resp = client.get(url)
                    resp.raise_for_status()
                except httpx.HTTPError:
                    continue

                data = resp.json()
                for job in data.get("offers", []):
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
            location = loc_obj.get("name", "") or loc_obj.get("city", "") or ""
        elif isinstance(loc_obj, str):
            location = loc_obj

        description_html = job.get("description", "") or ""
        description = _strip_html(description_html)

        remote = job.get("remote", False) or "remote" in description.lower() or "remote" in location.lower()

        return JobPostingDTO(
            source="recruitee",
            external_id=str(job.get("id")),
            title=job.get("title", ""),
            company=company_id,
            location=location,
            remote=remote,
            description=description,
            url=job.get("url", "") or f"https://{company_id}.recruitee.com/o/{job.get('id')}",
            extra={"company_id": company_id},
        )