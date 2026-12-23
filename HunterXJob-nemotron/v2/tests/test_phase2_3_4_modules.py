"""Unit tests for Phase 2-4 modules and Phase 1 integration fixes."""

from __future__ import annotations

import json
import subprocess  # nosec B404
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.adapter_capability import (
    TENANT_CAPABILITIES,
    SubmitMode,
    TenantCapability,
    get_capability,
    is_submit_allowed,
    list_capabilities,
)
from app.answer_vault import FieldRequest, ResolutionStatus
from app.config import Settings
from app.credential_store import CredentialStore
from app.db import Base
from app.decisioning import DecisionContext, JobFacts, compute_fit_score, evaluate_job
from app.evidence_index import build_evidence_index, compute_domain_years
from app.flags import FlagChangeRefused, check_api_flag_change, ensure_flags, set_flag
from app.models import ActionQueue, Application, ApplicationAttempt, Job, PipelineStage
from app.pipeline import execute_apply
from app.profile import VerifiedProfile
from app.scheduler import (
    advance_cursor,
    can_run_unattended,
    circuit_state,
    complete_action,
    enqueue_action,
    get_cursor,
    is_circuit_open,
    record_failure,
    record_success,
)
from app.targeting import Priority, classify_role, parse_salary, seed_queries
from app.vault_store import load_vault, upsert_answer


def _db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    ensure_flags(session)
    return session


# ------------------------------------------------------------------ flags & scheduler


def test_submit_kill_switch_api_policy():
    # Engaging global_submit_kill_switch via API is allowed (fail-closed)
    check_api_flag_change("global_submit_kill_switch", True, confirm=False)
    # Disengaging requires confirm=True
    with pytest.raises(FlagChangeRefused) as exc:
        check_api_flag_change("global_submit_kill_switch", False, confirm=False)
    assert exc.value.status_code == 428
    check_api_flag_change("global_submit_kill_switch", False, confirm=True)


def test_can_run_unattended_handles_none_job_and_submit_kill_switch():
    db = _db()
    settings = Settings(_env_file=None, automation_enabled=True, quiet_hours_start="00:00", quiet_hours_end="00:00")
    set_flag(db, "unattended_mode", True, "test")

    decision = can_run_unattended(db, settings)
    assert decision.allowed is True

    set_flag(db, "global_submit_kill_switch", True, "test")
    decision_frozen = can_run_unattended(db, settings)
    assert decision_frozen.allowed is False
    assert "submit kill switch" in decision_frozen.reason


def test_circuit_breaker_cursor_and_action_queue():
    db = _db()
    for _ in range(5):
        record_failure(db, "ashby", "timeout", "submit", schema_fingerprint="abc")
    assert circuit_state(db, "ashby") == "open"
    assert is_circuit_open(db, "ashby") is True

    record_success(db, "ashby")
    assert circuit_state(db, "ashby") == "open"

    assert get_cursor(db, "ashby:cohere") is None
    c1 = advance_cursor(db, "ashby:cohere", cursor_token="tok-1", success=True)  # noqa: S106  # nosec B106
    assert c1.cursor_token == "tok-1" and c1.consecutive_failures == 0  # noqa: S105  # nosec B105
    c2 = advance_cursor(db, "ashby:cohere", success=False)
    assert c2.consecutive_failures == 1

    enqueue_action(
        db,
        action_key="ashby:mfa:1",
        action_type="mfa",
        portal="ashby",
        metadata='{"challenge":"otp"}',
    )
    # Idempotent enqueue does not duplicate
    enqueue_action(db, action_key="ashby:mfa:1", action_type="mfa", portal="ashby")
    row = db.execute(select(ActionQueue).where(ActionQueue.action_key == "ashby:mfa:1")).scalar_one()
    assert row.metadata_json == '{"challenge":"otp"}'
    assert row.status == "pending"

    complete_action(db, "ashby:mfa:1")
    db.refresh(row)
    assert row.status == "completed" and row.resolved_at is not None


# ------------------------------------------------------------------ pipeline dry-run retry


