"""Design assessment by an LLM agent, after the rtlq report (`rtlq assess`).

The flow:

1. rtlq analyses the design (numbers, paths, rule-based suggestions) as `rtlq analyze` does;
2. `write_bundle` writes everything an assessor needs into one directory: the tool's own verdict
   (`facts.json`: timing status against the model error, how wide the critical region is), the
   text report, the top paths as operator tables with a `path_id`, the most critical endpoint
   bits, the rule-based suggestions, the RTL with comments removed (line numbers unchanged), the
   answer schema, and TASK.md: the role, a guide to reading the report and the RTL, and the task;
3. an agent reads the bundle and answers with a JSON assessment:
     * `claude` - Claude Code (`claude -p`), read-only tools (Read, Grep, Glob) in the bundle;
     * `codex`  - OpenAI Codex (`codex exec`), read-only sandbox in the bundle;
     * `api`    - the Claude API, with the bundle inlined in the prompt (no file access);
     * `prompt` - no call: the bundle and PROMPT.md are written for any other LLM, and its answer
                  is read back with `--answer`;
4. `check_answer` checks the answer like every LLM output of rtlq: locations must exist in the RTL,
   path ids must be reported paths, the rating may not contradict the tool's timing status,
   improvement estimates are bounded, and false / multicycle verdicts go through the checks and the
   what-if STA of the review (`rtlq.llm.review`): they stay proposals.

The LLM never edits the design and never changes the tool's numbers.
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

from .llm import DEFAULT_MODEL, build_context, load_prompt, load_schema, strip_comments

AGENTS = ("claude", "codex", "api", "prompt")
RATINGS = ("good", "acceptable", "needs_improvement", "poor")
LANGUAGES = {"en": "English", "vi": "Vietnamese", "ja": "Japanese", "ko": "Korean", "zh": "Chinese",
             "fr": "French", "de": "German"}
DEFAULT_ERROR_PCT = 25.0          # assumed model error when the technology has no calibration
MAX_GAIN_PCT = 60.0               # improvement estimates above this are flagged as optimistic
_LOC = re.compile(r"([\w./\\-]+\.(?:sv|v|svh|vh|vhd)):(\d+)(?:\s*-\s*(\d+))?", re.I)


# ----------------------------------------------------------------------------- facts
def _group(sig: str) -> str:
    return re.sub(r"(\[[^\]]*\])+$", "", str(sig or ""))


def timing_facts(rep, clock_given: bool = True) -> dict:
    """The tool's own verdict, computed from its numbers (the LLM is told not to recompute them)."""
    est = rep.estimate
    T = float(est.get("nominal_min_period_ps") or 0.0)
    P = float(est.get("clock_period_ps") or 0.0)
    e_pct = float(est.get("expected_error_pct") or DEFAULT_ERROR_PCT)
    e = e_pct / 100.0
    if T <= 0:
        status = "no_timed_path"
    elif T * (1 + e) <= P:
        status = "meets"
    elif T <= P:
        status = "meets_within_error"
    elif T * (1 - e) <= P:
        status = "fails_within_error"
    else:
        status = "fails"
    timing = {
        "status": status, "clock_given": bool(clock_given), "clock_period_ps": P, "min_period_ps": T,
        "fmax_mhz": est.get("nominal_fmax_mhz"), "wns_ps": est.get("wns_ps"), "tns_ps": est.get("tns_ps"),
        "violating_endpoint_bits": est.get("n_violating"), "endpoint_bits": est.get("n_endpoints"),
        "expected_error_pct": round(e_pct, 1), "error_is_assumed": "expected_error_pct" not in est,
        "slack_pct_of_period": round(100.0 * (P - T) / P, 1) if P > 0 else None,
        "required_reduction_pct": round(100.0 * max(0.0, 1.0 - P / T), 1) if T > 0 else 0.0,
        "model": est.get("model"), "model_agreement": est.get("model_agreement"),
        "clocks": est.get("clocks"),
    }
    base = rep.results.get("word") or rep.results.get("sog")
    worst = {}
    if base and base.paths:
        p = base.paths[0]
        total = max(p.arrival - p.start_arrival, 1e-9)
        ops = sorted(((st.delay, st.desc, ", ".join(st.src)) for st in p.steps), reverse=True)[:4]
        worst = {"path_id": p.rank, "startpoint": p.startpoint_group, "endpoint": p.endpoint_group,
                 "gate_levels": round(p.gate_levels, 1), "operators": len(p.steps),
                 "dominant_operators": [{"operator": d, "rtl": s, "share_pct": round(100.0 * x / total, 1)}
                                        for x, d, s in ops]}
    spread = {}
    bits = rep.endpoint_bits or {}
    if bits:
        worst_arr = max(v[1] for v in bits.values())
        near = [(b, v) for b, v in bits.items() if v[1] >= 0.9 * worst_arr]
        regs = sorted({_group(b) for b, _ in near})
        structs = sorted({re.sub(r"\[\d+\]", "[*]", r) for r in regs})
        spread = {"near_critical_bits": len(near), "near_critical_registers": len(regs),
                  "near_critical_structures": len(structs), "definition": "endpoint bits within 10 % of "
                  "the worst arrival", "registers": regs[:25], "structures": structs[:25],
                  "shape": "outlier" if len(structs) <= 2 else ("several" if len(structs) <= 8 else "wall")}
    st = (base.stats or {}) if base else {}
    inv = {lbl: st[k] for k, lbl in (("_ff_bits", "ff_bits"), ("_latch_bits", "latch_bits"),
                                     ("_mem_bits", "memory_bits"), ("_multipliers", "multipliers"),
                                     ("_dividers", "dividers")) if st.get(k)}
    opts = getattr(rep, "_fe_opts", None)
    design = {"top": rep.top, "files": [Path(f).name for f in rep.files], "technology": rep.tech.get("name"),
              "defines": dict(getattr(opts, "defines", None) or {})}
    return {"design": design,
            "timing": timing, "worst_path": worst, "spread": spread, "inventory": inv,
            "rule_based_suggestions": len(rep.suggestions or [])}


