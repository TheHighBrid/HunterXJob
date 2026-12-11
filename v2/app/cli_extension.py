"""CLI commands for the HunterXJob portable extension."""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import zipfile
from pathlib import Path

_HIGH_SENSITIVITY_LEVELS = frozenset({"high", "critical"})


def _atomic_write_text(target: Path, content: str, *, mode: int = 0o600) -> None:
    if target.is_symlink() or target.parent.is_symlink():
        raise ValueError(f"Refusing symlinked extension output path: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _sync_extension_data(
    db_path: Path | None = None,
    *,
    ext_dir: Path | None = None,
    include_sensitive: bool = False,
) -> dict[str, int]:
    from sqlalchemy.orm import sessionmaker

    from app.answer_vault import SENSITIVE_KEYS
    from app.db import SessionLocal, make_engine
    from app.models import AnswerPolicy
    from app.profile import verified_profile

    target_ext_dir = ext_dir or (Path(__file__).resolve().parent.parent.parent / "extension")
    if target_ext_dir.is_symlink():
        raise ValueError(f"Refusing symlinked extension directory: {target_ext_dir}")
    ext_data_dir = target_ext_dir / "data"
    if ext_data_dir.is_symlink():
        raise ValueError(f"Refusing symlinked extension data directory: {ext_data_dir}")

    scoped_engine = None
    if db_path is not None:
        db_candidate = Path(db_path)
        if db_candidate.is_symlink():
            raise ValueError(f"Refusing symlinked database path: {db_candidate}")
        scoped_engine = make_engine(f"sqlite:///{db_candidate.resolve()}")
        db = sessionmaker(bind=scoped_engine, autoflush=False, autocommit=False, expire_on_commit=False)()
    else:
        db = SessionLocal()

    try:
        vp = verified_profile(db)
        policies = db.query(AnswerPolicy).all()

        profile_data = {
            "contact": vp.contact,
            "full_name": vp.full_name,
            "facts": [{"category": f.category, "data": f.data} for f in vp.facts],
        }

        vault_data: dict[str, dict[str, object]] = {}
        skipped_sensitive = 0
        for p in policies:
            sensitivity_level = (getattr(p, "sensitivity_level", None) or "").strip().lower()
            is_sensitive = bool(
                p.sensitive
                or sensitivity_level in _HIGH_SENSITIVITY_LEVELS
                or (p.key or "").strip().lower() in SENSITIVE_KEYS
            )
            if is_sensitive and not include_sensitive:
                skipped_sensitive += 1
                continue
            vault_data[p.key] = {
                "value": p.value,
                "scope": p.scope,
                "confidence": p.confidence,
                "sensitive": bool(p.sensitive),
                "note": p.note,
            }

        ext_data_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(
            ext_data_dir / "default_profile.json",
            json.dumps(profile_data, indent=2, ensure_ascii=False),
            mode=0o600,
        )
        _atomic_write_text(
            ext_data_dir / "default_vault.json",
            json.dumps(vault_data, indent=2, ensure_ascii=False),
            mode=0o600,
        )
        print(
            f"✓ Synchronized {len(profile_data['facts'])} facts and {len(vault_data)} policies "
            f"(skipped {skipped_sensitive} sensitive) to extension/data/"
        )
        return {
            "facts": len(profile_data["facts"]),
            "policies": len(vault_data),
            "skipped_sensitive": skipped_sensitive,
        }
    finally:
        db.close()
        if scoped_engine is not None:
            scoped_engine.dispose()


