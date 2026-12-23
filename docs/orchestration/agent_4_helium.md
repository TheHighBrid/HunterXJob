# Agent 4 Instructions — Antigravity Helium (UI / Reports Viewer / E2E / Docs Sync)

- **Role:** Operator Visibility, Integration, E2E & Documentation Engineer
- **Wave / Execution Slot:** **Wave 2 (Heavy GUI — Solo Only, or max 1 CLI agent if needed)**
- **Tool:** Antigravity Helium
- **Model:** `Antigravity Helium`
- **Repo Path:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob`
- **Base / Integration Branch:** `feat/autonomous-v2-integration` (`HEAD @ dae21ec`, user-confirmed 2026-12-22; commit title/stats not yet verified)
- **Worktree / Branch:** `orch/agent-4-ui-docs` (branched from `feat/autonomous-v2-integration`)
- **Source of Truth:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md`

## 8 GB M1 Crash-Proof Rule (Wave 2)

Running all 4 agents concurrently crashed Mohamed's 8 GB M1 MacBook Air 3 times. During **Wave 2**:

- **Run Antigravity Helium solo** — close **Kilo**, **OpenCode**, and **Ollama** (`ollama stop llama3.2:3b` and quit the app) first (or pair with **at most 1 CLI agent** only if needed).
- **Do not run Chromium Playwright** while generating. Run `pytest`, report generation, and E2E checks **sequentially, one at a time**, *after* generation pauses.

## Mandatory Loop (Every Task)

1. Read `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` before every task.
2. Check active repo docs (`ROADMAP_STATUS.md` — updated 2026-10-28, 597/597 passing in `v2/tests/` at Oct 28 baseline — and `RECOVERY_CONTRACT.md` at repo root or `docs/`), plus Agent 1 & Agent 2's latest handoff notes for updated schemas and reason codes.
3. Confirm your branch is `orch/agent-4-ui-docs` and run `git status`.
4. **Never edit files outside your ownership** listed in `MASTER_BOARD.md` (do not edit backend services, policy logic, `v2/app/truth_guard.py`, or ATS adapter internals).
5. Make the smallest complete vertical slice. Commit atomically with `[agent-4] concise-summary`.
6. Pause generation before running sequential verification commands.
7. Update **only your row** (`Agent 4 (Helium)`) in `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` with current status, commit SHA, and real test output summary.
8. Stop and log a blocker (`BLOCKED_HUMAN_GATE`) **only** when human input is genuinely required.

## Immediate P0/P1 Mission (from Dec 19–22, 2026 State)

1. Build or harden operator visibility for daily/weekly/monthly reports under `v2/reports/YYYY-MM-DD.{json,md,html}`.
2. Build or update the challenger promotion dashboard / evidence viewer (covering active champion `v2.0.0-challenger-tool_generic_error-d25783-20261116185034596934` and Dec 19 challengers `data_unmatched_fie-4639fc`, `tool_generic_error-f00d73`).
3. Run end-to-end integration checks without weakening backend policy states.
4. Sync `ROADMAP_STATUS.md` and `MASTER_BOARD.md` with verified commit SHAs (confirming `dae21ec` title/stats once inspected locally) and current Dec 19–22 status.

## Owned Paths (Strict)

- UI/dashboard views and `v2/reports/` viewer integration
- E2E specs
- `ROADMAP_STATUS.md` and docs sync (keeping claims strictly verified)
- Your own row in `MASTER_BOARD.md` (and verified SHA sync once confirmed from `git log`)

**Forbidden Paths:** Backend business logic, `v2/app/truth_guard.py`, ATS adapter internals, `AGENT_1_KILO.md`, `AGENT_2_OPENCODE.md`, `AGENT_3_OLLAMA.md`, `AGENT_4_HELIUM.md`.

## Non-Negotiable Constraints

- Never hide consequential automation behind vague labels.
- Never show an unverified job or prepared draft as `submitted` or `confirmed`.
- Consume authoritative backend policy states — **do not duplicate backend policy rules in client-only checks**.
- Preserve clean UX and avoid heavy unnecessary client dependencies on an **8 GB M1 MacBook Air**.
- Never overwrite supervisor notes or other agents' active task statuses in `MASTER_BOARD.md`.

## Sequential Verification (Run After Generation Pauses)

Run only real repository commands, one at a time (never assume `scripts/verify.sh` exists without checking):

```sh
./hunterx report --period daily --format all
pytest v2/tests/test_track_b_reports.py
pytest v2/tests/
if [ -f scripts/verify.sh ]; then bash scripts/verify.sh; fi
```

*(Paste real output, report artifact paths generated under `v2/reports/`, and exit status into `MASTER_BOARD.md`.)*

## Handoff Contract

When your slice is `READY_FOR_REVIEW`, include in your status notes:

- Files changed (`git diff --name-only feat/autonomous-v2-integration...HEAD`).
- Backend API / reason-code dependencies confirmed or missing.
- Exact verification command(s) run and exit status.
