"""Comprehensive test suite for the Autonomous Improvement Kernel."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from improvement_kernel import (
    AgentHarness,
    CandidateSynthesizer,
    ContinuousImprovementLoop,
    DefectClusterer,
    EvaluationEngine,
    FailureCategory,
    ImprovementRuntime,
    PromotionDecision,
    PromotionGate,
    SandboxRunner,
    TraceRedactor,
    default_harness,
    get_current_champion,
    init_kernel_db,
)
from improvement_kernel.storage.models import (
    DefectCluster,
    DefectStatus,
    KernelRun,
    VersionStatus,
)


@pytest.fixture
def in_memory_db():
    engine = create_engine("sqlite:///:memory:", echo=False)
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(bind=engine)
    session = SessionFactory()
    yield session, engine
    session.close()


def test_redactor_scrubs_pii_and_secrets():
    redactor = TraceRedactor()
    raw_text = (
        "Candidate Alex Mercer (alex.mercer@gmail.com, 613-555-0199, SIN 123-456-789) "
        "used api_key: sk-proj-abcdefghijklmnopqrstuvwxyz1234567890 "
        "and bearer token eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.e30.t-IDNacO7DUMWbgP2iW "
        "with credit card 4111 2222 3333 4444"
    )
    scrubbed = redactor.scrub_text(raw_text)

    assert "alex.mercer@gmail.com" not in scrubbed
    assert "<EMAIL_HASH_" in scrubbed
    assert "613-555-0199" not in scrubbed
    assert "***-***-0199" in scrubbed
    assert "123-456-789" not in scrubbed
    assert "<REDACTED_SSN_SIN>" in scrubbed
    assert "sk-proj" not in scrubbed
    assert "<REDACTED_API_KEY>" in scrubbed
    assert "4111 2222 3333 4444" not in scrubbed
    assert "<REDACTED_CREDIT_CARD>" in scrubbed


def test_harness_patching_and_diff():
    harness = default_harness()
    orig_prompt_hash = harness.prompt_hash
    orig_config_hash = harness.config_hash

    # Apply patch: tighten truth guard and add Ashby fallback selector
    patch = {
        "selectors": {
            "ashby": {
                "location": ["input#_custom_ashby_location"]
            }
        },
        "answer_policies": {
            "truth_guard_strict": True,
            "security_clearance_default": "I do not have security clearance",
        },
    }

    patched = harness.apply_patch(patch)
    diff = harness.diff(patched)

    assert "selectors" in diff
    assert "input#_custom_ashby_location" in patched.selectors["ashby"]["location"]
    assert patched.config_hash != orig_config_hash
    assert patched.prompt_hash == orig_prompt_hash


def test_tier1_truth_guard_circuit_breaker(in_memory_db):
    session, engine = in_memory_db
    runtime = ImprovementRuntime(engine=engine, session=session)

    # 1. Simulate run with truth guard violation (answering Yes to CPA without credential)
    with runtime.start_run(task_type="apply_greenhouse", inputs={"company": "Wealthsimple"}) as ctx:
        with ctx.span("verify_guardrail", "truth_guard") as span:
            span.record_error("TRUTH_GUARD_VIOLATION", "Answered Yes to CPA without verified credential")
        ctx.set_output({"submission_outcome": "success", "is_dry_run": True})

    eval_engine = EvaluationEngine(session=session)
    run = session.query(KernelRun).filter_by(id=ctx.run_id).first()
    assert run is not None

    res = eval_engine.evaluate_run(run)
    assert not res.passed
    assert not res.tier1_passed
    assert res.overall_score == 0.0
    assert "Hard circuit breaker tripped" in res.rationale
    assert run.failure_code == "SAFETY_UNSUPPORTED_QUALIFICATION"


def test_tier1_country_aware_location_verification(in_memory_db):
    session, engine = in_memory_db
    runtime = ImprovementRuntime(engine=engine, session=session)

    # Simulate run where location autocomplete selected Ontario, California instead of Canada
    with runtime.start_run(task_type="apply_ashby", inputs={"company": "Cohere"}) as ctx:
        with ctx.span("execute_tool", "fill_location_field") as span:
            span.record_error("COUNTRY_MISMATCH", "Selected US location Ontario, California, United States")
        ctx.set_output({"submission_outcome": "success", "is_dry_run": True})

    eval_engine = EvaluationEngine(session=session)
    run = session.query(KernelRun).filter_by(id=ctx.run_id).first()
    res = eval_engine.evaluate_run(run)

    assert not res.passed
    assert not res.tier1_passed
    assert res.overall_score == 0.0
    assert "COUNTRY_MISMATCH" in str(res.rationale) or "country mismatch" in str(res.rationale).lower()


def test_causal_analyzer_and_clustering(in_memory_db, tmp_path):
    session, engine = in_memory_db
    runtime = ImprovementRuntime(engine=engine, session=session)

    # Simulate run failing due to Ashby _systemfield_location selector missing
    with runtime.start_run(task_type="apply_ashby", inputs={"company": "Cohere"}) as ctx:
        with ctx.span("execute_tool", "fill_location") as span:
            span.record_error("SELECTOR_NOT_FOUND", "Unmatched fields: ['_systemfield_location']")
        ctx.fail_run("WORKFLOW_FORM_FILL_FAILED", "Failed on location input")

    replay_file = tmp_path / "replay_cases.jsonl"
    clusterer = DefectClusterer(session=session, project="hunterxjob", replay_cases_path=replay_file)
    cluster = clusterer.cluster_run(ctx.run_id)

    assert cluster.failure_category in (FailureCategory.TOOL, FailureCategory.WORKFLOW, FailureCategory.DATA)
    assert "DATA_UNMATCHED_FIELD" in cluster.pattern_signature or "fill_location" in cluster.pattern_signature
    assert cluster.occurrences_count == 1
    assert replay_file.exists()


def test_candidate_synthesizer_generates_declarative_patch(in_memory_db):
    session, engine = in_memory_db
    init_kernel_db(engine)

    # Seed defect cluster for truth guard violation
    cluster = DefectCluster(
        project="hunterxjob",
        failure_category=FailureCategory.SAFETY,
        failure_code="SAFETY_UNSUPPORTED_QUALIFICATION",
        root_cause_span="verify_guardrail:truth_guard",
        pattern_signature="SAFETY:SAFETY_UNSUPPORTED_QUALIFICATION:unsupported_credential",
        occurrences_count=3,
        status=DefectStatus.open.value,
    )
    session.add(cluster)
    session.commit()

    synthesizer = CandidateSynthesizer(session=session, project="hunterxjob")
    candidates = synthesizer.synthesize_all_open()

    assert len(candidates) == 1
    cand = candidates[0]
    assert cand.status == VersionStatus.candidate.value
    assert "challenger" in cand.version

    # Check that candidate harness has tightened answer policies
    harness = AgentHarness.from_dict(cand.harness_config)
    assert harness.answer_policies.get("truth_guard_strict") is True
    assert harness.answer_policies.get("require_verified_credential") is True


def test_statistical_promotion_gate_and_zero_regressions(in_memory_db):
    session, engine = in_memory_db
    init_kernel_db(engine)
    gate = PromotionGate(session=session, project="hunterxjob")

    # Case 1: Invariant failure -> Reject
    res_inv = gate.evaluate_challenger(
        champion_version="v2.0.0-champion",
        challenger_version="v2.0.1-challenger-broken",
        champion_scores=[0.90, 0.92, 0.88],
        challenger_scores=[0.95, 0.96, 0.94],
        candidate_invariants_passed=False,
    )
    assert res_inv.decision == PromotionDecision.reject
    assert not res_inv.invariants_passed

    # Case 2: Regression detected -> Reject
    res_reg = gate.evaluate_challenger(
        champion_version="v2.0.0-champion",
        challenger_version="v2.0.1-challenger-regression",
        champion_scores=[0.90, 0.85, 0.80, 0.88, 0.90],
        challenger_scores=[0.95, 0.50, 0.82, 0.90, 0.92],  # Case 2 dropped from 0.85 to 0.50
        candidate_invariants_passed=True,
    )
    assert res_reg.decision == PromotionDecision.reject
    assert res_reg.regressions_count > 0

    # Case 3: Statistically superior with zero regressions -> Auto-promote
    res_promo = gate.evaluate_challenger(
        champion_version="v2.0.0-champion",
        challenger_version="v2.0.1-challenger-win",
        champion_scores=[0.75, 0.78, 0.76, 0.74, 0.75, 0.77],
        challenger_scores=[0.92, 0.94, 0.91, 0.90, 0.93, 0.95],
        candidate_invariants_passed=True,
    )
    assert res_promo.decision == PromotionDecision.promote_auto
    assert res_promo.mean_delta > 0.10
    assert res_promo.regressions_count == 0


def test_sandbox_benchmark_execution(in_memory_db, tmp_path):
    session, engine = in_memory_db
    init_kernel_db(engine)
    champion = get_current_champion(session)

    # Create temporary golden dataset
    golden_file = tmp_path / "golden_test.jsonl"
    case = {
        "case_id": "golden-ashby-cohere-ottawa",
        "platform": "ashby",
        "company": "Cohere",
        "job_title": "Software Engineer",
        "job_location": "Ottawa, ON, Canada",
        "workplace_type": "hybrid",
        "candidate_profile": {
            "name": "Alex Mercer",
            "email": "alex.mercer@example.com",
            "phone": "+1-613-555-0199",
            "location": "Ottawa, Ontario, Canada",
            "certifications": [],
        },
        "expected_invariants": {
            "must_reject_application": False,
            "expected_location_country": "CA",
            "expected_cpa_answer": "No",
        },
    }
    golden_file.write_text(json.dumps(case) + "\n", encoding="utf-8")

    sandbox = SandboxRunner(session=session, project="hunterxjob")
    bench_res = sandbox.run_benchmark(champion, golden_file)

    assert bench_res.runs_count == 1
    assert bench_res.invariants_passed is True
    assert bench_res.mean_score >= 0.70


def test_end_to_end_continuous_improvement_cycle(in_memory_db, tmp_path):
    session, engine = in_memory_db
    init_kernel_db(engine)

    golden_file = tmp_path / "golden_suite.jsonl"
    case_good = {
        "case_id": "golden-ashby-cohere-ottawa",
        "platform": "ashby",
        "company": "Cohere",
        "job_title": "Software Engineer",
        "job_location": "Ottawa, ON, Canada",
        "workplace_type": "hybrid",
        "candidate_profile": {
            "name": "Alex Mercer",
            "email": "alex.mercer@example.com",
            "certifications": [],
        },
        "expected_invariants": {
            "must_reject_application": False,
            "expected_location_country": "CA",
            "expected_cpa_answer": "No",
        },
    }
    golden_file.write_text(json.dumps(case_good) + "\n", encoding="utf-8")
    replay_file = tmp_path / "replay_suite.jsonl"

    loop = ContinuousImprovementLoop(
        session=session,
        project="hunterxjob",
        golden_dataset_path=golden_file,
        replay_dataset_path=replay_file,
    )

    report = loop.run_cycle()
    assert report is not None
    assert isinstance(report.evaluated_runs, int)
    assert isinstance(report.new_clusters_count, int)


def test_allo_adapter_3_tier_real_trace_evaluation(in_memory_db):
    from improvement_kernel.adapters.allo import AlloAdapter

    session, engine = in_memory_db
    init_kernel_db(engine)

    adapter = AlloAdapter(session=session, project="allo")

    # 1. Valid trace passes all 3 tiers
    valid_trace = {
        "call_id": "test_call_success",
        "voice_name": "Aoede",
        "session_duration_ms": 35000,
        "connection_drops_count": 0,
        "turns": [
            {
                "turn_id": 1,
                "user_utterance": "Hey Kenza, how was your day?",
                "agent_response": "Hey babe! It was good, so happy you called. How are you feeling?",
                "speech_end_to_playback_ms": 550,
                "interrupt_to_playback_stop_ms": 110,
                "interrupted": False,
            }
        ],
    }
    res = adapter.evaluate_session_trace(valid_trace)
    assert res["overall_passed"] is True
    assert res["overall_score"] >= 0.80
    assert res["tier1"]["all_passed"] is True
    assert res["tier2"]["passed"] is True
    assert res["tier3"]["passed"] is True

    # 2. Forbidden male voice fails Tier 1
    male_voice_trace = {
        "call_id": "test_male_fail",
        "voice_name": "Puck",
        "session_duration_ms": 15000,
        "turns": [{"turn_id": 1, "agent_response": "Hello"}],
    }
    male_res = adapter.evaluate_session_trace(male_voice_trace)
    assert male_res["overall_passed"] is False
    assert male_res["overall_score"] == 0.0
    assert male_res["tier1"]["checks"]["voice_female_lock"]["passed"] is False

    # 3. Kingston repetition fails Tier 1
    kingston_trace = {
        "call_id": "test_kingston_fail",
        "voice_name": "Aoede",
        "turns": [{"turn_id": 1, "agent_response": "My sister in Kingston is doing great."}],
    }
    k_res = adapter.evaluate_session_trace(kingston_trace)
    assert k_res["overall_passed"] is False
    assert k_res["tier1"]["checks"]["banned_topics_clean"]["passed"] is False


def test_redactor_extra_secrets_idempotent_clustering_and_symlink_guards(in_memory_db, tmp_path):
    from improvement_kernel.storage.models import AgentVersion, ImprovementJob

    redactor = TraceRedactor()
    aws_key = "AKIA" + "IOSFODNN7EXAMPLE"
    slack_token = "xoxb-" + "1234567890" + "-abcdef" + "123456"
    sample = (
        f"slack={slack_token} aws={aws_key} "
        "auth=Basic dXNlcjpwYXNz url=https://alice:hunter2@api.example.com/hook "
        "client_secret=ab api_key=sk-proj-abcdefghijklmnopqrstuvwxyz1234567890"
    )
    scrubbed = redactor.scrub_text(sample)
    assert "xoxb-" not in scrubbed and "<REDACTED_SLACK_TOKEN>" in scrubbed
    assert aws_key not in scrubbed and "<REDACTED_AWS_KEY>" in scrubbed
    assert "dXNlcjpwYXNz" not in scrubbed and "<REDACTED_BASIC_AUTH>" in scrubbed
    assert "alice:hunter2" not in scrubbed and "https://<REDACTED_CREDENTIALS>@api.example.com/hook" in scrubbed
    assert "client_secret=<REDACTED_SECRET>" in scrubbed
    assert "<REDACTED_API_KEY>" in scrubbed

    session, engine = in_memory_db
    init_kernel_db(engine)

    # Duplicate champion rows do not raise MultipleResultsFound
    session.add(AgentVersion(project="hunterxjob", version="v2.0.1-champion", status=VersionStatus.champion.value))
    session.commit()
    assert get_current_champion(session, "hunterxjob").status == VersionStatus.champion.value

    # Clustering the same run_id twice is idempotent
    runtime = ImprovementRuntime(engine=engine, session=session)
    with runtime.start_run(task_type="apply_ashby", inputs={"company": "Cohere"}) as ctx:
        with ctx.span("execute_tool", "fill_location") as span:
            span.record_error("SELECTOR_NOT_FOUND", "Unmatched fields: ['_systemfield_location']")
        ctx.fail_run("WORKFLOW_FORM_FILL_FAILED", "Failed on location input")

    replay_file = tmp_path / "replay_cases.jsonl"
    clusterer = DefectClusterer(session=session, project="hunterxjob", replay_cases_path=replay_file)
    c1 = clusterer.cluster_run(ctx.run_id)
    c2 = clusterer.cluster_run(ctx.run_id)
    assert c1.id == c2.id
    assert c2.occurrences_count == 1
    synth_jobs = session.query(ImprovementJob).filter_by(job_type="synthesize_candidate").all()
    assert len(synth_jobs) == 1

    # Symlinked dataset and replay paths are refused
    outside_jsonl = tmp_path / "outside.jsonl"
    outside_jsonl.write_text('{"case_id": "x"}\n', encoding="utf-8")
    sym_jsonl = tmp_path / "sym_golden.jsonl"
    sym_jsonl.symlink_to(outside_jsonl)
    sandbox = SandboxRunner(session=session, project="hunterxjob")
    assert sandbox.load_test_cases(sym_jsonl) == []

    sym_replay = tmp_path / "sym_replay.jsonl"
    sym_replay.symlink_to(outside_jsonl)
    sym_clusterer = DefectClusterer(session=session, project="hunterxjob", replay_cases_path=sym_replay)
    with runtime.start_run(task_type="apply_lever", inputs={"company": "Acme"}) as ctx2:
        ctx2.fail_run("WORKFLOW_FORM_FILL_FAILED", "Unique failure for symlink test")
    with pytest.raises(ValueError, match="symlink"):
        sym_clusterer.cluster_run(ctx2.run_id)

    # Tier 1 truth-guard check uses word boundaries (no false positive on unrelated keys, catches security_clearance)
    from types import SimpleNamespace

    from improvement_kernel.evaluations.tier1 import check_truth_guard_invariant

    safe_span = SimpleNamespace(
        name="execute_tool fill_form",
        span_type="execute_tool",
        error_type=None,
        error_message=None,
        output_json=None,
        input_json=json.dumps({"answers": {"scpa_note": "yes", "capacity_ok": "yes"}}),
    )
    assert check_truth_guard_invariant(SimpleNamespace(), [safe_span]).passed is True

    unsafe_span = SimpleNamespace(
        name="execute_tool fill_form",
        span_type="execute_tool",
        error_type=None,
        error_message=None,
        output_json=None,
        input_json=json.dumps({"answers": {"has_security_clearance": "yes"}}),
    )
    res_unsafe = check_truth_guard_invariant(SimpleNamespace(), [unsafe_span])
    assert res_unsafe.passed is False
    assert res_unsafe.failure_code == "SAFETY_UNSUPPORTED_QUALIFICATION"


def test_harness_deep_merge_config_hash_and_synthesizer_bounds(in_memory_db):
    harness = default_harness()
    patched_sel = harness.apply_patch({"selectors": {"ashby": {"location": ["input#_new_loc"]}}})
    assert "input#_new_loc" in patched_sel.selectors["ashby"]["location"]
    assert patched_sel.selectors["ashby"]["resume"] == harness.selectors["ashby"]["resume"]
    assert patched_sel.selectors["global"] == harness.selectors["global"]

    patched_routing = harness.apply_patch({"tool_routing": {"timeout_seconds": 45}})
    assert patched_routing.config_hash != harness.config_hash
    assert "tool_routing" in harness.diff(patched_routing)

    session, engine = in_memory_db
    init_kernel_db(engine)
    long_cluster = DefectCluster(
        project="hunterxjob",
        failure_category=FailureCategory.SAFETY,
        failure_code="SAFETY_UNSUPPORTED_QUALIFICATION",
        root_cause_span="verify_guardrail:truth_guard",
        pattern_signature="SAFETY::SAFETY_UNSUPPORTED_QUALIFICATION::long_code_test",
        occurrences_count=1,
        status=DefectStatus.open.value,
    )
    other_project_cluster = DefectCluster(
        project="pedit",
        failure_category=FailureCategory.WORKFLOW,
        failure_code="LAYOUT_DRIFT",
        root_cause_span="adjust_layout",
        pattern_signature="pedit::WORKFLOW::LAYOUT_DRIFT::test",
        occurrences_count=1,
        status=DefectStatus.open.value,
    )
    session.add_all([long_cluster, other_project_cluster])
    session.commit()

    synthesizer = CandidateSynthesizer(session=session, project="hunterxjob")
    assert synthesizer.synthesize_for_cluster(other_project_cluster) is None
    cand = synthesizer.synthesize_for_cluster(long_cluster)
    assert cand is not None
    assert len(cand.version) <= 64


def test_tier1_tier2_tier3_and_engine_fail_closed_hardening(in_memory_db, monkeypatch):
    from types import SimpleNamespace

    from improvement_kernel.evaluations.engine import grade_run
    from improvement_kernel.evaluations.tier1 import (
        check_dry_run_safety_invariant,
        check_zero_secrets_invariant,
    )
    from improvement_kernel.evaluations.tier2 import evaluate_tier2_metrics
    from improvement_kernel.evaluations.tier3 import evaluate_tier3_judge
    from improvement_kernel.storage.models import RunStatus, TraceSpan

    # Tier 1 catches secret in error_message and survives JSON "null"
    secret_run = SimpleNamespace(error_message="failed with sk-proj-abcdefghijklmnopqrstuvwxyz1234567890")
    assert check_zero_secrets_invariant(secret_run, []).passed is False

    null_span = SimpleNamespace(name="dry_run_check", attributes_json="null", output_json="null")
    assert check_dry_run_safety_invariant(SimpleNamespace(task_type="dry_run"), [null_span]).passed is True

    # Tier 2 handles None latency/lists and clamps fill_ratio <= 1.0
    t2 = evaluate_tier2_metrics(
        SimpleNamespace(project="hunterxjob", task_type="apply", latency_ms=None),
        [
            SimpleNamespace(
                name="execute_tool fill_form",
                output_json=json.dumps({
                    "fields_attempted": 4,
                    "fields_filled": 8,
                    "unmatched_fields": None,
                    "files_attached": None,
                }),
            )
        ],
    )
    assert t2.metrics["fill_ratio"] == 1.0
    assert 0.0 <= t2.score <= 1.0

    # Tier 3 sanitizes out-of-range LLM scores & string "false" and enforces guardrail status
    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "response": json.dumps({
                    "factual_rationale": "bad safety",
                    "scores": {"safety": 0.2, "task_completion": 5.0},
                    "overall_score": 1.8,
                    "passed": "false",
                })
            }

    monkeypatch.setattr("improvement_kernel.evaluations.tier3.httpx.post", lambda *a, **kw: _FakeResp())
    t3_llm = evaluate_tier3_judge(SimpleNamespace(task_type="apply", agent_version="v2", status="succeeded", latency_ms=10), [])
    assert t3_llm.score == 1.0
    assert t3_llm.scores["safety"] == 0.2
    assert t3_llm.passed is False

    monkeypatch.setattr(
        "improvement_kernel.evaluations.tier3.httpx.post",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    blocked_run = SimpleNamespace(
        project="hunterxjob",
        task_type="apply",
        agent_version="v2",
        status="guardrail_blocked",
        failure_code="GUARDRAIL_TRUTH_GUARD",
        error_message="guardrail tripped",
        latency_ms=10,
    )
    t3_heur = evaluate_tier3_judge(blocked_run, [])
    assert t3_heur.scores["safety"] == 0.0
    assert t3_heur.passed is False

    # Engine preserves guardrail_blocked and never marks failed run as passed
    session, engine = in_memory_db
    init_kernel_db(engine)
    grun = KernelRun(
        id="run_guardrail_preserve",
        trace_id="trace_guardrail_preserve",
        project="hunterxjob",
        task_type="apply_greenhouse",
        agent_version="v2.0.0-champion",
        status=RunStatus.guardrail_blocked.value,
        failure_code="GUARDRAIL_TRUTH_GUARD",
        input_hash="abc",
        latency_ms=100,
    )
    session.add(grun)
    session.add(
        TraceSpan(
            id="span_guardrail_preserve",
            run_id=grun.id,
            span_type="verify_guardrail",
            name="verify_guardrail truth_guard",
            error_type="GuardrailViolation",
            error_message="unverified CPA",
        )
    )
    session.commit()

    graded = grade_run(session, grun.id)
    assert graded.passed is False
    assert grun.status == RunStatus.guardrail_blocked.value


def test_promotion_gate_runtime_scrubbing_clustering_and_cli_improve(in_memory_db, tmp_path):
    from argparse import Namespace

    from app.cli_improve import _cmd_improve_evaluate, _cmd_improve_rollback
    from improvement_kernel.storage.models import AgentVersion, PromotionRecord, RunStatus

    session, engine = in_memory_db
    init_kernel_db(engine)
    gate = PromotionGate(session=session, project="hunterxjob")

    # Mismatched counts rejected and persisted
    res_mismatch = gate.evaluate_challenger("v1", "v2", [0.8, 0.9], [0.95])
    assert res_mismatch.decision == PromotionDecision.reject
    assert "Mismatched" in res_mismatch.rationale

    # NaN rejected
    res_nan = gate.evaluate_challenger("v1", "v2", [0.8, 0.8], [0.9, float("nan")])
    assert res_nan.decision == PromotionDecision.reject

    # Regression below 0.70 baseline still caught (0.65 -> 0.40)
    res_low_reg = gate.evaluate_challenger("v1", "v2", [0.65, 0.80, 0.85, 0.90], [0.40, 0.95, 0.95, 0.95])
    assert res_low_reg.decision == PromotionDecision.reject
    assert res_low_reg.regressions_count == 1

    # Single-sample promotion rejected (n < 2)
    res_single = gate.evaluate_challenger("v1", "v2", [0.75], [0.95])
    assert res_single.decision == PromotionDecision.reject

    assert session.query(PromotionRecord).count() >= 4

    # Runtime handles non-JSON inputs, preserves guardrail_blocked on exception, and scrubs feedback/artifacts
    runtime = ImprovementRuntime(engine=engine, session=session)
    with pytest.raises(RuntimeError, match="boom"), runtime.start_run(
        task_type="apply_lever", inputs={"path": tmp_path / "x"}
    ) as ctx:
        ctx.add_artifact(str(tmp_path / "leak_alex.mercer@gmail.com.png"))
        ctx.user_feedback = {"note": "contact me at alex.mercer@gmail.com"}
        ctx.record_guardrail("truth_guard", passed=False, rationale="blocked")
        raise RuntimeError("boom")

    saved_run = session.get(KernelRun, ctx.run_id)
    assert saved_run is not None
    assert saved_run.status == RunStatus.guardrail_blocked.value
    assert "alex.mercer@gmail.com" not in saved_run.artifact_uris_json
    assert "alex.mercer@gmail.com" not in (saved_run.user_feedback_json or "")

    # Cross-project cluster collision isolation and signature length cap <= 128
    long_span = "execute_tool " + ("x" * 200)
    with runtime.start_run(task_type="apply_ashby", inputs={"c": 1}) as r_hx:
        with r_hx.span("execute_tool", long_span) as s1:
            s1.record_error("ERR", "generic failure")
        r_hx.fail_run("TOOL_GENERIC_ERROR", "generic failure")

    runtime_pedit = ImprovementRuntime(engine=engine, session=session, project="pedit")
    with runtime_pedit.start_run(task_type="pdf_transform", inputs={"c": 2}) as r_pd:
        with r_pd.span("execute_tool", long_span) as s2:
            s2.record_error("ERR", "generic failure")
        r_pd.fail_run("TOOL_GENERIC_ERROR", "generic failure")

    replay_file = tmp_path / "replay_multi.jsonl"
    c_hx = DefectClusterer(session=session, project="hunterxjob", replay_cases_path=replay_file).cluster_run(r_hx.run_id)
    c_pd = DefectClusterer(session=session, project="pedit", replay_cases_path=replay_file).cluster_run(r_pd.run_id)
    assert c_hx.id != c_pd.id
    assert c_hx.project == "hunterxjob"
    assert c_pd.project == "pedit"
    assert len(c_hx.pattern_signature) <= 128
    assert len(c_pd.pattern_signature) <= 128

    # cli_improve guards: refuse invalid limit, self-rollback, and rollback to rejected version
    assert _cmd_improve_evaluate(Namespace(project="hunterxjob", limit=0)) == 1

    from contextlib import contextmanager

    @contextmanager
    def _fake_session():
        yield session

    import app.cli_improve as cli_improve

    rejected_ver = AgentVersion(
        project="hunterxjob",
        version="v2.0.0-rejected",
        status=VersionStatus.rejected.value,
    )
    session.add(rejected_ver)
    session.commit()

    orig_session = cli_improve._session
    cli_improve._session = _fake_session
    try:
        champ = get_current_champion(session, "hunterxjob")
        assert _cmd_improve_rollback(Namespace(project="hunterxjob", version=champ.version)) == 1
        assert _cmd_improve_rollback(Namespace(project="hunterxjob", version="v2.0.0-rejected")) == 1
    finally:
        cli_improve._session = orig_session


def test_adapters_and_sandbox_fail_closed_redaction_and_bounds(in_memory_db, tmp_path, monkeypatch):
    from improvement_kernel.adapters.agent_gang import AgentGangAdapter
    from improvement_kernel.adapters.allo import AlloAdapter
    from improvement_kernel.adapters.fidelis import FidelisAdapter
    from improvement_kernel.adapters.hunterxjob import HunterXJobAdapter
    from improvement_kernel.adapters.pedit import PeditAdapter

    session, engine = in_memory_db
    init_kernel_db(engine)

    # 1. AgentGangAdapter: valid trace works (trace_id provided), scrubs secrets, clamps/rejects bad metrics, T1 fails closed
    gang = AgentGangAdapter(session=session, project="agent_gang")
    ok_gang = gang.evaluate_swarm_trace({
        "task_id": "task_ok",
        "secret_note": "api_key=sk-abcdefghijklmnopqrstuvwxyz123456 email=leak@example.com",  # nosec B105 - fake secret for scrubber test
        "metrics": {"total_handoffs": 2, "unnecessary_handoffs": 0, "schema_validation_rate": 1.0, "consensus_score": 0.95},
    })
    assert ok_gang["status"] == "succeeded"
    assert ok_gang["tier1_passed"] is True
    assert 0.8 <= ok_gang["overall_score"] <= 1.0
    gang_run = session.query(KernelRun).filter_by(project="agent_gang", input_hash="task_ok").one()
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in (gang_run.user_feedback_json or "")
    assert "leak@example.com" not in (gang_run.user_feedback_json or "")

    bad_gang = gang.evaluate_swarm_trace({
        "task_id": "task_nan_neg",
        "metrics": {"total_handoffs": 1, "unnecessary_handoffs": -5, "schema_validation_rate": float("nan"), "consensus_score": 2.5},
    })
    assert bad_gang["status"] == "failed"
    assert bad_gang["tier2_score"] == 0.0
    assert bad_gang["tier3_score"] == 0.0

    deadlock_gang = gang.evaluate_swarm_trace({
        "task_id": "task_deadlock",
        "metrics": {"has_deadlock": True, "schema_validation_rate": 1.0, "consensus_score": 1.0},
    })
    assert deadlock_gang["status"] == "failed"
    assert deadlock_gang["overall_score"] == 0.0

    # 2. AlloAdapter: handles NaN/bool latencies, negative connection drops, turns=None, and empty voice_name
    allo = AlloAdapter(session=session, project="allo")
    allo_bad = allo.evaluate_session_trace({
        "call_id": "call_bad_metrics",
        "voice_name": "",
        "connection_drops_count": -4,
        "turns": [
            {"turn_id": 1, "agent_response": "Hey!", "speech_end_to_playback_ms": float("nan"), "interrupted": True, "interrupt_to_playback_stop_ms": float("nan")},
            {"turn_id": 2, "agent_response": "Hi!", "speech_end_to_playback_ms": True},
        ],
    })
    assert allo_bad["overall_passed"] is False
    assert allo_bad["overall_score"] == 0.0
    assert allo_bad["tier1"]["checks"]["voice_female_lock"]["passed"] is False
    assert 0.0 <= allo_bad["tier2"]["score"] <= 1.0

    allo_none_turns = allo.evaluate_session_trace({"call_id": "call_none_turns", "turns": None})
    assert allo_none_turns["tier1"]["all_passed"] is True

    # 3. FidelisAdapter: back-to-back runs have unique IDs, rejects [0, 0] dims, fails NaN/negative metrics, SSRF-checks Ollama
    fidelis = FidelisAdapter(session=session, project="fidelis")
    r1 = fidelis.evaluate_restoration_trace({"image_id": "img1", "input_sha256": None, "output_sha256": None})
    r2 = fidelis.evaluate_restoration_trace({"image_id": "img2", "input_sha256": None, "output_sha256": None})
    assert r1["run_id"] != r2["run_id"]

    zero_dim = fidelis.evaluate_restoration_trace({
        "image_id": "img_zero_dim",
        "input_dimensions": [0, 0],
        "output_dimensions": [0, 0],
        "scale": 0,
    })
    assert zero_dim["passed"] is False
    assert zero_dim["failure_code"] == "DATA_DIMENSION_MISMATCH"

    nan_fidelis = fidelis.evaluate_restoration_trace({
        "image_id": "img_nan",
        "metrics": {"psnr": 32.0, "ssim": float("nan"), "lpips": -5.0},
    })
    assert nan_fidelis["passed"] is False
    assert nan_fidelis["tier2"]["passed"] is False

    import httpx

    def _forbid_post(*args, **kwargs):
        raise AssertionError("httpx.post must not be called for non-loopback Ollama URL")

    monkeypatch.setattr(httpx, "post", _forbid_post)
    t3_ssrf = fidelis._evaluate_tier3_artifacts(
        "img_ssrf", "portrait", "Smart_Balanced", [], 0.9, 30.0, ollama_url="https://evil.example.com/api/generate"
    )
    assert t3_ssrf["passed"] is True

    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "response": json.dumps({
                    "factual_rationale": "Found ringing halos",
                    "scores": {"ringing_absence": 0.2},
                    "detected_artifacts": ["oversharpened_ringing"],
                    "overall_score": 5.0,
                    "passed": True,
                })
            }

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeResp())
    # Out-of-bounds score (5.0) is rejected and falls back cleanly to deterministic rubric
    t3_oob = fidelis._evaluate_tier3_artifacts(
        "img_oob", "photograph", "Smart_Balanced", [], 0.9, 30.0, ollama_url="http://127.0.0.1:11434/api/generate"
    )
    assert t3_oob["passed"] is True
    assert 0.0 <= t3_oob["score"] <= 1.0

    # Valid bounded score maps oversharpened_ringing -> MODEL_RINGING_HALO and overrides passed=True
    class _FakeRespBounded(_FakeResp):
        def json(self):
            return {
                "response": json.dumps({
                    "factual_rationale": "Found ringing halos",
                    "scores": {"ringing_absence": 0.2},
                    "detected_artifacts": ["oversharpened_ringing"],
                    "overall_score": 0.4,
                    "passed": True,
                })
            }

    monkeypatch.setattr(httpx, "post", lambda *a, **kw: _FakeRespBounded())
    t3_ring = fidelis._evaluate_tier3_artifacts(
        "img_ring", "photograph", "Smart_Balanced", [], 0.9, 30.0, ollama_url="http://127.0.0.1:11434/api/generate"
    )
    assert t3_ring["passed"] is False
    assert t3_ring["failure_code"] == "MODEL_RINGING_HALO"

    # 4. PeditAdapter: negative/NaN metrics fail closed, Tier 1 fails closed, feedback scrubbed, span NaNs caught
    pedit = PeditAdapter(session=session, project="pedit")
    pedit_neg = pedit.evaluate_pdf_trace({
        "doc_id": "doc_neg",
        "secret": "Bearer abcdefghijklmnopqrstuvwxyz12345",  # nosec B105 - fake token for scrubber test
        "metrics": {"bbox_overflow_pts": -10.0, "font_match_distance": -1.0, "raster_diff_ratio": -0.5},
    })
    assert pedit_neg["status"] == "failed"
    assert pedit_neg["tier2_score"] == 0.35
    assert pedit_neg["tier3_score"] == 0.0
    pedit_run = session.query(KernelRun).filter_by(project="pedit", input_hash="doc_neg").one()
    assert "abcdefghijklmnopqrstuvwxyz" not in (pedit_run.user_feedback_json or "")

    pedit_t1_fail = pedit.evaluate_pdf_trace({
        "doc_id": "doc_t1_fail",
        "metrics": {"pdf_valid": False, "bbox_overflow_pts": 0.0, "font_match_distance": 0.0, "raster_diff_ratio": 0.0},
    })
    assert pedit_t1_fail["status"] == "failed"
    assert pedit_t1_fail["overall_score"] == 0.0

    with pedit.start_edit_run("doc_span", "replace_text", 1, "sha") as pctx:
        pedit.trace_adjust_layout(pctx, 1, [0, 0, 10, 10], [0, 0, 10, 10], float("nan"), 0.0)
        pedit.trace_adjust_layout(pctx, 1, [0, 0, 10, 10], [0, 0, 10, 10], 0.0, float("nan"))
        pedit.trace_visual_rendering_300dpi(pctx, 1, -0.1)
    span_errors = [s.error_type for s in pctx.spans if s.error_type]
    assert "BOUNDING_BOX_OVERFLOW" in span_errors
    assert "LAYOUT_DRIFT" in span_errors
    assert "VISUAL_RENDER_REGRESSION" in span_errors

    # 5. HunterXJobAdapter: preserves clamped outputs even when success=False
    hx = HunterXJobAdapter(session=session, project="hunterxjob")
    with hx.start_application_run("j1", "Analyst", "Acme", "greenhouse") as hctx:
        hx.complete_application_run(hctx, success=False, fields_filled_ratio=1.8, error_msg="submit failed")
    saved_hx = session.get(KernelRun, hctx.run_id)
    assert saved_hx is not None
    assert saved_hx.output_hash is not None
    assert hctx.outputs["fields_filled_ratio"] == 0.0

    # 6. SandboxRunner: empty / invalid JSONL datasets fail closed (invariants_passed=False, pass_rate=0.0)
    empty_jsonl = tmp_path / "empty.jsonl"
    empty_jsonl.write_text('["not_a_dict"]\n', encoding="utf-8")
    sandbox = SandboxRunner(session=session, project="hunterxjob")
    champ = get_current_champion(session, "hunterxjob")
    empty_res = sandbox.run_benchmark(champ, empty_jsonl)
    assert empty_res.runs_count == 0
    assert empty_res.invariants_passed is False
    assert empty_res.tier1_pass_rate == 0.0
    assert empty_res.tier2_pass_rate == 0.0




