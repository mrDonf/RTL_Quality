"""rtlq command-line interface.

  rtlq analyze   design.v [more.v] [--top T] [--tech nangate45] [--clock 1000] [--html r.html] [--llm]
                                                                   (--llm: review + RTL change suggestions)
  rtlq assess    design.v ... [--agent claude|codex|api|prompt] [--lang vi]
                                                                   (report, then an AI assessment + where to improve)
  rtlq batch     dir_or_files...  [--jobs 4] [--csv out.csv]       (rank many LLM candidates)
  rtlq context   design.v ... [--with-prompt] -o ctx.md            (prompt/context for any LLM)
  rtlq techgen   --liberty lib.lib -o mytech.yaml                  (per-gate delays from a .lib)
  rtlq calibrate --truth truth.csv --tech mytech -o calib.json     (fit model to your synthesis results)
  rtlq techs                                                       (list built-in technologies)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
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
    clk = getattr(args, "clock", None)
    for c in (clk if isinstance(clk, list) else [clk] if clk else []):
        name, eq, val = str(c).rpartition("=")
        try:
            ps = float(val)
        except ValueError:
            raise SystemExit(f"rtlq: --clock expects PS or NAME=PS, got {c!r}") from None
        if eq:
            ov.setdefault("constraints", {}).setdefault("clocks", {})[name] = ps
        else:
            ov.setdefault("constraints", {})["clock_period"] = ps
    bb = {}
    if getattr(args, "blackbox_setup", None) is not None:
        bb["setup"] = float(args.blackbox_setup)
    if getattr(args, "blackbox_clk_to_out", None) is not None:
        bb["clk_to_out"] = float(args.blackbox_clk_to_out)
    if bb:
        ov["blackbox"] = {"default": bb}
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
                           lib_dirs=getattr(args, "libdir", None) or [], lib_exts=getattr(args, "libext", None) or [],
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


@dataclass
class FileList:
    files: list = field(default_factory=list)
    incdirs: list = field(default_factory=list)
    defines: dict = field(default_factory=dict)
    libdirs: list = field(default_factory=list)
    libexts: list = field(default_factory=list)
    top: str | None = None
    warnings: list = field(default_factory=list)


# options whose value is the next token (when not attached): handled ones and ignored ones
_FL_VALUE_OPTS = {"-f", "-F", "-I", "-D", "-v", "-y", "-top", "--top"}
_FL_SKIP_VALUE = {"-l", "-o", "-L", "-work", "-timescale", "-Mdir", "-CFLAGS", "-LDFLAGS", "-P", "-G",
                  "--Mdir", "-j", "--threads", "-mfcu"}
_FL_VAR = re.compile(r"\$\((\w+)\)|\$\{(\w+)\}|\$(\w+)")


def _fl_tokens(text: str) -> list:
    """Tokens of a file list: /* */, // and # comments (at the start of a token) removed,
    quotes honoured, $VAR / ${VAR} / $(VAR) expanded from the environment."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    toks = []
    for line in text.splitlines():
        line = re.sub(r"(^|\s)(//|#).*$", r"\1", line)
        line = _FL_VAR.sub(lambda m: os.environ.get(m.group(1) or m.group(2) or m.group(3), m.group(0)), line)
        cur, quote, have = [], None, False
        for ch in line:
            if quote:
                if ch == quote:
                    quote = None
                else:
                    cur.append(ch)
            elif ch in "\"'":
                quote, have = ch, True
            elif ch.isspace():
                if cur or have:
                    toks.append("".join(cur))
                cur, have = [], False
            else:
                cur.append(ch)
        if cur or have:
            toks.append("".join(cur))
    return toks


