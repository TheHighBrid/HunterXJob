from pathlib import Path

from app.knowledge_book import KnowledgeBook

EXAMPLE_YAML = Path(__file__).parent.parent / "examples" / "profile.example.yaml"


def test_knowledge_book_loads_from_yaml():
    kb = KnowledgeBook.from_yaml_file(EXAMPLE_YAML)
    assert kb.profile is not None
    assert kb.profile.contact["first_name"] == "Avery"
    assert kb.profile.contact["last_name"] == "Quinn"


def test_knowledge_book_contact_answers():
    kb = KnowledgeBook.from_yaml_file(EXAMPLE_YAML)
    contact = kb.get_contact_answers()

    assert contact["first_name"] == "Avery"
    assert contact["last_name"] == "Quinn"
    assert contact["full_name"] == "Avery Quinn"
    assert contact["name"] == "Avery Quinn"
    assert contact["email"] == "avery.quinn@example.com"
    assert contact["phone"] == "+1 613 555 0142"
    assert contact["org"] == "Northwind Credit Union"
    assert "urls[LinkedIn]" in contact


def test_knowledge_book_resolves_common_screening_questions():
    kb = KnowledgeBook.from_yaml_file(EXAMPLE_YAML)

    # 1. Prior employment
    ans, rule = kb.resolve_screening_question(
        "Have you ever been previously employed by D2L in any capacity?",
        options=["No", "Yes - Intern", "Yes - Full Time"],
    )
    assert ans == "No"
    assert "prior_employment" in rule

    # 2. Relocation
    ans, rule = kb.resolve_screening_question(
        "Are you willing to relocate to the location for which this role is posted?",
        options=["Yes", "No"],
    )
    assert ans == "Yes"
    assert "relocation" in rule

    # 3. Background check consent
    ans, rule = kb.resolve_screening_question(
        "Do you consent to a standard pre-employment background check?",
        options=["Yes", "No"],
    )
    assert ans == "Yes"
    assert "background_check" in rule

    # 4. Terms and disclaimer
    ans, rule = kb.resolve_screening_question(
        "Have you read and agree to the below Disclaimer and Consent?",
        options=["Yes", "No"],
    )
    assert ans == "Yes"
    assert "terms_consent" in rule

    # 5. Canadian work authorization
    ans, rule = kb.resolve_screening_question(
        "Are you legally eligible to work in Canada where this position is located?",
        options=["Authorized to work in Canada", "Need sponsorship"],
    )
    assert ans == "Authorized to work in Canada"
    assert "work_authorization" in rule

    # 6. How did you hear
    ans, rule = kb.resolve_screening_question(
        "Which of the sources below best describe how you heard about D2L?",
        options=["Company Website", "LinkedIn", "Referral", "Other"],
    )
    assert ans == "LinkedIn"
    assert "how_heard" in rule


def test_enforce_length_constraints_min_and_max():
    from app.knowledge_book import enforce_length_constraints
    # 1. Min length expansion
    short_text = "I have 5 years of financial operations experience."
    expanded = enforce_length_constraints(short_text, min_length=120)
    assert len(expanded) >= 120
    assert "financial operations" in expanded

    # 2. Max length truncation at clean boundary
    long_text = (
        "In my banking career at Scotiabank and BMO, I managed high-volume fraud investigations and customer escalations. "
        "I consistently prioritized risk mitigation, team safety, and strict regulatory adherence. "
        "My leadership contributed to significant improvements in SLA turnaround and accuracy."
    )
    truncated = enforce_length_constraints(long_text, max_length=130)
    assert len(truncated) <= 130
    assert truncated.endswith(".")


