"""Lock offline answer-matching coverage across sanitized ATS fixtures."""
from __future__ import annotations

import json
from pathlib import Path

from app.fixture_answer_coverage import main, report

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "reports" / "fixture_answer_coverage.json"


def test_fixture_answer_coverage_totals_match_snapshot():
    """Example profile + policy answers give stable fill/review/skip across fixtures."""
    totals = report()["totals"]
    assert totals == {
        "forms": 6, "controls": 132, "fill": 67, "review": 29, "skip": 36, "planned_pct": 50.8,
    }
    assert SNAPSHOT.is_file(), "commit reports/fixture_answer_coverage.json after regenerating"
    assert json.loads(SNAPSHOT.read_text(encoding="utf-8"))["totals"] == totals


def test_fixture_answer_coverage_main_writes_json(tmp_path, capsys):
    """The CLI entry prints and writes the same report the module returns."""
    out = tmp_path / "coverage.json"
    assert main(out) == 0
    expected = report()
    assert json.loads(out.read_text(encoding="utf-8")) == expected
    assert json.loads(capsys.readouterr().out) == expected


def test_fixture_report_writers_refuse_symlinks(tmp_path):
    import pytest

    from app.fixture_answer_gaps import main as gaps_main

    target = tmp_path / "outside.json"
    target.write_text("keep", encoding="utf-8")
    link = tmp_path / "link.json"
    link.symlink_to(target)

    with pytest.raises(ValueError, match="symlink"):
        main(link)
    with pytest.raises(ValueError, match="symlink"):
        gaps_main(link)
    assert target.read_text(encoding="utf-8") == "keep"
