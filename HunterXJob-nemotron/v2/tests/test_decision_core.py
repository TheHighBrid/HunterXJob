from app.answer_vault import (
    AnswerRecord,
    AnswerSource,
    AnswerVault,
    FieldRequest,
    ResolutionStatus,
)
from app.decisioning import Decision, DecisionContext, JobFacts, evaluate_job
from app.liveness import Liveness, classify_liveness


def test_decision_engine_rejects_excluded_location():
    report = evaluate_job(
        JobFacts(title="Fraud Analyst", company="Example", location="US Remote", description="Fraud and compliance operations", remote=True),
        DecisionContext(target_locations=("Ottawa", "Remote Canada", "Canada"), target_keywords=("fraud", "compliance"), excluded_locations=("United States", "US Remote")),
    )
    assert report.decision is Decision.REJECT
    assert report.reason == "excluded location"


def test_decision_engine_scores_relevant_canadian_role():
    report = evaluate_job(
        JobFacts(
            title="Bilingual Fraud Analyst",
            company="Canadian Bank",
            location="Ottawa, Ontario, Canada",
            description=("Investigate fraud alerts, follow AML and compliance controls, document evidence, support credit-card disputes, "
                         "and communicate with customers in English and French. The analyst works with banking operations and payment-risk teams."),
        ),
        DecisionContext(target_locations=("Ottawa", "Remote Canada", "Canada"), target_keywords=("fraud", "compliance", "bilingual", "aml", "credit"), excluded_locations=("United States", "US Remote"), excluded_titles=("software engineer",)),
    )
    assert report.decision is Decision.SHORTLIST
    assert report.score >= 60
    assert "fraud" in report.matched_keywords
    assert {dimension.name for dimension in report.dimensions} == {"role_relevance", "location_fit", "sector_fit", "language_fit", "seniority_fit", "evidence_quality"}


def test_company_name_does_not_create_role_overlap():
    report = evaluate_job(
        JobFacts(title="Office Administrator", company="Fraud Solutions Inc", location="Ottawa, Ontario, Canada", description="Manage calendars, invoices, records, and office supplies for the local team."),
        DecisionContext(target_locations=("Ottawa",), target_keywords=("fraud",)),
    )
    assert report.decision is Decision.REJECT
    assert report.vetoes == ("no_role_overlap",)


def test_unicode_blacklist_and_keyword_normalization_is_not_empty():
    description = ("Analyser les dossiers de conformité, évaluer les risques financiers, documenter les contrôles, préparer les rapports de suivi, "
                   "collaborer avec les équipes opérationnelles et signaler les écarts selon les procédures internes et les exigences réglementaires applicables.")
    rejected = evaluate_job(
        JobFacts(title="Analyste conformité", company="Example", location="Montréal, Québec", description=description),
        DecisionContext(target_locations=("Montréal",), target_keywords=("conformité",), blacklisted_companies=("Société interdite",)),
    )
    assert rejected.decision is Decision.SHORTLIST
    blacklisted = evaluate_job(
        JobFacts(title="Analyste conformité", company="Société interdite", location="Montréal, Québec", description=description),
        DecisionContext(target_locations=("Montréal",), target_keywords=("conformité",), blacklisted_companies=("Société interdite",)),
    )
    assert blacklisted.decision is Decision.REJECT
    assert blacklisted.vetoes == ("blacklisted_company",)


SUBSTANTIVE_FRAUD_DESCRIPTION = (
    "Investigate transaction alerts, review fraud cases, document evidence, follow compliance procedures, "
    "communicate findings to internal teams, and support accurate case resolution for customers "
    "across card, deposit, and online banking channels."
)
THIN_FRAUD_DESCRIPTION = "Investigate fraud alerts and document evidence for the operations team."


