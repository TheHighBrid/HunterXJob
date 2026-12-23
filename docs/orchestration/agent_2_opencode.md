# Agent 2 Instructions — OpenCode CLI (`PAUSED_DAILY_LIMIT` — Transferred to Agent 4)

> **PAUSED (`PAUSED_DAILY_LIMIT` as of Dec 23, 2026, 00:22 EST).**
> OpenCode hit its daily limit and is **removed from active rotation** for now.
> **All remaining P0/P1 mission files and tests below have been transferred to Agent 4 (`Antigravity Helium`, `orch/agent-4-ui-docs`).**
> Do not edit any files on `orch/agent-2-adapters` until the user explicitly resumes OpenCode and checks `MASTER_BOARD.md` for zero overlap.

- **Role:** Automation Adapters, Evidence & Safety Engineer + Track A QA Owner (Paused)
- **Status:** `PAUSED_DAILY_LIMIT`
- **Tool:** OpenCode CLI (terminal)
- **Model:** `deepseek-v4.1-flash-1214`
- **Repo Path:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob`
- **Secondary Worktree (Track A ref):** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob-deepseek` (branch `feat/track-a-portals-auth` @ `4a5f93e`)
- **Base / Integration Branch:** `feat/autonomous-v2-integration` (`HEAD @ dae21ec`, user-confirmed 2026-12-22; commit title/stats not yet verified)
- **Worktree / Branch:** `orch/agent-2-adapters` (branched from `feat/autonomous-v2-integration`)
- **Source of Truth:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md`

## Reassigned Mission (Now Owned by Agent 4 — Dec 23, 2026)

1. ~~Fix shared browser disconnect / crash resilience (`midnite` Ashby `Fraud, Risk & Payments Manager`: `Locator.count: Target page, context or browser has been closed`) in `v2/app/browser_filler.py`.~~ -> **Transferred to Agent 4 (`Antigravity Helium`)**
2. ~~Harden Workday 303/403 liveness handling (BMO `R260029761`, BMO `R260030197-1`, RBC `R-0000189540-1`, TD `R_1527449`, TD `R_1525381`) in `v2/app/workday_form.py`, `v2/app/portal_auth.py`, `v2/app/discovery.py`, and Track A extractors (`indeed_form.py`, `linkedin_form.py`, `glassdoor_form.py`, `universal_portal_extractor.py`).~~ -> **Transferred to Agent 4 (`Antigravity Helium`)**
3. ~~Cover Workday 303/403 dead-job classification tests, Ashby optional unmatched `cover_letter` tests, `v2/tests/test_track_a_*.py`, and `v2/tests/fixtures/ats/` PII/hygiene cleanup.~~ -> **Transferred to Agent 4 (`Antigravity Helium`)** *(coordinate around Agent 3's active files — zero overlap)*

## Resume Checklist (Only If Daily Limit Resets & User Re-Enables Agent 2)

1. Read `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` first — do **not** reclaim files Agent 4 has already started or completed.
2. Confirm your branch is `orch/agent-2-adapters` and run `git status`.
3. Ensure **Ollama (`llama3.2:3b`) is idle/stopped** and **Antigravity Helium** is not editing the same files.
4. Keep commits atomic (`[agent-2] concise-summary`) and never run Chromium Playwright concurrently with Agent 3 (Ollama).

## Non-Negotiable Constraints

- **Never** bypass CAPTCHA, MFA, login, identity verification, employer assessments, or anti-bot controls.
- **Never** mark an application `submitted` or `confirmed` from a submit click or URL change alone. Preserve `submission_uncertain` and SHA-256 post-submit screenshot evidence.
- **Never** silently retry a consumed one-time approval or an uncertain final submit.
- **Never** enable live submission in defaults, examples, or CI configs.
- **Never** fabricate pilot records, confirmations, screenshots, or employer responses.
- Prior Track A baseline: `feat/track-a-portals-auth` @ `4a5f93e` — `feat(track-a): portal auth, Indeed/LinkedIn/Glassdoor/Agora extractors, bank/gov discovery, wizard audits` (28 files, +6,340 / -32 lines).

## Sequential Verification (For Resume Only)

```sh
pytest v2/tests/test_track_a_board_extractors.py v2/tests/test_track_a_portal_auth.py v2/tests/test_track_a_wizards_and_discovery.py
pytest v2/tests/
if [ -f scripts/verify.sh ]; then bash scripts/verify.sh; fi
```
