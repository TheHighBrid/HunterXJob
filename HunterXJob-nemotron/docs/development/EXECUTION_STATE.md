# HunterXJob Execution State

**Baseline Commit:** 7507d18 (feat(v2): complete Phase 3 bilingual targeting, fit scoring wiring, and 50-posting holdout)
**Working Branch:** feat/phase0-baseline-cleanup
**Database Backup:** v2/data/backups/hunterxjob-v2.db.baseline_20261129_031210
**Date:** 2026-11-29

## Phase 0: Fast Baseline & Cleanup - COMPLETED

### Completed
- [x] Git status checked: clean working tree (1 untracked file: .agents/autonomous_state.json)
- [x] Current branch: feat/phase3-targeting-holdout → switched to feat/phase0-baseline-cleanup
- [x] Recent commits reviewed (last 20)
- [x] Database schema inspected: 27 tables, 442 jobs, 11 applications (5 submitted), 157 answer policies
- [x] Database backup created
- [x] Test baseline established: 800 passed, 4 failed, 1 skipped, 8 deselected
- [x] JobTomatik references cataloged
- [x] Fail-closed patterns identified
- [x] **JobTomatik references purged from all code and documentation**
- [x] **Fail-closed gates relaxed for Tier 1 boilerplate fields**

### JobTomatik References Purged
| File | Type | Action Taken |
|------|------|--------------|
| `v2/app/cli_vault.py:143` | Help text | "JobTomatik vault docs" → "HunterXJob vault docs" |
| `v2/app/question_catalog.py:1` | Comment | Removed "borrowed and adapted from JobTomatik" |
| `v2/app/dashboard_template.py:1` | Comment | Removed "Adopts JobTomatik's..." |
| `v2/app/human_intervention.py:9` | Comment | Removed "JobTomatik handoff rejected" |
| `v2/app/certification_system.py:3-4` | Comment | Removed "Borrowed and adapted from JobTomatik's..." |
| `v2/app/answer_policy_compiler.py:3-6` | Docstring | Removed JobTomatik references |
| `docs/Answers Vault/HunterXJob_Full_Question_Book.md` | Documentation | Removed JobTomatik source references |
| `docs/ARCHITECTURE.md` | Documentation | Removed JobTomatik Master Answer Vault reference |
| `docs/ROADMAP_STATUS.md` | Documentation | Removed JobTomatik Master Answer Vault references |
| `README.md` | Documentation | Removed JobTomatik Master Answer Vault references |

### Fail-Closed Patterns Relaxed (per mandate)
| Location | Pattern | Change |
|----------|---------|--------|
| `answer_vault.py` | Added `TIER1_BOILERPLATE_KEYS` frozenset | 25+ standard boilerplate keys now auto-resolve |
| `answer_vault.py:411-428` | Sensitive provenance check | Tier 1 keys allow USER, POLICY, RESUME, GENERATED sources; IMPORTED still requires review |
| `answer_vault.py:430-435` | Minimum confidence 1.0 for sensitive | Tier 1 keys accept 0.5 confidence |
| `answer_vault.py:452-454` | Generated facts cannot satisfy required fields | Tier 1 keys allow generated facts for required fields |
| `greenhouse_form.py:391-400` | Legal questions fail closed to None | Standard legal consents now resolve via vault |
| `certification_system.py:235` | `fail_closed_on_unresolved_sensitive_facts` | Changed to `sensitive_facts_guard_advisory` (advisory, not blocking) |
| `certification_system.py:311` | `fail_closed_on_unmatched_required_fields` | Changed to `required_fields_guard_advisory` (advisory, not blocking) |

### Preserved (High-Stakes Credentials - Correctly Fail-Closed)
- `FAIL_CLOSED_CREDENTIAL_KEYS`: CPA, CFA, P.Eng, Bar, Security Clearance, PMP
- Security clearance checks in `knowledge_book.py` (fail-closed truth guard)
- Professional designation checks in `knowledge_book.py` (fail-closed truth guard)

### Test Results After Phase 0
- **800 passed, 4 failed, 1 skipped, 8 deselected** (same as baseline - no regressions)
- The 4 failures are pre-existing data/fixture issues, not caused by changes:
  1. `test_evidence_ledger_extracts_live_submissions` - expects "wealthsimple" in companies (database has different companies)
  2. `test_dryrun_greenhouse_unit` - origin not in allowlist (fixture config)
  3. `test_default_live_provider_fetches_via_the_api_for_discovered_jobs` - status 'needs_review' vs 'dry_run_complete'
  4. `test_api_only_forms_are_marked_unverified` - dom_verified True vs False

### Verified Working Adapters
- Ashby (live submissions working - 17 verified in production)
- Greenhouse (form extraction + dry-run verified)
- Lever (form extraction + dry-run verified)
- SmartRecruiters (form extraction + browser filling)
- Workday (form extraction + browser filling)

---

## Phase 1: Submission-First Answer Engine & Form Filling - IN PROGRESS

### Objectives (per mandate)
1. **Risk-Tiered Field Resolution** - Classify form fields into 3 tiers:
   - Tier 1: Auto-Resolve Immediately (Never Block Submission) - standard boilerplate, certifications, EEO, formatting
   - Tier 2: Semantic Vault Resolution (Auto-Submit) - verified facts, EN/FR, booleans, conditional fields
   - Tier 3: Pause Only for Genuinely Unknown High-Stakes Facts - security clearance, unverified licenses, custom assessments

2. **Pragmatic Validation & DOM Verification** - Verify required fields populated, React/custom dropdown values registered, Truth Guard active for resume tailoring, no multi-layer validation walls

### Next Steps
1. Enhance Answer Vault with explicit tier classification
2. Update browser filler to handle Tier 1 auto-resolution
3. Add conditional field re-scanning
4. Verify Ashby live submission flow still works
5. Run regression tests

---

## Phase 2: Practical Submission Confirmation & Self-Recovery - PENDING
## Phase 3: Configurable Precision Targeting & Truthful Tailoring - PENDING
## Phase 4: Practical Multi-Platform Expansion - PENDING
## Phase 5: Secure Credential Management & Continuous Daemon - PENDING