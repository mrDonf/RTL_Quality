"""LLM review agent: reads a finished rtlphys run, looks at the RTL, and proposes RTL changes.

"The tool measures, the LLM explains and proposes, the tool checks":
  * every number the model sees comes from the flow (result.json);
  * the model reads RTL through tools (read_rtl / find_in_rtl), never the whole design at once;
  * with --allow-runs it can quantify an idea by re-running the flow on a *patched copy* of the
    RTL (evaluate_rtl_change) or on another floorplan (whatif_floorplan); the user's files are
    never modified;
  * the answer is a JSON object (schema below): findings with RTL locations and evidence,
    suggestions with before/after sketches, and whether each one was checked by a run.

Claude API (Messages API + SDK tool runner).  Credentials: ANTHROPIC_API_KEY or `ant auth login`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_MODEL = os.environ.get("RTLPHYS_LLM_MODEL", "claude-opus-5-5")

SYSTEM = """You are a senior ASIC RTL designer reviewing the physical-aware timing and congestion
estimate of an RTL design.  The estimate comes from a deterministic flow: Yosys builds a
bit-level operator graph (no technology mapping), every gate is bound to a standard cell of the
target technology, DREAMPlace places it, OpenROAD repairs slew/fanout, OpenSTA times it with
placement parasitics, and DREAMPlace's RUDY kernel measures routing demand.  The same placement
is also timed with zero wire RC, so every path has a cell part and a wire part.  A calibration
turns the measured minimum period into a prediction for a synthesised, placed and routed block.

Rules:
- Every number you state must come from the report or a tool result.  Do not invent delays.
- Cite RTL as file:line and read the code (read_rtl) before you describe it.
- Reason in ASIC standard cells (INV, NAND/NOR, AOI/OAI, XOR, MUX, full adders, flip-flops,
  parallel-prefix adders, Booth/Wallace multipliers).  Never use FPGA structures (LUT, carry
  chain, DSP) as a reference.
- Separate logic-depth problems (cell delay dominates) from wire problems (large wire part,
  long span: a register far from its logic, a high-fanout net, a wide mux crossing the block)
  and from congestion (dense wiring: wide muxes/crossbars, shifters, all-to-all logic).
- Propose RTL changes, never rewrite the design: show short before/after sketches of the lines
  to change (pipelining, retiming a register toward its logic, splitting a wide mux, one-hot
  instead of binary decode, replicating a high-fanout register, restructuring an adder chain,
  moving logic out of the critical cone, resource un-sharing, ...).  State the expected effect
  and the cost (latency, area, power, verification).
- If a check tool is available, check your most promising ideas with it and report the
  measured delta; mark unchecked ideas as unverified.
