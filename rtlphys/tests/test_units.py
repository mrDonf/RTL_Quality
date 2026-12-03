"""Tool-free unit tests (run anywhere: python -m pytest rtlphys/tests)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from rtlphys import analysis, physical  # noqa: E402
from rtlphys.config import load_platform  # noqa: E402
from rtlphys.flow import parse_time, write_sdc  # noqa: E402
from rtlphys.frontend import _first_src, parse_filelist, techmap_verilog  # noqa: E402
from rtlphys.rtlmap import GenericGraph  # noqa: E402


def test_parse_time():
    assert parse_time("300", "ps") == 300
    assert parse_time("300ps", "ps") == 300
    assert parse_time("0.3ns", "ps") == 300
    assert abs(parse_time("2GHz", "ps") - 500) < 1e-9
    assert abs(parse_time("500MHz", "ns") - 2.0) < 1e-9


def test_first_src_skips_templates():
    s = "/usr/share/yosys/techmap.v:270.3-270.9|/x/pseudo_cells.v:5.1-5.3|/w/a.v:12.3-12.40"
    assert _first_src(s) == "/w/a.v:12"
    assert _first_src("") == ""


def test_techmap_mux_without_mux_cell():
    plat = load_platform("asap7")
    v = techmap_verilog(plat)
    assert "$_MUX_" in v and "AO22x1_ASAP7_75t_R" in v and "INVx2_ASAP7_75t_R" in v
    assert v.count("module ") == v.count("endmodule")


def test_filelist(tmp_path):
    (tmp_path / "inc").mkdir()
    (tmp_path / "a.v").write_text("module a; endmodule")
    (tmp_path / "sub.f").write_text("b.sv\n")
    (tmp_path / "b.sv").write_text("module b; endmodule")
    f = tmp_path / "top.f"
    f.write_text("// comment\n+incdir+inc\n+define+W=8\na.v\n-f sub.f\n-timescale=1ns/1ps\n")
    r = parse_filelist(str(f))
    assert [Path(x).name for x in r.files] == ["a.v", "b.sv"]
    assert r.defines == {"W": "8"} and Path(r.include_dirs[0]).name == "inc"


def test_write_sdc(tmp_path):
    p = tmp_path / "c.sdc"
    write_sdc(p, {"clk": 300.0}, 0.2, None)
    t = p.read_text()
    assert "create_clock -name clk -period 300" in t and "set_input_delay 60" in t
    write_sdc(p, {}, 0.2, 400.0)
    assert "create_clock -name vclk -period 400" in p.read_text()


def test_routing_capacity(tmp_path):
    lef = tmp_path / "t.lef"
    lef.write_text("""
LAYER M1
  TYPE ROUTING ;
  DIRECTION VERTICAL ;
  PITCH 0.036 ;
END M1
LAYER V1
  TYPE CUT ;
END V1
LAYER M2
  TYPE ROUTING ;
  DIRECTION HORIZONTAL ;
  PITCH 0.039 ;
END M2
LAYER M3
  TYPE ROUTING ;
  DIRECTION VERTICAL ;
  PITCH 0.036 ;
END M3
""")
    c = physical.routing_capacity(lef, "M2", "M3", 0.25)
    assert c["layers"] == ["M2", "M3"]
    assert abs(c["h_per_um"] - 0.75 / 0.039) < 1e-9
    assert abs(c["v_per_um"] - 0.75 / 0.036) < 1e-9


def test_def_components(tmp_path):
    d = tmp_path / "p.def"
    d.write_text("""VERSION 5.8 ;
UNITS DISTANCE MICRONS 1000 ;
COMPONENTS 2 ;
    - g1 INVx2_ASAP7_75t_R + PLACED ( 1000 2000 ) N ;
    - g2 AND2x2_ASAP7_75t_R + SOURCE TIMING + PLACED ( 3500 2000 ) FS ;