def test_threshold_only_review_has_accurate_reason():
    # The description must clear the 25-word evidence floor so this test
    # isolates threshold behavior instead of tripping the thin-description flag.
    report = evaluate_job(
        JobFacts(title="Fraud Analyst", company="Example", location="Ottawa", description=SUBSTANTIVE_FRAUD_DESCRIPTION),
        DecisionContext(target_locations=("Ottawa",), target_keywords=("fraud",), shortlist_threshold=99.0),
    )
    assert report.decision is Decision.REVIEW
    assert report.review_flags == ()
    assert report.reason == "below shortlist threshold"


def test_thin_description_routes_to_review_even_when_threshold_is_met():
    report = evaluate_job(
        JobFacts(title="Fraud Analyst", company="Example", location="Ottawa", description=THIN_FRAUD_DESCRIPTION),
        DecisionContext(target_locations=("Ottawa",), target_keywords=("fraud",), shortlist_threshold=0.0),
    )
    assert report.decision is Decision.REVIEW
    assert report.review_flags == ("job description is too thin for a confident decision",)
    assert report.reason == "eligible with review flags"


def test_sensitive_answer_requires_explicit_provenance():
    vault = AnswerVault([AnswerRecord("work_authorization", "Authorized", AnswerSource.RESUME, confidence=1.0)])
    result = vault.resolve(FieldRequest("work_authorization"))
    assert result.status is ResolutionStatus.REVIEW
    assert "explicit user or policy" in result.reason


def test_sensitive_alias_is_canonicalized():
    vault = AnswerVault([AnswerRecord("WORK_AUTHORIZATION", "Authorized to work in Canada", AnswerSource.USER, confidence=1.0)])
    result = vault.resolve(FieldRequest("work-authorization"))
    assert result.status is ResolutionStatus.RESOLVED
    assert result.key == "work_authorization"


def test_empty_required_answer_is_missing():
    vault = AnswerVault([AnswerRecord("work_authorization", "", AnswerSource.USER, confidence=1.0)])
    result = vault.resolve(FieldRequest("work_authorization"))
    assert result.status is ResolutionStatus.MISSING
    assert "empty" in result.reason


def test_liveness_classifier_distinguishes_expired_blocked_and_live():
    assert classify_liveness(410, "https://example.test/job", "").status is Liveness.EXPIRED
    assert classify_liveness(200, "https://example.test/job", "Verify you are human").status is Liveness.BLOCKED
    assert classify_liveness(200, "https://example.test/job", "Apply for this job").status is Liveness.LIVE


def test_generic_job_description_does_not_prove_liveness():
    result = classify_liveness(200, "https://example.test/careers", "Welcome. Here is the job description for our careers site.")
    assert result.status is Liveness.REVIEW


def test_decision_engine_rejects_tech_pm_and_boilerplate_only_matches():
    ctx = DecisionContext(
        target_locations=("Ottawa", "Remote Canada", "Canada"),
        target_keywords=("fraud", "aml", "compliance", "credit", "risk", "bilingual"),
        excluded_locations=("United States", "US Remote"),
        excluded_titles=("software engineer", "product manager"),
    )
    boilerplate = (
        "Our fintech platform prevents fraud, ensures AML compliance, manages credit risk, "
        "and serves bilingual Canadian customers across the country."
    )
    for title in (
        "Head of MyG Core Workflows",
        "Senior Product Designer",
        "SVP, Product Management - Data Products",
        "Manager, Strategic Finance",
        "Manager, Product Support",
        "Senior People Operations Partner",
        "Full Stack Development",
    ):
        report = evaluate_job(
            JobFacts(title=title, company="FinCo", location="Remote Canada", description=boilerplate, remote=True),
            ctx,
        )
        assert report.decision is Decision.REJECT, f"{title} should be rejected, got {report}"

    # Non-Canadian remote should also be rejected cleanly
    remote_us = evaluate_job(
        JobFacts(title="Fraud Operations Specialist", company="FinCo", location="Remote - US", description=boilerplate, remote=True),
        ctx,
    )
    assert remote_us.decision is Decision.REJECT


