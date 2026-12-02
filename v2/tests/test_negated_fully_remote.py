"""A negated remote phrase in the description must not count as remote.

``evaluate_job`` treated any occurrence of "fully remote" or "100% remote" in
the first 800 characters as remote, so a Toronto onsite posting that said
"This is not a fully remote position" bypassed the Ottawa-Gatineau onsite
rule and shortlisted. Only an affirmative remote phrase, the job.remote
flag, or a remote term in the title or location should count. Phase 3
location rules are otherwise unchanged.
"""

from __future__ import annotations

import pytest

from app.decisioning import Decision, DecisionContext, JobFacts, evaluate_job

CTX = DecisionContext(
    target_locations=("Ottawa", "Gatineau", "National Capital Region", "Remote Canada", "Canada"),
    target_keywords=("fraud",),
)
DUTIES = (
    "Investigate card fraud alerts, chargebacks and suspicious transactions "
    "for a banking team, including case documentation and customer outreach."
)
NEGATIONS = (
    "This is not a fully remote position. ",
    "This is not 100% remote. ",
    "The role isn't fully remote. ",
    "Team members aren't fully remote. ",
    "This is not a remote role. ",
)


def _job(location: str, description: str, *, remote: bool = False) -> JobFacts:
    return JobFacts(
        title="Financial Crime Investigator",
        company="Canadian Bank",
        location=location,
        description=description,
        remote=remote,
    )


def _evaluate(location: str, description: str, *, remote: bool = False):
    return evaluate_job(_job(location, description, remote=remote), CTX)


def test_toronto_onsite_with_negated_fully_remote_does_not_shortlist():
    report = _evaluate("Toronto, Ontario, Canada", "This is not a fully remote position. " + DUTIES)
    assert report.decision is Decision.REJECT, (
        f"Toronto onsite job with a negated fully-remote phrase was {report.decision.value} "
        f"(vetoes={report.vetoes}, reason={report.reason!r}, score={report.score})"
    )
    assert report.vetoes == ("non_remote_outside_ottawa",)


@pytest.mark.parametrize("prefix", NEGATIONS)
def test_negated_remote_phrases_do_not_exempt_toronto_onsite(prefix):
    report = _evaluate("Toronto, Ontario, Canada", prefix + DUTIES)
    assert report.decision is Decision.REJECT
    assert report.vetoes == ("non_remote_outside_ottawa",)


def test_affirmative_fully_remote_canada_stays_remote():
    report = _evaluate("Toronto, Ontario, Canada", "This is a fully remote position. " + DUTIES)
    assert report.decision is not Decision.REJECT
    assert report.vetoes == ()


def test_affirmative_100_percent_remote_canada_stays_remote():
    report = _evaluate("Remote, Canada", "100% remote opportunity across Canada. " + DUTIES)
    assert report.decision is not Decision.REJECT
    assert report.vetoes == ()


def test_ottawa_onsite_unaffected():
    report = _evaluate(
        "Ottawa, Ontario, Canada",
        "On-site role in Ottawa. " + DUTIES,
        remote=False,
    )
    assert report.decision is not Decision.REJECT
    assert report.vetoes == ()


def test_job_remote_flag_still_counts_without_description_phrase():
    report = _evaluate("Toronto, Ontario, Canada", DUTIES, remote=True)
    assert report.decision is not Decision.REJECT
    assert report.vetoes == ()


def test_job_remote_false_without_phrase_still_rejects_toronto_onsite():
    report = _evaluate("Toronto, Ontario, Canada", DUTIES, remote=False)
    assert report.decision is Decision.REJECT
    assert report.vetoes == ("non_remote_outside_ottawa",)
