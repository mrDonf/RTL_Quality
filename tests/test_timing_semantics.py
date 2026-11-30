"""Timing-semantics regression tests: exceptions, multicycle, clocks, black boxes, front-end inputs."""

import shutil
import textwrap

import pytest

from rtlq.analyze import analyze_design
from rtlq.sta import Exceptions, match_name
from rtlq.tech import Tech
from rtlq.yosys import FrontendOptions

def _tech(**over):
    cfg = {"constraints": {"io_paths": False, **over.pop("constraints", {})}, **over}
    return Tech.load("nangate45", cfg)


def _write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(textwrap.dedent(text))
    return str(p)


def _run(files, tech=None, top=None, exc=None, modes=("word",), fe=None):
    return analyze_design(files if isinstance(files, list) else [files], tech or _tech(), top, modes=modes,
                          exceptions=exc, fe_opts=fe or FrontendOptions(top=top), calibration=False)


EXC_V = """
module exc(input clk, input [15:0] ia, ib, ic, output reg [31:0] q);
  reg [15:0] a, b, c;
  always @(posedge clk) begin
    a <= ia; b <= ib; c <= ic;
    q <= a*a + {b, b} + {16'd0, c};
  end
endmodule
"""


# ------------------------------------------------------------- signal patterns
def test_signal_patterns_brackets_are_bit_selects():
    assert match_name("q[3]", "q[3]") and not match_name("q[3]", "q3")
    assert match_name("q[7:0]", "q[5]") and match_name("q[0:7]", "q[0]") and not match_name("q[7:0]", "q[8]")
    assert match_name("u_*.acc[*]", "u_core.acc[15]")
    assert match_name("{a,b}", "b") and not match_name("{a,b}", "c")
    assert match_name("a|b*", "bus") and match_name(["x", "y"], "y")
    assert match_name("q?", "q1") and not match_name("q?", "q[1]")


# ------------------------------------------------------------------ exceptions
def test_false_paths_accumulate_in_any_order(tmp_path):
    f = _write(tmp_path, "exc.v", EXC_V)
    base = _run(f).results["word"]
    assert base.paths[0].startpoint_group == "a"
    r1 = _run(f, exc=Exceptions(false_paths=[{"from": "a", "to": "q"}, {"from": "b", "to": "q"}])).results["word"]
    r2 = _run(f, exc=Exceptions(false_paths=[{"from": "b", "to": "q"}, {"from": "a", "to": "q"}])).results["word"]
    assert r1.paths[0].startpoint_group == r2.paths[0].startpoint_group == "c"
    assert r1.min_period == r2.min_period < base.min_period


def test_multicycle_relaxes_min_period(tmp_path):
    f = _write(tmp_path, "exc.v", EXC_V)
    base = _run(f).results["word"]
    mc = _run(f, exc=Exceptions(multicycle=[{"from": "*", "to": "q", "cycles": 2}])).results["word"]
    assert mc.min_period == pytest.approx(base.min_period / 2, rel=1e-3)
    assert mc.paths[0].note == "multicycle 2"
    # a multicycle rule never re-enables a false-pathed startpoint
    both = _run(f, exc=Exceptions(false_paths=[{"from": "a", "to": "q"}],
                                  multicycle=[{"from": "*", "to": "q", "cycles": 2}])).results["word"]
    assert all(p.startpoint_group != "a" for p in both.paths)


def test_line_slack_respects_false_paths(tmp_path):
    f = _write(tmp_path, "exc.v", EXC_V)
    tech = _tech(constraints={"clock_period": 800})
    r = _run(f, tech, exc=Exceptions(false_paths=[{"from": "a", "to": "q"}])).results["word"]
    worst_line = min(v[0] for lines in r.line_slack.values() for v in lines.values())
    assert worst_line == pytest.approx(r.paths[0].slack, abs=0.05)


# ---------------------------------------------------------------------- clocks
def test_gated_and_inverted_clocks_stay_in_the_root_domain(tmp_path):
    f = _write(tmp_path, "icg.v", """
        module icg(input clk, input en, input [15:0] ia, ib, output reg [31:0] q, output reg [31:0] qn);
          reg [15:0] a, b;
          reg en_l;
          always @(*) if (!clk) en_l = en;     // latch-based clock gate
          wire gclk = clk & en_l;
          always @(posedge gclk) begin a <= ia; b <= ib; end
          always @(posedge gclk) q <= a * b;
          always @(posedge ~clk) qn <= a + b;  // inverted clock = falling edge of clk
        endmodule
    """)
    r = _run(f).results["word"]
    assert r.domains == ["clk"] and r.untimed_endpoints == 0 and not r.cdc_paths
    groups = {p.endpoint_group: p for p in r.paths}
    assert groups["q"].required > 1.5 * groups["qn"].required        # qn captured half a cycle later
    assert any("gated" in w for w in r.warnings)


