"""Regression tests for Execution Blueprint fixes (HX-03, HX-06, HX-07)."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

from app.answer_vault import _canonical_key
from app.browser_filler import _WORKDAY_AUTOMATION_ALIASES
from app.config import Settings
from app.greenhouse_form import FormFetchError, RealForm
from app.knowledge_book import KnowledgeBook
from app.profile import Fact, VerifiedProfile
from app.real_forms import LiveFormProvider
from app.reporting_engine import (
    ApplicationQASummary,
    PeriodReport,
    QAEntry,
    ReportGenerator,
    compute_autonomy_metrics,
)


def test_report_to_json_serializes_nested_qa_summaries() -> None:
    report = PeriodReport(
        period="daily",
        start_date="2026-12-19T00:00:00+00:00",
        end_date="2026-12-20T00:00:00+00:00",
        generated_at="2026-12-19T12:00:00+00:00",
        timezone="America/Toronto",
        jobs_discovered=1,
        jobs_shortlisted=1,
        jobs_vetoed=0,
        veto_reasons={},
        dry_runs_completed=1,
        live_applications_submitted=0,
        submissions_confirmed=0,
        submissions_uncertain=0,
        duplicates_blocked=0,
        follow_ups_scheduled=0,
        follow_ups_dispatched=0,
        active_review_tasks=0,
        active_handoff_items=0,
        portals_navigated=["ashby"],
        sessions_reused=0,
        new_accounts_created=0,
        mfa_captcha_handoffs=0,
        application_qa_summaries=[
            ApplicationQASummary(
                application_id="app-1",
                job_id="job-1",
                job_title="Analyst",
                company="ExampleCo",
                platform="ashby",
                resume_ats_keyword_match_delta=0.1,
                cover_letter_attached=False,
                qa_entries=[
                    QAEntry(
                        application_id="app-1",
                        job_id="job-1",
                        job_title="Analyst",
                        company="ExampleCo",
                        question_key="salary",
                        question_label="Salary",
                        answer_value="65000",
                        answer_source="preference_salary",
                        truth_guard_verdict="pass",
                        dom_verified=True,
                    )
                ],
            )
        ],
        failure_clusters_detected=0,
        patches_synthesized=0,
        tournament_results=[],
        promoted_champions=[],
        unresolved_question_gaps=[],
    )
    gen = ReportGenerator.__new__(ReportGenerator)
    parsed = json.loads(gen.to_json(report))
    assert isinstance(parsed["application_qa_summaries"], list)
    assert isinstance(parsed["application_qa_summaries"][0], dict)
    assert parsed["application_qa_summaries"][0]["company"] == "ExampleCo"
    assert isinstance(parsed["application_qa_summaries"][0]["qa_entries"][0], dict)
    assert parsed["application_qa_summaries"][0]["qa_entries"][0]["answer_value"] == "65000"


def test_knowledge_book_handles_french_salary_and_experience() -> None:
    profile = VerifiedProfile(
        facts=[
            Fact(
                key="emp-1",
                category="employment",
                data={"employer": "ExampleBank", "title": "Fraud Analyst"},
            )
        ]
    )
    kb = KnowledgeBook(profile=profile)
    kb.preferences["desired_salary"] = "72000"

    salary_answer, salary_source = kb.resolve_screening_question(
        "Quel salaire annuel (en dollars canadiens) te donnerait vraiment envie de signer une offre pour ce poste?",
        options=[],
    )
    assert salary_answer == "72000"
    assert salary_source == "preference_salary"

    exp_answer, exp_source = kb.resolve_screening_question(
        "Décris-nous ton expérience dans les technologies financières (fintech) ou les services financiers, s'il y a lieu.",
        options=[],
    )
    assert exp_source == "profile_experience_narrative"
    assert "expérience" in exp_answer.lower()
    assert "opérations financières" in exp_answer.lower()


def test_workday_automation_aliases_include_email() -> None:
    assert "email" in _WORKDAY_AUTOMATION_ALIASES
    assert "email" in _WORKDAY_AUTOMATION_ALIASES["email"]


def test_aggregator_redirect_routes_to_destination_ats_and_preserves_identity() -> None:
    provider = LiveFormProvider(Settings(ashby_browser_verify=False))
    job = SimpleNamespace(
        id="job-linkedin-123",
        url="https://www.linkedin.com/jobs/view/1234567890/",
        platform="linkedin",
        source="linkedin",
        title="Fraud Analyst",
        company="ExampleCo",
        location="Ottawa, ON",
        external_id="1234567890",
    )
    ashby_url = "https://jobs.ashbyhq.com/exampleco/11111111-2222-3333-4444-555555555555"
    redirect_form = RealForm(
        platform="linkedin",
        source="linkedin",
        url=job.url,
        title=job.title,
        controls=[],
        handoff="external_ats_redirect",
        metadata={
            "external_ats_url": ashby_url,
            "external_ats_platform": "ashby",
        },
    )
    dest_form = RealForm(
        platform="ashby",
        source="ashby",
        url=ashby_url,
        title=job.title,
        controls=[],
        metadata={"api_source": "ashby"},
    )
    with patch("app.real_forms.fetch_linkedin_form", return_value=redirect_form), patch(
        "app.real_forms.fetch_ashby_form", return_value=dest_form
    ) as mock_ashby:
        result = provider.fetch(job)

    mock_ashby.assert_called_once()
    assert result.platform == "ashby"
    assert result.metadata["routed_from_platform"] == "linkedin"
    assert result.metadata["original_job_id"] == "job-linkedin-123"
    assert result.metadata["external_ats_platform"] == "ashby"


def test_aggregator_redirect_blocks_loop_and_keeps_handoff_on_error() -> None:
    provider = LiveFormProvider(Settings())
    job = SimpleNamespace(
        id="job-indeed-1",
        url="https://ca.indeed.com/viewjob?jk=abcdef123456",
        platform="indeed",
        source="indeed",
        title="Risk Analyst",
        company="ExampleCo",
        location="Toronto, ON",
        external_id="abcdef123456",
    )
    loop_form = RealForm(
        platform="indeed",
        source="indeed",
        url=job.url,
        title=job.title,
        controls=[],
        handoff="external_ats_redirect",
        metadata={
            "external_ats_url": "https://www.linkedin.com/jobs/view/999/",
            "external_ats_platform": "linkedin",
        },
    )
    routed_loop = provider._route_external_ats(loop_form, job, "indeed")
    assert routed_loop is loop_form

    failing_form = RealForm(
        platform="indeed",
        source="indeed",
        url=job.url,
        title=job.title,
        controls=[],
        handoff="external_ats_redirect",
        metadata={
            "external_ats_url": "https://jobs.ashbyhq.com/exampleco/dead-link",
            "external_ats_platform": "ashby",
        },
    )
    with patch("app.real_forms.fetch_ashby_form", side_effect=FormFetchError("form_unavailable", "404")):
        kept = provider._route_external_ats(failing_form, job, "indeed")
    assert kept is failing_form
    assert kept.handoff == "external_ats_redirect"
    assert any("keeping handoff" in w for w in kept.warnings)


def test_answer_vault_maps_french_aliases_to_canonical_keys() -> None:
    assert _canonical_key("salaire_annuel") == "salary_expectation"
    assert _canonical_key("attentes_salariales") == "salary_expectation"
    assert _canonical_key("remuneration") == "salary_expectation"
    assert _canonical_key("taux_horaire") == "hourly_rate_expectation"
    assert _canonical_key("autorise_a_travailler") == "work_authorization"
    assert _canonical_key("parrainage_visa") == "sponsorship"
    assert _canonical_key("cote_de_securite") == "security_clearance"
    assert _canonical_key("disponibilite") == "start_date"
    assert _canonical_key("bilingue") == "language_french"
    assert _canonical_key("adresse_courriel") == "email"
    assert _canonical_key("numero_de_telephone") == "phone"


def test_compute_autonomy_metrics_untested_and_measured() -> None:
    untested = compute_autonomy_metrics(confirmed_without_human=0, eligible_due=0)
    assert untested["status"] == "untested"
    assert untested["rate_pct"] is None

    measured = compute_autonomy_metrics(
        confirmed_without_human=3,
        eligible_due=5,
        human_assisted=1,
        uncertain=1,
        blocked_or_handoff=0,
    )
    assert measured["status"] == "measured"
    assert measured["rate_pct"] == 60.0
    assert measured["completed_without_human"] == 3
    assert measured["eligible_due"] == 5
