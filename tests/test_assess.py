"""`rtlq assess`: bundle, tool facts, agent CLIs (replaced by fakes), answer checks, CLI."""
import json
import sys
from pathlib import Path

import pytest

from rtlq import assess as A
from rtlq.analyze import analyze_design
from rtlq.cli import main
from rtlq.tech import Tech
from rtlq.yosys import FrontendOptions

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT / "examples" / "sv_mac"
FILES = [str(MAC / f) for f in ("mac_pkg.sv", "mac_unit.sv", "mac_top.sv")]


@pytest.fixture(scope="module")
def rep():
    tech = Tech.load("asap7", {"constraints": {"clock_period": 600}})
    opts = FrontendOptions(top="mac_top", include_dirs=[str(MAC)], defines={"MAC_ACC_W": "40"})
    return analyze_design(FILES, tech, "mac_top", top_k=8, fe_opts=opts, n_paths=50)


def answer(**over):
    a = {
        "summary": "Two MAC lanes; the multiplier and the saturating add share one cycle.",
        "rating": "needs_improvement", "rating_reason": "fails; multiplier in series with the adder",
        "strengths": ["inputs are registered"], "bottleneck_analysis": "mul -> add -> saturate in one cycle",
        "improvements": [
            {"priority": 1, "path_id": 1, "location": "mac_unit.sv:19", "problem": "multiplier feeds the adder",
             "technique": "pipeline the multiplier", "change": "register the product", "expected_improvement_pct": 45,
             "changes_latency": True, "risk": "latency +1", "rtl_sketch": "prod_q <= s_q.a * s_q.b;"},
            {"priority": 2, "path_id": 1, "location": "nowhere.sv:3", "problem": "x", "technique": "y",
             "change": "z", "expected_improvement_pct": 5, "changes_latency": False, "risk": "", "rtl_sketch": ""},
            {"priority": 3, "path_id": 1, "location": "mac_pkg.sv:9999", "problem": "x", "technique": "y",
             "change": "z", "expected_improvement_pct": 5, "changes_latency": False, "risk": "", "rtl_sketch": ""},
            {"priority": 4, "path_id": 1, "location": "mac_pkg.sv:19-22", "problem": "saturation after the add",
             "technique": "parallel overflow", "change": "precompute", "expected_improvement_pct": 75,
             "changes_latency": False, "risk": "equivalence", "rtl_sketch": ""},
        ],
        "paths": [{"path_id": 1, "verdict": "false_path", "multicycle_cycles": 0, "confidence": 0.9,
                   "from_signal": "u_lane0.*", "to_signal": "u_lane0.acc", "reason": "claimed"}],
        "model_caveats": [],
        "quality_issues": [{"severity": "warning", "location": "mac_top.sv:26", "issue": "no reset"},
                           {"severity": "info", "location": "mac_top.sv:999", "issue": "bad line"}],
        "next_steps": ["pipeline the multiplier"],
    }
    a.update(over)
    return a


def test_facts(rep):
    f = A.timing_facts(rep)
    t = f["timing"]
    assert t["status"] == "fails" and t["clock_period_ps"] == 600
    assert t["required_reduction_pct"] == pytest.approx(100 * (1 - 600 / t["min_period_ps"]), abs=0.1)
    assert f["worst_path"]["dominant_operators"][0]["rtl"] == "mac_unit.sv:19"
    assert f["spread"]["near_critical_registers"] == 2 and f["spread"]["shape"] == "outlier"
    assert f["design"]["defines"] == {"MAC_ACC_W": "40"}


@pytest.mark.parametrize("T,status", [(400, "meets"), (580, "meets_within_error"), (650, "fails_within_error"),
                                      (900, "fails")])
def test_status_bands(rep, T, status):
    old = dict(rep.estimate)
    try:
        rep.estimate.update(nominal_min_period_ps=T, expected_error_pct=12.0)
        assert A.timing_facts(rep)["timing"]["status"] == status
    finally:
        rep.estimate.clear()
        rep.estimate.update(old)


def test_bundle(rep, tmp_path):
    res = A.assess(rep, tmp_path, agent="prompt", language="vi")
    for f in ("TASK.md", "PROMPT.md", "facts.json", "report.txt", "paths.md", "critical_paths.txt",
              "suggestions.json", "answer_schema.json", "rtl/mac_unit.sv", "rtl/defs.svh"):
        assert (tmp_path / f).is_file(), f
    task = (tmp_path / "TASK.md").read_text(encoding="utf-8")
    assert "How to read the rtlq report" in task and "Vietnamese" in task and "@" not in task.split("# Task")[1][:2000]
    orig = (MAC / "mac_unit.sv").read_text(encoding="utf-8").splitlines()
    copy = (tmp_path / "rtl" / "mac_unit.sv").read_text(encoding="utf-8").splitlines()
    assert len(orig) == len(copy) and not any("//" in x for x in copy)     # comments gone, lines kept
    assert "path_id 1" in (tmp_path / "paths.md").read_text(encoding="utf-8")
    prompt = (tmp_path / "PROMPT.md").read_text(encoding="utf-8")
    assert "## File: rtl/mac_unit.sv" in prompt and "   19| " in prompt
    assert res["prompt"] and "error" not in res


