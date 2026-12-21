# HX-03 · Workday failure trace and fix (2026-12-21)

Evidence base: local DB `v2/data/hunterxjob-v2.db`
(`application_question_audits`, `application_attempts`), the two 2026-12-19 pre-submit
screenshots in `v2/data/autonomous_artifacts/`, and `v2/reports/2026-12-19.md`.

## What the last recorded run actually did

The DB shows three platform results for 2026-12-19:

| Platform | Audits | DOM verified | error_code |
|---|---|---|---|
| ashby | 76 | 69 | (matched) |
| greenhouse | 15 | 14 | (matched) |
| workday | 40 | **0** | `field_not_found` (30), `file_input_not_found` (10) |

All 40 Workday audit rows are at `wizard_step: 1` with `control_type: unknown`, including
`first_name`, `last_name`, `email`, `authorized_to_work`, `require_sponsorship`,
`terms_agreement`, `resume` and `cover_letter`. Both Workday attempts end with
`Blocked live submit due to unmatched required fields: ['first_name', 'last_name', 'email',
'authorized_to_work', 'require_sponsorship', 'terms_agreement']` and both jobs sit in
`needs_review`.

The pre-submit screenshots show why the fields were never found:

- **CIBC (`job_d2ec62e6…`)**: the browser reached a Workday **“Security Check — Verify you
  are human”** page with a Cloudflare Turnstile widget. That is a verification wall, not
  the application form. The filler had no pre-fill CAPTCHA check (detection only ran inside
  live submit), so it reported every planned field as `field_not_found` and kept going for
  the whole dry run.
- **TD (`job_c7ea802b…`)**: the browser was still on the **“Start Your Application”**
  chooser showing **Autofill with Resume / Apply Manually / Use My Last Application**. The
  chooser was never advanced. The previous code probed the “Apply Manually” selector with
  a non-waiting `locator.count()` right after page load, matched only the first element,
  swallowed click exceptions, and had no handling for a chooser rendered asynchronously or
  opened in a new tab. Filling then ran against the chooser page, yielding the same
  `field_not_found` errors.

So the failure was not Workday selector syntax or DOM read-back on the real form; the
browser never entered the Workday application form on either job.

## Fix

`v2/app/browser_filler.py`

- `_first_visible_locator` / `_wait_for_visible_locator`: search visible matches across the
  page and child frames, polling up to `WORKDAY_CHOOSER_APPEAR_TIMEOUT_MS` (8 s) so an
  asynchronously rendered chooser is found.
- `_advance_workday_chooser`: clicks a visible “Apply Manually” target with a bounded
  timeout, follows a popup/new tab if one opens, waits for load, and returns
  `workday_apply_chooser_stuck: …` when the chooser does not advance. That error blocks
  form filling instead of producing bogus field audits.
- `_detect_verification_challenge`: before filling, if the page has no visible form
  controls and contains an unresolved CAPTCHA/Turnstile widget or a known
  security-check/anti-bot text marker, set `verification_blocked` with
  `captcha_detected: …`. Forms that merely embed a CAPTCHA beside real inputs are left for
  the existing submit gate.
- `verification_blocked` / `chooser_blocked` block both filling and any live submit path;
  screenshots are still captured as evidence.

`v2/app/autonomous_loop.py`

- Dry-run blocked branch maps `captcha_detected` to a `captcha_detected` review task,
  status `captcha_blocked`, title “Verification challenge blocked application for …”, and
  `workday_apply_chooser_stuck` to `form_fetch_failed`; neither fills question audits.
- Live branch treats `captcha_detected` and `workday_apply_chooser_stuck` as pre-submit
  blocks (never as `submission_uncertain`).

## Regression tests

- `v2/tests/test_smartrecruiters_and_workday.py`
  - `test_workday_security_check_fails_closed_without_field_audits`
  - `test_workday_chooser_rendered_late_still_advances`
  - `test_workday_chooser_opening_new_tab_is_followed`
  - `test_workday_chooser_that_never_advances_fails_closed`
- `v2/tests/test_autonomous_loop.py`
  - `test_autonomous_dry_run_verification_challenge_routes_to_captcha_review`

## Remaining work on these routes

1. Re-run a headed dry-run (no live submission) on the TD posting and confirm the chooser
   advances to the real Step 1 form and fields read back in DOM.
2. CIBC remains blocked by Workday's Cloudflare Turnstile security check. That route needs
   a supervised human verification step or an owner-approved challenge handler
   (HX-04/HX-11/Plan C); it must fail closed as `captcha_detected` until then.
3. LinkedIn, Indeed and Glassdoor form modules remain read-only parsers with no native
   submit path; their journeys must hand off to the destination ATS with job identity
   preserved (see `docs/development/PORTAL_COVERAGE.md`).
