/* global chrome */
/**
 * HunterXJob Options / Settings Controller
 */
// eslint-disable-next-line security-node/detect-unhandled-async-errors -- initialization falls back to defaults on failure
document.addEventListener("DOMContentLoaded", async () => {
  const daemonUrlInput = document.getElementById("daemon-url");
  const apiKeyInput = document.getElementById("api-key");
  const btnSave = document.getElementById("btn-save");
  const btnTestDaemon = document.getElementById("btn-test-daemon");
  const testStatus = document.getElementById("test-status");
  const btnSyncDaemon = document.getElementById("btn-sync-daemon");
  const btnResetDefaults = document.getElementById("btn-reset-defaults");

  const profileName = document.getElementById("profile-name");
  const profileEmail = document.getElementById("profile-email");
  const profilePhone = document.getElementById("profile-phone");
  const profileLocation = document.getElementById("profile-location");
  const profileWorkAuth = document.getElementById("profile-work-auth");
  const profileLanguages = document.getElementById("profile-languages");

  const vaultFilter = document.getElementById("vault-filter");
  const vaultTbody = document.getElementById("vault-tbody");

  const EMPTY_PROFILE = { contact: {}, full_name: "", facts: [] };

  async function tryFetchBundledJson(relPath, fallbackValue) {
    try {
      // nosemgrep: rules_lgpl_javascript_ssrf_rule-node-ssrf -- chrome.runtime.getURL returns an extension-internal URL
      const res = await fetch(chrome.runtime.getURL(relPath));
      if (!res.ok) return fallbackValue;
      return await res.json();
    } catch {
      return fallbackValue;
    }
  }

  let currentProfile = { ...EMPTY_PROFILE };
  let currentVault = {};

  // Load saved settings
  const stored = await chrome.storage.local.get(["daemonUrl", "apiKey", "profile", "vault"]);
  if (stored.daemonUrl) daemonUrlInput.value = stored.daemonUrl;
  if (stored.apiKey) apiKeyInput.value = stored.apiKey;

  currentProfile = stored.profile || await tryFetchBundledJson("data/default_profile.json", { ...EMPTY_PROFILE });
  currentVault = stored.vault || await tryFetchBundledJson("data/default_vault.json", {});

  renderProfile(currentProfile);
  renderVault(currentVault);

  function resolveValidatedDaemonUrl() {
    const raw = daemonUrlInput.value.trim();
    if (window.HunterXDaemonUrl) {
      return window.HunterXDaemonUrl.normalizeDaemonUrl(raw);
    }
    return { ok: true, url: (raw || "http://localhost:8000").replace(/\/+$/, ""), error: null };
  }

  // Save settings
  btnSave.addEventListener("click", () => {
    const check = resolveValidatedDaemonUrl();
    if (!check.ok || !check.url) {
      testStatus.textContent = check.error || "Invalid daemon URL.";
      testStatus.style.color = "#ef4444";
      return;
    }
    daemonUrlInput.value = check.url;
    chrome.storage.local.set({
      daemonUrl: check.url,
      apiKey: apiKeyInput.value.trim(),
    }, () => {
      if (chrome.runtime.lastError) {
        testStatus.textContent = `Save failed: ${chrome.runtime.lastError.message}`;
        testStatus.style.color = "#ef4444";
        return;
      }
      testStatus.textContent = "";
      btnSave.textContent = "Saved ✓";
      setTimeout(() => { btnSave.textContent = "Save Settings"; }, 2000);
    });
  });

  // Test daemon connection
  btnTestDaemon.addEventListener("click", async () => {
    const check = resolveValidatedDaemonUrl();
    if (!check.ok || !check.url) {
      testStatus.textContent = check.error || "Invalid daemon URL.";
      testStatus.style.color = "#ef4444";
      return;
    }
    testStatus.textContent = "Testing...";
    testStatus.style.color = "#94a3b8";

    try {
      const headers = {};
      if (apiKeyInput.value.trim()) headers["X-API-Key"] = apiKeyInput.value.trim();

      const res = await fetch(`${check.url}/api/auth/check`, { headers, signal: AbortSignal.timeout(2000) });
      if (res.ok) {
        testStatus.textContent = "Connected & authenticated! ✓";
        testStatus.style.color = "#10b981";
      } else {
        testStatus.textContent = `Daemon error (Status: ${res.status})`;
        testStatus.style.color = "#ef4444";
      }
    } catch {
      testStatus.textContent = "Cannot reach daemon. Is './hunterx daemon' running?";
      testStatus.style.color = "#f59e0b";
    }
  });

  // Sync from Daemon
  btnSyncDaemon.addEventListener("click", async () => {
    const check = resolveValidatedDaemonUrl();
    if (!check.ok || !check.url) {
      testStatus.textContent = check.error || "Invalid daemon URL.";
      testStatus.style.color = "#ef4444";
      return;
    }
    btnSyncDaemon.textContent = "Syncing...";
    try {
      const headers = {};
      if (apiKeyInput.value.trim()) headers["X-API-Key"] = apiKeyInput.value.trim();

      const res = await fetch(`${check.url}/api/autofill/bundle`, { headers, signal: AbortSignal.timeout(3000) });
      if (res.ok) {
        const bundle = await res.json();
        if (!bundle || typeof bundle !== "object" || !bundle.profile || typeof bundle.profile !== "object") {
          testStatus.textContent = "Daemon returned an invalid bundle payload.";
          testStatus.style.color = "#ef4444";
          btnSyncDaemon.textContent = "↻ Sync from Running Daemon";
          return;
        }
        currentProfile = bundle.profile;
        currentVault = (bundle.vault && typeof bundle.vault === "object") ? bundle.vault : {};
        chrome.storage.local.set({ profile: currentProfile, vault: currentVault }, () => {
          void chrome.runtime.lastError;
        });
        renderProfile(currentProfile);
        renderVault(currentVault);
        testStatus.textContent = "Synced profile & vault from daemon ✓";
        testStatus.style.color = "#10b981";
        btnSyncDaemon.textContent = "Synced ✓";
        setTimeout(() => { btnSyncDaemon.textContent = "↻ Sync from Running Daemon"; }, 2000);
      } else {
        testStatus.textContent = `Failed to sync from daemon (HTTP ${res.status})`;
        testStatus.style.color = "#ef4444";
        btnSyncDaemon.textContent = "↻ Sync from Running Daemon";
      }
    } catch {
      testStatus.textContent = `Error reaching daemon at ${check.url}`;
      testStatus.style.color = "#f59e0b";
      btnSyncDaemon.textContent = "↻ Sync from Running Daemon";
    }
  });

  // Reset to Defaults
  btnResetDefaults.addEventListener("click", async () => {
    if (confirm("Reset profile and vault to bundled defaults?")) {
      const [pData, vData] = await Promise.all([
        tryFetchBundledJson("data/default_profile.json", { ...EMPTY_PROFILE }),
        tryFetchBundledJson("data/default_vault.json", {}),
      ]);
      currentProfile = pData;
      currentVault = vData;
      chrome.storage.local.set({ profile: currentProfile, vault: currentVault });
      renderProfile(currentProfile);
      renderVault(currentVault);
    }
  });

  // Vault Filter
  vaultFilter.addEventListener("input", () => {
    renderVault(currentVault, vaultFilter.value.trim());
  });

  function renderProfile(profile) {
    const c = profile?.contact || {};
    const facts = (profile && Array.isArray(profile.facts)) ? profile.facts : [];
    const name = profile?.full_name || `${c.first_name || ""} ${c.last_name || ""}`.trim();
    profileName.textContent = name || "Not synced";
    profileEmail.textContent = c.email || "Not set";
    profilePhone.textContent = c.phone || "Not set";
    profileLocation.textContent = c.location || "Not set";

    if (profileWorkAuth) {
      const auths = facts
        .filter((f) => f?.category === "work_authorization" && f.data?.authorized)
        .map((f) => `${f.data.country}${f.data.status ? ` (${f.data.status})` : ""}`);
      profileWorkAuth.textContent = auths.length ? auths.join(", ") : "Not verified";
    }

    if (profileLanguages) {
      const langs = facts
        .filter((f) => f?.category === "language" && f.data?.name)
        .map((f) => `${f.data.name}${f.data.proficiency ? ` (${f.data.proficiency})` : ""}`);
      profileLanguages.textContent = langs.length ? langs.join(", ") : "Not verified";
    }
  }

  function renderVault(vault, query = "") {
    vaultTbody.textContent = "";
    const filter = query.toLowerCase();

    const keys = Object.keys(vault || {}).sort();
    for (const key of keys) {
      // Object.keys only returns own properties, so no hasOwnProperty check needed
      // eslint-disable-next-line security/detect-object-injection -- key comes from Object.keys(vault)
      const item = vault[key];
      const isSensitive = Boolean(item?.sensitive);
      const valStr = isSensitive ? "•••••••• (sensitive)" : String(item?.value || "");
      const searchableVal = isSensitive ? "sensitive" : valStr.toLowerCase();
      if (filter && !key.toLowerCase().includes(filter) && !searchableVal.includes(filter)) {
        continue;
      }

      const tr = document.createElement("tr");

      const tdKey = document.createElement("td");
      const strongKey = document.createElement("strong");
      strongKey.textContent = key;
      tdKey.appendChild(strongKey);

      const tdVal = document.createElement("td");
      tdVal.textContent = valStr;

      const tdScope = document.createElement("td");
      const badgeSpan = document.createElement("span");
      badgeSpan.className = "badge-scope";
      badgeSpan.textContent = item?.scope || "global";
      tdScope.appendChild(badgeSpan);

      const tdConf = document.createElement("td");
      tdConf.textContent = `${Math.round(((item?.confidence || 1.0) * 100))}%`;

      tr.appendChild(tdKey);
      tr.appendChild(tdVal);
      tr.appendChild(tdScope);
      tr.appendChild(tdConf);
      vaultTbody.appendChild(tr);
    }
  }
});
