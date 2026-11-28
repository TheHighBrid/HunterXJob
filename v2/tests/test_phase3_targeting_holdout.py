"""Phase 3 50-posting EN/FR holdout benchmark and pipeline wiring tests."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.db import Base
from app.decisioning import DecisionContext, JobFacts, compute_fit_score, evaluate_job
from app.evidence_index import build_evidence_index, compute_domain_years
from app.flags import ensure_flags
from app.models import Job, PipelineEvent, PipelineStage
from app.pipeline import score_pending_jobs
from app.profile import add_fact, verified_profile
from app.targeting import Priority, all_seed_queries, classify_role, parse_salary, seed_queries


@dataclass(frozen=True)
class HoldoutPosting:
    key: str
    lang: str
    title: str
    company: str
    location: str
    description: str
    remote: bool
    relevant: bool
    hard_gate: str | None = None


def _build_holdout_profile(db):
    """Build a realistic verified bilingual Canadian fraud/disputes/AML profile plus unverified decoys."""
    add_fact(
        db,
        "employment",
        {
            "employer": "Northwind Credit Union",
            "title": "Senior Fraud Analyst",
            "location": "Ottawa, ON",
            "start": "2022-04",
            "end": None,
        },
        verified=True,
    )
    add_fact(
        db,
        "achievement",
        {
            "text": (
                "Investigated card fraud alerts, managed payment risk controls in SQL, "
                "led AML case reviews, and handled English and French escalations."
            ),
            "employment": "employment:northwind-credit-union-2022-04",
            "skills": ["Fraud", "SQL", "AML"],
        },
        verified=True,
    )
    add_fact(
        db,
        "employment",
        {
            "employer": "Lakeshore Payments Inc.",
            "title": "Disputes Analyst",
            "location": "Toronto, ON",
            "start": "2019-06",
            "end": "2022-03",
        },
        verified=True,
    )
    add_fact(
        db,
        "achievement",
        {
            "text": (
                "Resolved 1,800 chargeback disputes, documented KYC remediation procedures, "
                "and supported collections and credit risk operations."
            ),
            "employment": "employment:lakeshore-payments-inc-2019-06",
            "skills": ["Chargebacks", "KYC", "Collections"],
        },
        verified=True,
    )
    # Unverified claims must NEVER appear in EvidenceIndex or FitScore evidence notes.
    add_fact(
        db,
        "employment",
        {"employer": "FakeCo Unverified", "title": "Chief Financial Officer", "start": "2012-01", "end": "2019-01"},
        verified=False,
    )
    add_fact(db, "certification", {"name": "CPA"}, verified=False)

    for skill in ("Fraud", "Chargebacks", "Disputes", "AML", "KYC", "SQL", "Collections", "Credit", "Risk", "Compliance"):
        add_fact(db, "skill", {"name": skill}, verified=True)
    add_fact(db, "language", {"name": "English", "proficiency": "Native"}, verified=True)
    add_fact(db, "language", {"name": "French", "proficiency": "Professional working"}, verified=True)
    add_fact(db, "certification", {"name": "Fraud Prevention Fundamentals"}, verified=True)
    return verified_profile(db)


HOLDOUT_POSTINGS: tuple[HoldoutPosting, ...] = (
    # --- 14 Priority A (10 EN, 4 FR) ---
    HoldoutPosting(
        "en-a-01", "en", "Bilingual Fraud Analyst", "Maple Bank", "Ottawa, Ontario, Canada",
        "Investigate card fraud alerts, manage chargeback disputes, follow AML and compliance controls, "
        "and communicate with customers in English and French. Compensation: CAD 72,000 - 88,000.",
        False, True,
    ),
    HoldoutPosting(
        "en-a-02", "en", "Senior Fraud Operations Lead", "Ottawa Payments", "Ottawa, ON",
        "Lead fraud operations, payment risk monitoring, SQL rule tuning, and chargeback escalations "
        "for Canadian banking products. Salary: CAD 85,000 - 102,000.",
        False, True,
    ),
    HoldoutPosting(
        "en-a-03", "en", "Card Fraud Investigations Specialist", "TrueNorth Bank", "Remote - Canada Wide",
        "Conduct complex card fraud investigations, document dispute resolution evidence, and coordinate "
        "with AML teams across Canada. Salary: CAD 68,000 - 80,000.",
        True, True,
    ),
    HoldoutPosting(
        "en-a-04", "en", "Chargebacks & Disputes Analyst", "Outaouais Fintech", "Gatineau, QC",
        "Manage credit card chargebacks, dispute resolution, fraud prevention alerts, and bilingual "
        "customer escalations in English and French. Compensation: CAD 65,000 - 78,000.",
        False, True,
    ),
    HoldoutPosting(
        "en-a-05", "en", "Product Fraud Analyst", "Capital Fintech", "Ottawa, ON",
        "Investigate card fraud, payment fraud operations, chargeback trends, and SQL transaction alerts "
        "for retail banking customers. Salary: CAD 75,000 - 92,000.",
        False, True,
    ),
    HoldoutPosting(
        "en-a-06", "en", "Payments Risk & Fraud Prevention Specialist", "Rideau Financial", "Remote, Canada",
        "Monitor transaction risk, investigate payment fraud, reduce false positives in SQL, and enforce "
        "KYC and AML compliance across Canada. Compensation: CAD 70,000 - 86,000.",
        True, True,
    ),
    HoldoutPosting(
        "en-a-07", "en", "Fraud Detection Analyst", "St. Lawrence Bank", "Ottawa, ON",
        "Analyze fraud alerts, investigate cardholder disputes, document AML findings, and collaborate "
        "with bilingual banking operations teams in Ottawa.",
        False, True,
    ),
    HoldoutPosting(
        "en-a-08", "en", "Trust & Safety Fraud Investigator", "Northern Commerce", "Remote across Canada",
        "Investigate payment fraud, account takeover, chargebacks, and financial crime trends for "
        "Canadian merchants. Salary: $74k - $90k CAD.",
        True, True,
    ),
    HoldoutPosting(
        "en-a-09", "en", "Disputes Operations Lead", "Byward Financial", "Ottawa, ON",
        "Lead a team resolving card chargeback disputes, fraud escalations, and banking compliance reviews "
        "in English and French. Compensation: CAD 82,000 - 95,000.",
        False, True,
    ),
    HoldoutPosting(
        "en-a-10", "en", "Financial Crime & Fraud Operations Associate", "Kanata Pay", "Kanata, ON",
        "Support fraud investigations, transaction monitoring alerts, chargebacks, and KYC remediation "
        "within Canadian payment operations. Compensation: CAD 64,000 - 74,000.",
        False, True,
    ),
    HoldoutPosting(
        "fr-a-11", "fr", "Analyste en fraude bancaire", "Banque Outaouais", "Gatineau, QC",
        "Analyser les alertes de fraude aux cartes, gérer les dossiers de rétrofacturation et de conformité "
        "LBA/KYC et servir la clientèle en français et anglais. Salaire : 68 000 $ - 82 000 $ CAD.",
        False, True,
    ),
    HoldoutPosting(
        "fr-a-12", "fr", "Enquêteur en fraude et criminalité financière", "Caisse Capitale", "Ottawa, ON",
        "Mener des enquêtes sur la fraude financière, rédiger les rapports d'alerte, analyser les risques "
        "de paiement en SQL et soutenir les opérations bancaires. Salaire : 74 000 $ - 90 000 $ CAD.",
        False, True,
    ),
    HoldoutPosting(
        "fr-a-13", "fr", "Spécialiste rétrofacturation et contestation de transactions", "Paiements Boréal",
        "Télétravail au Canada",
        "Traiter les contestations de transactions et rétrofacturations, enquêter sur la fraude aux cartes "
        "et documenter les preuves pour les opérations bilingues. Rémunération : 65 000 $ - 78 000 $ CAD.",
        True, True,
    ),
    HoldoutPosting(
        "fr-a-14", "fr", "Analyste fraude produit - Opérations de paiement", "FinTech Ottawa", "Ottawa, ON",
        "Surveiller la fraude produit et les risques de paiement, réduire les faux positifs et gérer les "
        "litiges et rétrofacturations en français et en anglais. Salaire : 76 000 $ - 92 000 $ CAD.",
        False, True,
    ),

    # --- 6 Priority B (4 EN, 2 FR) ---
    HoldoutPosting(
        "en-b-15", "en", "Collections Supervisor, Retail Banking", "Heritage Credit", "Ottawa, ON",
        "Supervise retail banking collections, credit operations escalations, and bilingual customer "
        "repayment negotiations while maintaining compliance controls. Compensation: CAD 70,000 - 84,000.",
        False, True,
    ),
    HoldoutPosting(
        "en-b-16", "en", "Credit Operations & Lending Analyst", "Laurentian Lending", "Remote, Canada",
        "Support credit operations, loan underwriting verification, KYC checks, and collections risk "
        "reporting in SQL for Canadian borrowers. Salary: CAD 66,000 - 78,000.",
        True, True,
    ),
    HoldoutPosting(
        "en-b-17", "en", "Financial Investigations & Risk Operations Specialist", "Capital Risk Corp", "Ottawa, ON",
        "Execute financial investigations, operational risk reviews, payment dispute escalations, and "
        "compliance reporting in English and French. Compensation: CAD 72,000 - 86,000.",
        False, True,
    ),
    HoldoutPosting(
        "en-b-18", "en", "Operational Risk Analyst - Payments", "Beacon Clearing", "Remote - Canada Wide",
        "Assess operational risk across payment rails, monitor chargeback ratios, and document KYC and "
        "regulatory controls. Salary: CAD 68,000 - 80,000.",
        True, True,
    ),
    HoldoutPosting(
        "fr-b-19", "fr", "Superviseur recouvrement et opérations de crédit", "Crédit National", "Gatineau, QC",
        "Superviser l'équipe de recouvrement, gérer les dossiers de crédit et de risque opérationnel "
        "et assurer le service bilingue en français et anglais. Salaire : 70 000 $ - 85 000 $ CAD.",
        False, True,
    ),
    HoldoutPosting(
        "fr-b-20", "fr", "Analyste opérations de risque et enquêtes financières", "Services Financiers RCN", "Ottawa, ON",
        "Réaliser des enquêtes financières, suivre les risques opérationnels bancaires et collaborer avec "
        "les équipes de conformité et de fraude. Rémunération : 68 000 $ - 82 000 $ CAD.",
        False, True,
    ),

    # --- 2 Priority C (evidenced AML/KYC, 1 EN, 1 FR) ---
    HoldoutPosting(
        "en-c-21", "en", "AML / KYC Compliance Analyst", "Rideau Trust", "Ottawa, ON",
        "Conduct AML transaction monitoring, KYC remediation, sanctions screening, and FINTRAC regulatory "
        "reporting for Canadian banking clients. Salary: CAD 68,000 - 80,000.",
        False, True,
    ),
    HoldoutPosting(
        "fr-c-22", "fr", "Analyste conformité LBA / KYC", "Fiducie Québec-Ontario", "Gatineau, QC",
        "Effectuer la surveillance LBA/LCB, la vérification KYC des clients et la conformité réglementaire "
        "dans un environnement bancaire bilingue. Salaire : 66 000 $ - 79 000 $ CAD.",
        False, True,
    ),

    # --- 6 Excluded Titles (4 EN, 2 FR) ---
    HoldoutPosting(
        "ex-pm-23", "en", "Product Manager, Payments Platform", "Maple Fintech", "Ottawa, ON",
        "Own the product roadmap and product strategy for fraud and payments APIs. Salary: CAD 110,000 - 130,000.",
        False, False, "excluded_title",
    ),
    HoldoutPosting(
        "ex-pm-24", "en", "Roadmap Owner, Core Banking", "NorthPay", "Remote, Canada",
        "Define product strategy and quarterly roadmap for fraud detection tools. Salary: CAD 105,000 - 125,000.",
        True, False, "excluded_title",
    ),
    HoldoutPosting(
        "ex-pm-25", "en", "Technical Product Lead, Fraud Engine", "Aurora Pay", "Ottawa, ON",
        "Lead technical product management and roadmap delivery for risk teams. Salary: CAD 115,000 - 135,000.",
        False, False, "excluded_title",
    ),
    HoldoutPosting(
        "ex-eng-26", "en", "Staff Software Engineer - Fraud Platform", "FinTech Labs", "Ottawa, ON",
        "Build distributed Python/Go microservices for fraud detection pipelines. Salary: CAD 140,000 - 165,000.",
        False, False, "excluded_title",
    ),
    HoldoutPosting(
        "ex-fr-27", "fr", "Chef de produit - Services financiers", "Banque Horizon", "Gatineau, QC",
        "Définir la stratégie produit et la feuille de route des cartes et paiements. Salaire : 110 000 $ CAD.",
        False, False, "excluded_title",
    ),
    HoldoutPosting(
        "ex-fr-28", "fr", "Développeur logiciel full-stack", "Logiciels RCN", "Ottawa, ON",
        "Développer des applications web pour les équipes de gestion des risques. Salaire : 95 000 $ CAD.",
        False, False, "excluded_title",
    ),

    # --- 5 Unverified Mandatory Credential Vetoes (4 EN, 1 FR) ---
    HoldoutPosting(
        "cred-cpa-29", "en", "Manager, Fraud & Internal Controls", "Wealth Bank", "Ottawa, ON",
        "Manage fraud controls and financial audits across banking teams. CPA designation required. "
        "Compensation: CAD 90,000 - 110,000.",
        False, False, "unverified_mandatory_credential",
    ),
    HoldoutPosting(
        "cred-cfa-30", "en", "Credit Risk Lead", "Institutional Capital", "Ottawa, ON",
        "Oversee credit underwriting and portfolio risk modeling. CFA charter required. "
        "Compensation: CAD 95,000 - 115,000.",
        False, False, "unverified_mandatory_credential",
    ),
    HoldoutPosting(
        "cred-peng-31", "en", "Payment Infrastructure Lead", "SecurePay", "Ottawa, ON",
        "Lead security and fraud architecture reviews. P.Eng license required. CAD 100,000 - 120,000.",
        False, False, "unverified_mandatory_credential",
    ),
    HoldoutPosting(
        "cred-bar-32", "en", "AML Regulatory Enforcement Specialist", "Federal Trust", "Ottawa, ON",
        "Advise on FINTRAC enforcement and disputes. Member of the Bar required. CAD 95,000 - 115,000.",
        False, False, "unverified_mandatory_credential",
    ),
    HoldoutPosting(
        "cred-fr-33", "fr", "Enquêteur fraude et sécurité nationale", "Agence Fédérale", "Ottawa, ON",
        "Mener des enquêtes financières sensibles et analyses de risque. Cote de sécurité Très secret exigée. "
        "Salaire : 85 000 $ - 98 000 $ CAD.",
        False, False, "unverified_mandatory_credential",
    ),

    # --- 5 Below Compensation Floor Vetoes (3 EN, 2 FR) ---
    HoldoutPosting(
        "pay-en-34", "en", "Fraud Analyst", "Discount Financial", "Ottawa, ON",
        "Review card fraud alerts and chargeback disputes in banking operations. Compensation: CAD 45,000 - 52,000.",
        False, False, "compensation_below_floor",
    ),
    HoldoutPosting(
        "pay-en-35", "en", "Disputes Support Specialist", "CardCare", "Ottawa, ON",
        "Handle cardholder disputes and fraud escalations in English and French. Salary: $22/hr.",
        False, False, "compensation_below_floor",
    ),
    HoldoutPosting(
        "pay-en-36", "en", "Collections Specialist", "QuickLoan", "Remote, Canada",
        "Manage loan collections and payment arrangements across Canada. Salary: CAD 54k.",
        True, False, "compensation_below_floor",
    ),
    HoldoutPosting(
        "pay-fr-37", "fr", "Analyste en fraude junior", "Crédit Express", "Gatineau, QC",
        "Surveiller les alertes de fraude aux cartes et soutenir les contestations. Salaire : 48 000 $ CAD.",
        False, False, "compensation_below_floor",
    ),
    HoldoutPosting(
        "pay-fr-38", "fr", "Agent de recouvrement", "Recouvrement Plus", "Ottawa, ON",
        "Gérer les comptes en recouvrement et les ententes de paiement. Rémunération : 24 $/heure.",
        False, False, "compensation_below_floor",
    ),

    # --- 5 Foreign / US Locations (4 EN, 1 FR) ---
    HoldoutPosting(
        "geo-us-39", "en", "Fraud Operations Analyst", "Gotham Payments", "New York, NY, USA",
        "Investigate card fraud and chargeback disputes for US banking clients. Salary: USD 85,000 - 105,000.",
        False, False, "international_non_canada",
    ),
    HoldoutPosting(
        "geo-us-40", "en", "Card Fraud Investigator", "Pacific Card", "US Remote",
        "Investigate card fraud alerts and payment disputes across US states. Salary: USD 80,000.",
        True, False, "excluded_location",
    ),
    HoldoutPosting(
        "geo-uk-41", "en", "Payments Risk Lead", "Thames FinTech", "London, United Kingdom",
        "Lead payments fraud prevention and AML compliance for UK retail accounts.",
        False, False, "international_non_canada",
    ),
    HoldoutPosting(
        "geo-us-42", "en", "Dispute Resolution Specialist", "LoneStar Bank", "Austin, TX",
        "Manage card chargebacks and dispute escalations for US cardholders.",
        True, False, "international_non_canada",
    ),
    HoldoutPosting(
        "geo-fr-43", "fr", "Analyste fraude paiements", "Banque Seine", "Paris, France",
        "Analyser la fraude aux cartes et les rétrofacturations pour la clientèle européenne.",
        False, False, "international_non_canada",
    ),

    # --- 4 Non-Remote Outside Ottawa-Gatineau (3 EN, 1 FR) ---
    HoldoutPosting(
        "loc-tor-44", "en", "Fraud Specialist", "Bay Street Bank", "Toronto, ON",
        "Hybrid 3 days/week in our downtown Toronto office handling card fraud investigations and AML.",
        False, False, "non_remote_outside_ottawa",
    ),
    HoldoutPosting(
        "loc-van-45", "en", "Chargeback Analyst", "Pacific Credit", "Vancouver, BC",
        "On-site in Vancouver managing payment disputes, fraud alerts, and banking compliance.",
        False, False, "non_remote_outside_ottawa",
    ),
    HoldoutPosting(
        "loc-cal-46", "en", "Credit Operations Analyst", "Prairie Lending", "Calgary, AB",
        "In-office credit operations and loan underwriting role in Calgary. Salary: CAD 70,000.",
        False, False, "non_remote_outside_ottawa",
    ),
    HoldoutPosting(
        "loc-mtl-47", "fr", "Analyste en fraude", "Banque Saint-Laurent", "Montréal, QC",
        "Poste en présentiel à Montréal pour l'analyse de fraude aux cartes et la conformité LBA.",
        False, False, "non_remote_outside_ottawa",
    ),

    # --- 3 No-Role-Match / Boilerplate (2 EN, 1 FR) ---
    HoldoutPosting(
        "misc-48", "en", "Office Coordinator", "Fraud Protection Corp", "Ottawa, ON",
        "Manage office supplies, reception, and visitor badges for our Ottawa branch.",
        False, False, "no_role_match",
    ),
    HoldoutPosting(
        "misc-49", "en", "Marketing Coordinator", "Payments Growth Inc", "Ottawa, ON",
        "Coordinate social media campaigns, event booths, and newsletter design.",
        False, False, "no_role_match",
    ),
    HoldoutPosting(
        "misc-50", "fr", "Coordinateur administratif", "Services Bancaires RCN", "Gatineau, QC",
        "Gérer les fournitures de bureau, le courrier et les réservations de salles de réunion.",
        False, False, "no_role_match",
    ),
)


def _memory_db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    ensure_flags(session)
    return session


def test_phase3_50_posting_en_fr_holdout_benchmark():
    assert len(HOLDOUT_POSTINGS) == 50
    en_count = sum(1 for p in HOLDOUT_POSTINGS if p.lang == "en")
    fr_count = sum(1 for p in HOLDOUT_POSTINGS if p.lang == "fr")
    assert en_count >= 30 and fr_count >= 12

    db = _memory_db()
    profile = _build_holdout_profile(db)
    evidence = build_evidence_index(profile, now=datetime(2026, 11, 28, tzinfo=UTC))

    # Zero unsupported claims in EvidenceIndex
    assert all(r.employer != "FakeCo Unverified" for r in evidence.roles)
    assert not evidence.has_verified_credential("CPA")
    assert "FakeCo Unverified" not in evidence.to_redacted_snippet()
    assert compute_domain_years(evidence, "fraud", now=datetime(2026, 11, 28, tzinfo=UTC)) >= 4.0

    # EN & FR seed queries exist
    assert len(seed_queries("en")) >= 10
    assert len(seed_queries("fr")) >= 8
    assert len(all_seed_queries()) == len(seed_queries("en")) + len(seed_queries("fr"))

    ctx = DecisionContext(
        target_locations=("Ottawa", "Gatineau", "National Capital Region", "Remote Canada", "Canada"),
        target_keywords=("fraud", "disputes", "AML", "KYC", "compliance", "collections", "credit", "bilingual"),
        excluded_locations=("United States", "US Remote"),
        excluded_titles=("software engineer", "product manager"),
    )

    scored = []
    for posting in HOLDOUT_POSTINGS:
        facts = JobFacts(
            title=posting.title,
            company=posting.company,
            location=posting.location,
            description=posting.description,
            remote=posting.remote,
        )
        report = evaluate_job(facts, ctx)
        targeting = classify_role(
            title=posting.title,
            description=posting.description,
            company=posting.company,
            location=posting.location,
            remote=posting.remote,
        )
        fit = compute_fit_score(facts, ctx, report, targeting, evidence)
        scored.append((posting, targeting, fit))

        # Zero unsupported claims in any FitScore evidence note
        assert "FakeCo Unverified" not in fit.evidence_note
        assert "Chief Financial Officer" not in fit.evidence_note

        # Hard-gate postings must NEVER be application-ready
        if posting.hard_gate is not None:
            assert fit.ready is False, f"{posting.key} unexpectedly marked ready: {fit}"
            assert fit.vetoes or targeting.priority in {Priority.EXCLUDED, Priority.REVIEW_ONLY}, (
                f"{posting.key} missed hard gate {posting.hard_gate}: targeting={targeting}, fit={fit}"
            )
            if posting.hard_gate == "compensation_below_floor":
                assert "compensation_below_floor" in fit.vetoes
            if posting.hard_gate == "unverified_mandatory_credential":
                assert "unverified_mandatory_credential" in fit.vetoes

    # Rank by total fit score descending, ready items prioritized
    ranked = sorted(scored, key=lambda item: (item[2].ready, item[2].total), reverse=True)
    top20 = ranked[:20]

    relevant_in_top20 = sum(1 for posting, _, _ in top20 if posting.relevant)
    assert relevant_in_top20 / 20.0 >= 0.90, f"Expected >=90% relevant in top 20, got {relevant_in_top20}/20"
    assert relevant_in_top20 == 20

    # Zero hard-gate violations in top 20 and in all ready roles
    assert all(posting.hard_gate is None for posting, _, _ in top20)
    ready_roles = [item for item in scored if item[2].ready]
    assert len(ready_roles) >= 14
    assert all(posting.relevant and posting.hard_gate is None for posting, _, _ in ready_roles)
    # Both EN and FR Priority A roles must achieve ready (80+)
    ready_keys = {posting.key for posting, _, _ in ready_roles}
    assert {"en-a-01", "en-a-05", "fr-a-11", "fr-a-13", "fr-a-14"}.issubset(ready_keys)


def test_parse_salary_handles_en_fr_k_and_hourly():
    assert parse_salary("CAD 65,000 - 85,000") == (65000, 85000, "CAD")
    assert parse_salary("Salary: $74k - $90k CAD") == (74000, 90000, "CAD")
    assert parse_salary("Salaire : 68 000 $ - 82 000 $ CAD") == (68000, 82000, "CAD")
    assert parse_salary("Salaire : 48 000 $ CAD") == (48000, 48000, "CAD")
    assert parse_salary("Salary: $22/hr") == (45760, 45760, "CAD")
    assert parse_salary("Rémunération : 24 $/heure") == (49920, 49920, "CAD")
    assert parse_salary("Handled 120 cardholders over 5 years") == (None, None, None)


def test_pipeline_score_pending_jobs_wires_phase3_targeting_and_fit_score():
    db = _memory_db()
    _build_holdout_profile(db)
    settings = Settings(
        _env_file=None,
        target_locations="Ottawa,Gatineau,National Capital Region,Remote Canada,Canada",
        target_keywords="fraud,disputes,AML,KYC,compliance,collections,credit,bilingual",
        excluded_locations="United States,US Remote",
        excluded_titles="software engineer,product manager",
        min_match_score=60,
    )

    jobs = [
        Job(
            source="greenhouse",
            external_id="p3-good-en",
            title="Bilingual Fraud Analyst",
            company="Maple Bank",
            location="Ottawa, Ontario, Canada",
            remote=False,
            url="https://boards.greenhouse.io/maple/jobs/1",
            description=(
                "Investigate card fraud alerts, manage chargeback disputes, follow AML controls, "
                "and serve customers in English and French across Ottawa banking operations. "
                "Compensation: CAD 74,000 - 88,000."
            ),
            stage=PipelineStage.discovered.value,
        ),
        Job(
            source="greenhouse",
            external_id="p3-low-pay",
            title="Fraud Analyst",
            company="Discount Bank",
            location="Ottawa, Ontario, Canada",
            remote=False,
            url="https://boards.greenhouse.io/discount/jobs/2",
            description=(
                "Investigate card fraud alerts, manage chargeback disputes, and follow AML compliance "
                "in Ottawa banking operations. Compensation: CAD 45,000 - 52,000."
            ),
            stage=PipelineStage.discovered.value,
        ),
        Job(
            source="greenhouse",
            external_id="p3-unverified-cpa",
            title="Manager, Fraud & Internal Controls",
            company="Audit Bank",
            location="Ottawa, Ontario, Canada",
            remote=False,
            url="https://boards.greenhouse.io/audit/jobs/3",
            description=(
                "Manage fraud controls and financial compliance audits. CPA designation required. "
                "Compensation: CAD 95,000 - 110,000."
            ),
            stage=PipelineStage.discovered.value,
        ),
    ]
    db.add_all(jobs)
    db.commit()

    processed = score_pending_jobs(db, settings, resume_facts="Fraud and disputes analyst", use_ai=False)
    assert processed == 3

    for j in jobs:
        db.refresh(j)

    assert jobs[0].stage == PipelineStage.shortlisted.value
    assert jobs[1].stage == PipelineStage.rejected.value
    assert jobs[2].stage == PipelineStage.rejected.value

    events = {
        ev.job_id: json.loads(ev.payload_json)
        for ev in db.execute(select(PipelineEvent).where(PipelineEvent.payload_json.is_not(None))).scalars()
    }
    good_payload = events[jobs[0].id]
    assert "fit_score" in good_payload
    assert good_payload["fit_score"]["ready"] is True
    assert good_payload["fit_score"]["total"] >= 80.0
    assert good_payload["targeting"]["priority"] == "A"
    assert "FakeCo Unverified" not in good_payload["fit_score"]["evidence_note"]
