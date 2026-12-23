#!/usr/bin/env bash
# Read-only local discovery & orchestration audit script for HunterXJob
# Host: Mohamed's MacBook Air M1 (8 GB RAM)
# Safe: Never modifies files, switches branches, or kills processes.

set -u

DEFAULT_REPO="/Users/tyf12/Downloads/Repositories_Projects/HunterXJob"
WORKTREE_TRACK_A="/Users/tyf12/Downloads/Repositories_Projects/HunterXJob-deepseek"
BASE_BRANCH="feat/autonomous-v2-integration"
EXPECTED_HEAD="dae21ec"
OLLAMA_MODEL="llama3.2:3b"
KILO_CONFIG="$HOME/.config/kilo/kilo.jsonc"

if [ -d "$DEFAULT_REPO" ]; then
  REPO_ROOT="$DEFAULT_REPO"
elif git rev-parse --show-toplevel >/dev/null 2>&1; then
  REPO_ROOT="$(git rev-parse --show-toplevel)"
else
  REPO_ROOT="$PWD"
fi

ORCH_DIR="$REPO_ROOT/docs/orchestration"

echo "================================================================"
echo " HunterXJob Orchestration — Read-Only Local Discovery"
echo "================================================================"
echo "REPO_ROOT        : $REPO_ROOT"
echo "ORCH_DIR         : $ORCH_DIR"
echo "WORKTREE_TRACK_A : $WORKTREE_TRACK_A"
echo "BASE_BRANCH      : $BASE_BRANCH"
echo "EXPECTED_HEAD    : $EXPECTED_HEAD"
echo

if [ ! -d "$REPO_ROOT" ]; then
  echo "[ERROR] Repo directory not found: $REPO_ROOT"
  exit 1
fi

echo "--- Git Status & Head Check ---"
CURRENT_BRANCH="$(git -C "$REPO_ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null || echo 'UNKNOWN')"
HEAD_SHA="$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo 'UNKNOWN')"
echo "Current branch   : $CURRENT_BRANCH"
echo "Current HEAD     : $HEAD_SHA"
git -C "$REPO_ROOT" log -n 1 --oneline 2>/dev/null || echo "[WARN] Could not read latest commit"

if git -C "$REPO_ROOT" cat-file -e "${EXPECTED_HEAD}^{commit}" 2>/dev/null; then
  echo "[OK] Commit $EXPECTED_HEAD exists in repo:"
  git -C "$REPO_ROOT" log -n 1 --oneline "$EXPECTED_HEAD"
else
  echo "[WARN] Commit $EXPECTED_HEAD not found in local git history"
fi

if git -C "$REPO_ROOT" show-ref --verify --quiet "refs/heads/$BASE_BRANCH"; then
  echo "[OK] Branch exists: $BASE_BRANCH"
else
  echo "[WARN] Branch missing locally: $BASE_BRANCH"
fi

echo "Worktrees:"
git -C "$REPO_ROOT" worktree list 2>/dev/null || echo "[WARN] git worktree list unavailable"

if [ -d "$WORKTREE_TRACK_A" ]; then
  TA_BRANCH="$(git -C "$WORKTREE_TRACK_A" rev-parse --abbrev-ref HEAD 2>/dev/null || echo 'UNKNOWN')"
  TA_SHA="$(git -C "$WORKTREE_TRACK_A" rev-parse --short HEAD 2>/dev/null || echo 'UNKNOWN')"
  echo "[OK] Track A worktree found: $WORKTREE_TRACK_A ($TA_BRANCH @ $TA_SHA)"
else
  echo "[WARN] Track A worktree not found: $WORKTREE_TRACK_A"
fi
echo

echo "--- Roadmap Docs & Helper Scripts ---"
for doc in "ROADMAP_STATUS.md" "RECOVERY_CONTRACT.md"; do
  if [ -f "$REPO_ROOT/$doc" ]; then
    echo "[OK] Found: $REPO_ROOT/$doc"
  elif [ -f "$REPO_ROOT/docs/$doc" ]; then
    echo "[OK] Found: $REPO_ROOT/docs/$doc"
  else
    echo "[WARN] Not found at root or docs/: $doc"
  fi
done

if [ -f "$REPO_ROOT/scripts/verify.sh" ]; then
  echo "[OK] scripts/verify.sh exists"
