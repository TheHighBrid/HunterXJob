# HunterXJob | Execution blueprint

**Review draft 02 (revised) · 20 December 2026 · Approved for rollout**  
**Current focus** · Milestones 01–03 in parallel, starting with portal integration, posting recovery and required account access  
**Next release** · Version 1.00 BETA, conditional on Milestone 10, followed by Milestone 11 autonomy closure

> **The project is complete only when HunterXJob operates with 100% autonomy.** From discovery through weekly reporting, the system must carry out the full job application process without human intervention. A beta release is an intermediate achievement. A recurring manual step, however small, keeps the final objective open.

## 1. What “resume work” means

Continue the earliest unfinished work whose dependencies are ready. After beta, continue Milestone 11 until autonomy is proven. Start with the next unclaimed, unblocked assignment in that checkpoint. Read the last handoff and inspect the existing implementation before changing anything. If a task is already underway, coordinate with its owner or take a separate dependency.

**Immediate priority.** Complete the application process across Workday, Indeed, LinkedIn, Glassdoor, government, company and bank portals. In parallel, finish or repair the Context.dev fallback for incomplete public postings. Keep the portal work moving while the fallback is being resolved. Harden the integrated process, then give the Answers Vault a dedicated hardening pass before final testing.

### Two decisions govern delivery

| Decision | Required result | What remains open |
|---|---|---|
| Release Version 1.00 BETA | Every route on the frozen beta list repeatedly completes the full workflow with saved evidence. A necessary CAPTCHA or similar handoff may occur if the system pauses, resumes and finishes correctly. | Each human intervention remains a documented obstacle to autonomy. |
| Declare the project complete | The full workflow operates across the entire required scope with zero human steps, zero unresolved manual dependencies and repeatable evidence. | Any remaining intervention or unproven route prevents completion. |

A handoff can satisfy the beta recovery test. It always counts as an intervention when measuring autonomy. No milestone, workaround, release decision or change of team can lower the final standard.

## 2. Starting position

**Evidence reviewed on 20 December 2026.** This is a planning baseline. No new live applications or certification tests were run for this review.

