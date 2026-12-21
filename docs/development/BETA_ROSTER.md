# HunterXJob Version 1.00 BETA — Proposed Finite Route Roster

**Draft date:** 2026-12-21  
**Proposed by:** HX-01 (Integration lead) & HX-08 (Test and release lead)  
**Approval status:** PENDING PROJECT OWNER APPROVAL (freeze before Milestone 04 Test Round 1)  
**Blueprint reference:** [EXECUTION_BLUEPRINT.md](../../EXECUTION_BLUEPRINT.md) §5 ("Portal coverage and acceptance")

> **Freeze rule:** Once approved, this list is fixed for Version 1.00 BETA. Any newly discovered employer routes go into the Milestone 11 backlog without moving the beta deadline. Any failure on a route listed below blocks beta until fixed and re-verified on a fresh eligible posting. Never apply twice to the same requisition for testing.

## 1. Company ATS Routes (Direct Employer Portals)

| Route ID | Portal Family | Named Employer / Host | Destination Path | Underlying ATS | Auth Required | Owner | Acceptance Test |
|---|---|---|---|---|---|---|---|
| BR-ASHBY-01 | Company ATS | Float (`jobs.ashbyhq.com/float`) | Direct apply | Ashby | No | HX-03 | Discover → tailor EN/FR docs → dry-run DOM read-back → live submit + receipt |
| BR-ASHBY-02 | Company ATS | Oscilar (`jobs.ashbyhq.com/oscilar`) | Direct apply | Ashby | No | HX-03 | Discover → tailor docs → dry-run DOM read-back → live submit + receipt |
| BR-GH-01 | Company ATS | Wealthsimple (`careers.wealthsimple.com` / `boards.greenhouse.io/wealthsimple`) | Direct apply | Greenhouse | No | HX-03 | Discover → tailor docs → dry-run DOM read-back → live submit + receipt |
| BR-GH-02 | Company ATS | Interac (`careers.interac.ca` / `boards.greenhouse.io/interac`) | Direct apply | Greenhouse | No | HX-03 | Discover → tailor docs → dry-run DOM read-back → live submit + receipt |
| BR-LEVER-01 | Company ATS | Lever hosted board (selected active target from approved shortlist) | Direct `/apply` | Lever | No | HX-03 | Discover → tailor docs → dry-run DOM read-back → live submit + receipt |

## 2. Big 5 Bank Portals (Workday Shared Layer + Employer-Specific Checks)

| Route ID | Portal Family | Named Employer / Host | Destination Path | Underlying ATS | Auth Required | Owner | Acceptance Test |
|---|---|---|---|---|---|---|---|
| BR-BANK-RBC | Bank / Workday | RBC (`jobs.rbc.com` / `rbc.wd3.myworkdayjobs.com`) | Account + multi-step apply | Workday | Yes (account) | HX-03 / HX-04 | Account login/reuse → profile read-back → Apply Manually → multi-step fill → attach → review → submit + receipt |
| BR-BANK-TD | Bank / Workday | TD Bank (`jobs.td.com` / `td.wd3.myworkdayjobs.com`) | Account + multi-step apply | Workday | Yes (account) | HX-03 / HX-04 | Account login/reuse → profile read-back → Apply Manually → multi-step fill → attach → review → submit + receipt |
| BR-BANK-BNS | Bank / Workday | Scotiabank (`careers.scotiabank.com` / `scotiabank.wd3.myworkdayjobs.com`) | Account + multi-step apply | Workday | Yes (account) | HX-03 / HX-04 | Account login/reuse → profile read-back → Apply Manually → multi-step fill → attach → review → submit + receipt |
| BR-BANK-BMO | Bank / Workday | BMO (`careers.bmo.com` / `bmo.wd3.myworkdayjobs.com`) | Account + multi-step apply | Workday | Yes (account) | HX-03 / HX-04 | Account login/reuse → profile read-back → Apply Manually → multi-step fill → attach → review → submit + receipt |
| BR-BANK-CIBC | Bank / Workday | CIBC (`careers.cibc.com` / `cibc.wd3.myworkdayjobs.com`) | Account + multi-step apply | Workday | Yes (account) | HX-03 / HX-04 | Account login/reuse → profile read-back → Apply Manually → multi-step fill → attach → review → submit + receipt |