def parse_filelist(path: str, _depth: int = 0, relative_to_file: bool = True) -> FileList:
    """Parse a simulator-style file list (VCS / Xcelium / Questa / Verilator / slang syntax):
    sources, `-v lib.v`, `-y dir` + `+libext+.v`, `+incdir+a+b`, `-I dir` / `-Idir`,
    `+define+A=1+B`, `-D A=1` / `-DA=1`, nested `-f list` / `-F list`, `-top name`.
    Relative paths are resolved against the file list's directory, then the current directory
    (-F lists are file-relative, -f lists are cwd-relative in most simulators: both work)."""
    fl = FileList()
    p = Path(path)
    if _depth > 16:
        raise SystemExit(f"rtlq: file list nesting too deep at {path}")
    if not p.is_file():
        raise SystemExit(f"rtlq: file list not found: {path}")
    base = p.resolve().parent

    def res(x: str) -> str:
        q = Path(x)
        if q.is_absolute():
            return str(q)
        for root in ((base, Path.cwd()) if relative_to_file else (Path.cwd(), base)):
            if (root / q).exists():
                return str((root / q).resolve())
        return str((base / q).resolve())

    def define(d: str):
        k, _, v = d.partition("=")
        if k:
            fl.defines[k] = v

    def merge(sub: FileList):
        fl.files += sub.files
        fl.incdirs += sub.incdirs
        fl.defines.update(sub.defines)
        fl.libdirs += sub.libdirs
        fl.libexts += sub.libexts
        fl.top = fl.top or sub.top
        fl.warnings += sub.warnings

    toks = _fl_tokens(p.read_text(encoding="utf-8", errors="replace"))
    i = 0
    while i < len(toks):
        tok = toks[i]
        i += 1
        opt, val = tok, None
        if tok in _FL_VALUE_OPTS or tok in _FL_SKIP_VALUE:
            if i >= len(toks):
                fl.warnings.append(f"{p.name}: option {tok} without a value")
                break
            val = toks[i]
            i += 1
        elif tok.startswith(("-I", "-D")) and len(tok) > 2:
            opt, val = tok[:2], tok[2:]
        elif tok.startswith(("-f", "-F")) and len(tok) > 2 and Path(res(tok[2:])).is_file():
            opt, val = tok[:2], tok[2:]
        elif tok.startswith("--top="):
            opt, val = "-top", tok[6:]
        if opt in ("-f", "-F"):
            merge(parse_filelist(res(val), _depth + 1, relative_to_file=(opt == "-F")))
        elif opt == "-I":
            fl.incdirs.append(res(val))
        elif opt == "-D":
            define(val)
        elif opt == "-v":
            fl.files.append(res(val))
        elif opt == "-y":
            fl.libdirs.append(res(val))
        elif opt in ("-top", "--top"):
            fl.top = val
        elif opt in _FL_SKIP_VALUE:
            fl.warnings.append(f"{p.name}: ignored option {opt} {val}")
        elif tok.startswith("+incdir+"):
            fl.incdirs += [res(d) for d in tok[8:].split("+") if d]
        elif tok.startswith("+define+"):
            for d in tok[8:].split("+"):
                define(d)
        elif tok.startswith("+libext+"):
            fl.libexts += [e for e in tok[8:].split("+") if e]
        elif tok.startswith(("-", "+")):
            fl.warnings.append(f"{p.name}: ignored option {tok}")
        else:
            fl.files.append(res(tok))
    return fl


def read_filelist(path: str) -> tuple[list, list, dict]:
    """(sources, include directories, defines) of a file list - see parse_filelist."""
    fl = parse_filelist(path)
    return fl.files, fl.incdirs, fl.defines


def _expand_inputs(args):
    for path in getattr(args, "filelist", None) or []:
        fl = parse_filelist(path)
        args.files = list(args.files or []) + fl.files
        args.include = list(args.include or []) + fl.incdirs
        args.define = list(args.define or []) + [f"{k}={v}" if v else k for k, v in fl.defines.items()]
        args.libdir = list(getattr(args, "libdir", None) or []) + fl.libdirs
        args.libext = list(getattr(args, "libext", None) or []) + fl.libexts
        if fl.top and not getattr(args, "top", None):
            args.top = fl.top
        for w in fl.warnings:
            print(f"rtlq: {w}", file=sys.stderr)
    if hasattr(args, "files") and not args.files and args.cmd not in ("batch", "techgen", "calibrate", "techs"):
        raise SystemExit("rtlq: no source files given (positional files or -f filelist)")


