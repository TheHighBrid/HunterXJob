# Portal coverage records (HX-01) and handoff log

**Status:** working draft, 2026-12-21. Mirror into Linear when the workspace is
available; this file is the versioned source until then.

Baseline evidence: `v2/reports/2026-12-19.md` (local run, no live
submissions), `docs/ROADMAP_STATUS.md` (2026-10-28, 17 live Ashby submissions
across 5 employers), and code inspection at `ecbb5a5`.

Status vocabulary follows the blueprint: **parsed form** (read-only extraction),
**filled draft** (dry-run), **submission attempt**, **confirmed application**.

## Verified evidence on record

| Evidence | Date | Scope | What it proves |
|---|---|---|---|
| Roadmap ledger | 2026-10-28 | Ashby: Float, Wealthsimple, Cohere, 1Password, Jobber (17 submissions) | Confirmed live Ashby submissions before the v2 pipeline rewrite. Not re-verified on current `main`. |
| Daily report | 2026-12-19 | Ashby (float, oscilar, midnite x2), Workday (CIBC, TD) | 6 dry-runs completed, 0 live submissions, 0 confirmations. Ashby Q&A read back in DOM; Workday Q&A not read back in DOM. |

## Route records

| Route ID | Family | Employer / path | Current capability (code) | Last evidence | Status | Owner | Next acceptance step |
|---|---|---|---|---|---|---|---|
| R-ASHBY-01 | Company (Ashby) | Float, Oscilar, Midnite, and other Ashby-hosted employers | `ashby_form.py` reads the real form (public GraphQL GET); `browser_filler.py` fills and verifies DOM; `submission_engine.py` submits when live is unlocked | 2026-12-19 dry-runs (4 jobs, DOM verified); 2026-10-28 live ledger (5 employers) | **Filled draft** on current revision; historical **confirmed** predates rewrite | HX-03 | Re-run live confirmation on current revision under live controls |
| R-WORKDAY-01 | Workday (bank) | CIBC (`cibc.wd3.myworkdayjobs.com` path via `portal_mappings.py`) | `workday_form.py` read-only model; `adapter_runtime.WorkdayAdapter` is a snapshot adapter at `human_reviewed_submit` that blocks autonomous submit; no browser submission path observed | 2026-12-19 dry-run completed, 8 Q&A entries with DOM read-back failures | **Parsed form / dry-run only** | HX-03 | Fix DOM read-back, then navigate + fill + attach + submit a distinct CIBC posting and capture receipt |
| R-WORKDAY-02 | Workday (bank) | TD (`td.wd3`/mapped Workday spec) | Same as R-WORKDAY-01 | 2026-12-19 dry-run completed, 8 Q&A entries with DOM read-back failures | **Parsed form / dry-run only** | HX-03 | Same acceptance as R-WORKDAY-01 on a distinct TD posting |
| R-LINKEDIN-01 | LinkedIn | Easy Apply (native) | `linkedin_form.py` read-only multi-step extraction; auth walls/anti-bot fail closed to handoff; no fill/submit path | Fixture tests only | **Parsed form** | HX-03 | Extend to navigation, step filling, attachments, submit, receipt; then dry-run then live |
| R-LINKEDIN-02 | LinkedIn | External apply redirect to employer ATS | Redirect surfaced as fail-closed handoff; no continuation into destination ATS | Fixture tests only | **Parsed redirect** | HX-03 | Hand off to destination adapter (Ashby/Workday/...) and preserve job identity |
| R-INDEED-01 | Indeed | Indeed Apply / SmartApply (native) | `indeed_form.py` read-only extraction; external redirects fail closed; no submit path | Fixture tests only | **Parsed form** | HX-03 | Extend to fill/attach/submit + confirmation capture on a dry-run then live |
| R-INDEED-02 | Indeed | External employer redirect | Fail-closed handoff | Fixture tests only | **Parsed redirect** | HX-03 | Route to destination ATS with same job identity |
| R-GLASSDOOR-01 | Glassdoor | Native apply form | `glassdoor_form.py` read-only extraction; external redirects fail closed | Fixture tests only | **Parsed form** | HX-03 | Extend to fill/attach/submit + receipt |
| R-GLASSDOOR-02 | Glassdoor | Public posting recovery / employer redirect | Read-only extraction; Context.dev fallback now available for incomplete postings | Offline tests (`test_context_dev.py`) | **Parsed form** | HX-02 / HX-03 | Live-verify Context.dev recovery on an incomplete Glassdoor posting, then redirect routing |
| R-GOV-01 | Government | GC Jobs (Federal) | `canadian_gov_portals.py` + discovery parser; `GCJobsAdapter` snapshot at `dry_run`; registration intended through `portal_auth.py` | Fixture tests only; roadmap lists a dry-run unit | **Parsed form / dry-run** | HX-03 | Extend to submission + status tracking; verify account setup |
| R-GOV-02 | Government | Ontario Public Service | Same as R-GOV-01 (`OPSCareersAdapter`, `dry_run`) | Fixture tests only | **Parsed form / dry-run** | HX-03 | Same as R-GOV-01 |
| R-GOV-03 | Government | City of Ottawa Careers | Same as R-GOV-01 (`OttawaCareersAdapter`, `dry_run`) | Fixture tests only | **Parsed form / dry-run** | HX-03 | Same as R-GOV-01 |
| R-GOV-04 | Government | Ville de Gatineau / Québec Emploi | `gatineau_careers`, `quebec_emploi` adapters at `dry_run` | Fixture tests only | **Parsed form / dry-run** | HX-03 | Same as R-GOV-01, including French screening narratives |
| R-COMPANY-01 | Company ATS | Greenhouse (`greenhouse_form.py`, `greenhouse_browser.py`), Lever (`lever_form.py`), SmartRecruiters, Workable, Breezy, Recruitee | Real form extraction and runtime classes at `human_reviewed_submit`/`dry_run`; snapshot adapter blocks autonomous submit | Fixture + dry-run tests only | **Parsed form / dry-run** | HX-03 | Pick one named employer per ATS from the approved target list and reach a confirmed submission |
| R-COMPANY-02 | Company ATS | BambooHR, Teamtailor, Rippling, Pinpoint, JazzHR | `medium_ats_forms.py` read-only extraction; runtime at `dry_run` | Fixture tests only | **Parsed form** | HX-03 | Same as R-COMPANY-01 |
| R-BANK-01 | Bank portals | RBC, BMO, Scotiabank, National Bank, Desjardins, Tangerine, EQ Bank, Wealthsimple, Payments Canada, Interac, Mastercard, Visa, Manulife, Sun Life, Canada Life | Discovery only through `portal_mappings.py` / `bank_portal_jobs`; no dedicated submission path verified | No run evidence | **Discovery only** | HX-03 | One coverage record per named bank route with account + submission test |
| R-DETECT-01 | Company ATS | iCIMS, Oracle, Taleo | `DetectOnlyAdapter` — deliberately blocks submission | Fixture tests only | **Detected only** | HX-01 / HX-03 | Decide whether each is in the frozen beta roster or Milestone 11 backlog |