# ----------------------------------------------------------------------------- bundle
_INCLUDE = re.compile(r'`include\s+"([^"]+)"')


def design_sources(rep) -> dict:
    """The design's source files plus the files they `include (found next to the including file or
    in the include directories), path -> text."""
    out = dict(rep.sources)
    opts = getattr(rep, "_fe_opts", None)
    inc_dirs = [Path(d) for d in (getattr(opts, "include_dirs", None) or [])]
    todo = list(out.items())
    while todo:
        path, text = todo.pop()
        for name in _INCLUDE.findall(text):
            for d in [Path(path).parent] + inc_dirs:
                p = (d / name).resolve()
                if p.is_file():
                    if str(p) not in out:
                        try:
                            out[str(p)] = p.read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            break
                        todo.append((str(p), out[str(p)]))
                    break
    return out


def _rel_sources(sources: dict) -> dict:
    """Source path -> path inside rtl/ (basename when unique, else relative to the common root)."""
    paths = [Path(p) for p in sources]
    names = [p.name for p in paths]
    if len(set(names)) == len(names):
        return {str(p): p.name for p in paths}
    root = Path(os.path.commonpath([str(p.parent) for p in paths]))
    return {str(p): p.relative_to(root).as_posix() for p in paths}


def write_bundle(rep, out_dir, facts: dict, n_paths: int = 100, keep_comments: bool = False,
                 language: str = "English", max_improvements: int = 8) -> dict:
    """Write the assessment bundle; returns {name: path} of the files written."""
    from .report import format_critical_paths, format_text

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = {}

    def put(name, text):
        p = out / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
        files[name] = p

    put("facts.json", json.dumps(facts, indent=1, default=str) + "\n")
    put("report.txt", format_text(rep, max(len((rep.results.get("word") or rep.results.get("sog")).paths), 1)
                                  if rep.results else 5) + "\n")
    put("paths.md", build_context(rep, top_k=10 ** 6, include_source=False) + "\n")
    put("critical_paths.txt", (format_critical_paths(rep.critical_paths[:n_paths], details=False)
                               if rep.critical_paths else "(no per-bit path list)") + "\n")
    put("suggestions.json", json.dumps(rep.suggestions or [], indent=1, default=str) + "\n")
    put("answer_schema.json", json.dumps(load_schema("assess_schema.json"), indent=1) + "\n")
    srcs = design_sources(rep)
    for src, rel in _rel_sources(srcs).items():
        text = srcs[src]
        put(f"rtl/{rel}", text if keep_comments else strip_comments(text))
    listing = "\n".join(f"* `{n}` ({files[n].stat().st_size:,} bytes)" for n in sorted(files))
    task = (load_prompt("assess_task.md").replace("@LANGUAGE@", language)
            .replace("@MAX_IMPROVEMENTS@", str(max_improvements)))
    head = ("# Role\n\n" + load_prompt("assess_system.md").strip() + "\n\n" +
            load_prompt("assess_guide.md").strip() + "\n\n# Files in this directory\n\n" + listing + "\n\n"
            "RTL comments have been " + ("kept" if keep_comments else "removed (line numbers are unchanged)") +
            ".\n\n# Task\n\n" + task.strip() + "\n")
    put("TASK.md", head)
    return files


