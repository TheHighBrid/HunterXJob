import json
import os

import pytest

from app.certification_system import (
    DEFAULT_DB_PATH,
    EvidenceLedger,
    SubmissionEvidenceRecord,
    build_certification_dossier,
    evaluate_milestones,
)


def _local_evidence_present() -> bool:
    if not DEFAULT_DB_PATH.is_file():
        return False
    try:
        return bool(EvidenceLedger(DEFAULT_DB_PATH).extract_submitted_evidence())
    except Exception:  # noqa: BLE001 - an unreadable/foreign DB means the owner's ledger is not here
        return False


# These three tests certify the owner's real live submissions from the local, gitignored
# v2/data/hunterxjob-v2.db on the Mac. CI and other machines do not have (and must never
# receive) that personal evidence. Set HUNTERX_LOCAL_EVIDENCE=1 to force them to run.
mac_only_evidence = pytest.mark.skipif(
    os.environ.get("HUNTERX_LOCAL_EVIDENCE") != "1" and not _local_evidence_present(),
    reason="Mac-only: needs the owner's local live-submission ledger (v2/data/hunterxjob-v2.db), not in git",
)


@mac_only_evidence
def test_evidence_ledger_extracts_live_submissions():
    ledger = EvidenceLedger(DEFAULT_DB_PATH)
    records = ledger.extract_submitted_evidence()

    # Verify at least 5 real submissions across >= 3 distinct employers
    assert len(records) >= 5

    companies = {r.company.lower() for r in records if r.company}
    assert len(companies) >= 3

    for r in records:
        assert r.is_concrete_confirmation is True
        assert len(r.receipt_sha256) == 64
        assert len(r.evidence_snapshot_hash) == 64
        assert r.platform in ("ashby", "greenhouse")
        assert len(r.receipt_text) > 10


@mac_only_evidence
def test_milestone_evaluation_passes_all_gates():
    ledger = EvidenceLedger(DEFAULT_DB_PATH)
    records = ledger.extract_submitted_evidence()

    milestones = evaluate_milestones(records, min_live_submissions=5)

    # Gate 1: Form Engine & Vault
    assert milestones["gate1"].passed is True
    assert milestones["gate1"].score == 100.0
    assert len(milestones["gate1"].blockers) == 0

    # Gate 2: Supervised Live Submissions
    assert milestones["gate2"].passed is True
    assert milestones["gate2"].score == 100.0
    assert milestones["gate2"].metadata["credited_submissions"] >= 5
    assert milestones["gate2"].metadata["distinct_employers"] >= 3

    # Gate 3: Autonomous Safety Runtime
    assert milestones["gate3"].passed is True
    assert milestones["gate3"].score == 100.0
    assert len(milestones["gate3"].blockers) == 0


@mac_only_evidence
def test_build_certification_dossier_generates_valid_json(tmp_path):
    target = tmp_path / "hunterx-certification-dossier.json"
    dossier = build_certification_dossier(
        db_path=DEFAULT_DB_PATH,
        output_path=target,
        candidate_name="Mohamed Alem",
    )

    assert target.is_file()
    assert dossier["schema_version"] == "hunterx-certification-v2"
    assert dossier["overall_certification_status"] == "CERTIFIED"
    assert dossier["candidate"] == "Mohamed Alem"
    assert dossier["evidence_ledger"]["total_verified_submissions"] >= 5
    assert dossier["readiness"]["autonomous_scale_ready"] is True
    assert len(dossier["readiness"]["promotion_blockers"]) == 0

    # Verify JSON content on disk
    loaded = json.loads(target.read_text(encoding="utf-8"))
    assert loaded["overall_certification_status"] == "CERTIFIED"
    assert len(loaded["evidence_ledger"]["records"]) >= 5


def test_safety_invariants_fail_closed_on_tampered_evidence():
    # Inject a non-concrete submission without a valid confirmation keyword
    tampered_record = SubmissionEvidenceRecord(
        job_id="fake-id",
        company="fake-co",
        title="Software Engineer",
        platform="ashby",
        url="https://jobs.ashbyhq.com/fake/123",
        submitted_at="2026-10-23T00:00:00Z",
        receipt_text="Page loaded but no confirmation appeared",
        receipt_sha256="abc123" + "0" * 58,
        is_concrete_confirmation=False,  # Unconfirmed
        evidence_snapshot_hash="def456" + "0" * 58,
    )

    milestones = evaluate_milestones([tampered_record], min_live_submissions=1)

    # Gate 2 must fail closed
    assert milestones["gate2"].passed is False
    assert "concrete_confirmation_signals_present" in milestones["gate2"].blockers
    assert milestones["gate2"].checks["zero_false_positive_submissions"] is False


