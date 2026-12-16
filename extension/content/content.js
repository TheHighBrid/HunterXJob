/* global chrome */
/**
 * HunterXJob Content Script Coordinator
 * Bridges browser runtime messages, hotkey keyboard shortcuts,
 * dynamic SPA multi-step transitions, and daemon API integration.
 */
(() => {
  const EMPTY_PROFILE = { contact: {}, full_name: "", facts: [] };
  let daemonSyncedThisPage = false;

  // eslint-disable-next-line security-node/detect-unhandled-async-errors -- body is fully wrapped in try/catch
  async function getDaemonConfig() {
    try {
      const config = await chrome.storage.local.get(["daemonUrl", "apiKey"]);
      const guard = window.HunterXDaemonUrl;
      const check = guard ? guard.normalizeDaemonUrl(config.daemonUrl) : { ok: true, url: (config.daemonUrl || "http://localhost:8000").replace(/\/+$/, "") };
      if (!check.ok || !check.url) {
        return { ok: false, baseUrl: null, headers: { "Content-Type": "application/json" }, error: check.error || "Invalid daemon URL" };
      }
      const headers = { "Content-Type": "application/json" };
      if (config.apiKey) headers["X-API-Key"] = config.apiKey;
      return { ok: true, baseUrl: check.url, headers };
    } catch {
      const guard = window.HunterXDaemonUrl;
      const check = guard ? guard.normalizeDaemonUrl("") : { ok: true, url: "http://localhost:8000" };
      if (!check.ok || !check.url) {
        return { ok: false, baseUrl: null, headers: { "Content-Type": "application/json" }, error: check.error || "Invalid daemon URL" };
      }
      return { ok: true, baseUrl: check.url, headers: { "Content-Type": "application/json" } };
    }
  }

  async function tryFetchBundledJson(relPath, fallbackValue) {
    try {
      const url = chrome.runtime.getURL(relPath);
      // nosemgrep: rules_lgpl_javascript_ssrf_rule-node-ssrf -- chrome.runtime.getURL returns an extension-internal URL
      const res = await fetch(url);
      if (!res.ok) return fallbackValue;
      return await res.json();
    } catch {
      return fallbackValue;
    }
  }

  async function loadData(options = {}) {
    const syncDaemon = options && options.syncDaemon !== false;
    let profile = null;
    let vault = null;

    // 1. Try chrome.storage.local first
    try {
      const stored = await chrome.storage.local.get(["profile", "vault"]);
      if (stored.profile && typeof stored.profile === "object") profile = stored.profile;
      if (stored.vault && typeof stored.vault === "object") vault = stored.vault;
    } catch (e) {
      console.warn("[HunterXJob] Storage lookup fallback:", e);
    }

    // 2. Load bundled files independently (default_profile.json is optional/gitignored)
    if (!profile) {
      profile = await tryFetchBundledJson("data/default_profile.json", { ...EMPTY_PROFILE });
    }
    if (!vault) {
      vault = await tryFetchBundledJson("data/default_vault.json", {});
    }

    // 3. Opportunistic background sync with local HunterXJob daemon only on job/form pages or explicit autofill
    if (syncDaemon) {
      try {
        const { ok, baseUrl, headers } = await getDaemonConfig();
        if (ok && baseUrl) {
          const syncRes = await fetch(`${baseUrl}/api/autofill/bundle`, {
            method: "GET",
            headers,
            signal: AbortSignal.timeout(1500),
          });

          if (syncRes.ok) {
            const bundle = await syncRes.json();
            if (bundle && typeof bundle === "object" && bundle.profile && typeof bundle.profile === "object") {
              profile = bundle.profile;
              vault = (bundle.vault && typeof bundle.vault === "object") ? bundle.vault : {};
              daemonSyncedThisPage = true;
              chrome.storage.local.set({ profile, vault, daemonConnected: true });
              console.log("[HunterXJob] Synchronized live profile and vault from daemon.");
            }
          }
        }
      } catch {
        // Local daemon is not running; standalone portable mode remains active.
      }
    }

    return { profile, vault };
  }

  async function evaluateWithDaemon(container) {
    if (!window.HunterXEngine) return null;
    const scanned = window.HunterXEngine.extractFieldDescriptors(container);
    if (!scanned.length) return null;

    const platform = window.HunterXDetectors ? window.HunterXDetectors.detectPlatform() : { id: "generic" };
    const { ok, baseUrl, headers } = await getDaemonConfig();
    if (!ok || !baseUrl) return null;

    try {
      const res = await fetch(`${baseUrl}/api/autofill/evaluate`, {
        method: "POST",
        headers,
        body: JSON.stringify({
          url: window.location.href,
          platform: platform.id || "generic",
          fields: scanned.map((s) => s.descriptor),
        }),
        signal: AbortSignal.timeout(2500),
      });
      if (!res.ok) return null;
      const evalResult = await res.json();
      return window.HunterXEngine.applyEvaluatedAnswers(container, evalResult, scanned);
    } catch {
      return null;
    }
  }

  async function runAutofill(container) {
    if (!daemonSyncedThisPage) {
      const { profile, vault } = await loadData({ syncDaemon: true });
      if (window.HunterXEngine) {
        await window.HunterXEngine.init(profile, vault);
      }
    }
    const target = container || (window.HunterXDetectors ? window.HunterXDetectors.getForegroundContainer() : document.body);
    const daemonReport = await evaluateWithDaemon(target);
    if (daemonReport) return daemonReport;
    if (window.HunterXEngine) {
      return window.HunterXEngine.autofill(target);
    }
    return { filled: [], skipped: [], total: 0, evaluatedByDaemon: false };
  }

  async function logApplicationToDaemon(fieldsFilledCount = 0, notes = "") {
    const meta = window.HunterXDetectors
      ? window.HunterXDetectors.extractJobMetadata()
      : { title: document.title, company: window.location.hostname, url: window.location.href, platform: "generic" };
    const { ok, baseUrl, headers, error } = await getDaemonConfig();
    if (!ok || !baseUrl) {
      throw new Error(error || "Invalid daemon URL");
    }
    const res = await fetch(`${baseUrl}/api/autofill/log-application`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        title: meta.title || document.title || "Application",
        company: meta.company || window.location.hostname,
        url: meta.url || window.location.href,
        platform: meta.platform || "generic",
        location: "",
        fields_filled_count: Number(fieldsFilledCount) || 0,
        notes: typeof notes === "string" && notes.trim() ? notes.trim() : "Logged via HunterXJob Extension",
      }),
      signal: AbortSignal.timeout(3000),
    });
    if (!res.ok) {
      throw new Error(`Daemon returned HTTP ${res.status}`);
    }
    return await res.json();
  }

  window.HunterXDaemon = {
    getDaemonConfig,
    evaluateWithDaemon,
    runAutofill,
    logApplicationToDaemon,
  };

  async function bootstrap() {
    const platform = window.HunterXDetectors ? window.HunterXDetectors.detectPlatform() : { isJobPage: false };
    const hasFormOrDialog = Boolean(document.querySelector("form, [role='dialog'], #ia-container, .jobs-easy-apply-modal"));
    const shouldActivate = Boolean(platform.isJobPage || hasFormOrDialog);

    const { profile, vault } = await loadData({ syncDaemon: shouldActivate });
    if (window.HunterXEngine) {
      await window.HunterXEngine.init(profile, vault);
    }

    // Inject Floating HUD if on a detected job page, form, or portal
    if (shouldActivate && window.HunterXHUD) {
      window.HunterXHUD.init();
    }

    // In-page keyboard shortcut listener (Alt+Shift+F & Alt+Shift+R)
    window.addEventListener("keydown", (e) => {
      if (e.altKey && e.shiftKey && (e.key === "F" || e.key === "f" || e.code === "KeyF")) {
        e.preventDefault();
        if (window.HunterXHUD) {
          if (!document.getElementById("hunterx-floating-hud")) window.HunterXHUD.init();
          window.HunterXHUD.triggerAutofill();
        } else {
          runAutofill();
        }
      }

      if (e.altKey && e.shiftKey && (e.key === "R" || e.key === "r" || e.code === "KeyR")) {
        e.preventDefault();
        if (window.HunterXHUD) {
          if (!document.getElementById("hunterx-floating-hud")) window.HunterXHUD.init();
          window.HunterXHUD.toggleReviewDrawer();
        }
      }
    });

    // Listen for runtime messages from extension popup or background worker
    chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
      if (chrome.runtime?.id && sender?.id && sender.id !== chrome.runtime.id) {
        return false;
      }
      if (sender?.tab) {
        return false;
      }
      if (!request || typeof request !== "object") {
        return false;
      }

      if (request.action === "HUNTERX_TRIGGER_AUTOFILL") {
        if (window.HunterXHUD && !document.getElementById("hunterx-floating-hud")) {
          window.HunterXHUD.init();
        }
        const promise = window.HunterXHUD
          ? window.HunterXHUD.triggerAutofill()
          : runAutofill();
        promise
          .then((report) => sendResponse({ success: true, report }))
          .catch((err) => sendResponse({ success: false, error: String(err?.message || err) }));
        return true;
      }

      if (request.action === "HUNTERX_TOGGLE_REVIEW") {
        if (window.HunterXHUD) {
          if (!document.getElementById("hunterx-floating-hud")) window.HunterXHUD.init();
          window.HunterXHUD.toggleReviewDrawer();
        }
        sendResponse({ success: true });
        return true;
      }

      if (request.action === "HUNTERX_LOG_APPLICATION") {
        const count = window.HunterXEngine?.activeReport?.filled
          ? window.HunterXEngine.activeReport.filled.length
          : 0;
        logApplicationToDaemon(count, request.notes || "")
          .then((result) => sendResponse({ success: true, result }))
          .catch((err) => sendResponse({ success: false, error: String(err.message || err) }));
        return true;
      }

      if (request.action === "HUNTERX_GET_PAGE_INFO") {
        const meta = window.HunterXDetectors ? window.HunterXDetectors.extractJobMetadata() : {};
        const plat = window.HunterXDetectors ? window.HunterXDetectors.detectPlatform() : {};
        const container = window.HunterXDetectors ? window.HunterXDetectors.getForegroundContainer() : document.body;
        const inputCount = container ? container.querySelectorAll("input, textarea, select, [role='combobox']").length : 0;
        sendResponse({
          meta,
          platform: plat,
          inputCount,
          lastReport: window.HunterXEngine?.activeReport ?? null,
        });
        return true;
      }
    });

    // Observe DOM mutations for multi-step applications
    if (document.body) {
      const observer = new MutationObserver(() => {
        const openDialog = document.querySelector(".jobs-easy-apply-modal, #ia-container, dialog[open]");
        if (openDialog && window.HunterXHUD && !document.getElementById("hunterx-floating-hud")) {
          window.HunterXHUD.init();
        }
      });
      observer.observe(document.body, { childList: true, subtree: true });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootstrap);
  } else {
    bootstrap();
  }
})();
