/* global chrome */
/**
 * HunterXJob Autofill Engine
 * Precision form filler with React/Angular synthetic event dispatching,
 * fail-closed candidate Truth Guard compliance, daemon evaluation support,
 * and review-before-submit visual badges.
 */
(() => {
  const DESIGNATION_RULES = [
    { regex: /\bcpa\b|chartered\s+professional\s+accountant/i, tokens: ["cpa", "chartered professional accountant"] },
    { regex: /\bcfa\b|chartered\s+financial\s+analyst/i, tokens: ["cfa", "chartered financial analyst"] },
    { regex: /\bpmp\b|project\s+management\s+professional/i, tokens: ["pmp", "project management professional"] },
    { regex: /\bp\.?\s*eng\b|professional\s+engineer/i, tokens: ["p.eng", "peng", "professional engineer"] },
    { regex: /\bbar\s+(?:admission|license|licence|member)\b|law\s+society/i, tokens: ["bar", "law society"] },
  ];

  const CLEARANCE_RE = /security\s*clearance|cote\s*de\s*securite|reliability\s*status|secret\s*clearance|top\s*secret/i;
  const AFFIRMATIVE_RE = /^(yes|oui|true|1|i\s*do|i\s*agree|authorized|hold|active)$/i;
  const CLEARANCE_CLAIM_RE = /(reliability|secret|top\s*secret|enhanced|level\s*[123i]+)/i;
  // eslint-disable-next-line security/detect-unsafe-regex -- bounded alternatives matched against one label
  const NON_CANDIDATE_CONTEXT_RE = /\b(supervisor|manager|referee|reference|emergency|spouse|partner|parent|guardian|relative|witness|recommender|employer|company|organization|organisation|school|university|college|institution)\b/i;
  // eslint-disable-next-line security/detect-unsafe-regex -- bounded alternatives matched against one label
  const SENSITIVE_LEGAL_OR_EEO_RE = /criminal\s*record|felony|convict|misdemeanor|background\s*check|verification\s*des\s*antecedents|casier\s*judiciaire|antecedents\s*judiciaires|non[\s-]*compete|export\s*control|\bitar\b|sanction|disability|handicap|personne\s*handicapee|veteran|ancien\s*combattant|etat\s*de\s*veteran|armed\s*forces|\brace\b|ethnic|minorite\s*visible|autochtone|\bgender\b|identite\s*de\s*genre|pronoun|sexual\s*orientation|orientation\s*sexuelle|self[\s-]*identif|\beeo\b|employment\s*equity|equite\s*en\s*matiere\s*d\s*emploi|terms\s*(?:and|&)?\s*conditions|conditions\s*d\s*utilisation|privacy\s*(?:policy|notice)|politique\s*de\s*confidentialite|certify\s+that|under\s+penalty\s+of\s+perjury|j\s*atteste|sous\s*peine\s*de\s*parjure/i;
  // eslint-disable-next-line security/detect-unsafe-regex -- bounded alternatives matched against one label
  const US_WORK_AUTH_RE = /(?:authorized|eligible|permitted)\s*to\s*work\s*in\s*(?:the\s*)?u(?:nited)?\s*s|\bu\.?s\.?\s*work\s*authori[sz]ation/i;
  const US_CITIZEN_RE = /\bu\.?s\.?\s*citizen(?:ship)?\b|\bcitizen\s+of\s+the\s+united\s+states\b/i;
  // eslint-disable-next-line security/detect-unsafe-regex -- bounded alternatives matched against one label
  const US_SPONSORSHIP_RE = /(?:require|need).*sponsorship\s*in\s*(?:the\s*)?u(?:nited)?\s*s|\bu\.?s\.?\s*(?:visa\s*)?sponsorship/i;
  const CA_WORK_AUTH_RE = /legally\s*authorized\s*to\s*work\s*in\s*canada|eligible\s*to\s*work\s*in\s*canada|droit\s*de\s*travailler\s*au\s*canada/i;
  const CA_CITIZEN_RE = /canadian\s*citizen|permanent\s*resident|citoyen\s*canadien|statut\s*au\s*canada/i;
  const BLOCKED_FUZZY_VAULT_KEYS = new Set([
    "terms_consent",
    "agreement_consent",
    "general_consent",
    "terms_agreement",
    "disclaimer_and_consent",
    "declaration_consent",
    "background_check_consent",
    "criminal_record",
    "criminal_convictions",
    "non_compete",
    "us_citizen",
    "canadian_citizen",
    "citizenship_status",
    "work_authorization_us",
    "work_authorization_ca",
    "sponsorship_us",
    "sponsorship_ca",
    "sponsorship_required_us",
    "sponsorship_required_ca",
    "security_clearance",
    "government_clearance",
    "police_clearance",
    "cpa_designation",
    "cfa_designation",
    "pmp_designation",
    "peng_designation",
    "bar_admission",
    "disability",
    "veteran_status",
    "gender",
    "race_ethnicity",
    "voluntary_self_identification",
  ]);

  function escapeCssSelectorValue(value) {
    const raw = String(value || "");
    if (typeof CSS !== "undefined" && typeof CSS.escape === "function") {
      return CSS.escape(raw);
    }
    return raw.replace(/([^\w-])/g, "\\$1");
  }

  class AutofillEngine {
    constructor() {
      this.profile = { contact: {}, full_name: "", facts: [] };
      this.vault = {};
      this.activeReport = {
        filled: [],
        skipped: [],
        total: 0,
        timestamp: null,
      };
    }

    async init(bundledProfile, bundledVault) {
      this.profile = bundledProfile && typeof bundledProfile === "object"
        ? {
            contact: bundledProfile.contact || {},
            full_name: bundledProfile.full_name || "",
            facts: Array.isArray(bundledProfile.facts) ? bundledProfile.facts : [],
          }
        : { contact: {}, full_name: "", facts: [] };
      this.vault = bundledVault && typeof bundledVault === "object" ? bundledVault : {};
    }

    /**
     * Dispatch native events to ensure React, Vue, Angular, Workday form listeners catch updates.
     */
    setNativeValue(element, value) {
      if (!element) return;
      const isTextarea = element.tagName && element.tagName.toLowerCase() === "textarea";
      // eslint-disable-next-line xss/no-mixed-html -- DOM prototype descriptor, not HTML markup
      const proto = isTextarea ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
      const desc = Object.getOwnPropertyDescriptor(proto, "value");

      if (desc?.set) {
        desc.set.call(element, value);
      } else {
        element.value = value;
      }

      element.dispatchEvent(new Event("focus", { bubbles: true }));
      element.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
      element.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
      if (typeof KeyboardEvent === "function") {
        element.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, cancelable: true, key: "a" }));
        element.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true, cancelable: true, key: "a" }));
      }
      element.dispatchEvent(new Event("blur", { bubbles: true }));
    }

    /**
     * Dispatch native value + events on <select> so React-controlled dropdowns sync state.
     */
    setSelectValue(element, value) {
      if (!element) return;
      // eslint-disable-next-line xss/no-mixed-html -- DOM prototype descriptor, not HTML markup
      const proto = typeof window !== "undefined" && window.HTMLSelectElement
        ? window.HTMLSelectElement.prototype
        : null;
      const desc = proto ? Object.getOwnPropertyDescriptor(proto, "value") : null;
      if (desc?.set) {
        desc.set.call(element, value);
      } else {
        element.value = value;
      }
      element.dispatchEvent(new Event("focus", { bubbles: true }));
      element.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
      element.dispatchEvent(new Event("change", { bubbles: true, composed: true }));
      element.dispatchEvent(new Event("blur", { bubbles: true }));
    }

    /**
     * Extract human-readable label from the DOM for an input or control.
     */
    extractLabel(el) {
      if (!el) return "";

      // 1. Explicit <label for="...">
      if (el.id && typeof document !== "undefined") {
        const escapedId = escapeCssSelectorValue(el.id);
        const explicitLabel = document.querySelector(`label[for="${escapedId}"]`);
        if (explicitLabel?.textContent?.trim()) {
          return explicitLabel.textContent.trim();
        }
      }

      // 2. Parent <label>
      const parentLabel = typeof el.closest === "function" ? el.closest("label") : null;
      if (parentLabel?.textContent?.trim()) {
        return parentLabel.textContent.trim();
      }

      // 3. aria-labelledby
      const ariaLabelledBy = typeof el.getAttribute === "function" ? el.getAttribute("aria-labelledby") : null;
      if (ariaLabelledBy && typeof document !== "undefined") {
        const idList = ariaLabelledBy.split(/\s+/);
        const parts = idList.map((id) => {
          const target = document.getElementById(id);
          return target ? target.textContent.trim() : "";
        }).filter(Boolean);
        if (parts.length > 0) return parts.join(" ");
      }

      // 4. aria-label or placeholder
      if (typeof el.getAttribute === "function") {
        if (el.getAttribute("aria-label")) return el.getAttribute("aria-label").trim();
        if (el.getAttribute("placeholder")) return el.getAttribute("placeholder").trim();
      }

      // 5. Container legend / heading (for radio groups)
      const fieldset = typeof el.closest === "function"
        ? el.closest("fieldset, [role='radiogroup'], [role='group']")
        : null;
      if (fieldset) {
        const legend = fieldset.querySelector("legend, h2, h3, h4, span.label-text, [class*='label'], [class*='title']");
        if (legend?.textContent?.trim()) {
          return legend.textContent.trim();
        }
      }

      // 6. Closest preceding paragraph or header or data-automation container
      const container = typeof el.closest === "function"
        ? el.closest("[data-automation-id*='formField'], .ia-JobQuestions-item, .jobs-easy-apply-form-section, div[class*='question'], div[class*='field']")
        : null;
      if (container) {
        const textNode = container.querySelector("label, p, span, h3, h4, div[class*='header']");
        if (textNode && textNode !== el && textNode.textContent.trim()) {
          return textNode.textContent.trim();
        }
      }

      // 7. Fallback to name or id
      return el.name || el.id || "";
    }

    /**
     * Normalize string for fuzzy matching.
     */
    normalize(str) {
      if (!str) return "";
      return String(str)
        .toLowerCase()
        .normalize("NFD")
        .replace(/[\u0300-\u036f]/g, "")
        .replace(/[^a-z0-9\s]/g, " ")
        .replace(/\s+/g, " ")
        .trim();
    }

    getFacts(category) {
      const facts = (this.profile && Array.isArray(this.profile.facts)) ? this.profile.facts : [];
      return facts
        .filter((f) => f?.category === category && typeof f.data === "object")
        .map((f) => f.data);
    }

    hasVerifiedCertification(tokens) {
      const certs = this.getFacts("certification");
      return certs.some((c) => {
        const hay = `${c.name || ""} ${c.issuer || ""}`.toLowerCase();
        return tokens.some((tok) => hay.includes(tok));
      });
    }

    getVerifiedClearance() {
      const candidates = [
        ...this.getFacts("certification").map((c) => c.name || ""),
        ...this.getFacts("work_authorization").map((w) => w.status || ""),
      ];
      for (const item of candidates) {
        if (CLEARANCE_CLAIM_RE.test(item)) {
          return item;
        }
      }
      return null;
    }

    getWorkAuthorization(countryCode) {
      const target = String(countryCode || "").toUpperCase();
      return this.getFacts("work_authorization").find(
        (w) => String(w.country || "").toUpperCase() === target
      ) || null;
    }

    parseLocationParts() {
      const contact = this.profile?.contact || {};
      const loc = String(contact.location || "").trim();
      if (!loc) return {};
      const parts = loc.split(",").map((p) => p.trim()).filter(Boolean);
      const result = {};
      if (parts.length >= 1) result.city = parts[0];
      if (parts.length >= 2) result.state = parts[1];
      if (parts.length >= 3) result.country = parts[2];
      return result;
    }

    /**
     * Fail-closed Truth Guard for professional designations, clearances, and work auth.
     */
    applyTruthGuard(label, candidateMatch, type) {
      const norm = this.normalize(label);
      const rawVal = candidateMatch?.value !== undefined && candidateMatch.value !== null
        ? String(candidateMatch.value).trim()
        : "";

      // 1. Protected professional designations (CPA, CFA, P.Eng, Bar)
      for (const rule of DESIGNATION_RULES) {
        if (rule.regex.test(label) || rule.regex.test(norm)) {
          if (!this.hasVerifiedCertification(rule.tokens)) {
            if (!candidateMatch || AFFIRMATIVE_RE.test(rawVal)) {
              return {
                value: "No",
                source: "Truth Guard: Fail-Closed",
                confidence: 1.0,
                review_required: true,
              };
            }
          }
        }
      }

      // 2. Government security clearances
      if (CLEARANCE_RE.test(norm) || CLEARANCE_RE.test(label)) {
        const verified = this.getVerifiedClearance();
        if (!verified) {
          if (!candidateMatch || AFFIRMATIVE_RE.test(rawVal) || CLEARANCE_CLAIM_RE.test(rawVal)) {
            const safeVal = (type === "radio" || type === "checkbox")
              ? "No"
              : "I do not have security clearance";
            return {
              value: safeVal,
              source: "Truth Guard: Fail-Closed",
              confidence: 1.0,
              review_required: true,
            };
          }
        }
      }

      // 3. US work authorization, citizenship & sponsorship must come from verified US facts
      if (US_WORK_AUTH_RE.test(norm)) {
        const usAuth = this.getWorkAuthorization("US");
        if (usAuth) {
          return {
            value: usAuth.authorized ? "Yes" : "No",
            source: "Verified Profile: Work Auth (US)",
            confidence: 1.0,
          };
        }
        if (candidateMatch && AFFIRMATIVE_RE.test(rawVal)) {
          return {
            value: "No",
            source: "Truth Guard: Unverified US Auth",
            confidence: 1.0,
            review_required: true,
          };
        }
      }

      if (US_CITIZEN_RE.test(norm) || US_CITIZEN_RE.test(label)) {
        const usAuth = this.getWorkAuthorization("US");
        const statusText = usAuth?.status ? String(usAuth.status) : "";
        if (usAuth && /\bcitizen\b/i.test(statusText)) {
          return {
            value: "Yes",
            source: "Verified Profile: Citizenship (US)",
            confidence: 1.0,
          };
        }
        if (candidateMatch && AFFIRMATIVE_RE.test(rawVal)) {
          return {
            value: "No",
            source: "Truth Guard: Unverified US Citizenship",
            confidence: 1.0,
            review_required: true,
          };
        }
      }

      if (US_SPONSORSHIP_RE.test(norm) || US_SPONSORSHIP_RE.test(label)) {
        const usAuth = this.getWorkAuthorization("US");
        if (!usAuth && candidateMatch) {
          return {
            ...candidateMatch,
            review_required: true,
          };
        }
      }

      if ((CA_WORK_AUTH_RE.test(norm) || CA_CITIZEN_RE.test(norm)) && !this.getWorkAuthorization("CA")) {
        if (candidateMatch && AFFIRMATIVE_RE.test(rawVal)) {
          return {
            value: "No",
            source: CA_CITIZEN_RE.test(norm) ? "Truth Guard: Unverified CA Citizenship" : "Truth Guard: Unverified CA Auth",
            confidence: 1.0,
            review_required: true,
          };
        }
      }

      // 4. Sensitive legal, screening, consent, or EEO questions always require review
      if (candidateMatch && (SENSITIVE_LEGAL_OR_EEO_RE.test(label) || SENSITIVE_LEGAL_OR_EEO_RE.test(norm))) {
        return {
          ...candidateMatch,
          review_required: true,
        };
      }

      return candidateMatch;
    }

    /**
     * Map a label + field type to HunterXJob verified profile or vault answer.
     * Never fabricates personal PII when profile/vault is empty.
     */
    matchFieldAnswer(label, type, el = {}) {
      const norm = this.normalize(label);
      const contact = this.profile?.contact || {};
      const fullName = this.profile?.full_name
        || [contact.first_name, contact.last_name].filter(Boolean).join(" ").trim();
      const vault = this.vault || {};
      const locParts = this.parseLocationParts();
      const elName = el.name || "";
      const elAutocomplete = el.autocomplete || "";
      const isThirdParty = NON_CANDIDATE_CONTEXT_RE.test(norm);
      const isSensitiveLegalOrEeo = SENSITIVE_LEGAL_OR_EEO_RE.test(label) || SENSITIVE_LEGAL_OR_EEO_RE.test(norm);

      function getVault(key) {
        if (!Object.hasOwn(vault, key)) return null;
        // eslint-disable-next-line security/detect-object-injection -- key is vetted with Object.hasOwn
        const entry = vault[key];
        if (entry?.value !== undefined && entry.value !== null && entry.value !== "") {
          return {
            value: entry.value,
            source: `Answer Vault: ${key}`,
            confidence: entry.confidence || 1.0,
            review_required: Boolean(entry.sensitive),
          };
        }
        return null;
      };

      let match = null;

      // 1. First Name
      if (!isThirdParty && (/(first|given|prenom)\s*name/i.test(norm) || norm === "first" || elName === "firstName" || elAutocomplete === "given-name")) {
        if (contact.first_name) match = { value: contact.first_name, source: "Verified Profile: First Name", confidence: 1.0 };
      }
      // 2. Last Name
      else if (!isThirdParty && (/(last|family|surname|nom)\s*name/i.test(norm) || norm === "last" || elName === "lastName" || elAutocomplete === "family-name")) {
        if (contact.last_name) match = { value: contact.last_name, source: "Verified Profile: Last Name", confidence: 1.0 };
      }
      // 3. Full Name
      else if (!isThirdParty && (/(full|complete|legal)\s*name/i.test(norm) || norm === "name" || elAutocomplete === "name")) {
        if (fullName) match = { value: fullName, source: "Verified Profile: Full Name", confidence: 1.0 };
      }
      // 4. Email
      else if (!isThirdParty && (/email|courriel|e\s*mail/i.test(norm) || type === "email" || elAutocomplete === "email")) {
        if (contact.email) match = { value: contact.email, source: "Verified Profile: Email", confidence: 1.0 };
      }
      // 5. Phone / Mobile
      else if (!isThirdParty && (/phone|telephone|mobile|cell|num.*tel/i.test(norm) || type === "tel" || elAutocomplete === "tel")) {
        if (contact.phone) match = { value: contact.phone, source: "Verified Profile: Phone", confidence: 1.0 };
      }
      // 6. City / Ville
      else if (/\b(city|ville|municipality)\b/i.test(norm) || elAutocomplete === "address-level2") {
        match = getVault("city") || (locParts.city ? { value: locParts.city, source: "Verified Profile: Location", confidence: 0.95 } : null);
      }
      // 7. Province / State
      else if (/\b(province|state|region|territory)\b/i.test(norm) || elAutocomplete === "address-level1") {
        match = getVault("state") || (locParts.state ? { value: locParts.state, source: "Verified Profile: Location", confidence: 0.95 } : null);
      }
      // 8. Country / Pays
      else if (/\b(country|pays|nation)\b/i.test(norm) || elAutocomplete === "country-name") {
        match = getVault("country") || (locParts.country ? { value: locParts.country, source: "Verified Profile: Location", confidence: 0.95 } : null);
      }
      // 9. Postal Code / Zip
      else if (/postal\s*code|code\s*postal|zip\s*code/i.test(norm) || elAutocomplete === "postal-code") {
        match = getVault("postal_code");
      }
      // 10. Address / Location
      else if (!isThirdParty && (/street\s*address|street|adresse|location|residence/i.test(norm) || elAutocomplete === "street-address")) {
        if (contact.location) match = { value: contact.location, source: "Verified Profile: Location", confidence: 0.95 };
      }
      // 11. LinkedIn URL
      else if (!isThirdParty && /linkedin/i.test(norm)) {
        const linkedin = contact.linkedin_url || contact.linkedin;
        if (linkedin) match = { value: linkedin, source: "Verified Profile: LinkedIn", confidence: 1.0 };
      }
      // 12. GitHub / Portfolio / Website
      else if (!isThirdParty && /github/i.test(norm)) {
        const gh = contact.github_url || contact.github;
        match = gh ? { value: gh, source: "Verified Profile: GitHub", confidence: 1.0 } : getVault("github_url");
      } else if (!isThirdParty && /portfolio|website|site\s*web|personal\s*link/i.test(norm)) {
        const site = contact.website_url || contact.website;
        match = site ? { value: site, source: "Verified Profile: Website", confidence: 1.0 } : getVault("website_url");
      }
      // 13. Canadian Work Authorization & Citizenship
      else if (/legally\s*authorized\s*to\s*work\s*in\s*canada|eligible\s*to\s*work\s*in\s*canada|droit\s*de\s*travailler\s*au\s*canada/i.test(norm)) {
        const caAuth = this.getWorkAuthorization("CA");
        if (caAuth) {
          match = { value: caAuth.authorized ? "Yes" : "No", source: "Verified Profile: Work Auth (CA)", confidence: 1.0 };
        } else {
          match = getVault("work_authorization_CA");
        }
      } else if (/canadian\s*citizen|permanent\s*resident|citoyen\s*canadien|statut\s*au\s*canada/i.test(norm)) {
        const caAuth = this.getWorkAuthorization("CA");
        if (caAuth?.status) {
          match = { value: caAuth.status, source: "Verified Profile: Citizenship (CA)", confidence: 1.0 };
        } else {
          match = getVault("citizenship_status") || getVault("canadian_citizen");
        }
      } else if (/(require|need|will\s*you\s*require)\s*sponsorship\s*in\s*canada|parrainage/i.test(norm)) {
        const caAuth = this.getWorkAuthorization("CA");
        if (caAuth && typeof caAuth.requires_sponsorship === "boolean") {
          match = { value: caAuth.requires_sponsorship ? "Yes" : "No", source: "Verified Profile: Sponsorship (CA)", confidence: 1.0 };
        } else {
          match = getVault("sponsorship_CA");
        }
      }
      // 14. US Work Authorization & Sponsorship
      else if (/authorized\s*to\s*work\s*in\s*the\s*united\s*states|authorized\s*to\s*work\s*in\s*the\s*u\s*s|work\s*in\s*us/i.test(norm)) {
        const usAuth = this.getWorkAuthorization("US");
        if (usAuth) {
          match = { value: usAuth.authorized ? "Yes" : "No", source: "Verified Profile: Work Auth (US)", confidence: 1.0 };
        } else {
          match = getVault("work_authorization_US");
        }
      } else if (/(require|need)\s*sponsorship\s*in\s*the\s*united\s*states|u\s*s\s*sponsorship/i.test(norm)) {
        const usAuth = this.getWorkAuthorization("US");
        if (usAuth && typeof usAuth.requires_sponsorship === "boolean") {
          match = { value: usAuth.requires_sponsorship ? "Yes" : "No", source: "Verified Profile: Sponsorship (US)", confidence: 1.0 };
        } else {
          match = getVault("sponsorship_US");
        }
      }
      // 15. Languages & Security Clearance
      else if (/bilingual|bilingue|official\s*languages|langues\s*officielles/i.test(norm)) {
        const langs = this.getFacts("language").map((l) => String(l.name || "").toLowerCase());
        if (langs.some((l) => l.includes("english")) && langs.some((l) => l.includes("french") || l.includes("français"))) {
          match = { value: "Bilingual English/French", source: "Verified Profile: Languages", confidence: 1.0 };
        } else {
          match = getVault("bilingual_status") || getVault("language_proficiency");
        }
      } else if (/first\s*official\s*language|premiere\s*langue\s*officielle/i.test(norm)) {
        match = getVault("first_official_language");
      } else if (/second\s*official\s*language|seconde\s*langue\s*officielle/i.test(norm)) {
        match = getVault("second_official_language");
      } else if (/sle|second\s*language\s*evaluation|oral\s*proficiency|written\s*proficiency|reading\s*comprehension/i.test(norm)) {
        match = getVault("sle_proficiency");
      } else if (CLEARANCE_RE.test(norm)) {
        const clearance = this.getVerifiedClearance();
        if (clearance) {
          match = { value: clearance, source: "Verified Profile: Clearance", confidence: 1.0 };
        } else {
          match = getVault("security_clearance") || getVault("government_clearance");
        }
      }
      // 16. Salary / Notice / Relocation / Background
      else if (/salary|compensation|hourly\s*rate|remuneration|desired\s*pay|pay\s*expectation/i.test(norm)) {
        match = getVault("salary_expectation");
      } else if (/notice\s*period|preavis|how\s*soon\s*can\s*you\s*start|start\s*date|availability/i.test(norm)) {
        match = getVault("notice_period") || getVault("availability_date") || getVault("start_availability");
      } else if (/relocate|relocation|willing\s*to\s*relocate|demenager/i.test(norm)) {
        match = getVault("willing_to_relocate");
      } else if (/background\s*check|verification\s*des\s*antecedents|criminal\s*record/i.test(norm)) {
        const bg = getVault("background_check_consent");
        if (bg) {
          match = { ...bg, review_required: true };
        }
      }
      // 17. Education from verified facts
      else if (/degree|diploma|diplome|highest\s*level\s*of\s*education/i.test(norm)) {
        const edu = this.getFacts("education")[0];
        match = (edu?.degree) ? { value: edu.degree, source: "Verified Profile: Education", confidence: 1.0 } : getVault("education_degree");
      } else if (/college|university|school|institution|ecole/i.test(norm)) {
        const edu = this.getFacts("education")[0];
        match = (edu?.institution) ? { value: edu.institution, source: "Verified Profile: Education", confidence: 1.0 } : getVault("education_institution");
      } else if (/major|field\s*of\s*study|discipline/i.test(norm)) {
        const edu = this.getFacts("education")[0];
        match = (edu?.field_of_study) ? { value: edu.field_of_study, source: "Verified Profile: Education", confidence: 1.0 } : getVault("field_of_study");
      } else if (/graduation\s*year|year\s*graduated|annee\s*d\s*obtention/i.test(norm)) {
        const edu = this.getFacts("education")[0];
        const yr = edu?.end ? String(edu.end).slice(0, 4) : "";
        match = yr ? { value: yr, source: "Verified Profile: Education", confidence: 1.0 } : getVault("graduation_year");
      }
      // 18. Recent Employment from verified facts
      else if (/current\s*company|current\s*employer|most\s*recent\s*employer|employeur/i.test(norm)) {
        const jobs = this.getFacts("employment");
        const current = jobs.find((j) => j.current) || jobs[0];
        match = (current?.employer) ? { value: current.employer, source: "Verified Profile: Employment", confidence: 0.95 } : getVault("current_company");
      } else if (/current\s*title|current\s*job\s*title|current\s*role|titre/i.test(norm)) {
        const jobs = this.getFacts("employment");
        const current = jobs.find((j) => j.current) || jobs[0];
        match = (current?.title) ? { value: current.title, source: "Verified Profile: Employment", confidence: 0.95 } : getVault("current_title");
      } else if (/years\s*of\s*experience|total\s*experience|annees\s*d\s*experience/i.test(norm)) {
        match = getVault("years_of_experience");
      }
      // 18b. Protected professional designations from verified certifications
      else {
        const matchedRule = DESIGNATION_RULES.find((rule) => rule.regex.test(label) || rule.regex.test(norm));
        if (matchedRule && this.hasVerifiedCertification(matchedRule.tokens)) {
          match = { value: "Yes", source: "Verified Profile: Certification", confidence: 1.0 };
        }
      }
      // 19. Vault fallback by normalized key match for discrete controls (skip short labels, sensitive policies, and legal/EEO topics)
      if (!match && !isSensitiveLegalOrEeo && norm.length >= 4 && (type === "radio" || type === "select" || type === "checkbox")) {
        for (const [vKey, vData] of Object.entries(vault)) {
          // Object.entries only returns own properties, so no hasOwnProperty check needed
          if (!vData || vData.sensitive || BLOCKED_FUZZY_VAULT_KEYS.has(vKey.toLowerCase())) continue;
          if (vData.value === undefined || vData.value === null || vData.value === "") continue;
          const keyNorm = this.normalize(vKey);
          if (keyNorm?.length >= 4 && (norm.includes(keyNorm) || keyNorm.includes(norm))) {
            match = { value: vData.value, source: `Answer Vault: ${vKey}`, confidence: vData.confidence || 0.9 };
            break;
          }
        }
      }

      return this.applyTruthGuard(label, match, type);
    }

    /**
     * Choose best matching option for a <select> or radio group.
     */
    findBestOption(options, targetValue) {
      if (!options || options.length === 0 || targetValue === undefined || targetValue === null) return null;
      const targetStr = String(targetValue);
      const targetNorm = this.normalize(targetStr);

      for (const opt of options) {
        if (this.normalize(opt.text) === targetNorm || this.normalize(opt.value) === targetNorm) {
          return opt;
        }
      }

      const isYes = /^(yes|oui|true|1|agree)$/i.test(targetStr.trim());
      const isNo = /^(no|non|false|0|disagree)$/i.test(targetStr.trim());

      if (isYes) {
        for (const opt of options) {
          if (/^(yes|oui|true|i agree|authorized|citizen)$/i.test(opt.text.trim()) || /^(yes|true|1)$/i.test(String(opt.value).trim())) {
            return opt;
          }
        }
      }

      if (isNo) {
        for (const opt of options) {
          if (/^(no|non|false|i do not agree|decline)$/i.test(opt.text.trim()) || /^(no|false|0)$/i.test(String(opt.value).trim())) {
            return opt;
          }
        }
      }

      for (const opt of options) {
        const optNorm = this.normalize(opt.text);
        if (optNorm && targetNorm && (optNorm.includes(targetNorm) || targetNorm.includes(optNorm))) {
          return opt;
        }
      }

      return null;
    }

    /**
     * Mark an element visually so the user can easily review what was filled.
     */
    applyReviewHighlight(el, _label, match) {
      if (!el?.classList) return;
      el.classList.add("hunterx-autofilled");
      if (match.review_required) {
        el.classList.add("hunterx-review-required");
      }
      el.setAttribute("data-hunterx-source", match.source || "HunterXJob");
      el.setAttribute("data-hunterx-value", String(match.value));

      const parent = (typeof el.closest === "function" ? el.closest(".hunterx-field-wrapper") : null) || el.parentElement;
      if (parent && typeof parent.querySelector === "function" && !parent.querySelector(".hunterx-review-tag")) {
        const tag = document.createElement("span");
        tag.className = match.review_required ? "hunterx-review-tag hunterx-review-tag-warn" : "hunterx-review-tag";
        tag.title = `HunterXJob: ${match.source} (Confidence: ${Math.round((match.confidence || 0) * 100)}%)`;
        const dot = document.createElement("span");
        dot.className = "hx-badge-dot";
        const prefix = match.review_required ? "Check" : "Review";
        const bold = document.createElement("b");
        bold.textContent = String(match.source || "").split(":")[0];
        tag.appendChild(dot);
        tag.appendChild(document.createTextNode(`${prefix}: `));
        tag.appendChild(bold);
        parent.style.position = "relative";
        parent.appendChild(tag);
      }
    }

    /**
     * Scan DOM container into FieldDescriptorIn objects compatible with POST /api/autofill/evaluate.
     */
    extractFieldDescriptors(container) {
      const root = container || (typeof document !== "undefined" ? document.body : null);
      if (!root) return [];
      const inputs = Array.from(root.querySelectorAll("input, textarea, select, [role='combobox']"));
      const processedRadioGroups = new Set();
      const descriptors = [];

      for (let i = 0; i < inputs.length; i += 1) {
        // eslint-disable-next-line security/detect-object-injection -- index is bounded by the array length
        const el = inputs[i];
        if (el.type === "hidden" || el.disabled || el.readOnly) continue;
        if (el.offsetParent === null && typeof el.getAttribute === "function" && el.getAttribute("role") !== "combobox") {
          continue;
        }

        const tag = el.tagName.toLowerCase();
        const type = (el.getAttribute("type") || "text").toLowerCase();

        if (type === "radio") {
          const groupName = el.name;
          if (groupName && processedRadioGroups.has(groupName)) continue;
          if (groupName) processedRadioGroups.add(groupName);
          const escaped = escapeCssSelectorValue(groupName);
          const radios = groupName
            ? Array.from(root.querySelectorAll(`input[type='radio'][name="${escaped}"]`))
            : [el];
          const label = this.extractLabel(el) || this.extractLabel(radios[0]);
          const options = radios.map((r) => ({
            element: r,
            text: this.extractLabel(r) || r.value,
            value: r.value,
          }));
          const fieldId = el.id || groupName || `hx_radio_${i}`;
          descriptors.push({
            kind: "radio",
            element: el,
            radios: options,
            descriptor: {
              id: fieldId,
              name: groupName || fieldId,
              label,
              control_type: "radio",
              options: options.map((o) => o.text),
            },
          });
          continue;
        }

        if (type === "checkbox") {
          const label = this.extractLabel(el);
          const fieldId = el.id || el.name || `hx_chk_${i}`;
          descriptors.push({
            kind: "checkbox",
            element: el,
            descriptor: {
              id: fieldId,
              name: el.name || fieldId,
              label,
              control_type: "checkbox",
              options: [],
            },
          });
          continue;
        }

        if (tag === "select") {
          const label = this.extractLabel(el);
          const options = Array.from(el.options || []).map((opt) => ({
            element: opt,
            text: opt.textContent.trim(),
            value: opt.value,
          }));
          const fieldId = el.id || el.name || `hx_sel_${i}`;
          descriptors.push({
            kind: "select",
            element: el,
            options,
            descriptor: {
              id: fieldId,
              name: el.name || fieldId,
              label,
              control_type: "select",
              options: options.map((o) => o.text).filter(Boolean),
            },
          });
          continue;
        }

        if (tag === "textarea" || (tag === "input" && ["text", "email", "tel", "number", "url", "date", "search"].includes(type))) {
          const label = this.extractLabel(el);
          const fieldId = el.id || el.name || `hx_txt_${i}`;
          descriptors.push({
            kind: "text",
            element: el,
            controlType: type,
            descriptor: {
              id: fieldId,
              name: el.name || fieldId,
              label,
              control_type: tag === "textarea" ? "textarea" : type,
              options: [],
            },
          });
          continue;
        }

        if (typeof el.getAttribute === "function" && el.getAttribute("role") === "combobox") {
          const label = this.extractLabel(el);
          const fieldId = el.id || el.getAttribute("name") || `hx_cbx_${i}`;
          const listId = el.getAttribute("aria-controls") || el.getAttribute("aria-owns") || "";
          const listbox = listId && typeof document !== "undefined" ? document.getElementById(listId) : null;
          const optionEls = listbox ? Array.from(listbox.querySelectorAll("[role='option']")) : [];
          const options = optionEls.map((opt) => ({
            element: opt,
            text: (opt.textContent || "").trim(),
            value: opt.getAttribute("data-value") || (opt.textContent || "").trim(),
          })).filter((o) => o.text);
          descriptors.push({
            kind: "combobox",
            element: el,
            options,
            descriptor: {
              id: fieldId,
              name: el.getAttribute("name") || fieldId,
              label,
              control_type: "select",
              options: options.map((o) => o.text),
            },
          });
        }
      }

      return descriptors;
    }

    /**
     * Apply a resolved match to one scanned field item and update report.
     */
    fillScannedField(item, match, report) {
      const label = item.descriptor.label || item.descriptor.name || item.descriptor.id;
      const targetVal = match?.matched_option !== undefined && match?.matched_option !== null
        ? match.matched_option
        : (match?.value ?? null);

      if (!match || targetVal === undefined || targetVal === null || targetVal === "") {
        report.skipped.push({
          label,
          type: item.descriptor.control_type,
          reason: match?.review_required ? "Requires review" : "No verified match",
        });
        return;
      }

      if ((item.kind === "radio" || item.kind === "select") && match.matched_option === null && match.confidence === 0 && match.review_required) {
        report.skipped.push({ label, type: item.kind, reason: "Requires manual review (no option match)" });
        return;
      }

      if (item.kind === "radio") {
        const best = this.findBestOption(item.radios, String(targetVal));
        if (best?.element) {
          best.element.click();
          best.element.checked = true;
          best.element.dispatchEvent(new Event("change", { bubbles: true }));
          this.applyReviewHighlight(best.element, label, { ...match, value: best.text });
          report.filled.push({
            label,
            type: "radio",
            value: best.text,
            source: match.source,
            confidence: match.confidence,
            review_required: Boolean(match.review_required),
          });
          return;
        }
        report.skipped.push({ label, type: "radio", reason: "No matching option found" });
        return;
      }

      if (item.kind === "checkbox") {
        const valStr = String(targetVal).trim();
        const isAffirmative = /^(yes|true|agree|oui|1)$/i.test(valStr);
        const isNegative = /^(no|false|disagree|non|0)$/i.test(valStr);
        if (!isAffirmative && !isNegative) {
          report.skipped.push({ label, type: "checkbox", reason: "Ambiguous non-boolean value for checkbox" });
          return;
        }
        const shouldCheck = isAffirmative;
        if (item.element.checked !== shouldCheck) {
          item.element.click();
          item.element.checked = shouldCheck;
          item.element.dispatchEvent(new Event("change", { bubbles: true }));
        }
        this.applyReviewHighlight(item.element, label, { ...match, value: shouldCheck ? "Checked" : "Unchecked" });
        report.filled.push({
          label,
          type: "checkbox",
          value: shouldCheck ? "Checked" : "Unchecked",
          source: match.source,
          confidence: match.confidence,
          review_required: Boolean(match.review_required),
        });
        return;
      }

      if (item.kind === "select") {
        const best = this.findBestOption(item.options, String(targetVal));
        if (best?.element) {
          this.setSelectValue(item.element, best.element.value);
          this.applyReviewHighlight(item.element, label, { ...match, value: best.text });
          report.filled.push({
            label,
            type: "select",
            value: best.text,
            source: match.source,
            confidence: match.confidence,
            review_required: Boolean(match.review_required),
          });
          return;
        }
        report.skipped.push({ label, type: "select", reason: "Dropdown option not resolved" });
        return;
      }

      if (item.kind === "combobox") {
        const best = item.options && item.options.length > 0
          ? this.findBestOption(item.options, String(targetVal))
          : null;
        if (best?.element && typeof best.element.click === "function") {
          best.element.click();
          this.applyReviewHighlight(item.element, label, { ...match, value: best.text });
          report.filled.push({
            label,
            type: "combobox",
            value: best.text,
            source: match.source,
            confidence: match.confidence,
            review_required: Boolean(match.review_required),
          });
          return;
        }
        report.skipped.push({ label, type: "combobox", reason: "Custom combobox requires manual selection" });
        return;
      }

      this.setNativeValue(item.element, targetVal);
      this.applyReviewHighlight(item.element, label, { ...match, value: targetVal });
      report.filled.push({
        label,
        type: item.controlType || item.descriptor.control_type,
        value: targetVal,
        source: match.source,
        confidence: match.confidence,
        review_required: Boolean(match.review_required),
      });
    }

    /**
     * Apply answers returned by daemon POST /api/autofill/evaluate.
     */
    applyEvaluatedAnswers(container, evalResult, preScanned = null) {
      const items = preScanned || this.extractFieldDescriptors(container);
      const answers = (evalResult && Array.isArray(evalResult.answers)) ? evalResult.answers : [];
      const answersById = new Map();
      for (const ans of answers) {
        if (ans?.field_id && !answersById.has(ans.field_id)) {
          answersById.set(ans.field_id, ans);
        }
      }
      const report = {
        filled: [],
        skipped: [],
        total: items.length,
        timestamp: new Date().toISOString(),
        evaluatedByDaemon: true,
      };

      for (let i = 0; i < items.length; i += 1) {
        // eslint-disable-next-line security/detect-object-injection -- index is bounded by the array length
        const item = items[i];
        const byId = item.descriptor?.id ? answersById.get(item.descriptor.id) : undefined;
        // eslint-disable-next-line security/detect-object-injection -- index is bounded by the array length
        const answer = answers[i];
        const positional = answer && (!answer.field_id || answer.field_id === item.descriptor.id)
          ? answer
          : undefined;
        const ans = byId || positional;
        this.fillScannedField(item, ans, report);
      }

      this.activeReport = report;
      return report;
    }

    /**
     * Run local standalone autofill on the target container.
     */
    autofill(container) {
      const items = this.extractFieldDescriptors(container);
      const report = {
        filled: [],
        skipped: [],
        total: items.length,
        timestamp: new Date().toISOString(),
        evaluatedByDaemon: false,
      };

      for (const item of items) {
        const match = this.matchFieldAnswer(item.descriptor.label, item.descriptor.control_type, item.element);
        this.fillScannedField(item, match, report);
      }

      this.activeReport = report;
      return report;
    }
  }

  if (typeof window !== "undefined") {
    window.HunterXEngine = new AutofillEngine();
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = { AutofillEngine, escapeCssSelectorValue };
  }
})();