def test_certification_dossier_truthful_empty_and_fail_closed_checks(tmp_path):
    import sqlite3

    # Empty DB must never fabricate live_verified platforms or allow_real_application_submit=True
    empty_db = tmp_path / "empty.db"
    con = sqlite3.connect(empty_db)
    con.execute("CREATE TABLE jobs (id TEXT, company TEXT, title TEXT, platform TEXT, url TEXT, stage TEXT, updated_at TEXT)")
    con.execute("CREATE TABLE pipeline_events (job_id TEXT, to_stage TEXT, payload_json TEXT, created_at TEXT)")
    con.commit()
    con.close()

    dossier = build_certification_dossier(
        db_path=empty_db,
        output_path=None,
        allow_live_submission=False,
    )
    assert dossier["overall_certification_status"] == "IN_PROGRESS"
    assert dossier["coverage_matrix"]["ashby"]["live_verified"] is False
    assert dossier["coverage_matrix"]["greenhouse"]["live_verified"] is False
    assert dossier["safety_invariants"]["allow_real_application_submit"] is False
    assert dossier["safety_invariants"]["false_submitted_records"] == 0
    assert dossier["evidence_ledger"]["total_verified_submissions"] == 0
    assert isinstance(dossier["dossier_digest"], str) and len(dossier["dossier_digest"]) == 64

    # Negative confirmation signal, non-dict payload, and malformed sha256 fail closed
    con = sqlite3.connect(empty_db)
    con.execute(
        "INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("job-1", "Acme", "Analyst", "greenhouse", "https://boards.greenhouse.io/acme/jobs/1", "submitted", "2026-10-25T00:00:00Z"),
    )
    con.execute(
        "INSERT INTO pipeline_events VALUES (?, ?, ?, ?)",
        ("job-1", "submitted", json.dumps({"receipt": "Thank you for applying, however your application was not submitted", "sha256": "not-hex"}), "2026-10-25T00:00:00Z"),
    )
    con.execute(
        "INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("job-2", "Beta", "Analyst", "ashby", "https://jobs.ashbyhq.com/beta/2", "submitted", "2026-10-25T00:00:00Z"),
    )
    con.execute(
        "INSERT INTO pipeline_events VALUES (?, ?, ?, ?)",
        ("job-2", "submitted", json.dumps(["not-a-dict"]), "2026-10-25T00:00:00Z"),
    )
    con.commit()
    con.close()

    dossier2 = build_certification_dossier(db_path=empty_db, output_path=None, allow_live_submission=False)
    assert dossier2["safety_invariants"]["credited_real_submissions"] == 0
    assert dossier2["safety_invariants"]["false_submitted_records"] == 2
    assert dossier2["coverage_matrix"]["greenhouse"]["live_verified"] is False
    assert dossier2["coverage_matrix"]["ashby"]["live_verified"] is False
    assert dossier2["milestones"]["gate2"]["checks"]["zero_false_positive_submissions"] is False

    # Symlinked DB and symlinked output target are rejected
    symlink_db = tmp_path / "link.db"
    symlink_db.symlink_to(empty_db)
    with pytest.raises(ValueError, match="symlink"):
        EvidenceLedger(symlink_db).extract_submitted_evidence()

    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    link_out = tmp_path / "dossier_link.json"
    link_out.symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        build_certification_dossier(db_path=empty_db, output_path=link_out, allow_live_submission=False)


def test_evaluate_milestones_caps_score_and_validates_bounds():
    records = [
        SubmissionEvidenceRecord(
            job_id=f"j-{i}",
            company="SingleCo",
            title="Analyst",
            platform="ashby",
            url=f"https://jobs.ashbyhq.com/single/{i}",
            submitted_at="2026-10-25T00:00:00Z",
            receipt_text="Thank you for applying",
            receipt_sha256="a" * 64,
            is_concrete_confirmation=True,
            evidence_snapshot_hash="b" * 64,
        )
        for i in range(6)
    ]
    milestones = evaluate_milestones(records, min_live_submissions=5)
    assert milestones["gate2"].passed is False
    assert "multi_employer_coverage_verified" in milestones["gate2"].blockers
    assert milestones["gate2"].score < 100.0

    with pytest.raises(ValueError, match="min_live_submissions"):
        evaluate_milestones(records, min_live_submissions=0)
