"""CAPTCHA Detection, Solving Bridge, and Token Injection.

Detects and resolves challenges commonly found on ATS application forms:
- Google reCAPTCHA v2 / v3 / Enterprise
- hCaptcha
- Cloudflare Turnstile
- AWS WAF Challenge

Supports:
1. Passive and active DOM detection of challenge widgets & sitekeys.
2. Supervised interactive mode (monitoring for manual user resolution).
3. Automated API-based solver hook (injecting response tokens into DOM).
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Any, Protocol

logger = logging.getLogger(__name__)


@dataclass
class CaptchaChallenge:
    detected: bool
    captcha_type: str | None = None  # "recaptcha_v2", "recaptcha_v3", "hcaptcha", "turnstile"
    sitekey: str | None = None
    selector: str | None = None
    resolved: bool = False
    response_token: str | None = None


CAPTCHA_DETECT_JS = r"""
() => {
  const isInvisibleRecaptcha = !!(
    document.querySelector('iframe[src*="recaptcha"][src*="size=invisible"]') ||
    document.querySelector('.g-recaptcha[data-size="invisible"]')
  );

  const extractIframeSitekey = (selector, paramNames) => {
    const iframe = document.querySelector(selector);
    if (!iframe) return null;
    const src = iframe.getAttribute('src') || '';
    if (!src) return null;
    try {
      const parsed = new URL(src, window.location.href);
      for (const name of paramNames) {
        const val = parsed.searchParams.get(name);
        if (val) return val;
      }
      if (parsed.hash) {
        const hp = new URLSearchParams(parsed.hash.replace(/^#/, ''));
        for (const name of paramNames) {
          const val = hp.get(name);
          if (val) return val;
        }
      }
    } catch (e) {}
    return null;
  };

  // 1. Google reCAPTCHA (skip invisible v3/Enterprise badges, but continue checking other widgets)
  const recaptchaEl = document.querySelector('[name="g-recaptcha-response"], .g-recaptcha, iframe[src*="recaptcha"]');
  if (recaptchaEl && !isInvisibleRecaptcha) {
    const recaptchaWidget = document.querySelector('.g-recaptcha[data-sitekey]') || recaptchaEl.closest('[data-sitekey]');
    const sitekey = recaptchaEl.getAttribute('data-sitekey') ||
                    (recaptchaWidget ? recaptchaWidget.getAttribute('data-sitekey') : null) ||
                    extractIframeSitekey('iframe[src*="recaptcha"]', ['k', 'sitekey']);
    const resp = document.querySelector('[name="g-recaptcha-response"]');
    const token = resp ? resp.value : null;
    return {
      detected: true,
      captcha_type: 'recaptcha',
      sitekey: sitekey,
      selector: '[name="g-recaptcha-response"]',
      resolved: !!(token && token.trim().length > 0),
      response_token: token || null
    };
  }

  // 2. hCaptcha
  const hcaptchaEl = document.querySelector('[name="h-captcha-response"], .h-captcha, iframe[src*="hcaptcha"]');
  if (hcaptchaEl) {
    const fallbackEl = document.querySelector('.h-captcha[data-sitekey]') || hcaptchaEl.closest('[data-sitekey]');
    const sitekey = hcaptchaEl.getAttribute('data-sitekey') ||
                    (fallbackEl ? fallbackEl.getAttribute('data-sitekey') : null) ||
                    extractIframeSitekey('iframe[src*="hcaptcha"]', ['sitekey', 'k']);
    const resp = document.querySelector('[name="h-captcha-response"]');
    const token = resp ? resp.value : null;
    return {
      detected: true,
      captcha_type: 'hcaptcha',
      sitekey: sitekey,
      selector: '[name="h-captcha-response"]',
      resolved: !!(token && token.trim().length > 0),
      response_token: token || null
    };
  }

  // 3. Cloudflare Turnstile
  const turnstileEl = document.querySelector('[name="cf-turnstile-response"], .cf-turnstile, iframe[src*="challenges.cloudflare.com"]');
  if (turnstileEl) {
    const fallbackEl = document.querySelector('.cf-turnstile[data-sitekey]') || turnstileEl.closest('[data-sitekey]');
    const sitekey = turnstileEl.getAttribute('data-sitekey') ||
                    (fallbackEl ? fallbackEl.getAttribute('data-sitekey') : null) ||
                    extractIframeSitekey('iframe[src*="challenges.cloudflare.com"]', ['sitekey', 'k']);
    const resp = document.querySelector('[name="cf-turnstile-response"]');
    const token = resp ? resp.value : null;
    return {
      detected: true,
      captcha_type: 'turnstile',
      sitekey: sitekey,
      selector: '[name="cf-turnstile-response"]',
      resolved: !!(token && token.trim().length > 0),
      response_token: token || null
    };
  }

  return { detected: false };
}
"""


class CaptchaSolver(Protocol):
    """Protocol for external automated solving services (e.g. 2Captcha, CapSolver)."""

    async def solve(self, captcha_type: str, sitekey: str, page_url: str) -> str: ...


class MockCaptchaSolver:
    """Mock solver for testing and controlled rehearsals."""

    def __init__(self, token: str = "mock-captcha-token-valid-abc123xyz"):  # noqa: S107  # nosec B107
        self.token = token

    async def solve(self, captcha_type: str, sitekey: str, page_url: str) -> str:
        await asyncio.sleep(0.05)
        return self.token


async def detect_captcha_with_status(page: Any) -> tuple[CaptchaChallenge, bool]:
    """Scan the page DOM for known CAPTCHA elements and report whether evaluation succeeded."""
    try:
        data = await page.evaluate(CAPTCHA_DETECT_JS)
        if not isinstance(data, dict):
            return CaptchaChallenge(detected=False), False
        return (
            CaptchaChallenge(
                detected=bool(data.get("detected")),
                captcha_type=data.get("captcha_type"),
                sitekey=data.get("sitekey"),
                selector=data.get("selector"),
                resolved=bool(data.get("resolved")),
                response_token=data.get("response_token"),
            ),
            True,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Captcha detection error: %s", exc)
        return CaptchaChallenge(detected=False), False


async def detect_captcha(page: Any) -> CaptchaChallenge:
    """Scan the page DOM for known CAPTCHA elements and sitekeys."""
    challenge, _ok = await detect_captcha_with_status(page)
    return challenge


_SAFE_CAPTCHA_SELECTOR_RE = re.compile(r'^(\[name="[a-zA-Z0-9_-]+"\]|[#.][a-zA-Z0-9_-]+)$')


async def inject_captcha_token(page: Any, challenge: CaptchaChallenge, token: str) -> bool:
    """Inject a resolved token into the page DOM and trigger relevant callbacks."""
    if not token or not str(token).strip():
        logger.warning("Refusing to inject empty CAPTCHA token")
        return False
    selector = (challenge.selector or '[name="g-recaptcha-response"]').strip()
    if not _SAFE_CAPTCHA_SELECTOR_RE.match(selector):
        logger.warning("Refusing to inject CAPTCHA token into unsafe selector %r", selector)
        return False
    challenge.selector = selector

    injection_js = r"""
    ([selector, token, captchaType]) => {
      // 1. Set the hidden textarea response without HTML parsing
      const elements = document.querySelectorAll(selector);
      for (const el of elements) {
        el.value = token;
        el.textContent = token;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
      }

      // 2. Trigger data-callback if present on a CAPTCHA widget
      const widget = document.querySelector(
        '.g-recaptcha[data-callback], .h-captcha[data-callback], .cf-turnstile[data-callback], [data-sitekey][data-callback]'
      );
      if (widget) {
        const fnName = widget.getAttribute('data-callback');
        if (
          fnName &&
          fnName !== '__proto__' &&
          fnName !== 'constructor' &&
          fnName !== 'prototype' &&
          Object.prototype.hasOwnProperty.call(window, fnName) &&
          typeof window[fnName] === 'function'
        ) {
          try { window[fnName](token); } catch(e) {}
        }
      }

      // 3. Trigger grecaptcha callback if defined
      if (captchaType === 'recaptcha' && window.___grecaptcha_cfg && window.___grecaptcha_cfg.clients) {
        try {
          Object.values(window.___grecaptcha_cfg.clients).forEach(client => {
            Object.values(client).forEach(item => {
              if (item && item.callback && typeof item.callback === 'function') {
                item.callback(token);
              }
            });
          });
        } catch(e) {}
      }

      return true;
    }
    """
    try:
        await page.evaluate(injection_js, [challenge.selector, token, challenge.captcha_type or "recaptcha"])
        challenge.resolved = True
        challenge.response_token = token
        return True
    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to inject captcha token: %s", exc)
        return False


async def is_captcha_challenge_visible_with_status(page: Any) -> tuple[bool, bool]:
    """Return ``(visible, eval_ok)`` for an interactive CAPTCHA challenge modal/iframe."""
    popup_js = r"""
    () => {
      const frames = Array.from(document.querySelectorAll(
        'iframe[src*="recaptcha"][src*="bframe"], iframe[title*="recaptcha challenge" i], iframe[src*="hcaptcha.com"]'
      ));
      for (const f of frames) {
        const rect = f.getBoundingClientRect();
        if (rect.width < 200 || rect.height < 200) continue;
        if (rect.bottom <= 0 || rect.right <= 0) continue;
        let el = f;
        let visible = true;
        while (el && el !== document.body) {
          const style = window.getComputedStyle(el);
          if (style.display === 'none' || style.visibility === 'hidden' || parseFloat(style.opacity || '1') === 0) {
            visible = false;
            break;
          }
          el = el.parentElement;
        }
        if (visible) return true;
      }
      return false;
    }
    """
    try:
        return bool(await page.evaluate(popup_js)), True
    except Exception as exc:  # noqa: BLE001
        logger.debug("Captcha challenge visibility check failed: %s", exc)
        return False, False


async def is_captcha_challenge_visible(page: Any) -> bool:
    """Return True if an interactive CAPTCHA challenge modal/iframe (e.g. reCAPTCHA bframe or hCaptcha) is visibly open on screen."""
    visible, _ok = await is_captcha_challenge_visible_with_status(page)
    return visible


async def wait_for_user_captcha_resolution(
    page: Any,
    poll_interval: float = 1.0,
    timeout_seconds: float = 60.0,
) -> CaptchaChallenge:
    """Poll page until user interactively solves the CAPTCHA in supervised mode."""
    interval = max(0.01, float(poll_interval))
    loop = asyncio.get_running_loop()
    start = loop.time()
    while loop.time() - start < timeout_seconds:
        status, eval_ok = await detect_captcha_with_status(page)
        if eval_ok and status.detected and status.resolved and status.response_token:
            return status
        await asyncio.sleep(interval)
    return await detect_captcha(page)


class CloudCaptchaSolver:
    """Production automated cloud CAPTCHA solver plugin.

    Supports 2Captcha, CapSolver, and Anti-Captcha HTTP API protocols:
    - Submits challenge task (sitekey + page_url).
    - Polls for completion token.
    - Returns the resolved token for DOM injection by the caller.
    """

    def __init__(
        self,
        api_key: str | None = None,
        provider: str = "2captcha",
        base_url: str | None = None,
        poll_interval_seconds: float = 3.0,
        timeout_seconds: float = 90.0,
        *,
        allow_loopback_http: bool = False,
    ) -> None:
        from app.redirect_validator import validate_public_https_url

        self.api_key = api_key or ""
        self.provider = (provider or "2captcha").lower()
        if base_url:
            self.base_url = base_url.rstrip("/")
        elif "capsolver" in self.provider:
            self.base_url = "https://api.capsolver.com"
        elif "anti" in self.provider:
            self.base_url = "https://api.anti-captcha.com"
        else:
            self.base_url = "https://api.2captcha.com"
        validate_public_https_url(self.base_url, allow_loopback_http=allow_loopback_http)
        self.poll_interval_seconds = max(0.0, float(poll_interval_seconds))
        self.timeout_seconds = max(1.0, float(timeout_seconds))

    async def solve(
        self,
        captcha_type_or_challenge: str | CaptchaChallenge,
        sitekey_or_page_url: str = "",
        page_url: str | None = None,
        timeout_seconds: float | None = None,
    ) -> str | None:
        """Resolve a detected challenge using a cloud solving service.

        Implements ``CaptchaSolver.solve(captcha_type, sitekey, page_url)`` while
        remaining compatible with ``solve(challenge, page_url)`` calls.
        """
        if isinstance(captcha_type_or_challenge, CaptchaChallenge):
            captcha_type = captcha_type_or_challenge.captcha_type or "recaptcha"
            sitekey = captcha_type_or_challenge.sitekey or ""
            target_url = sitekey_or_page_url
        else:
            captcha_type = captcha_type_or_challenge or "recaptcha"
            sitekey = sitekey_or_page_url
            target_url = page_url or ""

        if not self.api_key or not sitekey or not target_url:
            logger.warning("CloudCaptchaSolver called without API key, sitekey, or page URL")
            return None

        from app.redirect_validator import RedirectOriginError, validate_public_https_url

        if target_url.strip().lower() != "about:blank":
            try:
                validate_public_https_url(target_url, allow_loopback_http=True)
            except RedirectOriginError as exc:
                logger.warning("CloudCaptchaSolver refused invalid page URL %r: %s", target_url, exc)
                return None

        import httpx

        turnstile_task = (
            "AntiTurnstileTaskProxyLess"
            if "capsolver" in self.provider
            else "TurnstileTaskProxyless"
        )
        task_type_map = {
            "recaptcha": "ReCaptchaV2TaskProxyLess",
            "recaptcha_v2": "ReCaptchaV2TaskProxyLess",
            "recaptcha_v3": "ReCaptchaV3TaskProxyLess",
            "hcaptcha": "HCaptchaTaskProxyLess",
            "turnstile": turnstile_task,
        }
        task_type = task_type_map.get(captcha_type.lower(), "ReCaptchaV2TaskProxyLess")
        effective_timeout = self.timeout_seconds if timeout_seconds is None else max(1.0, float(timeout_seconds))

        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            try:
                # 1. Create Task
                create_payload = {
                    "clientKey": self.api_key,
                    "task": {
                        "type": task_type,
                        "websiteURL": target_url,
                        "websiteKey": sitekey,
                    },
                }
                res = await client.post(f"{self.base_url}/createTask", json=create_payload)
                res.raise_for_status()
                data = res.json()
                if not isinstance(data, dict) or data.get("errorId", 0) != 0 or not data.get("taskId"):
                    logger.error("CloudCaptchaSolver task creation failed: %s", data)
                    return None

                task_id = data["taskId"]
                logger.info("CloudCaptchaSolver created task %s for %s", task_id, task_type)

                # 2. Poll for Result
                loop = asyncio.get_running_loop()
                start = loop.time()
                while loop.time() - start < effective_timeout:
                    if self.poll_interval_seconds > 0:
                        await asyncio.sleep(self.poll_interval_seconds)
                    else:
                        await asyncio.sleep(0)
                    poll_res = await client.post(
                        f"{self.base_url}/getTaskResult",
                        json={"clientKey": self.api_key, "taskId": task_id},
                    )
                    poll_res.raise_for_status()
                    poll_data = poll_res.json()
                    if not isinstance(poll_data, dict):
                        logger.error("CloudCaptchaSolver polling returned non-object payload: %s", poll_data)
                        return None
                    if poll_data.get("errorId", 0) != 0:
                        logger.error("CloudCaptchaSolver polling errorId: %s", poll_data)
                        return None
                    status = poll_data.get("status")

                    if status == "ready":
                        solution = poll_data.get("solution", {})
                        token = solution.get("gRecaptchaResponse") or solution.get("token") or solution.get("text")
                        if token:
                            logger.info("CloudCaptchaSolver resolved token for task %s", task_id)
                            return str(token)
                        logger.error("CloudCaptchaSolver ready response missing token: %s", poll_data)
                        return None
                    if status == "processing":
                        continue
                    logger.error("CloudCaptchaSolver polling error: %s", poll_data)
                    return None

            except Exception as exc:  # noqa: BLE001
                logger.error("CloudCaptchaSolver exception: %s", exc)
                return None

        return None