def _common(p):
    p.add_argument("files", nargs="*", help="Verilog/SystemVerilog source files")
    p.add_argument("--top", help="top module (default: auto-detect)")
    p.add_argument("--tech", default="nangate45", help="built-in tech name or path to a tech YAML")
    p.add_argument("--clock", action="append", metavar="[NAME=]PS",
                   help="clock period in ps; NAME=PS sets the period of one clock (repeatable), e.g. "
                        "--clock 1000 --clock clk_fast=400")
    p.add_argument("--input-delay", type=float)
    p.add_argument("--output-delay", type=float)
    p.add_argument("--ignore-io", action="store_true", help="do not time input->reg / reg->output paths")
    p.add_argument("-D", "--define", action="append", help="Verilog define NAME[=VALUE]")
    p.add_argument("-I", "--include", action="append", help="include directory")
    p.add_argument("-y", "--libdir", action="append", help="library directory searched for undefined modules")
    p.add_argument("--libext", action="append", help="library file extension for -y (default .v/.sv)")
    p.add_argument("--arch", action="append", help="architecture override, e.g. adder=ripple, multiplier=array")
    p.add_argument("--gate", action="append", help="gate delay override in ps, e.g. nand2=18")
    p.add_argument("--no-datapath-merge", action="store_true", help="do not merge add/mul trees (alumacc)")
    p.add_argument("--frontend", default="auto", choices=["auto", "slang", "verilog"],
                   help="auto: slang (full SystemVerilog) when .sv files are given, else read_verilog")
    p.add_argument("--ignore-unknown-modules", action="store_true",
                   help="treat modules without a definition as black boxes (stubs are generated)")
    p.add_argument("--blackbox-setup", type=float, help="setup (ps) of black-box / macro inputs")
    p.add_argument("--blackbox-clk-to-out", type=float, help="clock-to-output (ps) of black-box / macro outputs")
    p.add_argument("-f", "--filelist", action="append",
                   help="file list (.f): sources, -v, -y, +libext+, +incdir+, -I, +define+, -D, nested -f/-F")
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
    n_paths = max(0, args.critical_paths or 0)
    if args.paths_out and not n_paths:
        n_paths = 20
    rep = analyze_design(args.files, tech, args.top, modes=modes, top_k=args.top_k, exceptions=_exceptions(args),
                         fe_opts=_fe(args), calibration=cal, group_paths=not args.all_bits, n_paths=n_paths)
    if args.llm or args.llm_answer:
        from .llm import review

        answer = None
        if args.llm_answer:
            answer = Path(args.llm_answer).read_text(encoding="utf-8")
        else:
            print("  running LLM review ...", file=sys.stderr)
        # the what-if re-analysis reuses the netlists, calibration and user exceptions of `rep`;
        # LLM-proposed exceptions never change rep.estimate (used by --fail-on-violation)
        rep.llm = review(rep, tech, args.files, rep.top, model=args.llm_model, effort=args.llm_effort,
                         apply_exceptions=not args.no_llm_exceptions, top_k=args.top_k, fe_opts=_fe(args),
                         max_impact_pct=args.llm_max_impact, keep_comments=args.llm_keep_comments, answer=answer)
        if args.llm_exceptions_out and not rep.llm.get("error"):
            from .llm import proposals_yaml

            Path(args.llm_exceptions_out).write_text(proposals_yaml(rep.llm), encoding="utf-8")
            print(f"  LLM-proposed exceptions (for review) written to {args.llm_exceptions_out}", file=sys.stderr)
    if args.json:
        Path(args.json).write_text(json.dumps(rep.to_dict(), indent=1, default=str))
    if args.html:
        Path(args.html).write_text(format_html(rep), encoding="utf-8")
    if args.paths_out:
        from .report import critical_paths_csv, format_critical_paths

        po = Path(args.paths_out)
        if po.suffix.lower() == ".json":
            po.write_text(json.dumps(rep.critical_paths, indent=1), encoding="utf-8")
        elif po.suffix.lower() == ".csv":
            po.write_text(critical_paths_csv(rep.critical_paths), encoding="utf-8")
        else:
            po.write_text(format_critical_paths(rep.critical_paths, details=True) + "\n", encoding="utf-8")
    if not args.quiet:
        print(format_text(rep, args.top_k, show_sog=args.show_sog))
        if n_paths:
            from .report import format_critical_paths

            print("-" * 100)
            print(format_critical_paths(rep.critical_paths, details=args.path_details))
        print(f" Total wall time {time.time() - t0:.2f}s" + (f"; JSON: {args.json}" if args.json else "") +
              (f"; HTML: {args.html}" if args.html else ""))
    return 1 if (args.fail_on_violation and rep.estimate["wns_ps"] < 0) else 0