def test_divided_clock_is_timed_against_its_source(tmp_path):
    f = _write(tmp_path, "div.v", """
        module div(input clk, input [7:0] ia, output reg [7:0] q);
          reg d; reg [7:0] a;
          always @(posedge clk) begin d <= ~d; a <= ia; end
          always @(posedge d) q <= a + 8'd1;
        endmodule
    """)
    r = _run(f).results["word"]
    assert r.domains == ["clk"] and r.untimed_endpoints == 0
    assert any(p.endpoint_group == "q" for p in r.paths)


def test_asynchronous_clocks_report_untimed_endpoints(tmp_path):
    f = _write(tmp_path, "async.v", """
        module async2(input clka, clkb, input [15:0] ia, output reg [15:0] q);
          reg [15:0] a;
          always @(posedge clka) a <= ia;
          always @(posedge clkb) q <= a + 16'd1;
        endmodule
    """)
    rep = _run(f)
    r = rep.results["word"]
    assert r.untimed_endpoints == 16 and "NOT timed" in r.warnings[0]
    assert rep.estimate["untimed_endpoints"] == 16


def test_multiclock_headline_uses_each_clock_period(tmp_path):
    f = _write(tmp_path, "twoclk.v", """
        module twoclk(input clk1, clk2, input [15:0] ia, ib, output reg [31:0] q1, output reg [7:0] q2);
          reg [15:0] a, b; reg [7:0] c;
          always @(posedge clk1) begin a <= ia; b <= ib; q1 <= a * b; end
          always @(posedge clk2) begin c <= ia[7:0]; q2 <= c + 8'd1; end
        endmodule
    """)
    tech = _tech(constraints={"clock_period": 1000, "clocks": {"clk1": 400}})
    rep = analyze_design([f], tech, None, modes=("word", "sog"), fe_opts=FrontendOptions())
    est, w = rep.estimate, rep.results["word"]
    ck = est["clocks"]
    assert ck["clk1"]["period_ps"] == 400 and ck["clk2"]["period_ps"] == 1000
    assert est["wns_ps"] == ck["clk1"]["wns_ps"] < 0 < ck["clk2"]["wns_ps"]
    assert est["n_violating"] > 0 and est["tns_ps"] <= est["wns_ps"]
    assert w.clocks["clk1"]["wns_ps"] == pytest.approx(w.paths[0].slack, abs=0.05)


def test_cli_per_clock_period_and_fail_on_violation(tmp_path):
    from rtlq.cli import main
    f = _write(tmp_path, "twoclk.v", """
        module twoclk(input clk1, clk2, input [15:0] ia, ib, output reg [31:0] q1, output reg [7:0] q2);
          reg [15:0] a, b; reg [7:0] c;
          always @(posedge clk1) begin a <= ia; b <= ib; q1 <= a * b; end
          always @(posedge clk2) begin c <= ia[7:0]; q2 <= c + 8'd1; end
        endmodule
    """)
    common = ["analyze", f, "--ignore-io", "--quiet", "--modes", "word", "--fail-on-violation", "--clock", "5000"]
    assert main(common) == 0
    assert main(common + ["--clock", "clk1=400"]) == 1


# ------------------------------------------------------------------ black boxes
BBOX_V = """
module sram_macro(input clk, input [31:0] din, output [31:0] dout);
endmodule
module bbox(input clk, input [31:0] ia, ib, output [31:0] dout);
  reg [31:0] a, b;
  always @(posedge clk) begin a <= ia; b <= ib; end
  wire [63:0] p = a * b;
  sram_macro u_mem(.clk(clk), .din(p[31:0]), .dout(dout));
endmodule
"""


def test_blackbox_inputs_are_timed(tmp_path):
    f = _write(tmp_path, "bbox.v", BBOX_V)
    r = _run(f, top="bbox").results["word"]
    p = r.paths[0]
    assert p.endpoint_kind == "blackbox" and p.endpoint_group == "u_mem.din" and p.startpoint_group in ("a", "b")
    assert r.min_period > 1000
    slow = _run(f, _tech(blackbox={"sram_*": {"setup": 300}}), top="bbox").results["word"]
    assert slow.min_period == pytest.approx(r.min_period + 300 - Tech.load("nangate45").setup, abs=0.5)


