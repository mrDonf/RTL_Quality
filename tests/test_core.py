"""Unit and integration tests for rtlq (run: pytest -q)."""

import math
import textwrap
from pathlib import Path

import pytest

from rtlq.analyze import analyze_design
from rtlq.builder import const_add_levels, csd_nonzeros
from rtlq.liberty import eval_function, truth_table
from rtlq.netlist import parse_src, pretty_net
from rtlq.sta import huffman
from rtlq.tech import Tech, csa_levels

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "examples" / "bench"


# ------------------------------------------------------------------ units
def test_huffman_balanced_tree():
    items = [(0.0, i) for i in range(32)]
    assert huffman(items, 1.0, 2)[0] == 5          # log2(32) levels of 2-input gates
    t, depth = huffman([(0.0, "a"), (10.0, "b"), (0.0, "c"), (0.0, "d")], 1.0, 2)
    assert t == 11.0 and depth["b"] == 1           # late input placed near the root


def test_csa_levels_dadda():
    assert [csa_levels(h) for h in (2, 3, 4, 6, 9, 13)] == [0, 1, 2, 3, 4, 5]


def test_csd():
    assert csd_nonzeros(7) == 2        # 8 - 1
    assert csd_nonzeros(0) == 0
    assert csd_nonzeros(13) == 3       # 16 - 4 + 1


def test_const_add_levels_wire_and_incrementer():
    # 63 - x on 6 bits == ~x : constant carry everywhere -> no logic
    lev = const_add_levels(63, 6, 1)
    assert all(v is None for v in lev[:6])
    # x + 1 : AND-prefix (incrementer) depth grows logarithmically
    lev = const_add_levels(1, 32, 0)
    assert lev[31] <= 7


def test_liberty_function_eval():
    assert eval_function("!(A1 & A2)", {"A1": 1, "A2": 1}) == 0
    assert truth_table("(S & B) | (A & !S)", ["A", "B", "S"]) == (0, 0, 0, 1, 1, 0, 1, 1)
    assert eval_function("A B", {"A": 1, "B": 1}) == 1     # juxtaposition = AND


def test_src_and_names():
    assert parse_src("a.v:12.5-14.20|b.sv:3.1-3.9") == [("a.v", 12, 14), ("b.sv", 3, 3)]
    assert pretty_net("$auto$alumacc.cc:595:replace_alu$40") == "~alu#40"


def test_tech_load():
    t = Tech.load("nangate45")
    assert t.g["xor2"] > t.g["nand2"] > 0
    assert Tech.load("sky130hd").g["nand2"] > t.g["nand2"]     # 130 nm slower than 45 nm


# ------------------------------------------------------------ integration
def _mp(name, **kw):
    rep = analyze_design([str(BENCH / f"{name}.v")], Tech.load("nangate45"), name, modes=("word",), **kw)
    return rep.results["word"].min_period, rep


def test_adder_delay_grows_with_width():
    d8, _ = _mp("add8_reg")
    d32, _ = _mp("add32_reg")
    d64, _ = _mp("add64_reg")
    assert d8 < d32 < d64
    assert d64 / d32 < 1.6           # parallel-prefix: logarithmic growth


def test_multiplier_slower_than_adder():
    m16, _ = _mp("mul16_reg")
    a32, _ = _mp("add32_reg")
    assert m16 > 1.5 * a32


def test_ripple_written_adder_is_slower_than_operator():
    r, _ = _mp("ripple_add32")
    a, _ = _mp("add32_reg")
    assert r > 1.5 * a


def test_found_loop_pattern_is_logarithmic():
    d, rep = _mp("lzc_norm32")
    assert d < 2000                   # was > 5000 ps before the absorption-law handling


def test_paths_reference_rtl_lines():
    _, rep = _mp("alu32")
    p = rep.results["word"].paths[0]
    assert any("alu32.v:" in s for st in p.steps for s in st.src)
    assert rep.results["word"].line_slack


def test_systemverilog_via_slang(tmp_path):
    sv = tmp_path / "pkg_top.sv"
    sv.write_text(textwrap.dedent("""
        package p;
          typedef struct packed { logic [7:0] a; logic [7:0] b; } pair_t;
          function automatic logic [8:0] add(input pair_t x); return x.a + x.b; endfunction
        endpackage
        module pkg_top import p::*; (input logic clk, input pair_t d, output logic [8:0] q);
          pair_t r;
          always_ff @(posedge clk) begin r <= d; q <= add(r); end
        endmodule
    """))
    rep = analyze_design([str(sv)], Tech.load("nangate45"), "pkg_top", modes=("word",))
    assert rep.results["word"].min_period > 0
    assert rep.estimate["critical_endpoint"].startswith("q")


def test_false_path_exception_changes_critical_path():
    from rtlq.sta import Exceptions
    base, _ = _mp("alu32")
    exc = Exceptions(false_paths=[{"from": "rb", "to": "*"}, {"from": "rop", "to": "*"}])
    after, _ = _mp("alu32", exceptions=exc)
    assert after <= base


def test_filelist_parser(tmp_path):
    from rtlq.cli import read_filelist
    (tmp_path / "a.sv").write_text("module a; endmodule\n")
    fl = tmp_path / "x.f"
    fl.write_text("+incdir+inc\n+define+W=8\n// comment\na.sv\n")
    files, incs, defs = read_filelist(str(fl))
    assert files[0].endswith("a.sv") and incs[0].endswith("inc") and defs == {"W": "8"}


def test_systemverilog_example_filelist():
    from rtlq.cli import read_filelist
    from rtlq.sta import Exceptions
    from rtlq.yosys import FrontendOptions

    files, incs, defs = read_filelist(str(ROOT / "examples" / "sv_mac" / "mac.f"))
    assert len(files) == 3 and defs == {"MAC_ACC_W": "40"}
    fe = FrontendOptions(top="mac_top", include_dirs=incs, defines=defs)
    rep = analyze_design(files, Tech.load("nangate45"), "mac_top", modes=("word",), fe_opts=fe,
                         exceptions=Exceptions(false_paths=[{"from": "mode_q", "to": "*"}]))
    p = rep.results["word"].paths[0]
    assert "acc" in p.endpoint_group and any("macc" in st.desc for st in p.steps)