def cmd_assess(args):
    from . import assess as A
    from .analyze import analyze_design
    from .calibrate import Calibration
    from .report import format_html, format_text

    tech = _tech(args)
    modes = tuple(m.strip() for m in args.modes.split(",") if m.strip())
    cal = Calibration.load(args.calib) if args.calib else None
    t0 = time.time()
    rep = analyze_design(args.files, tech, args.top, modes=modes, top_k=args.top_k, exceptions=_exceptions(args),
                         fe_opts=_fe(args), calibration=cal, n_paths=max(1, args.critical_paths))
    facts = A.timing_facts(rep, clock_given=bool(args.clock))
    if not args.quiet:
        print(format_text(rep, args.top_k))
    answer = Path(args.answer).read_text(encoding="utf-8") if args.answer else None
    out = args.out or f"rtlq_assess_{rep.top}"
    res = A.assess(rep, out, agent=args.agent, facts=facts, model=args.model, effort=args.effort,
                   language=args.lang, answer=answer, keep_comments=args.keep_comments, timeout=args.timeout,
                   n_paths=args.critical_paths, apply_exceptions=not args.no_exceptions_whatif,
                   max_improvements=args.max_improvements, log=lambda m: print(m, file=sys.stderr))
    if args.json:
        Path(args.json).write_text(json.dumps(rep.to_dict(), indent=1, default=str))
    if args.html:
        Path(args.html).write_text(format_html(rep), encoding="utf-8")
    print(A.format_text(res))
    print(f" Total wall time {time.time() - t0:.1f}s")
    if res.get("error"):
        return 2
    if args.fail_below and res.get("rating") and \
            A.RATINGS.index(res["rating"]) > A.RATINGS.index(args.fail_below):
        return 1
    return 0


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

    from .calibrate import Calibration

    rep = analyze_design(args.files, _tech(args), args.top, top_k=args.top_k, fe_opts=_fe(args),
                         exceptions=_exceptions(args), calibration=Calibration.load(args.calib) if args.calib else None)
    txt = (build_review_prompt(rep, args.top_k, keep_comments=args.keep_comments) if args.with_prompt else
           build_context(rep, args.top_k, keep_comments=args.keep_comments or not args.strip_comments))
    if args.output:
        Path(args.output).write_text(txt, encoding="utf-8")
        print(f"context written to {args.output} ({len(txt)} chars)")
    else:
        print(txt)
    return 0


