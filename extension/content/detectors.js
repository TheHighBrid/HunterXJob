/* global chrome */
/**
 * HunterXJob Content Detectors
 * Identifies active job application platforms, foreground modal forms, and metadata.
 */
(() => {
  const MAPPED_WORKDAY_PORTALS = [
    { match: "jobs.td.com", name: "TD Bank (Workday)" },
    { match: "jobs.rbc.com", name: "RBC (Workday)" },
    { match: "careers.bmo.com", name: "BMO (Workday)" },
    { match: "careers.scotiabank.com", name: "Scotiabank (Workday)" },
    { match: "careers.cibc.com", name: "CIBC (Workday)" },
    { match: "carrieres.nbc.ca", name: "National Bank (Workday)" },
    { match: "emplois.desjardins.com", name: "Desjardins (Workday)" },
    { match: "careers.payments.ca", name: "Payments Canada (Workday)" },
    { match: "bankofcanada.ca", name: "Bank of Canada (Workday)", pathIncludes: "career" },
  ];

  const MAPPED_GREENHOUSE_PORTALS = [
    { match: "careers.tangerine.ca", name: "Tangerine (Greenhouse)" },
    { match: "careers.eqbank.ca", name: "EQ Bank (Greenhouse)" },
    { match: "careers.wealthsimple.com", name: "Wealthsimple (Greenhouse)" },
    { match: "careers.interac.ca", name: "Interac (Greenhouse)" },
  ];

  function matchesDomain(host, domain) {
    const cleanHost = String(host || "").toLowerCase().replace(/\.+$/, "");
    const cleanDomain = String(domain || "").toLowerCase().replace(/\.+$/, "");
    if (!cleanHost || !cleanDomain) return false;
    return cleanHost === cleanDomain || cleanHost.endsWith(`.${cleanDomain}`);
  }

  function matchesPortal(host, path, entry) {
    if (!matchesDomain(host, entry.match)) return false;
    if (entry.pathIncludes && !path.includes(entry.pathIncludes)) return false;
    return true;
  }

  const detectors = {
    detectPlatform(loc = window.location, doc = document) {
      const host = String(loc?.hostname || "").toLowerCase();
      const path = String(loc?.pathname || "").toLowerCase();
      const href = String(loc?.href || "").toLowerCase();
      // biome-ignore lint/correctness/useQwikValidLexicalScope: vanilla DOM callback, not a Qwik lexical scope
      const hasSel = (sel) => Boolean(doc && typeof doc.querySelector === "function" && doc.querySelector(sel) !== null);

      // 1. LinkedIn
      if (matchesDomain(host, "linkedin.com")) {
        return {
          id: "linkedin",
          name: "LinkedIn Easy Apply",
          isJobPage: path.includes("/jobs/") || hasSel(".jobs-easy-apply-modal"),
          rootSelector: ".jobs-easy-apply-modal, .jobs-apply-form, [data-view-name*='easy-apply'], form",
        };
      }

      // 2. Indeed
      if (matchesDomain(host, "indeed.com") || matchesDomain(host, "indeed.ca")) {
        return {
          id: "indeed",
          name: "Indeed Smart Apply",
          isJobPage: host.includes("apply") || path.includes("/viewjob") || hasSel("#ia-container, .ia-BasePage"),
          rootSelector: "#ia-container, .ia-BasePage, div[data-testid='smart-apply-container'], form",
        };
      }

      // 3. Canadian Federal Government (GC Jobs / Emplois GC)
      if (
        matchesDomain(host, "jobs.gc.ca") ||
        matchesDomain(host, "emploisfp-psjobs.cfp-psc.gc.ca") ||
        matchesDomain(host, "psjobs-emploisfp.cfp-psc.gc.ca") ||
        (matchesDomain(host, "canada.ca") && (path.includes("jobs") || path.includes("revenue-agency/corporate/careers")))
      ) {
        return {
          id: "gc_jobs",
          name: "Government of Canada (GC Jobs)",
          isJobPage: true,
          rootSelector: "#frmApplication, .wb-frm, form[action*='process'], main, form",
        };
      }

      // 4. Ontario Public Service (OPS)
      if (matchesDomain(host, "gojobs.gov.on.ca") || (matchesDomain(host, "ontario.ca") && path.includes("careers"))) {
        return {
          id: "ops_careers",
          name: "Ontario Public Service (OPS)",
          isJobPage: true,
          rootSelector: "#applyForm, #jobQuestions, form",
        };
      }

      // 5. City of Ottawa / Ville de Gatineau
      if (
        matchesDomain(host, "cityofottawa.hua.hrsmart.com") ||
        matchesDomain(host, "ottawa.dayforcehcm.com") ||
        (matchesDomain(host, "ottawa.ca") && path.includes("jobs"))
      ) {
        return {
          id: "ottawa_careers",
          name: "City of Ottawa (Municipal)",
          isJobPage: true,
          rootSelector: "#frmApply, #formApplication, form",
        };
      }
      if (
        matchesDomain(host, "gatineau.cvmanager.com") ||
        (matchesDomain(host, "gatineau.ca") && (path.includes("emploi") || path.includes("carriere")))
      ) {
        return {
          id: "gatineau_careers",
          name: "Ville de Gatineau (Municipal)",
          isJobPage: true,
          rootSelector: "#frmApply, #formApplication, form",
        };
      }

      // 6. Québec Emploi / Canada Job Bank
      if (matchesDomain(host, "quebecemploi.gouv.qc.ca") || matchesDomain(host, "emploiquebec.gouv.qc.ca")) {
        return {
          id: "quebec_emploi",
          name: "Québec Emploi",
          isJobPage: true,
          rootSelector: "#job-apply-form, .apply-form, form",
        };
      }
      if (matchesDomain(host, "jobbank.gc.ca") || matchesDomain(host, "workbc.ca")) {
        return {
          id: "jobbank_ca",
          name: "Canada Job Bank / Provincial Portal",
          isJobPage: true,
          rootSelector: "#job-apply-form, .apply-form, form",
        };
      }

      // 7. Mapped Canadian Bank/Fintech Portals -> Underlying ATS
      const mappedWorkday = MAPPED_WORKDAY_PORTALS.find((p) => matchesPortal(host, path, p));
      if (mappedWorkday) {
        return {
          id: "workday",
          name: mappedWorkday.name,
          isJobPage: true,
          rootSelector: "[data-automation-id='applicationPage'], [data-automation-id='formFieldContainer'], main, form",
        };
      }
      const mappedGreenhouse = MAPPED_GREENHOUSE_PORTALS.find((p) => matchesPortal(host, path, p));
      if (mappedGreenhouse) {
        return {
          id: "greenhouse",
          name: mappedGreenhouse.name,
          isJobPage: true,
          rootSelector: "#application_form, form[id*='greenhouse'], form",
        };
      }

      // 8. Workday
      if (matchesDomain(host, "myworkdayjobs.com") || hasSel("[data-automation-id='applicationPage']")) {
        return {
          id: "workday",
          name: "Workday Enterprise",
          isJobPage: true,
          rootSelector: "[data-automation-id='applicationPage'], [data-automation-id='formFieldContainer'], main, form",
        };
      }

      // 9. Ashby
      if (matchesDomain(host, "ashbyhq.com") || hasSel("[data-field-path]")) {
        return {
          id: "ashby",
          name: "Ashby HQ",
          isJobPage: true,
          rootSelector: "#ashby-application-form, form",
        };
      }

      // 10. Greenhouse
      if (matchesDomain(host, "greenhouse.io") || href.includes("gh_jid=") || hasSel("#application_form, form[id*='greenhouse']")) {
        return {
          id: "greenhouse",
          name: "Greenhouse",
          isJobPage: true,
          rootSelector: "#application_form, form[id*='greenhouse'], form",
        };
      }

      // 11. Lever
      if (matchesDomain(host, "lever.co") || hasSel(".application-form, #application-form")) {
        return {
          id: "lever",
          name: "Lever",
          isJobPage: true,
          rootSelector: ".application-form, #application-form, form",
        };
      }

      // 12. SmartRecruiters
      if (matchesDomain(host, "smartrecruiters.com") || hasSel("spl-application-form")) {
        return {
          id: "smartrecruiters",
          name: "SmartRecruiters",
          isJobPage: true,
          rootSelector: "spl-application-form, form",
        };
      }

      // 13. Low-tier & Medium-tier ATS Platforms
      if (matchesDomain(host, "workable.com")) {
        return { id: "workable", name: "Workable", isJobPage: true, rootSelector: "form[data-ui='application-form'], form" };
      }
      if (matchesDomain(host, "breezy.hr")) {
        return { id: "breezy", name: "Breezy HR", isJobPage: true, rootSelector: "form.application-form, form" };
      }
      if (matchesDomain(host, "recruitee.com")) {
        return { id: "recruitee", name: "Recruitee", isJobPage: true, rootSelector: "form[data-testid='offer-application-form'], form" };
      }
      if (matchesDomain(host, "bamboohr.com")) {
        return { id: "bamboohr", name: "BambooHR", isJobPage: true, rootSelector: "form[action*='careers'], form" };
      }
      if (matchesDomain(host, "teamtailor.com")) {
        return { id: "teamtailor", name: "Teamtailor", isJobPage: true, rootSelector: "form[action*='applications'], form" };
      }
      if (matchesDomain(host, "rippling.com")) {
        return { id: "rippling", name: "Rippling ATS", isJobPage: true, rootSelector: "form, main" };
      }
      if (matchesDomain(host, "pinpointhq.com")) {
        return { id: "pinpoint", name: "Pinpoint", isJobPage: true, rootSelector: "form.application-form, form" };
      }
      if (matchesDomain(host, "applytojob.com") || matchesDomain(host, "jazzhr.com") || matchesDomain(host, "jazz.co")) {
        return { id: "jazzhr", name: "JazzHR", isJobPage: true, rootSelector: "#resumator-apply-form, form" };
      }

      // 14. Enterprise ATS (iCIMS, Oracle / Taleo)
      if (matchesDomain(host, "icims.com")) {
        return { id: "icims", name: "iCIMS", isJobPage: true, rootSelector: "#iCIMS_MainForm, form" };
      }
      if (matchesDomain(host, "oraclecloud.com") || matchesDomain(host, "taleo.net")) {
        return { id: "oracle", name: "Oracle / Taleo", isJobPage: true, rootSelector: "form" };
      }

      // Fallback: Generic job application form
      const title = doc?.title || "";
      const hasJobIndicators = /job|career|apply|application|candidate|recruit/i.test(`${title} ${href}`);
      return {
        id: "generic",
        name: hasJobIndicators ? "Job Application Portal" : "Web Form",
        isJobPage: hasJobIndicators,
        rootSelector: "dialog[open], .modal.show, .modal-open, form, main, body",
      };
    },

    getForegroundContainer() {
      const openDialog = document.querySelector("dialog[open], [role='dialog']:not([aria-hidden='true']), .modal.show, .jobs-easy-apply-modal, #ia-container");
      if (openDialog) {
        const style = typeof window !== "undefined" && typeof window.getComputedStyle === "function"
          ? window.getComputedStyle(openDialog)
          : null;
        const isFixedVisible = Boolean(style && style.position === "fixed" && style.display !== "none" && style.visibility !== "hidden");
        if (openDialog.offsetParent !== null || isFixedVisible) {
          return openDialog;
        }
      }

      const platform = this.detectPlatform();
      if (platform.rootSelector) {
        const found = document.querySelector(platform.rootSelector);
        if (found) return found;
      }

      const form = document.querySelector("form");
      return form || document.body;
    },

    extractJobMetadata() {
      let title = "";
      let company = "";

      const titleSelectors = [
        ".jobs-unified-top-card__job-title",
        ".jobsearch-JobInfoHeader-title",
        "[data-automation-id='jobPostingHeader']",
        "h1.job-title",
        "h1[class*='title']",
        "h1",
      ];
      for (const sel of titleSelectors) {
        const el = document.querySelector(sel);
        if (el?.textContent?.trim()) {
          title = el.textContent.trim();
          break;
        }
      }

      const companySelectors = [
        ".jobs-unified-top-card__company-name",
        "[data-company-name='true']",
        ".jobsearch-CompanyInfoContainer",
        "[data-automation-id='companyName']",
        ".company-name",
        "[class*='company-name'], [class*='companyName']",
      ];
      for (const sel of companySelectors) {
        const el = document.querySelector(sel);
        if (el?.textContent?.trim()) {
          company = el.textContent.trim().split("\n")[0];
          break;
        }
      }

      return {
        title: title || document.title,
        company: company || window.location.hostname.replace(/^www\./, "").split(".")[0],
        url: window.location.href,
        platform: this.detectPlatform().id,
      };
    },
  };

  if (typeof window !== "undefined") {
    window.HunterXDetectors = detectors;
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = { HunterXDetectors: detectors };
  }
})();
