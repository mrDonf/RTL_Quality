"""Offline tests of the LLM layer: the Claude call is replaced by canned structured outputs,
so the whole pipeline (context -> verdicts -> re-analysis; rewrite -> re-estimate -> simulation
equivalence) is exercised without network access or an API key."""

import shutil
from pathlib import Path

import pytest

import rtlq.llm as llm
from rtlq.analyze import analyze_design
from rtlq.tech import Tech

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "examples" / "bench"


def test_context_contains_paths_and_numbered_source():
    rep = analyze_design([str(BENCH / "alu32.v")], Tech.load("nangate45"), "alu32", modes=("word",))
    ctx = llm.build_context(rep)
    assert "path_id 1" in ctx and "alu32.v" in ctx and "    7| " in ctx


def test_review_applies_llm_exceptions(monkeypatch):
    files = [str(BENCH / "alu32.v")]
    tech = Tech.load("nangate45")
    rep = analyze_design(files, tech, "alu32", modes=("word",))
    canned = {
        "summary": "ALU critical path goes through the subtractor and the result mux.",
        "paths": [{"path_id": 1, "verdict": "false_path", "multicycle_cycles": 0, "confidence": 0.95,
                   "from_signal": "rb", "to_signal": "zero", "reason": "test"}],
        "model_caveats": [{"path_id": 1, "issue": "zero flag", "direction": "overestimate", "magnitude_pct": 10}],
        "optimizations": [], "quality_issues": [],
    }
    monkeypatch.setattr(llm, "_call", lambda *a, **k: (canned, {"input_tokens": 0, "output_tokens": 0}))
    out = llm.review(rep, tech, files, "alu32")
    assert "after_exceptions" in out
    assert out["after_exceptions"]["min_period_ps"] <= rep.estimate["nominal_min_period_ps"]
    assert 0.7 <= out["adjusted"]["factor"] <= 1.3


@pytest.mark.skipif(shutil.which("iverilog") is None, reason="iverilog not installed")
def test_optimize_loop_with_equivalence(monkeypatch, tmp_path):
    src = (BENCH / "ripple_add32.v").read_text()
    fast = """module ripple_add32(input clk, input [31:0] a, b, output reg [32:0] s);
  reg [31:0] ra, rb;
  always @(posedge clk) begin ra <= a; rb <= b; s <= ra + rb; end
endmodule
"""
    canned = {"explanation": "use the + operator so synthesis builds a fast adder", "latency_change_cycles": 0,
              "files": [{"name": "ripple_add32.v", "content": fast}]}
    monkeypatch.setattr(llm, "_call", lambda *a, **k: (canned, {"input_tokens": 0, "output_tokens": 0}))
    orig = tmp_path / "ripple_add32.v"
    orig.write_text(src)
    s = llm.optimize([str(orig)], "ripple_add32", Tech.load("nangate45"), tmp_path / "opt", iterations=1,
                     log=lambda *_: None)
    h = s["history"][1]
    assert h["equivalence"]["status"] == "pass"
    assert s["best_ps"] < s["baseline_ps"] and s["best_iteration"] == 1


PROMPT_FILES = ("review_system.md", "review_user.md", "review_schema.json",
                "optimize_system.md", "optimize_user.md", "optimize_schema.json")


def test_prompts_are_packaged_and_asic_only():
    for name in PROMPT_FILES:
        assert llm.load_prompt(name).strip(), name
    for name in ("review_schema.json", "optimize_schema.json"):
        assert llm.load_schema(name)["type"] == "object"
    for name in ("review_system.md", "optimize_system.md"):
        assert "ASIC" in llm.load_prompt(name)
    assert "$target_ps" in llm.load_prompt("optimize_user.md")


def test_prompt_override_directory(monkeypatch, tmp_path):
    (tmp_path / "review_user.md").write_text("custom instruction")
    monkeypatch.setenv("RTLQ_PROMPTS_DIR", str(tmp_path))
    assert llm.load_prompt("review_user.md") == "custom instruction"
    assert "ASIC" in llm.load_prompt("review_system.md")       # missing files fall back to the packaged ones


def test_self_contained_review_prompt():
    rep = analyze_design([str(BENCH / "alu32.v")], Tech.load("nangate45"), "alu32", modes=("word",))
    txt = llm.build_review_prompt(rep)
    assert txt.startswith("# Instructions") and "path_id 1" in txt and '"model_caveats"' in txt
