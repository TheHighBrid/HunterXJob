/**
 * HunterXJob Daemon URL & Origin Guard
 * Validates daemonUrl before attaching X-API-Key or sending DOM form payloads.
 */
(() => {
  const DEFAULT_DAEMON_URL = "http://localhost:8000";

  function isPrivateOrLoopbackHost(rawHost) {
    const host = String(rawHost || "").toLowerCase().replace(/^\[|\]$/g, "").replace(/\.+$/, "");
    if (!host) return false;
    if (
      host === "localhost" ||
      host === "::1" ||
      host.endsWith(".ts.net") ||
      host.endsWith(".local")
    ) {
      return true;
    }
    if (/^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
    if (/^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
    if (/^192\.168\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
    if (/^172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
    if (/^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}$/.test(host)) return true;
    return false;
  }

  function normalizeDaemonUrl(rawUrl) {
    const candidate = String(rawUrl || "").trim() || DEFAULT_DAEMON_URL;
    let parsed;
    try {
      parsed = new URL(candidate);
    } catch {
      return { ok: false, url: null, error: "Invalid daemon URL format." };
    }

    const scheme = parsed.protocol.toLowerCase();
    if (scheme !== "http:" && scheme !== "https:") {
      return { ok: false, url: null, error: "Daemon URL must use http:// or https://." };
    }
    if (parsed.username || parsed.password) {
      return { ok: false, url: null, error: "Daemon URL must not contain embedded credentials." };
    }
    if (parsed.search || parsed.hash) {
      return { ok: false, url: null, error: "Daemon URL must not contain query or hash parameters." };
    }
    if (scheme === "http:" && !isPrivateOrLoopbackHost(parsed.hostname)) {
      return {
        ok: false,
        url: null,
        error: "Plain http:// daemon URLs are restricted to localhost or private tailnet hosts; use https:// for remote hosts.",
      };
    }

    const cleanPath = parsed.pathname.replace(/\/+$/, "");
    return {
      ok: true,
      url: `${parsed.origin}${cleanPath === "/" ? "" : cleanPath}`,
      error: null,
    };
  }

  const api = {
    DEFAULT_DAEMON_URL,
    isPrivateOrLoopbackHost,
    normalizeDaemonUrl,
  };

  if (typeof window !== "undefined") {
    window.HunterXDaemonUrl = api;
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})();
