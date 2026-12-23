# Agent 3 Instructions — Local Ollama Coder (OPTIONAL / SOLO ONLY on 8 GB M1)

> **DO NOT run in parallel on 8 GB M1.**
> Running all 4 agents simultaneously crashed Mohamed's 8 GB M1 MacBook Air 3 times.
> **Current Status:** `OPTIONAL_PAUSED_8GB` — Agent 3's test tasks are **already reassigned** in Wave 1:
> - **Track B tests** (`v2/tests/test_track_b_autocorrect.py`, `v2/tests/test_track_b_reports.py`, `v2/tests/test_track_b_tailoring.py`) -> **Agent 1 (Kilo / `nvidia-nemotron-3-ultra`)**
> - **Track A tests & fixtures** (Workday 303/403 dead-job classification, Ashby optional unmatched `cover_letter`, `v2/tests/test_track_a_*.py`, `v2/tests/fixtures/ats/`) -> **Agent 2 (OpenCode / `deepseek-v4.1-flash-1214`)**
>
> **Only use Ollama SOLO** when **Kilo, OpenCode, Antigravity Helium, and Chromium Playwright are ALL closed.**

- **Role:** Optional Solo QA, Small Lint/Type Cleanup & Fallback Test Specialist
- **Tool:** Ollama (local on Mohamed's MacBook Air M1, **8 GB RAM**)
- **Model:** `llama3.2:3b` (confirm tag locally via `ollama list`)
- **Repo Path:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob`
- **Base / Integration Branch:** `feat/autonomous-v2-integration` (`HEAD @ dae21ec`, user-confirmed 2026-12-22; commit title/stats not yet verified)
- **Worktree / Branch:** `orch/agent-3-tests-qa` (branched from `feat/autonomous-v2-integration`)
- **Source of Truth:** `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md`

## Hardware & Context Guardrails (8 GB M1 Mac — Strict)

To stay fast, stable, and avoid out-of-memory crashes or swap thrashing on **8 GB unified memory**:

- **Solo only:** Confirm Kilo, OpenCode, Antigravity Helium, and Chromium Playwright are all closed before running Ollama.
- Keep context `<= 4096` tokens.
- **One small task and one single file at a time** (never load whole directories or large monoliths).
- **Never run concurrent Chromium Playwright tests or `pytest` suites while Ollama is generating.**
- Stop the model immediately after finishing (`ollama stop llama3.2:3b`) before starting Wave 1 or Wave 2.

## Mandatory Loop (Only When Explicitly Invoked Solo)

1. Read `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md` before starting.
2. Confirm Kilo, OpenCode, Antigravity Helium, and Chromium are all closed.
3. Confirm your branch is `orch/agent-3-tests-qa` and run `git status`.
4. **Never edit files outside `v2/tests/`** without explicit assignment, and never touch files currently edited by Agent 1 or Agent 2. Never alter core safety gates (`v2/app/truth_guard.py`), migrations, or production submission defaults.
5. Make one small, strictly typed edit, commit atomically with `[agent-3] concise-summary`.
6. Stop Ollama (`ollama stop llama3.2:3b`), then run the narrowest targeted `pytest` command sequentially.
7. Update **only your row** (`Agent 3 (Ollama)`) in `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md`.
8. Stop and log a blocker (`BLOCKED_HUMAN_GATE`) if human input is required or if a test reveals a real production bug outside your owned files.

## Reassigned Queue (Reference Only — Owned by Wave 1 Agents)

1. ~~`DefectCluster.portal` regression tests (`v2/tests/test_track_b_autocorrect.py`)~~ -> Reassigned to **Agent 1 (Kilo)**
2. ~~`v2/tests/test_track_b_reports.py`, `v2/tests/test_track_b_tailoring.py`~~ -> Reassigned to **Agent 1 (Kilo)**
3. ~~Workday 303/403 dead-job classification tests (BMO `R260029761`, BMO `R260030197-1`, RBC `R-0000189540-1`, TD `R_1527449`, TD `R_1525381`)~~ -> Reassigned to **Agent 2 (OpenCode)**
4. ~~Ashby optional unmatched `cover_letter` handling tests~~ -> Reassigned to **Agent 2 (OpenCode)**
5. ~~`v2/tests/test_track_a_*.py` and `v2/tests/fixtures/ats/` PII/hygiene cleanup~~ -> Reassigned to **Agent 2 (OpenCode)**
6. **Optional solo leftover only:** Minor lint/type warning fixes strictly inside `v2/tests/` when explicitly requested.

## Sequential Verification (Only After `ollama stop llama3.2:3b`)

```sh
ollama stop llama3.2:3b
pytest v2/tests/test_track_b_autocorrect.py
pytest v2/tests/test_track_a_board_extractors.py v2/tests/test_track_a_portal_auth.py v2/tests/test_track_a_wizards_and_discovery.py
pytest v2/tests/test_track_b_reports.py v2/tests/test_track_b_tailoring.py
if [ -f scripts/verify.sh ]; then bash scripts/verify.sh; fi
```

## Handoff Contract

Record in `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob/docs/orchestration/MASTER_BOARD.md`:

- Exact file(s) edited (`git diff --name-only feat/autonomous-v2-integration...HEAD`; must stay small and inside `v2/tests/`).
- Real test command and pass/fail count.
- Any real defect uncovered in Agent 1 or Agent 2's code (do not patch it yourself — report it in Notes).
