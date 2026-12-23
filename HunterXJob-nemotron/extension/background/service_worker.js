/* global chrome */
/**
 * HunterXJob Background Service Worker
 * Manages global keyboard shortcuts, context menus, and background communications.
 */

// Initialize default settings and context menus on install
chrome.runtime.onInstalled.addListener(() => {
  chrome.storage.local.get(["daemonUrl"], (res) => {
    if (!res.daemonUrl) {
      chrome.storage.local.set({
        daemonUrl: "http://localhost:8000",
        apiKey: "",
        autoDetectEnabled: true,
      });
    }
  });

  // Recreate context menu item cleanly across extension updates/reloads
  chrome.contextMenus.removeAll(() => {
    void chrome.runtime.lastError;
    chrome.contextMenus.create(
      {
        id: "hunterx-autofill-context",
        title: "⚡ HunterXJob: Autofill Active Form (Alt+Shift+F)",
        contexts: ["page", "editable", "selection"],
      },
      () => {
        void chrome.runtime.lastError;
      }
    );
  });
});

// Handle Context Menu click
chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === "hunterx-autofill-context" && tab?.id) {
    sendActionToTab(tab, "HUNTERX_TRIGGER_AUTOFILL", info.pageUrl || "");
  }
});

// Handle Global Keyboard Commands (defined in manifest.json)
chrome.commands.onCommand.addListener((command) => {
  chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
    if (chrome.runtime.lastError || !tabs || tabs.length === 0 || !tabs[0].id) return;
    const activeTab = tabs[0];

    if (command === "autofill-active-form") {
      sendActionToTab(activeTab, "HUNTERX_TRIGGER_AUTOFILL");
    } else if (command === "toggle-review-panel") {
      sendActionToTab(activeTab, "HUNTERX_TOGGLE_REVIEW");
    }
  });
});

function isInjectableTabUrl(url) {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:";
  } catch {
    return false;
  }
}

/**
 * Safely send an action message to the content script in a tab.
 */
function sendActionToTab(tabOrId, action, fallbackUrl = "") {
  const tabId = typeof tabOrId === "object" && tabOrId !== null ? tabOrId.id : tabOrId;
  const tabUrl = (typeof tabOrId === "object" && tabOrId !== null ? (tabOrId.url || tabOrId.pendingUrl || "") : "") || fallbackUrl;
  if (!tabId) return;

  // biome-ignore lint/correctness/useQwikValidLexicalScope: vanilla DOM callback, not a Qwik lexical scope
  const injectAndSend = (knownUrl) => {
    if (!isInjectableTabUrl(knownUrl)) return;

    // Script may not be injected yet on this page, inject manually
    chrome.scripting.executeScript(
      {
        target: { tabId },
        files: [
          "content/daemon_url.js",
          "content/detectors.js",
          "content/autofill_engine.js",
          "content/floating_hud.js",
          "content/content.js",
        ],
      },
      () => {
        if (chrome.runtime.lastError) return;
        chrome.scripting.insertCSS(
          {
            target: { tabId },
            files: ["content/content.css"],
          },
          () => {
            if (chrome.runtime.lastError) return;
            setTimeout(() => {
              chrome.tabs.sendMessage(tabId, { action }, () => {
                void chrome.runtime.lastError;
              });
            }, 100);
          }
        );
      }
    );
  };

  chrome.tabs.sendMessage(tabId, { action }, () => {
    if (!chrome.runtime.lastError) return;
    if (tabUrl) {
      injectAndSend(tabUrl);
      return;
    }
    chrome.tabs.get(tabId, (freshTab) => {
      if (chrome.runtime.lastError || !freshTab) return;
      injectAndSend(freshTab.url || freshTab.pendingUrl || "");
    });
  });
}
