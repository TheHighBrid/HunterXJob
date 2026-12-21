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

## HX-03 reproduction — Workday field-not-found (2026-12-21)

Query of the local run database `data/hunterxjob-v2.db` (`application_question_audits`)
reproduces the 2026-12-19 `DOM: ✗` entries with a single, consistent cause:

| Platform | Audits | DOM verified | error_code |
|---|---|---|---|
| ashby | 76 | 69 | (matched) |
| greenhouse | 15 | 14 | (matched) |
| workday | 40 | **0** | `field_not_found` (30), `file_input_not_found` (10) |

Every Workday audit is at `wizard_step: 1`, `control_type: unknown`, `truth_guard_status:
not_evaluated`, with the correct answer present in the Knowledge Book (e.g. `first_name`
= "Mohamed", `authorized_to_work` = "Yes", `resume`/`cover_letter` = tailored PDFs).
So the answers are resolved but **the browser fill never locates the Workday controls or
file inputs at runtime**. The offline fixtures (`workday_apply_step1.html`,
`workday_container_wrapped_automation_ids_and_radios`) pass, so the selector resolver and
read-back logic work on flat/nested HTML — the production trigger is not a selector syntax
problem. Likely runtime causes to rule out next (do not repeat blind attempts): the form is
not yet present/visible when filling starts, the apply flow lands on the chooser/login wall
rather than Step 1, or the form lives in a frame not yet registered in `page.frames` at
fill time. Next action: reproduce with a headed run on a real BMO/CIBC Workday posting with
playwright tracing + per-frame logging, capture which frame/step holds the controls, then fix
and add a regression fixture.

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

## HX-03 / HX-06 / HX-07 fixes verified offline (2026-12-21)

| Work item | Fix | Evidence |
|---|---|---|
| **HX-07** · Report JSON serialization | `v2/app/reporting_engine.py:to_json()` now serializes nested `ApplicationQASummary` / `QAEntry` slotted dataclasses via `dataclasses.asdict()` instead of Python `repr()` strings. | `tests/test_blueprint_hx_fixes.py::test_report_to_json_serializes_nested_qa_summaries` |
| **HX-06** · French salary & bilingual narratives | `v2/app/knowledge_book.py` now recognizes French salary/compensation (`salaire`, `rémunération`, `prétentions salariales`, `taux horaire`), availability (`date de début`, `préavis`, `disponibilité`), and fintech experience prompts (`_looks_french()`), and prevents behavioral narrative fallback from populating salary fields. Fixes the 2026-12-19 Float bilingual dry-run defect. | `tests/test_blueprint_hx_fixes.py::test_knowledge_book_handles_french_salary_and_experience` |
| **HX-03** · Workday automation alias | Added missing `"email"` (`email`, `emailAddress`, `primaryEmail`, `contactInfoSection_email`) to `_WORKDAY_AUTOMATION_ALIASES` in `v2/app/browser_filler.py`. Runtime Workday field-not-found diagnosis on live postings remains open pending headed trace. | `tests/test_blueprint_hx_fixes.py::test_workday_automation_aliases_include_email` |
| **HX-03** · Aggregator external ATS routing | `LiveFormProvider._route_external_ats()` in `v2/app/real_forms.py` now routes LinkedIn, Indeed, and Glassdoor `external_ats_redirect` results directly to the destination submit-capable ATS fetcher, preserving `original_job_id`, `routed_from_platform`, `routed_from_url`, and `external_ats_url`, blocking aggregator-to-aggregator loops, and keeping the handoff on fetch failure. | `tests/test_blueprint_hx_fixes.py::test_aggregator_redirect_routes_to_destination_ats_and_preserves_identity`, `test_aggregator_redirect_blocks_loop_and_keeps_handoff_on_error` |
| **HX-06** · Answer Vault EN/FR key aliases | Added French canonical `_KEY_ALIASES` in `v2/app/answer_vault.py` mapping French work-auth, sponsorship, citizenship, clearance, salary, hourly rate, availability, bilingual, resume, and contact keys to the same canonical keys as English. | `tests/test_blueprint_hx_fixes.py::test_answer_vault_maps_french_aliases_to_canonical_keys` |
| **HX-07** · Blueprint autonomy metrics | Added `compute_autonomy_metrics()` and `PeriodReport.autonomy_metrics` in `v2/app/reporting_engine.py`, reporting `untested` when eligible due is 0 and exact percentage/counts in JSON & Markdown per blueprint Section 7. | `tests/test_blueprint_hx_fixes.py::test_compute_autonomy_metrics_untested_and_measured` |

