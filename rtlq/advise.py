"""Rule-based suggestions: how to change the RTL to shorten a critical path.

The rules read the operator steps of a reported path (what the engine computed: operator kind,
delay, RTL line) and recognise structures that synthesis cannot fix by itself or that are usually
cheaper to fix in the RTL: a bit-serial chain written as a loop, a priority if / else-if chain, a
multiplier or divider that fills the cycle, arithmetic operators in series, a shift amount computed
in the same cycle, deep control logic spread over many lines, a path that starts at an input port.

They are suggestions, not edits: rtlq never changes the design.  Each one names the RTL lines, the
share of the path delay that the structure is responsible for and a pattern of the change.  No LLM
is involved; `rtlq analyze --llm` adds design-specific suggestions on top.
"""

from __future__ import annotations

import re
from dataclasses import asdict, is_dataclass

ARITH = {"$add", "$sub", "$alu", "$neg", "$lt", "$le", "$gt", "$ge", "$eq", "$ne", "$lcu", "$fa"}
MULT = {"$mul", "$macc", "$macc_v2"}
DIV = {"$div", "$mod", "$divfloor", "$modfloor", "$pow"}
SHIFT = {"$shl", "$shr", "$sshl", "$sshr", "$shift", "$shiftx"}
LOGIC = {"$and", "$or", "$xor", "$xnor", "$not", "$reduce_and", "$reduce_or", "$reduce_bool", "$reduce_xor",
         "$reduce_xnor", "$logic_and", "$logic_or", "$logic_not", "$mux", "$pmux", "$eq", "$ne"}

SKETCH = {
    "serial_chain": (
        "// before: a loop-carried chain, one stage per bit\n"
        "for (i = 0; i < N; i = i + 1) begin c[i+1] = (a[i] & b[i]) | (c[i] & (a[i] ^ b[i])); ... end\n"
        "// after: one word-level operation (synthesis builds a log-depth prefix structure)\n"
        "assign {cout, s} = a + b + cin;"),
    "serial_mux": (
        "// before: a loop whose every iteration selects on the previous result\n"
        "for (i = 0; i < N; i = i + 1) if (r[i]) idx = i;      // N multiplexers in series\n"
        "// after: a tree - encode each half, then pick (log2 N levels)\n"
        "assign hi_any = |r[N-1:N/2];\n"
        "assign idx = hi_any ? {1'b1, enc_hi} : {1'b0, enc_lo};  // enc_* = same structure on each half"),
    "priority_chain": (
        "// before: priority chain, the last condition waits for all the earlier ones\n"
        "if (c0) y = a0; else if (c1) y = a1; else if (c2) y = a2; ...\n"
        "// after (conditions mutually exclusive): parallel select\n"
        "unique case (1'b1) c0: y = a0; c1: y = a1; c2: y = a2; ... endcase\n"
        "// or AND-OR one-hot mux: y = ({W{c0}} & a0) | ({W{c1}} & a1) | ..."),
    "multiplier": (
        "// before: the multiplication fills the cycle\n"
        "always @(posedge clk) p <= a * b;\n"
        "// after: two stages (latency +1), e.g. split the product\n"
        "always @(posedge clk) begin\n"
        "  pl <= a * b[W/2-1:0];  ph <= a * b[W-1:W/2];      // stage 1\n"
        "  p  <= pl + (ph << W/2);                            // stage 2\n"
        "end"),
    "mac": (
        "// before: multiply and accumulate in one cycle\n"
        "always @(posedge clk) acc <= acc + a * b;\n"
        "// after: register the product first (latency +1 on the product)\n"
        "always @(posedge clk) begin prod <= a * b; acc <= acc + prod; end"),
    "divider": (
        "// before: combinational divider (one subtract stage per quotient bit)\n"
        "always @(posedge clk) q <= n / d;\n"
        "// after: iterative divider (1 quotient bit per cycle, start/done handshake),\n"
        "// a pipelined divider, or a shift when d is a power of two (q <= n >> k)"),
    "arith_series": (
        "// before: two arithmetic operators in series\n"
        "assign t = a + b;  assign y = (t > lim) ? lim : t;\n"
        "// after: compute the comparison from the operands in parallel (or one\n"
        "// multi-operand expression, which synthesis builds in carry-save form)\n"
        "assign y = (a > lim - b) ? lim : a + b;     // lim - b can be precomputed / registered"),
    "shift_amount": (
        "// before: the shift amount is computed in the same cycle\n"
        "assign y = x << (base - off);\n"
        "// after: register (or precompute) the amount one cycle earlier\n"
        "always @(posedge clk) sh <= base_n - off_n;  // next-cycle values\n"
        "assign y = x << sh;"),
    "control_depth": (
        "// before: a decision built from many conditions in the same cycle\n"
        "assign go = start & ~busy & cnt_done & (state == S_X) & ...;\n"
        "// after: precompute the slow conditions into registered flags one cycle earlier,\n"
        "// use one-hot state encoding (a state test becomes one flip-flop output)\n"
        "always @(posedge clk) cnt_done_q <= (cnt_n == LAST);"),
    "input_path": (
        "// before: input port feeds logic directly\n"
        "always @(posedge clk) q <= f(in_port);\n"
        "// after: register the input first (or give a realistic --input-delay)\n"
        "always @(posedge clk) begin in_q <= in_port; q <= f(in_q); end"),
}

