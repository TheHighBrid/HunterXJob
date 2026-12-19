"""Command-line entry points used by ./hunterx (python -m app.cli <command>)."""

from __future__ import annotations

import argparse
import json
import math
import os
import secrets
import sys
import tempfile
from pathlib import Path

from app import __version__
from app.config import get_settings


def _cmd_version(_: argparse.Namespace) -> int:
    print(__version__)
    return 0


def _cmd_migrate(_: argparse.Namespace) -> int:
    from app.db import engine, migrate
    from app.migrations import LATEST_VERSION, current_version

    applied = migrate()
    print(f"schema v{current_version(engine)} (latest v{LATEST_VERSION}); applied: {applied or 'nothing'}")
    return 0


def _cmd_schema(_: argparse.Namespace) -> int:
    from app.db import engine
    from app.migrations import LATEST_VERSION, current_version

    version = current_version(engine)
    if version > LATEST_VERSION:
        print(f"schema v{version} is newer than this code (v{LATEST_VERSION}); upgrade or restore a backup")
        return 1
    pending = LATEST_VERSION - version
    print(f"schema v{version}" + (f"; {pending} migration(s) pending, applied automatically on start" if pending else ", up to date"))
    return 0


def _cmd_backup(args: argparse.Namespace) -> int:
    from app.backup import BackupError, create_backup

    settings = get_settings()
    keep = settings.backup_retention if args.keep is None else args.keep
    if keep < 1:
        print("backup failed: --keep must be at least 1", file=sys.stderr)
        return 1
    try:
        result = create_backup(settings.database_file, Path(args.dir or settings.backup_dir), keep)
    except BackupError as exc:
        print(f"backup failed: {exc}", file=sys.stderr)
        return 1
    print(f"backup written: {result.path} ({result.size_bytes} bytes); kept {keep}, pruned {len(result.pruned)}")
    return 0


def _cmd_backups(args: argparse.Namespace) -> int:
    from app.backup import list_backups

    settings = get_settings()
    for path in list_backups(Path(args.dir or settings.backup_dir)):
        print(f"{path}  {path.stat().st_size} bytes")
    return 0


def _cmd_cycle(_: argparse.Namespace) -> int:
    from app.cycle import CycleRunner
    from app.db import SessionLocal, init_db
    from app.runtime_settings import apply_stored_overrides

    init_db()
    settings = get_settings()
    with SessionLocal() as db:
        apply_stored_overrides(db, settings)
    result = CycleRunner(settings, SessionLocal, Path("run/cycle.lock")).run_once("cli")
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["status"] in {"completed", "skipped"} else 1


def _cmd_autonomous_run(args: argparse.Namespace) -> int:
    import logging
    import sys

    import yaml

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True,
    )

    from app.autonomous_loop import AutonomousConfig, AutonomousRunner
    from app.db import SessionLocal, init_db
    from app.profile import MAX_IMPORT_BYTES
    from app.runtime_settings import apply_stored_overrides

    init_db()
    settings = get_settings()
    with SessionLocal() as db:
        apply_stored_overrides(db, settings)
    profile_data = None
    if getattr(args, "profile", None):
        profile_path = Path(args.profile)
        if profile_path.is_symlink():
            print(f"refusing symlinked profile file: {profile_path}", file=sys.stderr)
            return 1
        if not profile_path.is_file():
            print(f"profile file not found: {profile_path}", file=sys.stderr)
            return 1
        try:
            if profile_path.stat().st_size > MAX_IMPORT_BYTES:
                print(f"profile file exceeds {MAX_IMPORT_BYTES} bytes: {profile_path}", file=sys.stderr)
                return 1
            loaded = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            print(f"failed to load profile YAML {profile_path}: {exc}", file=sys.stderr)
            return 1
        if loaded is not None and not isinstance(loaded, dict):
            print("profile YAML must contain a top-level mapping", file=sys.stderr)
            return 1
        profile_data = loaded

    raw_min_score = getattr(args, "min_score", None)
    min_score = 65.0 if raw_min_score is None else float(raw_min_score)
    if not math.isfinite(min_score) or min_score < 0.0 or min_score > 100.0:
        print("--min-score must be a finite number between 0 and 100", file=sys.stderr)
        return 1

    raw_limit = getattr(args, "limit", None)
    limit = 10 if raw_limit is None else int(raw_limit)
    if limit < 1:
        print("--limit must be at least 1", file=sys.stderr)
        return 1

    raw_pause = getattr(args, "pause", None)
    pause_sec = 5 if raw_pause is None else int(raw_pause)
    if pause_sec < 0:
        print("--pause must be non-negative", file=sys.stderr)
        return 1

    raw_max_errors = getattr(args, "max_errors", None)
    max_errors = 3 if raw_max_errors is None else int(raw_max_errors)
    if max_errors < 1:
        print("--max-errors must be at least 1", file=sys.stderr)
        return 1

    want_live = bool(getattr(args, "live", False))
    env_allows_live = bool(settings.allow_live_submission) and settings.application_mode == "autonomous"
    if want_live and not env_allows_live:
        print(
            "refusing --live: requires ALLOW_LIVE_SUBMISSION=true and APPLICATION_MODE=autonomous",
            file=sys.stderr,
        )
        return 1
    is_live = want_live and env_allows_live
    if is_live:
        with SessionLocal() as db:
            from app.flags import set_flag
            set_flag(db, "allow_live_submission", True, "enabled via CLI / environment")

    config = AutonomousConfig(
        allow_live_submission=is_live,
        min_score_threshold=min_score,
        max_applications=limit,
        headless=not bool(getattr(args, "headed", False)),
        headed_pause_ms=pause_sec * 1000,
        max_errors=max_errors,
        profile_data=profile_data,
        run_autocorrect=bool(getattr(args, "autocorrect", False)),
        generate_report=bool(getattr(args, "report", None)),
        report_period=getattr(args, "report", "daily"),
    )

    with SessionLocal() as db:
        runner = AutonomousRunner(db=db, settings=settings, config=config)
        summary = runner.run()
        print(json.dumps({
            "started_at": summary.started_at,
            "finished_at": summary.finished_at,
            "aborted_by_kill_switch": summary.aborted_by_kill_switch,
            "candidates_considered": summary.candidates_considered,
            "shortlisted": summary.shortlisted,
            "submitted_live": summary.submitted_live,
            "verified_dry_runs": summary.verified_dry_runs,
            "skipped_duplicates": summary.skipped_duplicates,
            "errors": summary.errors,
            "records": [
                {
                    "job_id": r.job_id,
                    "company": r.company,
                    "title": r.title,
                    "platform": r.platform,
                    "status": r.status,
                    "submitted": r.submitted,
                    "confirmation_receipt": r.confirmation_receipt,
                    "evidence_sha256": r.evidence_sha256,
                    "error": r.error,
                }
                for r in summary.records
            ],
        }, indent=2))
        return 0 if summary.errors == 0 and not summary.aborted_by_kill_switch else 1