def inline_prompt(bundle_dir) -> str:
    """TASK.md followed by the content of every bundle file (for the API, or any chat LLM)."""
    d = Path(bundle_dir)
    parts = [(d / "TASK.md").read_text(encoding="utf-8"), "\n# Content of the files\n"]
    for name in ("facts.json", "report.txt", "paths.md", "critical_paths.txt", "suggestions.json"):
        parts.append(f"\n## File: {name}\n\n```\n{(d / name).read_text(encoding='utf-8').rstrip()}\n```\n")
    total = 0
    for p in sorted((d / "rtl").rglob("*")):
        if not p.is_file():
            continue
        lines = p.read_text(encoding="utf-8").splitlines()
        total += sum(len(x) for x in lines)
        if total > 400_000:
            parts.append(f"\n## File: rtl/{p.relative_to(d / 'rtl').as_posix()} (omitted: size limit)\n")
            continue
        body = "\n".join(f"{i:5d}| {x}" for i, x in enumerate(lines, 1))
        parts.append(f"\n## File: rtl/{p.relative_to(d / 'rtl').as_posix()} (line-numbered)\n\n```verilog\n{body}\n```\n")
    parts.append("\n## File: answer_schema.json\n\n```json\n" + (d / "answer_schema.json").read_text(encoding="utf-8")
                 + "```\n")
    return "".join(parts)


# ----------------------------------------------------------------------------- agents
AGENT_PROMPT = ("You are running inside an rtlq assessment bundle (the current directory). Read TASK.md first "
                "and follow it: it explains your role, how to read the rtlq report and the RTL in rtl/, and the "
                "answer. Only read files; do not modify, create or delete anything. Reply with the JSON object "
                "only.\n\n")


def _cmd(env_var: str, name: str) -> list:
    """Command prefix of an agent CLI: $RTLQ_<NAME>_CMD (a path; a .py file runs with this Python)
    or the executable on PATH."""
    c = os.environ.get(env_var)
    if c:
        return [sys.executable, c] if c.lower().endswith(".py") else [c]
    exe = shutil.which(name)
    if not exe:
        raise RuntimeError(f"`{name}` not found on PATH (install it, or set {env_var})")
    return [exe]


def _run(cmd, prompt, cwd, timeout):
    try:
        proc = subprocess.run(cmd, input=prompt, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"the agent did not finish within {timeout} s (--timeout)") from None
    except OSError as exc:
        raise RuntimeError(f"could not start the agent: {exc}") from None
    return proc


