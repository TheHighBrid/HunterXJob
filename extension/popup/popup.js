/**
 * HunterXJob Extension Popup Controller
 */
document.addEventListener("DOMContentLoaded", async () => {
  const statusIndicator = document.getElementById("status-indicator");
  const statusText = document.getElementById("status-text");
  const candidateAvatar = document.getElementById("candidate-avatar");
  const candidateName = document.getElementById("candidate-name");
  const candidateMeta = document.getElementById("candidate-meta");
  const candidateTags = document.getElementById("candidate-tags");
  const platformBadge = document.getElementById("platform-badge");
  const jobTitleEl = document.getElementById("job-title");
  const jobCompanyEl = document.getElementById("job-company");
  const inputCountEl = document.getElementById("input-count");
  const btnAutofill = document.getElementById("btn-autofill");
  const btnToggleHud = document.getElementById("btn-toggle-hud");
  const btnOpenOptions = document.getElementById("btn-open-options");
  const toastArea = document.getElementById("toast-area");

  function renderCandidateCard(profile) {
    if (!profile || typeof profile !== "object") return;
    const c = profile.contact || {};
    const fullName = (profile.full_name || `${c.first_name || ""} ${c.last_name || ""}`).trim();
    if (fullName) {
      candidateName.textContent = fullName;
      const initials = fullName
        .split(/\s+/)
        .filter(Boolean)
        .slice(0, 2)
        .map((part) => part[0].toUpperCase())
        .join("");
      candidateAvatar.textContent = initials || "HX";
      candidateMeta.textContent = c.location || c.email || "Verified Profile Loaded";
    } else {
      candidateAvatar.textContent = "HX";
      candidateName.textContent = "No Profile Synced";
      candidateMeta.textContent = "Connect daemon or sync via ./hunterx extension sync";
    }

    const facts = Array.isArray(profile.facts) ? profile.facts : [];
    candidateTags.textContent = "";
    const appendTag = (text) => {
      const span = document.createElement("span");
      span.className = "tag";
      span.textContent = text;
      candidateTags.appendChild(span);
    };
    const caAuth = facts.find((f) => f && f.category === "work_authorization" && f.data && f.data.country === "CA" && f.data.authorized);
    if (caAuth) {
      appendTag(`🇨🇦 ${caAuth.data.status || "Authorized (CA)"}`);
    }
    appendTag("🛡 Truth Guard Active");
    const langCount = facts.filter((f) => f && f.category === "language").length;
    if (langCount > 0) {
      appendTag(`🗣 ${langCount} Verified Language(s)`);
    }
  }

  // Render cached profile first
  const stored = await chrome.storage.local.get(["daemonUrl", "apiKey", "profile"]);
  if (stored.profile) {
    renderCandidateCard(stored.profile);
  }

  // Check daemon connection and opportunistically sync bundle
  try {
    const urlCheck = window.HunterXDaemonUrl
      ? window.HunterXDaemonUrl.normalizeDaemonUrl(stored.daemonUrl)
      : { ok: true, url: (stored.daemonUrl || "http://localhost:8000").replace(/\/+$/, "") };
    if (!urlCheck.ok || !urlCheck.url) {
      setStandaloneMode(urlCheck.error || "Invalid daemon URL");
    } else {
      const baseUrl = urlCheck.url;
      const headers = {};
      if (stored.apiKey) headers["X-API-Key"] = stored.apiKey;
      const res = await fetch(`${baseUrl}/api/health`, { headers, signal: AbortSignal.timeout(1000) });
      if (res.ok) {
        statusIndicator.classList.remove("offline");
        statusText.textContent = "Daemon Live";
        statusIndicator.title = `Connected to local HunterXJob daemon at ${baseUrl}`;
        try {
          const bundleRes = await fetch(`${baseUrl}/api/autofill/bundle`, { headers, signal: AbortSignal.timeout(1200) });
          if (bundleRes.ok) {
            const bundle = await bundleRes.json();
            if (bundle && typeof bundle === "object" && bundle.profile && typeof bundle.profile === "object") {
              const safeVault = (bundle.vault && typeof bundle.vault === "object") ? bundle.vault : {};
              chrome.storage.local.set({ profile: bundle.profile, vault: safeVault });
              renderCandidateCard(bundle.profile);
            }
          } else if (bundleRes.status === 401 || bundleRes.status === 403) {
            statusText.textContent = "Daemon Auth Required";
            statusIndicator.title = "Daemon reachable, but X-API-Key was rejected or missing. Set API Key in Extension Options.";
          }
        } catch {
          // Ignore transient bundle sync timeout
        }
      } else {
        setStandaloneMode();
      }
    }
  } catch {
    setStandaloneMode();
  }

  function setStandaloneMode(reason) {
    statusIndicator.classList.add("offline");
    statusText.textContent = "Standalone (Portable)";
    statusIndicator.title = reason || "Operating portably without live daemon connection.";
  }

  // Get active tab info
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab && tab.id) {
    chrome.tabs.sendMessage(tab.id, { action: "HUNTERX_GET_PAGE_INFO" }, (response) => {
      if (chrome.runtime.lastError || !response) {
        platformBadge.textContent = "Page Ready";
        jobTitleEl.textContent = tab.title || "Foreground Tab";
        try {
          jobCompanyEl.textContent = new URL(tab.url || "about:blank").hostname;
        } catch {
          jobCompanyEl.textContent = "";
        }
        inputCountEl.textContent = "Ready to scan";
        return;
      }

      const { meta, platform, inputCount } = response;
      if (platform?.name) {
        platformBadge.textContent = platform.name;
      }
      if (meta) {
        jobTitleEl.textContent = meta.title || tab.title || "Job Application";
        jobCompanyEl.textContent = meta.company || "";
      }
      inputCountEl.textContent = `${inputCount} controls found`;
    });
  }

  // Autofill button click
  btnAutofill.addEventListener("click", async () => {
    if (!tab || !tab.id) return;
    btnAutofill.disabled = true;
    btnAutofill.querySelector(".btn-label").textContent = "Filling...";

    chrome.tabs.sendMessage(tab.id, { action: "HUNTERX_TRIGGER_AUTOFILL" }, (response) => {
      btnAutofill.disabled = false;
      btnAutofill.querySelector(".btn-label").textContent = "Autofill Application";

      if (chrome.runtime.lastError) {
        showToast("Could not reach form in active tab. Reload the page or open a job form.");
        return;
      }
      if (response && response.success && response.report) {
        const count = response.report.filled ? response.report.filled.length : 0;
        showToast(`✓ Filled ${count} fields! Review highlights in page before submitting.`);
      } else if (response && response.success) {
        showToast("✓ Autofill triggered. Please review the foreground form!");
      } else {
        showToast(`Autofill failed: ${(response && response.error) || "No form active"}`);
      }
    });
  });

  // Toggle HUD / Review Drawer
  btnToggleHud.addEventListener("click", () => {
    if (tab && tab.id) {
      chrome.tabs.sendMessage(tab.id, { action: "HUNTERX_TOGGLE_REVIEW" }, () => {
        if (chrome.runtime.lastError) {
          showToast("Review drawer unavailable on this tab. Reload or open a job page.");
          return;
        }
        window.close();
      });
    }
  });

  // Open Options
  btnOpenOptions.addEventListener("click", () => {
    if (chrome.runtime.openOptionsPage) {
      chrome.runtime.openOptionsPage();
    } else {
      window.open(chrome.runtime.getURL("options/options.html"));
    }
  });

  function showToast(msg) {
    toastArea.textContent = msg;
    toastArea.style.display = "block";
    setTimeout(() => {
      toastArea.style.display = "none";
    }, 3500);
  }
});
