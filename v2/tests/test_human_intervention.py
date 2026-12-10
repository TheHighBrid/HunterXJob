"""Unit tests for native human intervention and supervised browser bridge."""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from app.human_intervention import (
    InterventionStatus,
    InterventionType,
    remove_intervention_guidance,
    show_intervention_guidance,
    wait_for_intervention,
)


def test_wait_for_intervention_custom_condition_resolved():
    async def _run():
        page = MagicMock()
        page.evaluate = AsyncMock(return_value=None)

        counter = {"checks": 0}

        async def custom_check(p):
            counter["checks"] += 1
            return counter["checks"] >= 2

        result = await wait_for_intervention(
            page,
            InterventionType.MFA,
            timeout_seconds=5.0,
            poll_interval=0.05,
            custom_condition=custom_check,
        )

        assert result.status is InterventionStatus.RESOLVED
        assert result.intervention_type is InterventionType.MFA
        assert counter["checks"] >= 2
        assert result.duration_seconds < 2.0

    asyncio.run(_run())


def test_wait_for_intervention_timeout():
    async def _run():
        page = MagicMock()
        page.evaluate = AsyncMock(return_value=None)

        async def never_succeeds(p):
            return False

        result = await wait_for_intervention(
            page,
            InterventionType.LOGIN,
            timeout_seconds=0.15,
            poll_interval=0.05,
            custom_condition=never_succeeds,
        )

        assert result.status is InterventionStatus.TIMEOUT
        assert result.intervention_type is InterventionType.LOGIN
        assert "timed out" in result.message

    asyncio.run(_run())


def test_banner_injection_and_removal_safe():
    async def _run():
        page = MagicMock()
        page.evaluate = AsyncMock(return_value=None)

        await show_intervention_guidance(page, "Test prompt")
        assert page.evaluate.await_count == 1

        await remove_intervention_guidance(page)
        assert page.evaluate.await_count == 2

    asyncio.run(_run())


def test_wait_for_intervention_captcha_fails_closed_on_eval_error_and_unknown_widget():
    async def _run():
        # 1. page.evaluate raising an exception during CAPTCHA poll must NOT resolve
        err_page = MagicMock()
        err_page.evaluate = AsyncMock(side_effect=RuntimeError("frame detached"))
        res_err = await wait_for_intervention(
            err_page,
            InterventionType.CAPTCHA,
            timeout_seconds=0.06,
            poll_interval=0.01,
        )
        assert res_err.status is InterventionStatus.TIMEOUT

        # 2. Unrecognized challenge (detected=False without ever seeing a challenge) must NOT resolve at t=0
        unknown_page = MagicMock()
        unknown_page.evaluate = AsyncMock(side_effect=[None, False, {"detected": False}, False, {"detected": False}, None])
        res_unknown = await wait_for_intervention(
            unknown_page,
            InterventionType.CAPTCHA,
            timeout_seconds=0.05,
            poll_interval=0.02,
        )
        assert res_unknown.status is InterventionStatus.TIMEOUT

        # 3. Challenge seen, then disappears cleanly -> RESOLVED
        solved_page = MagicMock()
        solved_page.evaluate = AsyncMock(
            side_effect=[
                None,  # banner inject
                True,  # visible challenge
                {"detected": True, "captcha_type": "recaptcha", "sitekey": "k", "resolved": False},
                False,  # popup closed
                {"detected": False},  # challenge cleared
                None,  # banner remove
            ]
        )
        res_solved = await wait_for_intervention(
            solved_page,
            InterventionType.CAPTCHA,
            timeout_seconds=1.0,
            poll_interval=0.01,
        )
        assert res_solved.status is InterventionStatus.RESOLVED

    asyncio.run(_run())