def _cmd_dedup_scan(_: argparse.Namespace) -> int:
    from app.db import SessionLocal, init_db
    from app.dedup import scan

    init_db()
    with SessionLocal() as db:
        print(json.dumps(scan(db)))
    return 0


def _cmd_liveness(_: argparse.Namespace) -> int:
    from app.db import SessionLocal, init_db
    from app.job_liveness import run_due_checks

    init_db()
    with SessionLocal() as db:
        print(json.dumps(run_due_checks(db, get_settings()), default=str))
    return 0


def _cmd_api_key(_: argparse.Namespace) -> int:
    print(secrets.token_urlsafe(32))
    return 0


def _cmd_check_auth(_: argparse.Namespace) -> int:
    """Doctor helper: exit 0 = OK, 1 = FAIL, 2 = WARN."""
    from app.security import auth_posture

    posture = auth_posture(get_settings())
    print(posture.detail)
    return {"api_key": 0, "local_dev": 2}.get(posture.mode, 1)


OPENAPI_SNAPSHOT = Path(__file__).resolve().parent.parent / "openapi.json"


def openapi_text() -> str:
    """The API schema as stable, pretty JSON (what the mobile types are generated from)."""
    from app.main import app

    return json.dumps(app.openapi(), indent=2, sort_keys=True) + "\n"


def _cmd_openapi(args: argparse.Namespace) -> int:
    text = openapi_text()
    target = Path(args.output) if args.output else OPENAPI_SNAPSHOT
    if target.is_symlink() or target.parent.is_symlink():
        print(f"refusing symlinked openapi target: {target}", file=sys.stderr)
        return 1
    if args.check:
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            print(f"{target} is out of date; run: ./hunterx openapi", file=sys.stderr)
            return 1
        print(f"{target} is up to date")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    print(f"wrote {target}")
    return 0


def _cmd_certify(args: argparse.Namespace) -> int:
    from app.certification_system import DEFAULT_DB_PATH, DEFAULT_DOSSIER_PATH, build_certification_dossier

    db_path = Path(args.db) if getattr(args, "db", None) else DEFAULT_DB_PATH
    output_path = Path(args.output) if getattr(args, "output", None) else DEFAULT_DOSSIER_PATH
    if db_path.is_symlink() or output_path.is_symlink():
        print("refusing symlinked database or dossier path", file=sys.stderr)
        return 1
    dossier = build_certification_dossier(db_path=db_path, output_path=output_path)

    print("\n" + "=" * 68)
    print("      HUNTERXJOB v2 - AUTONOMOUS SUBMISSION CERTIFICATION DOSSIER")
    print("=" * 68)
    print(f"Status:            {dossier['overall_certification_status']}")
    print(f"Commit:            {dossier['source_commit']}")
    print(f"Generated:         {dossier['generated_at']}")
    print(f"Candidate:         {dossier['candidate']}")
    print("-" * 68)

    for _gid, m in dossier["milestones"].items():
        mark = "✓ PASSED" if m["passed"] else "✗ BLOCKED"
        print(f"[{mark}] {m['title']} ({m['score']:.0f}%)")
        for check, passed in m["checks"].items():
            c_mark = "  ✓" if passed else "  ✗"
            print(f"   {c_mark} {check}")
        if m["blockers"]:
            print(f"   Blockers: {', '.join(m['blockers'])}")

    print("-" * 68)
    ledger = dossier["evidence_ledger"]
    print(f"Verified Live Submissions ({ledger['total_verified_submissions']}):")
    for r in ledger["records"]:
        print(f"  • {r['company']} - {r['title']} ({r['platform']})")
        print(f"    Receipt SHA-256: {r['receipt_sha256'][:16]}... | Timestamp: {r['submitted_at']}")
        print(f"    Snippet: \"{r['receipt_snippet'][:80]}...\"")

    print("-" * 68)
    print(f"Dossier written to: {output_path}")
    print("=" * 68 + "\n")
    return 0 if dossier["overall_certification_status"] == "CERTIFIED" else 1


