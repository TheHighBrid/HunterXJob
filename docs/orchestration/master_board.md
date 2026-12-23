# HunterXJob — 4-Model Orchestration Master Board

**Single Source of Truth.** Every agent MUST read this file before starting a task, stay strictly inside its assigned ownership paths, commit atomically on its own branch/worktree, and update only its own status row.

## 1. Repository Anchor (Verified from Dec 15–22, 2026 Logs & Drive)

- **Mac Host:** Mohamed's MacBook Air M1 (**8 GB RAM** — strict memory limits for Ollama + Chromium)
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
- **Last Supervisor Verification:** `HEAD @ dae21ec` user-confirmed on `2026-12-22`. Run `bash docs/orchestration/launch_info.sh` locally on the Mac to verify live working-tree status, commit title/stats, and installed tools.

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

## 4. Strict File & Module Ownership (Zero Overlap)

**No two agents may edit the same file in parallel.**

| Agent | Tool & Exact Model | Branch | Immediate P0/P1 Mission | Owned Paths | Forbidden Paths |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Agent 1** | Kilo CLI — `nvidia-nemotron-3-ultra` | `orch/agent-1-backend` | Fix `Autocorrect post-run hook failed: 'DefectCluster' object has no attribute 'portal'`; audit Track B modules and Dec 19 challengers (`data_unmatched_fie-4639fc`, `tool_generic_error-f00d73`) | `v2/app/autocorrect_loop.py`, `v2/improvement_kernel/adapters/hunterxjob.py`, `v2/app/ats_keyword_tailor.py`, `v2/app/reporting_engine.py`, `v2/app/cli_reports.py`, `v2/app/follow_up.py`, `v2/app/scheduler.py` | Frontend/reports UI, browser/Workday/Track A extractors, `v2/tests/` owned by Agent 3, `MASTER_BOARD.md` (except own row) |
| **Agent 2** | OpenCode CLI — `deepseek-v4.1-flash-1214` | `orch/agent-2-adapters` | Fix shared browser disconnect / crash resilience (`midnite` Ashby `Fraud, Risk & Payments Manager`: `Locator.count: Target page, context or browser has been closed`); harden Workday 303/403 liveness handling (BMO `R260029761`, BMO `R260030197-1`, RBC `R-0000189540-1`, TD `R_1527449`, TD `R_1525381`) | `v2/app/browser_filler.py`, `v2/app/workday_form.py`, `v2/app/portal_auth.py`, `v2/app/discovery.py`, `v2/app/indeed_form.py`, `v2/app/linkedin_form.py`, `v2/app/glassdoor_form.py`, `v2/app/universal_portal_extractor.py` | Track B tailoring/autocorrect/reporting, frontend UI, `v2/tests/` owned by Agent 3, `MASTER_BOARD.md` (except own row) |
| **Agent 3** | Ollama Local Coder — `llama3.2:3b` (8 GB M1 RAM) | `orch/agent-3-tests-qa` | Focused regression tests for `DefectCluster.portal` (`test_track_b_autocorrect.py`), Workday 303/403 dead-job classification, and Ashby optional unmatched `cover_letter`; fixture hygiene in `v2/tests/fixtures/ats/`; lint/type warnings in `v2/tests/`. **Strict 8 GB limit: context <= 4096, single file at a time, never run concurrent Chromium Playwright while generating.** | `v2/tests/` (incl. `test_track_a_board_extractors.py`, `test_track_a_portal_auth.py`, `test_track_a_wizards_and_discovery.py`, `test_track_b_autocorrect.py`, `test_track_b_reports.py`, `test_track_b_tailoring.py`, `v2/tests/fixtures/ats/`) | Production app code, multi-module refactors, Playwright live runs during Ollama inference, migrations |
| **Agent 4** | Antigravity Helium — `Antigravity Helium` | `orch/agent-4-ui-docs` | Operator visibility for `v2/reports/YYYY-MM-DD.{json,md,html}`, challenger promotion dashboard / evidence viewer, E2E checks, and syncing `ROADMAP_STATUS.md` + `MASTER_BOARD.md` | UI/dashboard views, E2E specs, `v2/reports/` viewer integration, `ROADMAP_STATUS.md`, docs sync | Backend business logic, `v2/app/truth_guard.py`, ATS adapter internals, `AGENT_*.md` |

## 5. Branch & Git Worktree Rules

Create separate git worktrees from `feat/autonomous-v2-integration` so 4 models never overwrite each other's working tree:

```sh
cd /Users/tyf12/Downloads/Repositories_Projects/HunterXJob
git worktree add ../hxj-agent-1 -b orch/agent-1-backend feat/autonomous-v2-integration
git worktree add ../hxj-agent-2 -b orch/agent-2-adapters feat/autonomous-v2-integration
git worktree add ../hxj-agent-3 -b orch/agent-3-tests-qa feat/autonomous-v2-integration
git worktree add ../hxj-agent-4 -b orch/agent-4-ui-docs feat/autonomous-v2-integration
```

- **Commit atomically** after every verified subtask using prefixes `[agent-1]`, `[agent-2]`, `[agent-3]`, `[agent-4]`.
- Merge into `feat/autonomous-v2-integration` only after `pytest v2/tests/` passes.
- Do **not** run destructive git commands (`reset --hard`, `push --force`, `clean -fd`) without explicit human authorization.

