# HunterXJob — Orchestration Master Board (8 GB M1 — Live Dec 23 Status)

**Single Source of Truth.** Running all 4 agents concurrently crashed Mohamed's 8 GB M1 MacBook Air 3 times. Follow the active **2-wave rotation** below and never run Chromium Playwright concurrently with Ollama. Every agent MUST read this file before starting a task, stay strictly inside its assigned ownership paths, commit atomically on its own branch/worktree, and update only its own status row.

## 1. Repository Anchor (Verified from Dec 15–23, 2026 Logs & Drive)

- **Mac Host:** Mohamed's MacBook Air M1 (**8 GB RAM** — strict concurrency limits mandatory)
- **Primary Repo Path:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob`
- **Orchestration Folder:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration`
- **Secondary Worktree (Track A):** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob-deepseek` (branch `feat/track-a-portals-auth`)
- **GitHub Remote:** `TheHighBrid/HunterXJob` (tracking issue `#9`)
- **Base / Integration Branch:** `feat/autonomous-v2-integration`
- **Current HEAD (User-Confirmed 2026-12-22):** `dae21ec` *(commit title/stats not yet verified locally — do not fabricate)*
- **Prior Verified Commits (Dec 15–17, 2026 logs):**
  - `main` @ `bb9c2db` — `feat(track-b): ATS keyword tailoring, autocorrect loop, follow-up dedup, daily/weekly/monthly reports` (11 files, +3,424 lines)
  - `feat/track-a-portals-auth` @ `4a5f93e` — `feat(track-a): portal auth, Indeed/LinkedIn/Glassdoor/Agora extractors, bank/gov discovery, wizard audits` (28 files, +6,340 / -32 lines)
- **Roadmap / Blueprint Docs:**
  - Repo docs (check at root or `docs/`): `ROADMAP_STATUS.md` (updated 2026-10-28; 597/597 passing in `v2/tests/` at Oct 28 baseline) and `RECOVERY_CONTRACT.md`
  - Drive coordination docs: `JT5_MULTI_AGENT_COORDINATION_BLUEPRINT.md`, `Neon Candidature Blueprint — Fidelis Audit & HunterXJob 5-Bot Execution Plan`
