"""Native Human Intervention and Supervised Browser Bridge.

Provides a safe, controlled mechanism for human interactions during execution:
- Interactive CAPTCHA / puzzle solving
- Multi-factor authentication (MFA / 2FA)
- Employer account login / SSO
- Ambiguous or unexpected platform challenges

ARCHITECTURAL PRINCIPLES:
1. Single-Session Browser Ownership: Maintains Playwright page ownership within
   the existing browser instance. No session handoff, process spawning, or IPC transfers.
2. Context Preservation: Keeps all filled form values and DOM state intact.
3. Unobtrusive In-Page Guidance: Injects a lightweight notification banner in headed
   mode explaining why intervention is needed.
4. Fail-Closed Safety: If the user cancels or the timeout expires, the session exits
   safely to ReviewTask without crashing, resubmitting, or dropping orphan processes.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Any

from app.captcha_bridge import detect_captcha_with_status, is_captcha_challenge_visible_with_status

logger = logging.getLogger(__name__)


class InterventionType(str, Enum):
    CAPTCHA = "captcha"
    MFA = "mfa"
    LOGIN = "login"
    UNEXPECTED_CHALLENGE = "unexpected_challenge"
    MANUAL_REVIEW = "manual_review"


class InterventionStatus(str, Enum):
    RESOLVED = "resolved"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True)
class InterventionResult:
    status: InterventionStatus
    intervention_type: InterventionType
    duration_seconds: float
    message: str
    completed_at: str

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        data["intervention_type"] = self.intervention_type.value
        return data


BANNER_INJECT_JS = r"""
(msg) => {
  let existing = document.getElementById('hx-intervention-banner');
  if (existing) {
    const existingSpan = existing.querySelector('span');
    if (existingSpan) {
      existingSpan.innerText = '🛡️ HunterXJob: ' + msg;
    } else {
      existing.innerText = '🛡️ HunterXJob: ' + msg;
    }
    return;
  }
  const banner = document.createElement('div');
  banner.id = 'hx-intervention-banner';
  banner.style.position = 'fixed';
  banner.style.top = '0';
  banner.style.left = '0';
  banner.style.width = '100%';
  banner.style.backgroundColor = '#1e293b';
  banner.style.color = '#f8fafc';
  banner.style.padding = '12px 20px';
  banner.style.fontSize = '14px';
  banner.style.fontFamily = '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
  banner.style.fontWeight = '500';
  banner.style.boxShadow = '0 4px 6px -1px rgba(0, 0, 0, 0.3)';
  banner.style.zIndex = '2147483647';
  banner.style.display = 'flex';
  banner.style.justifyContent = 'space-between';
  banner.style.alignItems = 'center';

  const textSpan = document.createElement('span');
  textSpan.innerText = '🛡️ HunterXJob: ' + msg;
  banner.appendChild(textSpan);

  document.body.prepend(banner);
}
"""

BANNER_REMOVE_JS = r"""
() => {
  const el = document.getElementById('hx-intervention-banner');
  if (el) el.remove();
}
"""


async def show_intervention_guidance(page: Any, message: str) -> None:
    """Display an unobtrusive banner in the browser informing the user of the required action."""
    try:
        await page.evaluate(BANNER_INJECT_JS, message)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to inject intervention banner: %s", exc)


async def remove_intervention_guidance(page: Any) -> None:
    """Remove the guidance banner once intervention is complete."""
    try:
        await page.evaluate(BANNER_REMOVE_JS)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed to remove intervention banner: %s", exc)


async def wait_for_intervention(
    page: Any,
    intervention_type: InterventionType,
    *,
    timeout_seconds: float = 120.0,
    poll_interval: float = 1.0,
    custom_condition: Callable[[Any], Coroutine[Any, Any, bool]] | None = None,
    guidance_message: str | None = None,
) -> InterventionResult:
    """Safely pause and await human intervention in the existing Playwright page.

    Monitors for completion:
    - For CAPTCHA: polls until interactive challenge modal disappears and token is resolved.
    - For MFA / Login: polls custom_condition or watches for navigation away from auth page.
    """
    msg = guidance_message or {
        InterventionType.CAPTCHA: "Please solve the security challenge on screen to continue.",
        InterventionType.MFA: "Please enter your verification code or approve the prompt.",
        InterventionType.LOGIN: "Please sign in to the employer portal to continue.",
        InterventionType.UNEXPECTED_CHALLENGE: "Please review and complete the unexpected prompt.",
        InterventionType.MANUAL_REVIEW: "Manual review required. Complete fields and press continue.",
    }.get(intervention_type, "Action required in this browser window.")

    await show_intervention_guidance(page, msg)
    interval = max(0.01, float(poll_interval))
    start_time = time.monotonic()
    saw_captcha_challenge = False

    try:
        while time.monotonic() - start_time < timeout_seconds:
            # 1. Custom check condition if provided
            if custom_condition:
                try:
                    if await custom_condition(page):
                        elapsed = round(time.monotonic() - start_time, 2)
                        await remove_intervention_guidance(page)
                        return InterventionResult(
                            status=InterventionStatus.RESOLVED,
                            intervention_type=intervention_type,
                            duration_seconds=elapsed,
                            message="Custom condition satisfied successfully.",
                            completed_at=datetime.now(UTC).isoformat(),
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Custom intervention condition check failed: %s", exc)

            # 2. CAPTCHA completion check (fail-closed: eval errors or unmounted/unknown widgets never auto-resolve)
            if intervention_type is InterventionType.CAPTCHA:
                is_visible, vis_ok = await is_captcha_challenge_visible_with_status(page)
                c_status, det_ok = await detect_captcha_with_status(page)
                if vis_ok and det_ok:
                    if is_visible or c_status.detected:
                        saw_captcha_challenge = True
                    token_resolved = c_status.detected and c_status.resolved and bool(c_status.response_token)
                    widget_cleared = saw_captcha_challenge and not c_status.detected
                    if not is_visible and (token_resolved or widget_cleared):
                        elapsed = round(time.monotonic() - start_time, 2)
                        await remove_intervention_guidance(page)
                        return InterventionResult(
                            status=InterventionStatus.RESOLVED,
                            intervention_type=intervention_type,
                            duration_seconds=elapsed,
                            message="CAPTCHA challenge resolved.",
                            completed_at=datetime.now(UTC).isoformat(),
                        )

            await asyncio.sleep(interval)

        # Timeout reached
        elapsed = round(time.monotonic() - start_time, 2)
        await remove_intervention_guidance(page)
        return InterventionResult(
            status=InterventionStatus.TIMEOUT,
            intervention_type=intervention_type,
            duration_seconds=elapsed,
            message=f"Intervention timed out after {timeout_seconds}s.",
            completed_at=datetime.now(UTC).isoformat(),
        )

    except asyncio.CancelledError:
        elapsed = round(time.monotonic() - start_time, 2)
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await remove_intervention_guidance(page)
        return InterventionResult(
            status=InterventionStatus.CANCELLED,
            intervention_type=intervention_type,
            duration_seconds=elapsed,
            message="Intervention was cancelled by user or scheduler.",
            completed_at=datetime.now(UTC).isoformat(),
        )
    except Exception as exc:  # noqa: BLE001
        elapsed = round(time.monotonic() - start_time, 2)
        await remove_intervention_guidance(page)
        return InterventionResult(
            status=InterventionStatus.FAILED,
            intervention_type=intervention_type,
            duration_seconds=elapsed,
            message=f"Error while awaiting intervention: {exc}",
            completed_at=datetime.now(UTC).isoformat(),
        )