def cmd_techgen(args):
    import yaml

    from .liberty import extract_tech

    d = extract_tech(args.liberty, fanout=args.fanout, name=args.name,
                     dont_use=[p for x in (args.dont_use or []) for p in x.split()])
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

    from .calibrate import build_cache, calibrate, load_cache, read_truth, save_cache

    tech = _tech(args)
    modes = tuple(m.strip() for m in args.modes.split(",") if m.strip())
    cached = []
    if args.cache and Path(args.cache).exists() and not args.rebuild:
        cached, _ = load_cache(args.cache)
        print(f" {len(cached)} cached designs read from {args.cache}")
    if not args.truth and not cached:
        raise SystemExit("rtlq calibrate: --truth is required (or an existing --cache)")
    samples = read_truth(args.truth) if args.truth else []
    have = {dc.name for dc in cached if dc.paths}
    todo = [s for s in samples if s.name not in have]
    if todo:
        print(f" analysing {len(todo)} design(s) for '{tech.name}' ...")
        keep = [dc for dc in cached if dc.paths]

        def ckpt(new):
            if args.cache:
                save_cache(keep + new, args.cache, tech)
        new = build_cache(todo, tech, modes, checkpoint=ckpt)
        cached = keep + new
        if args.cache:
            print(f" path vectors cached in {args.cache}")
    caches = cached
    if samples:                             # truth values (and weights) of the CSV win over the cache
        tv = {s.name: s for s in samples}
        caches = [dc for dc in caches if dc.name in tv]
        for dc in caches:
            dc.truth, dc.weight = tv[dc.name].truth, tv[dc.name].weight
    res = calibrate(caches, modes, reg=args.reg, size_ref=tech.wire_ref, build_exp=tech.wire_exp,
                    loo=not args.no_loo)
    res["tech"] = tech.name
    if args.reference:
        res["reference"] = args.reference
    Path(args.output).write_text(json.dumps(res, indent=1))
    print(f" calibration written to {args.output}")
    if args.embed:
        p = Path(args.embed)
        d = yaml.safe_load(p.read_text()) if p.exists() else dict(tech.cfg)
        d["calibration"] = {k: res[k] for k in ("modes", "ensemble_weight_word", "ensemble_leave_one_out",
                                                "n_designs", "classes", "reference") if k in res}
        for m in d["calibration"]["modes"].values():
            m.pop("fitted_in_sample", None)
        p.write_text(yaml.safe_dump(d, sort_keys=False))
        print(f" calibration embedded into {p}")
    return 0


