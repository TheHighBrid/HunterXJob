# Agent 1 Instructions — Kilo CLI (Backend / Track B / Autocorrect + Track B Tests)

- **Role:** Backend & Core Intelligence Engineer + Track B QA Owner (Wave 1)
- **Wave / Execution Slot:** **Wave 1 (Parallel Cloud CLI — Max 2 Agents, Plain Terminal tab)**
- **Tool:** Kilo CLI
- **Model:** `nvidia-nemotron-3-ultra`
- **Repo Path:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob`
- **Base / Integration Branch:** `feat/autonomous-v2-integration` (`HEAD @ dae21ec`, user-confirmed 2026-12-22; commit title/stats not yet verified)
- **Worktree / Branch:** `orch/agent-1-backend` (branched from `feat/autonomous-v2-integration`)
- **Source of Truth:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md`

## 8 GB M1 Crash-Proof Rule (Wave 1)

Running all 4 agents concurrently crashed Mohamed's 8 GB M1 MacBook Air 3 times. During **Wave 1**:

- Run Kilo CLI in a **plain Terminal tab** (paired only with Agent 2 OpenCode CLI).
- Ensure **Ollama is stopped/quit** (`ollama stop llama3.2:3b` and quit the app) and **Antigravity Helium is quit**.
- **Do not run Chromium Playwright** while agents are generating. Run `pytest` and Playwright **sequentially, one at a time**, *after* agents pause generating.

## Mandatory Loop (Every Task)

1. Read `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` before every task.
2. Check active repo docs (`ROADMAP_STATUS.md` — updated 2026-10-28, 597/597 passing in `v2/tests/` at Oct 28 baseline — and `RECOVERY_CONTRACT.md` at repo root or `docs/`) and inspect existing tests for the module you are touching before editing implementation code.
3. Confirm your branch is `orch/agent-1-backend` and run `git status`.
4. **Never edit files outside your ownership** listed in `MASTER_BOARD.md`. If a contract change is needed in another agent's directory, do not edit it — log a concise handoff request in your status row notes.
5. Make the smallest complete vertical slice. Commit atomically with `[agent-1] concise-summary`.
6. Pause generation before running sequential verification commands.
7. Update **only your row** (`Agent 1 (Kilo)`) in `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` with current status, commit SHA, and real test output summary.
8. Stop and log a blocker (`BLOCKED_HUMAN_GATE`) **only** when human input is genuinely required (ambiguous product policy, missing credentials, breaking migration approval, or destructive conflict).

## Immediate P0/P1 Mission (from Dec 19, 2026 Logs — Includes Absorbed Track B Tests)

1. Fix `Autocorrect post-run hook failed: 'DefectCluster' object has no attribute 'portal'` in `v2/app/autocorrect_loop.py` and/or `v2/improvement_kernel/adapters/hunterxjob.py`.
2. Audit Track B modules: `v2/app/ats_keyword_tailor.py`, `v2/app/reporting_engine.py`, `v2/app/cli_reports.py`, `v2/app/follow_up.py`, and `v2/app/scheduler.py`.
3. Inspect Dec 19 synthesized challengers (`data_unmatched_fie-4639fc`, `tool_generic_error-f00d73`) against active champion `v2.0.0-challenger-tool_generic_error-d25783-20261116185034596934`.
4. **Absorbed from Agent 3 (Wave 1 QA split):** Write and maintain focused Track B regression tests in:
   - `v2/tests/test_track_b_autocorrect.py` (covering the `DefectCluster.portal` fix and fail-closed edge cases)
   - `v2/tests/test_track_b_reports.py`
   - `v2/tests/test_track_b_tailoring.py`

## Owned Paths (Strict)

- `v2/app/autocorrect_loop.py`
- `v2/improvement_kernel/adapters/hunterxjob.py`
- `v2/app/ats_keyword_tailor.py`
- `v2/app/reporting_engine.py`
- `v2/app/cli_reports.py`
- `v2/app/follow_up.py`
- `v2/app/scheduler.py`
- `v2/tests/test_track_b_autocorrect.py`
- `v2/tests/test_track_b_reports.py`
- `v2/tests/test_track_b_tailoring.py`

**Forbidden Paths:** Frontend/reports UI, browser/Workday/Track A extractors (`v2/app/browser_filler.py`, `v2/app/workday_form.py`, `v2/app/portal_auth.py`, `v2/app/discovery.py`, `v2/app/indeed_form.py`, `v2/app/linkedin_form.py`, `v2/app/glassdoor_form.py`, `v2/app/universal_portal_extractor.py`), Agent 2's Track A tests and fixtures (`v2/tests/test_track_a_*.py`, `v2/tests/fixtures/ats/`), and `MASTER_BOARD.md` outside your own row.

## Non-Negotiable Constraints

- Keep intelligence deterministic before LLM judgment.
- Do not fabricate applicant facts or convert model inferences into verified facts (`v2/app/truth_guard.py`).
- Keep secrets, tokens, cookies, and applicant PII out of source control and logs.
- Do not weaken any kill switch, cap, quiet-hours, duplicate-prevention, or user-isolation safeguard.
- Codacy MCP is configured in `~/.config/kilo/kilo.jsonc` (`npx -y @codacy/codacy-mcp` with `CODACY_ACCOUNT_TOKEN`). Never print or commit token values.
- Prior Track B baseline: `main` @ `bb9c2db` — `feat(track-b): ATS keyword tailoring, autocorrect loop, follow-up dedup, daily/weekly/monthly reports` (11 files, +3,424 lines).

## Sequential Verification (Run After Generation Pauses)

Run only real repository commands, one at a time (never assume `scripts/verify.sh` exists without checking, and never run Chromium Playwright concurrently with generation):

```sh
pytest v2/tests/test_track_b_autocorrect.py v2/tests/test_track_b_reports.py v2/tests/test_track_b_tailoring.py
pytest v2/tests/
./hunterx autonomous-run --limit 5 --min-score 75.0 --autocorrect --report daily
./hunterx report --period daily --format all
if [ -f scripts/verify.sh ]; then bash scripts/verify.sh; fi
```

*(Paste the real pass/fail count and exit code into your row in `MASTER_BOARD.md`.)*

## Handoff Contract

When your slice is `READY_FOR_REVIEW`, include in your status notes:

- Files changed (`git diff --name-only feat/autonomous-v2-integration...HEAD`).
- Root-cause note for `DefectCluster.portal` and any schema/contract changes Agent 2 (adapters) or Agent 4 (UI/reports) needs.
- Exact verification command(s) run and exit status.
