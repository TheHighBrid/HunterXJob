# HunterXJob Kilo Execution Brief

Baseline record for the four-phase development roadmap. All work uses synthetic fixtures only — live portal credentials, applicant data, and real submissions are outside this dev session.

---

## Baseline Commit and Environment

- **Repository**: `/Users/tyf12/Downloads/Repositories_Projects/HunterXJob`
- **Main entry point**: `./hunterx` (root bash wrapper → `v2/hunterx`)
- **Python requirement**: 3.12+ (virtualenv at `v2/.venv`)
- **Database**: SQLite at `v2/data/hunterxjob-v2.db`, schema version 6 (migrations v1–v6)
- **Test suite**: `v2/tests/` — 59 test files, pytest with `-m 'not gate1'` (gate1 tests require Playwright Chromium)
- **CI**: `.github/workflows/v2-tests.yml` (ubuntu-24.04, Python 3.12, `pytest -q` + Gate 1 + Gate 2 rehearsal)
- **Adapter catalog**: `v2/app/adapter_runtime.py` — 20+ adapters, maturity ranges from `detect_only` to `human_reviewed_submit`; Ashby claims "17 verified live submissions" (hypothesis to exercise)
- **Answer vault**: `v2/app/answer_vault.py` + `v2/app/vault_store.py` — 143 question families, 63 seeded policies via `./hunterx vault seed`
- **Truth Guard**: `v2/app/truth_guard.py` — fail-closed credential validation (CPA, CFA, P.Eng, Bar, security clearance)
- **State machine**: `v2/app/state_machine.py` — PipelineStage enum with discovered→normalized→eligible→review→scored→shortlisted→approved→preparing→materials_generated→materials_reviewed→ready_to_apply→applying→form_filled→validated→needs_review→submission_uncertain→submitted→confirmed→rejected→withdrawn→failed→duplicate→closed
- **Form adapters**: Ashby (`ashby_form.py`, read-only GraphQL GET), Greenhouse (`greenhouse_form.py`, boards API GET), Lever (`lever_form.py`, /apply page GET)
- **Feature flags**: `v2/app/flags.py` — global_kill_switch, scheduler_paused, allow_live_submission, per-adapter flags
- **Cycle runner**: `v2/app/cycle.py` — discover→liveness→score→prepare→dry_run, bounded, no overlap, scheduler_cycles ledger
- **Evidence**: `v2/app/evidence.py`, `v2/app/evidence_reconciliation.py` — SHA-256 snapshot hashes, confirmation markers (EN/FR), outcome classification

---

## Baseline Commands

| Command | Purpose |
|---------|---------|
| `./hunterx install` | Create venv, install deps, generate API_KEY, verify imports |
| `./hunterx doctor` | Health check: Python, venv, .env, storage, packages, syntax, browser, auth, schema, backups, local AI |
| `./hunterx migrate` | Apply pending schema migrations (backs up first) |
| `./hunterx test` | `pytest -q` (excludes gate1-marked tests) |
| `./hunterx vault seed` | Preview or apply answer vault seed from JSON + Master Policy v3 |
| `./hunterx vault list` | List stored answer policies |
| `./hunterx cycle` | Run one discover/score/prepare/dry-run cycle |
| `./hunterx autonomous-run` | Full discovery-to-submission loop (dry-run by default, `--live` for live) |
| `./hunterx certify` | Generate certification dossier |
| `./hunterx dedup-scan` | Fingerprint postings, link duplicates |
| `./hunterx liveness` | Run due liveness checks |

**To establish baseline** (safe dev setup, no network):
```
cd /Users/tyf12/Downloads/Repositories_Projects/HunterXJob/v2
./hunterx doctor
./hunterx test
```

