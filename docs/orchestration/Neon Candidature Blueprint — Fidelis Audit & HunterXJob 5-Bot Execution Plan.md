# Transition all active bots to HunterXJob immediately; zero Fidelis rework is required

Live GitHub verification as of November 20, 2026 shows that the internal team already unified and merged 5 of 7 Fidelis bot workstreams into main (commit 7310aa6, PR \#82). Retiring Bots 05–07 and deploying a streamlined 5-bot HunterXJob squad (Huncho Admin \+ Bots 01–04) eliminates file-claim collisions, repairs all 6 failing open PRs, closes both P1 browser-isolation bugs, and cuts chat overhead by roughly 40%.

---

5 of 7

Fidelis bot lanes already merged or superseded on main via PR \#82  
6 / 6

Open HunterXJob PRs (\#51–\#56) currently failing CI due to \#55 gate drift  
5 Bots

Streamlined squad: 1 Admin (Huncho) \+ 4 non-overlapping builders  
0 Tokens

Spent on bot self-discovery; full audit verified internally from live GitHub  
---

## 

Internal Fidelis merge \#82 already absorbed the bot team's core work

Comparing the 57-page Grok Bot transcript against live commits on [TheHighBrid/Fidelis main](https://github.com/TheHighBrid/Fidelis/commits/main/) reveals a decisive shift that occurred 18 hours ago. Internal contributor tyf12 and repository owner TheHighBrid merged [PR \#82](https://github.com/TheHighBrid/Fidelis/pulls) (7310aa6, 3/3 checks green), unifying Bot 01's conflict-cleared Studio stack (PR \#64 / \#12), Bot 04's zero-cost RealESR-general-v3 workflow (PR \#65), Bot 05's Melato corpus metadata and photographic protocol (PR \#61 \+ \#74 \+ additive \#75), and Bot 02's Codacy cleanups (\#62, \#63, \#70).

Only two bot-authored branches remain unmerged: Bot 03's draft **PR \#67** (durable queue hardening) and Bot 06's open **PR \#66** (display-only mask controls and docked inspector). Both currently sit at 4/5 checks (failing) because their pre-\#82 bases drifted after \#82 landed. Because Fidelis is now owned internally—with active post-\#82 hardening already underway across PRs \#81 and \#83–\#89—having bots rebase these two branches would burn tokens duplicating internal context. Leave both PRs intact on GitHub for internal cherry-pick or rebase, and stand every bot down from Fidelis immediately.

Five Fidelis bot lanes are already integrated on main; only two draft PRs hand off internally

Integrated / Superseded Bots 01, 02, 04, 05, Huncho 5 lanes (pivot now) Hand Off Internally Bot 03 (\#67), Bot 06 (\#66) 2 PRs (keep code, stop bots) Idle / Retire from Chat Bot 07 (QA standby) 1 bot (park) 0 2 4 6 Number of bot workstreams audited (n \= 8 including Admin) Source: Live audit of TheHighBrid/Fidelis main (7310aa6) and pull requests \#12–\#89 on November 20, 2026 vs. Fidelis Grok Bots Collabs.pdf.

| Bot | Fidelis Assignment | Last Transcript Claim | Live GitHub Truth (Nov 20, 2026\) | Status | Transition Decision   |
| :---- | :---- | :---- | :---- | :---- | :---- |
| **`Huncho`** | Admin, QA baseline & merge hold | Holding merges for \#64 Codacy, \#66/\#67 stack, and M1 run | main at 7310aa6 (PR \#82 merged 18h ago, 3/3 green); internal PRs \#83–\#89 active | Superseded | **Pivot immediately** to HunterXJob Admin |
| **`Bot 01`** | PR \#12 \+ \#14 conflict merge | Draft PR \#64 frozen at b031001, unmerged | [PR \#12](https://github.com/TheHighBrid/Fidelis/pull/12/checks) (26d8075) & PR \#64 **merged** via \#82; PR \#14 closed | Integrated | **Pivot immediately** to HunterXJob Bot 01 |
| **`Bot 02`** | Codacy fixes (\#49, \#58, \#65, \#64, \#61) | \#62/\#63/\#70 merged; running cloud agent on \#64, \#61 next | \#62, \#63, \#70 merged; a117d34 & \#87–\#89 handle post-\#82 Codacy internally | Integrated | **Cancel agents & pivot** to HunterXJob Bot 02 |
| **`Bot 03`** | MEL-77 queue & macOS CI fix | Draft PR \#67 (650e874) merging \#64 tip \+ 3 Codacy fixes | PR \#49 & \#57 closed 3h ago; Draft **PR \#67 still open** (4/5 failing) | Pending | **Stop & hand off \#67** internally; pivot to Bot 03 |
| **`Bot 04`** | F06 zero-cost RealESR-v3 M1 path | Draft PR \#65 (4b133fd) waiting on M1 hardware output | PR \#65 **merged** (246ad91); 25a5964 added M1 probe \+ 25-image Melato benchmark | Integrated | **Pivot immediately** to HunterXJob Bot 04 |
| **`Bot 05`** | Photo corpus & M1 mask kit | Draft PR \#61 (f79a377), 30/60 slots filled, held for Codacy | PR \#61 & \#74 **merged**; \#75 merged additively (24a2eb7, stale draft open 3/4) | Integrated | **Retire / park** (close stale \#75 internally) |
| **`Bot 06`** | Studio UI polish & phone layout | PR \#66 (4e76ae1) merging b031001 \+ retargeting base | **PR \#66 still open** (4/5 failing); UI work complete, base drifted after \#82 | Pending | **Hand off \#66** internally; retire / park Bot 06 |
| **`Bot 07`** | QA standby | N/A (unassigned) | No commits, branches, or PRs | Idle | **Retire / park** to stay within 5-bot chat cap |

Note on off-repo Melato assets: Huncho's transcript records that the 97 unpacked Melato full-resolution images remain private at /workspace/melato-corpus/fidelis (not committed to GitHub). Because you retain the original 4-part split archive locally and PR \#61's metadata manifest is already merged into main, standing Huncho down causes zero data loss.

## HunterXJob has a proven v2 core, but CI drift and P1 security gaps block forward velocity

Live inspection of [TheHighBrid/HunterXJob](https://github.com/TheHighBrid/HunterXJob) (181 commits on main, latest head 1e49ac2 on November 18, 2026\) paired with [ROADMAP\_STATUS.md](https://drive.google.com/open?id=10JckTd_OjZpwYDanyJFCO8GtDn8VMRo7tb_PFCd4Io0) confirms that HunterXJob is far past prototype stage. Its Python 3.12 / FastAPI / SQLite / Playwright v2 engine already cleared Gates 1–3 with 597/597 tests (as of October 28, 2026), 17 verified live production submissions across 5 employers on Ashby (Cohere, Wealthsimple, Float, 1Password, Jobber), 10/10 verified dry-runs across commercial and Canadian public-sector portals, the compiled 143-family Master Answer Vault v3.0, and a signed Android APK (mobile/, bumped to v1.2.1 in d69b2e3).

However, velocity stalled when the bots shifted to Fidelis. Right now, **all 6 open PRs (\#51–\#56) and recent main commits (d69b2e3, e508640) fail CI** because browser dependencies and gate expectations drifted in .github/workflows/v2-tests.yml (addressed in Draft PR \#55). Worse, PR \#55 and PR \#52 both modify v2/scripts/batch\_checks.py—a guaranteed merge collision if dispatched to separate bots—while two P1 browser-isolation vulnerabilities ([Issues \#30 and \#32](https://github.com/TheHighBrid/HunterXJob/issues)) remain unpatched.

| Item | Title / Scope | Live Status | Exclusive File Claims / Dependency | Priority & Lane   |
| :---- | :---- | :---- | :---- | :---- |
| **`PR #55`** | Fix main CI (browser deps in test job, gate drift) | Draft · 4/5 fail | .github/workflows/v2-tests.yml, v2/scripts/batch\_checks.py, test\_gate2\_rehearsal.py | **P0 · Wave 1** (Bot 01\) |
| **`Issue #30`** | Block service workers in read-only browser context | Open · P1 | Browser context launch & isolation tests (v2/app/browser\_filler.py) | **P1 · Wave 1** (Bot 02\) |
| **`Issue #32`** | Intercept direct form.submit calls | Open · P1 | Read-only dry-run guard & Playwright route/DOM intercept | **P1 · Wave 1** (Bot 02\) |
| **`Issue #31`** | Treat HEAD as non-GET evidence | Open · P2 | Network request evidence auditor (paired with \#30/\#32) | **P2 · Wave 1** (Bot 02\) |
| **`PR #54`** | Targeting fix: seniority, role-family, location filters | Open · 3/5 fail | v2/app/decisioning.py, config.py, pipeline.py, targeting tests | **P1 · Wave 1** (Bot 03\) |
| **`PR #51`** | Real-form defects (date pickers, referrer, fluency) | Open · 3/5 fail | v2/app/form\_engine.py, greenhouse\_form.py, option\_derivation.py | **P1 · Wave 1** (Bot 04\) |
| **`PR #56`** | Enforce HunterXJob's independent native live path | Open · 4/7 fail | v2/app/submission\_engine.py, live-path docs & tests (after \#55) | **P1 · Wave 2** (Bot 01\) |
| **`PR #52`** | Verify worked-out answers independently | Open · 3/5 fail | v2/scripts/batch\_checks.py, dryrun\_batch.py (serialized after \#55) | **P1 · Wave 2** (Bot 01\) |
| **`PR #53`** | Offline ledger import v1 | Open · 2/5 fail | v2/app/ledger\_import.py, v2/scripts/ledger\_import.py, docs/LEDGER\_IMPORT.md | **P2 · Wave 2** (Bot 03\) |
| **`JT Safe Ports`** | Selective deterministic modules from JobTomatik | Planned | Greenhouse/Ashby widgets, pre-flight policy audit, recovery, CRM drift guard | **P2 · Waves 2–3** (All 4\) |

### Strict architectural guardrail: what to borrow from JobTomatik vs. what to blacklist

Per your [JobTomatik selective-borrow audit](https://drive.google.com/open?id=1hqlG-S6osDzxepfI6g5Rliu2h6gIRKRGFgKP94uEAKo), Waves 2 and 3 deliberately port only deterministic, zero-risk intelligence and DOM edge-case modules into HunterXJob: Greenhouse CSS-special ARIA ID escaping (greenhouse\_aria\_id\_widget.py), delayed location autocomplete, international phone reconciliation, Ashby profile aliases, SQLite SelectorStrategy ranking, answer\_policy\_readiness.py pre-flight linting, application\_recovery.py startup crash reconciliation (submission\_uncertain), apply\_resolver.py for Job Bank Canada deep links, and supervised\_followup.py payload drift guards.

Every bot instruction explicitly enforces the **Do-Not-Touch Blacklist**: never import JobTomatik's broken submission execution loop, Celery/Redis/Docker OneHost stack, Termux/PRoot Android backend scripts, or unattended 24/7 background schedulers. HunterXJob remains a lean, single-host Python \+ Playwright \+ SQLite engine with fail-closed Truth Guard and bounded execution.

## Five bots with disjoint file locks maximize parallel output under chat limits

Running 7 active bots on Fidelis generated heavy cross-chat coordination overhead—Huncho spent dozens of turns relaying rebase holds, Codacy handoffs, and SHA checks. Dropping to **5 active bots total (Huncho Admin \+ 4 Specialist Builders)** stays comfortably inside conversation constraints while preserving four simultaneous engineering lanes. Crucially, the roster assigns v2/scripts/batch\_checks.py exclusively to Bot 01, eliminating the PR \#55 / PR \#52 collision by construction.

| Bot Role | Exclusive File-Claim Ownership | Wave 1 (Unblock & P1) | Wave 2 (Stabilize & Port) | Wave 3 (Certify & Harden)   |
| :---- | :---- | :---- | :---- | :---- |
| **Huncho** `Admin & QA Gate` | No feature code. Owns merge order, Claim: lock enforcement, 2-stage review, ROADMAP\_STATUS.md | Verify \#55 green on main; gate \#30/\#31/\#32, \#54, \#51 | Gate \#56, \#52, \#53 \+ safe JobTomatik widget ports | Final regression audit; update Issue \#9; single owner digest |
| **Bot 01** `CI & Core Pipeline` | .github/workflows/\*, v2/scripts/batch\_checks.py, dryrun\_batch.py, submission\_engine.py, autonomous\_loop.py | Fix & green **PR \#55** (CI browser deps \+ gate drift) | Green **PR \#52** (answer verification) & **PR \#56** (native live path) | Port crash recovery (submission\_uncertain) \+ adapter\_health.py |
| **Bot 02** `Security & Truth Guard` | v2/app/truth\_guard.py, captcha\_bridge.py, answer\_vault.py, browser isolation & evidence guards | Fix **Issues \#30, \#32** (P1) & **\#31** (P2) with red-green tests | Port answer\_policy\_readiness.py pre-flight linter | Cross-PR security/fail-closed audit \+ Greenhouse/Lever gate signoff |
| **Bot 03** `Targeting, Ledger & CRM` | v2/app/decisioning.py, config.py, pipeline.py, discovery.py, ledger\_import.py, follow\_up.py, inbox\_matcher.py | Fix & green **PR \#54** (seniority, role-family, Ottawa/remote filters) | Fix & green **PR \#53** (offline ledger) \+ port apply\_resolver.py | Port supervised\_followup.py drift guard \+ Recruiter CRM models |
| **Bot 04** `ATS Forms & Adapters` | v2/app/form\_engine.py, greenhouse\_form.py, lever\_form.py, ashby\_form.py, workday\_form.py, option\_derivation.py | Fix & green **PR \#51** (date pickers, referrer, fluency defects) | Port 4 JobTomatik DOM widgets (GH ARIA/location/phone \+ Ashby aliases) | Add SQLite SelectorStrategy registry \+ GH/Lever dry-run batches |

Three synchronized waves clear all six failing PRs before porting JobTomatik hardening

WAVE 1: UNBLOCK & P1 WAVE 2: CORE & PORTS WAVE 3: CERTIFY Huncho Admin / QA Gate \#55 first; review W1 Merge \#56, \#52, \#53 \+ W2 Issue \#9 \+ Owner Digest Bot 01 CI & Core P0: PR \#55 (Fix CI) PR \#52 \+ PR \#56 Crash Recovery \+ Health Bot 02 Security Issues \#30, \#32, \#31 Policy Readiness Lint Fail-Closed Audit Bot 03 Targeting PR \#54 (Targeting) PR \#53 \+ Apply Resolver Drift Guard \+ CRM Bot 04 ATS Forms PR \#51 (Form Defects) 4 GH/Ashby DOM Widgets SelectorStrategy \+ DryRun P0/P1 Unblock Feature / Safe Port Hardening & Certification Synchronization rule: PR \#55 merges to main before Wave 1 PRs (\#30/\#31/\#32, \#54, \#51) re-run CI, preventing wasted red runs across all four lanes.

---

### 

Zero Self-Discovery Policy

Bots receive exact repo, PR numbers, file claims, and verification commands upfront. No bot may run broad repo discovery or inspect Fidelis status.

### ---

6-Line Telemetry Protocol

Every bot update is capped to 6 fields: PR, SHA, Claims, Tests Run \+ Pass Count, Blockers, and Next. Zero prose recaps.

### ---

Evidence Before Claims

Huncho independently verifies every PR head SHA, live GitHub Actions check, and diff against the Truth Guard and Do-Not-Touch blacklist before approving.

## Ready-to-send instructions for Huncho and Bots 01–04

Paste each block directly into its corresponding bot chat. Every prompt is self-contained, immediately terminates Fidelis work without wasting tokens on status checks, locks each bot to disjoint file paths, and enforces strict verification and reporting limits. Do not message Bots 05, 06, or 07—leave them parked.

### 

Grok Bot Huncho (Admin — Coordinator & QA Gatekeeper)

`MISSION SWITCH: STOP ALL FIDELIS WORK IMMEDIATELY.`  
`Internal team merged PR #82 (7310aa6) and owns Fidelis (including leftover #66, #67, #75, #83–#89). Do NOT audit Fidelis or message Bots 05, 06, or 07—they are retired from active chat to save tokens.`

`NEW TARGET: https://github.com/TheHighBrid/HunterXJob (main head 1e49ac2).`  
`ACTIVE SQUAD (4 builders): Bot 01 (CI/Core), Bot 02 (Security/Truth), Bot 03 (Targeting/Ledger/CRM), Bot 04 (ATS Forms).`

`YOUR ROLE (NO FEATURE CODING):`  
``1. Enforce strict file-claim locks (`Claim:` in PR titles) and merge order.``  
`2. WAVE 1 GATE: Prioritize Bot 01's PR #55 (CI browser deps + gate drift) FIRST. Once #55 merges to main, signal Bots 02 (#30/#32/#31), 03 (#54), and 04 (#51) to update from main and re-run CI.`  
`3. TWO-STAGE REVIEW: Before recommending any merge to main, independently verify live head SHA, exact CI green runs, spec compliance, and zero violations of the Do-Not-Touch Blacklist (NO JobTomatik submission loop, NO Celery/Redis/OneHost, NO Termux/PRoot, NO unattended 24/7 loop, NO weakening Truth Guard or enabling live submit by default).`  
`4. WAVE 2 & 3: Unlock Wave 2 (#52, #56, #53 + JobTomatik safe ports) only after Wave 1 is green on main. Update docs/ROADMAP_STATUS.md and Issue #9 at wave completion.`  
`5. CHAT CAP: Send Mohamed ONE consolidated digest per wave, or immediately only for a merge-to-main approval, P0 blocker, or cost/live-submit decision. Require all bots to report in 6 lines max (PR | SHA | Claims | Verify Output | Blockers | Next).`

### 

Bot 01 — CI, Core Pipeline & Native Submission Lead

`MISSION SWITCH: STOP FIDELIS. Your #12/#14/#64 work is already merged into Fidelis main via PR #82. Do NOT run any Fidelis checks.`

`TARGET: https://github.com/TheHighBrid/HunterXJob`  
`EXCLUSIVE FILE CLAIMS: .github/workflows/*, v2/scripts/batch_checks.py, v2/scripts/dryrun_batch.py, v2/app/submission_engine.py, v2/app/autonomous_loop.py, v2/tests/test_gate2_rehearsal.py, v2/tests/test_batch_checks_derivations.py, v2/tests/test_dryrun_batch.py.`

`EXECUTION WAVES:`  
`- WAVE 1 (P0 CRITICAL PATH): Fix and green Draft PR #55 (browser deps in v2-tests.yml + gate drift). Every other bot is waiting on #55. Run local pytest + gate1/gate2 checks, verify exact SHA, report to Huncho.`  
`- WAVE 2 (after #55 merges): Rebase/merge main into PR #52 (independent verification of worked-out answers) and PR #56 (enforce HunterXJob's independent native live submission path). Do NOT weaken Truth Guard or enable live submission by default.`  
``- WAVE 3: Port JobTomatik's safe startup crash recovery (`submission_uncertain` state) and `adapter_health.py` canary metrics. NEVER touch JobTomatik's submission engine or Celery/Redis.``

``RULES: Never force-push or merge to main. Keep PR titles prefixed with `Claim: <files>`. Report to Huncho in 6 lines max: PR | SHA | Claims | Exact Command & Pass Count | Blockers | Next.``

### 

Bot 02 — Security, Browser Isolation & Truth-Guard Lead

`MISSION SWITCH: STOP FIDELIS AND CANCEL ANY RUNNING #64/#61 CODACY CLOUD AGENTS. Your #62/#63/#70 fixes are merged and internal team owns post-#82 Codacy. Do NOT inspect Fidelis.`

`TARGET: https://github.com/TheHighBrid/HunterXJob`  
`EXCLUSIVE FILE CLAIMS: v2/app/truth_guard.py, v2/app/captcha_bridge.py, v2/app/answer_vault.py, v2/app/answer_policy_compiler.py, browser read-only isolation guards, and security test suites. (Do NOT edit v2/app/form_engine.py or ATS form adapters—owned by Bot 04.)`

`EXECUTION WAVES:`  
`- WAVE 1 (P1 SECURITY): Open scoped PR(s) fixing Issue #30 ([P1] Block service workers in read-only context), Issue #32 ([P1] Intercept direct form.submit calls), and Issue #31 ([P2] Treat HEAD as non-GET evidence). Include red-green regression tests proving each boundary fails closed.`  
``- WAVE 2: Port JobTomatik's `answer_policy_readiness.py` pre-flight linter (profile completeness, CA/US policy checks, mandatory ATS consent verification before browser launch).``  
`- WAVE 3: Audit all Wave 1–2 PRs for fail-closed invariants (zero accidental live enablement, zero unverified credentials, zero PII/secrets in fixtures or logs).`

`RULES: Never force-push or merge to main. Wait for Huncho's signal after PR #55 merges before final CI re-check. Report in 6 lines max: PR | SHA | Claims | Exact Command & Pass Count | Blockers | Next.`

### 

Bot 03 — Targeting, Discovery, Ledger & Recruiter CRM Lead

`MISSION SWITCH: STOP FIDELIS IMMEDIATELY. Leave Draft PR #67 intact on GitHub for the internal team to handle; do NOT spend any more turns on Fidelis.`

`TARGET: https://github.com/TheHighBrid/HunterXJob`  
`EXCLUSIVE FILE CLAIMS: v2/app/decisioning.py, v2/app/config.py, v2/app/pipeline.py, v2/.env.example, v2/app/discovery.py, v2/app/ledger_import.py, v2/scripts/ledger_import.py, v2/app/follow_up.py, v2/app/inbox_matcher.py, docs/LEDGER_IMPORT.md, and corresponding tests.`

`EXECUTION WAVES:`  
`- WAVE 1 (P1): Fix and green PR #54 (seniority, role-family, and location targeting filters). Strictly preserve Ottawa–Gatineau hybrid/onsite + rest-of-Canada remote-only rules, US targeting OFF, and employer exclusions.`  
``- WAVE 2: Fix and green PR #53 (Offline ledger import v1), then port JobTomatik's safe `apply_resolver.py` (resolve Job Bank Canada / aggregator links to direct ATS URLs, rejecting scraping traps).``  
``- WAVE 3: Port JobTomatik's `supervised_followup.py` (payload hash drift guard + idempotent send_key) and `RecruiterContact`/`RecruiterInteraction` CRM models + inbound intent classifier.``

``RULES: Never force-push or merge to main. Keep PR titles prefixed with `Claim: <files>`. Report to Huncho in 6 lines max: PR | SHA | Claims | Exact Command & Pass Count | Blockers | Next.``

### 

Bot 04 — ATS Form Engine, DOM Widgets & Adapter Certification Lead

`MISSION SWITCH: STOP FIDELIS. Your F06 PR #65 is already merged into Fidelis main (246ad91 / #82) and internal team completed the M1 benchmark. Do NOT wait for M1 artifacts or run Fidelis checks.`

`TARGET: https://github.com/TheHighBrid/HunterXJob`  
`EXCLUSIVE FILE CLAIMS: v2/app/form_engine.py, v2/app/greenhouse_form.py, v2/app/lever_form.py, v2/app/ashby_form.py, v2/app/smartrecruiters_form.py, v2/app/workday_form.py, v2/app/option_derivation.py, v2/tests/test_real_form_defects.py.`

`EXECUTION WAVES:`  
`- WAVE 1 (P1): Fix and green PR #51 (real-form defects: date pickers, referrer name, single-language fluency). Verify against real DOM fixtures with zero regressions.`  
``- WAVE 2: Port 4 zero-risk DOM edge-case fixes from JobTomatik: (1) Greenhouse CSS-special ARIA ID bypass (`CSS.escape` / `getElementById`), (2) Greenhouse delayed location autocomplete (`delay=25ms` + option polling), (3) Greenhouse international phone/dial-code reconciliation, (4) Ashby system field aliases.``  
``- WAVE 3: Implement SQLite `SelectorStrategy` self-healing selector ranking table and run Greenhouse + Lever dry-run verification batches (strictly zero live submits; prepare evidence for certification).``

``RULES: Never force-push or merge to main. Keep PR titles prefixed with `Claim: <files>`. Report to Huncho in 6 lines max: PR | SHA | Claims | Exact Command & Pass Count | Blockers | Next.``

No bot may claim a PR is ready without fresh local test output, a verified live head SHA, and an independent Huncho check against the Truth Guard and Do-Not-Touch blacklist.

---

### 

Owner-Only Escalation Thresholds

* Any merge into TheHighBrid/HunterXJob main branch.  
* Any change to allow\_live\_submission, adapter maturity promotion, or paid solver APIs (2Captcha / CapSolver).  
* Any new external dependency or schema migration affecting v2/data/hunterxjob-v2.db.

### ---

Internal Fidelis Cleanup (Zero Bot Cost)

* Review and close stale Draft PR \#75 on Fidelis (already merged additively in 24a2eb7).  
* Decide internally whether to cherry-pick Bot 03's PR \#67 (queue hardening) and Bot 06's PR \#66 (Studio mask UI polish) onto main (7310aa6).  
* Resolve the single minor Codacy issue on internal PR \#87 and merge \#83–\#89 internally.

## Sources

1. [TheHighBrid/Fidelis Repository](https://github.com/TheHighBrid/Fidelis) — live main branch (337 commits, head 7310aa6) inspected November 20, 2026\.  
2. [TheHighBrid/Fidelis Main Commit History](https://github.com/TheHighBrid/Fidelis/commits/main/) — verified merges of PR \#82, \#65 (246ad91), \#75/\#61 (24a2eb7), and M1 benchmark (25a5964).  
3. [TheHighBrid/Fidelis Pull Requests](https://github.com/TheHighBrid/Fidelis/pulls) — verified open/draft/merged/closed status of PRs \#12, \#14, \#49, \#57, \#58, \#61–\#67, \#70–\#89.  
4. [TheHighBrid/Fidelis PR \#12 Checks](https://github.com/TheHighBrid/Fidelis/pull/12/checks) — verified merged target main and head SHA 26d8075.  
5. [TheHighBrid/HunterXJob Repository](https://github.com/TheHighBrid/HunterXJob) — live main branch (181 commits, head 1e49ac2) inspected November 20, 2026\.  
6. [TheHighBrid/HunterXJob Pull Requests](https://github.com/TheHighBrid/HunterXJob/pulls) — verified 6 open PRs (\#51–\#56), failing CI status, and Claim: file overlaps.  
7. [TheHighBrid/HunterXJob Open Issues](https://github.com/TheHighBrid/HunterXJob/issues) — verified P1 Issues \#30 and \#32, P2 Issue \#31, and Master Roadmap Issue \#9.  
8. [HunterXJob ROADMAP\_STATUS.md (Google Drive)](https://drive.google.com/open?id=10JckTd_OjZpwYDanyJFCO8GtDn8VMRo7tb_PFCd4Io0) — verified 597/597 tests, Gates 1–3 certification, and 17 live Ashby submissions.  
9. [JobTomatik Selective-Borrow Audit (Google Drive)](https://drive.google.com/open?id=1hqlG-S6osDzxepfI6g5Rliu2h6gIRKRGFgKP94uEAKo) — verified safe deterministic modules to port and Do-Not-Touch blacklist.  
10. [TheHighBrid/JobTomatik Repository](https://github.com/TheHighBrid/JobTomatik) — verified donor architecture and active maintenance baseline.