# HunterXJob

**HunterXJob** is an autonomous, self-hosted end-to-end job hunting and application engine designed for precision, strict truthfulness, and zero-touch operation.

HunterXJob is the standalone end-to-end application engine. Its live path is implemented inside this repository; no external job-application engine may own or execute submission, browser handoff, retry, evidence, ledger, or state-machine operations. Existing safety gates remain mandatory. See [native live pathway](docs/LIVE_PATHWAY.md).

It discovers live job postings, evaluates match scores against your verified profile, dynamically tailors ATS-friendly résumés and truthful cover letters, launches an interactive headless browser (Playwright) to fill application forms and attach files, resolves CAPTCHAs, executes verified submissions with cryptographic proof, prevents duplicate submissions across ATS platforms, and manages post-submission follow-ups.

---

## Key Capabilities

* **Autonomous End-to-End Loop**: From discovery $\rightarrow$ fit scoring $\rightarrow$ material tailoring $\rightarrow$ interactive browser form filling $\rightarrow$ local LLM custom question answering $\rightarrow$ CAPTCHA resolution $\rightarrow$ live submit / verified dry-run $\rightarrow$ evidence hashing $\rightarrow$ follow-up cadence tracking.
* **Unified Single-Browser Playwright Automation**: Uses a single browser session (with real Google Chrome channel support in headed mode and anti-bot stealth hardening) to interactively type inputs, navigate combobox/autocomplete dropdowns (`ArrowDown` + `Enter`), click React/Ashby `<label>`-bound radio groups and `button[data-option]` Yes/No toggles, attach generated résumé PDFs and cover letters (`set_input_files`), and verify DOM read-backs with pre- and post-submit full-page screenshots and execution traces.
* **Pre-Submission Truth Guard & Fail-Closed Integrity**: All generated résumé bullets, cover letters, and form answers are strictly audited against verified candidate facts before any application is prepared or submitted. For professional credentials (`cpa`, `cfa`, `p.eng`, `bar`) and security clearances, the system fails closed: if the credential is not in your verified profile, affirmative answers are strictly prohibited and replaced with truthful negative responses.
* **Country-Aware Location Autocomplete**: Resolves location comboboxes (such as Ashby `_systemfield_location`) with country-aware intelligence. Prioritizes the candidate's home country (e.g. Canada over US for Ottawa, Ontario; explicitly penalizing and rejecting Ontario, California), and verifies selected container badge text on DOM read-back.
* **Pre-Launch Commute & Hard Veto Filter**: Evaluates job location type and mandatory qualifications before browser launch. Rejects non-remote roles outside Ottawa–Gatineau and roles requiring unverified credentials before touching the browser.
* **HunterXJob Master Answer Vault (v3.0)**: Integrated comprehensive answer policy system covering **143 question families** with multilingual English/French regex matching, backed by **63 seeded production answer policies** in SQLite and managed via `./hunterx vault`.
* **Candidate Knowledge Book + Local Ollama LLM (`llama3.2:3b`)**: Central factual vault loaded from your verified profile YAML. Deterministically resolves standard ATS screening questions (Canadian/US work authorization, sponsorship, relocation, bilingual English/French proficiency, domain/financial experience, salary expectations, notice period, background check consent) and wires into local **Ollama (`llama3.2:3b`)** (with deterministic heuristic fallbacks) to answer custom behavioral, scenario, and role-specific multiple-choice or open-ended questions.
* **Smart CAPTCHA Bridge & Post-Submit Challenge Hold**: Detects Google reCAPTCHA (v2/v3/Enterprise), hCaptcha, and Cloudflare Turnstile. Automatically ignores passive invisible reCAPTCHA v3 badges so forms submit cleanly, supports automated token injection, and—when an interactive post-submit CAPTCHA puzzle (`bframe` / hCaptcha) appears—automatically holds the headed browser window open for up to 180 seconds for completion before capturing confirmation proof. Includes automatic backoff and retry for transient ATS anti-spam flags.
* **Cross-ATS Deduplication & Submit Guard**: Detects cross-posted or duplicate roles across Greenhouse, Lever, Ashby, SmartRecruiters, and Workday, permanently blocking duplicate submissions.
* **Cryptographic Evidence & Post-Submission Tracking**: Captures confirmation receipt banners, digit-validated candidate reference IDs, pre/post-submit SHA-256 screenshot and DOM hashes, and schedules automated 7-day and 14-day check-in reminders.
* **Multi-Platform ATS Support (Tiered Architecture)**:
  - **Production Certified (Live Submissions Verified)**:
    - **Ashby** (`jobs.ashbyhq.com`) — *17 verified live autonomous submissions in production*
  - **Tier 1: Low-Difficulty Single-Page Platforms (Form Extracted & Live Submit Ready)**:
    - **Lever** (`jobs.lever.co`) — *live submit ready, fixture verified, single-page form*
    - **Greenhouse** (`boards.greenhouse.io`, `job-boards.greenhouse.io`) — *live submit ready, boards API & browser verified*
    - **Workable** (`apply.workable.com`) — *native API v3 form extraction, file upload & combobox fill*
    - **Breezy HR** (`*.breezy.hr`) — *native JSON form extraction & questionnaire fill*
    - **Recruitee** (`*.recruitee.com`) — *native offers API form extraction & open-ended question fill*
  - **Tier 2: Medium-Difficulty Reactive & Portal Platforms (Dry-Run & Browser Fill Ready)**:
    - **SmartRecruiters** (`jobs.smartrecruiters.com`, `careers.smartrecruiters.com`) — *live submit ready & fixture verified*
    - **BambooHR** (`*.bamboohr.com`) — *real-form extraction and single-page fill*
    - **Teamtailor** (`*.teamtailor.com`) — *reactive SPA form fill & attachment handling*
    - **Rippling** (`rippling.com`) — *unified candidate application form fill*
    - **Pinpoint** (`*.pinpointhq.com`) — *custom question sets & single-page fill*
    - **JazzHR** (`*.applytojob.com`) — *classic single-page form fill*
  - **Tier 3: High-Difficulty Enterprise & Multi-Step Portals**:
    - **Workday** (`*.myworkdayjobs.com`) — *multi-step wizard state persistence & data-automation-id mapping*
    - **iCIMS** (`*.icims.com`) — *portal detection & iframe candidate profile handling*
    - **Oracle Recruiting Cloud (ORC)** (`*.oraclecloud.com`, Taleo) — *enterprise candidate flow & session token management*
  - **Canadian Public Sector & Government Portals 🇨🇦 (Ottawa–Gatineau NCR & Provincial)**:
    - **GC Jobs** (`jobs.gc.ca`, `emploisfp-psjobs.cfp-psc.gc.ca`) — *Federal recruitment, PSEA citizenship preference, SLE bilingual profiling, security clearance validation*
    - **City of Ottawa Careers** (`ottawa.ca`, `cityofottawa.hua.hrsmart.com`) — *Municipal NCR bilingual opportunities & HRsmart form extraction*
    - **Ontario Public Service (OPS)** (`gojobs.gov.on.ca`) — *Ontario provincial positions & job ad parsing*
    - **Ville de Gatineau** (`gatineau.ca`, `gatineau.cvmanager.com`) — *Municipal & French-language candidate portal (Outaouais)*
    - **Québec Emploi** (`quebecemploi.gouv.qc.ca`) — *Québec provincial employment portal*