## HX-03 trace — Workday and the three read-only adapters (2026-12-21)

Inspection of `v2/app/adapter_runtime.py` (`ADAPTER_CATALOG`, `SnapshotAdapter.submit`)
and the portal form modules, tracing the last recorded run (`v2/reports/2026-12-19.md`).

**Live-submission gate** (`autonomous_loop.py:_live_submission_block_reason`): a platform can
reach live submit only when global `allow_live_submission` (config + settings + DB flag) is on,
kill switches/unattended/quiet-hours/daily-cap are clear, the adapter is not `detect_only`,
and its feature flag is enabled. The actual browser fill + submit is
`browser_filler.fill_application_form(allow_live_submit=..., live_submit_fn=execute_live_submission)`.

| Platform | Catalog maturity | Actual submit path today | Evidence / gap |
|---|---|---|---|
| workday (CIBC, TD) | `human_reviewed_submit` | Browser fill path exists, but the recorded dry-runs used the **snapshot** `WorkdayAdapter` (offline HTML); live not reached. Workday Q&A entries showed `DOM: ✗` / `not_evaluated` (read-back did not confirm). | 2026-12-19: 6 dry-runs, 0 live. Fix Workday DOM read-back, then navigate+fill+attach+submit a distinct posting. |
| indeed | `dry_run` | No native submit. External ATS redirect / SmartApply handoff only. | Fixture tests only. Must hand off to a submit-capable destination adapter preserving job identity. |
| linkedin | `dry_run` | No native submit. Multi-step Easy Apply + auth/anti-bot fail-closed handoff only. | Fixture tests only. Hand off to destination ATS. |
| glassdoor | `dry_run` | No native submit. Inline form / external ATS redirect handoff only. | Fixture tests only. Hand off to destination ATS. |