def test_knowledge_book_resolves_extended_catalog_questions():
    kb = KnowledgeBook.from_yaml_file(EXAMPLE_YAML)

    # 1. Sponsorship (future)
    ans, rule = kb.resolve_screening_question(
        "Will you now or in the future require visa sponsorship?",
        options=["Yes", "No"],
    )
    assert ans == "No"
    assert "sponsorship" in rule

    # 2. Drug screen consent
    ans, rule = kb.resolve_screening_question(
        "Are you willing to complete a pre-employment drug screening?",
        options=["Yes", "No"],
    )
    assert ans == "Yes"
    assert "drug_screening_consent" in rule

    # 3. Credit check consent
    ans, rule = kb.resolve_screening_question(
        "Do you consent to an employment-related credit history check?",
        options=["Yes", "No"],
    )
    assert ans == "Yes"
    assert "credit_check_consent" in rule

    # 4. Hourly rate & salary
    ans, rule = kb.resolve_screening_question("What is your expected hourly rate?")
    assert ans == "38"
    assert "hourly_rate_expectation" in rule

    # 5. Remote workspace
    ans, rule = kb.resolve_screening_question(
        "Do you have a dedicated workspace and high-speed internet for remote work?",
        options=["Yes", "No"],
    )
    assert ans == "Yes"
    assert "remote_workspace" in rule

    # 6. Management experience & team size
    ans, rule = kb.resolve_screening_question(
        "Do you have direct people management or supervisory experience?",
        options=["Yes", "No"],
    )
    assert ans == "Yes"
    assert "management_experience" in rule

    ans_years, _ = kb.resolve_screening_question("How many years of management experience do you have?")
    assert ans_years == "3"

    ans_size, _ = kb.resolve_screening_question(
        "What was the largest team size you have managed?",
        options=["1-5", "6-10", "11+"],
    )
    assert ans_size == "1-5"

    # 7. Demographics safe decline defaults
    ans_race, _ = kb.resolve_screening_question(
        "What is your race or ethnicity?",
        options=["Asian", "White", "Black", "Prefer not to answer"],
    )
    assert ans_race == "Prefer not to answer"

    ans_vet, _ = kb.resolve_screening_question(
        "Please select your veteran status",
        options=["I am a protected veteran", "I am not a protected veteran", "I decline to answer"],
    )
    assert ans_vet == "I am not a protected veteran"

    ans_dis, _ = kb.resolve_screening_question(
        "Do you have a disability or health condition?",
        options=["Yes", "No, I do not have a disability", "I decline to answer"],
    )
    assert ans_dis == "No, I do not have a disability"


def test_knowledge_book_ignores_file_controls_and_poison_substring_policies(tmp_path):
    from app.form_engine import ControlType, FormControl

    poison_resume = str(tmp_path / "should_never_leak_into_text.pdf")
    kb = KnowledgeBook.from_yaml_file(EXAMPLE_YAML)
    kb.custom_answers.update({
        "resume": poison_resume,
        "_systemfield_resume": "poisoned-value",
        "missing_answers_for_revenue_enablement_manager": "poisoned",
    })
    controls = [
        FormControl(key="_systemfield_resume", label="Resume", control_type=ControlType.FILE, required=True),
        FormControl(key="resume", label="Resume / CV", control_type=ControlType.FILE, required=False),
        FormControl(key="name", label="Full Name", control_type=ControlType.TEXT, required=True),
    ]
    answers = kb.resolve_answers(controls)
    assert "_systemfield_resume" not in answers
    assert "resume" not in answers
    assert answers["name"] == "Avery Quinn"

    ans_screen, rule = kb.resolve_screening_question("Please summarize your resume highlights")
    assert rule != "custom_answer_match"
    assert ans_screen != poison_resume