---

## Multi-Platform & Mobile Release (v1.2.2)

HunterXJob is officially available as an Android APK release, a portable browser extension for desktop browsers, web dashboard operations, and planned native releases across iOS, macOS, and Windows.

* **Portable Browser Extension & Autofill Assistant (`extension/`, `releases/HunterXJob-Extension-v1.0.0.zip`)**:
  - Embedded Manifest V3 companion for Chrome, Brave, Edge, and Arc.
  - Quick foreground autofill with **`Alt + Shift + F`** (`⌥ + ⇧ + F` on macOS) on **Indeed**, **LinkedIn (Easy Apply)**, **GC Jobs 🇨🇦**, **Ontario Public Service (OPS)**, **City of Ottawa / Gatineau**, **Canada Job Bank**, and major ATS platforms (**Workday, Greenhouse, Lever, Ashby**).
  - Strictly non-destructive with **Truth Guard** enforcement and an in-page **Pre-Submission Review Drawer** (`Alt + Shift + R` or on-screen floating HUD) so you review all answers before sending.
  - Zero-server portable operation (embedded 129 verified facts & 63 answer policies) plus live daemon sync via `./hunterx extension sync`.
* **Android Native App**: The current build is `com.hunterxjob.app` 1.2.2 (versionCode 6), published as `HunterXJob-v1.2.2-android.apk` on the [v1.2.2-android release](https://github.com/TheHighBrid/HunterXJob/releases/tag/v1.2.2-android) (SHA-256 `4c93a4539ee3ede7437b4ee473f30b4bb7669cc57f4cac1a97632ea472c9e334`). APK binaries are not committed to this repository (`releases/*.apk` is gitignored); the original v1.0.0 build is 1.0.0 (versionCode 1).
* **Monetization & Tiers**:
  * **Free Hunter Tier**: Multi-board job search, fit scoring, form inspection, and up to **2 applications filled per day** with manual human verification. Full unattended autonomy is locked.
  * **HunterX Pro (Unlimited)**: Unlimited daily applications, continuous background scheduler, full autonomous looping, automated submissions, and priority ATS queueing.
* **Cross-Platform Roadmap**:
  1. 📱 **Android**: current app version 1.2.2 (versionCode 6); original v1.0.0 APK released; Google Play Store release in progress.
  2. 🍎 **iOS**: TestFlight & App Store release via Expo iOS framework.
  3. 💻 **macOS Native**: Desktop operations client for Apple Silicon / Intel Macs.
  4. 🪟 **Windows Native**: Windows client for desktop background job hunting.

---

## Current State & Achievements (October 2026)

* **Verification Matrix**: Full autonomous pipeline verified across **585 passing automated tests** (`v2/tests/`).
* **Live Production Submissions Verified**: Executed **17 end-to-end live autonomous submissions** against real employer boards in production (**Cohere**, **Wealthsimple**, **Float**, **1Password**, **Jobber** on Ashby), capturing live confirmation banners, SHA-256 post-submit full-page screenshot proofs, and automated Day 7 / Day 14 follow-up schedules in the SQLite ledger.
* **Truth Guard Hardening**: Enforces fail-closed validation on sensitive certifications (CPA, CFA, Bar, Security Clearance) preventing affirmative answers without verified profile evidence.
* **Country-Aware Location Intelligence**: Eliminates US mismatches (e.g. Ontario, CA) and resolves Ashby `_systemfield_location` dropdowns with container badge read-backs.
* **Zero-Touch Dynamic Form Resolution**: Full support for UUID-keyed ATS fields, `[data-field-path]` containers, custom scenario radio/select options, and narrative textareas powered by local `llama3.2:3b` + Knowledge Book rules.

---

## Repository Layout

```
HunterXJob/
├── hunterx             # Root CLI wrapper (forwards directly to v2/hunterx)
├── v2/                 # FastAPI core engine, Playwright runner, SQLite state machine, and tests
│   ├── app/            # Application modules (autonomous loop, browser filler, knowledge book, truth guard, etc.)
│   ├── tests/          # Comprehensive 569-test verification suite
│   ├── scripts/        # Recovery Gate 1, Gate 2, and batch verification scripts
│   ├── data/           # SQLite databases (hunterxjob-v2.db) and answer vault policies
│   ├── hunterx         # Primary CLI utility for running, testing, and managing the daemon
│   └── openapi.json    # Committed OpenAPI 3.1 specification
├── mobile/             # Expo / React Native remote control app with typed client
├── releases/           # Release distribution artifacts (HunterXJob-v1.0.0.apk)
├── evidence/           # Cryptographic certification dossiers (hunterx-certification-dossier.json)
├── docs/               # Architecture, recovery contracts, and roadmap status
└── scripts/            # Repository-wide test runners
```

---

## Quick Start (macOS / Linux)

### 1. Installation
Ensure Python 3.12+ is installed (e.g. via `brew install python@3.12 git` on macOS). You can run `./hunterx` from the repository root or from `v2/`:

```bash
./hunterx install
```

### 2. Run Health Verification
Verify your environment, Python virtualenv, database, and Playwright Chromium installation:
```bash
./hunterx doctor
```

### 3. Load Your Candidate Profile
Copy the example profile and personalize your details:
```bash
cp v2/examples/profile.example.yaml my_profile.yaml
# Edit my_profile.yaml with your contact, employment history, education, and skills
./hunterx profile import my_profile.yaml
./hunterx profile list
```

### 4. Manage Answer Vault Policies
Seed and inspect the HunterXJob Master Answer Vault (143 question families, 63 seeded policies):
```bash
# Seed verified default policies into SQLite
./hunterx vault seed

# List active answer policies
./hunterx vault list

# Look up a specific answer policy
./hunterx vault get salary_expectation

# Set a custom policy override
./hunterx vault set salary_expectation '{"type": "numeric", "value": 75000}'
```

### 5. Configure Job Boards (`.env`)
Edit `v2/.env` to configure target locations, keywords, and job board slugs:
```dotenv
TARGET_LOCATIONS=Ottawa,Remote Canada,Canada,Toronto
TARGET_KEYWORDS=software,developer,python,backend,engineer

# Public job board tokens
GREENHOUSE_BOARD_TOKENS=d2l,geotab,faire,later,hootsuite
LEVER_COMPANIES=pointclickcare,waveapps,achievers
ASHBY_ORGS=cohere,wealthsimple,1password,jobber,float
```

### 6. Start the Web UI & API
```bash
./hunterx start
```
Open [http://127.0.0.1:8011](http://127.0.0.1:8011) in your browser. Copy the `API_KEY` from your `v2/.env` file, paste it into the key box, and click **Save key**.

---

## Autonomous Operation Modes

HunterXJob provides the `./hunterx autonomous-run` CLI (runnable from the repo root or `v2/`):

### Mode 1: Verified Browser Dry-Run (Default & Safe)
Plans answers on real employer application forms in a headless browser, attaches your tailored résumé PDF and cover letter, verifies all required DOM read-backs, takes screenshots, and records cryptographic SHA-256 evidence **without clicking final submit**:
```bash
./hunterx autonomous-run --limit 5 --min-score 70.0
```

### Mode 2: Visual Inspection Mode (`--headed`)
Watch the Playwright browser open Google Chrome / Chromium, plan answers, select dropdown options, click radio labels, and attach documents live on screen (with configurable `--pause` seconds before closing):
```bash
./hunterx autonomous-run --headed --pause 5 --limit 1
```

### Mode 3: Live Autonomous Submission (`--live`)
Executes end-to-end live applications in a unified browser session, unlocking the live submission gate, solving or holding for interactive CAPTCHAs, verifying the post-submit confirmation banner, saving `post_submit.png` SHA-256 proof, and scheduling 7-day / 14-day follow-up cadences:
```bash
./hunterx autonomous-run --live --headed --limit 5 --min-score 75.0 --max-errors 3
```

---

## Certification & Evidence Dossier

HunterXJob maintains an automated, cryptographically signed certification dossier verifying all live submissions, safety invariants, and gate requirements directly against the production SQLite database:

```bash
# Generate and display the certification dossier
./hunterx certify
```

The output dossier is maintained in [`evidence/hunterx-certification-dossier.json`](evidence/hunterx-certification-dossier.json).

---

## Roadmap

See [docs/ROADMAP_STATUS.md](docs/ROADMAP_STATUS.md) for the complete milestone matrix and readiness breakdown:

* **Completed**:
  - Recovery Gate 1 (loopback fixture proof) & Gate 2 (real public employer form dry-run)
  - Phase 1: Interactive Playwright Browser Form Filling & DOM Verification
  - Phase 2: Candidate Knowledge Book & Deterministic Screening Resolver
  - Phase 3: Dual-Mode CAPTCHA Bridge & Single-Session Live Submission Engine
  - Phase 4: Cross-ATS Deduplication Guard, Inbox Matcher & Follow-Up Cadence Scheduler
  - Phase 5: Multi-ATS Native Adapters (Ashby, Greenhouse, Lever, SmartRecruiters, Workday)
  - Phase 6: Zero-Touch Autonomous Loop, Root CLI, Local Ollama LLM (`llama3.2:3b`) Custom Question Answering, Anti-Bot Stealth
  - Phase 7: Live Production Submissions (17 verified submissions across Cohere, Wealthsimple, Float, 1Password, Jobber)
  - Phase 8: Truth Guard Pre-Submission Audit & Fail-Closed Credential Integrity
  - Phase 9: Country-Aware Location Selection & Autocomplete Matching
  - Phase 10: Commute Boundaries & Pre-Launch Filtering
  - Phase 11: Master Answer Policy v3.0 & Answer Vault Compiler
  - Phase 12: Mobile Release & Packaging (Android v1.0.0 APK, Free vs Pro tiers)
* **Next Milestones**:
  1. **Live Production Certification Across Remaining ATS Adapters**: Expand live submission verification to Greenhouse, Lever, SmartRecruiters, and Workday postings alongside Ashby.
  2. **Cross-Platform Native Apps**: Google Play Store rollout, iOS TestFlight (Expo), macOS native desktop app, and Windows client.
  3. **Automated 2Captcha / CapSolver API Integration** *(on hold)*: paid solver services are ruled out by [`docs/RECOVERY_CONTRACT.md`](docs/RECOVERY_CONTRACT.md) and need the owner's explicit approval before any work starts. Until then a CAPTCHA means fail closed or a supervised human hold.
  4. **Outbound Follow-Up Email Dispatch**: Authenticated SMTP/OAuth dispatch of approved 7-day and 14-day check-in drafts.
  5. **Session Continuity & Enterprise Portal Auth**: Persistent browser storage states for multi-step corporate login portals (Workday / iCIMS / Taleo).

---

## Safety & Governance Controls

* **Global Kill Switch**: Instantly freezes all running browsers, schedulers, and submissions:
  ```bash
  python -c "from app.db import SessionLocal; from app.flags import set_flag; db=SessionLocal(); set_flag(db, 'global_kill_switch', True); print('Kill switch engaged')"
  ```
* **Daily Submission Caps**: Enforces `MAX_APPLICATIONS_PER_DAY=10` in `.env` to prevent flood applications.
* **Quiet Hours**: Suspends automatic cycles during configured off-hours (default: 23:00 to 07:00 local time).
* **Truth Guard Validation**: Compares every line of generated text and every form answer against candidate facts. Any unverified claim triggers a review task and halts submission.
* **Remote API Guardrails**: Non-loopback clients (the phone app over the LAN or a tunnel) are capped at `HUNTERX_API_RATE_LIMIT_PER_MINUTE` requests per minute (default 600) and locked out with HTTP 429 after `HUNTERX_API_AUTH_FAILURE_LIMIT` failed API-key attempts (default 20) within `HUNTERX_API_AUTH_FAILURE_WINDOW` seconds (default 300). Direct loopback requests are never throttled. `0` disables a limit.

## Execution Host (Recovery Contract)

[`docs/RECOVERY_CONTRACT.md`](docs/RECOVERY_CONTRACT.md) is locked and takes precedence over any other plan, including this README:

* **Host**: plain Linux at $0, meaning the developer box plus GitHub-hosted Ubuntu runners. No cloud VM, no paid service, no card. `docs/DEPLOY_VM.md` is on hold.
* **Android**: execution is frozen (no new Termux, PRoot, ADB, native-Chrome or CDP work). The Android app is a client of the v2 API only and runs nothing.
* **Browser ownership**: Playwright launches and owns the browser (`chromium.launch()`), never `connect_over_cdp` or an externally launched browser.

---

## Testing & Verification

Run the full test suite:
```bash
cd v2
./hunterx test
```

Run Recovery Gate 1 (deterministic loopback proof with process origin check):
```bash
.venv/bin/python scripts/gate1.py --runs 3
```

Run Recovery Gate 2 rehearsal:
```bash
.venv/bin/python scripts/gate2.py --rehearse
```

---

## License

MIT License. See [LICENSE](LICENSE) for details.
