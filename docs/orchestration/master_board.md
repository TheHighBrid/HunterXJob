# HunterXJob — Orchestration Master Board (8 GB M1 2-Wave Rotation)

**Single Source of Truth.** Running all 4 agents concurrently crashed Mohamed's 8 GB M1 MacBook Air 3 times. Follow the **2-wave rotation** below (max 2 cloud CLIs in Wave 1; Helium solo in Wave 2; Ollama solo/optional only). Every agent MUST read this file before starting a task, stay strictly inside its assigned ownership paths, commit atomically on its own branch/worktree, and update only its own status row.

## 1. Repository Anchor (Verified from Dec 15–22, 2026 Logs & Drive)

- **Mac Host:** Mohamed's MacBook Air M1 (**8 GB RAM** — crash-proof 2-wave rotation mandatory)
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
- **8 GB M1 Sequential Verification Rule:** Run `pytest` and Chromium Playwright **one at a time** *after* agents pause generating. Never run Ollama or Antigravity Helium during Wave 1.

## 4. Crash-Proof 2-Wave Rotation & Strict File Ownership (Zero Overlap)

**No two agents may edit the same file in parallel.**

| Wave | Agent | Tool & Exact Model | Branch | Mission (With Absorbed QA Split) | Owned Paths | Forbidden Paths |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Wave 1** (Max 2 CLIs, plain Terminal tabs) | **Agent 1** | Kilo CLI — `nvidia-nemotron-3-ultra` | `orch/agent-1-backend` | Track B / `DefectCluster.portal` fix, Track B audit, Dec 19 challengers (`data_unmatched_fie-4639fc`, `tool_generic_error-f00d73`), **+ absorbed Track B tests:** `DefectCluster.portal` regressions (`test_track_b_autocorrect.py`), `test_track_b_reports.py`, `test_track_b_tailoring.py` | `v2/app/autocorrect_loop.py`, `v2/improvement_kernel/adapters/hunterxjob.py`, `v2/app/ats_keyword_tailor.py`, `v2/app/reporting_engine.py`, `v2/app/cli_reports.py`, `v2/app/follow_up.py`, `v2/app/scheduler.py`, `v2/tests/test_track_b_autocorrect.py`, `v2/tests/test_track_b_reports.py`, `v2/tests/test_track_b_tailoring.py` | Frontend/reports UI, browser/Workday/Track A extractors, `v2/tests/test_track_a_*.py`, `v2/tests/fixtures/ats/`, `MASTER_BOARD.md` (except own row) |
| **Wave 1** (Max 2 CLIs, plain Terminal tabs) | **Agent 2** | OpenCode CLI — `deepseek-v4.1-flash-1214` | `orch/agent-2-adapters` | Shared browser disconnect (`midnite` Ashby `Fraud, Risk & Payments Manager`: `Locator.count: Target page, context or browser has been closed`), Workday 303/403 liveness (BMO `R260029761`, BMO `R260030197-1`, RBC `R-0000189540-1`, TD `R_1527449`, TD `R_1525381`), Track A extractors, **+ absorbed Track A tests & hygiene:** Workday 303/403 & Ashby optional `cover_letter` tests, `v2/tests/test_track_a_*.py`, `v2/tests/fixtures/ats/` PII/hygiene cleanup | `v2/app/browser_filler.py`, `v2/app/workday_form.py`, `v2/app/portal_auth.py`, `v2/app/discovery.py`, `v2/app/indeed_form.py`, `v2/app/linkedin_form.py`, `v2/app/glassdoor_form.py`, `v2/app/universal_portal_extractor.py`, `v2/tests/test_track_a_*.py`, `v2/tests/fixtures/ats/` | Track B tailoring/autocorrect/reporting, `v2/tests/test_track_b_*.py`, frontend UI, `MASTER_BOARD.md` (except own row) |
| **Wave 2** (Solo, or max 1 CLI) | **Agent 4** | Antigravity Helium — `Antigravity Helium` | `orch/agent-4-ui-docs` | Operator visibility for `v2/reports/YYYY-MM-DD.{json,md,html}`, challenger promotion dashboard / evidence viewer, E2E checks, and syncing `ROADMAP_STATUS.md` + `MASTER_BOARD.md` | UI/dashboard views, E2E specs, `v2/reports/` viewer integration, `ROADMAP_STATUS.md`, docs sync | Backend business logic, `v2/app/truth_guard.py`, ATS adapter internals, `AGENT_*.md` |
| **Optional / Solo Only** | **Agent 3** | Ollama Local Coder — `llama3.2:3b` (8 GB M1 RAM) | `orch/agent-3-tests-qa` | **PAUSED (`OPTIONAL_PAUSED_8GB`).** Do NOT run in parallel on 8 GB M1. Tests already reassigned to Agent 1 (Track B) and Agent 2 (Track A). Solo fallback only when Kilo, OpenCode, Helium, and Chromium are all closed. | Narrow lint/type fixes inside `v2/tests/` only when explicitly invoked solo | Production app code, concurrent runs with any other agent or Chromium Playwright, migrations |

## 5. Branch & Git Worktree Rules

Create separate git worktrees from `feat/autonomous-v2-integration` so agents never overwrite each other's working tree:

```sh
cd /Users/tyf12/Downloads/Repositories_Projects/HunterXJob
git worktree add ../hxj-agent-1 -b orch/agent-1-backend feat/autonomous-v2-integration
git worktree add ../hxj-agent-2 -b orch/agent-2-adapters feat/autonomous-v2-integration
git worktree add ../hxj-agent-4 -b orch/agent-4-ui-docs feat/autonomous-v2-integration
# Optional solo fallback only:
# git worktree add ../hxj-agent-3 -b orch/agent-3-tests-qa feat/autonomous-v2-integration
```

