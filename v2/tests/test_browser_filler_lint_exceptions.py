"""Regression tests for the lint-only cleanup of ``app/browser_filler.py``.

Each test pins behaviour that a lint fix could have changed: type hints that used
to reference an undefined name, exception paths that are still swallowed (now
with a DEBUG log instead of a bare ``pass``), and the rule that a Playwright
error message, whose call log echoes typed text, never reaches the logs.
"""
from __future__ import annotations

import asyncio
import logging
import typing
from collections.abc import Collection
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app import browser_filler
from app.browser_filler import FieldFillReport

TYPED_TEXT = "ANSWER-TEXT-VALUE"
LOGGER_NAME = "app.browser_filler"
EMPTY_HARNESS: dict[str, Any] = {}

# What the real driver reports: the call log echoes the typed text.
PLAYWRIGHT_ERRORS = [
    PlaywrightError(f'Locator.fill: Error\nCall log:\n  - fill("{TYPED_TEXT}")'),
    PlaywrightTimeoutError(f'Locator.count: Timeout\nCall log:\n  - selector "{TYPED_TEXT}"'),
]
OTHER_ERRORS = [RuntimeError("boom"), ValueError("bad value"), OSError("io")]


class _Loc:
    """Locator fake: ``count`` raises for selectors the test marks as failing."""

    def __init__(self, sel: str, owner: _Page) -> None:
        self.sel = sel
        self.owner = owner

    @property
    def first(self) -> _Loc:
        return self

    def nth(self, _i: int) -> _Loc:
        return self

    def locator(self, sel: str) -> _Loc:
        return _Loc(sel, self.owner)

    async def count(self) -> int:
        if self.owner.fails(self.sel):
            raise self.owner.exc
        return self.owner.counts.get(self.sel, 0)

    async def is_visible(self) -> bool:
        return True

    async def evaluate(self, _script: str, *_args: Any) -> str:
        return "input"


class _Page:
    def __init__(self, exc: Exception, fails: typing.Callable[[str], bool], counts: dict[str, int] | None = None) -> None:
        self.exc = exc
        self.fails = fails
        self.counts = counts or {}
        self.url = "http://127.0.0.1/form"

    def locator(self, sel: str) -> _Loc:
        return _Loc(sel, self)

    def get_by_label(self, text: str, exact: bool = False) -> _Loc:
        return _Loc(f"label:{text}", self)

    def get_by_placeholder(self, text: str, exact: bool = False) -> _Loc:
        return _Loc(f"placeholder:{text}", self)


def _debug(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger=LOGGER_NAME)


def test_fill_application_form_type_hints_resolve() -> None:
    """`Collection` used to be imported only inside the function body (F821)."""
    hints = typing.get_type_hints(browser_filler.fill_application_form)
    assert hints["target_fields"] == (Collection[str] | None)
    assert hints["required_fields"] == (Collection[str] | None)


@pytest.mark.parametrize("exc", PLAYWRIGHT_ERRORS, ids=lambda e: type(e).__name__)
def test_traceback_is_not_logged_for_playwright_errors(exc: Exception) -> None:
    assert browser_filler._traceback_is_safe(exc) is False


@pytest.mark.parametrize("exc", OTHER_ERRORS, ids=lambda e: type(e).__name__)
def test_traceback_is_logged_for_other_errors(exc: Exception) -> None:
    assert browser_filler._traceback_is_safe(exc) is True