## 3. Job Aggregators (Native + External Redirect)

| Route ID | Portal Family | Platform / Host | Path Variant | Auth Required | Owner | Acceptance Test |
|---|---|---|---|---|---|---|
| BR-LI-01 | LinkedIn | `www.linkedin.com` | Native Easy Apply (multi-step) | Yes (session/account) | HX-03 / HX-04 | Auth/session reuse → Easy Apply steps → resume/answers → submit + receipt (or logged beta handoff) |
| BR-LI-02 | LinkedIn | `www.linkedin.com` | External ATS redirect | Optional | HX-03 | Preserve `original_job_id` → route to destination ATS (`_route_external_ats`) → complete on employer ATS |
| BR-IN-01 | Indeed | `ca.indeed.com` | Native Indeed Apply / SmartApply | Yes (session/OTP) | HX-03 / HX-04 | Auth/session reuse → SmartApply inline Q&A → attach → submit + receipt |
| BR-IN-02 | Indeed | `ca.indeed.com` | External ATS redirect | No | HX-03 | Preserve `original_job_id` → route to destination ATS → complete on employer ATS |
| BR-GD-01 | Glassdoor | `www.glassdoor.ca` | Native apply form | Yes (session/account) | HX-03 / HX-04 | Auth/session reuse → native form fill → attach → submit + receipt |
| BR-GD-02 | Glassdoor | `www.glassdoor.ca` | Public posting recovery + external ATS redirect | No | HX-02 / HX-03 | Recover missing fields via Context.dev when enabled → route to employer ATS preserving identity |

## 4. Canadian Government Portals (Federal, Provincial, Municipal)

| Route ID | Portal Family | Portal / Host | Path | Auth Required | Owner | Acceptance Test |
|---|---|---|---|---|---|---|
| BR-GOV-GC | Government | GC Jobs (`jobs.gc.ca` / `emplois.gc.ca`) | Account + screening narratives + attachments | Yes (account) | HX-03 / HX-04 | Sign-in → profile read-back → EN/FR screening narratives → attach → submit + confirmation |
| BR-GOV-OPS | Government | Ontario Public Service (`gojobs.gov.on.ca`) | Account + application form | Yes (account) | HX-03 / HX-04 | Sign-in → profile read-back → screening Q&A → attach → submit + confirmation |
| BR-GOV-OTT | Government | City of Ottawa (`cityofottawa.hua.hrsmart.com` / `ottawa.ca`) | Account + application form | Yes (account) | HX-03 / HX-04 | Sign-in → profile read-back → screening Q&A → attach → submit + confirmation |

## 5. Deferred to Milestone 11 Backlog (Not Blocking v1.00 BETA)

- Additional banks/insurers: National Bank (`carrieres.nbc.ca`), Desjardins (`emplois.desjardins.com`), Tangerine, EQ Bank, Payments Canada, Mastercard, Visa, Manulife, Sun Life, Canada Life.
- Municipal/provincial Quebec portals: Ville de Gatineau (`gatineau.cvmanager.com`), Québec Emploi (`quebecemploi.gouv.qc.ca`).
- Detect-only enterprise ATS: iCIMS, Oracle Recruiting Cloud, Taleo.
- Medium ATS batch: BambooHR, Teamtailor, Rippling, Pinpoint, JazzHR, Workable, Breezy, Recruitee, SmartRecruiters.

## Approval Sign-Off

- [ ] Project owner approves this 19-route frozen beta roster for Milestone 04 Test Round 1.
- Approval date: `__________`
- Notes / substitutions: `__________`
