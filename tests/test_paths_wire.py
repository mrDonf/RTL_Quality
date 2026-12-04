"""--critical-paths, register naming, the interconnect / load classes and the calibration cache."""

import json
import math
import textwrap
from pathlib import Path

from rtlq.analyze import analyze_design
from rtlq.calibrate import (DesignCache, PathVec, Sample, _prune, build_cache, calibrate, load_cache,
                            save_cache)
from rtlq.cli import main
from rtlq.graph import CLASSES, LOAD, WIRE
from rtlq.report import critical_paths_csv, format_critical_paths
from rtlq.tech import Tech

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "examples" / "bench"


def _write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(textwrap.dedent(text))
    return p


def test_critical_paths_one_per_bit_sorted():
    rep = analyze_design([str(BENCH / "alu32.v")], Tech.load("nangate45"), n_paths=10)
    cp = rep.critical_paths
    assert len(cp) == 10
    assert [p["rank"] for p in cp] == list(range(1, 11))
    assert all(a["slack_ps"] <= b["slack_ps"] for a, b in zip(cp, cp[1:]))
    assert len({p["endpoint"] for p in cp}) == 10                 # one path per endpoint bit
    # the worst path carries the headline slack, on the scale of the final estimate
    assert abs(cp[0]["slack_ps"] - rep.estimate["wns_ps"]) < 0.5
    assert cp[0]["steps"] and cp[0]["startpoint"]
    # every endpoint bit has a slack, the reported ones included
    assert all(rep.endpoint_bits[p["endpoint"]][0] == p["slack_ps"] for p in cp)
    txt = format_critical_paths(cp, details=True)
    assert "startpoint -> endpoint" in txt and cp[0]["endpoint"] in txt
    assert critical_paths_csv(cp).count("\n") == 11
    assert "techmap.v" not in json.dumps(cp)                    # Yosys-internal lines are filtered


def test_critical_paths_cli(tmp_path, capsys):
    out = tmp_path / "paths.json"
    rc = main(["analyze", str(BENCH / "mac16.v"), "--critical-paths", "5", "--paths-out", str(out)])
    assert rc == 0
    assert "Top 5 critical paths" in capsys.readouterr().out
    assert len(json.loads(out.read_text())) == 5


def test_register_named_after_always_block_variable(tmp_path):
    f = _write(tmp_path, "regs.v", """
        module sub(input clk, input [7:0] d, output [7:0] q_o);
          reg [7:0] r_q;
          always @(posedge clk) r_q <= d + 8'd1;
          assign q_o = r_q;
        endmodule
        module top(input clk, input [7:0] d, output [7:0] y);
          wire [7:0] t;
          sub u_sub(.clk(clk), .d(d), .q_o(t));
          reg [7:0] y_q;
          always @(posedge clk) y_q <= t ^ d;
          assign y = y_q;
        endmodule
        """)
    rep = analyze_design([str(f)], Tech.load("nangate45"), top="top", n_paths=20)
    names = set(rep.endpoint_bits)
    assert "u_sub.r_q[0]" in names and "u_sub.q_o[0]" not in names
    assert any(n.startswith("y_q[") for n in names)


def test_wire_and_load_classes(tmp_path):
    t0 = Tech.load("nangate45")
    assert t0.wire_size_factor(1e5) == 0.0 and not t0.separate_load       # off by default
    t = Tech.load("nangate45", {"wire": {"unit_ps": 2.0, "size_exp": 0.5, "size_ref": 1e4},
                                "load": {"separate_class": True}})
    assert math.isclose(t.wire_size_factor(4e4), 4.0)                       # 2 * sqrt(4)
    assert math.isclose(t.wire_fanout_term(16), 4.0)
    base = analyze_design([str(BENCH / "alu32.v")], t0)
    wired = analyze_design([str(BENCH / "alu32.v")], t)
    assert wired.results["word"].min_period > base.results["word"].min_period
    # with the load in its own class and every factor 1.0 the timing is unchanged
    t2 = Tech.load("nangate45", {"load": {"separate_class": True}})
    sep = analyze_design([str(BENCH / "alu32.v")], t2)
    assert abs(sep.results["word"].min_period / base.results["word"].min_period - 1) < 0.005
    assert "_design_size" in sep.results["word"].stats
    assert CLASSES[WIRE] == "wire" and CLASSES[LOAD] == "load"


def test_calibration_cache_roundtrip_and_fit(tmp_path):
    t = Tech.load("nangate45", {"wire": {"unit_ps": 1.0}, "load": {"separate_class": True}})
    samples = [Sample(n, [str(BENCH / f"{n}.v")], n, p) for n, p in
               (("add32_reg", 520.0), ("mul8_reg", 700.0), ("alu32", 650.0), ("mac16", 1100.0))]
    caches = build_cache(samples, t, log=lambda *a: None)
    assert all(dc.paths.get("word") and dc.size > 0 for dc in caches)
    p = tmp_path / "cache.json"
    save_cache(caches, str(p), t)
    back, meta = load_cache(str(p))
    assert [dc.name for dc in back] == [dc.name for dc in caches]
    one = [1.0] * len(CLASSES)
    assert abs(back[0].predict("word", one) - caches[0].predict("word", one)) < 1e-6
    res = calibrate(back, reg=0.01, log=lambda *a: None, size_ref=t.wire_ref, build_exp=t.wire_exp,
                    exp_grid=(0.0, 0.5), loo=False)
    assert set(res["modes"]["word"]["class_scale"]) == set(CLASSES)
    assert res["modes"]["word"]["wire_size_exp"] in (0.0, 0.5)
    assert res["modes"]["word"]["fitted_in_sample"]["MAPE_pct"] <= res["modes"]["word"]["uncalibrated"]["MAPE_pct"]


def test_prune_drops_dominated_vectors():
    z = [0.0] * len(CLASSES)
    a = PathVec(10.0, [5.0] + z[1:])
    b = PathVec(8.0, [4.0] + z[1:])          # dominated by a
    c = PathVec(1.0, [0.0, 9.0] + z[2:])     # not dominated
    kept = _prune([a, b, c, PathVec(10.0, [5.0] + z[1:])])
    assert len(kept) == 2 and b not in kept
    dc = DesignCache("x", 10.0, {"word": kept})
    assert dc.predict("word", [1.0] * len(CLASSES)) == 15.0


def test_verilog_2005_keyword_names(tmp_path):
    # `int` is a port name in Verilog-2005 (OpenCores wb_dma) but a SystemVerilog keyword
    f = _write(tmp_path, "v2005.v", """
        module top(input clk, input [7:0] a, output reg int);
          always @(posedge clk) int <= ^a;
        endmodule
        """)
    rep = analyze_design([str(f)], Tech.load("nangate45"), top="top")
    assert rep.results["word"].min_period > 0