## 6. Canonical CLI & Verification Commands

*(Do not assume `scripts/verify.sh` exists — guard it with `[ -f scripts/verify.sh ]`.)*

```sh
# Autonomous run (Track B + autocorrect + daily report)
./hunterx autonomous-run --limit 5 --min-score 75.0 --autocorrect --report daily

# Generate Daily / Weekly / Monthly reports (outputs v2/reports/YYYY-MM-DD.{json,md,html})
./hunterx report --period daily --format all

# Full V2 test suite (597/597 passing at Oct 28 baseline)
pytest v2/tests/

# Track A & B targeted test files
pytest v2/tests/test_track_a_board_extractors.py v2/tests/test_track_a_portal_auth.py v2/tests/test_track_a_wizards_and_discovery.py
pytest v2/tests/test_track_b_autocorrect.py v2/tests/test_track_b_reports.py v2/tests/test_track_b_tailoring.py

# Optional repo helper script (only if present on disk)
if [ -f scripts/verify.sh ]; then bash scripts/verify.sh; fi
```

## 7. Definition of Done (Per Slice)

- Changes stay strictly inside the agent's owned paths (verified via `git diff --name-only feat/autonomous-v2-integration...HEAD`).
- Happy path, fail-closed path, truth guard (`v2/app/truth_guard.py`), and idempotency/duplicate cases covered where applicable.
- No live submission flags enabled by default; no secrets/PII added; SHA-256 post-submit screenshot evidence preserved.
- Relevant `pytest` command exits `0` with real output recorded (no fabricated passes).
- Atomic commit(s) created on the agent's own branch.
- Status row updated below with commit SHA, test result, and any blocker.

## 8. Live Agent Status Board

| Agent | Status | Current Assigned Task | Branch / Last Known SHA | Last Verification | Blocker / Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Agent 1 (Kilo)** | `READY_TO_DISPATCH` | P0/P1: Fix `DefectCluster.portal` error in `autocorrect_loop.py` / `improvement_kernel/adapters/hunterxjob.py`; audit Track B modules & Dec 19 challengers | `orch/agent-1-backend` (`nvidia-nemotron-3-ultra`; base `dae21ec`, prior `main` @ `bb9c2db`) | Baseline: Oct 28 `597/597` in `v2/tests/` | Verify `dae21ec` title/stats locally via `launch_info.sh` |
| **Agent 2 (OpenCode)** | `READY_FOR_REVIEW` | Execution-boundary slice: 4-way Answer Policy classification, advisory selector health, retained-session continuity, strong confirmation evidence + review, one-time approval ledger, pre-launch/pre-submit duplicate checks, operational controls; added `scripts/verify.sh` + `v2/tests/test_agent2_execution_boundaries.py` | `orch/agent-2-adapters` (`deepseek-v4.1-flash-1214`; implementation commit `122b3cf`; base `dae21ec`) | `bash scripts/verify.sh fast` → 131 passed; `bash scripts/verify.sh backend` → 179 passed; targeted suite → 136 passed; ruff clean on changed files | New reason codes for Agent 4: `PROHIBITED_*`, `ANSWER_*_REVIEW_REQUIRED`, `SESSION_*`, `CONFIRMATION_*`, `APPROVAL_*`, `DUPLICATE_*`, `OPERATIONAL_*`; operator states on decision records. Defaults unchanged (`allow_live_submission=False`, `unattended_mode=False`, no `certified_autonomous` adapter). Pre-existing P0/P1 browser/Workday items remain pending |
| **Agent 3 (Ollama)** | `READY_TO_DISPATCH` | Regression tests for `DefectCluster.portal`, Workday 303/403 dead-job handling, Ashby optional `cover_letter`; clean `v2/tests/fixtures/ats/` | `orch/agent-3-tests-qa` (`llama3.2:3b`; base `dae21ec`) | Pending local run | Strict **8 GB RAM** limit: context <= 4096, no concurrent Playwright Chromium |
| **Agent 4 (Helium)** | `READY_TO_DISPATCH` | Operator visibility for `v2/reports/YYYY-MM-DD.{json,md,html}`, challenger promotion dashboard/evidence viewer, E2E + `ROADMAP_STATUS.md` sync | `orch/agent-4-ui-docs` (`Antigravity Helium`; base `dae21ec`) | Pending local run | Sync verified `dae21ec` commit title/stats into board |

*Allowed statuses:* `READY_TO_DISPATCH`, `IN_PROGRESS`, `VERIFYING`, `READY_FOR_REVIEW`, `BLOCKED_HUMAN_GATE`, `STALLED`, `DONE`.

## 9. Escalation & Blocker Log

| Date (America/Toronto) | Agent | Blocker Summary | Why Human Input Is Required | Status |
| :--- | :--- | :--- | :--- | :--- |
| `2026-12-22` | `Supervisor` | Cloud session has no direct live bridge to MacBook Air M1 | `HEAD @ dae21ec` confirmed by user (title/stats unverified); run `bash docs/orchestration/launch_info.sh` locally on Mac to verify working-tree, filenames, and tool status | `OPEN` |
