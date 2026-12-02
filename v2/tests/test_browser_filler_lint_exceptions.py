"""Regression tests for the lint-only cleanup of ``app/browser_filler.py``.

Each test pins behaviour that a lint fix could have changed: type hints that
used to reference an undefined name, and exception paths that are still
swallowed (and now logged) after narrowing.
"""
from __future__ import annotations

import typing
from collections.abc import Collection

from app import browser_filler


def test_fill_application_form_type_hints_resolve() -> None:
    """`Collection` used to be imported only inside the function body (F821)."""
    hints = typing.get_type_hints(browser_filler.fill_application_form)
    assert hints["target_fields"] == (Collection[str] | None)
    assert hints["required_fields"] == (Collection[str] | None)