TITLES = {
    "serial_chain": "Bit-serial chain written as a loop",
    "serial_mux": "Loop-carried selection chain",
    "priority_chain": "Priority if / else-if chain",
    "multiplier": "Multiplier fills the cycle",
    "mac": "Multiply-accumulate in one cycle",
    "divider": "Combinational divider",
    "arith_series": "Arithmetic operators in series",
    "shift_amount": "Shift amount computed in the same cycle",
    "control_depth": "Deep control logic over many lines",
    "input_path": "Critical path starts at an input port",
}


def _d(p):
    return asdict(p) if is_dataclass(p) else p


def _lines(steps) -> list:
    out = []
    for s in steps:
        for x in s.get("src") or []:
            if x not in out:
                out.append(x)
    return out


def _short(desc: str, n: int = 60) -> str:
    return desc if len(desc) <= n else desc[:n - 1] + "…"


def _hint(kind, path, steps, share, why, technique, latency, extra=None) -> dict:
    h = {"kind": kind, "title": TITLES[kind], "technique": technique, "why": why,
         "lines": _lines(steps)[:8], "share_pct": round(100.0 * share, 0), "changes_latency": latency,
         "sketch": SKETCH[kind], "path_rank": path.get("rank"), "endpoint": path.get("endpoint_group"),
         "startpoint": path.get("startpoint_group"), "slack": path.get("slack"),
         "delay_ps": round(sum(s.get("delay", 0.0) for s in steps), 1)}
    if extra:
        h.update(extra)
    return h


