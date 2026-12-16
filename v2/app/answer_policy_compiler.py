"""Master Answer Policy Compiler and Runtime Engine.

Compiles, loads, and indexes the comprehensive HunterXJob
portable Answer Policy (v3.0) containing 140+ question families,
multilingual patterns (EN/FR), canonical answers, variant formats,
option equivalents, decision contracts, and safety guardrails.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app.question_catalog import _strip_accents, normalize_text

logger = logging.getLogger(__name__)

def _resolve_vault_path(filename: str) -> Path:
    candidates = [
        Path(__file__).resolve().parent.parent / "docs" / "Answers Vault" / filename,
        Path(__file__).resolve().parent.parent.parent / "docs" / "Answers Vault" / filename,
        Path.cwd() / "docs" / "Answers Vault" / filename,
        Path.cwd().parent / "docs" / "Answers Vault" / filename,
    ]
    for c in candidates:
        if c.is_file():
            return c
    return candidates[0]

DEFAULT_POLICY_PATH = _resolve_vault_path("HunterXJob_Master_Answer_Policy_v3.yaml")
DEFAULT_SEED_JSON_PATH = _resolve_vault_path("HunterXJob_Vault_Seed_POST_api_answers.json")


@dataclass(frozen=True)
class PolicyQuestionItem:
    key: str
    stage: int
    category: str
    questions: list[str]
    mode: str  # "auto", "review", "skip", "contextual"
    answer: str
    answer_variants: list[str] = field(default_factory=list)
    option_equivalents: list[str] = field(default_factory=list)
    condition: str | None = None
    sensitive: bool = False
    notes: str = ""
    compiled_patterns: list[re.Pattern[str]] = field(default_factory=list)


@dataclass
class MasterAnswerPolicy:
    schema_version: str
    project: str
    as_of: str
    decision_contract: dict[str, Any]
    targeting: dict[str, Any]
    profile_facts: dict[str, Any]
    items_by_key: dict[str, PolicyQuestionItem]
    items_list: list[PolicyQuestionItem]

    def get(self, key: str) -> PolicyQuestionItem | None:
        return self.items_by_key.get(key)

    def _exact_rank(self, item: PolicyQuestionItem, idx: int, normalized: str) -> tuple[int, float, int]:
        best: tuple[int, float, int] = (-1, 0.0, 0)
        for q in item.questions:
            q_norm = normalize_text(q)
            if q_norm and q_norm == normalized:
                rank = (3, float(len(q_norm)), -idx)
                if rank > best:
                    best = rank
        return best

    def _regex_rank(
        self, item: PolicyQuestionItem, idx: int, normalized: str, stripped_raw: str
    ) -> tuple[int, float, int]:
        best: tuple[int, float, int] = (-1, 0.0, 0)
        for pat in item.compiled_patterns:
            match = pat.search(stripped_raw) or pat.search(normalized)
            if match:
                rank = (2, float(len(match.group(0))), -idx)
                if rank > best:
                    best = rank
        return best

    def _fuzzy_rank(
        self, item: PolicyQuestionItem, idx: int, normalized: str, n_tokens: set[str]
    ) -> tuple[tuple[int, float, int], float]:
        best: tuple[int, float, int] = (-1, 0.0, 0)
        best_score = 0.0
        for q in item.questions:
            q_norm = normalize_text(q)
            if not q_norm:
                continue
            if len(q_norm) >= 6 and re.search(rf"(?<!\w){re.escape(q_norm)}(?!\w)", normalized):
                rank = (1, float(len(q_norm)), -idx)
                if rank > best:
                    best, best_score = rank, 90.0
            elif (
                len(normalized) >= 12
                and len(n_tokens) >= 2
                and re.search(rf"(?<!\w){re.escape(normalized)}(?!\w)", q_norm)
            ):
                rank = (1, float(len(normalized)), -idx)
                if rank > best:
                    best, best_score = rank, 90.0

            q_tokens = set(q_norm.split())
            if q_tokens and n_tokens and (len(n_tokens) >= 2 or len(q_tokens) == 1):
                union = q_tokens | n_tokens
                jaccard = len(q_tokens & n_tokens) / len(union) if union else 0.0
                if jaccard >= 0.70:
                    score = jaccard * 100.0
                    rank = (0, score, -idx)
                    if rank > best:
                        best, best_score = rank, score
        return best, best_score

    def find_match(self, question_text: str) -> tuple[PolicyQuestionItem | None, float]:
        """Find the best matching PolicyQuestionItem for the given question text.

        Ranks exact normalized equality > longest compiled regex match >
        bounded phrase containment > high token Jaccard similarity.
        Returns (matched_item, score).
        """
        normalized = normalize_text(question_text)
        if not normalized:
            return None, 0.0
        stripped_raw = _strip_accents(question_text)
        n_tokens = set(normalized.split())

        best_item: PolicyQuestionItem | None = None
        best_rank: tuple[int, float, int] = (-1, 0.0, 0)
        best_score = 0.0

        for idx, item in enumerate(self.items_list):
            candidates = (
                (self._exact_rank(item, idx, normalized), 100.0),
                (self._regex_rank(item, idx, normalized, stripped_raw), 100.0),
                self._fuzzy_rank(item, idx, normalized, n_tokens),
            )
            for rank, score in candidates:
                if rank > best_rank:
                    best_rank = rank
                    best_score = score
                    best_item = item

        if best_item is not None and best_score >= 70.0:
            return best_item, best_score
        return None, 0.0


_POLICY_CACHE: MasterAnswerPolicy | None = None


def _compile_pattern_from_phrase(phrase: str) -> re.Pattern[str]:
    """Turn a question phrase into an accent-insensitive, boundary-aware regex."""
    cleaned = _strip_accents(phrase).strip("? .!")
    tokens = cleaned.split()
    if not tokens:
        raise ValueError("empty phrase")
    body = r"\s+".join(re.escape(tok) for tok in tokens)
    pattern_str = r"(?<!\w)" + body + r"(?!\w)"
    return re.compile(pattern_str, re.IGNORECASE)


def _build_policy_item(entry: dict[str, Any]) -> PolicyQuestionItem | None:
    key = str(entry.get("key") or "").strip()
    if not key:
        return None

    raw_questions = [str(q).strip() for q in (entry.get("questions") or []) if str(q).strip()]
    compiled: list[re.Pattern[str]] = []
    for q in raw_questions:
        try:
            compiled.append(_compile_pattern_from_phrase(q))
        except (re.error, ValueError) as exc:
            logger.debug("Failed compiling pattern for %r: %s", q, exc)

    try:
        stage = int(entry.get("stage") or 1)
    except (TypeError, ValueError):
        stage = 1

    raw_cond = entry.get("condition")
    return PolicyQuestionItem(
        key=key,
        stage=stage,
        category=str(entry.get("category") or "general").strip() or "general",
        questions=raw_questions,
        mode=str(entry.get("mode") or "auto").strip().lower() or "auto",
        answer=str(entry.get("answer") or "").strip(),
        answer_variants=[str(v).strip() for v in (entry.get("answer_variants") or []) if str(v).strip()],
        option_equivalents=[str(o).strip() for o in (entry.get("option_equivalents") or []) if str(o).strip()],
        condition=str(raw_cond).strip() if raw_cond not in (None, "") else None,
        sensitive=bool(entry.get("sensitive")),
        notes=str(entry.get("notes") or "").strip(),
        compiled_patterns=compiled,
    )


def load_master_policy(path: Path | str | None = None, *, force_reload: bool = False) -> MasterAnswerPolicy:
    """Load and compile MasterAnswerPolicy from YAML file."""
    global _POLICY_CACHE
    if _POLICY_CACHE is not None and not force_reload and path is None:
        return _POLICY_CACHE

    target_path = Path(path) if path else DEFAULT_POLICY_PATH
    if not target_path.is_file() and path is None:
        target_path = _resolve_vault_path("HunterXJob_Master_Answer_Policy_v3.yaml")
    if target_path.is_symlink():
        raise ValueError(f"Master Answer Policy path cannot be a symlink: {target_path}")
    if not target_path.is_file():
        raise FileNotFoundError(f"Master Answer Policy YAML not found at {target_path}")

    raw = yaml.safe_load(target_path.read_text(encoding="utf-8"))
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError(f"Master Answer Policy YAML must be a mapping, got {type(raw).__name__}")

    question_bank = raw.get("question_bank") or []
    if not isinstance(question_bank, list):
        raise ValueError("Master Answer Policy 'question_bank' must be a list")

    items_by_key: dict[str, PolicyQuestionItem] = {}
    items_list: list[PolicyQuestionItem] = []

    for entry in question_bank:
        if not isinstance(entry, dict):
            continue
        item = _build_policy_item(entry)
        if item is None:
            continue
        items_by_key[item.key] = item
        items_list.append(item)

    decision_contract = raw.get("decision_contract")
    targeting = raw.get("targeting")
    profile_facts = raw.get("profile_facts")

    policy = MasterAnswerPolicy(
        schema_version=str(raw.get("schema_version") or "3.0"),
        project=str(raw.get("project") or "HunterXJob"),
        as_of=str(raw.get("as_of") or "2026-10-27"),
        decision_contract=decision_contract if isinstance(decision_contract, dict) else {},
        targeting=targeting if isinstance(targeting, dict) else {},
        profile_facts=profile_facts if isinstance(profile_facts, dict) else {},
        items_by_key=items_by_key,
        items_list=items_list,
    )

    if path is None:
        _POLICY_CACHE = policy

    logger.info("Compiled MasterAnswerPolicy v%s with %d question items", policy.schema_version, len(items_list))
    return policy


def get_seed_records(json_path: Path | str | None = None) -> list[dict[str, Any]]:
    """Load user seed records from JSON file."""
    import json

    target = Path(json_path) if json_path else DEFAULT_SEED_JSON_PATH
    if not target.is_file() and json_path is None:
        target = _resolve_vault_path("HunterXJob_Vault_Seed_POST_api_answers.json")
    if target.is_symlink():
        raise ValueError(f"Seed records path cannot be a symlink: {target}")
    if not target.is_file():
        return []

    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        return []
    return [row for row in data if isinstance(row, dict)]