else
  echo "[INFO] scripts/verify.sh not present — use pytest v2/tests/ and ./hunterx"
fi

if [ -x "$REPO_ROOT/hunterx" ] || [ -f "$REPO_ROOT/hunterx" ]; then
  echo "[OK] ./hunterx present"
else
  echo "[WARN] ./hunterx not found at repo root"
fi
echo

echo "--- Orchestration File Audit ($ORCH_DIR) ---"
MV_CMDS=()
check_orch_file() {
  local canonical="$1"
  local spaced="$2"
  if [ -f "$ORCH_DIR/$canonical" ]; then
    echo "[OK]   $canonical"
  elif [ -n "$spaced" ] && [ -f "$ORCH_DIR/$spaced" ]; then
    echo "[WARN] Found Drive-exported name '$spaced' instead of '$canonical'"
    MV_CMDS+=("mv \"$ORCH_DIR/$spaced\" \"$ORCH_DIR/$canonical\"")
  else
    echo "[MISS] $canonical"
  fi
}

check_orch_file "MASTER_BOARD.md" "Master Board.md"
check_orch_file "AGENT_1_KILO.md" "Agent 1 Kilo.md"
check_orch_file "AGENT_2_OPENCODE.md" "Agent 2 OpenCode.md"
check_orch_file "AGENT_3_OLLAMA.md" "Agent 3 Ollama.md"
check_orch_file "AGENT_4_HELIUM.md" "Agent 4 Helium.md"
check_orch_file "LAUNCH.md" "Launch.md"
check_orch_file "launch_info.sh" ""

if [ "${#MV_CMDS[@]}" -gt 0 ]; then
  echo
  echo "Suggested safe rename command (run manually if you want standardized names):"
  for idx in "${!MV_CMDS[@]}"; do
    if [ "$idx" -gt 0 ]; then printf ' && '; fi
    printf '%s' "${MV_CMDS[$idx]}"
  done
  echo
fi
echo

echo "--- Installed CLIs & Config ---"
for cmd in kilo opencode ollama antigravity helium pytest python3; do
  if command -v "$cmd" >/dev/null 2>&1; then
    echo "[OK]   $cmd -> $(command -v "$cmd")"
  else
    echo "[MISS] $cmd"
  fi
done

if command -v ollama >/dev/null 2>&1; then
  echo
  echo "Ollama models:"
  ollama list 2>/dev/null || echo "[WARN] Could not query ollama list (is Ollama running?)"
  if ollama list 2>/dev/null | awk '{print $1}' | grep -Eq "^${OLLAMA_MODEL}($|:)"; then
    echo "[OK] Required Ollama model present: $OLLAMA_MODEL"
  else
    echo "[WARN] Required Ollama model not found in ollama list: $OLLAMA_MODEL"
  fi
fi

echo
if [ -f "$KILO_CONFIG" ]; then
  echo "[OK] Codacy/Kilo config present: $KILO_CONFIG"
else
  echo "[WARN] Codacy/Kilo config missing: $KILO_CONFIG"
fi
echo

echo "--- Copy-Ready One-Line Agent Pointers ---"
echo "Agent 1 (Kilo CLI / nvidia-nemotron-3-ultra):"
echo "  Read docs/orchestration/MASTER_BOARD.md and docs/orchestration/AGENT_1_KILO.md, then execute your assigned slice autonomously within your owned paths."
echo "Agent 2 (OpenCode CLI / deepseek-v4.1-flash-1214):"
echo "  Read docs/orchestration/MASTER_BOARD.md and docs/orchestration/AGENT_2_OPENCODE.md, then execute your assigned slice autonomously within your owned paths."
echo "Agent 3 (Ollama / llama3.2:3b — 8 GB M1, context <= 4096, no concurrent Playwright):"
echo "  Read docs/orchestration/MASTER_BOARD.md and docs/orchestration/AGENT_3_OLLAMA.md, then execute only the first small assigned task within your owned paths."
echo "Agent 4 (Antigravity Helium):"
echo "  Read docs/orchestration/MASTER_BOARD.md and docs/orchestration/AGENT_4_HELIUM.md, then execute your assigned slice autonomously within your owned paths."
echo
echo "=== Discovery complete (read-only) ==="