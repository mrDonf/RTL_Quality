"""Rule-based RTL change suggestions (rtlq.advise): each benchmark with a known slow structure gets
the matching suggestion, designs already in their fast form get none."""

from pathlib import Path

import pytest

from rtlq.advise import path_hints, suggest
from rtlq.analyze import analyze_design
from rtlq.report import format_html, format_text
from rtlq.tech import Tech

BENCH = Path(__file__).resolve().parents[1] / "examples" / "bench"


def _rep(name):
    return analyze_design([str(BENCH / f"{name}.v")], Tech.load("nangate45"), name, modes=("word",))


@pytest.mark.parametrize("design, kind", [
    ("ripple_add32", "serial_chain"),       # hand-written carry chain in a for loop
    ("prio_enc32", "serial_mux"),           # priority encoder written as a loop
    ("ifelse_chain", "priority_chain"),     # 16-way if / else-if
    ("mul16_reg", "multiplier"),
    ("mac16", "mac"),
    ("div16", "divider"),
    ("sat_add16", "arith_series"),          # add, then compare / saturate
    ("barrel_rot32", "shift_amount"),       # shift amount computed in the same cycle
])
def test_known_structures_are_recognised(design, kind):
    rep = _rep(design)
    kinds = [h["kind"] for h in rep.suggestions]
    assert kind in kinds, kinds
    h = next(h for h in rep.suggestions if h["kind"] == kind)
    assert h["lines"] and h["lines"][0].startswith(design + ".v:")
    assert h["sketch"] and h["technique"] and h["path_rank"] == 1


@pytest.mark.parametrize("design", ["add32_reg", "alu32", "fsm_seqdet"])
def test_fast_designs_get_no_suggestion(design):
    assert _rep(design).suggestions == []


def test_suggestions_in_reports_and_json():
    rep = _rep("ripple_add32")
    assert "Suggested RTL changes" in format_text(rep, 1)
    assert "Suggested RTL changes" in format_html(rep)
    assert rep.to_dict()["suggestions"][0]["kind"] == "serial_chain"
    assert suggest(rep) == rep.suggestions


def test_path_hints_accepts_plain_dicts():
    rep = _rep("mul16_reg")
    from dataclasses import asdict

    assert [h["kind"] for h in path_hints(asdict(rep.results["word"].paths[0]))] == ["multiplier"]