**To review entry points** (read-only):
- `v2/hunterx` — bash CLI dispatcher (309 lines)
- `v2/app/cli.py` — Python CLI commands (version, migrate, schema, backup, cycle, autonomous-run, certify, dryrun-new-units, etc.)
- `v2/app/db.py` — SQLAlchemy engine, session, migrations, WAL pragmas
- `v2/app/migrations.py` — 6 versioned migrations (baseline→kernel tables), LATEST_VERSION=6
- `v2/app/models.py` — ORM models: Job, Application, AnswerPolicy, ReviewTask, SubmissionEvidence, ProfileFact, ApplicationMaterial, SchedulerCycle, FeatureFlag, SchemaVersion

---

## Phase 1 — Application Hardening and Answer Vault

### Phase 1 Objectives
1. Extend the answer vault with canonical question key, typed value or approved template, source fact IDs, scope (global/jurisdiction/employer/posting), EN/FR aliases, version, verification date, expiry, sensitivity.
2. Normalize each form control using accessible label, locale, help text, required status, visible option IDs and labels, conditional dependencies, and constraints.
3. Resolve from the most relevant approved rule and verified facts; route unknown/conflicting/expired/low-confidence required answers to review queue.
4. Bind final validation to job ID, employer, account, form schema revision, answer set and attachment hashes.
5. Transactional attempt key per applicant + requisition, cross-post alias table, atomic submit claim.
6. Exit gate: test booleans (including false), EN/FR, negation ("prefer not to answer"), ambiguous options, stale/conflicting evidence, reactive fields, uploads, older records, concurrent workers, interrupted submit.

### Phase 1 Files to touch
- `v2/app/migrations.py` — add Migration(7, ...) extending AnswerPolicy + new tables
- `v2/app/models.py` — extend AnswerPolicy, add ApplicationAttempt, CrossPostAlias
- `v2/app/answer_vault.py` — typed values, EN/FR aliases, version/expiry, sensitivity levels, review routing
- `v2/app/vault_store.py` — extended upsert, scope-aware loading
- `v2/app/form_engine.py` — FormControl extensions (accessible_label, locale, help_text, option_ids, conditional_deps, constraints)
- `v2/app/truth_guard.py` — negation handling, prefer-not-to-answer, ambiguous option detection
- `v2/app/pipeline.py` — attempt key binding, submit claim, cross-post dedup
- `v2/tests/` — new/exit-gate tests

### Migration plan (backward-compatible, tested rollback)
- v7 adds nullable columns to AnswerPolicy (version, verification_date, expires_at, sensitivity_level, source_fact_ids, en_label, fr_label, value_type) — existing rows keep working
- v7 creates `application_attempts` (attempt_key, applicant_id, requisition_id, claim_state, claimed_at, submit_boundary_hash) and `cross_post_aliases` (alias_key, primary_requisition_id, source, external_id)
- Rollback: v7 columns are additive; dropping them restores v6 schema. Tables can be dropped in reverse order.

### Exit gate criteria
- All required inputs resolve and pass readback or reach review
- Zero unsupported affirmative claims
- Zero duplicate submissions in test corpus
- Test corpus: real booleans (true/false), EN/FR, negation, "prefer not to answer", ambiguous options, stale/conflicting evidence, reactive fields, uploads, older records, concurrent workers, interrupted submit

---

## Phase 2 — Adaptive Learning and Operating Continuity

### Phase 2 Objectives
1. Persist local state machine: discovered → ranked → drafted → validated → ready/review → submit pending → confirmed/unknown/blocked.
2. Track application outcomes: acknowledgement, screening, interview, rejection, withdrawal, pending.
3. Cluster execution failures by portal, schema fingerprint, stage, error code.
4. Retry transient errors with bounded backoff + jitter; honour quotas and Retry-After; per-adapter circuit breaker.
5. Auth/MFA/challenges to single action queue; unknown submissions to reconciliation; unsupported required questions to review.
6. Local singleton scheduler (existing daemon or macOS launchd): persistent cursors, job leases, heartbeat, restart recovery, per-source pacing.
7. Defaults: discovery every 30 min while awake/allowed, 3 bounded retries for safe reads, daily digest.
8. Resume missed work from last durable cursor after sleep/restart.
9. Local dashboard as default forwarding destination; optional redacted alerts to owner destination.
10. 72-hour shadow soak with no external submissions.

