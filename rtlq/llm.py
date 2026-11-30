"""LLM reasoning layer (Claude).

Division of labour ("LLM proposes, tool verifies"):
  * the deterministic estimator produces all numbers (arrival times, paths, slack);
  * the LLM reads the RTL + the top-K paths and contributes what static structural
    analysis cannot know: functional false paths / multicycle paths, semantic
    caveats of the delay model, RTL-level optimisation ideas, code-quality issues;
  * LLM verdicts are turned into timing exceptions and RE-ANALYSED by the tool, and
    any numeric adjustment is bounded (+/-30%) and reported separately.
  * `optimize` closes the loop (RTLRewriter / VeriPPA style) but uses this fast
    estimator instead of synthesis as the feedback oracle, plus a random-simulation
    equivalence check with Icarus Verilog.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from string import Template

DEFAULT_MODEL = os.environ.get("RTLQ_LLM_MODEL", "claude-opus-5-5")

PROMPTS_DIR = Path(__file__).parent / "prompts"


def load_prompt(name: str) -> str:
    """Return a prompt file: ``$RTLQ_PROMPTS_DIR/<name>`` if it exists, else the packaged
    ``rtlq/prompts/<name>``.  See rtlq/prompts/README.md for the list of files."""
    user_dir = os.environ.get("RTLQ_PROMPTS_DIR")
    if user_dir and (Path(user_dir) / name).is_file():
        return (Path(user_dir) / name).read_text(encoding="utf-8")
    return (PROMPTS_DIR / name).read_text(encoding="utf-8")


def load_schema(name: str) -> dict:
    return json.loads(load_prompt(name))


# ------------------------------------------------------------------ context
def build_context(rep, top_k: int = 5, max_source_chars: int = 150_000) -> str:
    est = rep.estimate
    w = rep.results.get("word")
    s = rep.results.get("sog")
    base = w or s
    L = ["# Design under review", f"- top module: `{rep.top}`",
         f"- technology: {rep.tech['name']} (gate delays ps: " +
         ", ".join(f"{k}={v}" for k, v in list(rep.tech['gates_ps'].items())[:10]) +
         f"; clk->q {rep.tech['clk_to_q']:.0f}, setup {rep.tech['setup']:.0f})",
         f"- clock period constraint: {est['clock_period_ps']:.0f} ps",
         f"- estimated minimum clock period: {est['nominal_min_period_ps']:.0f} ps ({est.get('model')}); "
         f"slack {est['wns_ps']:+.0f} ps"]
    if w and s:
        L.append(f"- cross-check: word-level operator model {w.min_period:.0f} ps vs bit-level SOG model "
                 f"{s.min_period:.0f} ps")
    if base:
        L.append(f"- endpoints: {base.n_endpoints}, violating: {base.n_violating}; clocks: {', '.join(base.domains)}")
        if base.warnings:
            L.append("- tool warnings: " + "; ".join(base.warnings[:10]))
        L.append("\n# Top critical paths (one per endpoint register/port)")
        for p in base.paths[:top_k]:
            L.append(f"\n## path_id {p.rank}: {p.startpoint_group} ({p.startpoint}) -> {p.endpoint_group} "
                     f"({p.endpoint})\narrival {p.arrival:.0f} ps, required {p.required:.0f} ps, slack {p.slack:+.0f} ps, "
                     f"~{p.gate_levels:.0f} gate levels")
            L.append("| delay ps | arrival ps | operator | RTL | drives |\n|---:|---:|---|---|---|")
            L.append(f"| {p.start_arrival:.0f} | {p.start_arrival:.0f} | launch {p.startpoint_kind} | | {p.startpoint} |")
            for st in p.steps:
                L.append(f"| {st.delay:.0f} | {st.arrival:.0f} | {st.desc} | {', '.join(st.src)} | {st.to_sig} |")
    L.append("\n# Model notes\n- Delays are analytical operator models (prefix adders, Booth/Wallace multipliers, "
             "balanced AND/OR/XOR trees, AND-OR priority muxes) scaled by per-class calibration factors.\n"
             "- The tool cannot know functional false/multicycle paths, input/output constraints or reset sequencing.")
    L.append("\n# RTL source (line-numbered)")
    total = sum(len(t) for t in rep.sources.values())
    for f, text in rep.sources.items():
        lines = text.splitlines()
        if total <= max_source_chars:
            keep = range(1, len(lines) + 1)
            note = ""
        else:
            wanted = set()
            for p in (base.paths if base else []):
                for st in p.steps:
                    for sref in st.src:
                        m = re.match(r"(.+):(\d+)", sref)
                        if m and Path(f).name == m.group(1):
                            ln = int(m.group(2))
                            wanted |= set(range(max(1, ln - 8), ln + 9))
            keep = sorted(x for x in wanted if x <= len(lines))
            note = " (excerpt around critical-path lines; file too large to include fully)"
        L.append(f"\n## {Path(f).name}{note}\n```verilog")
        for i in keep:
            L.append(f"{i:5d}| {lines[i - 1]}")
        L.append("```")
    return "\n".join(L)


def build_review_prompt(rep, top_k: int = 5) -> str:
    """Self-contained review prompt (instructions + timing context + answer schema) for use with
    any chat LLM or coding agent, without the API layer (`rtlq context --with-prompt`)."""
    schema = json.dumps(load_schema("review_schema.json"), indent=1)
    return ("# Instructions\n\n" + load_prompt("review_system.md").strip() + "\n\n" + build_context(rep, top_k) +
            "\n\n# Task\n\n" + load_prompt("review_user.md").strip() +
            "\nAnswer with one JSON object that validates against this JSON Schema:\n\n```json\n" + schema + "\n```\n")


# --------------------------------------------------------------- API calls
def _call(system: str, user: str, schema: dict, model: str, effort: str, max_tokens: int = 64000) -> tuple[dict, dict]:
    try:
        import anthropic
    except ImportError as exc:
        raise RuntimeError("the 'anthropic' package is required for LLM features (pip install anthropic)") from exc
    client = anthropic.Anthropic()
    try:
        with client.beta.messages.stream(
            model=model,
            max_tokens=max_tokens,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            thinking={"type": "adaptive"},
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            system=system,
            messages=[{"role": "user", "content": user}],
        ) as stream:
            msg = stream.get_final_message()
    except anthropic.AuthenticationError as exc:
        raise RuntimeError("Claude API authentication failed: set ANTHROPIC_API_KEY or run `ant auth login`") from exc
    except anthropic.RateLimitError as exc:
        raise RuntimeError("Claude API rate limit reached; retry later") from exc
    except anthropic.APIStatusError as exc:
        raise RuntimeError(f"Claude API error {exc.status_code}: {exc.message}") from exc
    except anthropic.APIConnectionError as exc:
        raise RuntimeError("could not reach the Claude API (network)") from exc
    if msg.stop_reason == "refusal":
        cat = getattr(getattr(msg, "stop_details", None), "category", None)
        raise RuntimeError(f"the model declined the request (category: {cat})")
    if msg.stop_reason == "max_tokens":
        raise RuntimeError("LLM output truncated (max_tokens)")
    text = next((b.text for b in msg.content if b.type == "text"), "")
    data = json.loads(text)
    usage = {"input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens,
             "model": getattr(msg, "model", model), "request_id": getattr(msg, "_request_id", None)}
    return data, usage


def review(rep, tech, files, top, model: str = DEFAULT_MODEL, effort: str = "high", apply_exceptions: bool = True,
           min_confidence: float = 0.8, top_k: int = 5, fe_opts=None) -> dict:
    """LLM review + tool re-analysis of LLM-proposed timing exceptions."""
    out = {"model": model}
    ctx = build_context(rep, top_k)
    try:
        data, usage = _call(load_prompt("review_system.md"), ctx + "\n\n" + load_prompt("review_user.md"),
                            load_schema("review_schema.json"), model, effort)
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)
        return out
    out["review"] = data
    out["usage"] = usage
    est = rep.estimate
    base = rep.results.get("word") or rep.results.get("sog")
    # 1) exceptions proposed by the LLM -> re-run STA (tool verifies & quantifies)
    fps, mcs = [], []
    for p in data.get("paths", []):
        if p.get("confidence", 0) < min_confidence or not p.get("from_signal") or not p.get("to_signal"):
            continue
        if p["verdict"] == "false_path":
            fps.append({"from": p["from_signal"], "to": p["to_signal"]})
        elif p["verdict"] == "multicycle" and p.get("multicycle_cycles", 0) >= 2:
            mcs.append({"from": p["from_signal"], "to": p["to_signal"], "cycles": int(p["multicycle_cycles"])})
    if apply_exceptions and (fps or mcs):
        from .analyze import analyze_design
        from .sta import Exceptions

        exc = Exceptions(false_paths=fps, multicycle=mcs)
        rep2 = analyze_design(files, tech, top, modes=tuple(rep.results), top_k=top_k, exceptions=exc,
                              fe_opts=fe_opts)
        out["after_exceptions"] = {"min_period_ps": rep2.estimate["nominal_min_period_ps"],
                                   "before_ps": est["nominal_min_period_ps"],
                                   "critical_endpoint": rep2.estimate.get("critical_endpoint"),
                                   "exceptions": {"false_paths": fps, "multicycle": mcs}}
    # 2) bounded numeric adjustment from caveats on the critical path
    adj = 1.0
    notes = []
    for c in data.get("model_caveats", []):
        if base and base.paths and c.get("path_id") == base.paths[0].rank:
            m = max(0.0, min(30.0, float(c.get("magnitude_pct", 0)))) / 100.0
            adj *= (1 - m) if c.get("direction") == "overestimate" else (1 + m)
            notes.append(f"{c.get('direction')} {m * 100:.0f}%")
    adj = max(0.7, min(1.3, adj))
    if notes:
        start = out.get("after_exceptions", {}).get("min_period_ps", est["nominal_min_period_ps"])
        out["adjusted"] = {"min_period_ps": round(start * adj, 1), "factor": round(adj, 3),
                           "note": "; ".join(notes)}
    return out


# ------------------------------------------------------- optimise loop
def _ports(files, top, fe_opts=None):
    from .netlist import Netlist
    from .yosys import FrontendOptions, run_frontend

    fr = run_frontend(files, "word", fe_opts or FrontendOptions(top=top))
    nl = Netlist(fr.netlist_json, fr.top)
    clk = set()
    for c in nl.cells:
        for k in ("CLK", "C"):
            for b in c.conns.get(k, []):
                if isinstance(b, int):
                    clk.add(b)
    ports = []
    for p in nl.ports.values():
        is_clk = len(p.bits) == 1 and p.bits[0] in clk
        ports.append((p.name, p.direction, len(p.bits), is_clk))
    return fr.top, ports


def make_testbench(top: str, ports: list, cycles: int = 400, seed: int = 1) -> str:
    ins = [p for p in ports if p[1] == "input"]
    outs = [p for p in ports if p[1] == "output"]
    clk = next((p for p in ins if p[3]), None)
    rst = next((p for p in ins if p[2] == 1 and re.search(r"(^|_)(rst|reset)", p[0], re.I) and p is not clk), None)
    rst_act = "1'b0" if rst and re.search(r"(_n|n)$", rst[0]) else "1'b1"
    L = ["`timescale 1ns/1ps", "module rtlq_tb;"]
    for n, d, w, _ in ins:
        L.append(f"  reg  [{w - 1}:0] {n} = 0;")
    for n, d, w, _ in outs:
        L.append(f"  wire [{w - 1}:0] {n};")
    conns = ", ".join(f".{n}({n})" for n, *_ in ins + outs)
    L.append(f"  {top} dut({conns});")
    L.append("  integer i; integer seed;")
    L.append("  initial begin")
    L.append(f"    seed = {seed};")
    if rst:
        L.append(f"    {rst[0]} = {rst_act};")
    L.append(f"    for (i = 0; i < {cycles}; i = i + 1) begin")
    if clk:
        L.append(f"      {clk[0]} = 0; #5;")
    for n, d, w, is_clk in ins:
        if is_clk or (rst and n == rst[0]):
            continue
        reps = (w + 31) // 32
        rnd = ", ".join(["$random(seed)"] * reps)
        L.append(f"      {n} = {{{rnd}}};")
    if rst:
        L.append(f"      if (i == 4) {rst[0]} = ~{rst_act};")
    if clk:
        L.append(f"      #4 {clk[0]} = 1; #1;")
    else:
        L.append("      #5;")
    fmt = " ".join("%h" for _ in outs)
    args = ", ".join(n for n, *_ in outs)
    L.append(f'      $display("%0d {fmt}", i{", " + args if args else ""});')
    L.append("    end")
    L.append("    $finish;")
    L.append("  end")
    L.append("endmodule")
    return "\n".join(L) + "\n"


def sim_equivalence(orig_files, new_files, top, ports, cycles=400, seeds=(1, 7, 42)) -> dict:
    iv = shutil.which("iverilog")
    vvp = shutil.which("vvp")
    if not iv or not vvp:
        return {"status": "skipped", "reason": "iverilog not found"}
    work = tempfile.mkdtemp(prefix="rtlq_eq_")
    try:
        for seed in seeds:
            tb = Path(work, f"tb_{seed}.v")
            tb.write_text(make_testbench(top, ports, cycles, seed))
            traces = []
            for tag, fl in (("orig", orig_files), ("new", new_files)):
                exe = str(Path(work, f"{tag}_{seed}.vvp"))
                r = subprocess.run([iv, "-g2012", "-o", exe, str(tb)] + list(fl), capture_output=True, text=True,
                                   timeout=300)
                if r.returncode != 0:
                    return {"status": "compile_error", "which": tag, "log": (r.stderr or r.stdout)[-1500:]}
                r = subprocess.run([vvp, "-n", exe], capture_output=True, text=True, timeout=600)
                traces.append([l for l in r.stdout.splitlines() if l and l[0].isdigit()])
            a, b = traces
            for la, lb in zip(a, b):
                if la != lb:
                    return {"status": "mismatch", "seed": seed, "orig": la, "new": lb}
            if len(a) != len(b):
                return {"status": "mismatch", "reason": "trace length differs"}
        return {"status": "pass", "cycles": cycles * len(seeds)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def optimize(files, top, tech, out_dir, iterations=2, model=DEFAULT_MODEL, effort="high",
             allow_latency_change=False, check_equiv=True, fe_opts=None, log=print) -> dict:
    from .analyze import analyze_design

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rep0 = analyze_design(files, tech, top, fe_opts=fe_opts)
    top = rep0.top
    _, ports = _ports(files, top, fe_opts)
    best = {"iteration": 0, "files": list(files), "min_period_ps": rep0.estimate["nominal_min_period_ps"], "rep": rep0}
    history = [{"iteration": 0, "min_period_ps": best["min_period_ps"], "files": list(files)}]
    log(f"  baseline: {best['min_period_ps']:.0f} ps")
    for it in range(1, iterations + 1):
        policy = ("You MAY add pipeline stages (report latency_change_cycles)." if allow_latency_change else
                  "You MUST NOT change latency or cycle behaviour (latency_change_cycles must be 0).")
        user = build_context(best["rep"]) + "\n\n" + Template(load_prompt("optimize_user.md")).safe_substitute(
            target_ps=f"{best['min_period_ps']:.0f}", policy=policy, top=top)
        try:
            data, usage = _call(load_prompt("optimize_system.md"), user, load_schema("optimize_schema.json"), model,
                                effort)
        except Exception as exc:  # noqa: BLE001
            history.append({"iteration": it, "error": str(exc)})
            log(f"  iteration {it}: LLM error: {exc}")
            break
        d = out_dir / f"iter{it}"
        d.mkdir(exist_ok=True)
        new_files = []
        for f in data.get("files", []):
            name = Path(f["name"]).name
            if not name.endswith((".v", ".sv", ".vh", ".svh")):
                continue
            pth = d / name
            pth.write_text(f["content"], encoding="utf-8")
            if not name.endswith((".vh", ".svh")):
                new_files.append(str(pth))
        rec = {"iteration": it, "files": new_files, "explanation": data.get("explanation"),
               "latency_change_cycles": data.get("latency_change_cycles", 0), "usage": usage}
        try:
            rep = analyze_design(new_files, tech, top, fe_opts=fe_opts)
            rec["min_period_ps"] = rep.estimate["nominal_min_period_ps"]
        except Exception as exc:  # noqa: BLE001
            rec["error"] = f"analysis failed: {exc}"
            history.append(rec)
            log(f"  iteration {it}: candidate does not elaborate: {exc}")
            continue
        if check_equiv and rec["latency_change_cycles"] == 0:
            rec["equivalence"] = sim_equivalence(files, new_files, top, ports)
        else:
            rec["equivalence"] = {"status": "skipped", "reason": "latency changed" if rec[
                "latency_change_cycles"] else "disabled"}
        history.append(rec)
        ok = rec["equivalence"]["status"] in ("pass", "skipped")
        log(f"  iteration {it}: {rec['min_period_ps']:.0f} ps, equivalence: {rec['equivalence']['status']}")
        if ok and rec["min_period_ps"] < best["min_period_ps"]:
            best = {"iteration": it, "files": new_files, "min_period_ps": rec["min_period_ps"], "rep": rep}
    summary = {"baseline_ps": history[0]["min_period_ps"], "best_ps": best["min_period_ps"],
               "best_iteration": best["iteration"], "best_files": best["files"],
               "improvement_pct": round(100 * (1 - best["min_period_ps"] / history[0]["min_period_ps"]), 1),
               "history": [{k: v for k, v in h.items() if k != "rep"} for h in history]}
    (out_dir / "optimize_summary.json").write_text(json.dumps(summary, indent=1))
    return summary