| Area | Evidence | Decision for the incoming team |
|---|---|---|
| Code baseline | Local main was at [91712c6](https://github.com/TheHighBrid/HunterXJob/commit/91712c6). [GitHub main was three commits ahead](https://github.com/TheHighBrid/HunterXJob/compare/91712c6...73c001a), with changes confined to two documentation files. | Check current branches, open work and local changes before claiming files. Preserve uncommitted work. |
| Earlier results | The [28 October roadmap](https://github.com/TheHighBrid/HunterXJob/blob/91712c6/docs/ROADMAP_STATUS.md) records 17 verified live submissions across five employers and 10 successful autonomous dry runs. | Retain the earlier evidence. Identify which routes and versions it covers before crediting a current checkpoint. |
| Recent execution | The 19 December local report recorded nine shortlisted jobs, six completed dry runs, Ashby and Workday navigation, 14 active review tasks and zero live submissions or confirmations at generation time. | Review the six runs and classify the pending tasks. The report was generated during the day and does not establish an all-day result or a failure cause. |
| Portal coverage | The LinkedIn, Indeed and Glassdoor form modules describe read-only extraction. Workday, Canadian government, authentication, profile and answer modules already exist. | Trace each actual application route. Distinguish a parsed form, a filled draft, a submission attempt and a confirmed application. |
| Context.dev | Verified `work/contextdev-discovery-fallback-20261123` at `136874a`. The branch contains an opt-in public posting client, discovery integration, settings and offline tests. Its tip is outside the inspected local main history. | Compare the branch with current main before porting changes. Test the existing implementation first. Keep this item open until a reproducible recovery test passes. |

**Local evidence:** `v2/reports/2026-12-19.md`. Keep applicant data and raw form answers out of shared status updates. Share a redacted evidence reference.

## 3. Assignments and ownership

These are proposed responsibilities. On approval, assign one named person or model to each active work item. One contributor can hold several roles. Each deliverable has one accountable owner.

| ID | Accountable role | First deliverable and boundary |
|---|---|---|
| HX-01 | Integration lead | Reconcile existing work, identify the current build and open one coverage record per portal route. Own shared interfaces and resolve overlapping changes. |
| HX-02 | Posting recovery owner | Reproduce an incomplete public posting, reconcile the verified Context.dev branch with main and demonstrate recovery with source evidence. Own posting completeness. |
| HX-03 | Portal owners | Claim one route each under HX-03. Extend its existing adapter through navigation, field entry, attachment, submission and receipt capture. Reuse shared services. |
| HX-04 | Account and profile owner | Own registration, credentials, sign-in, session restoration, automated email/OTP retrieval, profile completion and resume persistence across portals. |
| HX-05 | Targeting and documents owner | Apply the approved targeting rules and produce the job-specific resume and cover letter. Supply the correct document versions to each adapter. |
| HX-06 | Answers Vault owner | Resolve application questions from verified facts, collect failures during testing and lead the final Vault hardening pass. |
| HX-07 | Application tracking owner | Own application identity, duplicate prevention, confirmation storage, status checks, follow-ups and weekly reporting. |
| HX-08 | Test and release lead | Maintain the test matrix, independently verify fixes, run all three rounds and present the release decision with evidence. |

**First work sequence after approval**

1. HX-01 checks current branches, local changes, open pull requests, existing tickets and the last run. Match existing items to these IDs before creating new ones.
2. HX-03 traces Workday from the last recorded run and checks the three read-only adapters for existing submission paths elsewhere. Assign government, bank and company routes separately so shared platforms are tested once at the common layer and again for employer-specific differences.
3. HX-02 compares `v2/app/context_dev.py`, `discovery.py`, `config.py`, the environment example and `v2/tests/test_context_dev.py` against main. Reuse existing changes, check disabled and enabled behavior, and verify recovery against an incomplete public posting. HX-08 captures the baseline cases and expected results before fixes land.
4. HX-04 through HX-07 identify reusable services and report missing interfaces to HX-01. Implement against one agreed interface for each shared function. Portal owners retain responsibility for portal-specific behavior.

## 4. Roadmap to beta and full autonomy

01–03 run concurrently by route. HX-03 starts public discovery while HX-04 starts account and profile work. If a form requires login, run 02 immediately, then 03 as needed, then return to 01 to verify the actual form. A sign-in screen alone cannot close 01. A route enters 04 as soon as its own 01–03 checks pass. Other routes continue independently.

04–10 retain their sequence. HX-08 verifies each checkpoint against the frozen beta list. A failed check reopens the affected work and its dependent tests. Log autonomy gaps from the first run. Start eliminating them as soon as practical and carry every unresolved item into 11.

| Milestone | Lead | Required work | Evidence required to advance |
|---|---|---|---|
| **01 · Configure and integrate portals** | HX-01 with HX-02 and HX-03 | Configure, implement, verify, test and harden each portal adapter. Cover public postings, native forms, redirects, routing and Context.dev recovery. | Each beta route has an owner and a repeatable test reaching the correct form after any required account setup. Complete, recoverable and unresolved postings behave correctly. |
| **02 · Establish credentials and login** | HX-04 | Identify existing accounts, register where needed, store username and password references securely, sign in, reuse sessions and recover from expiry. | Test sign-in, repeat access, expiry and verification handling. Confirm the intended account and portal. No duplicate account or exposed secret. |
| **03 · Create and complete profiles** | HX-04 with HX-05 | Create or update each profile with verified personal details, contact information, employment history, required information and resume. | Reopen the profile in a fresh session and compare saved values and uploaded documents with the approved profile. Record routes that have no persistent profile. |
| **04 · Test round one** | HX-08 | Run the complete application workflow on every new route. Dry-run first, then verify submission on distinct eligible opportunities under existing live controls. | Record expected and actual outcomes for each step, including failures, handoffs, attachment checks, confirmations and tracking. A failed test becomes a defect. |
| **05 · Repair test failures** | HX-01 with the responsible owner | Reproduce failures, identify root causes, patch the responsible component and add a regression test for each defect. | Original failures pass on replay. Link the change, test and evidence to the original issue. Unresolved failures stay open. |
| **06 · First hardening pass** | HX-01 | Strengthen the integrated workflow against interruptions, changed forms, redirects, session expiry, upload errors, duplicate attempts and missing receipts. | Controlled failures recover without losing progress, changing applicant facts or submitting twice. Uncertain outcomes remain visible. |
| **07 · Test round two** | HX-08 | Repeat round one on the hardened build. Add fresh postings, alternate form paths, interrupted sessions and previously failed cases. | Compare both rounds by route. Verify previous fixes and identify remaining application questions and recurring failure patterns. |
| **08 · Second hardening pass** | HX-01, then HX-06 | Resolve round-two findings across the system. Finish with dedicated Answers Vault hardening using questions collected in both rounds. | Previously blocked questions pass, unfamiliar variants are tested and conflicting or missing facts never produce invented answers. List every remaining intervention. |
| **09 · Third and final test** | HX-08 | Freeze the candidate revision. Repeat the full workflow on every required route with fresh eligible cases and all regression tests. Verify follow-up execution and the weekly report. | Produce a route-by-route release record for this exact revision. Any subsequent fix invalidates affected results and requires another final verification. |
| **10 · Decide on Version 1.00 BETA** | HX-08 recommends, project owner decides | Apply the release criteria below. Release only when the evidence establishes reliable end-to-end operation. Otherwise activate Plan B or C. | Record the decision, revision, evidence, outstanding autonomy gaps and next accountable owner. A hold includes a specific recovery checkpoint. |
| **11 · Eliminate remaining human steps** | HX-01 accountable, HX-08 verifies | After beta, work through the intervention records and outstanding routes using Section 7. Automate each dependency and test the original failure condition. | Repeatable 100% autonomy across the full scope, with no manual dependency, excluded route or unresolved outcome. |

## 5. Portal coverage and acceptance

Keep one record for each distinct application path. An employer may use Workday while sourcing candidates through LinkedIn. Link both parts of that journey to the same job and application record.

| Portal family | What the owner must demonstrate |
|---|---|
| Workday | Employer-specific account and profile, application entry, resume parsing corrections, multi-step forms, review, submission and candidate status. |
| Indeed | Native application and employer redirects, preserving job identity, screening answers, attachments and confirmation. |
| LinkedIn | Easy Apply and external applications, including multi-step questions, uploaded documents and the final application state. |
| Glassdoor | Public posting recovery, native forms where offered and correct routing to the employer’s application system. |
| Government | Federal, provincial and municipal routes, including GC Jobs, Ontario Public Service and City of Ottawa. Verify screening narratives, required documents and status tracking. |
| Company portals | Direct employer sites and hosted applicant tracking systems, including shared implementations such as Ashby. Verify employer-specific fields and receipts. |
| Bank portals | Each targeted bank’s account, profile, screening questions, documents, submission and status path, including any shared recruiting platform. |

Freeze the beta list before round one. HX-01 proposes a finite list in Linear and HX-08 checks coverage. The project owner approves a dated version covering every family above, named government portals, named target companies and banks, and each selected native or redirect path. Record employer, destination, route ID, owner and acceptance test. Select actual employers from the approved target list. The roster is pending approval. No open-ended category counts as a test case.

After the freeze, add new employer routes to the Milestone 11 backlog without moving the beta deadline. A new failure on an already listed route, including a changed redirect or a shared defect affecting that route, still blocks beta. Keep failed routes on the list. Report beta coverage and total known coverage separately. All routes remain in final scope. If a feature genuinely does not exist on a route, document the observed behavior and how the underlying task is completed.

### The end-to-end acceptance test

1. **Discover and validate.** Capture source, employer, job ID, location, requirements, deadline when present and the application destination. Resolve missing decision-critical information before scoring.
2. **Target and shortlist.** Apply the approved preferences and exclusions. Record the decision and reason. Match duplicate listings across job boards and employer sites.
3. **Dry-run.** Inspect the entire accessible form, identify required questions and documents, and stop before submission. Verify the dry run created no live application.
4. **Authenticate and prepare.** Sign in or create the correct account when required, including earlier in the flow if the portal requires it. Complete the profile and restore any saved progress.
5. **Tailor and attach.** Generate a resume and cover letter specific to the verified posting. Check factual accuracy, employer, role and file version. Confirm each supported attachment appears in the correct slot.
6. **Fill and review.** Complete every required step, including conditional questions. Read back saved values, parsed resume fields, selections, narrative answers and attachments before submission.
7. **Handle interruptions.** At a required human verification step, save progress, request only the necessary action and resume the same application. Recheck the job, account, form and submission state.
8. **Submit once and prove it.** Check for an existing application first. Save the portal receipt, reference number, confirmation email or equivalent reliable evidence with the job ID and time. A click alone proves only an attempt.
9. **Track and follow up.** Recheck status, record changes, schedule and execute appropriate follow-ups under the approved rules, and stop follow-ups after a terminal outcome. Verify a due follow-up actually runs.
10. **Report weekly.** Reconcile counts with individual records. Include discovery, shortlists, dry runs, attempts, confirmations, unresolved outcomes, duplicates, handoffs, status changes, follow-ups, blockers and autonomy results by route.

### Two critical controls

**Incomplete public postings · HX-02.** Use the original posting first. If critical fields are missing, invoke the verified Context.dev fallback and match returned content to the same employer and requisition. Retain source references and record which fields were recovered. Test a complete posting, a recoverable partial posting, conflicting sources, an expired listing and a service outage. If identity or requirements remain uncertain, keep the job pending and continue with other jobs. A successful alternate source does not close the Context.dev assignment.

**Answers Vault · HX-06.** Map equivalent English and French wording to the same verified fact. Distinguish similar questions with different meanings, such as total experience versus experience in a particular role. Test dates, numbers, yes/no, multiple choice, free text, screening narratives, conditional fields and length limits. Check that the portal retained the intended answer.
- **Hard facts.** Retrieve verified degrees, dates, work authorization and credentials. Derive years of experience only from relevant verified periods without double counting. Reconcile gaps against approved records. If a material conflict remains, flag only the affected answer, hold that submission and continue other jobs. Save verified corrections with regression tests.
- **Open-ended questions.** Automatically compose a role-specific answer from the verified Vault and resume in the requested language. Select relevant examples, respect length limits and check every factual claim. Missing prewritten wording never requires a handoff. Omit unsupported details. If a required fact is genuinely unavailable, apply the hard-fact rule.
- **Mixed questions.** Resolve factual conditions first, then write the explanation. In round three, test unseen English and French prompts, contradictory dates and a question combining a numeric threshold with an example.

## 6. Plans A, B and C

| Plan | Trigger | Required response | Return condition |
|---|---|---|---|
| **A · Complete the existing implementation** | The route can progress through the intended workflow. | Reuse working code, complete missing steps and proceed through the eleven milestones. | Continue while evidence supports advancement. |
| **B · Recover the affected route** | A specific failure blocks one step or portal. | Preserve the application state. Assign the defect to its component owner, use the recovery action below and continue unrelated routes. | Replay the failed case and a fresh equivalent case. Verify downstream steps before closing the defect. |
| **C · Reassess the approach** | A repaired failure recurs, a dependency cannot provide the required capability, or testing exposes a structural autonomy gap. | Hold the affected release decision. HX-01 obtains an independent review, identifies the failed assumption and compares alternative engineering designs against the same acceptance test. Prototype the smallest viable change on the blocked route. | Document the selected design and trade-offs. Return to the earliest affected milestone, repeat dependent tests and rerun final verification. |

**Plan B recovery actions**

| Failure | Immediate response |
|---|---|
| Incomplete posting or unavailable fallback | Check the public employer listing for the same requisition. Preserve unresolved fields and retry later. Keep the fallback defect assigned. |
| Login, CAPTCHA, MFA or identity check | HX-04 identifies the challenge and attempts automatic recovery using the methods in Milestone 11. If a person is still required during beta, save progress, complete the handoff, resume once and log the remaining dependency. |
| Changed form, rejected answer or wrong attachment | Reinspect the affected step, correct the field mapping, verified fact or file version, then read it back before continuing. |
| Timeout after submission | Mark the outcome uncertain. Reconcile portal history and confirmation messages before considering another attempt. Never retry while the outcome is unclear. |
| Missing status or failed follow-up | Recover from the last verified event, check whether the action already occurred and reconcile the weekly report. |

**Plan C autonomy escalation.** Plan C must produce a tested engineering solution, not a passive waiting state. Whenever a verification check, anti-bot gate or recurring manual step blocks unattended execution, HX-04 and the route owner actively evaluate and prototype the highest-reliability autonomous path: persistent authenticated sessions, automated email/OTP code ingestion, browser-session hygiene, direct employer ATS routing for the same requisition, or project-owner-approved automated challenge handlers. Verify job identity, destination and confirmation. A direct employer submission can complete the job journey while the original aggregator route is being repaired. Log the active experiment, owner and target verification date, continue unrelated routes in parallel, and iterate until the human step is eliminated. Repeating the same failed attempt is not a recovery plan, and the 100% autonomy objective is never redefined downward.

## 7. Release scorecard and final measure

**Version 1.00 BETA requires all checks below on the approved frozen list.** The proposed minimum for repeatability is a successful full run in both rounds two and three on distinct eligible opportunities per required route. This gives “reliably” a reviewable meaning. Never apply twice to the same job for testing.

- [ ] All required portal families and distinct routes have evidence. Unverified listed routes block beta. Later discoveries remain visible in Milestone 11.
- [ ] The full acceptance test passes, including tailored documents, saved confirmation, status tracking, follow-up and weekly reporting.
- [ ] Required handoffs resume correctly. Each intervention has a reason, owner and path toward elimination.
- [ ] No unresolved defect can cause a false answer, wrong application, lost submission, duplicate, false confirmation or missing required step.
- [ ] The release record identifies the tested revision, test cases, outcomes and evidence. The project owner has reviewed the decision.

**Hold the beta** if any required check fails or lacks evidence. Record the failed step, impact, owner, recovery plan and next test. A high aggregate success rate cannot override a blocked portal.

### Milestone 11 | Autonomy closure

At beta release, HX-01 reconciles every recorded intervention, outstanding route and unresolved outcome with a Linear owner. Group repeat incidents by root cause and link each affected journey. Prioritize shared causes by the number of journeys blocked. Review open dependencies weekly. No item closes because it stopped appearing in routine runs.

| Owner | Work to complete | Proof required |
|---|---|---|
| HX-04 | Automate account setup, session persistence, refresh and recovery. Implement email verification links and one-time code retrieval via automated inbox/IMAP/API polling and persistent session management. | Exercise fresh setup, expiry, delayed delivery, stale codes and account mismatch. Match each message to its pending request. Keep codes and secrets out of logs. Resume exactly once. |
| HX-04 with HX-03 | Classify verification challenges automatically. Use persistent authenticated sessions, browser-session hygiene, direct ATS routing, or project-owner-approved automated challenge handlers to eliminate manual verification. Escalate any persistent challenge under Plan C until resolved. | Reproduce the triggering condition and prove unattended completion of the affected route. A person solving a challenge or a run that never encountered it cannot close the item. |
| HX-02, HX-05 and HX-06 | Remove manual posting repair, document corrections and answer-writing steps. | Replay each incident, then pass an unseen case with verified facts and no editing. |
| HX-03 and HX-07 | Integrate outstanding routes and eliminate manual submission reconciliation, status checks, follow-ups and report corrections. | Demonstrate one confirmed application per eligible job and reconcile every due action against saved evidence. |
| HX-08 | Independently replay original failure cases and verify fresh journeys across the full inventory. | Publish intervention counts, coverage gaps and the autonomy calculation. Reopen regressions immediately. |

**Proposed final evidence window.** Require at least two consecutive complete weekly reporting cycles at 100%, plus independent tests of every known intervention trigger and route. Extend observation for any missing evidence. A regression restarts the clean window after repair. Continue monitoring after closure.

### How to measure 100% autonomy

Track each unique job journey from discovery through its latest required action. Merge duplicate listings under one identity. Count a correctly rejected job as an autonomous screening decision only. Report it separately so rejections cannot inflate application success.

**Application autonomy rate** = eligible application journeys completed through every due step without human action ÷ all eligible application journeys due for evaluation × 100.

Count blocked, abandoned, uncertain and human-assisted journeys in the denominator. Keep future obligations visible and reassess each journey when follow-up or reporting becomes due. Report a period with no eligible cases as **untested**. Show counts alongside percentages for every portal and overall.

**Final completion requires** repeated 100% results across the full scope, autonomous discovery and targeting, zero manual setup or recovery dependencies in operation, and verified tracking, follow-ups and weekly reports. A single successful run or a period without a challenge cannot establish that a known dependency has been removed.

## 8. Coordination and handoff after approval

Update work status once, in Linear. Link GitHub changes and test evidence to the issue. Use linked views or automated summaries for everything else. No manual cross-posting is required. Until approval, this document remains a review draft.

| Workspace | Authoritative use |
|---|---|
| GitHub | Versioned blueprint, code, tests, pull requests and redacted verification evidence. Link each change to the corresponding work item. |
| Local project | Implement and test the claimed change against a recorded revision. Preserve unrelated edits. Record the branch and outstanding local work before handoff. |
| Linear | One active record per deliverable or defect. Maintain accountable owner, milestone, dependencies, status, acceptance checks and evidence links. |
| Notion | Read-only onboarding summary with links to the blueprint and live Linear views. No separate task list. |
| Slack | Alerts for blockers, handoffs and release decisions with links to Linear or GitHub. No separate status updates. |

**Before starting:** Read the approved revision, check the active milestone and search by portal, job step and failure signature. Reuse an existing issue or pull request. Claim ownership and list the files or shared interfaces affected. Resolve conflicting instructions with the integration lead before changing shared behavior.

**Before handing off:** Update the same work item. Distinguish implemented, tested and verified live. A model or teammate should be able to continue from the next action without reconstructing the previous session.

| Required handoff field | What to record |
|---|---|
| Work identity | Milestone, work item, portal, route and accountable owner |
| Current state | Ready, in progress, blocked, awaiting verification or verified |
| Last verified point | Branch, revision, last successful step, test result and evidence link |
| Remaining gap | Expected versus actual behavior, impact, attempted fixes and approaches already ruled out |
| Next action | One concrete action, responsible owner, dependency and the result that will close the checkpoint |
| Autonomy impact | Human steps still required, reason, recovery plan and test for eliminating them |

**Decision requested:** Approve the ten beta milestones, Milestone 11, proposed evidence windows and Linear ownership model for rollout. Approve the named beta roster separately before round one. The final objective remains fixed at **100% autonomous operation**.
