"""New Orleans, Louisiana is not Orleans, Ontario: it must not count as Ottawa-Gatineau.

``"orleans"`` is a substring of "New Orleans", and neither module listed Louisiana
or New Orleans as foreign, so a US onsite role was scored as a National Capital
Region fit. Both modules must stay in sync, and the real NCR suburb Orleans
(Ontario) must keep its Phase 3 treatment.
"""

from __future__ import annotations

import pytest

from app.decisioning import Decision, DecisionContext, JobFacts, evaluate_job
from app.targeting import Priority, classify_role

DESC = (
    "Investigate card fraud alerts, chargebacks and suspicious transactions "
    "for a banking team, including case documentation and customer outreach."
)
CTX = DecisionContext(
    target_locations=("Ottawa", "Gatineau", "National Capital Region", "Remote Canada", "Canada"),
    target_keywords=("fraud",),
)
NEW_ORLEANS = ("New Orleans, Louisiana", "New Orleans, LA", "New Orleans", "Louisiana, United States")
NCR_SUBURBS = ("Orléans, ON", "Orleans, Ontario", "Orléans, Ontario, Canada", "Ottawa, Ontario", "Gatineau, Québec")


def _evaluate(location: str):
    job = JobFacts(title="Financial Crime Investigator", company="Bank", location=location, description=DESC)
    return evaluate_job(job, CTX)


def _classify(location: str):
    return classify_role(
        title="Financial Crime Investigator", description=DESC, company="Bank", location=location
    )


def test_decisioning_rejects_new_orleans_onsite():
    report = _evaluate("New Orleans, Louisiana")
    assert report.decision is Decision.REJECT, (
        f"New Orleans onsite job was {report.decision.value} (vetoes={report.vetoes}, reason={report.reason!r})"
    )
    assert report.vetoes == ("international_non_canada",)


def test_targeting_does_not_give_new_orleans_ncr_priority():
    decision = _classify("New Orleans, Louisiana")
    assert decision.priority is Priority.REVIEW_ONLY, (
        f"classify_role gave {decision.priority.value} flags={decision.flags} reason={decision.reason!r}"
    )
    assert decision.vetoes == ["international_non_canada"]
    assert "ottawa_ncr_priority" not in decision.flags


@pytest.mark.parametrize("location", NEW_ORLEANS)
def test_new_orleans_variants_never_get_ncr_flag(location):
    assert "ottawa_ncr_priority" not in _classify(location).flags
    assert _evaluate(location).decision is Decision.REJECT


@pytest.mark.parametrize("location", NCR_SUBURBS)
def test_ncr_locations_stay_ncr_in_decisioning(location):
    report = _evaluate(location)
    assert report.decision is not Decision.REJECT
    assert report.vetoes == ()


@pytest.mark.parametrize("location", NCR_SUBURBS)
def test_ncr_locations_stay_ncr_in_targeting(location):
    decision = _classify(location)
    assert decision.priority is Priority.A
    assert "ottawa_ncr_priority" in decision.flags
    assert decision.vetoes == []


def test_phase3_onsite_rule_unchanged_outside_ncr():
    toronto = "Toronto, Ontario, Canada"
    assert _evaluate(toronto).vetoes == ("non_remote_outside_ottawa",)
    assert _classify(toronto).vetoes == ["non_remote_outside_ottawa"]