def run_claude(bundle, model=None, effort=None, timeout=1800):
    """Claude Code in print mode, restricted to the read-only file tools, structured output."""
    schema = json.dumps(load_schema("assess_schema.json"))
    cmd = _cmd("RTLQ_CLAUDE_CMD", "claude") + [
        "-p", "--output-format", "json", "--json-schema", schema,
        "--tools", "Read,Grep,Glob", "--allowedTools", "Read,Grep,Glob", "--permission-mode", "dontAsk",
        "--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands"]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    t0 = time.time()
    proc = _run(cmd, AGENT_PROMPT + "Begin.", bundle, timeout)
    out = proc.stdout.strip()
    try:
        res = json.loads(out[out.index("{"):]) if out else {}
    except ValueError:
        res = {}
    if proc.returncode != 0 or not res or res.get("is_error"):
        msg = (res.get("result") if isinstance(res, dict) else None) or proc.stderr.strip() or out
        raise RuntimeError(f"claude exited with code {proc.returncode}: {str(msg)[-800:]}")
    data = res.get("structured_output") or res.get("result")
    usage = {"agent": "claude", "model": model or "default", "seconds": round(time.time() - t0, 1),
             "cost_usd": res.get("total_cost_usd"), "turns": res.get("num_turns"),
             "session_id": res.get("session_id")}
    return data, usage


def run_codex(bundle, model=None, effort=None, timeout=1800):
    """OpenAI Codex non-interactive, read-only sandbox, structured output."""
    bundle = Path(bundle)
    last = bundle / ".codex_answer.json"
    if last.exists():
        last.unlink()
    cmd = _cmd("RTLQ_CODEX_CMD", "codex") + [
        "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--color", "never",
        "-C", str(bundle), "--output-schema", str(bundle / "answer_schema.json"), "-o", str(last)]
    if model:
        cmd += ["-m", model]
    if effort:
        level = "xhigh" if effort == "max" else effort
        cmd += ["-c", f'model_reasoning_effort="{level}"']
    cmd.append("-")
    t0 = time.time()
    proc = _run(cmd, AGENT_PROMPT + "Begin.", bundle, timeout)
    if proc.returncode != 0 or not last.exists():
        raise RuntimeError(f"codex exited with code {proc.returncode}: {(proc.stderr or proc.stdout).strip()[-800:]}")
    usage = {"agent": "codex", "model": model or "default", "seconds": round(time.time() - t0, 1)}
    m = re.search(r"tokens used\s*[:\n]\s*([\d,]+)", proc.stderr or "")
    if m:
        usage["tokens"] = int(m.group(1).replace(",", ""))
    return last.read_text(encoding="utf-8"), usage


def run_api(bundle, model=None, effort=None, timeout=None):
    """The Claude API with the bundle inlined (no tools)."""
    from .llm import _call

    t0 = time.time()
    user = inline_prompt(bundle)
    data, usage = _call(load_prompt("assess_system.md"), user, load_schema("assess_schema.json"),
                        model or DEFAULT_MODEL, effort or "high")
    usage.update({"agent": "api", "seconds": round(time.time() - t0, 1)})
    return data, usage


RUNNERS = {"claude": run_claude, "codex": run_codex, "api": run_api}


# ----------------------------------------------------------------------------- checks
def parse(answer) -> dict:
    """An answer (dict, or JSON text, possibly fenced) in the shape of assess_schema.json."""
    if isinstance(answer, str):
        txt = answer.strip()
        m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", txt, re.S)
        if m:
            txt = m.group(1)
        elif "{" in txt:
            txt = txt[txt.index("{"):txt.rindex("}") + 1]
        try:
            answer = json.loads(txt)
        except ValueError as exc:
            raise ValueError(f"the answer is not valid JSON: {exc}") from None
    if not isinstance(answer, dict):
        raise ValueError("the answer must be a JSON object")
    props = load_schema("assess_schema.json")["properties"]
    out = {}
    for key, spec in props.items():
        v = answer.get(key)
        if spec.get("type") == "array":
            v = [x for x in (v if isinstance(v, list) else []) if isinstance(x, (dict, str))]
        elif spec.get("type") == "string":
            v = "" if v is None else str(v)
        out[key] = v
    if out["rating"] not in RATINGS:
        raise ValueError(f"'rating' must be one of {', '.join(RATINGS)}")
    return out


def check_location(loc: str, line_count: dict) -> str | None:
    """None when every `file:line[-line]` of `loc` exists in the design, else the reason."""
    refs = _LOC.findall(str(loc or ""))
    if not refs:
        return "no file:line location"
    for f, a, b in refs:
        name = Path(f.replace("\\", "/")).name
        n = line_count.get(name)
        if n is None:
            return f"{name} is not a file of the design"
        last = int(b or a)
        if not 1 <= int(a) <= last <= n:
            return f"{name}:{a}{'-' + b if b else ''} is outside the file (1-{n})"
    return None