def test_decision_engine_shortlists_aligned_fraud_aml_and_bilingual_risk_roles():
    ctx = DecisionContext(
        target_locations=("Ottawa", "Remote Canada", "Canada"),
        target_keywords=("fraud", "aml", "compliance", "credit", "risk", "bilingual"),
        excluded_locations=("United States", "US Remote"),
        excluded_titles=("software engineer", "product manager"),
    )
    long_desc = " ".join(["Investigate fraud, AML, KYC, compliance, credit risk, and client escalations."] * 10)
    for title, loc in (
        ("Sr. Fraud Analyst", "Canada"),
        ("AML Analyst - Canada Wide - Remote", "Toronto, Ontario"),
        ("Bilingual Operations Associate, Risk", "Remote, Canada"),
    ):
        report = evaluate_job(
            JobFacts(title=title, company="Wave", location=loc, description=long_desc, remote=True),
            ctx,
        )
        assert report.decision is Decision.SHORTLIST, f"{title} should shortlist, got {report}"
        assert report.score >= 68.0


def test_decision_engine_supports_ar_ap_loss_mitigation_and_remote_us():
    from app.targeting import Priority, classify_role

    ctx = DecisionContext(
        target_locations=("Ottawa", "Gatineau", "National Capital Region", "Remote", "Remote Canada", "Canada"),
        target_keywords=(
            "fraud", "disputes", "AML", "KYC", "compliance", "collections", "credit",
            "accounts receivable", "accounts payable", "loss mitigation", "risk", "investigations", "bilingual",
        ),
        excluded_locations=("Bengaluru", "Dublin", "Tokyo"),
        excluded_titles=("software engineer", "legal counsel", "product manager"),
    )

    for title, loc, is_remote in (
        ("Bilingual Inbound Fraud Specialist", "Remote - US", True),
        ("Loss Mitigation Analysis Manager", "Remote", True),
        ("Accounts Receivable Specialist", "Ottawa, ON (Hybrid)", False),
        ("Analyste principale des risques ERGP", "Ottawa, ON", False),
        ("Credit Representative", "Remote Canada", True),
    ):
        t = classify_role(title, "Fraud, collections, accounts receivable, and risk operations.", location=loc, remote=is_remote)
        assert t.priority in (Priority.A, Priority.B), f"{title} should match Priority A/B, got {t}"
        r = evaluate_job(
            JobFacts(
                title=title,
                company="FinCo",
                location=loc,
                description="Full-time role supporting fraud operations, collections, accounts receivable, and risk mitigation.",
                remote=is_remote,
            ),
            ctx,
        )
        assert r.decision in (Decision.SHORTLIST, Decision.REVIEW), f"{title} ({loc}) should be eligible, got {r}"

    # Hybrid outside Ottawa-Gatineau must still be rejected
    hybrid_to = evaluate_job(
        JobFacts(
            title="Fraud Operations Specialist",
            company="FinCo",
            location="Toronto, ON (Hybrid)",
            description="Hybrid in Toronto office 3 days per week supporting fraud operations.",
            remote=False,
        ),
        ctx,
    )
    assert hybrid_to.decision is Decision.REJECT

    # Sales, software developer, engineering manager, and data scientist roles must be excluded
    for excluded_title in (
        "Platform Sales Consultant (Bilingual)",
        "Account Manager, Enterprise Risk",
        "Senior Developer, Billing Platform",
        "Engineering Manager, Infrastructure (Device Trust)",
        "Sr Data Scientist, Finance, Brokerage & Market Risk",
        "QA Engineer, Fraud Systems",
        "Représentante des ventes, Services financiers",
        "Développeur logiciel senior",
    ):
        t_ex = classify_role(excluded_title, "Supporting bilingual risk, billing, and fraud teams.", location="Remote (Canada)", remote=True)
        assert t_ex.priority is Priority.EXCLUDED, f"{excluded_title} should be EXCLUDED, got {t_ex}"
        r_ex = evaluate_job(
            JobFacts(
                title=excluded_title,
                company="FinCo",
                location="Remote (Canada)",
                description="Supporting bilingual risk, billing, and fraud teams.",
                remote=True,
            ),
            ctx,
        )
        assert r_ex.decision is Decision.REJECT, f"{excluded_title} should be REJECTED, got {r_ex}"


