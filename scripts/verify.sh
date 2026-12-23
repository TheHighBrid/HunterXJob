#!/usr/bin/env bash
# Focused verification helper for the v2 execution-safety/adapters work.
# Usage: bash scripts/verify.sh [fast|backend]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
V2_DIR="$ROOT_DIR/v2"
BACKEND_DIR="$ROOT_DIR/backend"
MODE="${1:-fast}"

resolve_python() {
  if [[ -n "${PYTHON_BIN:-}" && -x "${PYTHON_BIN}" ]]; then
    printf '%s\n' "${PYTHON_BIN}"
    return 0
  fi
  for candidate in \
    "$ROOT_DIR/.venv/bin/python" \
    "$V2_DIR/.venv/bin/python" \
    "$BACKEND_DIR/.venv/bin/python" \
    "$(command -v python3.12 || true)" \
    "$(command -v python3 || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  echo "No Python interpreter found. Set PYTHON_BIN." >&2
  return 1
}

PYTHON="$(resolve_python)"

FAST_TESTS=(
  tests/test_agent2_execution_boundaries.py
  tests/test_safety_runtime.py
  tests/test_evidence_reconciliation.py
  tests/test_answer_vault.py
  tests/test_m01_m03_contracts.py
  tests/test_ats_forms.py
  tests/test_platform_expansion.py
)

BACKEND_TESTS=(
  "${FAST_TESTS[@]}"
  tests/test_cycle_scheduler_review_safety.py
  tests/test_ats_catalog.py
  tests/test_human_intervention.py
  tests/test_discovery_dedup.py
)

RUFF_TARGETS=(
  v2/app/answer_policy_classifier.py
  v2/app/confirmation_evidence.py
  v2/app/duplicate_prevention.py
  v2/app/execution_controls.py
  v2/app/one_time_approval.py
  v2/app/selector_health.py
  v2/app/session_continuity.py
  v2/tests/test_agent2_execution_boundaries.py
)

compile_targets() {
  echo "==> compileall (v2/app, v2/tests)"
  (cd "$V2_DIR" && "$PYTHON" -m compileall -q app tests)
  if [[ "$MODE" == "backend" && -d "$BACKEND_DIR/app" ]]; then
    echo "==> compileall (backend/app)"
    (cd "$BACKEND_DIR" && "$PYTHON" -m compileall -q app)
  fi
}

run_tests() {
  local label="$1"
  shift
  echo "==> pytest ${label}"
  (cd "$V2_DIR" && "$PYTHON" -m pytest -q "$@")
}

case "$MODE" in
  fast)
    compile_targets
    if "$PYTHON" -m ruff --version >/dev/null 2>&1; then
      echo "==> ruff (changed execution-boundary files)"
      (cd "$ROOT_DIR" && "$PYTHON" -m ruff check "${RUFF_TARGETS[@]}")
    fi
    run_tests "fast safety/adapter/policy suite" "${FAST_TESTS[@]}"
    ;;
  backend)
    compile_targets
    if "$PYTHON" -m ruff --version >/dev/null 2>&1; then
      echo "==> ruff (changed execution-boundary files)"
      (cd "$ROOT_DIR" && "$PYTHON" -m ruff check "${RUFF_TARGETS[@]}")
    fi
    run_tests "backend safety/adapter/policy suite" "${BACKEND_TESTS[@]}"
    ;;
  *)
    echo "Usage: bash scripts/verify.sh [fast|backend]" >&2
    exit 2
    ;;
esac

echo "verify (${MODE}) passed"