@pytest.mark.parametrize("exc", PLAYWRIGHT_ERRORS + OTHER_ERRORS, ids=lambda e: type(e).__name__)
@pytest.mark.parametrize("key", ["first_name", "home_location", "phone_country"])
def test_find_input_probes_swallow_every_error_and_never_log_answers(
    exc: Exception, key: str, caplog: pytest.LogCaptureFixture
) -> None:
    _debug(caplog)
    # Every probe fails except the last, unguarded aria-label lookup, which finds nothing.
    page = _Page(exc, fails=lambda sel: not sel.startswith("[aria-label*="))
    harness = {"selectors": {key: ["#champion"], "global": {}}}

    found = asyncio.run(
        browser_filler._find_input_in_target(page, key, value_hint=TYPED_TEXT, harness=harness)
    )

    assert found == (None, "")
    assert f"Champion selector probe failed for key={key}" in caplog.text
    assert f"Exact id probe failed for key={key}" in caplog.text
    assert f"Label probe failed for key={key}" in caplog.text
    assert f"Placeholder probe failed for key={key}" in caplog.text
    # Probes whose selector is built from the answer log only the exception type for
    # Playwright errors (their call log echoes it); every other probe keeps its traceback.
    answer_probes = ("Button option probe", "Field-path container probe", "Choice group probe")
    for record in caplog.records:
        if record.getMessage().startswith(answer_probes):
            assert bool(record.exc_info) is not isinstance(exc, PlaywrightError)
            assert type(exc).__name__ in record.getMessage()
        else:
            assert record.exc_info


def test_find_input_still_returns_a_later_strategy_after_a_failed_probe() -> None:
    """A failed champion probe must fall through to the next strategy, not abort."""
    page = _Page(
        RuntimeError("boom"),
        fails=lambda sel: sel == "#champion",
        counts={'[id="first_name"]': 1},
    )
    harness = {"selectors": {"first_name": ["#champion"], "global": {}}}
    loc, sel = asyncio.run(browser_filler._find_input_in_target(page, "first_name", harness=harness))
    assert loc is not None
    assert sel == '[id="first_name"]'


def test_find_file_input_falls_through_failed_probes(caplog: pytest.LogCaptureFixture) -> None:
    _debug(caplog)
    keyword = 'input[type="file"][id*="resume" i], '
    page = _Page(
        RuntimeError("boom"),
        fails=lambda sel: sel == "#champion" or '[id="resume"]' in sel,
        counts={},
    )

    class _KeywordPage(_Page):
        def locator(self, sel: str) -> _Loc:
            if sel.startswith(keyword):
                self.counts[sel] = 1
            return super().locator(sel)

    kw_page = _KeywordPage(page.exc, page.fails)
    harness = {"selectors": {"resume": ["#champion"], "global": {}}}
    loc, sel = asyncio.run(browser_filler._find_file_input_in_target(kw_page, "resume", harness=harness))
    assert loc is not None
    assert sel == 'input[type="file"][keyword="resume"]'
    assert "Champion file selector probe failed for key=resume" in caplog.text
    assert "File input id/name probe failed for key=resume" in caplog.text


class _EvalLocator:
    """Text-input locator fake for ``_fill_input_by_heuristics``."""

    def __init__(self, *, fill_exc: Exception | None = None, type_exc: Exception | None = None,
                 combobox: bool = False, evaluate_exc: Exception | None = None) -> None:
        self.fill_exc = fill_exc
        self.type_exc = type_exc
        self.combobox = combobox
        self.evaluate_exc = evaluate_exc
        self.filled: list[str] = []

    @property
    def first(self) -> _EvalLocator:
        return self

    async def evaluate(self, script: str, *_args: Any) -> Any:
        if "tagName" in script:
            return "input"
        if "getAttribute('type')" in script and "minlength" not in script:
            return "text"
        if "minlength" in script:
            return {"minLen": 0, "maxLen": None}
        if "combobox" in script and "className" in script:
            return self.combobox
        if self.evaluate_exc is not None:
            raise self.evaluate_exc
        return "typed value"

    async def scroll_into_view_if_needed(self) -> None:
        return None

    async def click(self) -> None:
        return None

    async def press_sequentially(self, text: str, delay: int = 0) -> None:
        if self.type_exc is not None:
            raise self.type_exc

    async def fill(self, text: str) -> None:
        if self.fill_exc is not None:
            raise self.fill_exc
        self.filled.append(text)

    async def dispatch_event(self, name: str, **_kw: Any) -> None:
        return None

    async def get_attribute(self, name: str) -> str | None:
        return None


class _Keyboard:
    async def press(self, key: str) -> None:
        return None