def test_knowledge_book_does_not_leak_hardcoded_pii_or_employers(monkeypatch):
    import httpx

    from app.form_engine import ControlType, FormControl

    kb = KnowledgeBook.from_dict({
        "contact": {
            "first_name": "Jane",
            "last_name": "Doe",
            "email": "jane@example.com",
            "location": "Vancouver, BC",
        },
        "employment": [
            {"employer": "Pacific Tech Corp", "title": "Security Analyst", "current": True},
        ],
        "languages": [
            {"name": "English", "proficiency": "Native"},
        ],
        "certifications": [
            {"name": "CPA"},
        ],
    })

    # Non-bilingual profile must not claim Bilingual
    ans_bi, _ = kb.resolve_screening_question("Are you bilingual in English and French?", options=["Yes", "No"])
    assert ans_bi == "No"

    # Location must reflect Vancouver, BC rather than hardcoded Ottawa/Ontario, and city-only prompts extract city
    answers = kb.resolve_answers([
        FormControl(key="_systemfield_location", label="Location", control_type=ControlType.TEXT, required=True),
        FormControl(key="province", label="Province and Country", control_type=ControlType.TEXT, required=True),
        FormControl(key="city_en", label="Which city do you reside in?", control_type=ControlType.TEXT, required=True),
        FormControl(key="city_fr", label="Dans quelle ville habitez-vous?", control_type=ControlType.TEXT, required=True),
        FormControl(key="city_prov", label="Current location (City, Province)", control_type=ControlType.TEXT, required=True),
    ])
    assert answers["_systemfield_location"] == "Vancouver, BC"
    assert answers["province"] == "BC"
    assert answers["city_en"] == "Vancouver"
    assert answers["city_fr"] == "Vancouver"
    assert answers["city_prov"] == "BC"

    # Fallback narrative and Ollama prompt must reference Pacific Tech Corp / Jane Doe, never hardcoded PII
    captured_prompts: list[str] = []

    def fake_post(url, json=None, timeout=None):
        captured_prompts.append((json or {}).get("prompt", ""))
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(httpx, "post", fake_post)
    narrative, rule = kb.resolve_with_llm_or_fallback("Describe a challenging situation at work.", control_type="textarea")
    assert rule == "heuristic_narrative_fallback"
    assert "Pacific Tech Corp" in narrative
    assert "Mohamed" not in narrative
    assert "Scotiabank" not in narrative
    assert captured_prompts and "Jane Doe" in captured_prompts[0]
    assert "Mohamed" not in captured_prompts[0]

    # Verified CPA profile may answer Yes via Ollama when credential is verified
    monkeypatch.setattr(
        httpx,
        "post",
        lambda url, json=None, timeout=None: httpx.Response(
            200,
            json={"response": "0"},
            request=httpx.Request("POST", url),
        ),
    )
    cpa_ans, cpa_rule = kb.resolve_with_llm_or_fallback(
        "Do you hold a CPA designation?",
        options=["Yes", "No"],
    )
    assert cpa_ans == "Yes"
    assert cpa_rule == "ollama_option_choice"

    # Unverified security clearance still fails closed even if Ollama returns Yes
    clr_ans, clr_rule = kb.resolve_with_llm_or_fallback(
        "Do you hold an active security clearance?",
        options=["Yes", "No"],
    )
    assert clr_ans == "No"
    assert clr_rule != "ollama_option_choice"


def test_knowledge_book_ollama_url_blocks_ssrf_and_plaintext_remote(monkeypatch):
    for bad in (
        "http://169.254.169.254/latest/meta-data",
        "http://remote-ollama.example.com:11434",
        "https://10.0.0.5:11434",
        "https://metadata.google.internal",
        "ftp://127.0.0.1:11434",
    ):
        monkeypatch.setenv("OLLAMA_BASE_URL", bad)
        assert KnowledgeBook._ollama_generate_url() == "http://127.0.0.1:11434/api/generate"

    monkeypatch.setenv("OLLAMA_BASE_URL", "http://127.0.0.1:11435/")
    assert KnowledgeBook._ollama_generate_url() == "http://127.0.0.1:11435/api/generate"

    monkeypatch.setenv("OLLAMA_BASE_URL", "https://ollama.example.com")
    assert KnowledgeBook._ollama_generate_url() == "https://ollama.example.com/api/generate"