def test_checks(rep, tmp_path):
    res = A.assess(rep, tmp_path, answer=json.dumps(answer(rating="good")))
    imps = res["improvements"]
    st = {x["location"]: x for x in imps}
    assert st["mac_unit.sv:19"]["status"] == "ok"
    assert "not a file of the design" in st["nowhere.sv:3"]["discarded_because"]
    assert "outside the file" in st["mac_pkg.sv:9999"]["discarded_because"]
    assert "optimistic" in st["mac_pkg.sv:19-22"]["note"]
    assert [q["status"] for q in res["quality_issues"]] == ["ok", "discarded"]
    assert any("contradicts" in n for n in res["consistency_notes"])          # 'good' while failing
    prop = res["exception_proposals"][0]
    assert prop["status"] == "rejected" and "wildcard" in prop["rejected_because"]
    md = (tmp_path / "assessment.md").read_text(encoding="utf-8")
    assert "Rating: good" in md and "mac_unit.sv:19" in md and "Discarded by rtlq" in md
    assert rep.estimate["nominal_min_period_ps"] == res["facts"]["timing"]["min_period_ps"]   # numbers untouched


def test_bad_answer(rep, tmp_path):
    res = A.assess(rep, tmp_path, answer='{"rating": "excellent"}')
    assert "rating" in res["error"]
    res = A.assess(rep, tmp_path, answer="no json here")
    assert "not valid JSON" in res["error"]


FAKE_CLAUDE = r'''
import json, sys
argv = sys.argv[1:]
assert "-p" in argv and argv[argv.index("--tools") + 1] == "Read,Grep,Glob", argv
assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
json.loads(argv[argv.index("--json-schema") + 1])
prompt = sys.stdin.read()
assert "TASK.md" in prompt
import os; assert os.path.isfile("TASK.md") and os.path.isdir("rtl")
print(json.dumps({"type": "result", "is_error": False, "total_cost_usd": 0.01, "num_turns": 3,
                  "structured_output": json.load(open(os.environ["FAKE_ANSWER"]))}))
'''

FAKE_CODEX = r'''
import json, os, sys
argv = sys.argv[1:]
assert argv[0] == "exec" and argv[argv.index("--sandbox") + 1] == "read-only", argv
assert os.path.isfile(argv[argv.index("--output-schema") + 1])
sys.stdin.read()
open(argv[argv.index("-o") + 1], "w").write(open(os.environ["FAKE_ANSWER"]).read())
print("tokens used\n1,234", file=sys.stderr)
'''


@pytest.mark.parametrize("agent,script,env", [("claude", FAKE_CLAUDE, "RTLQ_CLAUDE_CMD"),
                                              ("codex", FAKE_CODEX, "RTLQ_CODEX_CMD")])
def test_agent_cli(rep, tmp_path, monkeypatch, agent, script, env):
    fake = tmp_path / f"fake_{agent}.py"
    fake.write_text(script)
    ans = tmp_path / "answer.json"
    ans.write_text(json.dumps(answer()))
    monkeypatch.setenv(env, str(fake))
    monkeypatch.setenv("FAKE_ANSWER", str(ans))
    res = A.assess(rep, tmp_path / "b", agent=agent, timeout=120)
    assert "error" not in res, res.get("error")
    assert res["rating"] == "needs_improvement" and res["usage"]["agent"] == agent
    assert (tmp_path / "b" / "assessment.md").is_file()


def test_agent_failure(rep, tmp_path, monkeypatch):
    fake = tmp_path / "fail.py"
    fake.write_text("import sys; sys.stdin.read(); print('boom', file=sys.stderr); sys.exit(3)")
    monkeypatch.setenv("RTLQ_CODEX_CMD", str(fake))
    res = A.assess(rep, tmp_path / "b", agent="codex", timeout=60)
    assert "code 3" in res["error"] and "boom" in res["error"]


def test_cli(tmp_path, capsys):
    ans = tmp_path / "a.json"
    ans.write_text(json.dumps(answer()))
    args = ["assess", "-f", str(MAC / "mac.f"), "--top", "mac_top", "--tech", "asap7", "--clock", "600", "--quiet",
            "-o", str(tmp_path / "b")]
    assert main(args + ["--agent", "prompt"]) == 0
    assert (tmp_path / "b" / "PROMPT.md").is_file()
    assert main(args + ["--answer", str(ans), "--json", str(tmp_path / "r.json")]) == 0
    out = capsys.readouterr().out
    assert "NEEDS IMPROVEMENT" in out and "mac_unit.sv:19" in out
    assert json.loads((tmp_path / "r.json").read_text())["assessment"]["rating"] == "needs_improvement"
    assert main(args + ["--answer", str(ans), "--fail-below", "acceptable"]) == 1
    assert main(args + ["--answer", str(ans), "--fail-below", "needs_improvement"]) == 0