END COMPONENTS
""")
    assert physical.def_components(d) == {"g1": (1.0, 2.0), "g2": (3.5, 2.0)}


def test_timing_summary():
    blocks = {"t wns": "wns max -12.50", "t tns": "tns max -100.00",
              "t worst_slack": "worst slack max -12.50",
              "t fmax": "clk period_min = 312.50 fmax = 3200.00\nvclk period_min = 0.00 fmax = inf"}
    s = physical.timing_summary(blocks, "t")
    assert s["wns"] == -12.5 and s["tns"] == -100.0
    assert s["clocks"] == {"clk": {"period_min": 312.5, "fmax": 3200.0}}


def _check(arrivals, end="g3/D", slack=-1e-11):
    """OpenSTA-JSON-like check: FF g1 -> INV g2 -> FF g3."""
    a = arrivals
    return {"startpoint": "g1/QN", "endpoint": end, "path_group": "clk", "slack": slack,
            "data_arrival_time": a[-1], "required_time": 3e-10,
            "source_clock_path": [{"pin": "clk", "arrival": 0.0}],
            "source_path": [
                {"instance": "g1", "cell": "DFF", "pin": "g1/QN", "net": "n1", "arrival": a[0], "capacitance": 1e-15},
                {"instance": "g2", "cell": "INV", "pin": "g2/A", "net": "n1", "arrival": a[1]},
                {"instance": "g2", "cell": "INV", "pin": "g2/Y", "net": "n2", "arrival": a[2], "capacitance": 1e-15},
                {"instance": "g3", "cell": "DFF", "pin": "g3/D", "net": "n2", "arrival": a[3]}]}


def test_analyse_paths_wire_split():
    cells = {"g1": {"src": "/r/a.v:3"}, "g2": {"src": "/r/a.v:7"}, "g3": {"src": "/r/a.v:3"}}
    locs = {"g1": (0, 0), "g2": (3, 4), "g3": (3, 0)}
    placed = [_check([30e-12, 35e-12, 50e-12, 52e-12])]
    nowire = [_check([28e-12, 28e-12, 40e-12, 40e-12])]
    p = analysis.analyse_paths(placed, nowire, cells, locs, "ps")[0]
    assert p["cell_delay"] == 45.0          # clk->Q 30 + INV 15
    assert p["wire_delay"] == 7.0           # 5 + 2
    assert p["wire_impact"] == 12.0         # 52 - 40
    assert p["span_um"] == 11.0             # (3+4) + (0+4)
    assert p["rtl_lines"] == ["a.v:3", "a.v:7"]


def test_congestion_hotspots():
    cong = {"bins": [2, 2], "die_um": [0, 0, 10, 10],
            "h_util": [[0.2, 0.3], [1.4, 0.2]], "v_util": [[0.1, 0.1], [0.5, 0.2]]}
    cells = {"a": {"src": "x.v:1"}, "b": {"src": "x.v:2"}, "c": {"src": "x.v:2"}}
    locs = {"a": (1, 1), "b": (7, 2), "c": (8, 3)}
    h = analysis.congestion_hotspots(cong, cells, locs)
    assert h["overflow_bins"] == 1 and h["kind"] == "logic-induced"
    assert h["lines"][0]["src"] == "x.v:2" and h["lines"][0]["cells_in_hotspots"] == 2


def test_rtlmap_longest_chain(tmp_path):
    # ff1.Q(2) -> NOT(src a:5) -> 3 -> AND(src a:6, with ff1.Q) -> 4 -> ff2.D ; short path via OR (a:9)
    mod = {"ports": {"clk": {"direction": "input", "bits": [1]}},
           "cells": {
               "\\ff1": {"type": "DFF_X", "port_directions": {"C": "input", "D": "input", "Q": "output"},
                         "connections": {"C": [1], "D": [9], "Q": [2]}},
               "\\ff2": {"type": "DFF_X", "port_directions": {"C": "input", "D": "input", "Q": "output"},
                         "connections": {"C": [1], "D": [4], "Q": [9]}},
               "$n": {"type": "$_NOT_", "port_directions": {"A": "input", "Y": "output"},
                      "connections": {"A": [2], "Y": [3]}, "attributes": {"src": "/r/a.v:5.1-5.9"}},
               "$a": {"type": "$_AND_", "port_directions": {"A": "input", "B": "input", "Y": "output"},
                      "connections": {"A": [3], "B": [2], "Y": [4]}, "attributes": {"src": "/r/a.v:6.1-6.9"}}}}
    j = tmp_path / "g.json"
    j.write_text(json.dumps({"modules": {"top": mod}}))
    g = GenericGraph(j, "top")
    assert g.chain("ff1/QN", "ff2/D") == ["/r/a.v:5", "/r/a.v:6"]
    assert g.chain("ff2/Q", "ff1/D") == []


def _res(design, view, p, p0):
    return {"design": design, "platform": "none", "time_unit": "ps", "netlist": {"mapper": view},
            "timing": {"clocks": {"clk": {"period_min": p}}},
            "timing_nowire": {"clocks": {"clk": {"period_min": p0}}}}


def test_calibration_single_factor_and_ensemble():
    from rtlphys import calibrate
    refs = []
    for d, ref, sog, abc in (("a", 300, 450, 280), ("b", 400, 560, 470), ("c", 500, 900, 520), ("d", 2000, 3300, 2300)):
        refs.append({"result": _res(d, "sog", sog, sog * 0.9), "ref_period": ref})
        refs.append({"result": _res(d, "abc", abc, abc * 0.9), "ref_period": ref})
    f = calibrate.fit(refs)
    assert f["sog"]["a"] == f["sog"]["b"] and f["sog"]["n"] == 4          # one factor below 6 refs
    ens = f["ensemble:abc+sog"]
    assert ens["n"] == 4 and ens["loo_mape_pct"] < f["sog"]["loo_mape_pct"]
    pe = calibrate.predict_ensemble([_res("x", "sog", 600, 540), _res("x", "abc", 400, 360)], f)
    c = pe["clocks"]["clk"]
    k1, k2 = f["sog"]["a"], f["abc"]["a"]
    assert abs(c["period_min"] - (k1 * 600 * k2 * 400) ** 0.5) < 0.05
    assert set(c["per_view"]) == {"sog", "abc"} and pe["ensemble"]


def test_stage_sources_and_remap(tmp_path):
    from rtlphys.frontend import RtlInput, remap_src, stage_sources
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "x.v").write_text("module x; endmodule")
    (tmp_path / "b" / "x.v").write_text("module y; endmodule")
    srtl, m = stage_sources(RtlInput(files=[str(tmp_path / "a" / "x.v"), str(tmp_path / "b" / "x.v")]),
                            tmp_path / "stage")
    assert srtl.files == ["x.v", "1_x.v"]
    assert (tmp_path / "stage" / "1_x.v").read_text().startswith("module y")
    assert remap_src("1_x.v:7", m) == str((tmp_path / "b" / "x.v").resolve()) + ":7"
    assert remap_src("other.v:3", m) == "other.v:3"


def test_agent_reads_only_design_files(tmp_path):
    from rtlphys.agent import Toolbox
    rtl = tmp_path / "top.v"
    rtl.write_text("module top;\n  wire a;\nendmodule\n")
    secret = tmp_path.parent / "secret.txt"
    secret.write_text("no")
    res = {"design": "top", "platform": "asap7", "corner": "FF", "time_unit": "ps",
           "rtl": {"files": [str(rtl)], "top": "top", "include_dirs": [], "defines": {}},
           "out_dir": str(tmp_path), "paths": [], "netlist": {"mapper": "sog"}}
    (tmp_path / "result.json").write_text(json.dumps(res))
    tb = Toolbox(tmp_path / "result.json", allow_runs=False, max_runs=0)
    assert "wire a" in tb.read_rtl("top.v", 1, 3)
    assert tb.read_rtl(str(secret), 1, 2).startswith("error")
    assert "error" in tb.evaluate_rtl_change("top.v", "wire a;", "wire b;", "t")
    assert "1 match" not in tb.find_in_rtl("wire") and "top.v:2" in tb.find_in_rtl("wire")


def test_def_components_multiline(tmp_path):
    d = tmp_path / "dp.def"
    d.write_text("UNITS DISTANCE MICRONS 1000 ;\nCOMPONENTS 3 ;\n  - ff0 DFF\n    + PLACED ( 1000 2000 ) FS ;\n"
                 "  - g1 INV\n    + UNPLACED ;\n  - g2 AND2\n    + PLACED ( 3000 500 ) N ;\nEND COMPONENTS\n")
    assert physical.def_components(d) == {"ff0": (1.0, 2.0), "g2": (3.0, 0.5)}


def test_mode_presets():
    from rtlphys import cli
    ap = cli.argparse.ArgumentParser()
    cli._common(ap)
    for argv, want in ((["x.v"], ("sog", "design", "rank")),
                       (["x.v", "--mode", "standard"], ("sog", "design", "rank")),
                       (["x.v", "--mode", "congestion"], ("sog", "none", "congestion")),
                       (["x.v", "--mode", "fmax"], ("sog,abc:timing", "design", "fmax")),
                       (["x.v", "--mode", "congestion", "--netlist", "abc"], ("abc", "none", "custom")),
                       (["x.v", "--mode", "congestion", "--repair", "none"], ("sog", "none", "congestion"))):
        a = ap.parse_args(argv)
        cli._resolve_mode(a)
        assert (a.mapper, a.repair, a.mode_used) == want, argv


def test_view_key_repair():
    from rtlphys.calibrate import view_key
    r = {"netlist": {"mapper": "sog"}}
    assert view_key({**r, "options": {"repair": "design"}}) == "sog"
    assert view_key({**r, "options": {"repair": "timing"}}) == "sog_rt"
    assert view_key({**r, "options": {"repair": "none"}}) == "sog_nr"
