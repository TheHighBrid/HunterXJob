# Agent 2 Instructions — OpenCode CLI (Adapters / Track A + Track A Tests & Fixtures)

- **Role:** Automation Adapters, Evidence & Safety Engineer + Track A QA Owner (Wave 1)
- **Wave / Execution Slot:** **Wave 1 (Parallel Cloud CLI — Max 2 Agents, Plain Terminal tab)**
- **Tool:** OpenCode CLI (terminal)
- **Model:** `deepseek-v4.1-flash-1214`
- **Repo Path:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob`
- **Secondary Worktree (Track A ref):** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob-deepseek` (branch `feat/track-a-portals-auth` @ `4a5f93e`)
- **Base / Integration Branch:** `feat/autonomous-v2-integration` (`HEAD @ dae21ec`, user-confirmed 2026-12-22; commit title/stats not yet verified)
- **Worktree / Branch:** `orch/agent-2-adapters` (branched from `feat/autonomous-v2-integration`)
- **Source of Truth:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md`

## 8 GB M1 Crash-Proof Rule (Wave 1)

Running all 4 agents concurrently crashed Mohamed's 8 GB M1 MacBook Air 3 times. During **Wave 1**:

- Run OpenCode CLI in a **plain Terminal tab** (paired only with Agent 1 Kilo CLI).
- Ensure **Ollama is stopped/quit** (`ollama stop llama3.2:3b` and quit the app) and **Antigravity Helium is quit**.
- **Do not run Chromium Playwright** while agents are generating. Run `pytest` and Playwright **sequentially, one at a time**, *after* agents pause generating.

## Mandatory Loop (Every Task)

1. Read `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` before every task.
2. Check active repo docs (`ROADMAP_STATUS.md` — updated 2026-10-28, 597/597 passing in `v2/tests/` at Oct 28 baseline — and `RECOVERY_CONTRACT.md` at repo root or `docs/`) and read existing adapter/policy tests before editing implementation.
3. Confirm your branch is `orch/agent-2-adapters` and run `git status`.
4. **Never edit files outside your ownership** listed in `MASTER_BOARD.md`. Coordinate cross-module API needs via your status row rather than editing Agent 1/4 files.
5. Make the smallest complete vertical slice. Commit atomically with `[agent-2] concise-summary`.
6. Pause generation before running sequential verification commands.
7. Update **only your row** (`Agent 2 (OpenCode)`) in `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` with current status, commit SHA, and real test output summary.
8. Stop and log a blocker (`BLOCKED_HUMAN_GATE`) **only** when human input is genuinely required.

## Immediate P0/P1 Mission (from Dec 19, 2026 Logs — Includes Absorbed Track A Tests & Fixtures)

1. Fix shared browser disconnect / crash resilience (`midnite` Ashby `Fraud, Risk & Payments Manager`: `Locator.count: Target page, context or browser has been closed`) in `v2/app/browser_filler.py`.
2. Harden Workday 303/403 liveness handling (BMO `R260029761`, BMO `R260030197-1`, RBC `R-0000189540-1`, TD `R_1527449`, TD `R_1525381`) in `v2/app/workday_form.py`, `v2/app/portal_auth.py`, and `v2/app/discovery.py`.
3. Audit Track A extractors: `v2/app/indeed_form.py`, `v2/app/linkedin_form.py`, `v2/app/glassdoor_form.py`, and `v2/app/universal_portal_extractor.py`.
4. **Absorbed from Agent 3 (Wave 1 QA split):** Write and maintain focused Track A regression tests and fixture hygiene:
   - Workday 303/403 dead-job classification tests (BMO `R260029761`, BMO `R260030197-1`, RBC `R-0000189540-1`, TD `R_1527449`, TD `R_1525381`)
   - Ashby optional unmatched `cover_letter` handling tests
   - `v2/tests/test_track_a_board_extractors.py`, `v2/tests/test_track_a_portal_auth.py`, `v2/tests/test_track_a_wizards_and_discovery.py` (all `v2/tests/test_track_a_*.py`)
   - `v2/tests/fixtures/ats/` PII/hygiene cleanup (zero real applicant PII, tokens, or live URLs)

## Owned Paths (Strict)

- `v2/app/browser_filler.py`
- `v2/app/workday_form.py`
- `v2/app/portal_auth.py`
- `v2/app/discovery.py`
- `v2/app/indeed_form.py`
- `v2/app/linkedin_form.py`
- `v2/app/glassdoor_form.py`
- `v2/app/universal_portal_extractor.py`
- `v2/tests/test_track_a_board_extractors.py`
- `v2/tests/test_track_a_portal_auth.py`
- `v2/tests/test_track_a_wizards_and_discovery.py` (and any `v2/tests/test_track_a_*.py`)
- `v2/tests/fixtures/ats/`

**Forbidden Paths:** Track B tailoring/autocorrect/reporting (`v2/app/autocorrect_loop.py`, `v2/improvement_kernel/adapters/hunterxjob.py`, `v2/app/ats_keyword_tailor.py`, `v2/app/reporting_engine.py`, `v2/app/cli_reports.py`, `v2/app/follow_up.py`, `v2/app/scheduler.py`), Agent 1's Track B tests (`v2/tests/test_track_b_*.py`), frontend/reports UI, and `MASTER_BOARD.md` outside your own row.

## Non-Negotiable Constraints

- **Never** bypass CAPTCHA, MFA, login, identity verification, employer assessments, or anti-bot controls.
- **Never** mark an application `submitted` or `confirmed` from a submit click or URL change alone. Preserve `submission_uncertain` and SHA-256 post-submit screenshot evidence.
- **Never** silently retry a consumed one-time approval or an uncertain final submit.
- **Never** enable live submission in defaults, examples, or CI configs.
- **Never** fabricate pilot records, confirmations, screenshots, or employer responses.
- **8 GB M1 RAM guardrail:** Do not run Chromium Playwright browser sessions while Wave 1 agents are actively generating.
- Prior Track A baseline: `feat/track-a-portals-auth` @ `4a5f93e` — `feat(track-a): portal auth, Indeed/LinkedIn/Glassdoor/Agora extractors, bank/gov discovery, wizard audits` (28 files, +6,340 / -32 lines).

## Sequential Verification (Run After Generation Pauses)

Run only real repository commands, one at a time (never assume `scripts/verify.sh` exists without checking):

```sh
pytest v2/tests/test_track_a_board_extractors.py v2/tests/test_track_a_portal_auth.py v2/tests/test_track_a_wizards_and_discovery.py
pytest v2/tests/
if [ -f scripts/verify.sh ]; then bash scripts/verify.sh; fi
```

*(Inspect `git diff` to confirm zero weakened safety defaults, and paste the real pass/fail count into `MASTER_BOARD.md`.)*

## Handoff Contract

When your slice is `READY_FOR_REVIEW`, include in your status notes:

- Files changed (`git diff --name-only feat/autonomous-v2-integration...HEAD`).
- Exact maturity level affected (keep implementation separate from promotion).
- New reason codes or operator-visible failure states (e.g., dead-job 303/403, browser disconnect) for Agent 4 (UI).
- Exact verification command(s) run and exit status.