### Phase 2 Files to touch
- `v2/app/state_machine.py` — extend PipelineStage with new stages
- `v2/app/models.py` — ApplicationOutcome, FailureCluster, CircuitBreaker, JobCursor, SchedulerLease
- `v2/app/scheduler.py` — extend with singleton, lease, heartbeat
- `v2/app/cycle.py` — extend cycle with failure clustering, circuit breaker
- New: `v2/app/failure_clusters.py`, `v2/app/action_queue.py`, `v2/app/reconciliation.py`
- `deploy/launchd/hunterxjob.plist` — macOS launchd service

---

## Phase 3 — Precision Targeting and Résumé Alignment

### Phase 3 Objectives
1. Local evidence index from candidate-approved résumé and profile (verified job families, dated roles, skills, achievements, seniority, examples, language evidence).
2. Priority A: banking/payments fraud prevention, fraud detection, fraud investigations, card fraud operations, disputes/chargebacks, fraud team leadership.
3. Priority B: collections, lending/credit operations, financial investigations, risk operations (mandatory requirements must match verified history).
4. Filter out roadmap ownership, product strategy, Product Manager roles; retain "Product Fraud" analyst roles if fraud operations are the actual job.
5. Seed queries EN/FR; Ottawa–Gatineau priority; remote elsewhere in Canada when posting allows; US roles exceptional/review-only.
6. CAD 60,000+ target; posted maximum below floor = veto; missing/ambiguous pay = unknown flag.
7. 100-point fit rubric: 35 duties + 25 qualifications + 20 domain + 10 seniority + 10 preferences.
8. 80+ = application-ready (all policy gates pass), 65–79 = review, <65 = archive.
9. Holdout: 50 realistic postings (mixed EN/FR); ≥90% relevant in top 20, zero hard-gate violations, zero unsupported claims.

### Phase 3 Files to touch
- `v2/app/evidence_index.py` — new: local evidence index from résumé/profile
- `v2/app/decisioning.py` — extend Decision with fit rubric, hard gates, Priority A/B
- `v2/app/targeting.py` — new: seed queries, location filtering, compensation gating
- `v2/tests/` — holdout test with 50 postings

---

## Phase 4 — Platform Rollout and Account Security

### Phase 4 Objectives
1. Wave rollout: Ashby → Lever/Greenhouse → SmartRecruiters → Banks (TD/RBC/BMO/Scotiabank) → Government (GC Jobs/CRA/Ottawa/Gatineau/OPS).
2. Capability record per tenant: public discovery, authenticated status, draft fill, review, submit, receipt verification.
3. Credential onboarding: unique passwords in macOS Keychain/OS credential store; portal-supported tokens or dedicated local browser profile; JIT credential retrieval for permitted password flows.
4. Global submit kill switch; per-portal disable; challenge handoff; receipt matching.
5. Default: discovery or dry-run. Automatic submission only after verified flow + shadow + test + confirmed receipt under owner authorization.

### Phase 4 Files to touch
- `v2/app/adapter_capability.py` — new: capability record per tenant
- `v2/app/credential_store.py` — new: macOS Keychain / OS credential store integration
- `v2/app/kill_switch.py` — extend flags with global submit kill switch, per-portal disable
- `v2/app/redirect_validator.py` — new: validate redirect origins before credentials/upload
- `v2/tests/` — secret redaction, blocked cross-origin redirects, session isolation tests

---

## Definition of Done