- **Codacy MCP:** Configured in `~/.config/kilo/kilo.jsonc` (`npx -y @codacy/codacy-mcp` with `CODACY_ACCOUNT_TOKEN`)
- **Last Status Update:** `2026-12-23 00:22 EST` (live user report: Agent 1 `DONE`, Agent 2 `PAUSED_DAILY_LIMIT`, Agent 3 `IN_PROGRESS`, Agent 4 prior Wave 2 `DONE` and reassigned Agent 2's full P0/P1 mission). Run `bash docs/orchestration/launch_info.sh` locally on the Mac to verify live SHAs and working-tree status.

## 2. Active Knowledge & Runtime Baseline (Dec 19, 2026)

- **MasterAnswerPolicy:** v3.0 compiled with 143 question items
- **Active Champion:** `v2.0.0-challenger-tool_generic_error-d25783-20261116185034596934`
- **Synthesized Challengers (Dec 19, 2026):** `data_unmatched_fie-4639fc`, `tool_generic_error-f00d73`

## 3. Canonical Safety & Engineering Rules (Non-Negotiable)

- **Truthfulness:** Applicant facts come only from the authenticated profile, résumé evidence units, approved CareerMemory, or Answer Policy Vault (`v2/app/truth_guard.py`). Unknown stays unknown. Never invent claims, dates, titles, salary history, or legal/sponsorship/demographic answers.
- **Decision Boundaries:** Classify form fields/actions into `auto-resolvable`, `policy-resolvable`, `review-required`, or `prohibited automation` (never bypass CAPTCHA, MFA, login, identity verification, assessments, or anti-bot controls). Fail closed when uncertain.
- **Submission Integrity:** `discovered != prepared != submitted != confirmed`. A final-submit click or URL change alone is not proof. Preserve `submission_uncertain` and SHA-256 post-submit screenshot evidence. Never retry a consumed one-time approval or uncertain submit.
- **Operational Controls:** Do not weaken global kill switch, per-platform disablement, adapter maturity gates, quiet hours, daily/weekly caps, circuit breakers, duplicate prevention, idempotency keys, or audit logs.
- **No Secrets / PII:** Never commit tokens, cookies, browser state, résumés, or applicant data to git, logs, or fixtures.
- **Maturity Separation:** Keep implementation, evidence accumulation, and maturity promotion strictly separate. Do not enable live submission in defaults.
- **8 GB M1 Sequential Verification Rule:** Run `pytest` and Chromium Playwright **one at a time** *after* Agent 3 (Ollama) finishes generating. Never run Chromium Playwright concurrently with Ollama.

## 4. Active Rotation & Strict File Ownership (Zero Overlap — Dec 23, 2026)

**No two agents may edit the same file in parallel.**

| Slot | Agent | Tool & Exact Model | Branch | Current Mission & Reassignments | Owned Paths | Forbidden Paths |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Completed** | **Agent 1** | Kilo CLI — `nvidia-nemotron-3-ultra` | `orch/agent-1-backend` | **`DONE`:** Finished assigned Track B / `DefectCluster.portal` work (commit SHA pending local verify) | `v2/app/autocorrect_loop.py`, `v2/improvement_kernel/adapters/hunterxjob.py`, `v2/app/ats_keyword_tailor.py`, `v2/app/reporting_engine.py`, `v2/app/cli_reports.py`, `v2/app/follow_up.py`, `v2/app/scheduler.py`, `v2/tests/test_track_b_{autocorrect,reports,tailoring}.py` | Frontend/reports UI, browser/Workday/Track A extractors, `v2/tests/test_track_a_*.py`, `v2/tests/fixtures/ats/`, `MASTER_BOARD.md` (except own row) |
| **Paused** | **Agent 2** | OpenCode CLI — `deepseek-v4.1-flash-1214` | `orch/agent-2-adapters` | **`PAUSED_DAILY_LIMIT`:** Hit OpenCode daily limit; removed from active rotation. All remaining P0/P1 mission files and tests transferred to **Agent 4**. | None while paused (all active paths transferred to Agent 4) | Do not edit while paused |
| **Active Now** | **Agent 3** | Ollama Local Coder — `llama3.2:3b` (8 GB M1 RAM) | `orch/agent-3-tests-qa` | **`IN_PROGRESS`:** Actively working right now on 8 GB M1. **Do NOT run Chromium Playwright concurrently with Ollama.** | Active `v2/tests/` files currently in progress (zero overlap with Agent 4) | Production app code, concurrent Chromium Playwright, migrations |
| **Reassigned Active** | **Agent 4** | Antigravity Helium — `Antigravity Helium` | `orch/agent-4-ui-docs` | Prior Wave 2 slice **`DONE`**; now **`READY_TO_DISPATCH`** with **Agent 2's full reassigned mission:** `midnite` Ashby disconnect (`v2/app/browser_filler.py`), Workday 303/403 liveness (BMO/RBC/TD) in `workday_form.py`, `portal_auth.py`, `discovery.py`, and Track A extractors; Workday 303/403 & Ashby optional `cover_letter` tests in `v2/tests/test_track_a_*.py` and `v2/tests/fixtures/ats/` hygiene (zero overlap with Agent 3). | `v2/app/browser_filler.py`, `v2/app/workday_form.py`, `v2/app/portal_auth.py`, `v2/app/discovery.py`, `v2/app/indeed_form.py`, `v2/app/linkedin_form.py`, `v2/app/glassdoor_form.py`, `v2/app/universal_portal_extractor.py`, `v2/tests/test_track_a_*.py` *(around Agent 3)*, `v2/tests/fixtures/ats/`, UI/dashboard/`v2/reports/` viewer, `ROADMAP_STATUS.md`, docs sync | Agent 1's Track B modules, `v2/app/truth_guard.py`, Agent 3's active files, `AGENT_*.md` |

## 5. Branch & Git Worktree Rules

Create separate git worktrees from `feat/autonomous-v2-integration` so agents never overwrite each other's working tree:

```sh
cd /Users/tyf12/Downloads/Repositories_Projects/HunterXJob
git worktree add ../hxj-agent-1 -b orch/agent-1-backend feat/autonomous-v2-integration
git worktree add ../hxj-agent-2 -b orch/agent-2-adapters feat/autonomous-v2-integration
git worktree add ../hxj-agent-3 -b orch/agent-3-tests-qa feat/autonomous-v2-integration
git worktree add ../hxj-agent-4 -b orch/agent-4-ui-docs feat/autonomous-v2-integration
```

- **Commit atomically** after every verified subtask using prefixes `[agent-1]`, `[agent-2]`, `[agent-3]`, `[agent-4]`.
- Merge into `feat/autonomous-v2-integration` only after sequential `pytest v2/tests/` passes.
- Do **not** run destructive git commands (`reset --hard`, `push --force`, `clean -fd`) without explicit human authorization.

## 6. Canonical CLI & Sequential Verification Commands

*(Run one at a time **only after Agent 3 / Ollama finishes**. Do not assume `scripts/verify.sh` exists — guard it with `[ -f scripts/verify.sh ]`.)*

```sh
# Stop Ollama before running heavy tests or Chromium Playwright
ollama stop llama3.2:3b 2>/dev/null || true

# Targeted Track B & Track A test suites (run sequentially)
pytest v2/tests/test_track_b_autocorrect.py v2/tests/test_track_b_reports.py v2/tests/test_track_b_tailoring.py
pytest v2/tests/test_track_a_board_extractors.py v2/tests/test_track_a_portal_auth.py v2/tests/test_track_a_wizards_and_discovery.py

# Full V2 test suite (597/597 passing at Oct 28 baseline)
pytest v2/tests/

# Autonomous run (Track B + autocorrect + daily report)
./hunterx autonomous-run --limit 5 --min-score 75.0 --autocorrect --report daily

# Generate Daily / Weekly / Monthly reports (outputs v2/reports/YYYY-MM-DD.{json,md,html})
./hunterx report --period daily --format all

# Optional repo helper script (only if present on disk)
if [ -f scripts/verify.sh ]; then bash scripts/verify.sh; fi
```

## 7. Definition of Done (Per Slice)

- Changes stay strictly inside the agent's owned paths (verified via `git diff --name-only feat/autonomous-v2-integration...HEAD`).
- Happy path, fail-closed path, truth guard (`v2/app/truth_guard.py`), and idempotency/duplicate cases covered where applicable.
- No live submission flags enabled by default; no secrets/PII added; SHA-256 post-submit screenshot evidence preserved.
- Relevant `pytest` command exits `0` (run sequentially after Ollama finishes) with real output recorded (no fabricated passes).
- Atomic commit(s) created on the agent's own branch.
- Status row updated below with commit SHA, test result, and any blocker.

## 8. Live Agent Status Board (Dec 23, 2026 — 00:22 EST)

| Agent | Status | Current Assigned Task | Branch / Last Known SHA | Last Verification | Blocker / Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Agent 1 (Kilo)** | `DONE` | Finished assigned Track B / `DefectCluster.portal` work | `orch/agent-1-backend` (`nvidia-nemotron-3-ultra`; SHA pending local verify, prior `main` @ `bb9c2db`) | Pending local SHA + test verify | Confirm commit SHA locally via `git log` / `launch_info.sh` |
| **Agent 2 (OpenCode)** | `PAUSED_DAILY_LIMIT` | Removed from active rotation; all remaining P0/P1 mission files & tests transferred to Agent 4 | `orch/agent-2-adapters` (`deepseek-v4.1-flash-1214`; Track A ref `4a5f93e`) | Paused | User hit OpenCode daily limit |
| **Agent 3 (Ollama)** | `IN_PROGRESS` | Actively working right now on 8 GB M1 | `orch/agent-3-tests-qa` (`llama3.2:3b`; base `dae21ec`) | In progress | **Do NOT run Chromium Playwright concurrently with Ollama** |
| **Agent 4 (Helium)** | `READY_FOR_REVIEW` | Prior Wave 2 (`577987a`) + Agent 2 reassigned mission (`d25aabc`, `8f82dc4`) complete: `midnite` Ashby disconnect resilience, `:only-one` file fallback restricted to resume/CV, Workday 303/403 liveness + SSRF-validated `single_hop_https_get`, Track A tests & fixture hygiene verified | `orch/agent-4-ui-docs` (`Antigravity Helium`; `8f82dc4`) | `pytest v2/tests/`: **1213 passed, 4 skipped, 8 deselected** (196.72s, exit 0); Track A: **51 passed** (20.82s, exit 0) | Ready to merge `orch/agent-4-ui-docs` (`8f82dc4`) into `feat/autonomous-v2-integration` |

*Allowed statuses:* `READY_TO_DISPATCH`, `IN_PROGRESS`, `VERIFYING`, `READY_FOR_REVIEW`, `BLOCKED_HUMAN_GATE`, `STALLED`, `OPTIONAL_PAUSED_8GB`, `PAUSED_DAILY_LIMIT`, `DONE`.

## 9. Escalation & Blocker Log

| Date (America/Toronto) | Agent | Blocker Summary | Why Human Input Is Required | Status |
| :--- | :--- | :--- | :--- | :--- |
| `2026-12-22` | `Supervisor` | Cloud session has no direct live bridge to MacBook Air M1 | `HEAD @ dae21ec` confirmed by user (title/stats unverified); run `bash docs/orchestration/launch_info.sh` locally on Mac to verify working-tree, Agent 1's SHA, and tool status | `OPEN` |
| `2026-12-22` | `Supervisor` | 8 GB M1 crashed 3 times running all 4 agents concurrently | Mitigated by rotation rules; never run Chromium Playwright while Agent 3 (Ollama) is `IN_PROGRESS` | `MITIGATED` |
| `2026-12-23` | `Agent 2 (OpenCode)` | Hit OpenCode daily limit (`PAUSED_DAILY_LIMIT`) | Full remaining P0/P1 mission transferred to Agent 4 (`Antigravity Helium`) | `REASSIGNED` |