def check_answer(rep, data: dict, facts: dict, apply_exceptions: bool = True, min_confidence: float = 0.8,
                 max_impact_pct: float = 25.0) -> dict:
    """Checks on an assessment, and the review machinery for its path verdicts."""
    from .llm import review

    line_count = {Path(f).name: len(t.splitlines()) for f, t in design_sources(rep).items()}
    base = rep.results.get("word") or rep.results.get("sog")
    ids = {p.rank for p in (base.paths if base else [])}
    notes = []
    imps = []
    for x in data.get("improvements", []):
        if not isinstance(x, dict):
            continue
        x = dict(x)
        why = check_location(x.get("location"), line_count)
        if why:
            x["status"] = "discarded"
            x["discarded_because"] = why
        else:
            x["status"] = "ok"
            if x.get("path_id") not in ids:
                x["note"] = f"path_id {x.get('path_id')} is not one of the reported paths"
            g = float(x.get("expected_improvement_pct") or 0.0)
            if g > MAX_GAIN_PCT and not x.get("changes_latency"):
                x["note"] = (x.get("note", "") + "; " if x.get("note") else "") + \
                    f"optimistic: {g:.0f} % of the path without a new register"
        imps.append(x)
    imps.sort(key=lambda x: (x["status"] != "ok", x.get("priority") or 99))
    issues = []
    for q in data.get("quality_issues", []):
        if isinstance(q, dict):
            q = dict(q)
            why = check_location(q.get("location"), line_count)
            q["status"] = "discarded" if why else "ok"
            if why:
                q["discarded_because"] = why
            issues.append(q)
    status = facts["timing"]["status"]
    rating = data["rating"]
    if rating == "good" and status in ("fails", "fails_within_error"):
        notes.append(f"rating 'good' contradicts the timing status '{status}' computed by the tool")
    if rating == "poor" and status == "meets" and not any(q.get("severity") == "error" for q in issues):
        notes.append("rating 'poor' although the design meets timing and no error-level issue is reported")
    # path verdicts, caveats and the improvements as optimisations: the checks of the review
    as_review = {"summary": data.get("summary", ""), "paths": data.get("paths", []),
                 "model_caveats": data.get("model_caveats", []), "quality_issues": [],
                 "optimizations": [{"path_id": x.get("path_id"), "location": x.get("location", ""),
                                    "technique": x.get("technique", ""),
                                    "description": f"{x.get('problem', '')} {x.get('change', '')}".strip(),
                                    "expected_improvement_pct": x.get("expected_improvement_pct", 0),
                                    "changes_latency": bool(x.get("changes_latency")),
                                    "rtl_sketch": x.get("rtl_sketch", "")}
                                   for x in imps if x["status"] == "ok"]}
    rv = review(rep, answer=as_review, apply_exceptions=apply_exceptions, min_confidence=min_confidence,
                top_k=len(ids) or 5, max_impact_pct=max_impact_pct)
    return {"rating": rating, "rating_reason": data.get("rating_reason", ""), "summary": data.get("summary", ""),
            "strengths": data.get("strengths", []), "bottleneck_analysis": data.get("bottleneck_analysis", ""),
            "improvements": imps, "quality_issues": issues, "paths": data.get("paths", []),
            "model_caveats": data.get("model_caveats", []), "next_steps": data.get("next_steps", []),
            "exception_proposals": rv.get("exception_proposals", []),
            "after_exceptions": rv.get("after_exceptions"), "adjusted": rv.get("adjusted"),
            "consistency_notes": notes, "review_error": rv.get("error")}


