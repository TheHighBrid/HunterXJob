"""A single target keyword must expand to its title synonyms, like two or more do.

Before this fix ``_title_alignment_matches`` returned early when only one target
keyword was configured, so "Financial Crime Investigator" was rejected for
``fraud`` while it shortlisted for ``fraud`` + ``aml``. Every Phase 3 veto
(Ottawa-Gatineau onsite/hybrid rule, non-target role domains, company-name
overlap) must still apply unchanged.
"""

from __future__ import annotations

from app.decisioning import Decision, DecisionContext, JobFacts, evaluate_job

OTTAWA = "Ottawa, Ontario, Canada"
DESC = "Investigate card fraud alerts, chargebacks and suspicious transactions for a Canadian bank."


def _ctx(*keywords: str) -> DecisionContext:
    return DecisionContext(target_locations=("Ottawa", "Gatineau", "Remote Canada", "Canada"), target_keywords=keywords)


def _job(title: str, location: str = OTTAWA, description: str = DESC, remote: bool = False) -> JobFacts:
    return JobFacts(title=title, company="Canadian Bank", location=location, description=description, remote=remote)


def test_single_keyword_expands_to_title_synonyms():
    report = evaluate_job(_job("Financial Crime Investigator"), _ctx("fraud"))
    assert "no_role_overlap" not in report.vetoes
    assert report.decision is not Decision.REJECT


def test_single_keyword_matches_multi_keyword_alignment():
    single = evaluate_job(_job("Financial Crime Investigator"), _ctx("fraud"))
    multi = evaluate_job(_job("Financial Crime Investigator"), _ctx("fraud", "zzzunusedkeyword"))
    assert single.decision is multi.decision
    assert single.vetoes == multi.vetoes


def test_single_french_keyword_expands():
    report = evaluate_job(_job("Analyste, rétrofacturation", location="Gatineau, Québec, Canada"), _ctx("fraude"))
    assert "no_role_overlap" not in report.vetoes


def test_unrelated_title_still_rejected_with_single_keyword():
    report = evaluate_job(_job("Office Administrator", description="Manage calendars and invoices."), _ctx("fraud"))
    assert report.decision is Decision.REJECT
    assert report.vetoes == ("no_role_overlap",)


def test_synonym_in_description_only_does_not_align_title():
    report = evaluate_job(_job("Office Administrator", description="Support the financial crime team."), _ctx("fraud"))
    assert report.vetoes == ("no_role_overlap",)


def test_ottawa_gatineau_onsite_rule_unchanged_for_single_keyword():
    report = evaluate_job(_job("Financial Crime Investigator", location="Toronto, Ontario, Canada (Hybrid)"), _ctx("fraud"))
    assert report.decision is Decision.REJECT
    assert report.vetoes == ("non_remote_outside_ottawa",)


def test_non_target_role_domain_still_vetoed_for_single_keyword():
    report = evaluate_job(_job("Product Manager, Financial Crime"), _ctx("fraud"))
    assert report.decision is Decision.REJECT
    assert report.vetoes == ("excluded_title",)
