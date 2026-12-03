"""rtlphys command line.

  rtlphys run   RTL... --top T --period 300ps [--util 0.6 --ar 1 --grt ...]
  rtlphys sweep RTL... --top T --period 300ps --util 0.5,0.6,0.7 --ar 1,2
  rtlphys doctor
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path

from . import __version__
from .config import Tools, list_platforms, load_platform
from .frontend import RtlInput, parse_filelist
from .physical import PhysOptions


def _rtl(a) -> RtlInput:
    rtl = RtlInput(files=[str(Path(f).resolve()) for f in a.files], top=a.top,
                   include_dirs=[str(Path(d).resolve()) for d in a.incdir],
                   defines=dict(d.partition("=")[::2] for d in a.define), frontend=a.frontend)
    for fl in a.filelist:
        sub = parse_filelist(fl)
        rtl.files += sub.files
        rtl.include_dirs += sub.include_dirs
        rtl.defines.update(sub.defines)
    if not rtl.files:
        raise SystemExit("no RTL files given")
    return rtl


# --mode presets: what the run is for decides the views and the repair (explicit --netlist /
# --repair override them).  Runtimes are those of dma_top (108 k cells, 8 threads), see
# docs/benchmark_dma.md.
MODES = {
    "congestion": {"netlist": "sog", "repair": "none",
                   "help": "congestion map only, fastest (no repair: the timing ranking is not reliable)"},
    "rank":       {"netlist": "sog", "repair": "design",
                   "help": "critical-path ranking, congestion and a calibrated single-view period (default)"},
    "fmax":       {"netlist": "sog,abc:timing", "repair": "design",
                   "help": "most accurate absolute Fmax: ensemble of SOG and ABC + repair_timing (slowest)"},
}
MODE_ALIASES = {"standard": "rank"}


def _resolve_mode(a) -> None:
    """Fill --netlist / --repair from --mode unless they were given explicitly."""
    a.mode = MODE_ALIASES.get(a.mode, a.mode)
    m = MODES[a.mode]
    explicit = a.mapper is not None or a.repair is not None or a.no_repair
    if a.mapper is None:
        a.mapper = m["netlist"]
    if a.repair is None:
        a.repair = m["repair"]
    a.mode_used = "custom" if explicit and (a.mapper, "none" if a.no_repair else a.repair) != \
        (m["netlist"], m["repair"]) else a.mode


def _opts(a, util=None, ar=None) -> PhysOptions:
    return PhysOptions(utilization=util if util is not None else a.util,
                       aspect_ratio=ar if ar is not None else a.ar,
                       target_density=a.density, placer=a.placer, io=a.io,
                       repair="none" if a.no_repair else a.repair, grt=a.grt, wire=a.wire, npaths=a.npaths,
                       route_bins=a.bins, iterations=a.iterations, seed=a.seed,
                       mode=getattr(a, "mode_used", ""))


def _common(p):
    p.add_argument("files", nargs="*", help="Verilog / SystemVerilog sources")
    p.add_argument("-f", dest="filelist", action="append", default=[], help="file list (-f)")
    p.add_argument("-I", "--incdir", action="append", default=[])
    p.add_argument("-D", "--define", action="append", default=[])
    p.add_argument("--top")
    p.add_argument("--frontend", choices=["auto", "verilog", "slang"], default="auto")
    p.add_argument("--platform", default="asap7", help=f"one of {list_platforms()} or a JSON file")
    p.add_argument("--corner", help="library corner (asap7: FF, TT, SS)")
    p.add_argument("--period", help="clock period for every detected clock port: 300, 300ps, 0.3ns, 2GHz")
    p.add_argument("--clock", action="append", default=[], metavar="PORT=PERIOD")
    p.add_argument("--sdc", help="use this SDC instead of the generated one")
    p.add_argument("--io-pct", type=float, default=0.2, help="input/output delay as a fraction of the period")
    p.add_argument("--mode", choices=[*MODES, *MODE_ALIASES], default="rank",
                   help="what the run is for: " + "; ".join(f"{k}: {v['help']}" for k, v in MODES.items())
                        + ". --netlist / --repair override the preset")
    p.add_argument("--netlist", "--map", dest="mapper", default=None,
                   help="netlist view(s): sog (default), sog_opt, aig, xag, aimg (bit-level operator graphs "
                        "bound 1:1 to library cells) or abc (fast cut mapping); a comma list such as "
                        "sog,abc:timing runs each view and combines the calibrated predictions (more "
                        "accurate, about twice the runtime); view:repair sets the repair mode per view")
    p.add_argument("--util", type=float, default=0.6, help="core utilization (default 0.6)")
    p.add_argument("--ar", type=float, default=1.0, help="core aspect ratio H/W (default 1)")
    p.add_argument("--density", type=float, help="placement target density (default util+0.1)")
    p.add_argument("--placer", choices=["dreamplace", "replace"], default="dreamplace")
    p.add_argument("--io", choices=["opt", "random"], default="opt", help="IO pin placement")
    p.add_argument("--repair", choices=["none", "design", "timing"], default=None,
                   help="none: no buffering (ranking only, fastest); design: repair_design to the "
                        "platform slew/fanout targets (default); timing: also repair_timing (closer "
                        "to a full flow, much slower)")
    p.add_argument("--no-repair", action="store_true", help="same as --repair none")
    p.add_argument("--grt", action="store_true", help="also run FastRoute global routing (congestion check)")
    p.add_argument("--wire", choices=["placement", "grt"], default="placement",
                   help="parasitics from placement (Steiner estimate) or from global routes")
    p.add_argument("--npaths", type=int, default=50)
    p.add_argument("--bins", type=int, default=0, help="congestion map bins per side (0 = auto)")
    p.add_argument("--iterations", type=int, default=1000)
    p.add_argument("--seed", type=int, default=1000)
    p.add_argument("-o", "--out", help="output directory (default runs/<top>)")
    p.add_argument("--json", action="store_true", help="print result.json instead of the text report")
    p.add_argument("--threads", type=int, default=0, help="CPU threads for every tool (default 4)")


def cmd_run(a):
    from . import flow, report
    tools = Tools.discover()
    if tools.missing():
        raise SystemExit(f"missing tools: {tools.missing()} (see rtlphys doctor)")
    plat = load_platform(a.platform, a.corner)
    rtl = _rtl(a)
    out = Path(a.out or f"runs/{rtl.top or Path(rtl.files[0]).stem}").resolve()
    views = [v for v in a.mapper.split(",") if v]
    if len(views) == 1:
        v, _, rep = views[0].partition(":")
        o = _opts(a)
        if rep:
            o.repair = rep
        r = flow.run(rtl, plat, tools, out, period=a.period, clock_specs=a.clock, sdc=a.sdc,
                     io_pct=a.io_pct, mapper=v, o=o, log=lambda s: print(s, file=sys.stderr))
    else:
        r = flow.run_views(rtl, plat, tools, out, views, period=a.period, clock_specs=a.clock, sdc=a.sdc,
                           io_pct=a.io_pct, o=_opts(a), log=lambda s: print(s, file=sys.stderr))
    txt = report.text_report(r)
    (out / "report.txt").write_text(txt + "\n", encoding="utf-8")
    (out / "report.html").write_text(report.html_report(r), encoding="utf-8")
    print(json.dumps(r, indent=1) if a.json else txt)
    print(f"\nreports: {out / 'report.txt'}  {out / 'report.html'}  {out / 'result.json'}", file=sys.stderr)


def cmd_sweep(a):
    """Parallel-RTL-Exploration-style sweep over utilization x aspect ratio (sequential runs:
    each run already uses the 4-CPU budget)."""
    from . import flow, report
    tools = Tools.discover()
    plat = load_platform(a.platform, a.corner)
    rtl = _rtl(a)
    base = Path(a.out or f"runs/{rtl.top or Path(rtl.files[0]).stem}_sweep").resolve()
    utils = [float(x) for x in str(a.utils).split(",")]
    ars = [float(x) for x in str(a.ars).split(",")]
    rows = []
    for u, ar in itertools.product(utils, ars):
        tag = f"util{int(u*100)}_ar{ar:g}"
        print(f"=== {tag}", file=sys.stderr)
        r = flow.run(rtl, plat, tools, base / tag, period=a.period, clock_specs=a.clock, sdc=a.sdc,
                     io_pct=a.io_pct, mapper=a.mapper, o=_opts(a, u, ar),
                     log=lambda s: print(s, file=sys.stderr))
        (base / tag / "report.txt").write_text(report.text_report(r) + "\n", encoding="utf-8")
        t, c = r["timing"], r.get("congestion", {})
        clk = next(iter(t.get("clocks", {}).values()), {})
        rows.append({"run": tag, "wns": t.get("wns"), "tns": t.get("tns"),
                     "period_min": clk.get("period_min"), "hpwl_um": r.get("hpwl_um"),
                     "cong_mean": c.get("mean"), "cong_max": c.get("max"),
                     "overflow_pct": c.get("overflow_bins_pct"), "kind": c.get("kind"),
                     "runtime_s": r["runtime_s"]["total"]})
    hdr = f"{'run':<16}{'WNS':>9}{'TNS':>10}{'Pmin':>9}{'HPWL um':>11}{'cong':>7}{'max':>7}{'ovf%':>7}  kind"
    lines = [hdr]
    for x in rows:
        f = lambda v, n=1: "-" if v is None else f"{v:.{n}f}"
        lines.append(f"{x['run']:<16}{f(x['wns']):>9}{f(x['tns']):>10}{f(x['period_min']):>9}"
                     f"{f(x['hpwl_um'], 0):>11}{f(x['cong_mean'], 2):>7}{f(x['cong_max'], 2):>7}"
                     f"{f(x['overflow_pct']):>7}  {x['kind'] or '-'}")
    txt = "\n".join(lines)
    base.mkdir(parents=True, exist_ok=True)
    (base / "sweep.txt").write_text(txt + "\n", encoding="utf-8")
    (base / "sweep.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(txt)


def cmd_calibrate(a):
    """Fit the per-view factors on designs that went through a full flow."""
    from . import calibrate
    refs = []
    for item in a.pairs:
        res, _, ref = item.rpartition("=")
        if not res or not ref:
            raise SystemExit(f"expected RESULT_JSON=REF_PERIOD, got '{item}'")
        refs.append({"result": res, "ref_period": float(ref)})
    if a.refs:
        refs += json.loads(Path(a.refs).read_text(encoding="utf-8"))
    fitted = calibrate.fit(refs)
    for view, f in fitted.items():
        if view.startswith("ensemble:"):
            print(f"{view:<18} n={f['n']}  leave-one-out MAPE {f['loo_mape_pct']}%  {f['loo_per_design_pct']}")
            continue
        print(f"{view:<18} a={f['a']:.3f} b={f['b']:.3f}  n={f['n']}  raw MAPE {f['raw_mape_pct']}%  "
              f"leave-one-out MAPE {f['loo_mape_pct']}%  ({', '.join(f['designs'])})")
    if a.save:
        plat = a.platform
        print(f"saved: {calibrate.save(plat, fitted)}")


def cmd_review(a):
    """LLM review of a finished run (Claude, with tools that read RTL and re-run the flow)."""
    from . import agent
    res = agent.review(Path(a.result), model=a.model, effort=a.effort, allow_runs=a.allow_runs,
                       max_runs=a.max_runs, log=lambda s: print(s, file=sys.stderr))
    out = Path(a.result).resolve().parent / "review.json"
    out.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(agent.format_review(res))
    print(f"\nreview: {out}", file=sys.stderr)


def cmd_context(a):
    """Export the review prompt + context for any LLM or coding agent (no API call)."""
    from . import agent
    print(agent.export_prompt(Path(a.result)))


def cmd_gui(a):
    from .gui import desktop
    desktop.main(a.result)


def cmd_sta_check(a):
    """Experimental: time the STA bundle of a run with OpenTimer as a second opinion."""
    from .sta_check import run_opentimer
    r = json.loads(Path(a.result).read_text(encoding="utf-8"))
    plat = load_platform(r["platform"], r["corner"])
    clocks = {c: float(a.period) for c in r["netlist"]["clocks"]}
    out = Path(a.result).resolve().parent / "sta"
    res = run_opentimer(r["sta_bundle"], plat, r["netlist"].get("top", r["design"]), clocks,
                        float(a.period) * a.io_pct, out)
    print(json.dumps({"opensta": {"wns": r["timing"].get("wns"), "tns": r["timing"].get("tns")},
                      "opentimer": res}, indent=1))


def cmd_reanalyze(a):
    """Recompute analysis + prediction of finished runs (current code and calibration)."""
    from . import flow, report
    for res in a.results:
        p = Path(res)
        if p.is_dir():
            p = p / "result.json"
        r = flow.reanalyze(p)
        (p.parent / "report.txt").write_text(report.text_report(r) + "\n", encoding="utf-8")
        (p.parent / "report.html").write_text(report.html_report(r), encoding="utf-8")
        c = next(iter(r["prediction"]["clocks"].values()), {})
        print(f"{p}: predicted {c.get('period_min')} {r['time_unit']}")


def cmd_compare(a):
    """Compare critical paths and congestion of a run with a full-flow reference .odb."""
    from . import refcompare
    r = json.loads(Path(a.result).read_text(encoding="utf-8"))
    plat = load_platform(r["platform"], r["corner"])
    c = refcompare.compare(Path(a.result), Path(a.ref_odb), Path(a.ref_sdc) if a.ref_sdc else None,
                           plat, Tools.discover(), Path(a.out) if a.out else None)
    print(json.dumps(c, indent=1) if a.json else refcompare.format_compare(c))


def cmd_doctor(a):
    t = Tools.discover()
    print(f"yosys       {t.yosys or 'MISSING'}")
    print(f"openroad    {t.openroad or 'MISSING'}")
    print(f"dreamplace  {t.dreamplace_root or 'MISSING (bash wsl/setup_dreamplace.sh)'}")
    print(f"  python    {t.dreamplace_python or '-'}")
    from .frontend import find_yowasp, slang_available
    from .sta_check import find_ot_shell
    print(f"SV front-end {'yosys-slang plugin' if t.yosys and slang_available(t.yosys) else (find_yowasp() or 'MISSING (pip install yowasp-yosys)')}")
    print(f"opentimer   {find_ot_shell() or '-'} (optional second timer)")
    for name in list_platforms():
        p = load_platform(name)
        miss = p.check()
        print(f"platform {name:<8} {'ok' if not miss else 'missing: ' + ', '.join(miss[:3])}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rtlphys", description="Physically aware RTL timing/congestion "
                                 "estimation: pseudo netlist + DREAMPlace + OpenSTA")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run", help="estimate timing and congestion of one RTL design")
    _common(p)
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("sweep", help="sweep utilization x aspect ratio")
    _common(p)
    p.add_argument("--utils", default="0.5,0.6,0.7")
    p.add_argument("--ars", default="1")
    p.set_defaults(fn=cmd_sweep)
    p = sub.add_parser("calibrate", help="fit prediction factors from runs with a full-flow reference")
    p.add_argument("pairs", nargs="*", metavar="RESULT_JSON=REF_PERIOD")
    p.add_argument("--refs", help="JSON list of {result, ref_period}")
    p.add_argument("--platform", default="asap7")
    p.add_argument("--save", action="store_true", help="store the factors in the platform calibration file")
    p.set_defaults(fn=cmd_calibrate)
    p = sub.add_parser("review", help="LLM review and RTL optimisation advice for a finished run")
    p.add_argument("result", help="result.json of a run")
    p.add_argument("--model", default=None)
    p.add_argument("--effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--allow-runs", action="store_true",
                   help="let the agent re-run the flow on patched copies of the RTL to check its ideas")
    p.add_argument("--max-runs", type=int, default=3)
    p.set_defaults(fn=cmd_review)
    p = sub.add_parser("context", help="print the review prompt + context for any LLM (no API call)")
    p.add_argument("result")
    p.set_defaults(fn=cmd_context)
    p = sub.add_parser("gui", help="desktop app: layout, congestion, paths, RTL cross-probing, LLM review")
    p.add_argument("result", nargs="?", help="result.json or run directory to open")
    p.set_defaults(fn=cmd_gui)
    p = sub.add_parser("sta-check", help="experimental: re-time the STA bundle with OpenTimer")
    p.add_argument("result")
    p.add_argument("--period", required=True, help="clock period in library units (OpenTimer reads plain SDC only)")
    p.add_argument("--io-pct", type=float, default=0.2)
    p.set_defaults(fn=cmd_sta_check)
    p = sub.add_parser("reanalyze", help="recompute analysis and prediction of finished runs (no tool re-run)")
    p.add_argument("results", nargs="+", help="result.json files or run directories")
    p.set_defaults(fn=cmd_reanalyze)
    p = sub.add_parser("compare", help="critical-path and congestion agreement with a full-flow .odb")
    p.add_argument("result", help="result.json of an rtlphys run (single view)")
    p.add_argument("--ref-odb", required=True, help="OpenROAD database of the reference (placed or routed)")
    p.add_argument("--ref-sdc", help="SDC for both sides (default: the run's constraints.sdc)")
    p.add_argument("-o", "--out")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_compare)
    p = sub.add_parser("doctor", help="check tools and platform files")
    p.set_defaults(fn=cmd_doctor)
    a = ap.parse_args(argv)
    if hasattr(a, "mode"):
        _resolve_mode(a)
    if getattr(a, "threads", 0):
        from .config import set_threads
        set_threads(a.threads)
    a.fn(a)