- Say what the estimate cannot know (false/multicycle paths, macros, clock tree, IO timing).
"""

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["summary", "verdict", "findings", "suggestions", "limits"],
    "properties": {
        "summary": {"type": "string"},
        "verdict": {
            "type": "object", "additionalProperties": False,
            "required": ["timing", "congestion", "main_bottleneck"],
            "properties": {
                "timing": {"type": "string", "enum": ["meets", "marginal", "fails"]},
                "congestion": {"type": "string", "enum": ["low", "moderate", "high"]},
                "main_bottleneck": {"type": "string", "enum": ["logic_depth", "wires", "congestion",
                                                               "constraints", "none"]},
            },
        },
        "findings": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["id", "category", "severity", "locations", "evidence", "explanation"],
                "properties": {
                    "id": {"type": "string"},
                    "category": {"type": "string", "enum": ["timing_logic", "timing_wire", "congestion",
                                                            "fanout", "structure", "constraints"]},
                    "severity": {"type": "string", "enum": ["high", "medium", "low"]},
                    "locations": {"type": "array", "items": {"type": "string"}},
                    "evidence": {"type": "string"},
                    "explanation": {"type": "string"},
                },
            },
        },
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["finding_id", "location", "technique", "description", "before", "after",
                             "expected_effect", "cost", "checked", "measured"],
                "properties": {
                    "finding_id": {"type": "string"},
                    "location": {"type": "string"},
                    "technique": {"type": "string"},
                    "description": {"type": "string"},
                    "before": {"type": "string"},
                    "after": {"type": "string"},
                    "expected_effect": {"type": "string"},
                    "cost": {"type": "string"},
                    "checked": {"type": "boolean"},
                    "measured": {"type": "string"},
                },
            },
        },
        "limits": {"type": "array", "items": {"type": "string"}},
    },
}


# ----------------------------------------------------------------------------- paths
def local_path(p: str) -> str:
    """Paths in result.json are Linux paths; on Windows map /mnt/c/... and /home/... back."""
    if os.name != "nt":
        return p
    m = re.match(r"^/mnt/([a-zA-Z])/(.*)$", p)
    if m:
        return f"{m.group(1).upper()}:\\" + m.group(2).replace("/", "\\")
    if p.startswith("/"):
        distro = os.environ.get("RTLPHYS_WSL_DISTRO", "Ubuntu")
        return f"\\\\wsl.localhost\\{distro}" + p.replace("/", "\\")
    return p


def load_result(path: Path) -> dict:
    path = Path(path)
    if path.is_dir():
        path = path / "result.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _src_split(src: str) -> tuple[str, int]:
    f, _, line = src.rpartition(":")
    return f, int(line) if line.isdigit() else 0


def snippet(src: str, ctx: int = 3) -> str:
    f, line = _src_split(src)
    try:
        lines = Path(local_path(f)).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    a, b = max(1, line - ctx), min(len(lines), line + ctx)
    return "\n".join(f"{i:5d}{'>' if i == line else ' '} {lines[i - 1]}" for i in range(a, b + 1))


# ----------------------------------------------------------------------------- context
def build_context(r: dict, npaths: int = 8, nlines: int = 12) -> str:
    u = r.get("time_unit", "ps")
    L = [f"# Design {r['design']} on {r['platform']} ({r['corner']} corner), times in {u}", ""]
    pr = r.get("prediction", {})
    for clk, c in pr.get("clocks", {}).items():
        L.append(f"Predicted minimum period for {clk}: {c['period_min']} {u} (Fmax {c['fmax_mhz']} MHz); "
                 f"logic {c['cell_part']} + wires {c['wire_part']} ({100 * (c['wire_share'] or 0):.0f}% wires); "
                 f"{'calibrated' if pr.get('calibrated') else 'uncalibrated'} {pr.get('view', '').upper()} view.")
    t, nw = r.get("timing", {}), r.get("timing_nowire", {})
    L.append(f"Measured on the placed netlist: WNS {t.get('wns')} TNS {t.get('tns')}; with zero wire RC: "
             f"WNS {nw.get('wns')} TNS {nw.get('tns')}.")
    n, fp = r.get("netlist", {}), r.get("floorplan", {})
    d = fp.get("die_um", [0, 0, 0, 0])
    L.append(f"Netlist: {n.get('cells')} cells, {n.get('flops')} flops, {n.get('area_um2')} um2; die "
             f"{d[2] - d[0]:.1f} x {d[3] - d[1]:.1f} um, utilization {fp.get('final_utilization')}; "
             f"repair added {fp.get('repair_buffers')} buffers.")
    c = r.get("congestion", {})
    if c:
        L.append(f"Congestion (RUDY demand/capacity per bin): mean {c['mean']}, p95 {c['p95']}, max {c['max']}, "
                 f"overflowing bins {c['overflow_bins']} ({c['overflow_bins_pct']}%), classified {c['kind']}.")
    L += ["", "## Critical paths (setup, worst first)", ""]
    for i, p in enumerate(r.get("paths", [])[:npaths]):
        L.append(f"[{i}] slack {p['slack']} | cell {p['cell_delay']} | wire RC {p['wire_delay']} | wire impact "
                 f"{p['wire_impact']} | {p['levels']} levels | span {p['span_um']} um | "
                 f"{p['startpoint']} -> {p['endpoint']}")
        if p.get("rtl_lines"):
            L.append("    RTL: " + " > ".join(p["rtl_lines"][:12]))
    if r.get("congestion_rtl"):
        L += ["", "## RTL lines with the most cells in congested bins", ""]
        for x in r["congestion_rtl"][:nlines]:
            L.append(f"{x['src_full']}: {x['cells_in_hotspots']} cells in hotspots "
                     f"({100 * x['share']:.0f}% of the line's cells)")
    L += ["", "## RTL lines on critical paths", ""]
    for x in r.get("rtl_lines", [])[:nlines]:
        L.append(f"{x['src_full']}: worst slack {x['worst_slack']}, max wire impact {x['max_wire_impact']}, "
                 f"{x['cells']} cells")
    # a few code excerpts so the first turn already has context
    seen, ex = set(), []
    for x in (r.get("rtl_lines", [])[:4] + r.get("congestion_rtl", [])[:3]):
        s = x["src_full"]
        if s in seen:
            continue
        seen.add(s)
        sn = snippet(s)
        if sn:
            ex.append(f"### {s}\n```\n{sn}\n```")
    if ex:
        L += ["", "## Code excerpts", ""] + ex
    return "\n".join(L)


def export_prompt(result_path: Path) -> str:
    r = load_result(result_path)
    return ("# Instructions\n\n" + SYSTEM + "\n\n" + build_context(r) +
            "\n\n# Task\n\nReview this design and answer with one JSON object that validates against:\n\n```json\n"
            + json.dumps(SCHEMA, indent=1) + "\n```\n")


# ----------------------------------------------------------------------------- tools
class Toolbox:
    def __init__(self, result_path: Path, allow_runs: bool, max_runs: int, log=print):
        self.result_path = Path(result_path)
        self.r = load_result(result_path)
        self.allow_runs = allow_runs
        self.max_runs = max_runs
        self.runs = []
        self.log = log
        rtl = self.r.get("rtl", {})
        self.files = [local_path(f) for f in rtl.get("files", [])]
        self.dirs = {str(Path(f).parent) for f in self.files} | {local_path(d) for d in rtl.get("include_dirs", [])}

    def _allowed(self, f: str) -> Path | None:
        p = Path(local_path(f))
        if not p.is_absolute():
            for cand in self.files:
                if Path(cand).name == p.name or cand.endswith(str(p).replace("\\", "/")):
                    p = Path(cand)
                    break
        try:
            rp = p.resolve()
        except OSError:
            return None
        if str(rp) in {str(Path(x).resolve()) for x in self.files} or any(
                str(rp).startswith(str(Path(d).resolve())) for d in self.dirs):
            return rp if rp.exists() else None
        return None

    # -- read-only tools
    def read_rtl(self, file: str, start_line: int, end_line: int) -> str:
        p = self._allowed(file)
        if not p:
            return f"error: {file} is not one of the design's RTL files"
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        a, b = max(1, int(start_line)), min(len(lines), int(end_line), int(start_line) + 400)
        return "\n".join(f"{i:5d}  {lines[i - 1]}" for i in range(a, b + 1)) or "(empty range)"

    def list_rtl_files(self) -> str:
        out = []
        for f in self.files:
            try:
                n = sum(1 for _ in open(f, encoding="utf-8", errors="replace"))
            except OSError:
                n = -1
            out.append(f"{f} ({n} lines)")
        return "\n".join(out)

    def find_in_rtl(self, pattern: str, max_hits: int = 40) -> str:
        try:
            rx = re.compile(pattern)
        except re.error as e:
            return f"error: bad regex: {e}"
        hits = []
        for f in self.files:
            try:
                for i, line in enumerate(open(f, encoding="utf-8", errors="replace"), 1):
                    if rx.search(line):
                        hits.append(f"{f}:{i}: {line.rstrip()}")
                        if len(hits) >= max_hits:
                            return "\n".join(hits) + "\n(truncated)"
            except OSError:
                continue
        return "\n".join(hits) or "no match"

    def get_path(self, index: int) -> str:
        ps = self.r.get("paths", [])
        if not 0 <= index < len(ps):
            return f"error: {len(ps)} paths available"
        p = dict(ps[index])
        p["stages"] = [{k: v for k, v in s.items()} for s in p.get("stages", [])]
        return json.dumps(p, indent=0)

    def list_paths(self, offset: int = 0, limit: int = 20) -> str:
        ps = self.r.get("paths", [])[offset:offset + limit]
        return json.dumps([{k: p[k] for k in ("slack", "cell_delay", "wire_delay", "wire_impact", "levels",
                                               "span_um", "startpoint", "endpoint", "rtl_lines")}
                           for p in ps], indent=0)

    def get_congestion(self, top: int = 15) -> str:
        bins = self.r.get("congestion_bins", {})
        rows = sorted(bins.items(), key=lambda kv: -kv[1]["util"])[:top]
        return json.dumps({"summary": self.r.get("congestion", {}),
                           "hot_bins": [{"bin": k, **v} for k, v in rows],
                           "lines": self.r.get("congestion_rtl", [])[:20]}, indent=0)

    # -- checking tools (re-run the flow)
    def _rerun(self, tag: str, rtl_files: list[str], include_dirs: list[str], extra: dict) -> dict:
        if not self.allow_runs:
            return {"error": "re-running the flow is disabled (start the review with --allow-runs)"}
        if len(self.runs) >= self.max_runs:
            return {"error": f"run budget exhausted ({self.max_runs})"}
        r = self.r
        out_dir = Path(local_path(r["out_dir"])) / "variants" / tag
        o = dict(r.get("options", {}))
        o.update(extra)
        args = ["run", *rtl_files, "--top", r["rtl"]["top"], "--platform", r["platform"],
                "--corner", r["corner"], "--netlist", ",".join(v.get("spec", v["view"]) for v in r["views"]) if r.get("views") else r["netlist"]["mapper"],
                "--sdc", local_path(r["out_dir"].rstrip("/") + "/constraints.sdc"),
                "--util", str(o["utilization"]), "--ar", str(o["aspect_ratio"]),
                "--placer", o.get("placer", "dreamplace"), "--repair", str(o.get("repair", "design")),
                "-o", str(out_dir), "--json"]
        if o.get("mode") in ("congestion", "rank", "fmax"):
            args += ["--mode", o["mode"]]           # same preset (and label) as the original run
        for d in include_dirs:
            args += ["-I", d]
        for k, v in r["rtl"].get("defines", {}).items():
            args += ["-D", f"{k}={v}" if v else k]
        pkg_parent = Path(__file__).resolve().parent.parent
        cmd = [sys.executable, str(Path(__file__).resolve().parent / "__main__.py"), *args]
        self.log(f"  [agent] re-running the flow: {tag}")
        t0 = time.time()
        p = subprocess.run(cmd, capture_output=True, text=True, cwd=str(pkg_parent),
                           env={**os.environ, "PYTHONPATH": str(pkg_parent)})
        if p.returncode != 0:
            return {"error": "flow failed", "log": p.stderr[-2000:]}
        new = json.loads(p.stdout[p.stdout.index("{"):p.stdout.rindex("}") + 1])
        self.runs.append(tag)

        def per(res):
            c = next(iter(res.get("prediction", {}).get("clocks", {}).values()), {})
            return c.get("period_min")
        b, a = per(r), per(new)
        cb, ca = r.get("congestion", {}), new.get("congestion", {})
        return {"run": tag, "seconds": round(time.time() - t0, 1),
                "predicted_period": {"before": b, "after": a,
                                     "delta_pct": round(100 * (a / b - 1), 2) if a and b else None},
                "wns": {"before": r["timing"].get("wns"), "after": new["timing"].get("wns")},
                "tns": {"before": r["timing"].get("tns"), "after": new["timing"].get("tns")},
                "cells": {"before": r["netlist"]["cells"], "after": new["netlist"]["cells"]},
                "congestion_max": {"before": cb.get("max"), "after": ca.get("max")},
                "congestion_overflow_pct": {"before": cb.get("overflow_bins_pct"), "after": ca.get("overflow_bins_pct")},
                "worst_path_after": {k: new["paths"][0][k] for k in ("slack", "startpoint", "endpoint", "rtl_lines")}
                if new.get("paths") else None}

    def evaluate_rtl_change(self, file: str, old_text: str, new_text: str, label: str) -> str:
        if not self.allow_runs:
            return json.dumps({"error": "re-running the flow is disabled (start the review with --allow-runs)"})
        p = self._allowed(file)
        if not p:
            return json.dumps({"error": f"{file} is not one of the design's RTL files"})
        text = p.read_text(encoding="utf-8", errors="replace")
        if text.count(old_text) != 1:
            return json.dumps({"error": f"old_text must occur exactly once in {p.name} "
                                        f"(found {text.count(old_text)})"})
        tag = re.sub(r"[^A-Za-z0-9_-]+", "_", label)[:40] or f"v{len(self.runs) + 1}"
        vdir = Path(local_path(self.r["out_dir"])) / "variants" / tag / "rtl"
        if vdir.exists():
            shutil.rmtree(vdir)
        vdir.mkdir(parents=True)
        # copy every RTL file (and include dirs) so relative includes keep working
        mapping = {}
        for f in self.files:
            dst = vdir / Path(f).name
            shutil.copyfile(f, dst)
            mapping[str(Path(f).resolve())] = str(dst)
        (vdir / p.name).write_text(text.replace(old_text, new_text), encoding="utf-8")
        inc = [str(vdir)] + [local_path(d) for d in self.r["rtl"].get("include_dirs", [])]
        res = self._rerun(tag, [mapping[str(Path(f).resolve())] for f in self.files], inc, {})
        return json.dumps(res)

    def whatif_floorplan(self, utilization: float, aspect_ratio: float) -> str:
        tag = f"fp_u{int(utilization * 100)}_ar{aspect_ratio:g}"
        return json.dumps(self._rerun(tag, self.files, [local_path(d) for d in self.r["rtl"].get("include_dirs", [])],
                                      {"utilization": utilization, "aspect_ratio": aspect_ratio}))


def _tools(tb: Toolbox):
    from anthropic import beta_tool

    @beta_tool
    def list_rtl_files() -> str:
        """List the RTL source files of the design with their line counts."""
        return tb.list_rtl_files()

    @beta_tool
    def read_rtl(file: str, start_line: int, end_line: int) -> str:
        """Read numbered lines of an RTL file of the design (at most 400 lines per call).

        Args:
            file: path or file name of one of the design's RTL files (as cited in the report).
            start_line: first line (1-based).
            end_line: last line (inclusive).
        """
        return tb.read_rtl(file, start_line, end_line)

    @beta_tool
    def find_in_rtl(pattern: str) -> str:
        """Search the design's RTL files with a Python regular expression; returns file:line: text.

        Args:
            pattern: regular expression, e.g. a signal name or 'always_ff'.
        """
        return tb.find_in_rtl(pattern)

    @beta_tool
    def list_paths(offset: int = 0, limit: int = 20) -> str:
        """List reported setup paths (worst first): slack, cell delay, wire RC delay, wire impact,
        logic levels, span on the die (um), start/end points and the RTL lines they cross.

        Args:
            offset: first path index.
            limit: number of paths.
        """
        return tb.list_paths(offset, limit)

    @beta_tool
    def get_path(index: int) -> str:
        """Stage-by-stage detail of one path: cell, net, arrival time, die position, RTL line.

        Args:
            index: path index from list_paths.
        """
        return tb.get_path(index)

    @beta_tool
    def get_congestion(top: int = 15) -> str:
        """Congestion summary, the hottest bins with the RTL lines of the cells inside them,
        and the RTL lines with the most cells in congested bins.

        Args:
            top: number of hottest bins.
        """
        return tb.get_congestion(top)

    tools = [list_rtl_files, read_rtl, find_in_rtl, list_paths, get_path, get_congestion]
    if tb.allow_runs:
        @beta_tool
        def evaluate_rtl_change(file: str, old_text: str, new_text: str, label: str) -> str:
            """Check an RTL change: apply it to a copy of the design (the user's files are not
            touched), re-run the whole flow and return the predicted period, WNS/TNS, cell count
            and congestion before and after.  Takes about as long as the original run; the number
            of runs is limited.  The change must keep the design synthesisable and its interface.

            Args:
                file: RTL file to change.
                old_text: exact text to replace (must occur once in the file).
                new_text: replacement text.
                label: short name of the experiment, e.g. 'pipeline_addr_mux'.
            """
            return tb.evaluate_rtl_change(file, old_text, new_text, label)

        @beta_tool
        def whatif_floorplan(utilization: float, aspect_ratio: float) -> str:
            """Re-run the flow with another core utilization / aspect ratio to tell floorplan-induced
            congestion or wire delay from logic-induced.  Counts against the run budget.

            Args:
                utilization: core utilization, 0.3 to 0.85.
                aspect_ratio: core height / width, 0.5 to 2.
            """
            return tb.whatif_floorplan(utilization, aspect_ratio)

        tools += [evaluate_rtl_change, whatif_floorplan]
    return tools


# ----------------------------------------------------------------------------- run
def review(result_path: Path, model: str | None = None, effort: str = "high", allow_runs: bool = False,
           max_runs: int = 3, log=print, max_iterations: int = 40) -> dict:
    try:
        import anthropic
    except ImportError as exc:
        raise RuntimeError("the 'anthropic' package is required (pip install anthropic)") from exc
    tb = Toolbox(result_path, allow_runs, max_runs, log)
    model = model or DEFAULT_MODEL
    client = anthropic.Anthropic()
    task = ("Review this design.  Find what limits its clock frequency and its routability, look at the "
            "RTL behind it with the tools, and propose concrete RTL changes."
            + (f"  You may check up to {max_runs} ideas with evaluate_rtl_change / whatif_floorplan."
               if allow_runs else "  Re-running the flow is not available in this session: mark every "
                                  "suggestion as unchecked.")
            + "\n\n" + build_context(tb.r))
    t0 = time.time()
    try:
        runner = client.beta.messages.tool_runner(
            model=model,
            max_tokens=16000,
            max_iterations=max_iterations,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            thinking={"type": "adaptive"},
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}},
            system=SYSTEM,
            tools=_tools(tb),
            messages=[{"role": "user", "content": task}],
        )
        final = None
        usage = {"input_tokens": 0, "output_tokens": 0}
        for msg in runner:
            final = msg
            usage["input_tokens"] += msg.usage.input_tokens
            usage["output_tokens"] += msg.usage.output_tokens
            for b in msg.content:
                if b.type == "tool_use":
                    log(f"  [agent] {b.name}({json.dumps(b.input)[:120]})")
    except anthropic.AuthenticationError as exc:
        raise RuntimeError("Claude API authentication failed: set ANTHROPIC_API_KEY or run `ant auth login`") from exc
    except anthropic.RateLimitError as exc:
        raise RuntimeError("Claude API rate limit reached; retry later") from exc
    except anthropic.APIStatusError as exc:
        raise RuntimeError(f"Claude API error {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        raise RuntimeError("could not reach the Claude API (network)") from exc
    if final is None:
        raise RuntimeError("no answer from the model")
    if final.stop_reason == "refusal":
        cat = getattr(getattr(final, "stop_details", None), "category", None)
        raise RuntimeError(f"the model declined the request (category: {cat})")
    if final.stop_reason == "max_tokens":
        raise RuntimeError("LLM output truncated (max_tokens)")
    text = next((b.text for b in final.content if b.type == "text"), "")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"the model did not return the expected JSON (stop: {final.stop_reason})") from exc
    data["_meta"] = {"model": getattr(final, "model", model), "effort": effort, "runs": tb.runs,
                     "seconds": round(time.time() - t0, 1), **usage,
                     "advisory": "LLM suggestions are proposals: the estimate is unchanged; checked ones "
                                 "were measured on a patched copy of the RTL."}
    return data


def format_review(d: dict) -> str:
    L = [d.get("summary", ""), ""]
    v = d.get("verdict", {})
    L.append(f"verdict: timing {v.get('timing')}, congestion {v.get('congestion')}, "
             f"main bottleneck {v.get('main_bottleneck')}")
    L.append("")
    for f in d.get("findings", []):
        L.append(f"[{f['id']}] {f['severity'].upper()} {f['category']}  {', '.join(f['locations'][:4])}")
        L.append(f"    {f['explanation']}")
        L.append(f"    evidence: {f['evidence']}")
    L.append("")
    for s in d.get("suggestions", []):
        L.append(f"-> {s['location']}  {s['technique']}  ({'checked: ' + s['measured'] if s['checked'] else 'unchecked'})")
        L.append(f"   {s['description']}")
        L.append(f"   expected: {s['expected_effect']}   cost: {s['cost']}")
    if d.get("limits"):
        L += ["", "limits: " + "; ".join(d["limits"])]
    return "\n".join(L)
