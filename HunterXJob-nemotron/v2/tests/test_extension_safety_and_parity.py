"""Tests for extension PII removal, local Truth Guard, ATS/portal detection parity, and daemon evaluate wiring."""
from __future__ import annotations

import json
import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.testclient import TestClient

from app import main
from app.config import Settings, get_settings
from app.db import Base, get_db
from app.models import ProfileFact

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
EXT_DIR = REPO_ROOT / "extension"
KEY = "k" * 40
HEADERS = {"X-API-Key": KEY}


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available")
    return node


def test_extension_js_files_pass_node_syntax_check():
    node = _require_node()
    js_files = sorted(EXT_DIR.rglob("*.js"))
    assert len(js_files) >= 7
    for js_file in js_files:
        proc = subprocess.run([node, "-c", str(js_file)], capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        assert proc.returncode == 0, f"node -c failed for {js_file}: {proc.stderr}"


def test_extension_code_and_html_contain_no_hardcoded_pii():
    pii_markers = (
        "mohamed",
        "melato.ca",
        "324-7677",
        "k1p 1j1",
        "la cité",
        "la cite",
        "scotiabank - tangerine",
    )
    checked_files = list(EXT_DIR.rglob("*.js")) + list(EXT_DIR.rglob("*.html"))
    assert checked_files
    for path in checked_files:
        text = path.read_text(encoding="utf-8").lower()
        for marker in pii_markers:
            assert marker not in text, f"Found hardcoded PII marker {marker!r} in {path.relative_to(REPO_ROOT)}"


def test_extension_engine_never_fabricates_pii_and_enforces_truth_guard():
    node = _require_node()
    engine_path = EXT_DIR / "content" / "autofill_engine.js"
    script = f"""
    const assert = require("assert");
    const {{ AutofillEngine }} = require({json.dumps(str(engine_path))});

    (async () => {{
      const engine = new AutofillEngine();
      // Empty profile + over-permissive vault
      await engine.init(
        {{ contact: {{}}, full_name: "", facts: [] }},
        {{
          cpa_designation: {{ value: "Yes", confidence: 1.0 }},
          security_clearance: {{ value: "Secret clearance", confidence: 1.0 }},
          work_authorization_US: {{ value: "Yes", confidence: 1.0 }}
        }}
      );

      // 1. Contact fields must return null (never fabricate PII)
      assert.strictEqual(engine.matchFieldAnswer("First Name", "text"), null);
      assert.strictEqual(engine.matchFieldAnswer("Last Name", "text"), null);
      assert.strictEqual(engine.matchFieldAnswer("Email Address", "email"), null);
      assert.strictEqual(engine.matchFieldAnswer("Phone Number", "tel"), null);
      assert.strictEqual(engine.matchFieldAnswer("LinkedIn URL", "url"), null);
      assert.strictEqual(engine.matchFieldAnswer("Postal Code", "text"), null);
      assert.strictEqual(engine.matchFieldAnswer("Current Employer", "text"), null);

      // 2. Truth Guard fails closed on unverified designation, clearance, and US work auth
      const cpa = engine.matchFieldAnswer("Do you hold an active CPA designation?", "radio");
      assert.strictEqual(cpa.value, "No");
      assert.ok(cpa.source.includes("Truth Guard"));
      assert.strictEqual(cpa.review_required, true);

      const clearance = engine.matchFieldAnswer("Do you hold a valid Government Security Clearance?", "text");
      assert.strictEqual(clearance.value, "I do not have security clearance");
      assert.ok(clearance.source.includes("Truth Guard"));

      const usAuth = engine.matchFieldAnswer("Are you legally authorized to work in the United States?", "radio");
      assert.strictEqual(usAuth.value, "No");

      // 3. Verified facts resolve truthfully
      await engine.init(
        {{
          full_name: "Alex Taylor",
          contact: {{
            first_name: "Alex",
            last_name: "Taylor",
            email: "alex@example.com",
            phone: "555-0100",
            location: "Ottawa, Ontario, Canada",
            linkedin_url: "https://linkedin.com/in/alextaylor"
          }},
          facts: [
            {{ category: "certification", data: {{ name: "CPA", issuer: "CPA Ontario" }} }},
            {{ category: "work_authorization", data: {{ country: "CA", authorized: true, requires_sponsorship: false, status: "Canadian Citizen" }} }},
            {{ category: "employment", data: {{ employer: "Northwind Bank", title: "Fraud Analyst", current: true }} }},
            {{ category: "education", data: {{ institution: "Carleton University", degree: "B.Com", field_of_study: "Finance", end: "2020-05" }} }}
          ]
        }},
        {{ cpa_designation: {{ value: "Yes", confidence: 1.0 }} }}
      );

      assert.strictEqual(engine.matchFieldAnswer("First Name", "text").value, "Alex");
      assert.strictEqual(engine.matchFieldAnswer("Email", "email").value, "alex@example.com");
      assert.strictEqual(engine.matchFieldAnswer("LinkedIn", "url").value, "https://linkedin.com/in/alextaylor");
      assert.strictEqual(engine.matchFieldAnswer("City", "text").value, "Ottawa");
      assert.strictEqual(engine.matchFieldAnswer("Current Employer", "text").value, "Northwind Bank");
      assert.strictEqual(engine.matchFieldAnswer("University", "text").value, "Carleton University");
      assert.strictEqual(engine.matchFieldAnswer("Graduation Year", "text").value, "2020");
      assert.strictEqual(engine.matchFieldAnswer("Are you legally authorized to work in Canada?", "radio").value, "Yes");
      assert.strictEqual(engine.matchFieldAnswer("Do you hold an active CPA designation?", "radio").value, "Yes");

      // 4. applyEvaluatedAnswers bridges daemon /api/autofill/evaluate results to DOM
      const dispatched = [];
      let setVal = "";
      const fakeInput = {{
        tagName: "INPUT",
        type: "text",
        id: "linkedin_field",
        name: "linkedin_url",
        value: "",
        classList: {{ add: () => {{}} }},
        setAttribute: () => {{}},
        getAttribute: () => "text",
        dispatchEvent: (ev) => dispatched.push(ev.type),
      }};
      global.window = {{
        HTMLInputElement: {{ prototype: {{}} }},
        HTMLTextAreaElement: {{ prototype: {{}} }},
      }};
      global.Event = class Event {{ constructor(type) {{ this.type = type; }} }};
      const fakeScanned = [{{
        kind: "text",
        element: fakeInput,
        controlType: "url",
        descriptor: {{ id: "linkedin_field", name: "linkedin_url", label: "LinkedIn", control_type: "url", options: [] }}
      }}];
      const evalReport = engine.applyEvaluatedAnswers(null, {{
        answers: [{{
          field_id: "linkedin_field",
          value: "https://linkedin.com/in/alextaylor",
          matched_option: null,
          source: "verified_profile:linkedin",
          confidence: 1.0,
          review_required: false
        }}]
      }}, fakeScanned);
      setVal = fakeInput.value;
      assert.strictEqual(evalReport.evaluatedByDaemon, true);
      assert.strictEqual(evalReport.filled.length, 1);
      assert.strictEqual(setVal, "https://linkedin.com/in/alextaylor");
      assert.ok(dispatched.includes("input") && dispatched.includes("change"));
    }})().catch((err) => {{ console.error(err); process.exit(1); }});
    """
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    assert proc.returncode == 0, f"Node engine test failed:\n{proc.stderr}\n{proc.stdout}"


def test_extension_detectors_cover_all_ats_and_mapped_canadian_portals():
    node = _require_node()
    detectors_path = EXT_DIR / "content" / "detectors.js"
    cases = [
        ("https://apply.workable.com/acme/j/ABC123/", "workable"),
        ("https://acme.breezy.hr/p/pos-1", "breezy"),
        ("https://acme.recruitee.com/o/analyst", "recruitee"),
        ("https://acme.bamboohr.com/careers/42", "bamboohr"),
        ("https://acme.teamtailor.com/jobs/123-role", "teamtailor"),
        ("https://ats.rippling.com/acme/jobs/999", "rippling"),
        ("https://acme.pinpointhq.com/postings/55", "pinpoint"),
        ("https://acme.applytojob.com/apply/abc", "jazzhr"),
        ("https://jobs.smartrecruiters.com/Acme/777", "smartrecruiters"),
        ("https://acme.wd3.myworkdayjobs.com/en-US/Ext/job/123", "workday"),
        ("https://jobs.td.com/en-CA/job/456", "workday"),
        ("https://www.bankofcanada.ca/careers/posting-1", "workday"),
        ("https://careers.wealthsimple.com/jobs/123", "greenhouse"),
        ("https://careers.icims.com/jobs/123/apply", "icims"),
        ("https://fa-prod.oraclecloud.com/hcmUI/CandidateExperience", "oracle"),
        ("https://emploisfp-psjobs.cfp-psc.gc.ca/psrs-srfp/applicant/page1800?poster=1", "gc_jobs"),
        ("https://www.gojobs.gov.on.ca/Preview.aspx?JobID=12", "ops_careers"),
        ("https://cityofottawa.hua.hrsmart.com/hr/ats/Posting/view/99", "ottawa_careers"),
        ("https://gatineau.cvmanager.com/cvm5/display.asp?id=88", "gatineau_careers"),
        ("https://quebecemploi.gouv.qc.ca/offre-emploi/77", "quebec_emploi"),
    ]
    script = f"""
    const assert = require("assert");
    const {{ HunterXDetectors }} = require({json.dumps(str(detectors_path))});
    const cases = {json.dumps(cases)};
    for (const [rawUrl, expectedId] of cases) {{
      const u = new URL(rawUrl);
      const res = HunterXDetectors.detectPlatform(
        {{ hostname: u.hostname, pathname: u.pathname, href: u.href }},
        {{ title: "", querySelector: () => null }}
      );
      assert.strictEqual(res.id, expectedId, `Expected ${{expectedId}} for ${{rawUrl}}, got ${{res.id}}`);
    }}
    """
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    assert proc.returncode == 0, f"Node detector test failed:\n{proc.stderr}\n{proc.stdout}"


def test_autofill_evaluate_resolves_linkedin_github_website_urls():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    settings = Settings(_env_file=None, api_key=KEY)

    with Session() as db:
        for field, val in (
            ("first_name", "Alex"),
            ("last_name", "Taylor"),
            ("email", "alex@example.com"),
            ("linkedin_url", "https://linkedin.com/in/alextaylor"),
            ("github_url", "https://github.com/alextaylor"),
            ("website_url", "https://alextaylor.example"),
        ):
            db.add(
                ProfileFact(
                    key=f"contact:{field}",
                    category="contact",
                    source="manual",
                    provenance="test",
                    verified=True,
                    data_json=json.dumps({"field": field, "value": val}),
                )
            )
        db.commit()

    def _get_db():
        with Session() as session:
            yield session

    main.app.dependency_overrides[get_settings] = lambda: settings
    main.app.dependency_overrides[get_db] = _get_db
    try:
        client = TestClient(main.app, client=("127.0.0.1", 50000))
        res = client.post(
            "/api/autofill/evaluate",
            headers=HEADERS,
            json={
                "url": "https://careers.wealthsimple.com/jobs/123",
                "platform": "generic",
                "fields": [
                    {"id": "li", "name": "linkedin", "label": "LinkedIn Profile", "control_type": "url"},
                    {"id": "gh", "name": "github", "label": "GitHub", "control_type": "url"},
                    {"id": "web", "name": "website", "label": "Personal Website", "control_type": "url"},
                ],
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["platform"] == "greenhouse"
        answers = {a["field_id"]: a for a in body["answers"]}
        assert answers["li"]["value"] == "https://linkedin.com/in/alextaylor"
        assert answers["gh"]["value"] == "https://github.com/alextaylor"
        assert answers["web"]["value"] == "https://alextaylor.example"
    finally:
        main.app.dependency_overrides.clear()


def test_extension_daemon_url_guard_blocks_cleartext_public_http_and_bad_schemes():
    node = _require_node()
    guard_path = EXT_DIR / "content" / "daemon_url.js"
    script = f"""
    const assert = require("assert");
    const {{ normalizeDaemonUrl }} = require({json.dumps(str(guard_path))});

    assert.deepStrictEqual(normalizeDaemonUrl(""), {{ ok: true, url: "http://localhost:8000", error: null }});
    assert.deepStrictEqual(normalizeDaemonUrl("http://127.0.0.1:8011/"), {{ ok: true, url: "http://127.0.0.1:8011", error: null }});
    assert.deepStrictEqual(normalizeDaemonUrl("http://mac.tailnet.ts.net:8011/"), {{ ok: true, url: "http://mac.tailnet.ts.net:8011", error: null }});
    assert.deepStrictEqual(normalizeDaemonUrl("https://daemon.example.com/v2/"), {{ ok: true, url: "https://daemon.example.com/v2", error: null }});

    for (const bad of [
      "http://evil.example.com:8000",
      "javascript:alert(1)",
      "file:///etc/passwd",
      "https://user:pass@localhost:8000",
      "http://localhost:8000?leak=1",
      "http://localhost:8000#frag",
      "not a url",
    ]) {{
      const res = normalizeDaemonUrl(bad);
      assert.strictEqual(res.ok, false, `Expected rejection for ${{bad}}`);
      assert.strictEqual(res.url, null);
    }}
    """
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    assert proc.returncode == 0, f"Node daemon_url test failed:\n{proc.stderr}\n{proc.stdout}"


def test_extension_detectors_reject_domain_substring_spoofing():
    node = _require_node()
    detectors_path = EXT_DIR / "content" / "detectors.js"
    spoofed = [
        "https://evil-lever.co.attacker.com/jobs/1",
        "https://greenhouse.io.evil.org/apply",
        "https://myworkdayjobs.com.phish.net/job/1",
        "https://linkedin.com.spoof.example/jobs/view/1",
        "https://workable.com.attacker.org/j/123",
    ]
    script = f"""
    const assert = require("assert");
    const {{ HunterXDetectors }} = require({json.dumps(str(detectors_path))});
    for (const rawUrl of {json.dumps(spoofed)}) {{
      const u = new URL(rawUrl);
      const res = HunterXDetectors.detectPlatform(
        {{ hostname: u.hostname, pathname: u.pathname, href: u.href }},
        {{ title: "", querySelector: () => null }}
      );
      assert.strictEqual(res.id, "generic", `Expected generic for spoofed ${{rawUrl}}, got ${{res.id}}`);
    }}
    """
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    assert proc.returncode == 0, f"Node detector spoof test failed:\n{proc.stderr}\n{proc.stdout}"


def test_extension_engine_blocks_third_party_fuzzy_consent_and_out_of_order_answers():
    node = _require_node()
    engine_path = EXT_DIR / "content" / "autofill_engine.js"
    script = f"""
    const assert = require("assert");
    const {{ AutofillEngine, escapeCssSelectorValue }} = require({json.dumps(str(engine_path))});

    (async () => {{
      const engine = new AutofillEngine();
      await engine.init(
        {{
          full_name: "Alex Taylor",
          contact: {{
            first_name: "Alex",
            last_name: "Taylor",
            email: "alex@example.com",
            phone: "555-0100",
            website_url: "https://alextaylor.example"
          }},
          facts: []
        }},
        {{
          terms_consent: {{ value: "Yes", confidence: 1.0 }},
          sensitive_eeo: {{ value: "Decline", confidence: 1.0, sensitive: true }},
          pmp_certification: {{ value: "Yes", confidence: 1.0 }}
        }}
      );

      // 1. Third-party and company fields never leak candidate PII
      assert.strictEqual(engine.matchFieldAnswer("Supervisor First Name", "text"), null);
      assert.strictEqual(engine.matchFieldAnswer("Reference Email", "email"), null);
      assert.strictEqual(engine.matchFieldAnswer("Emergency Contact Phone", "tel"), null);
      assert.strictEqual(engine.matchFieldAnswer("Company Website", "url"), null);

      // 2. Short checkbox labels, sensitive/legal topics, and prototype keys never fuzzy-match vault
      assert.strictEqual(engine.matchFieldAnswer("Yes", "checkbox"), null);
      assert.strictEqual(engine.matchFieldAnswer("Have you ever been convicted of a felony?", "radio"), null);
      assert.strictEqual(engine.matchFieldAnswer("Sensitive EEO", "select"), null);
      assert.strictEqual(engine.matchFieldAnswer("constructor", "radio"), null);

      // 3. PMP designation fails closed when unverified
      const pmp = engine.matchFieldAnswer("Do you hold an active PMP certification?", "radio");
      assert.strictEqual(pmp.value, "No");
      assert.strictEqual(pmp.review_required, true);

      // 4. CSS selector escaping handles quotes and brackets cleanly
      assert.strictEqual(escapeCssSelectorValue('a"b[0]:c'), 'a\\\\"b\\\\[0\\\\]\\\\:c');

      // 5. applyEvaluatedAnswers pairs by field_id even when daemon answers are reordered
      const makeInput = (id) => ({{
        tagName: "INPUT",
        type: "text",
        id,
        name: id,
        value: "",
        classList: {{ add: () => {{}} }},
        setAttribute: () => {{}},
        getAttribute: () => "text",
        dispatchEvent: () => {{}},
      }});
      global.window = {{
        HTMLInputElement: {{ prototype: {{}} }},
        HTMLTextAreaElement: {{ prototype: {{}} }},
      }};
      global.Event = class Event {{ constructor(type) {{ this.type = type; }} }};

      const first = makeInput("first_field");
      const second = makeInput("second_field");
      const preScanned = [
        {{ kind: "text", element: first, controlType: "text", descriptor: {{ id: "first_field", name: "first_field", label: "First", control_type: "text", options: [] }} }},
        {{ kind: "text", element: second, controlType: "text", descriptor: {{ id: "second_field", name: "second_field", label: "Second", control_type: "text", options: [] }} }},
      ];
      engine.applyEvaluatedAnswers(null, {{
        answers: [
          {{ field_id: "second_field", value: "ValTwo", matched_option: null, source: "test", confidence: 1.0, review_required: false }},
          {{ field_id: "first_field", value: "ValOne", matched_option: null, source: "test", confidence: 1.0, review_required: false }},
        ]
      }}, preScanned);
      assert.strictEqual(first.value, "ValOne");
      assert.strictEqual(second.value, "ValTwo");
    }})().catch((err) => {{ console.error(err); process.exit(1); }});
    """
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    assert proc.returncode == 0, f"Node engine hardening test failed:\n{proc.stderr}\n{proc.stdout}"


def test_cli_extension_sync_and_build_enforce_sensitive_filtering_and_symlink_guards(tmp_path):
    import stat
    import zipfile

    from app.cli_extension import _build_extension_zip, _sync_extension_data
    from app.db import make_engine
    from app.migrations import run_migrations
    from app.models import AnswerPolicy

    db_path = tmp_path / "ext_test.db"
    eng = make_engine(f"sqlite:///{db_path}")
    run_migrations(eng)
    Session = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with Session() as db:
        db.add(
            ProfileFact(
                key="contact:email",
                category="contact",
                source="manual",
                provenance="test",
                verified=True,
                data_json=json.dumps({"field": "email", "value": "alex@example.com"}),
            )
        )
        db.add(
            AnswerPolicy(
                key="notice_period",
                value="Immediately",
                scope="global",
                source="user",
                confidence=1.0,
                sensitive=False,
            )
        )
        db.add(
            AnswerPolicy(
                key="salary_expectation",
                value="90000",
                scope="global",
                source="user",
                confidence=1.0,
                sensitive=True,
            )
        )
        db.add(
            AnswerPolicy(
                key="citizenship",
                value="Canadian Citizen",
                scope="global",
                source="user",
                confidence=1.0,
                sensitive=False,
                sensitivity_level="high",
            )
        )
        db.commit()
    eng.dispose()

    ext_dir = tmp_path / "extension"
    ext_dir.mkdir()
    (ext_dir / "manifest.json").write_text('{"manifest_version": 3}', encoding="utf-8")

    # Default sync excludes sensitive/high-sensitivity policies and writes 0o600 files
    summary = _sync_extension_data(db_path=db_path, ext_dir=ext_dir, include_sensitive=False)
    assert summary == {"facts": 1, "policies": 1, "skipped_sensitive": 2}
    vault_file = ext_dir / "data" / "default_vault.json"
    profile_file = ext_dir / "data" / "default_profile.json"
    assert stat.S_IMODE(vault_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(profile_file.stat().st_mode) == 0o600
    vault_data = json.loads(vault_file.read_text(encoding="utf-8"))
    assert "notice_period" in vault_data
    assert "salary_expectation" not in vault_data
    assert "citizenship" not in vault_data

    # Packaging skips symlinks and omits data/default_profile.json by default
    outside = tmp_path / "secret.txt"
    outside.write_text("leaked", encoding="utf-8")
    (ext_dir / "evil_link.txt").symlink_to(outside)
    releases_dir = tmp_path / "releases"
    zip_path = _build_extension_zip(ext_dir=ext_dir, releases_dir=releases_dir, include_profile=False)
    with zipfile.ZipFile(zip_path) as zf:
        names = set(zf.namelist())
        assert "manifest.json" in names
        assert "data/default_vault.json" in names
        assert "data/default_profile.json" not in names
        assert "evil_link.txt" not in names

    # Symlinked db_path and symlinked output targets are refused
    link_db = tmp_path / "link.db"
    link_db.symlink_to(db_path)
    with pytest.raises(ValueError, match="symlink"):
        _sync_extension_data(db_path=link_db, ext_dir=ext_dir)

    vault_file.unlink()
    vault_file.symlink_to(outside)
    with pytest.raises(ValueError, match="symlink"):
        _sync_extension_data(db_path=db_path, ext_dir=ext_dir)


def test_extension_worker_and_options_hardening():
    worker_src = (EXT_DIR / "background" / "service_worker.js").read_text(encoding="utf-8")
    assert "chrome.contextMenus.removeAll" in worker_src
    assert "isInjectableTabUrl" in worker_src
    assert "chrome.tabs.get(tabId" in worker_src

    options_src = (EXT_DIR / "options" / "options.js").read_text(encoding="utf-8")
    assert "isSensitive" in options_src
    assert "•••••••• (sensitive)" in options_src
    assert "alert(" not in options_src
    assert "chrome.runtime.lastError" in options_src

    popup_src = (EXT_DIR / "popup" / "popup.js").read_text(encoding="utf-8")
    assert popup_src.count("chrome.runtime.lastError") >= 3
    assert "Daemon Auth Required" in popup_src

    content_src = (EXT_DIR / "content" / "content.js").read_text(encoding="utf-8")
    assert "sender?.tab" in content_src
    assert "syncDaemon" in content_src

    hud_src = (EXT_DIR / "content" / "floating_hud.js").read_text(encoding="utf-8")
    assert "addEventListener" in hud_src
    assert "document.onmousemove" not in hud_src
    assert "escapeHtml" not in hud_src


def test_extension_manifest_does_not_expose_data_to_web_pages():
    manifest = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
    war = manifest.get("web_accessible_resources", [])
    exposed = [res for entry in war for res in entry.get("resources", [])]
    assert not any(res.startswith("data") for res in exposed)


def test_extension_truth_guard_controls_and_dom_hardening():
    node = _require_node()
    engine_path = EXT_DIR / "content" / "autofill_engine.js"
    detectors_path = EXT_DIR / "content" / "detectors.js"
    guard_path = EXT_DIR / "content" / "daemon_url.js"
    script = f"""
    const assert = require("assert");
    const {{ AutofillEngine }} = require({json.dumps(str(engine_path))});
    const {{ HunterXDetectors }} = require({json.dumps(str(detectors_path))});
    const {{ normalizeDaemonUrl }} = require({json.dumps(str(guard_path))});

    (async () => {{
      // 1. Trailing-dot loopback host normalization
      assert.deepStrictEqual(normalizeDaemonUrl("http://localhost.:8011/"), {{ ok: true, url: "http://localhost.:8011", error: null }});
      assert.strictEqual(normalizeDaemonUrl("http://evil.com.:8011/").ok, false);

      // 2. Truth Guard blocks unverified US citizenship, French EEO/legal fuzzy matches, and sensitive keys
      const engine = new AutofillEngine();
      await engine.init(
        {{ contact: {{}}, full_name: "", facts: [] }},
        {{
          us_citizen: {{ value: "Yes", confidence: 1.0 }},
          canadian_citizen: {{ value: "Yes", confidence: 1.0 }},
          disability: {{ value: "No", confidence: 1.0 }},
          veteran_status: {{ value: "No", confidence: 1.0 }},
          casier_judiciaire: {{ value: "Non", confidence: 1.0 }}
        }}
      );

      assert.strictEqual(engine.matchFieldAnswer("Are you a US citizen?", "radio"), null);
      const caCit = engine.matchFieldAnswer("Canadian Citizen", "radio");
      assert.strictEqual(caCit.value, "No");
      assert.strictEqual(caCit.review_required, true);
      assert.ok(caCit.source.includes("Truth Guard"));
      assert.strictEqual(engine.matchFieldAnswer("Disability status", "select"), null);
      assert.strictEqual(engine.matchFieldAnswer("Veteran status", "select"), null);
      assert.strictEqual(engine.matchFieldAnswer("Avez-vous un casier judiciaire ?", "radio"), null);

      const usEligible = engine.matchFieldAnswer("Are you eligible to work in the United States?", "radio");
      assert.strictEqual(usEligible, null);

      // Even if a matching rule resolves an affirmative US auth without verified US fact, Truth Guard fails closed
      await engine.init(
        {{ contact: {{}}, full_name: "", facts: [] }},
        {{ work_authorization_US: {{ value: "Yes", confidence: 1.0 }} }}
      );
      const usAuthFallback = engine.matchFieldAnswer("Are you authorized to work in the US?", "radio");
      assert.strictEqual(usAuthFallback.value, "No");
      assert.strictEqual(usAuthFallback.review_required, true);

      // 3. Controlled React <select> setter and non-boolean checkbox safety
      const selectDispatched = [];
      let protoSetterUsed = false;
      class FakeSelect {{}}
      Object.defineProperty(FakeSelect.prototype, "value", {{
        set(v) {{ protoSetterUsed = true; this._v = v; }},
        get() {{ return this._v; }},
        configurable: true,
      }});
      const fakeSelect = new FakeSelect();
      fakeSelect.tagName = "SELECT";
      fakeSelect.classList = {{ add: () => {{}} }};
      fakeSelect.setAttribute = () => {{}};
      fakeSelect.dispatchEvent = (ev) => selectDispatched.push(ev.type);

      const fakeCheckbox = {{
        tagName: "INPUT",
        type: "checkbox",
        checked: false,
        classList: {{ add: () => {{}} }},
        setAttribute: () => {{}},
        dispatchEvent: () => {{}},
        click: () => {{ fakeCheckbox.checked = !fakeCheckbox.checked; }},
      }};

      let clickedOption = false;
      const fakeListbox = {{
        querySelectorAll: () => [
          {{ getAttribute: () => "ca", textContent: "Canada" }},
          {{ getAttribute: () => "us", textContent: "United States" }},
        ].map((o) => ({{ ...o, click: () => {{ clickedOption = o.textContent; }} }})),
      }};
      const fakeCombobox = {{
        tagName: "DIV",
        id: "country_cbx",
        offsetParent: null,
        classList: {{ add: () => {{}} }},
        setAttribute: () => {{}},
        getAttribute: (k) => ({{ role: "combobox", "aria-controls": "country_list", "aria-label": "Country" }}[k] || null),
        closest: () => null,
      }};
      const fakeDateInput = {{
        tagName: "INPUT",
        type: "date",
        id: "start_date",
        name: "start_date",
        value: "",
        offsetParent: {{}},
        classList: {{ add: () => {{}} }},
        setAttribute: () => {{}},
        getAttribute: (k) => ({{ type: "date", "aria-label": "Available Start Date" }}[k] || null),
        closest: () => null,
        dispatchEvent: () => {{}},
      }};
      const fakeRoot = {{
        querySelectorAll: (sel) => sel.includes("combobox") ? [fakeDateInput, fakeCombobox] : [],
      }};

      global.window = {{
        HTMLInputElement: {{ prototype: {{}} }},
        HTMLTextAreaElement: {{ prototype: {{}} }},
        HTMLSelectElement: FakeSelect,
        getComputedStyle: () => ({{ position: "fixed", display: "block", visibility: "visible" }}),
      }};
      global.document = {{
        getElementById: (id) => (id === "country_list" ? fakeListbox : null),
        querySelector: (sel) => (sel.includes("dialog") ? {{ offsetParent: null }} : null),
      }};
      global.Event = class Event {{ constructor(type) {{ this.type = type; }} }};

      // Foreground container detects position:fixed dialog even with offsetParent === null
      assert.ok(HunterXDetectors.getForegroundContainer() !== null);

      const scanned = engine.extractFieldDescriptors(fakeRoot);
      assert.strictEqual(scanned.length, 2);
      assert.strictEqual(scanned[0].controlType, "date");
      assert.strictEqual(scanned[1].kind, "combobox");
      assert.deepStrictEqual(scanned[1].descriptor.options, ["Canada", "United States"]);

      const selectItem = {{
        kind: "select",
        element: fakeSelect,
        options: [{{ text: "Canada", value: "CA", element: {{ value: "CA" }} }}],
        descriptor: {{ id: "sel1", name: "sel1", label: "Country", control_type: "select", options: ["Canada"] }},
      }};
      const chkItem = {{
        kind: "checkbox",
        element: fakeCheckbox,
        descriptor: {{ id: "chk1", name: "chk1", label: "Confirm", control_type: "checkbox", options: [] }},
      }};

      const report = engine.applyEvaluatedAnswers(null, {{
        answers: [
          {{ field_id: "sel1", value: "Canada", matched_option: "Canada", source: "test", confidence: 1.0, review_required: false }},
          {{ field_id: "chk1", value: "Canadian Citizen", matched_option: null, source: "test", confidence: 1.0, review_required: false }},
          {{ field_id: "country_cbx", value: "Canada", matched_option: "Canada", source: "test", confidence: 1.0, review_required: false }},
        ]
      }}, [selectItem, chkItem, scanned[1]]);

      assert.strictEqual(protoSetterUsed, true);
      assert.ok(selectDispatched.includes("input") && selectDispatched.includes("change"));
      assert.strictEqual(clickedOption, "Canada");
      assert.strictEqual(report.filled.length, 2);
      assert.strictEqual(report.skipped.length, 1);
      assert.ok(report.skipped[0].reason.includes("non-boolean"));
    }})().catch((err) => {{ console.error(err); process.exit(1); }});
    """
    proc = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603  # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    assert proc.returncode == 0, f"Node hardening test failed:\n{proc.stderr}\n{proc.stdout}"
