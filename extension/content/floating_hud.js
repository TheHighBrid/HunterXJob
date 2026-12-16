/* global chrome */
/**
 * HunterXJob In-Page Floating HUD & Review Drawer
 * Provides immediate on-screen access to autofill, detection status,
 * daemon evaluation + application logging, and a pre-submission review panel.
 */
(() => {
  class FloatingHUD {
    constructor() {
      this.hudEl = null;
      this.reviewDrawerEl = null;
      this.isMinimized = false;
      this.lastReport = null;
    }

    init() {
      if (document.getElementById("hunterx-floating-hud")) return;
      this.render();
      this.attachEvents();
    }

    render() {
      const platform = window.HunterXDetectors ? window.HunterXDetectors.detectPlatform() : { name: "Job Form", id: "generic" };

      this.hudEl = document.createElement("div");
      this.hudEl.id = "hunterx-floating-hud";
      this.hudEl.className = "hunterx-hud-container";

      // Build HUD using DOM methods to avoid innerHTML security issues
      this.hudEl.appendChild(this._createHUDPill(platform));
      this.hudEl.appendChild(this._createReviewDrawer());

      document.body.appendChild(this.hudEl);
      this.reviewDrawerEl = this.hudEl.querySelector("#hunterx-review-drawer");
      this.makeDraggable(this.hudEl.querySelector("#hunterx-hud-handle"));
    }

    _createHUDPill(platform) {
      const pill = this._el("div", { class: "hunterx-hud-pill", id: "hunterx-hud-handle" });

      // Brand
      const brand = this._el("div", { class: "hunterx-hud-brand" });
      brand.appendChild(this._el("span", { class: "hunterx-hud-logo" }, "⚡"));
      brand.appendChild(this._el("span", { class: "hunterx-hud-title" }, "HunterX"));
      pill.appendChild(brand);

      // Platform
      const platformDiv = this._el("div", { class: "hunterx-hud-platform", title: platform.name });
      platformDiv.appendChild(this._el("span", { class: "hx-pulse-dot" }));
      platformDiv.appendChild(this._el("span", { class: "hx-platform-name" }, platform.name));
      pill.appendChild(platformDiv);

      // Fill button
      const fillBtn = this._el("button", {
        class: "hunterx-hud-btn hunterx-hud-btn-primary",
        id: "hunterx-btn-fill",
        title: "Autofill Foreground Form (Alt+Shift+F)"
      });
      fillBtn.appendChild(this._el("span", {}, "Fill Form"));
      fillBtn.appendChild(this._el("kbd", { class: "hx-kbd" }, "⌥⇧F"));
      pill.appendChild(fillBtn);

      // Review button
      const reviewBtn = this._el("button", {
        class: "hunterx-hud-btn hunterx-hud-btn-secondary",
        id: "hunterx-btn-review",
        title: "Review filled fields before submitting",
        style: "display:none;"
      });
      const reviewSpan = this._el("span", {}, "Review (");
      reviewSpan.appendChild(this._el("span", { id: "hunterx-count-filled" }, "0"));
      reviewSpan.appendChild(document.createTextNode(")"));
      reviewBtn.appendChild(reviewSpan);
      pill.appendChild(reviewBtn);

      // Minimize button
      const minBtn = this._el("button", {
        class: "hunterx-hud-btn-icon",
        id: "hunterx-btn-minimize",
        title: "Minimize / Expand"
      }, "−");
      pill.appendChild(minBtn);

      return pill;
    }

    _createReviewDrawer() {
      const drawer = this._el("div", {
        class: "hunterx-review-drawer",
        id: "hunterx-review-drawer",
        style: "display: none;"
      });

      // Header
      const header = this._el("div", { class: "hunterx-drawer-header" });
      const titleDiv = this._el("div", { class: "hunterx-drawer-title" });
      titleDiv.appendChild(this._el("span", { class: "hx-check-icon" }, "✓"));
      titleDiv.appendChild(this._el("span", {}, "Pre-Submission Review"));
      header.appendChild(titleDiv);
      header.appendChild(this._el("span", { class: "hunterx-drawer-badge", id: "hunterx-review-badge" }, "Ready to Review"));
      header.appendChild(this._el("button", { class: "hunterx-drawer-close", id: "hunterx-drawer-close" }, "✕"));
      drawer.appendChild(header);

      // Alert
      const alertDiv = this._el("div", { class: "hunterx-drawer-alert" });
      const strong = this._el("strong", {}, "Truth Guard Active: ");
      alertDiv.appendChild(strong);
      alertDiv.appendChild(document.createTextNode("Review all answers before submitting. HunterXJob never auto-submits your applications."));
      drawer.appendChild(alertDiv);

      // Content
      drawer.appendChild(this._el("div", { class: "hunterx-drawer-content", id: "hunterx-review-list" }));

      // Footer
      const footer = this._el("div", { class: "hunterx-drawer-footer" });
      const actions = this._el("div", { class: "hunterx-drawer-actions" });
      actions.appendChild(this._el("button", { class: "hunterx-drawer-btn", id: "hunterx-drawer-btn-refill" }, "↻ Re-scan Form"));
      actions.appendChild(this._el("button", { class: "hunterx-drawer-btn hunterx-drawer-btn-log", id: "hunterx-drawer-btn-log" }, "✓ Log Applied"));
      footer.appendChild(actions);
      footer.appendChild(this._el("span", { class: "hx-ready-hint" }, "✓ Ready to send? Review above and click Submit in the form."));
      drawer.appendChild(footer);

      return drawer;
    }

    _el(tag, attrs = {}, ...children) {
      const el = document.createElement(tag);
      for (const [key, value] of Object.entries(attrs)) {
        if (key === "style") {
          if (typeof value === "string") {
            el.style.cssText = value;
          } else if (value && typeof value === "object") {
            Object.assign(el.style, value);
          }
        } else {
          el.setAttribute(key, value);
        }
      }
      for (const child of children) {
        if (typeof child === "string") {
          el.appendChild(document.createTextNode(child));
        } else if (child instanceof Node) {
          el.appendChild(child);
        }
      }
      return el;
    }

    attachEvents() {
      const fillBtn = this.hudEl.querySelector("#hunterx-btn-fill");
      const reviewBtn = this.hudEl.querySelector("#hunterx-btn-review");
      const minimizeBtn = this.hudEl.querySelector("#hunterx-btn-minimize");
      const closeDrawerBtn = this.hudEl.querySelector("#hunterx-drawer-close");
      const refillBtn = this.hudEl.querySelector("#hunterx-drawer-btn-refill");
      const logBtn = this.hudEl.querySelector("#hunterx-drawer-btn-log");

      if (fillBtn) {
        fillBtn.addEventListener("click", () => this.triggerAutofill());
      }
      if (reviewBtn) {
        reviewBtn.addEventListener("click", () => this.toggleReviewDrawer());
      }
      if (minimizeBtn) {
        minimizeBtn.addEventListener("click", () => this.toggleMinimize());
      }
      if (closeDrawerBtn) {
        closeDrawerBtn.addEventListener("click", () => {
          this.reviewDrawerEl.style.display = "none";
        });
      }
      if (refillBtn) {
        refillBtn.addEventListener("click", () => this.triggerAutofill());
      }
      if (logBtn) {
        logBtn.addEventListener("click", () => this.triggerLogApplication());
      }
    }

    toggleMinimize() {
      this.isMinimized = !this.isMinimized;
      const pill = this.hudEl.querySelector(".hunterx-hud-pill");
      const minBtn = this.hudEl.querySelector("#hunterx-btn-minimize");
      if (this.isMinimized) {
        pill.classList.add("hunterx-minimized");
        minBtn.textContent = "+";
        this.reviewDrawerEl.style.display = "none";
      } else {
        pill.classList.remove("hunterx-minimized");
        minBtn.textContent = "−";
      }
    }

    toggleReviewDrawer() {
      const isVisible = this.reviewDrawerEl.style.display !== "none";
      this.reviewDrawerEl.style.display = isVisible ? "none" : "flex";
      if (!isVisible && this.lastReport) {
        this.renderReviewItems(this.lastReport);
      }
    }

    async triggerAutofill() {
      const fillBtn = this.hudEl.querySelector("#hunterx-btn-fill");
      // biome-ignore lint/correctness/useQwikValidLexicalScope: vanilla DOM callback, not a Qwik lexical scope
      const setFillLabel = (text, showShortcut = true) => {
        if (!fillBtn) return;
        fillBtn.textContent = "";
        const span = document.createElement("span");
        span.textContent = text;
        fillBtn.appendChild(span);
        if (showShortcut) {
          fillBtn.appendChild(document.createTextNode(" "));
          const kbd = document.createElement("kbd");
          kbd.className = "hx-kbd";
          kbd.textContent = "⌥⇧F";
          fillBtn.appendChild(kbd);
        }
      };
      setFillLabel("Filling...", false);

      const container = window.HunterXDetectors ? window.HunterXDetectors.getForegroundContainer() : document.body;
      let report;
      if (window.HunterXDaemon && typeof window.HunterXDaemon.runAutofill === "function") {
        report = await window.HunterXDaemon.runAutofill(container);
      } else if (window.HunterXEngine) {
        report = window.HunterXEngine.autofill(container);
      } else {
        report = { filled: [], skipped: [] };
      }
      const safeReport = report && typeof report === "object" ? report : { filled: [], skipped: [] };
      const filledList = Array.isArray(safeReport.filled) ? safeReport.filled : [];
      const skippedList = Array.isArray(safeReport.skipped) ? safeReport.skipped : [];
      this.lastReport = { ...safeReport, filled: filledList, skipped: skippedList };

      setFillLabel("Filled!", true);
      setTimeout(() => {
        setFillLabel("Fill Form", true);
      }, 2000);

      const reviewBtn = this.hudEl.querySelector("#hunterx-btn-review");
      const countEl = this.hudEl.querySelector("#hunterx-count-filled");
      const badgeEl = this.hudEl.querySelector("#hunterx-review-badge");
      if (reviewBtn && countEl) {
        countEl.textContent = String(filledList.length);
        reviewBtn.style.display = "inline-flex";
      }
      if (badgeEl) {
        badgeEl.textContent = safeReport.evaluatedByDaemon ? "Daemon Truth Guard" : "Standalone Mode";
      }

      this.showToast(`⚡ HunterXJob filled ${filledList.length} fields. Please review before sending!`);
      this.reviewDrawerEl.style.display = "flex";
      this.renderReviewItems(this.lastReport);

      return this.lastReport;
    }

    async triggerLogApplication() {
      const logBtn = this.hudEl.querySelector("#hunterx-drawer-btn-log");
      if (!window.HunterXDaemon || typeof window.HunterXDaemon.logApplicationToDaemon !== "function") {
        this.showToast("Daemon client unavailable.");
        return;
      }
      if (logBtn) {
        logBtn.disabled = true;
        logBtn.textContent = "Logging...";
      }
      try {
        const filledCount = this.lastReport && Array.isArray(this.lastReport.filled) ? this.lastReport.filled.length : 0;
        await window.HunterXDaemon.logApplicationToDaemon(filledCount);
        if (logBtn) logBtn.textContent = "✓ Logged";
        this.showToast("✓ Application logged to HunterXJob DB (dedup checked).");
      } catch (err) {
        if (logBtn) logBtn.textContent = "✓ Log Applied";
        this.showToast(`Could not log to daemon: ${err?.message ? err.message : "offline"}`);
      } finally {
        if (logBtn) logBtn.disabled = false;
      }
    }

    renderReviewItems(report) {
      const listEl = this.hudEl.querySelector("#hunterx-review-list");
      if (!listEl) return;
      listEl.textContent = "";

      const filled = report && Array.isArray(report.filled) ? report.filled : [];
      const skipped = report && Array.isArray(report.skipped) ? report.skipped : [];
      if (filled.length === 0 && skipped.length === 0) {
        const emptyEl = document.createElement("div");
        emptyEl.className = "hx-empty-state";
        emptyEl.textContent = "No matching form fields were detected in the active container.";
        listEl.appendChild(emptyEl);
        return;
      }

      // biome-ignore lint/correctness/useQwikValidLexicalScope: vanilla DOM callback, not a Qwik lexical scope
      const appendRow = (labelText, sourceText, valueText, warn, isSkipped) => {
        const row = document.createElement("div");
        row.className = isSkipped ? "hx-review-row hx-review-row-skipped" : "hx-review-row";

        const fieldDiv = document.createElement("div");
        fieldDiv.className = "hx-review-field";

        const nameSpan = document.createElement("span");
        nameSpan.className = "hx-field-name";
        nameSpan.textContent = labelText;

        const sourceSpan = document.createElement("span");
        sourceSpan.className = warn ? "hx-field-source hx-source-warn" : "hx-field-source";
        sourceSpan.textContent = sourceText;

        fieldDiv.appendChild(nameSpan);
        fieldDiv.appendChild(sourceSpan);

        const valDiv = document.createElement("div");
        valDiv.className = "hx-review-val";
        valDiv.title = valueText;
        valDiv.textContent = valueText;

        row.appendChild(fieldDiv);
        row.appendChild(valDiv);
        listEl.appendChild(row);
      };

      for (const item of filled) {
        appendRow(
          item.label || "Field",
          String(item.source || ""),
          String(item.value ?? ""),
          Boolean(item.review_required),
          false
        );
      }

      for (const item of skipped) {
        appendRow(
          item.label || "Field",
          "Skipped",
          item.reason || "Needs manual answer",
          true,
          true
        );
      }
    }

    showToast(message) {
      const toast = document.createElement("div");
      toast.className = "hunterx-hud-toast";
      toast.textContent = message;
      document.body.appendChild(toast);
      setTimeout(() => toast.classList.add("hx-toast-show"), 10);
      setTimeout(() => {
        toast.classList.remove("hx-toast-show");
        setTimeout(() => toast.remove(), 400);
      }, 4000);
    }

    makeDraggable(handle) {
      if (!handle) return;
      let mouseX = 0;
      let mouseY = 0;
      // biome-ignore lint/correctness/useQwikValidLexicalScope: vanilla DOM callback, not a Qwik lexical scope
      const onMouseMove = (ev) => {
        ev.preventDefault();
        const deltaX = mouseX - ev.clientX;
        const deltaY = mouseY - ev.clientY;
        mouseX = ev.clientX;
        mouseY = ev.clientY;
        const maxLeft = Math.max(0, (window.innerWidth || 0) - (this.hudEl.offsetWidth || 0));
        const maxTop = Math.max(0, (window.innerHeight || 0) - (this.hudEl.offsetHeight || 0));
        const nextTop = Math.min(maxTop, Math.max(0, this.hudEl.offsetTop - deltaY));
        const nextLeft = Math.min(maxLeft, Math.max(0, this.hudEl.offsetLeft - deltaX));
        this.hudEl.style.top = `${nextTop}px`;
        this.hudEl.style.left = `${nextLeft}px`;
        this.hudEl.style.right = "auto";
        this.hudEl.style.bottom = "auto";
      };
      // biome-ignore lint/correctness/useQwikValidLexicalScope: vanilla DOM callback, not a Qwik lexical scope
      const onMouseUp = () => {
        document.removeEventListener("mouseup", onMouseUp);
        document.removeEventListener("mousemove", onMouseMove);
      };
      handle.addEventListener("mousedown", (e) => {
        if (e.target.tagName.toLowerCase() === "button" || e.target.closest("button")) return;
        e.preventDefault();
        mouseX = e.clientX;
        mouseY = e.clientY;
        document.addEventListener("mouseup", onMouseUp);
        document.addEventListener("mousemove", onMouseMove);
      });
    }
  }

  window.HunterXHUD = new FloatingHUD();
})();