def cmd_opcost(args):
    import json as _json

    from . import opcost as O

    table = O.load(args.table)
    try:
        return _opcost(args, table, O, _json)
    except (ValueError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def _opcost(args, table, O, _json):
    if args.check:
        plan = _json.loads(Path(args.check).read_text(encoding="utf-8"))
        if args.clock:
            plan["clock_ps"] = args.clock
        res = O.check_plan(table, plan, tech=args.tech, fo4=args.fo4, corner=args.corner)
        if args.json:
            Path(args.json).write_text(_json.dumps(res, indent=1), encoding="utf-8")
        print(O.format_check(res))
        return 0 if res["meets"] else 1
    ops = args.ops.split(",") if args.ops else None
    if args.corner:
        O.unit(table, args.tech, corner=args.corner)     # unknown technology / corner -> error
    if args.format == "json":
        print(_json.dumps(table, indent=1))
    elif args.format == "card":
        card = O.timing_card(table, args.clock, args.tech, args.fo4, args.corner, ops)
        print(_json.dumps(card, separators=(",", ":")) if args.compact else _json.dumps(card, indent=1))
    elif args.format == "table":
        print(O.table_markdown(table, ops))
    elif args.format in ("corners", "corners-json"):
        cols = [(o, w) for o in ops for w in (8, 16, 32, 64)] if ops else None
        if args.format == "corners":
            print(O.corners_markdown(table, args.clock, args.tech, cols))
        else:
            print(_json.dumps(O.corner_params(table, args.clock, args.tech, cols), indent=1, ensure_ascii=False))
    else:
        print(O.render_prompt(table, args.clock, args.tech, args.fo4, ops, corner=args.corner))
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
    p.add_argument("--critical-paths", type=int, metavar="N", default=0,
                   help="report the N most critical paths, one per endpoint bit, on the scale of the final "
                        "estimate (like `report_checks -group_path_count N -endpoint_path_count 1`)")
    p.add_argument("--paths-out", metavar="FILE",
                   help="write the --critical-paths report to FILE: .json, .csv, or text with operator details "
                        "(any other extension); N defaults to 20")
    p.add_argument("--path-details", action="store_true",
                   help="with --critical-paths, also print the operators of every path")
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
    p.add_argument("--no-llm-exceptions", action="store_true", help="do not run the what-if STA with LLM-proposed exceptions")
    p.add_argument("--llm-max-impact", type=float, default=25.0,
                   help="flag LLM-proposed exceptions that cut the min period by more than this percent (default 25)")
    p.add_argument("--llm-keep-comments", action="store_true",
                   help="send RTL comments to the LLM (removed by default: a comment is not evidence)")
    p.add_argument("--llm-exceptions-out", help="write the LLM-proposed exceptions to this YAML for human review")
    p.add_argument("--llm-answer", metavar="FILE",
                   help="use the JSON answer of any LLM to `rtlq context --with-prompt` instead of calling the API")
    p.add_argument("--fail-on-violation", action="store_true",
                   help="exit code 1 if the worst slack < 0 (LLM proposals never change it)")
    p.set_defaults(fn=cmd_analyze)

    p = sub.add_parser("assess", help="analyse, then have an AI agent assess the design from the report and the "
                                      "RTL and say where to improve it (Claude Code, Codex, Claude API or any LLM)")
    _common(p)
    p.add_argument("--agent", default="claude", choices=["claude", "codex", "api", "prompt"],
                   help="claude: Claude Code CLI; codex: OpenAI Codex CLI (both read-only in the bundle); api: Claude "
                        "API (ANTHROPIC_API_KEY); prompt: only write the bundle + PROMPT.md for any LLM (default claude)")
    p.add_argument("-o", "--out", metavar="DIR", help="bundle / result directory (default rtlq_assess_<top>)")
    p.add_argument("--lang", default="en", help="language of the assessment text: en, vi, ... or a language name")
    p.add_argument("--model", help="model for the agent (default: the agent's default; api: RTLQ_LLM_MODEL)")
    p.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], help="reasoning effort")
    p.add_argument("--answer", metavar="FILE", help="assessment JSON from any LLM (after --agent prompt): no call")
    p.add_argument("--keep-comments", action="store_true", help="keep RTL comments in the bundle (removed by default)")
    p.add_argument("--timeout", type=int, default=1800, help="seconds the agent may take (default 1800)")
    p.add_argument("--max-improvements", type=int, default=8, help="most RTL improvements to ask for (default 8)")
    p.add_argument("--no-exceptions-whatif", action="store_true",
                   help="do not run the what-if STA with the agent's false / multicycle proposals")
    p.add_argument("--fail-below", choices=["good", "acceptable", "needs_improvement"],
                   help="exit code 1 when the rating is worse than this (quality gate)")
    p.add_argument("--modes", default="word,sog")
    p.add_argument("--top-k", type=int, default=8, help="paths given to the agent with a path_id (default 8)")
    p.add_argument("--critical-paths", type=int, default=100, metavar="N",
                   help="endpoint bits listed in critical_paths.txt (default 100)")
    p.add_argument("--false-path", action="append", help="FROM:TO signal patterns (glob)")
    p.add_argument("--multicycle", action="append", help="FROM:TO:N")
    p.add_argument("--disable", action="append")
    p.add_argument("--exceptions", help="YAML with false_paths / multicycle / disable lists")
    p.add_argument("--json")
    p.add_argument("--html")
    p.add_argument("--quiet", action="store_true", help="do not print the timing report")
    p.set_defaults(fn=cmd_assess)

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
    p.add_argument("--keep-comments", action="store_true", help="keep RTL comments with --with-prompt")
    p.add_argument("--strip-comments", action="store_true", help="remove RTL comments from the plain context")
    p.add_argument("--false-path", action="append")
    p.add_argument("--multicycle", action="append")
    p.add_argument("--disable", action="append")
    p.add_argument("--exceptions")
    p.set_defaults(fn=cmd_context)

    p = sub.add_parser("techgen", help="derive a tech file (gate delays) from a Liberty .lib")
    p.add_argument("--liberty", required=True, help="Liberty .lib (ASIC standard cells)")
    p.add_argument("-o", "--output")
    p.add_argument("--name")
    p.add_argument("--fanout", type=float, default=3.0, help="load (in FO-k) at which delays are taken")
    p.add_argument("--dont-use", action="append", metavar="GLOB",
                   help="cells the synthesis flow may not use (repeatable, or space-separated globs)")
    p.add_argument("--clock", type=float)
    p.add_argument("--cpus", type=int, default=None)
    p.set_defaults(fn=cmd_techgen)

    p = sub.add_parser("calibrate", help="fit model factors to ground-truth timing (CSV: name,files,top,period_ps)")
    p.add_argument("--truth", help="CSV name,files,top,period_ps[,incdirs,defines,weight] (or JSON)")
    p.add_argument("--tech", default="nangate45")
    p.add_argument("-o", "--output", default="calibration.json")
    p.add_argument("--modes", default="word,sog")
    p.add_argument("--reg", type=float, default=0.01, help="ridge regularisation towards factor 1.0")
    p.add_argument("--embed", help="write the fitted calibration into this tech YAML")
    p.add_argument("--ignore-io", action="store_true",
                   help="register-to-register paths only (when the reference times reg->reg paths)")
    p.add_argument("--cache", help="JSON file of path vectors: written after the analysis, read back on later "
                                   "runs (re-fit with other truth values / weights without re-analysing)")
    p.add_argument("--rebuild", action="store_true", help="re-analyse the designs even if --cache exists")
    p.add_argument("--no-loo", action="store_true", help="skip the leave-one-out evaluation")
    p.add_argument("--reference", help="text describing the reference flow, stored with the calibration")
    p.add_argument("--cpus", type=int, default=None)
    p.set_defaults(fn=cmd_calibrate, clock=None, arch=None, gate=None)

    p = sub.add_parser("opcost", help="operator delay costs in FO4 for LLM RTL generation: prompt block, "
                       "stage budget, check of a timing plan")
    p.add_argument("--clock", type=float, help="target clock period (ps): adds the logic budget per stage")
    p.add_argument("--tech", help="technology for the FO4 delay (nangate45, sky130hd, asap7 or a tech file)")
    p.add_argument("--corner", help="PVT corner of the technology (e.g. ss_100C_1v60, rvt_tt, slow); "
                   "default: the nominal one. --format card without --clock lists them")
    p.add_argument("--fo4", type=float, help="FO4 delay in ps (instead of --tech)")
    p.add_argument("--format", choices=["prompt", "card", "table", "corners", "corners-json", "json"],
                   default="prompt",
                   help="prompt: Markdown block for an RTL-generation prompt (default); card: compact JSON "
                        "input for an RTL generation agent; table: Markdown table; corners / corners-json: "
                        "the parameters of every corner (FO4, ps per unit, register overhead, operator "
                        "delays in ps, Fmax; --tech for one technology, --clock adds the stage budget); "
                        "json: the full data")
    p.add_argument("--compact", action="store_true", help="--format card on one line (fewest tokens)")
    p.add_argument("--ops", help="comma-separated operators to list (default: all)")
    p.add_argument("--check", metavar="PLAN.json", help="check a timing plan (prompts/timing_plan_schema.json); "
                   "exit code 1 when a stage is over budget")
    p.add_argument("--json", help="write the check result as JSON")
    p.add_argument("--table", help="another cost table (default: the built-in op_costs.json)")
    p.set_defaults(fn=cmd_opcost)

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
