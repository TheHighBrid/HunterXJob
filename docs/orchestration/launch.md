# HunterXJob Launch Guide — Crash-Proof 8 GB M1 2-Wave Rotation

Running all 4 agents concurrently crashed Mohamed's **8 GB RAM M1 MacBook Air** 3 times. Use this **2-wave rotation** instead: **max 2 lightweight cloud CLIs in Wave 1**, then **Helium solo in Wave 2**.

All 7 standardized files belong in `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/`:

- `MASTER_BOARD.md`
- `AGENT_1_KILO.md`
- `AGENT_2_OPENCODE.md`
- `AGENT_3_OLLAMA.md` *(optional / solo only — `OPTIONAL_PAUSED_8GB`)*
- `AGENT_4_HELIUM.md`
- `LAUNCH.md`
- `launch_info.sh`

*(If Drive exported spaced filenames such as `Master Board.md`, `launch_info.sh` detects them and prints one safe `mv` command without modifying anything automatically.)*

## Step 1 — Run One-Shot Local Discovery (Read-Only)

```sh
cd /Users/tyf12/Downloads/Repositories_Projects/HunterXJob
bash docs/orchestration/launch_info.sh
```

Verifies repo root, current branch, `HEAD @ dae21ec` presence, Track A worktree (`/Users/tyf12/Downloads/Repositories_Projects/HunterXJob-deepseek`), roadmap docs (`ROADMAP_STATUS.md`, `RECOVERY_CONTRACT.md`), optional `scripts/verify.sh`, all 7 orchestration files, installed CLIs (`kilo`, `opencode`, `ollama`, `antigravity`, `helium`), `ollama list` (`llama3.2:3b`), and `~/.config/kilo/kilo.jsonc`.

## Step 2 — Create Isolated Git Worktrees (Active Branches)

Branch explicitly from `feat/autonomous-v2-integration` so agents never overwrite each other's working tree:

```sh
cd /Users/tyf12/Downloads/Repositories_Projects/HunterXJob
git worktree add ../hxj-agent-1 -b orch/agent-1-backend feat/autonomous-v2-integration
git worktree add ../hxj-agent-2 -b orch/agent-2-adapters feat/autonomous-v2-integration
git worktree add ../hxj-agent-4 -b orch/agent-4-ui-docs feat/autonomous-v2-integration
# Optional (only if you ever run Agent 3 solo):
# git worktree add ../hxj-agent-3 -b orch/agent-3-tests-qa feat/autonomous-v2-integration
```

*(Reference Track A worktree already exists at `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob-deepseek` on branch `feat/track-a-portals-auth` @ `4a5f93e`.)*

## Step 3 — Crash-Proof 2-Wave Execution

### Wave 1 — Parallel Cloud CLIs (Low RAM, Max 2 Agents)

Before launching Wave 1, close heavy apps and stop Ollama:

```sh
ollama stop llama3.2:3b 2>/dev/null || true
# Also quit the Ollama app and Antigravity Helium. Do NOT run Chromium Playwright.
caffeinate -d
```

Open **two plain Terminal tabs** (no GUI IDE):

- **Tab 1 — Agent 1 (Kilo CLI / `nvidia-nemotron-3-ultra`, `orch/agent-1-backend`):**
  Read `docs/orchestration/MASTER_BOARD.md` and `docs/orchestration/AGENT_1_KILO.md`, then execute your assigned Track B + `DefectCluster.portal` slice and absorbed Track B tests (`v2/tests/test_track_b_autocorrect.py`, `v2/tests/test_track_b_reports.py`, `v2/tests/test_track_b_tailoring.py`) within your owned paths.
- **Tab 2 — Agent 2 (OpenCode CLI / `deepseek-v4.1-flash-1214`, `orch/agent-2-adapters`):**
  Read `docs/orchestration/MASTER_BOARD.md` and `docs/orchestration/AGENT_2_OPENCODE.md`, then execute your assigned Track A / `midnite` Ashby disconnect / Workday 303/403 slice and absorbed Track A tests (`v2/tests/test_track_a_*.py`, `v2/tests/fixtures/ats/`) within your owned paths.

### Sequential Verification Checkpoint (Between Wave 1 and Wave 2)

Pause **both** Wave 1 agents from generating before running tests, and run them **one at a time**:

```sh
cd /Users/tyf12/Downloads/Repositories_Projects/HunterXJob
pytest v2/tests/test_track_b_autocorrect.py v2/tests/test_track_b_reports.py v2/tests/test_track_b_tailoring.py
pytest v2/tests/test_track_a_board_extractors.py v2/tests/test_track_a_portal_auth.py v2/tests/test_track_a_wizards_and_discovery.py
pytest v2/tests/
./hunterx autonomous-run --limit 5 --min-score 75.0 --autocorrect --report daily
./hunterx report --period daily --format all
if [ -f scripts/verify.sh ]; then bash scripts/verify.sh; fi
```

### Wave 2 — Heavy GUI / Solo

Quit at least one (ideally both) Wave 1 Terminal CLIs, keep Ollama quit, then launch:

- **Agent 4 (Antigravity Helium — `Antigravity Helium`, `orch/agent-4-ui-docs`):** Run **solo** (or paired with at most 1 CLI agent).
  Read `docs/orchestration/MASTER_BOARD.md` and `docs/orchestration/AGENT_4_HELIUM.md`, then execute your assigned slice (`v2/reports/YYYY-MM-DD.{json,md,html}` viewer, challenger promotion dashboard, E2E checks, and `ROADMAP_STATUS.md` + `MASTER_BOARD.md` sync).

### Optional Solo Fallback — Agent 3 (Ollama / `llama3.2:3b`, `OPTIONAL_PAUSED_8GB`)

**Do NOT run in parallel on 8 GB M1.** Its tests are already reassigned to Agent 1 (Track B) and Agent 2 (Track A). Only run Agent 3 solo when Kilo, OpenCode, Antigravity Helium, and Chromium Playwright are **all closed**:

```sh
# After confirming Kilo, OpenCode, Helium, and Chromium are all closed:
# Point Ollama coder to docs/orchestration/AGENT_3_OLLAMA.md (context <= 4096, single file at a time)
```

## Optional 20-Minute Local Supervisor Check (Read-Only)

Add via `crontab -e`:

```sh
*/20 * * * * cd /Users/tyf12/Downloads/Repositories_Projects/HunterXJob && { date; git status --short; git log -n 5 --oneline; } >> docs/orchestration/supervisor_local.log 2>&1
```