UNK = """
module unk(input clk, input [7:0] a, output [7:0] y);
  reg [7:0] r;
  always @(posedge clk) r <= a + 8'd3;
  some_ip #(.W(8)) u(.clk(clk), .din(r), .dout(y));
endmodule
"""


def test_unknown_module_verilog_frontend(tmp_path):
    f = _write(tmp_path, "unk.v", UNK)
    with pytest.raises(Exception, match="ignore-unknown-modules"):
        _run(f, top="unk")
    r = _run(f, Tech.load("nangate45"), top="unk",
             fe=FrontendOptions(top="unk", ignore_unknown_modules=True)).results["word"]
    kinds = {(p.startpoint_kind, p.endpoint_kind) for p in r.paths}
    assert ("reg", "blackbox") in kinds and ("blackbox", "output") in kinds
    assert any("inferred from connectivity" in w for w in r.warnings)


def test_unknown_module_systemverilog_frontend(tmp_path):
    f = _write(tmp_path, "unk.sv", UNK.replace("module unk(input clk", "module unk(input logic clk")
               + "\nmodule wrap(input logic clk, input logic [7:0] a, output logic [7:0] y);\n"
                 "  other_ip u2(.clk, .d(a), .q(y));\nendmodule\n")
    r = _run(f, top="unk", fe=FrontendOptions(top="unk", ignore_unknown_modules=True)).results["word"]
    assert any(p.endpoint_kind == "blackbox" for p in r.paths)
    assert any("black-box stub generated" in w and "dout[8]" in w for w in r.warnings)
    r2 = _run(f, Tech.load("nangate45"), top="wrap",
              fe=FrontendOptions(top="wrap", ignore_unknown_modules=True)).results["word"]
    assert any(p.endpoint_group == "u2.d" for p in r2.paths)          # implicit .clk resolved


# -------------------------------------------------------------------- file lists
def test_filelist_simulator_syntax(tmp_path, monkeypatch):
    from rtlq.cli import parse_filelist
    for d in ("rtl", "inc", "lib", "lists"):
        (tmp_path / d).mkdir()
    (tmp_path / "rtl" / "core.v").write_text("module core; endmodule\n")
    (tmp_path / "rtl" / "my file.v").write_text("module spaced; endmodule\n")
    (tmp_path / "lib" / "cells.v").write_text("module cells; endmodule\n")
    (tmp_path / "lists" / "nested.f").write_text("../rtl/core.v  # trailing comment\n")
    monkeypatch.setenv("PROJ", str(tmp_path))
    fl = tmp_path / "top.f"
    fl.write_text(textwrap.dedent("""\
        /* block
           comment */
        -f lists/nested.f
        -I inc
        -Iinc
        -D WIDTH=8
        -DDEPTH=4
        +define+URL=http://x+FLAG
        "rtl/my file.v"
        -v $(PROJ)/lib/cells.v
        -y ${PROJ}/lib +libext+.v+.sv
        -top core
        -timescale 1ns/1ps
        -sv
    """))
    r = parse_filelist(str(fl))
    names = [p.replace("\\", "/").split("/")[-1] for p in r.files]
    assert names == ["core.v", "my file.v", "cells.v"]
    assert [p.replace("\\", "/").split("/")[-1] for p in r.incdirs] == ["inc", "inc"]
    assert r.defines == {"WIDTH": "8", "DEPTH": "4", "URL": "http://x", "FLAG": ""}
    assert r.libdirs and r.libexts == [".v", ".sv"] and r.top == "core"
    assert any("-timescale" in w for w in r.warnings) and any("-sv" in w for w in r.warnings)


def test_verilog_frontend_include_dirs_and_library_dirs(tmp_path):
    (tmp_path / "inc").mkdir()
    (tmp_path / "lib").mkdir()
    (tmp_path / "inc" / "defs.vh").write_text("`define W 8\n")
    (tmp_path / "lib" / "libadd.v").write_text("module libadd(input [7:0] a, output [7:0] y); "
                                              "assign y = a + 8'd5; endmodule\n")
    f = _write(tmp_path, "core.v", """
        `include "defs.vh"
        module core(input clk, input [`W-1:0] a, output reg [`W-1:0] q);
          wire [`W-1:0] t;
          libadd u(.a(a), .y(t));
          always @(posedge clk) q <= t;
        endmodule
    """)
    for frontend in ("verilog", "slang"):
        fe = FrontendOptions(top="core", include_dirs=[str(tmp_path / "inc")], lib_dirs=[str(tmp_path / "lib")],
                             frontend=frontend)
        r = _run(f, Tech.load("nangate45"), top="core", fe=fe).results["word"]
        assert r.n_endpoints >= 8, frontend