- **Commit atomically** after every verified subtask using prefixes `[agent-1]`, `[agent-2]`, `[agent-3]`, `[agent-4]`.
- Merge into `feat/autonomous-v2-integration` only after sequential `pytest v2/tests/` passes.
- Do **not** run destructive git commands (`reset --hard`, `push --force`, `clean -fd`) without explicit human authorization.

## 6. Canonical CLI & Sequential Verification Commands

*(Run one at a time **after** agents pause generating. Do not assume `scripts/verify.sh` exists — guard it with `[ -f scripts/verify.sh ]`.)*

```sh
# Wave 1 pre-flight: stop Ollama before running Kilo + OpenCode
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
- Relevant `pytest` command exits `0` (run sequentially after generation pauses) with real output recorded (no fabricated passes).
- Atomic commit(s) created on the agent's own branch.
- Status row updated below with commit SHA, test result, and any blocker.

## 8. Live Agent Status Board

| Agent | Wave | Status | Current Assigned Task | Branch / Last Known SHA | Last Verification | Blocker / Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Agent 1 (Kilo)** | Wave 1 | `DONE` | P0/P1: Fix `DefectCluster.portal` in `autocorrect_loop.py` / `improvement_kernel/adapters/hunterxjob.py`; audit Track B & Dec 19 challengers; **+ Track B tests** (`test_track_b_autocorrect.py`, `test_track_b_reports.py`, `test_track_b_tailoring.py`) | `orch/agent-1-backend` (`nvidia-nemotron-3-ultra`; base `dae21ec`, prior `main` @ `bb9c2db`) | **67/67 Track B tests passed** (19 autocorrect + 21 reports + 27 tailoring); `verify.sh fast` → 131 passed; `run_autocorrect_cycle()` executes without `'DefectCluster' object has no attribute 'portal'` error; Dec 19 challengers `data_unmatched_fie-4639fc` & `tool_generic_error-f00d73` inspected → both correctly rejected (delta=0.0, p=1.0) | Worktree `../hxj-agent-1` @ `dae21ec` |
| **Agent 2 (OpenCode)** | Wave 1 | `READY_TO_DISPATCH` | P0/P1: Fix shared browser disconnect (`midnite` Ashby) in `browser_filler.py`; harden Workday 303/403 liveness (BMO/RBC/TD); **+ Track A tests & fixtures** (`test_track_a_*.py`, Workday 303/403, Ashby `cover_letter`, `v2/tests/fixtures/ats/` hygiene) | `orch/agent-2-adapters` (`deepseek-v4.1-flash-1214`; base `dae21ec`, Track A ref `4a5f93e`) | Baseline: Oct 28 `597/597` in `v2/tests/` | Plain Terminal tab; quit Ollama/Helium first |
| **Agent 3 (Ollama)** | Optional Solo | `OPTIONAL_PAUSED_8GB` | Tests reassigned to Agent 1 (Track B) and Agent 2 (Track A); solo fallback only for minor `v2/tests/` lint/type cleanup | `orch/agent-3-tests-qa` (`llama3.2:3b`; base `dae21ec`) | Paused for 8 GB stability | **DO NOT run in parallel on 8 GB M1**; close Kilo, OpenCode, Helium, and Chromium before using solo |
| **Agent 4 (Helium)** | Wave 2 | `READY_FOR_REVIEW` | Read-only **Reports & Evidence** tab (`#tab-reports`, consumes `GET /api/reports/{period}`) + `docs/ROADMAP_STATUS.md` Dec 2026 checkpoint sync | `orch/agent-4-ui-docs` (`../hxj-agent-4` @ `577987a`; base `dae21ec`) | `node -c` script syntax OK (421B, 99314B); `pytest v2/tests/test_dashboard_api.py v2/tests/test_track_b_reports.py v2/tests/test_remote_api.py -q` → **68 passed** (exit `0`); `mobile/` `typecheck` + `api:check` + `jest --ci` → **10/10 suites, 98/98 passed** (exit `0`) | Changed: `docs/ROADMAP_STATUS.md`, `v2/app/dashboard_template.py`, `v2/tests/test_dashboard_api.py`. API dep confirmed: `GET /api/reports/{period}` (read-only; 0 new mutating routes). Missing: dedicated `/api/improvement/*` challenger endpoint for live champion history beyond report fields. |

*Allowed statuses:* `READY_TO_DISPATCH`, `IN_PROGRESS`, `VERIFYING`, `READY_FOR_REVIEW`, `BLOCKED_HUMAN_GATE`, `STALLED`, `OPTIONAL_PAUSED_8GB`, `DONE`.

## 9. Escalation & Blocker Log

| Date (America/Toronto) | Agent | Blocker Summary | Why Human Input Is Required | Status |
| :--- | :--- | :--- | :--- | :--- |
| `2026-12-22` | `Supervisor` | Cloud session has no direct live bridge to MacBook Air M1 | `HEAD @ dae21ec` confirmed by user (title/stats unverified); run `bash docs/orchestration/launch_info.sh` locally on Mac to verify working-tree, filenames, and tool status | `OPEN` |
| `2026-12-22` | `Supervisor` | 8 GB M1 crashed 3 times running all 4 agents concurrently | Mitigated by 2-wave rotation (Wave 1: max 2 cloud CLIs; Wave 2: Helium solo; Agent 3 Ollama `OPTIONAL_PAUSED_8GB` solo-only) | `MITIGATED` |
