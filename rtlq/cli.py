"""rtlq command-line interface.

  rtlq analyze   design.v [more.v] [--top T] [--tech nangate45] [--clock 1000] [--html r.html] [--llm]
  rtlq batch     dir_or_files...  [--jobs 4] [--csv out.csv]       (rank many LLM candidates)
  rtlq context   design.v ... [--with-prompt] -o ctx.md            (prompt/context for any LLM)
  rtlq optimize  design.v --top T [--iterations 2]                 (LLM rewrite + re-estimate + sim check)
  rtlq techgen   --liberty lib.lib -o mytech.yaml                  (per-gate delays from a .lib)
  rtlq calibrate --truth truth.csv --tech mytech -o calib.json     (fit model to your synthesis results)
  rtlq techs                                                       (list built-in technologies)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

from .cpu import cpu_budget, limit_cpus


def _stdout_utf8():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


def _tech(args):
    from .tech import Tech

    ov = {}
    if getattr(args, "clock", None):
        ov.setdefault("constraints", {})["clock_period"] = float(args.clock)
    if getattr(args, "input_delay", None) is not None:
        ov.setdefault("constraints", {})["input_delay"] = float(args.input_delay)
    if getattr(args, "output_delay", None) is not None:
        ov.setdefault("constraints", {})["output_delay"] = float(args.output_delay)
    if getattr(args, "ignore_io", False):
        ov.setdefault("constraints", {})["io_paths"] = False
    for kv in getattr(args, "arch", None) or []:
        k, v = kv.split("=", 1)
        v2 = {"true": True, "false": False}.get(v.lower(), v)
        try:
            v2 = int(v) if isinstance(v2, str) else v2
        except ValueError:
            pass
        ov.setdefault("arch", {})[k] = v2
    for kv in getattr(args, "gate", None) or []:
        k, v = kv.split("=", 1)
        ov.setdefault("gates", {})[k] = float(v)
    return Tech.load(args.tech, ov or None)


def _fe(args):
    from .yosys import FrontendOptions

    defs = {}
    for d in args.define or []:
        k, _, v = d.partition("=")
        defs[k] = v
    return FrontendOptions(top=args.top, defines=defs, include_dirs=args.include or [],
                           datapath_merge=not args.no_datapath_merge, frontend=args.frontend,
                           ignore_unknown_modules=args.ignore_unknown_modules)


def _exceptions(args):
    from .sta import Exceptions

    exc = Exceptions()
    for fp in args.false_path or []:
        a, _, b = fp.partition(":")
        exc.false_paths.append({"from": a or "*", "to": b or "*"})
    for mc in args.multicycle or []:
        parts = mc.split(":")
        exc.multicycle.append({"from": parts[0] or "*", "to": parts[1] or "*", "cycles": int(parts[2])})
    exc.disable_cells += args.disable or []
    if args.exceptions:
        import yaml

        d = yaml.safe_load(Path(args.exceptions).read_text()) or {}
        exc.false_paths += d.get("false_paths", [])
        exc.multicycle += d.get("multicycle", [])
        exc.disable_cells += d.get("disable", [])
    return exc


def read_filelist(path: str) -> tuple[list, list, dict]:
    """Parse a simulator-style file list: sources, +incdir+, +define+, -I, -D, nested -f."""
    files, incs, defs = [], [], {}
    base = Path(path).resolve().parent
    for raw in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("//")[0].split("#")[0].strip()
        if not line:
            continue
        for tok in line.split():
            if tok.startswith("+incdir+"):
                incs += [str((base / d).resolve()) for d in tok[8:].split("+") if d]
            elif tok.startswith("+define+"):
                for d in tok[8:].split("+"):
                    if d:
                        k, _, v = d.partition("=")
                        defs[k] = v
            elif tok.startswith("-I"):
                incs.append(str((base / tok[2:]).resolve()))
            elif tok.startswith("-D"):
                k, _, v = tok[2:].partition("=")
                defs[k] = v
            elif tok.startswith("-f") and len(tok) > 2:
                f2, i2, d2 = read_filelist(str(base / tok[2:]))
                files += f2
                incs += i2
                defs.update(d2)
            elif not tok.startswith(("-", "+")):
                files.append(str((base / tok).resolve()))
    return files, incs, defs


def _expand_inputs(args):
    for fl in getattr(args, "filelist", None) or []:
        f, i, d = read_filelist(fl)
        args.files = list(args.files or []) + f
        args.include = list(args.include or []) + i
        args.define = list(args.define or []) + [f"{k}={v}" if v else k for k, v in d.items()]
    if hasattr(args, "files") and not args.files and args.cmd not in ("batch", "techgen", "calibrate", "techs"):
        raise SystemExit("rtlq: no source files given (positional files or -f filelist)")


def _common(p):
    p.add_argument("files", nargs="*", help="Verilog/SystemVerilog source files")
    p.add_argument("--top", help="top module (default: auto-detect)")
    p.add_argument("--tech", default="nangate45", help="built-in tech name or path to a tech YAML")
    p.add_argument("--clock", type=float, help="clock period constraint in ps")
    p.add_argument("--input-delay", type=float)
    p.add_argument("--output-delay", type=float)
    p.add_argument("--ignore-io", action="store_true", help="do not time input->reg / reg->output paths")
    p.add_argument("-D", "--define", action="append", help="Verilog define NAME[=VALUE]")
    p.add_argument("-I", "--include", action="append", help="include directory")
    p.add_argument("--arch", action="append", help="architecture override, e.g. adder=ripple, multiplier=array")
    p.add_argument("--gate", action="append", help="gate delay override in ps, e.g. nand2=18")
    p.add_argument("--no-datapath-merge", action="store_true", help="do not merge add/mul trees (alumacc)")
    p.add_argument("--frontend", default="auto", choices=["auto", "slang", "verilog"],
                   help="auto: slang (full SystemVerilog) when .sv files are given, else read_verilog")
    p.add_argument("--ignore-unknown-modules", action="store_true", help="treat unknown modules as black boxes")
    p.add_argument("-f", "--filelist", action="append", help="file list (.f) with sources, +incdir+, +define+")
    p.add_argument("--calib", help="calibration JSON from `rtlq calibrate` (default: the one embedded in the tech)")
    p.add_argument("--cpus", type=int, default=None, help="max CPUs to use (default 4)")


def cmd_analyze(args):
    from .analyze import analyze_design
    from .calibrate import Calibration
    from .report import format_html, format_text

    tech = _tech(args)
    modes = tuple(m.strip() for m in args.modes.split(",") if m.strip())
    cal = Calibration.load(args.calib) if args.calib else None
    t0 = time.time()
    rep = analyze_design(args.files, tech, args.top, modes=modes, top_k=args.top_k, exceptions=_exceptions(args),
                         fe_opts=_fe(args), calibration=cal, group_paths=not args.all_bits)
    if args.llm:
        from .llm import review

        print("  running LLM review ...", file=sys.stderr)
        rep.llm = review(rep, tech, args.files, rep.top, model=args.llm_model, effort=args.llm_effort,
                         apply_exceptions=not args.no_llm_exceptions, top_k=args.top_k, fe_opts=_fe(args))
    if args.json:
        Path(args.json).write_text(json.dumps(rep.to_dict(), indent=1, default=str))
    if args.html:
        Path(args.html).write_text(format_html(rep), encoding="utf-8")
    if not args.quiet:
        print(format_text(rep, args.top_k, show_sog=args.show_sog))
        print(f" Total wall time {time.time() - t0:.2f}s" + (f"; JSON: {args.json}" if args.json else "") +
              (f"; HTML: {args.html}" if args.html else ""))
    return 1 if (args.fail_on_violation and rep.estimate["wns_ps"] < 0) else 0


def _batch_one(f, tech_name, clock, top, modes):
    from .analyze import analyze_design
    from .tech import Tech

    ov = {"constraints": {"clock_period": clock}} if clock else None
    t0 = time.time()
    try:
        rep = analyze_design([f], Tech.load(tech_name, ov), top, modes=modes, top_k=1)
        e = rep.estimate
        return {"file": f, "top": rep.top, "min_period_ps": e["nominal_min_period_ps"], "fmax_mhz": e["nominal_fmax_mhz"],
                "wns_ps": e["wns_ps"], "critical": f"{e.get('critical_startpoint')} -> {e.get('critical_endpoint')}",
                "levels": e.get("critical_gate_levels"), "agreement": e.get("model_agreement", ""),
                "warnings": len(rep.results[modes[0]].warnings), "runtime_s": round(time.time() - t0, 2)}
    except Exception as exc:  # noqa: BLE001
        return {"file": f, "error": str(exc).splitlines()[-1][:200]}


def cmd_batch(args):
    files = []
    for x in args.inputs:
        p = Path(x)
        if p.is_dir():
            files += sorted(str(q) for q in p.rglob("*.v")) + sorted(str(q) for q in p.rglob("*.sv"))
        else:
            files.append(str(p))
    jobs = max(1, min(cpu_budget(), args.jobs))
    modes = tuple(m.strip() for m in args.modes.split(",") if m.strip())
    rows = []
    with ProcessPoolExecutor(max_workers=jobs) as ex:
        futs = [ex.submit(_batch_one, f, args.tech, args.clock, args.top, modes) for f in files]
        for fu in as_completed(futs):
            r = fu.result()
            rows.append(r)
            if "error" in r:
                print(f"  {Path(r['file']).name:30s} ERROR {r['error']}")
            else:
                print(f"  {Path(r['file']).name:30s} {r['min_period_ps']:9.0f} ps  {r['fmax_mhz']:8.0f} MHz  {r['critical']}")
    ok = sorted([r for r in rows if "error" not in r], key=lambda r: r["min_period_ps"])
    print("\n Ranking (fastest first):")
    for i, r in enumerate(ok, 1):
        print(f"  {i:3d}. {Path(r['file']).name:30s} {r['min_period_ps']:9.0f} ps")
    if args.csv:
        import csv

        keys = ["file", "top", "min_period_ps", "fmax_mhz", "wns_ps", "critical", "levels", "agreement", "warnings",
                "runtime_s", "error"]
        with open(args.csv, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=keys, extrasaction="ignore")
            w.writeheader()
            for r in ok + [r for r in rows if "error" in r]:
                w.writerow(r)
        print(f" CSV: {args.csv}")
    return 0


def cmd_context(args):
    from .analyze import analyze_design
    from .llm import build_context, build_review_prompt

    rep = analyze_design(args.files, _tech(args), args.top, top_k=args.top_k, fe_opts=_fe(args),
                         exceptions=_exceptions(args))
    txt = build_review_prompt(rep, args.top_k) if args.with_prompt else build_context(rep, args.top_k)
    if args.output:
        Path(args.output).write_text(txt, encoding="utf-8")
        print(f"context written to {args.output} ({len(txt)} chars)")
    else:
        print(txt)
    return 0


def cmd_optimize(args):
    from .llm import optimize

    s = optimize(args.files, args.top, _tech(args), args.out, iterations=args.iterations, model=args.llm_model,
                 effort=args.llm_effort, allow_latency_change=args.allow_latency_change,
                 check_equiv=not args.no_equiv, fe_opts=_fe(args))
    print(json.dumps({k: v for k, v in s.items() if k != "history"}, indent=1))
    return 0


def cmd_techgen(args):
    import yaml

    from .liberty import extract_tech

    d = extract_tech(args.liberty, fanout=args.fanout, name=args.name)
    if args.clock:
        d["constraints"] = {"clock_period": args.clock}
    txt = (f"# rtlq technology file generated from {Path(args.liberty).name}\n" +
           yaml.safe_dump(d, sort_keys=False))
    if args.output:
        Path(args.output).write_text(txt)
        print(f"tech file written to {args.output}")
    else:
        print(txt)
    return 0


def cmd_calibrate(args):
    import yaml

    from .calibrate import build_cache, calibrate, read_truth

    tech = _tech(args)
    samples = read_truth(args.truth)
    print(f" calibrating '{tech.name}' on {len(samples)} designs ...")
    caches = build_cache(samples, tech, tuple(args.modes.split(",")))
    res = calibrate(caches, tuple(args.modes.split(",")), reg=args.reg)
    res["tech"] = tech.name
    Path(args.output).write_text(json.dumps(res, indent=1))
    print(f" calibration written to {args.output}")
    if args.embed:
        p = Path(args.embed)
        d = yaml.safe_load(p.read_text()) if p.exists() else dict(tech.cfg)
        d["calibration"] = {k: res[k] for k in ("modes", "ensemble_weight_word", "ensemble_leave_one_out",
                                                "n_designs", "classes") if k in res}
        for m in d["calibration"]["modes"].values():
            m.pop("fitted_in_sample", None)
        p.write_text(yaml.safe_dump(d, sort_keys=False))
        print(f" calibration embedded into {p}")
    return 0


def cmd_techs(args):
    from .tech import Tech, available_techs

    for n in available_techs():
        t = Tech.load(n)
        cal = "calibrated" if t.cfg.get("calibration") else "uncalibrated"
        print(f"  {n:14s} {t.cfg.get('description', '')[:70]}  [{cal}]")
    return 0


def main(argv=None):
    _stdout_utf8()
    ap = argparse.ArgumentParser(prog="rtlq", description="Synthesis-free critical-path estimation for RTL "
                                 "(LLM-generated or not), with an optional Claude reasoning layer.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("analyze", help="estimate the critical path of a design")
    _common(p)
    p.add_argument("--modes", default="word,sog", help="representations: word, sog (default both)")
    p.add_argument("--top-k", type=int, default=5)
    p.add_argument("--all-bits", action="store_true", help="report per-bit endpoints instead of per-signal")
    p.add_argument("--show-sog", action="store_true", help="also print SOG-model paths")
    p.add_argument("--json")
    p.add_argument("--html")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--false-path", action="append", help="FROM:TO signal patterns (glob)")
    p.add_argument("--multicycle", action="append", help="FROM:TO:N")
    p.add_argument("--disable", action="append", help="disable timing through cells matching pattern or file:line")
    p.add_argument("--exceptions", help="YAML with false_paths / multicycle / disable lists")
    p.add_argument("--llm", action="store_true", help="add Claude review (needs ANTHROPIC_API_KEY or `ant auth login`)")
    p.add_argument("--llm-model", default=None)
    p.add_argument("--llm-effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--no-llm-exceptions", action="store_true", help="do not re-analyse with LLM-proposed exceptions")
    p.add_argument("--fail-on-violation", action="store_true", help="exit code 1 if slack < 0")
    p.set_defaults(fn=cmd_analyze)

    p = sub.add_parser("batch", help="analyse and rank many designs (one file per design)")
    p.add_argument("inputs", nargs="+")
    p.add_argument("--top")
    p.add_argument("--tech", default="nangate45")
    p.add_argument("--clock", type=float)
    p.add_argument("--modes", default="word,sog")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--csv")
    p.add_argument("--cpus", type=int, default=None)
    p.set_defaults(fn=cmd_batch)

    p = sub.add_parser("context", help="export LLM-ready Markdown context (paths + annotated RTL)")
    _common(p)
    p.add_argument("--top-k", type=int, default=5)
    p.add_argument("-o", "--output")
    p.add_argument("--with-prompt", action="store_true",
                   help="prepend the review instructions and append the answer schema (paste into any LLM)")
    p.add_argument("--false-path", action="append")
    p.add_argument("--multicycle", action="append")
    p.add_argument("--disable", action="append")
    p.add_argument("--exceptions")
    p.set_defaults(fn=cmd_context)

    p = sub.add_parser("optimize", help="LLM rewrite loop with fast timing feedback + simulation equivalence")
    _common(p)
    p.add_argument("--out", default="rtlq_opt")
    p.add_argument("--iterations", type=int, default=2)
    p.add_argument("--allow-latency-change", action="store_true")
    p.add_argument("--no-equiv", action="store_true")
    p.add_argument("--llm-model", default=None)
    p.add_argument("--llm-effort", default="high", choices=["low", "medium", "high", "xhigh", "max"])
    p.set_defaults(fn=cmd_optimize)

    p = sub.add_parser("techgen", help="derive a tech file (gate delays) from a Liberty .lib")
    p.add_argument("--liberty", required=True, help="Liberty .lib (ASIC standard cells)")
    p.add_argument("-o", "--output")
    p.add_argument("--name")
    p.add_argument("--fanout", type=float, default=3.0, help="load (in FO-k) at which delays are taken")
    p.add_argument("--clock", type=float)
    p.add_argument("--cpus", type=int, default=None)
    p.set_defaults(fn=cmd_techgen)

    p = sub.add_parser("calibrate", help="fit model factors to ground-truth timing (CSV: name,files,top,period_ps)")
    p.add_argument("--truth", required=True)
    p.add_argument("--tech", default="nangate45")
    p.add_argument("-o", "--output", default="calibration.json")
    p.add_argument("--modes", default="word,sog")
    p.add_argument("--reg", type=float, default=0.01, help="ridge regularisation towards factor 1.0")
    p.add_argument("--embed", help="write the fitted calibration into this tech YAML")
    p.add_argument("--cpus", type=int, default=None)
    p.set_defaults(fn=cmd_calibrate, clock=None, arch=None, gate=None)

    p = sub.add_parser("techs", help="list built-in technologies")
    p.set_defaults(fn=cmd_techs)

    args = ap.parse_args(argv)
    limit_cpus(getattr(args, "cpus", None))
    _expand_inputs(args)
    if getattr(args, "llm_model", "x") is None:
        from .llm import DEFAULT_MODEL

        args.llm_model = DEFAULT_MODEL
    try:
        return args.fn(args) or 0
    except Exception as exc:  # noqa: BLE001
        if "--debug" in sys.argv or __import__("os").environ.get("RTLQ_DEBUG"):
            raise
        print(f"rtlq: error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