def test_local_ai_rejects_unsafe_ollama_base_url_and_disables_redirects(monkeypatch):
    import httpx

    from app.ai import AIError, LocalAI
    from app.config import Settings

    for bad in ("http://169.254.169.254", "http://remote.example:11434", "https://10.0.0.2"):
        ai = LocalAI(Settings(_env_file=None, ollama_base_url=bad, ai_max_retries=2))
        health = ai.health()
        assert health["ok"] is False
        try:
            ai.generate("hello")
        except AIError as exc:
            assert "Unsafe Ollama base URL" in str(exc)
        else:
            raise AssertionError(f"Expected AIError for {bad}")

    seen: list[tuple[str, str, bool | None]] = []

    def fake_post(url, **kwargs):
        seen.append(("POST", url, kwargs.get("follow_redirects")))
        return httpx.Response(200, json={"response": "ok"}, request=httpx.Request("POST", url))

    def fake_get(url, **kwargs):
        seen.append(("GET", url, kwargs.get("follow_redirects")))
        return httpx.Response(200, json={"models": [{"name": "llama3.2:3b"}]}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(httpx, "get", fake_get)

    good_ai = LocalAI(Settings(_env_file=None, ollama_base_url="http://127.0.0.1:11434"))
    assert good_ai.generate("hello") == "ok"
    assert good_ai.health() == {"ok": True, "models": ["llama3.2:3b"]}
    assert seen == [
        ("POST", "http://127.0.0.1:11434/api/generate", False),
        ("GET", "http://127.0.0.1:11434/api/tags", False),
    ]


def test_knowledge_book_never_infers_or_auto_affirms_sensitive_or_policy_held_controls(monkeypatch):
    import httpx

    from app.form_engine import ControlType, FormControl

    kb = KnowledgeBook.from_dict({
        "contact": {"first_name": "Jane", "last_name": "Doe", "email": "jane@example.com"},
        "employment": [{"employer": "Pacific Tech Corp", "title": "Fraud Analyst", "current": True}],
    })

    # Track any accidental Ollama calls
    llm_calls: list[str] = []

    def fail_if_called(url, **kwargs):
        llm_calls.append(url)
        raise AssertionError("LLM must never be called for sensitive/legal/policy-held questions")

    monkeypatch.setattr(httpx, "post", fail_if_called)

    # 1. Sensitive single-option acknowledgment must NOT auto-accept via single_option_acknowledgment
    ans, rule = kb.resolve_screening_question(
        "I certify that I have never been convicted of a felony or criminal offense",
        options=["I certify"],
    )
    assert ans is None
    assert rule != "single_option_acknowledgment"

    # Non-sensitive single-option acknowledgment still works cleanly
    ok_ans, ok_rule = kb.resolve_screening_question(
        "Please confirm you saw the office notice",
        options=["Confirmed"],
    )
    assert ok_ans == "Confirmed"
    assert ok_rule == "single_option_acknowledgment"

    # 2. Sensitive/legal checkboxes & required sensitive/EEO fields must NOT be auto-checked or LLM-guessed
    controls = [
        FormControl(
            key="criminal_consent",
            label="I consent to criminal record disclosure",
            control_type=ControlType.CHECKBOX,
            required=True,
            legal=True,
            sensitive=True,
        ),
        FormControl(
            key="citizenship_box",
            label="I certify my Canadian citizenship status for this role",
            control_type=ControlType.CHECKBOX,
            required=True,
            legal=True,
        ),
        FormControl(
            key="criminal_narrative",
            label="Please describe any criminal record or pending charges",
            control_type=ControlType.TEXTAREA,
            required=True,
        ),
        FormControl(
            key="eeoc_custom",
            label="What is your sexual orientation?",
            control_type=ControlType.SELECT,
            required=True,
            section="eeoc",
            sensitive=True,
            options=["Option A", "Option B"],
        ),
        FormControl(
            key="privacy_agree",
            label="I agree to the privacy policy",
            control_type=ControlType.CHECKBOX,
            required=True,
            legal=True,
            sensitive=False,
        ),
    ]
    resolved = kb.resolve_answers(controls)
    assert "criminal_consent" not in resolved
    assert "citizenship_box" not in resolved
    assert "criminal_narrative" not in resolved
    assert "eeoc_custom" not in resolved
    assert resolved["privacy_agree"] in (True, "Yes")
    assert llm_calls == []

    # 3. Direct resolve_with_llm_or_fallback also fails closed on sensitive non-credential topics
    sens_ans, sens_rule = kb.resolve_with_llm_or_fallback(
        "Have you ever been convicted of a criminal offense?",
        options=["Yes", "No"],
    )
    assert sens_ans is None
    assert sens_rule == "sensitive_question_requires_review"
    assert llm_calls == []

    # 4. Policy-held (mode='review') item must never fall through to checkbox auto-agree or LLM fallback
    class _HeldPolicy:
        key = "held_custom_policy"
        mode = "review"
        answer = None
        option_equivalents = ()
        answer_variants = ()

    monkeypatch.setattr(
        "app.knowledge_book.classify_question",
        lambda _q: {"canonical_key": "held_custom_policy", "policy_item": _HeldPolicy()},
    )
    held_controls = [
        FormControl(
            key="held_box",
            label="Custom privacy consent question",
            control_type=ControlType.CHECKBOX,
            required=True,
            legal=True,
        ),
    ]
    assert kb.resolve_answers(held_controls) == {}
    assert llm_calls == []