def test_dry_run_execute_apply_is_rerunnable_after_review():
    db = _db()
    settings = Settings(_env_file=None, automation_enabled=True)
    job = Job(
        source="greenhouse",
        external_id="gh-retry-1",
        title="Fraud Analyst",
        company="Acme",
        location="Ottawa, ON",
        url="https://boards.greenhouse.io/acme/jobs/1",
        stage=PipelineStage.ready_to_apply.value,
        liveness="live",
    )
    db.add(job)
    db.commit()
    app = Application(job_id=job.id, stage=PipelineStage.ready_to_apply.value, mode="dry_run")
    db.add(app)
    db.commit()

    html = '<form><label>Work Authorization<select name="work_authorization" required><option>Yes</option><option>No</option></select></label></form>'
    res1 = execute_apply(db, settings, app.id, html=html)
    assert res1["status"] == "needs_review"
    assert db.execute(select(ApplicationAttempt)).scalars().all() == []

    # Re-running execute_apply after answering the review question succeeds without duplicate claim error
    upsert_answer(db, key="work_authorization", value="Yes", source="user", sensitive=True)
    job.stage = PipelineStage.ready_to_apply.value
    app.stage = PipelineStage.ready_to_apply.value
    db.commit()

    res2 = execute_apply(db, settings, app.id, html=html)
    assert res2["status"] == "dry_run_complete"
    assert res2["submitted"] is False


# ------------------------------------------------------------------ vault store & disposition


def test_vault_store_parses_iso_dates_and_fact_ids_and_normal_disposition():
    db = _db()
    future = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    verified = datetime.now(UTC).isoformat()

    row = upsert_answer(
        db,
        key="availability_date",
        value="Two weeks",
        source="user",
        version=2,
        verification_date=verified,
        expires_at=future,
        sensitivity_level="low",
        source_fact_ids="fact_1, fact_2",
        en_label="Availability",
        fr_label="Disponibilité",
        value_type="text",
    )
    assert json.loads(row.source_fact_ids) == ["fact_1", "fact_2"]
    assert row.expires_at is not None

    vault = load_vault(db, profile=False)
    resolved = vault.resolve(FieldRequest(key="availability_date"))
    assert resolved.status == ResolutionStatus.RESOLVED
    assert resolved.source_fact_ids == ["fact_1", "fact_2"]
    assert resolved.disposition is None


# ------------------------------------------------------------------ evidence index, targeting, fit score


def _verified_profile(db) -> VerifiedProfile:
    from app.profile import add_fact, verified_profile

    add_fact(
        db,
        "employment",
        {
            "employer": "Maple Bank",
            "title": "Senior Fraud Analyst",
            "start": "2020-01",
            "end": "2023-01",
        },
        verified=True,
    )
    add_fact(
        db,
        "achievement",
        {"text": "Led card fraud and chargeback investigations", "employment": "employment:maple-bank-2020-01"},
        verified=True,
    )
    add_fact(
        db,
        "employment",
        {
            "employer": "North Fintech",
            "title": "Fraud Operations Lead",
            "start": "2022-01",
            "end": None,
        },
        verified=True,
    )
    add_fact(
        db,
        "achievement",
        {"text": "Managed dispute resolution and AML alerts", "employment": "employment:north-fintech-2022-01"},
        verified=True,
    )
    add_fact(
        db,
        "employment",
        {"employer": "FakeCo", "title": "Director", "start": "2010-01", "end": "2020-01"},
        verified=False,
    )
    add_fact(db, "skill", {"name": "Fraud"}, verified=True)
    add_fact(db, "skill", {"name": "Chargebacks"}, verified=True)
    add_fact(db, "skill", {"name": "AML"}, verified=True)
    add_fact(db, "skill", {"name": "SQL"}, verified=True)
    add_fact(db, "language", {"name": "French", "proficiency": "Native"}, verified=True)
    add_fact(db, "certification", {"name": "Google AI Fundamentals"}, verified=True)
    return verified_profile(db)


def test_evidence_index_merges_overlaps_and_includes_current_role():
    db = _db()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    profile = _verified_profile(db)
    idx = build_evidence_index(profile, now=now)
    # 2020-01 to 2026-01 merged = ~6.0 years (not 3 + 4 = 7 years)
    assert 5.9 <= idx.total_verified_years <= 6.1
    assert 5.9 <= compute_domain_years(idx, "fraud", now=now) <= 6.1
    assert all(r.employer != "FakeCo" for r in idx.roles)
    assert idx.profile_sha256 == profile.sha256
    assert idx.has_verified_credential("Google AI Fundamentals") is True
    assert idx.language_proficiency("french") == "Native"
    assert "FakeCo" not in idx.to_redacted_snippet()


