"""``./hunterx vault ...`` maintenance and seed commands."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.answer_vault import ALWAYS_HIGH_SENSITIVITY, SENSITIVE_KEYS, _canonical_key
from app.models import AnswerPolicy
from app.vault_store import seed_answer_vault_from_policy, upsert_answer

_HIGH_SENSITIVITY_LEVELS = frozenset({"high", "critical"})


def _is_sensitive_entry(
    *,
    key: str,
    sensitive: bool = False,
    sensitivity_level: str | None = None,
) -> bool:
    canon = _canonical_key(key or "")
    level = (sensitivity_level or "").strip().lower()
    return bool(
        sensitive
        or level in _HIGH_SENSITIVITY_LEVELS
        or canon in SENSITIVE_KEYS
        or canon in ALWAYS_HIGH_SENSITIVITY
    )


def _display_value(
    *,
    key: str,
    value: str,
    sensitive: bool = False,
    sensitivity_level: str | None = None,
    show_sensitive: bool = False,
) -> str:
    if not show_sensitive and _is_sensitive_entry(key=key, sensitive=sensitive, sensitivity_level=sensitivity_level):
        return "[REDACTED]"
    return value


@contextmanager
def _session() -> Iterator[Session]:
    from app.db import SessionLocal, init_db

    init_db()
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _print(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _cmd_vault_seed(args: argparse.Namespace) -> int:
    """Preview or seed Answer Vault records from JSON seed and Master Policy."""
    from app.answer_policy_compiler import get_seed_records, load_master_policy

    seed_records = get_seed_records()
    policy = load_master_policy()
    auto_items = [item for item in policy.items_list if item.mode == "auto" and item.answer]

    if not args.apply:
        show_sensitive = bool(getattr(args, "show_sensitive", False))
        print("=== ANSWER VAULT SEED PREVIEW ===")
        print(f"Direct user JSON seed records: {len(seed_records)}")
        for rec in seed_records:
            rec_key = str(rec.get("key") or "")
            rec_val = _display_value(
                key=rec_key,
                value=str(rec.get("value") or ""),
                sensitive=bool(rec.get("sensitive", False)),
                sensitivity_level=rec.get("sensitivity_level"),
                show_sensitive=show_sensitive,
            )
            print(f"  [JSON] {rec.get('scope', 'global')}:{rec_key} = {rec_val}")
        print(f"\nMaster Answer Policy auto-answers: {len(auto_items)}")
        for it in auto_items[:15]:
            it_val = _display_value(
                key=it.key,
                value=str(it.answer),
                sensitive=bool(it.sensitive),
                show_sensitive=show_sensitive,
            )
            print(f"  [POLICY] {it.key} = {it_val} (variants: {len(it.answer_variants)})")
        if len(auto_items) > 15:
            print(f"  ... and {len(auto_items) - 15} more policy auto-answers")
        print("\nPass --apply to write these answers into the active HunterXJob database.")
        return 0

    with _session() as db:
        res = seed_answer_vault_from_policy(
            db,
            force=args.force,
            include_master_policy=not args.json_only,
        )
        print(f"SUCCESS: Seeded {res['total']} answers into database.")
        print(f"  - Direct user JSON answers: {res['json_seeded']}")
        print(f"  - Master policy auto answers: {res['policy_seeded']}")
    return 0


def _cmd_vault_list(args: argparse.Namespace) -> int:
    """List all answers currently stored in the database."""
    show_sensitive = bool(getattr(args, "show_sensitive", False))
    with _session() as db:
        query = select(AnswerPolicy).order_by(AnswerPolicy.key.asc())
        if args.scope:
            query = query.where(AnswerPolicy.scope == args.scope)
        rows = db.execute(query).scalars().all()
        data = [
            {
                "key": r.key,
                "value": _display_value(
                    key=r.key,
                    value=r.value,
                    sensitive=bool(r.sensitive),
                    sensitivity_level=r.sensitivity_level,
                    show_sensitive=show_sensitive,
                ),
                "scope": r.scope,
                "source": r.source,
                "confidence": r.confidence,
                "sensitive": r.sensitive,
                "note": r.note,
            }
            for r in rows
        ]
        _print(data)
        print(f"Total stored answer policies: {len(data)}", file=sys.stderr)
    return 0


def _cmd_vault_get(args: argparse.Namespace) -> int:
    """Retrieve an answer record by key and scope."""
    show_sensitive = bool(getattr(args, "show_sensitive", False))
    with _session() as db:
        row = db.execute(
            select(AnswerPolicy).where(AnswerPolicy.key == args.key, AnswerPolicy.scope == args.scope)
        ).scalar_one_or_none()
        if row is None:
            print(f"Answer for {args.scope}:{args.key} not found.", file=sys.stderr)
            return 1
        _print({
            "key": row.key,
            "value": _display_value(
                key=row.key,
                value=row.value,
                sensitive=bool(row.sensitive),
                sensitivity_level=row.sensitivity_level,
                show_sensitive=show_sensitive,
            ),
            "scope": row.scope,
            "source": row.source,
            "confidence": row.confidence,
            "sensitive": row.sensitive,
            "note": row.note,
        })
    return 0


def _cmd_vault_set(args: argparse.Namespace) -> int:
    """Upsert an answer policy."""
    with _session() as db:
        try:
            row = upsert_answer(
                db,
                key=args.key,
                value=args.value,
                source=args.source,
                scope=args.scope,
                confidence=args.confidence,
                sensitive=args.sensitive,
                note=args.note,
                # --- v7 fields ---
                version=getattr(args, "version", None),
                verification_date=getattr(args, "verification_date", None),
                expires_at=getattr(args, "expires_at", None),
                sensitivity_level=getattr(args, "sensitivity_level", None),
                source_fact_ids=getattr(args, "source_fact_ids", None),
                en_label=getattr(args, "en_label", None),
                fr_label=getattr(args, "fr_label", None),
                value_type=getattr(args, "value_type", None),
            )
        except (ValueError, TypeError) as exc:
            print(f"Invalid answer policy parameter: {exc}", file=sys.stderr)
            return 1
        shown = _display_value(
            key=row.key,
            value=row.value,
            sensitive=bool(row.sensitive),
            sensitivity_level=row.sensitivity_level,
            show_sensitive=False,
        )
        print(f"Saved: {row.scope}:{row.key} = {shown}")
    return 0


def register(subparsers: argparse._SubParsersAction) -> None:
    vault_parser = subparsers.add_parser("vault", help="Answer Vault management and policy seeding")
    v_sub = vault_parser.add_subparsers(dest="vault_subcommand", required=True)

    # vault seed
    p_seed = v_sub.add_parser("seed", help="preview or apply seed answers from HunterXJob vault docs")
    p_seed.add_argument("--apply", action="store_true", help="write seed answers into the active database")
    p_seed.add_argument("--force", action="store_true", help="overwrite existing answers with same key/scope")
    p_seed.add_argument("--json-only", action="store_true", help="seed only user JSON file, skip master YAML")
    p_seed.add_argument("--show-sensitive", action="store_true", help="show unmasked sensitive values in preview")
    p_seed.set_defaults(handler=_cmd_vault_seed)

    # vault list
    p_list = v_sub.add_parser("list", help="list all answers stored in the database")
    p_list.add_argument("--scope", default=None, help="filter by scope (e.g. global)")
    p_list.add_argument("--show-sensitive", action="store_true", help="show unmasked sensitive values")
    p_list.set_defaults(handler=_cmd_vault_list)

    # vault get
    p_get = v_sub.add_parser("get", help="get an answer record by key")
    p_get.add_argument("key", help="canonical key")
    p_get.add_argument("--scope", default="global", help="scope (default: global)")
    p_get.add_argument("--show-sensitive", action="store_true", help="show unmasked sensitive value")
    p_get.set_defaults(handler=_cmd_vault_get)

    # vault set
    p_set = v_sub.add_parser("set", help="set or update an answer policy")
    p_set.add_argument("key", help="canonical key")
    p_set.add_argument("value", help="answer value")
    p_set.add_argument("--scope", default="global", help="scope (default: global)")
    p_set.add_argument("--source", default="user", help="source (user, policy, etc.)")
    p_set.add_argument("--confidence", type=float, default=1.0, help="confidence (default: 1.0)")
    p_set.add_argument("--sensitive", action="store_true", help="mark answer as sensitive")
    p_set.add_argument("--note", default="", help="context note")
    # --- v7 fields ---
    p_set.add_argument("--version", type=int, default=None, help="schema/rule version of this answer")
    p_set.add_argument("--verification-date", default=None, help="date last verified (ISO-8601)")
    p_set.add_argument("--expires-at", default=None, help="expiry date (ISO-8601)")
    p_set.add_argument("--sensitivity-level", default=None, help="low|medium|high|critical")
    p_set.add_argument("--source-fact-ids", default=None, help="comma-separated source fact IDs")
    p_set.add_argument("--en-label", default=None, help="English display label")
    p_set.add_argument("--fr-label", default=None, help="French display label")
    p_set.add_argument("--value-type", default=None, help="text|boolean|number|date|file|enum|multiselect")
    p_set.set_defaults(handler=_cmd_vault_set)
