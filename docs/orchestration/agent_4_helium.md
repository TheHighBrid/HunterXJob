# Agent 4 Instructions — Antigravity Helium (Prior Wave 2 `DONE` -> Assigned Agent 2's P0/P1 Mission)

- **Role:** Operator Visibility, Integration & Documentation Engineer — **Now Taking Over Agent 2's Track A / Adapters P0/P1 Mission**
- **Status (Dec 23, 2026, 00:22 EST):** Prior Wave 2 slice `DONE`; now `READY_TO_DISPATCH` with Agent 2's reassigned mission
- **Tool:** Antigravity Helium
- **Model:** `Antigravity Helium`
- **Repo Path:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob`
- **Secondary Worktree (Track A ref):** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob-deepseek` (branch `feat/track-a-portals-auth` @ `4a5f93e`)
- **Base / Integration Branch:** `feat/autonomous-v2-integration` (`HEAD @ dae21ec`, user-confirmed 2026-12-22; commit title/stats not yet verified)
- **Worktree / Branch:** `orch/agent-4-ui-docs` (branched from `feat/autonomous-v2-integration`)
- **Source of Truth:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md`

## 8 GB M1 Crash-Proof Rule (Live Dec 23 State)

- **Agent 1 (Kilo):** `DONE` (SHA pending local verify).
- **Agent 2 (OpenCode):** `PAUSED_DAILY_LIMIT` (removed from active rotation).
- **Agent 3 (Ollama / `llama3.2:3b`):** **`IN_PROGRESS`** right now on 8 GB M1.
- **Strict Concurrency Rule:** Do **NOT** run `pytest` or Chromium Playwright while Agent 3 (Ollama) is actively generating. **Wait until Agent 3 finishes** before running tests/Playwright, and run them **sequentially, one at a time**.
- **Zero Overlap:** Coordinate around any file Agent 3 is currently editing inside `v2/tests/` before modifying it.

## Mandatory Loop (Every Task)

1. Read `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` before every task.
2. Check active repo docs (`ROADMAP_STATUS.md` — updated 2026-10-28, 597/597 passing in `v2/tests/` at Oct 28 baseline — and `RECOVERY_CONTRACT.md` at repo root or `docs/`), and read existing adapter/policy tests before editing implementation.
3. Confirm your branch is `orch/agent-4-ui-docs` and run `git status`.
4. Check which files Agent 3 (`orch/agent-3-tests-qa`) is actively touching so there is **zero overlap** in `v2/tests/`.
5. Make the smallest complete vertical slice. Commit atomically with `[agent-4] concise-summary`.
6. **Wait until Agent 3 (Ollama) finishes** before running `pytest` or Playwright sequentially.
7. Update **only your row** (`Agent 4 (Helium)`) in `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` with current status, commit SHA, and real test output summary.
8. Stop and log a blocker (`BLOCKED_HUMAN_GATE`) **only** when human input is genuinely required.

## Active Reassigned Mission (Transferred from Agent 2 — Dec 23, 2026)

1. **Browser disconnect / crash resilience:** Fix shared browser disconnect (`midnite` Ashby `Fraud, Risk & Payments Manager`: `Locator.count: Target page, context or browser has been closed`) in `v2/app/browser_filler.py`.
2. **Workday 303/403 liveness hardening:** Harden liveness handling for BMO `R260029761`, BMO `R260030197-1`, RBC `R-0000189540-1`, TD `R_1527449`, and TD `R_1525381` in:
   - `v2/app/workday_form.py`
   - `v2/app/portal_auth.py`
   - `v2/app/discovery.py`
   - Track A extractors: `v2/app/indeed_form.py`, `v2/app/linkedin_form.py`, `v2/app/glassdoor_form.py`, `v2/app/universal_portal_extractor.py`
3. **Track A tests & fixture hygiene (zero overlap with Agent 3):**
   - Cover Workday 303/403 dead-job classification tests and Ashby optional unmatched `cover_letter` tests in `v2/tests/test_track_a_*.py`.
   - Clean `v2/tests/fixtures/ats/` (zero real applicant PII, tokens, or live URLs).
4. **Docs sync (after commits land):** Keep `ROADMAP_STATUS.md` and `MASTER_BOARD.md` synced with verified commit SHAs (including Agent 1's SHA once verified locally and `dae21ec` title/stats).

*(Prior Wave 2 slice — `v2/reports/YYYY-MM-DD.{json,md,html}` operator visibility, challenger promotion dashboard/evidence viewer, E2E checks, and initial docs sync — is marked `DONE`.)*

## Owned Paths (Strict — Updated Dec 23, 2026)

- Reassigned from Agent 2:
  - `v2/app/browser_filler.py`
  - `v2/app/workday_form.py`
  - `v2/app/portal_auth.py`
  - `v2/app/discovery.py`
  - `v2/app/indeed_form.py`
  - `v2/app/linkedin_form.py`
  - `v2/app/glassdoor_form.py`
  - `v2/app/universal_portal_extractor.py`
  - `v2/tests/test_track_a_board_extractors.py`, `v2/tests/test_track_a_portal_auth.py`, `v2/tests/test_track_a_wizards_and_discovery.py` (any `v2/tests/test_track_a_*.py` — coordinate around Agent 3's active files!)
  - `v2/tests/fixtures/ats/`
- Original Agent 4 paths:
  - UI/dashboard views, `v2/reports/` viewer integration, E2E specs, `ROADMAP_STATUS.md`, docs sync, and your own row in `MASTER_BOARD.md`

**Forbidden Paths:** Agent 1's completed Track B modules (`v2/app/autocorrect_loop.py`, `v2/improvement_kernel/adapters/hunterxjob.py`, `v2/app/ats_keyword_tailor.py`, `v2/app/reporting_engine.py`, `v2/app/cli_reports.py`, `v2/app/follow_up.py`, `v2/app/scheduler.py`), `v2/app/truth_guard.py`, any file currently being edited by Agent 3 (Ollama), `AGENT_1_KILO.md`, `AGENT_2_OPENCODE.md`, `AGENT_3_OLLAMA.md`, `AGENT_4_HELIUM.md`.

## Non-Negotiable Constraints

- **Never** bypass CAPTCHA, MFA, login, identity verification, employer assessments, or anti-bot controls.
- **Never** mark an application `submitted` or `confirmed` from a submit click or URL change alone. Preserve `submission_uncertain` and SHA-256 post-submit screenshot evidence.
- **Never** silently retry a consumed one-time approval or an uncertain final submit.
- **Never** enable live submission in defaults, examples, or CI configs.
- **Never** fabricate pilot records, confirmations, screenshots, or employer responses.
- Consume authoritative backend policy states — **do not duplicate backend policy rules in client-only checks**.
- Never overwrite supervisor notes or other agents' active task statuses in `MASTER_BOARD.md`.

## Sequential Verification (Run Only After Agent 3 / Ollama Finishes)

Run only real repository commands, one at a time (never assume `scripts/verify.sh` exists without checking):

```sh
pytest v2/tests/test_track_a_board_extractors.py v2/tests/test_track_a_portal_auth.py v2/tests/test_track_a_wizards_and_discovery.py
pytest v2/tests/
./hunterx report --period daily --format all
if [ -f scripts/verify.sh ]; then bash scripts/verify.sh; fi
```

*(Inspect `git diff` to confirm zero weakened safety defaults, and paste the real pass/fail count and exit status into `MASTER_BOARD.md`.)*

## Handoff Contract

When your slice is `READY_FOR_REVIEW`, include in your status notes:

- Files changed (`git diff --name-only feat/autonomous-v2-integration...HEAD`).
- Exact maturity level affected (keep implementation separate from promotion).
- New reason codes or operator-visible failure states (e.g., dead-job 303/403, browser disconnect).
- Exact verification command(s) run and exit status.