def test_targeting_and_decisioning_boundary_guards():
    from datetime import UTC, datetime

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db import Base
    from app.evidence_index import _parse_role_bound, build_evidence_index
    from app.profile import add_fact, verified_profile
    from app.targeting import Priority, classify_role, parse_salary

    # Ontario, California must be flagged as foreign US, while London, ON is Canadian
    ontario_ca_us = classify_role("Fraud Analyst", "Investigate card fraud.", location="Ontario, California")
    assert ontario_ca_us.priority is Priority.REVIEW_ONLY
    assert "international_non_canada" in ontario_ca_us.vetoes

    london_on = classify_role("Fraud Analyst", "Investigate card fraud.", location="London, ON", remote=True)
    assert london_on.priority is Priority.A
    assert "remote_international" not in london_on.flags

    # Non-remote must not be treated as remote
    non_remote = classify_role("Fraud Analyst", "Investigate card fraud.", location="Non-remote, Toronto")
    assert "remote_anywhere_eligible" not in non_remote.flags
    assert non_remote.priority is Priority.REVIEW_ONLY

    # parse_salary skips non-salary bonus/portfolio numbers and detects trailing USD
    assert parse_salary("$1,500 referral bonus. Salary: $75,000 - $90,000 CAD") == (75000, 90000, "CAD")
    assert parse_salary("Manage $500k fraud portfolio. Compensation: $68,000 - $82,000 (USD)") == (68000, 82000, "USD")

    # Decisioning word-boundary matching: "TD" must not match "Ltd", "intern" must not match "Internal"
    ctx = DecisionContext(
        target_locations=("Ottawa",),
        target_keywords=("fraud",),
        excluded_titles=("intern",),
        blacklisted_companies=("TD",),
    )
    desc = SUBSTANTIVE_FRAUD_DESCRIPTION
    ok_rep = evaluate_job(
        JobFacts(title="Internal Fraud Investigator", company="Maple Ltd", location="Ottawa, ON", description=desc),
        ctx,
    )
    assert ok_rep.decision is Decision.SHORTLIST

    td_rep = evaluate_job(
        JobFacts(title="Fraud Investigator", company="TD Bank", location="Ottawa, ON", description=desc),
        ctx,
    )
    assert td_rep.decision is Decision.REJECT
    assert td_rep.vetoes == ("blacklisted_company",)

    ca_us_rep = evaluate_job(
        JobFacts(title="Fraud Investigator", company="Acme", location="Ontario, California", description=desc),
        DecisionContext(target_locations=("Ottawa", "Canada"), target_keywords=("fraud",)),
    )
    assert ca_us_rep.decision is Decision.REJECT
    assert ca_us_rep.vetoes == ("international_non_canada",)

    # EvidenceIndex: date formats, title-only seniority, and token-boundary credential matching
    assert _parse_role_bound("April 2022") == datetime(2022, 4, 1, tzinfo=UTC)
    assert _parse_role_bound("2024/04") == datetime(2024, 4, 1, tzinfo=UTC)
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    add_fact(
        db,
        "employment",
        {"employer": "Bank", "title": "Fraud Analyst", "start": "2022", "end": "2024"},
        verified=True,
    )
    add_fact(
        db,
        "achievement",
        {"text": "Presented fraud metrics to the Director and VP of Risk", "employment": "employment:bank-2022"},
        verified=True,
    )
    add_fact(db, "certification", {"name": "CPA (Chartered Professional Accountant)"}, verified=True)
    idx = build_evidence_index(verified_profile(db), now=datetime(2026, 1, 1, tzinfo=UTC))
    assert 1.9 <= idx.total_verified_years <= 2.1
    assert idx.seniority_level == "junior"
    assert idx.has_verified_credential("CPA") is True
    assert idx.has_verified_credential("CP") is False

