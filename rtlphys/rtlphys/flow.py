"""End-to-end flow: RTL -> pseudo netlist -> floorplan -> DREAMPlace -> repair -> OpenSTA,
congestion -> RTL-level report."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import asdict
from pathlib import Path

from . import analysis, physical
from .config import Platform, Tools, cache_dir
from .frontend import RtlInput, build_netlist
from .physical import PhysOptions


def parse_time(s: str, unit: str) -> float:
    """'300', '300ps', '0.3ns', '2GHz' -> value in the library time unit."""
    s = s.strip().lower()
    m = re.fullmatch(r"([\d.]+)\s*(ps|ns|ghz|mhz)?", s)
    if not m:
        raise SystemExit(f"bad time value '{s}'")
    v, u = float(m.group(1)), m.group(2)
    to_ps = {"ps": 1.0, "ns": 1000.0, None: None}
    if u == "ghz":
        ps = 1000.0 / v
    elif u == "mhz":
        ps = 1e6 / v
    elif u in ("ps", "ns"):
        ps = v * to_ps[u]
    else:
        return v
    return ps if unit == "ps" else ps / 1000.0


def write_sdc(path: Path, clocks: dict, io_pct: float, virtual_period: float | None):
    L = []
    names = {}
    for port, period in clocks.items():
        name = "clk" if len(clocks) == 1 else re.sub(r"\W", "_", port)
        names[port] = name
        L.append(f"create_clock -name {name} -period {period:.6g} [get_ports {{{port}}}]")
    if clocks:
        port0 = next(iter(clocks))
        ref, per = names[port0], clocks[port0]
        L.append(f"set non_clk [all_inputs -no_clocks]")
    else:
        ref, per = "vclk", virtual_period
        L.append(f"create_clock -name vclk -period {per:.6g}")
        L.append(f"set non_clk [all_inputs]")
    L.append(f"set_input_delay {per * io_pct:.6g} -clock {ref} $non_clk")
    L.append(f"set_output_delay {per * io_pct:.6g} -clock {ref} [all_outputs]")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def work_dir_for(out: Path) -> Path:
    """Large intermediates (netlists, DEF, JSON of 10-500 MB) go to a Linux-local directory when
    the requested output is on a Windows drive (/mnt/<x>/...): 9p file I/O is very slow."""
    if str(out).startswith("/mnt/") and os.name != "nt":
        h = hashlib.sha1(str(out).encode()).hexdigest()[:10]
        return cache_dir() / "work" / f"{out.name}-{h}"
    return out


def run(rtl: RtlInput, plat: Platform, tools: Tools, out: Path, *, period: str | None,
        clock_specs: list[str], sdc: str | None, io_pct: float, mapper: str,
        o: PhysOptions, keep: bool = False, log=print, calibration: dict | None = None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    final_out = out
    out = work_dir_for(out)
    out.mkdir(parents=True, exist_ok=True)
    T = {}
    t_all = time.perf_counter()

    # 1. bit-level operator graph netlist ---------------------------------------------------
    log(f"[1/5] {mapper.upper()} netlist (Yosys, no technology mapping) ...")
    nl = build_netlist(rtl, plat, out / "1_netlist", tools.yosys, mapper=mapper)
    T["netlist"] = nl.runtime_s
    log(f"      {nl.top}: {nl.n_cells} cells ({nl.n_ffs} flops), {nl.area_um2:.1f} um2, "
        f"clocks {nl.clocks or '-'}  [{nl.runtime_s:.1f}s]")

    # constraints ----------------------------------------------------------------------
    unit = plat.time_unit
    if sdc:
        sdc_path = out / "constraints.sdc"
        shutil.copyfile(sdc, sdc_path)
    else:
        clocks = {}
        for spec in clock_specs:
            port, _, val = spec.partition("=")
            clocks[port] = parse_time(val, unit)
        if period:
            for c in nl.clocks:
                clocks.setdefault(c, parse_time(period, unit))
        if not clocks and not period:
            raise SystemExit("give a clock period (--period 300ps) or --clock port=period or --sdc")
        sdc_path = out / "constraints.sdc"
        write_sdc(sdc_path, clocks, io_pct, parse_time(period, unit) if period else None)

    # 2. floorplan ---------------------------------------------------------------------
    log(f"[2/5] floorplan: utilization {o.utilization:.2f}, aspect ratio {o.aspect_ratio} ...")
    pdir = out / "2_place"
    pdir.mkdir(exist_ok=True)
    fp = physical.floorplan(tools, plat, nl.verilog, nl.top, sdc_path, pdir, o)
    T["floorplan"] = fp["runtime_s"]
    d = fp["die_um"]
    log(f"      die {d[2]-d[0]:.1f} x {d[3]-d[1]:.1f} um  [{fp['runtime_s']:.1f}s]")

    # 3. placement ---------------------------------------------------------------------
    placer = o.placer
    if placer == "dreamplace" and not tools.dreamplace_python:
        log("      DREAMPlace not found (run wsl/setup_dreamplace.sh); using OpenROAD RePlAce")
        placer = "replace"
    t0 = time.perf_counter()
    cong = {}
    if placer == "dreamplace":
        def_in = pdir / "floorplan.def"
        clk_nets = list(nl.clocks)
        if o.io == "opt":
            log("[3/5] DREAMPlace pass 1 (global, random pins) + pin placement ...")
            p1 = physical.place_dreamplace(tools, plat, def_in, pdir, o, fp, clk_nets,
                                           iterations=min(o.iterations, 600), detailed=False, tag="dp_io")
            def_in = physical.place_io(tools, plat, p1["def"], sdc_path, pdir)
        log("[3/5] DREAMPlace global + legal + detailed placement ...")
        p = physical.place_dreamplace(tools, plat, def_in, pdir, o, fp, clk_nets)
        placed_def, cong = p["def"], p["congestion"]
    else:
        log("[3/5] OpenROAD RePlAce placement ...")
        p = physical.place_replace(tools, plat, pdir / "floorplan.def", sdc_path, pdir, o)
        placed_def = p["def"]
    T["placement"] = time.perf_counter() - t0
    log(f"      placed  [{T['placement']:.1f}s]")

    # 4. repair + parasitics + STA -----------------------------------------------------
    log("[4/5] repair_design + parasitics + OpenSTA" + (" + global route" if o.grt or o.wire == "grt" else "") + " ...")
    tdir = out / "3_timing"
    tdir.mkdir(exist_ok=True)
    ph = physical.timing(tools, plat, placed_def, sdc_path, tdir, o)
    T["sta"] = ph.runtimes["sta"]
    log(f"      [{T['sta']:.1f}s]")

    # 5. analysis ----------------------------------------------------------------------
    log("[5/5] RTL mapping and report ...")
    locs = physical.def_components(ph.final_def)
    checks = analysis.load_paths(ph.paths_json)
    nowire = analysis.load_paths(ph.paths_nowire_json)
    paths = analysis.analyse_paths(checks, nowire, nl.cells, locs, unit)
    counts = None
    if mapper in ("abc", "sog_opt"):
        # mapped cells lost their RTL location: follow the generic netlist between the same flops
        from .rtlmap import GenericGraph
        try:
            gg = GenericGraph(out / "1_netlist" / "generic.json", nl.top, nl.src_map)
            counts = dict(gg.src_count)
            for p in paths:
                full = gg.chain(p["startpoint"], p["endpoint"])
                if full:
                    p["rtl_lines_full"] = full
                    p["rtl_lines"] = [analysis._src_short(x) for x in full]
        except Exception as e:  # cross-probing is best effort
            log(f"      RTL mapping through the generic netlist failed: {e}")
    # setup checks first, worst slack first (recovery/removal of async resets go last)
    paths.sort(key=lambda p: (p["group"] == "asynchronous" or str(p["group"]).startswith("**"), p["slack"]))
    hot = analysis.congestion_hotspots(cong, nl.cells, locs) if cong else {}
    bins = analysis.bin_rtl_lines(cong, nl.cells, locs) if cong else {}
    lines = analysis.rtl_line_table(paths, nl.cells, counts=counts)
    T["total"] = time.perf_counter() - t_all

    main_tag = "grt" if (o.wire == "grt" and "grt" in ph.timing) else "placed"
    tim = ph.timing.get(main_tag, {})
    nw = ph.timing.get("nowire", {})
    pre = ph.timing.get("pre", {})
    summary = {
        "design": nl.top,
        "platform": plat.name, "corner": plat.corner, "time_unit": unit,
        "netlist": {"mapper": mapper, "cells": nl.n_cells, "flops": nl.n_ffs,
                    "area_um2": round(nl.area_um2, 2), "clocks": nl.clocks},
        "floorplan": {**fp, **ph.floorplan},
        "placer": placer,
        "timing_source": main_tag,
        "timing": tim, "timing_nowire": nw, "timing_before_repair": pre,
        "timing_grt": ph.timing.get("grt", {}),
        "congestion": {k: v for k, v in hot.items() if k != "lines"} if hot else {},
        "congestion_rtl": hot.get("lines", []) if hot else [],
        "congestion_map": ({"bins": cong["bins"], "die_um": cong["die_um"],
                            "h_util": cong["h_util"], "v_util": cong["v_util"],
                            "pin_util": cong.get("pin_util"),
                            "capacity": cong.get("capacity")} if cong else {}),
        "congestion_bins": bins,
        "grt": ph.grt,
        "hpwl_um": cong.get("hpwl_um") if cong else None,
        "paths": [{k: v for k, v in p.items() if k not in ("rtl_lines_full",)} for p in paths],
        "rtl_lines": lines,
        "runtime_s": {k: round(v, 2) for k, v in T.items()},
        "options": asdict(o),
        "rtl": {"files": rtl.files, "top": nl.top, "include_dirs": rtl.include_dirs,
                "defines": rtl.defines},
        "out_dir": str(final_out),
        "work_dir": str(out),
    }
    from . import calibrate
    summary["prediction"] = calibrate.predict(summary, calibration)
    summary["sta_bundle"] = _sta_bundle(out, final_out, plat, nl.top)
    (out / "result.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    if final_out != out:
        for f in ("result.json", "constraints.sdc"):
            shutil.copyfile(out / f, final_out / f)
    return summary


def reanalyze(result_path: Path) -> dict:
    """Recompute the RTL-level analysis (hotspots, per-bin lines, line table) and the prediction
    of a finished run from its work directory, with the current code and calibration; no tool is
    re-run.  Works on single-view and ensemble results."""
    from . import calibrate
    result_path = Path(result_path)
    r = json.loads(result_path.read_text(encoding="utf-8"))
    if r.get("views"):
        subs = [reanalyze(Path(v["result"])) for v in r["views"]]
        base = dict(subs[0])
        base["prediction"] = calibrate.predict_ensemble(subs)
        base["views"] = [{**v, "prediction": s["prediction"]} for v, s in zip(r["views"], subs)]
        base["runtime_s"] = r["runtime_s"]
        base["out_dir"] = r["out_dir"]
        result_path.write_text(json.dumps(base, indent=1), encoding="utf-8")
        return base
    work = Path(r.get("work_dir") or result_path.parent)
    cj = json.loads((work / "1_netlist" / "cells.json").read_text(encoding="utf-8"))
    cells = cj["cells"]
    locs = physical.def_components(work / "3_timing" / "final.def")
    cong = {}
    cp = work / "2_place" / "dp" / "congestion.json"
    if cp.exists():
        cong = json.loads(cp.read_text(encoding="utf-8"))
    hot = analysis.congestion_hotspots(cong, cells, locs) if cong else {}
    r["congestion"] = {k: v for k, v in hot.items() if k != "lines"} if hot else {}
    r["congestion_rtl"] = hot.get("lines", []) if hot else []
    r["congestion_bins"] = analysis.bin_rtl_lines(cong, cells, locs) if cong else {}
    r["prediction"] = calibrate.predict(r)
    out = json.dumps(r, indent=1)
    result_path.write_text(out, encoding="utf-8")
    if (work / "result.json") != result_path and (work / "result.json").exists():
        (work / "result.json").write_text(out, encoding="utf-8")
    return r


def run_views(rtl: RtlInput, plat: Platform, tools: Tools, out: Path, views: list[str], *,
              period: str | None, clock_specs: list[str], sdc: str | None, io_pct: float,
              o: PhysOptions, log=print) -> dict:
    """Run several netlist views (out/<view>/) and combine their calibrated predictions.  The
    combined result.json is the first view's (paths, congestion, RTL cross-probing) with the
    ensemble prediction and a per-view summary."""
    from dataclasses import replace
    from . import calibrate
    results = []
    for spec in views:
        v, _, rep = spec.partition(":")          # "abc:timing" = ABC view with repair_timing
        log(f"=== view {spec}")
        results.append(run(rtl, plat, tools, out / spec.replace(":", "_"), period=period,
                           clock_specs=clock_specs, sdc=sdc, io_pct=io_pct, mapper=v,
                           o=replace(o, repair=rep) if rep else o, log=log))
    base = dict(results[0])
    base["prediction"] = calibrate.predict_ensemble(results)
    base["views"] = [{"view": r["netlist"]["mapper"], "spec": spec, "cells": r["netlist"]["cells"],
                      "prediction": r["prediction"], "timing": r["timing"], "runtime_s": r["runtime_s"],
                      "result": str(Path(r["out_dir"]) / "result.json")} for r, spec in zip(results, views)]
    base["runtime_s"] = dict(base["runtime_s"])
    base["runtime_s"]["total"] = round(sum(r["runtime_s"]["total"] for r in results), 2)
    base["out_dir"] = str(out)
    (out / "result.json").write_text(json.dumps(base, indent=1), encoding="utf-8")
    shutil.copyfile(Path(results[0]["out_dir"]) / "constraints.sdc", out / "constraints.sdc")
    return base


def _sta_bundle(work: Path, final_out: Path, plat: Platform, top: str) -> dict:
    """netlist + SPEF + SDF + SDC + a standalone OpenSTA script, next to the report."""
    sdir = final_out / "sta"
    sdir.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, src in (("netlist", work / "3_timing" / "final.v"), ("spef", work / "3_timing" / "final.spef"),
                      ("sdf", work / "3_timing" / "final.sdf"), ("sdc", work / "constraints.sdc")):
        if src.exists():
            dst = sdir / src.name
            if dst.resolve() != src.resolve():
                shutil.copyfile(src, dst)
            files[name] = str(dst)
    libs = "\n".join(f"read_liberty {{{p}}}" for p in plat.libs())
    (sdir / "run_sta.tcl").write_text(
        f"# standalone OpenSTA:  sta -exit run_sta.tcl   (or adapt for any other timer)\n{libs}\n"
        f"read_verilog final.v\nlink_design {top}\nread_sdc constraints.sdc\nread_spef final.spef\n"
        "report_clock_min_period\nreport_checks -path_delay max -digits 3\n", encoding="utf-8")
    files["script"] = str(sdir / "run_sta.tcl")
    return files
