# Milestone 04 — Test Round 1 Matrix (HX-08)

**Created:** 2026-12-21  
**Revision under test:** `feat/hx02-context-dev-recovery` (update SHA before starting Round 1)  
**Roster reference:** [BETA_ROSTER.md](BETA_ROSTER.md) (19 routes)  
**Release rule:** Dry-run first on every route, then live submission on distinct eligible requisitions under local live controls (`ALLOW_LIVE_SUBMISSION=true`, `APPLICATION_MODE=autonomous`). Never submit twice to the same requisition.

## Step Columns (End-to-End Acceptance Test — Blueprint §5)

1. **Discover** — Source, employer, job ID, location, requirements, deadline, destination captured.
2. **Target** — Approved preferences/exclusions applied; duplicate cross-posts merged.
3. **Dry-Run** — Full accessible form inspected; stopped before submit; zero live submission created.
4. **Auth/Profile** — Session reused or created; profile read back in fresh session; resume attached.
5. **Tailor/Attach** — Job-specific resume/cover letter verified; exact file slots confirmed.
6. **Fill/Read-back** — All required fields (incl. EN/FR & conditional) filled and verified in DOM.
7. **Interrupt** — Any CAPTCHA/MFA/OTP saved progress, handed off or auto-recovered, resumed once.
8. **Submit/Receipt** — Duplicate check passed; submitted once; confirmation/receipt ID saved.
9. **Track/Follow-up** — Status checked; due follow-up scheduled/dispatched (stops on terminal state).
10. **Report** — Counts reconciled in weekly report JSON + Markdown + autonomy rate.

## Round 1 Execution Matrix

| Route ID | Family | Target | Mode | 1.Disc | 2.Tgt | 3.Dry | 4.Auth | 5.Docs | 6.Fill | 7.Int | 8.Sub | 9.Trk | 10.Rpt | Defect / Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| BR-ASHBY-01 | Company | Float | Dry → Live | PENDING | PENDING | PASS (2026-12-19) | N/A | PARTIAL (CL=No) | PARTIAL (FR salary fixed in `81e6db3`) | PENDING | PENDING | PENDING | PENDING | Re-run FR salary & CL attachment |
| BR-ASHBY-02 | Company | Oscilar | Dry → Live | PENDING | PENDING | PASS (2026-12-19) | N/A | PARTIAL (CL=No) | PASS (DOM ✓) | PENDING | PENDING | PENDING | PENDING | Verify live receipt on current revision |
| BR-GH-01 | Company | Wealthsimple | Dry → Live | PENDING | PENDING | PENDING | N/A | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Verify Greenhouse API + browser fallback |
| BR-GH-02 | Company | Interac | Dry → Live | PENDING | PENDING | PENDING | N/A | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Verify EN/FR screening questions |
| BR-LEVER-01 | Company | Active Lever target | Dry → Live | PENDING | PENDING | PENDING | N/A | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Pick named target before Round 1 |
| BR-BANK-RBC | Bank/WD | RBC | Dry → Live | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Workday shared layer + RBC specifics |
| BR-BANK-TD | Bank/WD | TD Bank | Dry → Live | PENDING | PENDING | FAIL (DOM ✗ 2026-12-19) | PENDING | PENDING | FAIL (`field_not_found`) | PENDING | PENDING | PENDING | PENDING | Trace headed Playwright after chooser |
| BR-BANK-BNS | Bank/WD | Scotiabank | Dry → Live | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Workday shared layer + BNS specifics |
| BR-BANK-BMO | Bank/WD | BMO | Dry → Live | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Workday shared layer + BMO specifics |
| BR-BANK-CIBC | Bank/WD | CIBC | Dry → Live | PENDING | PENDING | FAIL (DOM ✗ 2026-12-19) | PENDING | PENDING | FAIL (`field_not_found`) | PENDING | PENDING | PENDING | PENDING | Trace headed Playwright after chooser |
| BR-LI-01 | LinkedIn | Easy Apply | Dry → Live | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Multi-step wizard + session reuse |
| BR-LI-02 | LinkedIn | External redirect | Dry → Live | PENDING | PENDING | UNIT-PASS (`b0c2ac3`) | Per dest | Per dest | Per dest | PENDING | PENDING | PENDING | PENDING | Verify live redirect to employer ATS |
| BR-IN-01 | Indeed | SmartApply | Dry → Live | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Native submit + OTP email ingestion |
| BR-IN-02 | Indeed | External redirect | Dry → Live | PENDING | PENDING | UNIT-PASS (`b0c2ac3`) | Per dest | Per dest | Per dest | PENDING | PENDING | PENDING | PENDING | Verify live redirect to employer ATS |
| BR-GD-01 | Glassdoor | Native apply | Dry → Live | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Native form + receipt capture |
| BR-GD-02 | Glassdoor | Recovery + redirect | Dry → Live | PENDING | PENDING | UNIT-PASS (`b0c2ac3`) | Per dest | Per dest | Per dest | PENDING | PENDING | PENDING | PENDING | Context.dev live pending API key |
| BR-GOV-GC | Gov | GC Jobs | Dry → Live | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | EN/FR narratives + account persistence |
| BR-GOV-OPS | Gov | OPS | Dry → Live | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Account login + screening Q&A |
| BR-GOV-OTT | Gov | City of Ottawa | Dry → Live | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | PENDING | Account login + screening Q&A |

## Cross-Cutting Verification Cases (Run in Round 1)

- [ ] **HX-02 Complete posting** — original posting used, Context.dev not called.
- [ ] **HX-02 Recoverable partial posting** — offline-verified (`test_context_dev.py`, 35/35); live call pending owner key.
- [ ] **HX-02 Conflicting / expired / outage** — posting remains pending, never closed, never submitted.
- [ ] **HX-04 Session expiry & OTP recovery** — expired cookie triggers re-auth/OTP ingestion and resumes once.
- [ ] **HX-04 Profile read-back** — fresh session confirms saved name, contact, employment, resume match approved profile.
- [ ] **HX-06 EN/FR Answers Vault** — French salary, availability, work auth, sponsorship, fintech narrative verified.
- [ ] **HX-07 Autonomy metric & JSON report** — `to_json()` outputs structured dicts; `autonomy_metrics` reports exact counts or `untested`.