def path_hints(path) -> list:
    """Suggestions for one reported path (a PathReport or its dict)."""
    p = _d(path)
    steps = [s for s in p.get("steps", []) if not str(s.get("cell_type", "")).startswith(("$dff", "$sdff", "$adff"))
             or s.get("delay", 0) > 0]
    data = max(1e-9, float(p.get("data_delay") or sum(s.get("delay", 0.0) for s in steps)))
    out = []
    used = set()

    def share(sts):
        return sum(s.get("delay", 0.0) for s in sts) / data

    # 1) multiplier / MAC / divider dominating the path
    for i, s in enumerate(steps):
        t, desc = s.get("cell_type", ""), s.get("desc", "")
        if t in DIV and share([s]) >= 0.3:
            out.append(_hint("divider", p, [s], share([s]), f"`{_short(desc)}` takes {share([s]):.0%} of the path "
                             f"({s.get('delay', 0):.0f} ps).", "sequential, pipelined or shift-based division", True))
            used.add(i)
        elif t in MULT and share([s]) >= 0.3:
            const = "const-mult" in desc or "CSD" in desc
            acc = "addend" in desc
            if acc and not const:
                out.append(_hint("mac", p, [s], share([s]), f"`{_short(desc)}` (multiply and accumulate) takes "
                                 f"{share([s]):.0%} of the path ({s.get('delay', 0):.0f} ps).",
                                 "register the product before the accumulation", True))
            else:
                why = (f"`{_short(desc)}` takes {share([s]):.0%} of the path ({s.get('delay', 0):.0f} ps)." +
                       (" The constant multiplications are already shift-and-add; the adder tree that sums "
                        "them is what remains." if const else ""))
                out.append(_hint("multiplier", p, [s], share([s]), why,
                                 "pipeline the adder tree" if const else "pipeline or split the multiplier", True))
            used.add(i)
    # 2) bit-serial chain: many consecutive small steps from the same RTL line(s)
    i = 0
    while i < len(steps):
        key = tuple(steps[i].get("src") or ())
        j = i
        while j + 1 < len(steps) and tuple(steps[j + 1].get("src") or ()) == key and key:
            j += 1
        run = steps[i:j + 1]
        if key and len(run) >= 8 and all(r.get("cell_type") in LOGIC for r in run):
            lv = sum(r.get("levels", 1) for r in run)
            muxes = sum(1 for r in run if r.get("cell_type") in ("$mux", "$pmux"))
            kind = "serial_mux" if muxes * 2 >= len(run) else "serial_chain"
            out.append(_hint(kind, p, run, share(run),
                             f"{len(run)} {'multiplexers' if kind == 'serial_mux' else 'gates'} in series from the "
                             f"same RTL line ({lv:.0f} gate levels, {share(run):.0%} of the path): each iteration "
                             "waits for the previous one.",
                             "balanced tree" if kind == "serial_mux" else "word-level operator or balanced tree", False))
            used.update(range(i, j + 1))
        i = j + 1
    # 3) priority chain: an AND-OR restructured priority mux with many conditions, or several muxes in series
    for i, s in enumerate(steps):
        m = re.search(r"priority-mux x(\d+)", s.get("desc", ""))
        if i not in used and m and int(m.group(1)) >= 4 and share([s]) >= 0.2:
            out.append(_hint("priority_chain", p, [s], share([s]),
                             f"a {m.group(1)}-way priority chain takes {share([s]):.0%} of the path: the last "
                             "condition is checked after all the earlier ones.",
                             "parallel (one-hot / unique case) select", False))
            used.add(i)
    run = []
    for i, s in enumerate(steps + [{}]):
        if s.get("cell_type") in ("$mux", "$pmux") and i not in used:
            run.append((i, s))
            continue
        lines = {x for _, r in run for x in (r.get("src") or [])}
        if len(run) >= 4 and len(lines) >= 3 and share([r for _, r in run]) >= 0.25:
            out.append(_hint("priority_chain", p, [r for _, r in run], share([r for _, r in run]),
                             f"{len(run)} multiplexers in series over {len(lines)} RTL lines "
                             f"({share([r for _, r in run]):.0%} of the path).",
                             "flatten nested conditions into one parallel select", False))
            used.update(k for k, _ in run)
        run = []
    # 4) arithmetic in series
    ar = [(i, s) for i, s in enumerate(steps) if s.get("cell_type") in ARITH and i not in used and s.get("delay", 0) > 0]
    if len(ar) >= 2 and share([s for _, s in ar]) >= 0.35:
        sts = [s for _, s in ar]
        out.append(_hint("arith_series", p, sts, share(sts),
                         f"{len(ar)} arithmetic operators in series ({', '.join(s.get('desc', '') for s in sts[:3])}) "
                         f"take {share(sts):.0%} of the path.",
                         "compare / combine the operands in parallel (carry-save)", False))
        used.update(i for i, _ in ar)
    # 5) shift amount computed by arithmetic right before a variable shift
    for i, s in enumerate(steps):
        if s.get("cell_type") in SHIFT and i > 0 and steps[i - 1].get("cell_type") in ARITH and "const" not in s.get("desc", ""):
            sts = [steps[i - 1], s]
            if share(sts) >= 0.3:
                out.append(_hint("shift_amount", p, sts, share(sts),
                                 f"`{steps[i - 1].get('desc')}` computes the amount of `{s.get('desc')}` in the same "
                                 f"cycle ({share(sts):.0%} of the path).", "register or precompute the shift amount", True))
    # 6) deep control logic: many small logic steps spread over many lines
    rest = [s for i, s in enumerate(steps) if i not in used and s.get("cell_type") in LOGIC]
    lines = _lines(rest)
    if len(rest) >= 6 and len(lines) >= 5 and share(rest) >= 0.4:
        out.append(_hint("control_depth", p, rest, share(rest),
                         f"{len(rest)} logic operators over {len(lines)} RTL lines are evaluated one after the "
                         f"other ({share(rest):.0%} of the path).",
                         "registered flags / one-hot state / earlier decisions", True))
    # 7) input port as startpoint of a critical path
    if p.get("startpoint_kind") == "input" and (p.get("slack") is None or p.get("slack", 0) < 0.2 * data):
        out.append(_hint("input_path", p, steps[:1], 1.0, f"the path starts at input port `{p.get('startpoint_group')}`;"
                         " its timing depends on the input delay you assume.", "register the input", True,
                         {"share_pct": None}))
    return out


def suggest(rep, mode: str | None = None, max_paths: int = 5) -> list:
    """Suggestions for the most critical paths of a DesignReport (worst first, duplicates merged)."""
    r = rep.results.get(mode) if mode else (rep.results.get("word") or rep.results.get("sog"))
    if r is None:
        return []
    out, seen = [], set()
    for p in r.paths[:max_paths]:
        for h in path_hints(p):
            key = (h["kind"], tuple(h["lines"][:3]))
            if key in seen:
                continue
            seen.add(key)
            out.append(h)
    return out