# ----------------------------------------------------------------------------- driver
def assess(rep, out_dir, agent: str = "claude", facts: dict | None = None, model=None, effort=None,
           language: str = "en", answer=None, keep_comments: bool = False, timeout: int = 1800,
           n_paths: int = 100, apply_exceptions: bool = True, max_improvements: int = 8, log=None) -> dict:
    """Bundle, agent call (or `answer`), checks.  Writes assessment.json / assessment.md into
    `out_dir` and returns the result (also kept on rep.assessment)."""
    if agent not in AGENTS:
        raise ValueError(f"agent must be one of {', '.join(AGENTS)}")
    lang = LANGUAGES.get(language, language)
    facts = facts or timing_facts(rep)
    out = Path(out_dir)
    write_bundle(rep, out, facts, n_paths=n_paths, keep_comments=keep_comments, language=lang,
                 max_improvements=max_improvements)
    res = {"agent": agent if answer is None else "external answer", "bundle": str(out.resolve()),
           "facts": facts, "language": lang}
    if answer is None and agent == "prompt":
        (out / "PROMPT.md").write_text(inline_prompt(out), encoding="utf-8", newline="\n")
        res["prompt"] = str((out / "PROMPT.md").resolve())
        rep.assessment = res
        return res
    try:
        if answer is not None:
            raw, usage = answer, {}
        else:
            if log:
                log(f"  assessing with {agent} (bundle {out}) ...")
            raw, usage = RUNNERS[agent](out, model=model, effort=effort, timeout=timeout)
        (out / "answer_raw.json").write_text(raw if isinstance(raw, str) else json.dumps(raw, indent=1),
                                             encoding="utf-8", newline="\n")
        data = parse(raw)
    except Exception as exc:  # noqa: BLE001
        res["error"] = str(exc)
        rep.assessment = res
        (out / "assessment.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
        return res
    res["usage"] = usage
    res.update(check_answer(rep, data, facts, apply_exceptions=apply_exceptions))
    rep.assessment = res
    (out / "assessment.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8", newline="\n")
    (out / "assessment.md").write_text(format_markdown(res), encoding="utf-8", newline="\n")
    return res


# ----------------------------------------------------------------------------- reports
STATUS_TEXT = {"meets": "meets the clock with margin beyond the model error",
               "meets_within_error": "meets the clock, by less than the model error (marginal)",
               "fails_within_error": "misses the clock, by less than the model error",
               "fails": "misses the clock by more than the model error",
               "no_timed_path": "no timed register path"}


def _timing_line(t: dict) -> str:
    return (f"{t['min_period_ps']:.0f} ps estimated vs {t['clock_period_ps']:.0f} ps clock"
            + ("" if t.get("clock_given") else " (technology default)")
            + f": {STATUS_TEXT.get(t['status'], t['status'])} (expected error ±{t['expected_error_pct']:.0f} %"
            + (", assumed" if t.get("error_is_assumed") else "") + ")"
            + (f"; the critical path must get {t['required_reduction_pct']:.0f} % shorter"
               if t.get("required_reduction_pct") else ""))


def format_markdown(res: dict) -> str:
    f = res["facts"]
    t = f["timing"]
    L = [f"# Design assessment: `{f['design']['top']}`", "",
         f"Assessed by **{res['agent']}**" + (f" ({res['usage'].get('model')})" if res.get("usage", {}).get("model") else "")
         + f" from the rtlq report. Technology {f['design']['technology']}.", "",
         f"**Rating: {res['rating'].replace('_', ' ')}**. {res.get('rating_reason', '')}", "",
         f"**Timing (computed by rtlq):** {_timing_line(t)}.", ""]
    if f.get("spread"):
        s = f["spread"]
        L += [f"**Critical region:** {s['near_critical_registers']} registers / {s['near_critical_structures']} "
              f"structures within 10 % of the worst arrival ({s['shape']}).", ""]
    for n in res.get("consistency_notes") or []:
        L += [f"> Check: {n}", ""]
    L += ["## Summary", "", res.get("summary", ""), ""]
    if res.get("strengths"):
        L += ["## Strengths", ""] + [f"* {x}" for x in res["strengths"]] + [""]
    if res.get("bottleneck_analysis"):
        L += ["## Why the critical paths are long", "", res["bottleneck_analysis"], ""]
    ok = [x for x in res.get("improvements", []) if x.get("status") == "ok"]
    if ok:
        L += ["## Where to improve the RTL", ""]
        for i, x in enumerate(ok, 1):
            L += [f"### {i}. {x.get('technique', '')} — `{x.get('location', '')}` (path {x.get('path_id')})", "",
                  f"* **Problem:** {x.get('problem', '')}",
                  f"* **Change:** {x.get('change', '')}",
                  f"* **Expected gain:** ~{float(x.get('expected_improvement_pct') or 0):.0f} % of the path "
                  f"(estimate); latency {'changes' if x.get('changes_latency') else 'unchanged'}",
                  f"* **Risk:** {x.get('risk', '')}"]
            if x.get("note"):
                L.append(f"* **Note (rtlq):** {x['note']}")
            if x.get("rtl_sketch"):
                L += ["", "```systemverilog", x["rtl_sketch"].rstrip(), "```"]
            L.append("")
    bad = [x for x in res.get("improvements", []) if x.get("status") != "ok"]
    if bad:
        L += ["Discarded by rtlq: " + "; ".join(f"`{x.get('location', '')}` ({x.get('discarded_because')})"
                                                for x in bad), ""]
    iss = [q for q in res.get("quality_issues", []) if q.get("status") == "ok"]
    if iss:
        L += ["## RTL quality issues", "", "| Severity | Location | Issue |", "|---|---|---|"]
        L += [f"| {q.get('severity')} | `{q.get('location')}` | {q.get('issue')} |" for q in iss] + [""]
    if res.get("paths"):
        L += ["## Path verdicts", "", "| Path | Verdict | Confidence | Reason |", "|---:|---|---:|---|"]
        L += [f"| {p.get('path_id')} | {p.get('verdict')} | {float(p.get('confidence') or 0):.2f} | {p.get('reason', '')} |"
              for p in res["paths"]] + [""]
    props = [p for p in res.get("exception_proposals", []) if p.get("status") == "proposed"]
    if props:
        wi = res.get("after_exceptions") or {}
        L += ["Proposed timing exceptions (not applied; review them before passing them with `--exceptions`): "
              + "; ".join(f"{p['verdict']} {p['from']} -> {p['to']}" for p in props)
              + (f". What-if minimum period {wi.get('min_period_ps', 0):.0f} ps ({wi.get('change_pct', 0):+.1f} %)"
                 if wi else "") + (f" — {wi['flag']}" if wi.get("flag") else ""), ""]
    if res.get("model_caveats"):
        L += ["## Where the estimate may be off", ""]
        L += [f"* path {c.get('path_id')}: {c.get('issue')} ({c.get('direction')}, ~{float(c.get('magnitude_pct') or 0):.0f} %)"
              for c in res["model_caveats"]] + [""]
    if res.get("next_steps"):
        L += ["## Next steps", ""] + [f"* {x}" for x in res["next_steps"]] + [""]
    L += ["---", "", "rtlq computed every number; the assessment, the gains and the verdicts are the "
          "agent's estimates. rtlq does not edit the design: apply the changes you accept and run "
          "the analysis again to measure them."]
    return "\n".join(L) + "\n"


def format_text(res: dict) -> str:
    """Short console summary."""
    if res.get("error"):
        return f" Assessment ({res['agent']}): failed - {res['error']}"
    if res.get("prompt"):
        return (f" Assessment bundle: {res['bundle']}\n Give {res['prompt']} to any LLM (or point an agent at the "
                f"bundle and TASK.md), then: rtlq assess ... --answer answer.json")
    t = res["facts"]["timing"]
    L = ["=" * 100, f" Design assessment ({res['agent']}): {res['rating'].replace('_', ' ').upper()}",
         f" Timing: {_timing_line(t)}", f" {res.get('rating_reason', '')}"]
    for n in res.get("consistency_notes") or []:
        L.append(f" Check: {n}")
    ok = [x for x in res.get("improvements", []) if x.get("status") == "ok"]
    if ok:
        L.append(" Where to improve the RTL:")
        for i, x in enumerate(ok, 1):
            L.append(f"  {i}. {x.get('location', '')}: {x.get('technique', '')} "
                     f"(~{float(x.get('expected_improvement_pct') or 0):.0f} % of path {x.get('path_id')}"
                     f"{', latency +' if x.get('changes_latency') else ''})")
    L.append(f" Full assessment: {Path(res['bundle']) / 'assessment.md'}")
    return "\n".join(L)