class _FieldPage:
    keyboard = _Keyboard()

    def locator(self, sel: str) -> _Loc:
        return _Loc(sel, _Page(RuntimeError("x"), fails=lambda _s: False))


@pytest.fixture
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _instant(_delay: float) -> None:
        return None

    monkeypatch.setattr(browser_filler.asyncio, "sleep", _instant)


def _fill_field(monkeypatch: pytest.MonkeyPatch, locator: _EvalLocator) -> FieldFillReport:
    async def _find(*_a: Any, **_k: Any) -> tuple[Any, str]:
        return locator, "id:work_email"

    monkeypatch.setattr(browser_filler, "_find_input_for_key", _find)
    return asyncio.run(
        browser_filler._fill_input_by_heuristics(_FieldPage(), "work_email", TYPED_TEXT, harness=EMPTY_HARNESS)
    )


def test_field_fill_boundary_still_returns_report_and_logs_only_type(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _debug(caplog)
    exc = PlaywrightError(f'Locator.fill: Timeout\nCall log:\n  - fill("{TYPED_TEXT}")')
    report = _fill_field(monkeypatch, _EvalLocator(fill_exc=exc))
    assert report.matched is False
    assert report.read_back_value is None
    assert report.error == str(exc)  # unchanged: the report still carries the message
    assert "Field fill failed for key=work_email: Error" in caplog.text
    assert TYPED_TEXT not in caplog.text


def test_field_fill_boundary_logs_traceback_for_non_playwright_errors(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _debug(caplog)
    report = _fill_field(monkeypatch, _EvalLocator(fill_exc=RuntimeError("driver bug")))
    assert report.matched is False
    assert report.error == "driver bug"
    assert "Traceback" in caplog.text


def test_combobox_typing_failure_falls_back_to_fill_without_logging_the_answer(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, no_sleep: None
) -> None:
    _debug(caplog)
    exc = PlaywrightError(f'Locator.press_sequentially: Error\nCall log:\n  - type("{TYPED_TEXT}")')
    locator = _EvalLocator(type_exc=exc, combobox=True)
    report = _fill_field(monkeypatch, locator)
    assert locator.filled == [TYPED_TEXT]  # fallback still ran, exactly once
    assert report.error is None
    assert "Typing into combobox failed for key=work_email: Error; falling back to fill" in caplog.text
    assert TYPED_TEXT not in caplog.text


def test_read_back_swallows_errors_and_returns_empty_string(caplog: pytest.LogCaptureFixture) -> None:
    _debug(caplog)
    locator = _EvalLocator(evaluate_exc=RuntimeError("detached"))
    value = asyncio.run(browser_filler._read_back_value(locator, "input", "text"))
    assert value == ""
    assert "Failed reading back value" in caplog.text


def test_champion_harness_lookup_failure_returns_empty_dict(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _debug(caplog)

    def _boom() -> None:
        raise RuntimeError("db down")

    import app.db

    monkeypatch.setattr(app.db, "SessionLocal", _boom)
    assert browser_filler.get_current_champion_harness("hunterxjob") == {}
    assert "Failed fetching active champion harness in real time" in caplog.text


class _FlowPage:
    """Page fake for ``fill_application_form`` that fails the steps a test selects."""

    url = "http://127.0.0.1/form"

    def __init__(self, fail: set[str]) -> None:
        self.fail = fail

    def _maybe(self, name: str) -> None:
        if name in self.fail:
            raise RuntimeError(f"{name} failed")

    async def goto(self, *_a: Any, **_k: Any) -> None:
        self._maybe("goto")

    async def wait_for_load_state(self, *_a: Any, **_k: Any) -> None:
        self._maybe("wait_for_load_state")

    async def wait_for_timeout(self, *_a: Any, **_k: Any) -> None:
        self._maybe("wait_for_timeout")

    async def screenshot(self, *_a: Any, **_k: Any) -> None:
        self._maybe("screenshot")

    def locator(self, sel: str) -> _Loc:
        return _Loc(sel, _Page(RuntimeError("x"), fails=lambda _s: False))

    def on(self, *_a: Any, **_k: Any) -> None:
        return None


class _Tracing:
    def __init__(self, fail: set[str]) -> None:
        self.fail = fail

    async def start(self, **_k: Any) -> None:
        return None

    async def stop(self, **_k: Any) -> None:
        if "tracing" in self.fail:
            raise RuntimeError("tracing failed")


class _Context:
    def __init__(self, fail: set[str]) -> None:
        self.fail = fail
        self.page = _FlowPage(fail)
        self.tracing = _Tracing(fail)

    async def add_init_script(self, *_a: Any, **_k: Any) -> None:
        return None

    async def route(self, *_a: Any, **_k: Any) -> None:
        return None

    async def new_page(self) -> _FlowPage:
        return self.page

    async def close(self) -> None:
        if "context" in self.fail:
            raise RuntimeError("context failed")


class _Browser:
    def __init__(self, fail: set[str]) -> None:
        self.fail = fail

    def is_connected(self) -> bool:
        return True

    async def new_context(self, **_k: Any) -> _Context:
        return _Context(self.fail)


def _run_flow(
    monkeypatch: pytest.MonkeyPatch, fail: set[str], tmp_path: Path, **kwargs: Any
) -> browser_filler.FormFillResult:
    monkeypatch.setattr(browser_filler, "get_current_champion_harness", lambda *_a, **_k: {})

    async def _unmatched(page: Any, key: str, value: Any, **_k: Any) -> FieldFillReport:
        return FieldFillReport(key=key, control_type="unknown", selector_used="", attempted_value=value,
                               read_back_value=None, matched=False, error="not found")

    monkeypatch.setattr(browser_filler, "_fill_single_field", _unmatched)
    return asyncio.run(
        browser_filler.fill_application_form(
            url="http://127.0.0.1/form",
            browser=_Browser(fail),
            **kwargs,
        )
    )


def test_cleanup_and_navigation_failures_are_swallowed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    _debug(caplog)
    result = _run_flow(
        monkeypatch,
        {"goto", "tracing", "context", "wait_for_timeout"},
        tmp_path,
        answers={"first_name": "x"},
        headless=False,
        headed_pause_ms=1,
        trace_path=tmp_path / "trace.zip",
    )
    assert result.error is None  # none of these failures aborts the run
    assert result.unmatched_fields == ["first_name"]
    assert "Navigation warning for http://127.0.0.1/form: goto failed" in caplog.text
    assert "Headed pause failed" in caplog.text
    assert "Trace stop or hash failed" in caplog.text
    assert "Browser context close failed" in caplog.text


def test_networkidle_timeout_is_swallowed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    _debug(caplog)
    result = _run_flow(monkeypatch, {"wait_for_load_state"}, tmp_path, answers={"first_name": "x"})
    assert result.error is None
    assert "networkidle wait did not settle" in caplog.text


def test_run_failure_after_navigation_still_returns_failed_result(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    caplog.set_level(logging.WARNING, logger=LOGGER_NAME)
    result = _run_flow(
        monkeypatch,
        {"screenshot"},
        tmp_path,
        answers={"first_name": "x"},
        screenshot_path=tmp_path / "shot.png",
    )
    assert result.success is False
    assert result.error == "screenshot failed"
    assert "Form fill aborted: RuntimeError" in caplog.text


def test_unasked_extra_answers_are_not_reported_but_required_ones_are(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Pins the collapsed ``if`` statements in the fill loop (SIM102)."""
    result = _run_flow(
        monkeypatch,
        set(),
        tmp_path,
        answers={"needed": "a", "extra": "b"},
        required_fields=["needed", "never_answered"],
    )
    assert set(result.field_reports) == {"needed"}
    assert result.unmatched_fields == ["needed", "never_answered"]
    assert result.success is False

    everything = _run_flow(monkeypatch, set(), tmp_path, answers={"needed": "a", "extra": "b"})
    assert set(everything.field_reports) == {"needed", "extra"}
    assert everything.unmatched_fields == ["needed", "extra"]