def _build_extension_zip(
    *,
    ext_dir: Path | None = None,
    releases_dir: Path | None = None,
    include_profile: bool = False,
) -> Path:
    repo_root = Path(__file__).resolve().parent.parent.parent
    target_ext_dir = ext_dir or (repo_root / "extension")
    target_releases_dir = releases_dir or (repo_root / "releases")

    if target_ext_dir.is_symlink():
        raise ValueError(f"Refusing symlinked extension directory: {target_ext_dir}")
    if target_releases_dir.is_symlink():
        raise ValueError(f"Refusing symlinked releases directory: {target_releases_dir}")
    target_releases_dir.mkdir(parents=True, exist_ok=True)

    zip_path = target_releases_dir / "HunterXJob-Extension-v1.0.0.zip"
    if zip_path.is_symlink():
        raise ValueError(f"Refusing symlinked extension archive path: {zip_path}")

    ext_root = target_ext_dir.resolve()
    fd, tmp_name = tempfile.mkstemp(prefix=".HunterXJob-Extension-", suffix=".zip", dir=str(target_releases_dir))
    os.close(fd)
    tmp_zip = Path(tmp_name)
    try:
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zipf:
            for file in sorted(target_ext_dir.rglob("*")):
                if file.is_symlink() or not file.is_file():
                    continue
                arcname = file.relative_to(target_ext_dir)
                if any(part.startswith(".") for part in arcname.parts):
                    continue
                if not include_profile and arcname.as_posix() == "data/default_profile.json":
                    continue
                if not file.resolve().is_relative_to(ext_root):
                    continue
                zipf.write(file, arcname)
        os.chmod(tmp_zip, 0o600 if include_profile else 0o644)
        os.replace(tmp_zip, zip_path)
    except Exception:
        tmp_zip.unlink(missing_ok=True)
        raise
    return zip_path


def _cmd_extension_sync(args: argparse.Namespace) -> int:
    raw_db = getattr(args, "db_path", None)
    _sync_extension_data(
        db_path=Path(raw_db) if raw_db else None,
        include_sensitive=bool(getattr(args, "include_sensitive", False)),
    )
    return 0


def _cmd_extension_build(args: argparse.Namespace) -> int:
    raw_db = getattr(args, "db_path", None)
    _sync_extension_data(
        db_path=Path(raw_db) if raw_db else None,
        include_sensitive=bool(getattr(args, "include_sensitive", False)),
    )
    zip_path = _build_extension_zip(
        include_profile=bool(getattr(args, "include_profile", False)),
    )
    print(f"✓ Packaged portable extension: {zip_path} ({zip_path.stat().st_size} bytes)")
    return 0


def _cmd_extension_info(args: argparse.Namespace) -> int:
    repo_root = Path(__file__).resolve().parent.parent.parent
    ext_dir = repo_root / "extension"
    print("=================================================================")
    print("  HUNTERXJOB PORTABLE AUTOFILL EXTENSION & IN-PAGE COMPANION")
    print("=================================================================")
    print(f"Extension Directory: {ext_dir}")
    print("\nHow to install in Google Chrome / Brave / Microsoft Edge / Arc:")
    print("  1. Open your browser and navigate to chrome://extensions (or edge://extensions)")
    print("  2. Enable 'Developer mode' toggle in the top right")
    print("  3. Click 'Load unpacked' and select the directory:")
    print(f"     {ext_dir}")
    print("  4. The HunterXJob icon ⚡ will appear in your browser toolbar!")
    print("\nHow to autofill on job boards (Indeed, LinkedIn, GC Jobs, Workday):")
    print("  - When on any job application page or modal, press:")
    print("      Alt + Shift + F  (or Option + Shift + F on Mac)")
    print("    to instantly fill all detected fields with your verified facts.")
    print("  - Review the filled fields highlighted on screen, or click 'Review' in")
    print("    the floating in-page HUD before clicking Submit.")
    print("=================================================================")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("extension", help="HunterXJob portable browser extension manager")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_sync = sub.add_parser("sync", help="sync latest SQLite facts and vault policies into the extension")
    p_sync.add_argument("--db-path", default=None, help="optional SQLite database path")
    p_sync.add_argument("--include-sensitive", action="store_true", help="include sensitive answer policies in default_vault.json")
    p_sync.set_defaults(handler=_cmd_extension_sync)

    p_build = sub.add_parser("build", help="bundle and package extension into releases/HunterXJob-Extension-v1.0.0.zip")
    p_build.add_argument("--db-path", default=None, help="optional SQLite database path")
    p_build.add_argument("--include-sensitive", action="store_true", help="include sensitive answer policies in default_vault.json")
    p_build.add_argument("--include-profile", action="store_true", help="include data/default_profile.json in the packaged zip")
    p_build.set_defaults(handler=_cmd_extension_build)

    p_info = sub.add_parser("info", help="display installation and keyboard shortcut usage instructions")
    p_info.set_defaults(handler=_cmd_extension_info)
