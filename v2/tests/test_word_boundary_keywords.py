"""Role keywords must match on word starts, not inside unrelated words.

``_keyword_matches`` and the synonym check used plain substring tests on the
normalized text, so ``aml`` matched "Streamline", ``risk`` matched "Brisk" and
``credit`` matched "Accreditation", letting unrelated titles pass title
alignment. Matching now requires the keyword to start at a word boundary
(plurals and suffixes such as "analysts" still match). The veto and exclusion
lists (blacklisted companies, excluded titles, excluded locations) keep their
original substring matching, so no veto is looser than before.
"""

from __future__ import annotations

import pytest

from app.decisioning import Decision, DecisionContext, JobFacts, _keyword_matches, evaluate_job

LOCATIONS = ("Ottawa", "Gatineau", "Remote Canada", "Canada")
DESC = (
    "Review alerts, document cases and work with customers and partner teams "
    "in a regulated banking environment, following established procedures daily."
)


def _evaluate(title, keywords, *, location="Ottawa, Ontario, Canada", company="Canadian Bank", **ctx):
    job = JobFacts(title=title, company=company, location=location, description=DESC)
    return evaluate_job(job, DecisionContext(target_locations=LOCATIONS, target_keywords=keywords, **ctx))


# ---- red on main: keyword inside an unrelated word ---------------------------

@pytest.mark.parametrize(
    ("text", "keyword"),
    [
        ("Streamline Operations Specialist", "aml"),
        ("Brisk Payments Associate", "risk"),
        ("Accreditation Officer", "credit"),
    ],
)
def test_keyword_helper_ignores_keyword_inside_other_word(text, keyword):
    assert _keyword_matches(text, (keyword,)) == ()


@pytest.mark.parametrize(
    ("title", "keyword"),
    [
        ("Streamline Operations Specialist", "aml"),
        ("Brisk Payments Associate", "risk"),
        ("Accreditation Officer", "credit"),
    ],
)
def test_evaluate_rejects_unrelated_title_with_no_role_overlap(title, keyword):
    report = _evaluate(title, (keyword,))
    assert report.decision is Decision.REJECT, (
        f"{title!r} was {report.decision.value} (keywords={report.matched_keywords}, reason={report.reason!r})"
    )
    assert report.vetoes == ("no_role_overlap",)


# ---- controls: real matches keep working ------------------------------------

@pytest.mark.parametrize(
    ("text", "keyword"),
    [
        ("AML Analyst", "aml"),
        ("Senior AML/KYC Analyst", "aml"),
        ("Risk Analysts", "risk"),
        ("Credit Analyst", "credit"),
        ("Fraud Analysts", "fraud"),
        ("Analyste conformité", "conformité"),
        ("Analyste en fraude", "fraude"),
        ("Financial Crime Investigator", "financial crime"),
        ("Anti-Money Laundering Analyst", "anti money laundering"),
    ],
)
def test_real_keyword_matches_still_match(text, keyword):
    assert _keyword_matches(text, (keyword,)) == (keyword,)


@pytest.mark.parametrize(
    ("title", "keyword"),
    [
        ("Anti-Money Laundering Analyst", "aml"),
        ("Anti Money Laundering Analyst", "aml"),
        ("Financial Crime Investigator", "fraud"),
        ("Analyste en criminalité financière", "fraud"),
        ("Analyste rétrofacturation", "fraude"),
        ("Dispute Resolution Specialist", "disputes"),
    ],
)
def test_multi_word_and_french_synonyms_still_align(title, keyword):
    report = _evaluate(title, (keyword,))
    assert "no_role_overlap" not in report.vetoes
    assert report.decision is not Decision.REJECT


def test_synonym_inside_other_word_does_not_align():
    report = _evaluate("Brisk Payments Associate", ("compliance",))
    assert report.vetoes == ("no_role_overlap",)


# ---- controls: vetoes keep their strictness ---------------------------------

def test_excluded_title_still_matches_inside_longer_word():
    report = _evaluate("Salesforce Fraud Analyst", ("fraud",), excluded_titles=("sales",))
    assert report.vetoes == ("excluded_title",)


def test_excluded_title_still_matches_plural():
    report = _evaluate("Fraud Managers", ("fraud",), excluded_titles=("manager",))
    assert report.vetoes == ("excluded_title",)


def test_blacklisted_company_still_matches_inside_longer_name():
    report = _evaluate("Fraud Analyst", ("fraud",), company="Acmecorp International", blacklisted_companies=("acme",))
    assert report.vetoes == ("blacklisted_company",)


def test_excluded_location_still_matches_inside_longer_name():
    report = _evaluate("Fraud Analyst", ("fraud",), location="Tokyo-shi, Japan", excluded_locations=("tokyo",))
    assert report.decision is Decision.REJECT


def test_phase3_vetoes_unchanged():
    assert _evaluate("Product Manager, Financial Crime", ("fraud",)).vetoes == ("excluded_title",)
    assert _evaluate("Fraud Analyst", ("fraud",), location="Toronto, Ontario, Canada (Hybrid)").vetoes == (
        "non_remote_outside_ottawa",
    )
    assert _evaluate("Chief Risk Officer", ("risk",)).vetoes == ("excluded_title",)
    assert _evaluate("Account Executive, Fraud", ("fraud",)).vetoes == ("excluded_title",)