- Merge tested changes using the normal HunterXJob CLI and dashboard
- Migrations and rollback tested
- Synthetic fixture coverage (Ashby fixture discovery→receipt verification)
- Ranking holdout report (50 postings)
- Adapter capability table (per tenant, per wave)
- Sanitized CI and soak report
- Local scheduler and credential onboarding instructions
- Operator checklist for reconciling submissions and handling sign-in gates
- Each portal has explicit supported operating mode and matching evidence
- Capabilities requiring unavailable credentials/portal permission/authorized live evidence remain pending

---

## Implementation Results

### Migration Schema
- **Schema version**: 8 (was 6)
- **v7**: Extended `AnswerPolicy` with `version`, `verification_date`, `expires_at`, `sensitivity_level`, `source_fact_ids`, `en_label`, `fr_label`, `value_type`. Created `application_attempts` (transactional attempt key per applicant+requisition) and `cross_post_aliases` tables.
- **v8**: Created `failure_clusters`, `circuit_breakers`, `job_cursors`, `action_queue` tables.
- **Backward-compatible**: All v7/v8 columns are nullable; existing v6 data works without modification. Rollback by dropping v7/v8 tables and columns restores v6 schema.

### Baseline Test Results (Python 3.12.16, no shell restrictions for pytest)
```
Command: /opt/homebrew/bin/python3.12 -m pytest -q
Results: 723 passed, 42 failed (pre-existing), 1 skipped, 8 deselected
```
**Pre-existing failures (not caused by Phase 1 changes):**
- reportlab missing: PDF rendering tests (test_materials.py, test_profile.py, test_autonomous_pipeline.py, test_materials_api.py)
- psutil missing: gate1 process leak tests (test_recovery_gate1.py)
- mac_only_evidence: certification tests need live DB (test_certification_system.py)
- OpenAPI snapshot out of date (test_openapi_snapshot.py)
- API route inventory mismatch (test_remote_api.py)

### Phase 1 Exit Gate Tests (35/35 passed)
```
Command: /opt/homebrew/bin/python3.12 -m pytest tests/test_phase1_exit_gate.py -v
Results: 35 passed, 0 failed
```
Coverage: booleans (true/false), EN/FR labels, negation ("Will you require sponsorship?"), prefer-not-to-answer, ambiguous options (Other/please specify, mismatched IDs), expired/stale evidence, reactive field constraints, uploads, versioned records, concurrent vault access, truth guard CPA enforcement, attempt key determinism/uniqueness, cross-post alias format, confirmed submission cannot be re-claimed, unknown submission goes to reconciliation, concurrent workers cannot both submit (exactly 1 of 5 succeeds), dry run does not consume live claim, boolean false survives readback, exact dropdown selection survives readback, crash recovery (submission lost after accept reconciles to exactly 1 portal submission), retry after unknown does not duplicate submission.

### Storage Migration Tests (12/12 passed)
```
Command: /opt/homebrew/bin/python3.12 -m pytest tests/test_storage.py -v
Results: 12 passed, 0 failed
```
Includes `test_v4_jobs_table_gains_identity_columns_and_backfilled_canonical_ids` updated to expect migrations [5, 6, 7, 8].