## Headed Workday live trace & M01–M03 deliverables (2026-12-21)

### Live headed Playwright dry-run trace (no submission)
1. **Expired BMO posting (`R260031986-1`)**: Navigating directly to `.../apply` rendered Workday's SPA 404 shell (`data-automation-id="invalid-content"`, `"The page you are looking for doesn't exist."`).
2. **Active CIBC posting (`Director-Business-Continuity_2625099-1`)**: Starting on the job detail page, clicking `[data-automation-id="adventureButton"]`, and invoking `_advance_workday_chooser()` landed cleanly in the main frame (`0` iframes) on `/en-US/search/job/.../apply/applyManually` (6-step progress bar: Create Account/Sign In → My Information → My Experience → Application Questions → Voluntary Disclosures → Review).
3. **Critical DOM selectors captured from live CIBC Workday**:
   - Email: `input[data-automation-id="email"]` (`type="text"`, `name=""` — NOT `type="email"`).
   - Password / verify: `input[data-automation-id="password"]`, `input[data-automation-id="verifyPassword"]`.
   - Create Account: `input[data-automation-id="createAccountCheckbox"]`, `[data-automation-id="createAccountSubmitButton"]`.
   - **Honeypot trap**: `input[name="website"][data-automation-id="beecatcher"]` (`visible: true` — must NEVER be filled).

### Deliverables completed in this batch
- **HX-01 / HX-08**: Proposed dated 19-route beta roster in [BETA_ROSTER.md](BETA_ROSTER.md) and Milestone 04 matrix in [TEST_ROUND_1_MATRIX.md](TEST_ROUND_1_MATRIX.md) (pending owner approval).
- **HX-02**: Checked `v2/.env` (boolean only, zero secrets printed): `CONTEXT_DEV_API_KEY` is currently empty/missing and `CONTEXT_DEV_ENABLED` is unset, so Context.dev stays offline-verified (`test_context_dev.py`, 35/35) until the owner provides an API key.
- **HX-03**: Added `v2/app/portal_submission.py` (`PortalSubmissionSpec`, `run_native_submission`, `is_honeypot_field`) covering LinkedIn Easy Apply, Indeed SmartApply, Glassdoor, GC Jobs, OPS, City of Ottawa, and Big 5 banks (RBC, TD, Scotiabank, BMO, CIBC) with strict fail-closed live gating, kill-switch checks, challenge detection, Workday `beecatcher` honeypot skip, and `submission_uncertain` classification. Updated `browser_filler.py` with `WORKDAY_START_APPLY_SELECTORS` (`adventureButton`) and `WORKDAY_HONEYPOT_SELECTORS` (`beecatcher`).
- **HX-04**: Hardened `v2/app/portal_auth.py` with real live Workday signup/email/verifyPassword selectors, `is_storage_state_expired()`, and `verify_profile_readback()`. Added EN/FR `extract_otp_code()`, `extract_verification_link()`, and `match_otp_email()` (domain/staleness/single-use filtering, zero secret logging) to `v2/app/inbox_matcher.py`.
- **PR #60**: Per owner decision, PR #60 (`work/contextdev-discovery-fallback-20261123`) is to be superseded/closed in favour of `feat/hx02-context-dev-recovery` once ready for merge.
- **Tests**: `v2/tests/test_m01_m03_contracts.py` (11/11 passed).

Full `v2` suite verified on `feat/hx02-context-dev-recovery`: **1193 passed, 1 skipped, 8 deselected, 0 failed**.

### Remaining gaps blocking Milestone 10 (Version 1.00 BETA) and Milestone 11 (100% autonomy)

- **HX-03 (Workday live runtime)**: Headed Playwright trace on a real CIBC/TD/BMO Workday posting to confirm which frame/step holds controls after `_advance_workday_chooser`, then re-run dry-run + live confirmation under live controls.
- **HX-02 (Context.dev live verification)**: Owner-approved API key and budget to execute one live `discover_run` with `CONTEXT_DEV_ENABLED=true` on a known incomplete posting.
- **HX-04 / HX-08**: Freeze the dated beta roster of named employers/portals before test round one; verify credential/login persistence, email/OTP recovery, and profile read-back across Workday, government, and bank routes.
