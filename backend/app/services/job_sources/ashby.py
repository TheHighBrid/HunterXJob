"""Ashby public Job Board API adapter (no scraping, no ToS issue).

API docs: https://jobs.ashbyhq.com/api/non-user-graphql
Uses GraphQL query to fetch job postings.
"""
from __future__ import annotations

import re

import httpx

from app.services.job_sources.base import JobPostingDTO, JobSourceAdapter

_GRAPHQL_QUERY = """
query JobBoard($organizationHostedJobsPageName: String!) {
  jobBoard: organizationHostedJobsPage(name: $organizationHostedJobsPageName) {
    jobPostings(first: 100) {
      edges {
        node {
          id
          title
          locationName
          locationType
          isRemote
          descriptionHtml
          departmentName
          employmentType
          applyUrl
          publishedAt
        }
      }
    }
  }
}
"""

_BASE_URL = "https://jobs.ashbyhq.com/api/non-user-graphql"


def _strip_html(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()


class AshbySourceAdapter(JobSourceAdapter):
    """Fetches jobs from Ashby public GraphQL API."""

    def __init__(self, org_names: list[str], timeout: float = 20.0):
        """org_names: list of organization subdomain names (e.g., ['coinbase', 'notion'])."""
        self.org_names = org_names
        self.timeout = timeout

    def search(self, query: str = "", location: str = "") -> list[JobPostingDTO]:
        results: list[JobPostingDTO] = []
        with httpx.Client(timeout=self.timeout) as client:
            for org in self.org_names:
                try:
                    resp = client.post(
                        _BASE_URL,
                        json={
                            "query": _GRAPHQL_QUERY,
                            "variables": {"organizationHostedJobsPageName": org},
                        },
                    )
                    resp.raise_for_status()
                except httpx.HTTPError:
                    continue

                data = resp.json()
                job_board = data.get("data", {}).get("jobBoard")
                if not job_board:
                    continue

                for edge in job_board.get("jobPostings", {}).get("edges", []):
                    job = edge.get("node", {})
                    dto = self._parse_job(org, job)
                    if query and query.lower() not in dto.title.lower():
                        continue
                    if location and location.lower() not in dto.location.lower():
                        continue
                    results.append(dto)
        return results

    @staticmethod
    def _parse_job(org: str, job: dict) -> JobPostingDTO:
        location = job.get("locationName", "") or ""
        remote = job.get("isRemote", False)

        description_html = job.get("descriptionHtml", "") or ""
        description = _strip_html(description_html)

        return JobPostingDTO(
            source="ashby",
            external_id=str(job.get("id")),
            title=job.get("title", ""),
            company=org,
            location=location,
            remote=remote,
            description=description,
            url=job.get("applyUrl", ""),
            extra={"org_name": org},
        )