### Files Modified
| File | Change |
|------|--------|
| `v2/app/migrations.py` | Added Migration v7 (answer policy extensions + attempt keys + cross-post aliases) and v8 (failure clusters, circuit breakers, job cursors, action queue) |
| `v2/app/models.py` | Extended AnswerPolicy with v7 fields; added ApplicationAttempt, CrossPostAlias, FailureCluster, CircuitBreaker, JobCursor, ActionQueue models; added PipelineStage stages (ranked, drafted, ready_review, submit_pending, submission_unknown, blocked) |
| `v2/app/answer_vault.py` | v7: ValueType enum, sensitivity tiers, Disposition enum, AnswerRecord v7 fields, expiry checks, sensitive provenance, confidence thresholds, EN/FR labels, generated-fact rejection for required fields |
| `v2/app/vault_store.py` | upsert_answer and load_vault pass through v7 fields |
| `v2/app/cli_vault.py` | vault set accepts --version, --verification-date, --expires-at, --sensitivity-level, --source-fact-ids, --en-label, --fr-label, --value-type |
| `v2/app/form_engine.py` | FormControl: accessible_label, locale, help_text, option_ids, conditional_dependencies, constraints |
| `v2/app/ashby_form.py` | Populates v7 form control fields (accessible_label, help_text from descriptionHtml, option_ids, constraints) |
| `v2/app/greenhouse_form.py` | All 3 FormControl creation sites populated with v7 fields |
| `v2/app/lever_form.py` | Both FormControl creation sites populated with v7 fields |
| `v2/app/truth_guard.py` | resolve_negated_boolean, detect_ambiguous_option, is_prefer_not_to_answer, Disposition import |
| `v2/app/pipeline.py` | _claim_attempt_key (atomic INSERT + IntegrityError handling), _finalize_attempt, attempt key claim in execute_apply, submit kill switch check |
| `v2/app/state_machine.py` | ALLOWED transitions for new stages; ranked/drafted/submit_pending/submission_unknown/blocked in DEDUP/CLOSE sources; blocked in INACTIVE_STAGES |
| `v2/app/scheduler.py` | circuit_state, record_failure, record_success, is_circuit_open, get_cursor, advance_cursor, enqueue_action, complete_action; can_run_unattended checks circuit breaker + submit kill switch |
| `v2/app/flags.py` | Added global_submit_kill_switch, per-portal disable flags (td, rbc, bmo, scotiabank, gc_jobs, ottawa_careers, ops_careers, gatineau_careers, quebec_emploi), submit_kill_switch_engaged() |
| `v2/tests/test_storage.py` | Updated migration expectation from [5, 6] to [5, 6, 7, 8] |

### New Files
- `HunterXJob-Kilo-Roadmap.md` (this document, at repo root)
- `v2/app/evidence_index.py`
- `v2/app/targeting.py`
- `v2/app/adapter_capability.py`
- `v2/app/credential_store.py`
- `v2/tests/test_phase1_exit_gate.py`
- `deploy/launchd/hunterxjob.plist`

### Phase 1: COMPLETE

All Phase 1 exit gate criteria met:
- [x] Real booleans including false resolve and pass readback
- [x] EN/FR aliases preserved on resolution
- [x] Negation ("Will you require sponsorship?") derived from correct proposition and jurisdiction
- [x] "Prefer not to answer" distinguished as DECLINED disposition
- [x] Ambiguous options (Other/please specify, mismatched IDs) route to review
- [x] Stale/expired evidence routes to review
- [x] Conflicting/low-confidence evidence routes to review
- [x] Reactive field constraints (min_length) validated
- [x] Uploads (file value type) supported
- [x] Older records preserve version metadata
- [x] Concurrent vault put/resolve is thread-safe
- [x] Confirmed submission cannot be claimed again (RuntimeError on re-claim)
- [x] Unknown submission goes to receipt reconciliation before retry (re-claimable)
- [x] Concurrent workers cannot both submit (exactly 1 of 5 claims succeeds via IntegrityError)
- [x] Dry run does not consume a live claim (claim state remains "claimed")
- [x] Crash after mock portal accepts but before receipt saved: reconciles to exactly 1 portal submission
- [x] Retry after unknown does not duplicate submission (confirm without re-submit)
- [x] Zero unsupported affirmative claims (truth guard blocks unverified CPA)
- [x] Zero duplicate submissions in test corpus

### Pending (Phases 2-4)
- Phase 2: State machine, scheduler, failure clustering (code written, tests not yet added)
- Phase 3: Evidence index, targeting, fit rubric (code written, tests not yet added)
- Phase 4: Adapter capability table, credential store, kill switch (code written, tests not yet added)
- All adapter capabilities remain hypotheses until independently verified
- 72-hour shadow soak not yet run
- 50-posting holdout not yet executed