def test_targeting_and_fit_score():
    assert "fraud analyst" in seed_queries("en")
    assert "analyste en fraude" in seed_queries("fr")
    assert parse_salary("CAD 65,000 - 85,000") == (65000, 85000, "CAD")

    pm = classify_role("Product Manager", "Own the product roadmap", location="Ottawa, ON")
    assert pm.priority is Priority.EXCLUDED

    prod_fraud = classify_role("Product Fraud Analyst", "Investigate card fraud and chargebacks", location="Ottawa, ON")
    assert prod_fraud.priority is Priority.A
    assert "ottawa_ncr_priority" in prod_fraud.flags

    remote_unknown = classify_role("Fraud Analyst", "Payments risk", location="Germany", remote=True)
    assert remote_unknown.priority is Priority.A
    assert "remote_anywhere_eligible" in remote_unknown.flags
    assert "remote_international" in remote_unknown.flags

    onsite_foreign = classify_role("Fraud Analyst", "Payments risk", location="Germany", remote=False)
    assert onsite_foreign.priority is Priority.REVIEW_ONLY
    assert "international_non_canada" in onsite_foreign.vetoes

    # City-only questions must resolve to just the city name (never "Ottawa, Ontario, Canada")
    from types import SimpleNamespace

    from app.knowledge_book import KnowledgeBook
    kb_db = _db()
    kb = KnowledgeBook(_verified_profile(kb_db), custom_answers={"location": "Ottawa, Ontario, Canada", "city": "Ottawa, Ontario, Canada"})
    for city_q in ("Which city?", "What city do you live in?", "Which city are you located in?", "City"):
        c = SimpleNamespace(key="q_city", label=city_q, control_type="text", required=True, options=[], vault_keys=[])
        assert kb.resolve_answers([c])["q_city"] == "Ottawa"

    remote_ca = classify_role("Fraud Analyst", "Payments risk", location="Toronto, ON", remote=True)
    assert "remote_eligibility_unknown" in remote_ca.flags

    db = _db()
    now = datetime(2026, 1, 1, tzinfo=UTC)
    idx = build_evidence_index(_verified_profile(db), now=now)
    job = JobFacts(
        title="Senior Fraud Operations Lead",
        company="Acme",
        location="Ottawa, ON",
        description=(
            "Lead card fraud investigations, manage chargebacks, AML alerts, and dispute resolution "
            "with SQL across banking and fintech operations."
        ),
    )
    ctx = DecisionContext(target_locations=("Ottawa",), target_keywords=("fraud", "chargebacks"))
    report = evaluate_job(job, ctx)
    fit = compute_fit_score(job, ctx, report, prod_fraud, idx)
    assert fit.ready is True
    assert fit.total >= 80.0
    assert fit.vetoes == ()

    low_pay = classify_role("Fraud Analyst", "Fraud", location="Ottawa, ON", salary_max=45000)
    fit_low = compute_fit_score(job, ctx, report, low_pay, idx)
    assert fit_low.ready is False
    assert "compensation_below_floor" in fit_low.vetoes


# ------------------------------------------------------------------ capability & credential store


def test_adapter_capability_defaults_and_roundtrip():
    assert is_submit_allowed("ashby") is False
    assert is_submit_allowed("unknown_portal") is False
    cap = get_capability("greenhouse")
    assert cap is not None and cap.operating_mode is SubmitMode.DRY_RUN
    assert TenantCapability.from_dict(cap.to_dict()) == cap
    assert "gc_jobs" in list_capabilities() and len(TENANT_CAPABILITIES) >= 8


def test_adapter_capability_fail_closed_submit_and_mode_bounds():
    from app.adapter_capability import set_operating_mode

    assert get_capability("  GREENHOUSE ") is get_capability("greenhouse")
    assert get_capability("   ") is None

    # Even if operating_mode were forced to AUTOMATIC on an uncertified tenant, is_submit_allowed stays False
    cap = get_capability("td")
    assert cap is not None
    orig_mode = cap.operating_mode
    try:
        with pytest.raises(ValueError, match="not certified for automatic submission"):
            set_operating_mode("td", SubmitMode.AUTOMATIC)
        with pytest.raises(ValueError, match="does not support assisted submission"):
            set_operating_mode("td", SubmitMode.ASSISTED)
        with pytest.raises(ValueError, match="does not support draft_fill"):
            set_operating_mode("td", SubmitMode.DRY_RUN)
        with pytest.raises(KeyError, match="unknown tenant"):
            set_operating_mode("nonexistent_portal", SubmitMode.DRY_RUN)

        cap.operating_mode = SubmitMode.AUTOMATIC
        assert is_submit_allowed("td") is False
    finally:
        cap.operating_mode = orig_mode

    with pytest.raises(ValueError, match="tenant is required"):
        TenantCapability.from_dict({"tenant": "  "})
    with pytest.raises(ValueError, match="allowed_redirect_origins"):
        TenantCapability.from_dict({"tenant": "x", "allowed_redirect_origins": "https://evil.example"})