def _cmd_dryrun_new_units(args: argparse.Namespace) -> int:
    import importlib.util

    script = Path(__file__).resolve().parents[1] / "scripts" / "run_dryrun_units.py"
    spec = importlib.util.spec_from_file_location("hunterx_run_dryrun_units", script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load dry-run script at {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    argv: list[str] = []
    if getattr(args, "headed", False):
        argv.append("--headed")
    if getattr(args, "pause", None):
        argv.extend(["--pause", str(args.pause)])
    if getattr(args, "out", None):
        argv.extend(["--out", str(args.out)])
    return int(module.main(argv))


COMMANDS = {
    "version": (_cmd_version, "print the version"),
    "migrate": (_cmd_migrate, "apply pending database migrations (backs up first)"),
    "schema": (_cmd_schema, "print the database schema version"),
    "backup": (_cmd_backup, "write a timestamped database backup and prune old ones"),
    "backups": (_cmd_backups, "list database backups"),
    "cycle": (_cmd_cycle, "run one discover/score/prepare/dry-run cycle now"),
    "dedup-scan": (_cmd_dedup_scan, "fingerprint older postings and link duplicates (never deletes)"),
    "liveness": (_cmd_liveness, "run due liveness checks for queued postings now (read-only GETs)"),
    "api-key": (_cmd_api_key, "print a new random API key"),
    "check-auth": (_cmd_check_auth, "report the API authentication posture"),
    "openapi": (_cmd_openapi, "write (or --check) the OpenAPI snapshot used for the mobile types"),
    "autonomous-run": (_cmd_autonomous_run, "run the fully autonomous discovery-to-submission engine"),
    "certify": (_cmd_certify, "generate and verify the official autonomy certification dossier and evidence ledger"),
    "dryrun-new-units": (_cmd_dryrun_new_units, "perform automated dry-runs across newly added commercial ATS & Canadian gov units"),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hunterx", description="HunterXJob v2 maintenance commands")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, (_handler, help_text) in COMMANDS.items():
        command = sub.add_parser(name, help=help_text)
        if name in {"backup", "backups"}:
            command.add_argument("--dir", help="backup directory (default: BACKUP_DIR)")
        if name == "openapi":
            command.add_argument("--output", help="file to write (default: v2/openapi.json)")
            command.add_argument("--check", action="store_true", help="exit 1 if the snapshot is out of date")
        if name == "backup":
            command.add_argument("--keep", type=int, help="number of backups to keep (default: BACKUP_RETENTION)")
        if name == "certify":
            command.add_argument("--db", help="path to database (default: v2/data/hunterxjob-v2.db)")
            command.add_argument("--output", help="path to output certification dossier JSON (default: evidence/hunterx-certification-dossier.json)")
        if name == "dryrun-new-units":
            command.add_argument("--headed", action="store_true", help="run browser visibly to inspect form filling")
            command.add_argument("--pause", type=int, default=2, help="pause in seconds between actions in headed mode")
            command.add_argument("--out", type=Path, help="output directory for screenshots and reports")
        if name == "autonomous-run":
            command.add_argument("--live", action="store_true", help="enable live submission (requires ALLOW_LIVE_SUBMISSION=true)")
            command.add_argument("--limit", type=int, default=10, help="maximum applications to process in this run (default: 10)")
            command.add_argument("--min-score", type=float, default=65.0, help="minimum candidate match score threshold (default: 65.0)")
            command.add_argument("--profile", help="path to custom candidate profile YAML")
            command.add_argument("--headed", action="store_true", help="run browser in visible (headed) mode for inspection")
            command.add_argument("--pause", type=int, default=5, help="seconds to pause and inspect the filled form in headed mode (default: 5)")
            command.add_argument("--max-errors", type=int, default=3, help="maximum errors before stopping the cycle (default: 3)")
            command.add_argument("--autocorrect", action="store_true", help="run autocorrect post-run hook")
            command.add_argument("--report", choices=["daily", "weekly", "monthly"], help="generate a report after run")
    from app.cli_extension import register as register_extension
    from app.cli_improve import register as register_improve
    from app.cli_profile import register
    from app.cli_reports import register as register_reports
    from app.cli_vault import register as register_vault

    register(sub)
    register_vault(sub)
    register_improve(sub)
    register_extension(sub)
    register_reports(sub)
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None) or COMMANDS[args.command][0]
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