Note: `workday`/`greenhouse`/`workable`/`breezy`/`recruitee`/`smartrecruiters` are
`human_reviewed_submit`; `ashby`/`lever` are `dry_run` (ashby's historical live submissions
predate the rewrite); `icims`/`oracle`/`taleo` are `detect_only`. The three read-only
adapters (LinkedIn/Indeed/Glassdoor) cannot autonomously submit natively — per the blueprint
their journey completes by routing to the employer's submit-capable ATS.

## HX-01 notes

- The current build is `main` at `ecbb5a5` plus the HX-02 change on
  `feat/hx02-context-dev-recovery`.
- Open PR #60 (DRAFT) carries the original `work/contextdev-discovery-fallback-20261123`
  branch (136874a) into `main`. That verified branch is NOT an ancestor of the port:
  the port re-applies and hardens it onto current `main` (`4ced048`), so PR #60's head
  should be superseded by `feat/hx02-context-dev-recovery` or closed in favour of it.
  Decision belongs to the project owner; no push to a draft branch was made unilaterally.
- The beta roster is **not yet frozen**. The list above is the inventory of
  known routes; HX-08 must approve a dated subset before test round one.
- The earlier roadmap's "passed" labels for Workday / LinkedIn / Indeed /
  Glassdoor / government submission overstate current code: those modules are
  read-only extraction or snapshot dry-run adapters and do not submit today.

## HX-02 handoff — Context.dev fallback (work item)

| Field | Value |
|---|---|
| Work identity | HX-02 · Context.dev posting-recovery fallback · `feat/hx02-context-dev-recovery` (off `main` `ecbb5a5`) |
| Current state | Implemented, integrated and offline-verified. Recovery is wired end-to-end through `discover_run` (`_context_dev_recover` → `enrich_record` → `append_audit`); the full `v2` suite passes (1183 passed, 1 skipped) and `test_context_dev.py` passes 35/35 including the reproducible integration recovery, budget cap, outage and identity-mismatch cases. |
| Last verified point | Offline tests `v2/tests/test_context_dev.py` (35 passed); full `v2` suite 1183 passed, 1 skipped. Working tree clean of unrelated edits: an unstaged deletion of `HunterXJob-Kilo-Roadmap.md` was restored (unrelated work preserved). The HX-02 port is committed on `feat/hx02-context-dev-recovery`, not yet merged to `main`. |
| What changed | Ported and hardened the verified `work/contextdev-discovery-fallback-20261123` branch onto `main`: `v2/app/context_dev.py`, `Settings` fields in `v2/app/config.py`, wiring in `discover_run`, `.env.example` documentation, tests. Merged main's later hardening (SSRF-safe fetch, retries/circuit breakers, extra ATS sources, SMTP config). |
| Remaining gap | No live Context.dev call has been made from current `main` (needs an owner-approved key and call budget). Recovery is wired at discovery time only (not for already-stored incomplete jobs). |
| Next action | With owner-approved key and budget, run `discover_run` with `CONTEXT_DEV_ENABLED=true` on a known incomplete public posting, confirm fields are recovered and audited in `data/context_dev_retrievals.jsonl`, and record the evidence. The offline recovery integration test already passes; this last step only proves a live Context.dev call and key entitlement. |
| Autonomy impact | Removes the manual step of repairing incomplete postings when the fallback is enabled. If the fallback cannot recover identity or requirements, the posting stays pending (never closed, never submitted). |