def test_credential_store_origin_and_expiry_guards(monkeypatch):
    store = CredentialStore()
    calls = []

    def fake_security(*args):
        calls.append(args)
        if args[0] == "find-generic-password":
            return subprocess.CompletedProcess(["security", *args], 0, stdout="s3cr3t\n", stderr="")
        return subprocess.CompletedProcess(["security", *args], 0, stdout="", stderr="")

    monkeypatch.setattr(store, "_security", fake_security)

    with pytest.raises(ValueError):
        store.store_password("", "user@example.com", "pw")
    with pytest.raises(ValueError):
        store.store_password("ashby", "user@example.com", "")

    ref = store.store_password(
        "ashby",
        "user@example.com",
        "s3cr3t",
        sign_in_origin="https://jobs.ashbyhq.com",
        expires_at=(datetime.now(UTC) + timedelta(hours=1)).isoformat(),
    )
    assert len(store.list_credentials()) == 1
    assert "s3cr3t" not in repr(ref)

    with pytest.raises(RuntimeError, match="sign-in origin"):
        store.retrieve_password("ashby", "user@example.com", sign_in_origin="https://evil.example")

    assert store.retrieve_password("ashby", "user@example.com", sign_in_origin="https://jobs.ashbyhq.com") == "s3cr3t"

    store.store_password(
        "lever",
        "user@example.com",
        "expired",
        expires_at=(datetime.now(UTC) - timedelta(seconds=5)).isoformat(),
    )
    with pytest.raises(RuntimeError, match="expired"):
        store.retrieve_password("lever", "user@example.com")

    assert store.delete_credential("ashby", "user@example.com") is True


def test_scheduler_quiet_hours_blacklist_unattended_and_digest_redaction():
    from app.scheduler import build_daily_digest, in_quiet_hours, is_company_blacklisted

    now = datetime(2026, 10, 1, 14, 0, tzinfo=UTC)
    assert in_quiet_hours(now, "", "") is False
    assert in_quiet_hours(now, "25:00", "07:00") is True
    assert in_quiet_hours(now, "not-a-time", "07:00") is True

    settings = Settings(
        _env_file=None,
        automation_enabled=True,
        quiet_hours_start="00:00",
        quiet_hours_end="00:00",
        blacklisted_companies="TD, 1Password , ",
        smtp_password="smtp-secret-value-999",  # noqa: S106  # nosec B106
        captcha_api_key="captcha-secret-value-888",
    )
    assert is_company_blacklisted(settings, "TD Bank") is True
    assert is_company_blacklisted(settings, "1Password Inc.") is True
    assert is_company_blacklisted(settings, "Maple Ltd") is False
    assert is_company_blacklisted(settings, "") is False

    db = _db()
    set_flag(db, "unattended_mode", True, "test")

    dup_job = Job(
        id="gh-dup",
        source="greenhouse",
        external_id="gh-dup",
        title="Analyst",
        company="Maple",
        url="https://boards.greenhouse.io/maple/jobs/1",
        stage=PipelineStage.ready_to_apply.value,
        duplicate_of_id="other-primary",
    )
    closed_job = Job(
        id="gh-closed",
        source="greenhouse",
        external_id="gh-closed",
        title="Analyst",
        company="Maple",
        url="https://boards.greenhouse.io/maple/jobs/2",
        stage=PipelineStage.closed.value,
    )
    assert can_run_unattended(db, settings, dup_job).allowed is False
    assert can_run_unattended(db, settings, closed_job).allowed is False

    record_failure(
        db,
        "ashby",
        "http_500",
        "submit",
        normalized_error="failed with smtp-secret-value-999 and captcha-secret-value-888",
    )
    digest = build_daily_digest(db, settings, now=now)
    serialized = json.dumps(digest)
    assert "smtp-secret-value-999" not in serialized
    assert "captcha-secret-value-888" not in serialized
