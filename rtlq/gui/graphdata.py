"""Data behind the GUI views: summary, Reg2Reg graph, operator graph, annotated source.

Everything here is computed from a DesignReport analysed with ``keep_graph=True``: the netlist, the
timing graph and the STA stay available, so a view is one *restricted* STA run (a few startpoints
to a few endpoints, with the same exception / multicycle / clock-domain semantics as the report).

Numbers are scaled by the same ensemble factor as the headline estimate (``combine``), so the
slack of an endpoint here equals the slack the report prints for it.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

from ..analyze import _path_report
from ..builder import cell_class
from ..graph import CLASSES
from ..report import _match_lines
from ..sta import NEG, POS

# word-level operator -> (symbol, category).  Categories only drive colours in the viewer.
_OPS = {
    "$add": ("+", "arith"), "$sub": ("−", "arith"), "$alu": ("+/−", "arith"), "$neg": ("neg", "arith"),
    "$mul": ("×", "mult"), "$div": ("÷", "mult"), "$mod": ("mod", "mult"), "$pow": ("**", "mult"),
    "$divfloor": ("÷", "mult"), "$modfloor": ("mod", "mult"), "$macc": ("MAC", "mult"), "$macc_v2": ("MAC", "mult"),
    "$eq": ("==", "cmp"), "$ne": ("!=", "cmp"), "$eqx": ("===", "cmp"), "$nex": ("!==", "cmp"),
    "$lt": ("<", "cmp"), "$le": ("<=", "cmp"), "$gt": (">", "cmp"), "$ge": (">=", "cmp"),
    "$and": ("&", "logic"), "$or": ("|", "logic"), "$not": ("~", "logic"), "$xor": ("^", "xor"), "$xnor": ("~^", "xor"),
    "$logic_and": ("&&", "logic"), "$logic_or": ("||", "logic"), "$logic_not": ("!", "logic"),
    "$reduce_and": ("&(…)", "reduce"), "$reduce_or": ("|(…)", "reduce"), "$reduce_bool": ("|(…)", "reduce"),
    "$reduce_xor": ("^(…)", "xor"), "$reduce_xnor": ("~^(…)", "xor"),
    "$shl": ("<<", "shift"), "$shr": (">>", "shift"), "$sshl": ("<<<", "shift"), "$sshr": (">>>", "shift"),
    "$shift": ("shift", "shift"), "$shiftx": ("shift", "shift"),
    "$mux": ("mux", "mux"), "$pmux": ("pmux", "mux"), "$bmux": ("bmux", "mux"), "$demux": ("demux", "mux"),
    "$bwmux": ("bwmux", "mux"), "$mem_v2": ("mem", "mem"), "$lcu": ("lcu", "arith"), "$fa": ("fa", "arith"),
    "$pos": ("buf", "logic"), "$buf": ("buf", "logic"),
}


def op_style(ctype: str) -> tuple[str, str]:
    """(symbol, category) of a Yosys cell type."""
    if ctype in _OPS:
        return _OPS[ctype]
    if ctype.startswith("$_"):                       # fine-grained gate: $_XOR_, $_MUX_ ...
        name = ctype.strip("$_").lower()
        cat = "xor" if "xor" in name or "xnor" in name else "mux" if "mux" in name else "logic"
        return name, cat
    return ctype.lstrip("$\\")[:12], "other"


def _num(x, nd=1):
    """JSON-safe number (no inf/nan)."""
    if x is None:
        return None
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    if math.isinf(x) or math.isnan(x):
        return None
    return round(x, nd)


def clean(obj):
    """Recursively replace non-finite floats (JSON has no inf / nan)."""
    if isinstance(obj, float):
        return None if (math.isinf(obj) or math.isnan(obj)) else obj
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    return obj


# ------------------------------------------------------------------------- context / index
class ViewError(Exception):
    pass


def graph_mode(rep, mode: str | None = None) -> str:
    """The representation the graphs are drawn from: the word-level operator model when present."""
    for m in ([mode] if mode else []) + ["word", "sog"]:
        r = rep.results.get(m)
        if r is not None and getattr(r, "_ctx", None) is not None:
            return m
    raise ViewError("graph data not available (analysis was run without keep_graph)")


class _Index:
    """Lookup tables over one ModelResult context (built once)."""

    def __init__(self, ctx):
        g, nl, sta = ctx.graph, ctx.nl, ctx.sta
        self.start_idx = defaultdict(list)          # start group -> indices into g.starts
        self.end_idx = defaultdict(list)            # end group -> indices into g.ends
        self.end_sig = defaultdict(list)            # end bit name -> indices
        self.end_of_node = {}                       # timing node -> index into g.ends
        self.start_of = sta.start_of                # timing node -> StartPoint
        self.seq_cells = set()                      # flip-flop / latch / memory / black-box cells
        for i, sp in enumerate(g.starts):
            self.start_idx[sp.group].append(i)
            if sp.cell >= 0:
                self.seq_cells.add(sp.cell)
        for i, ep in enumerate(g.ends):
            self.end_idx[ep.group].append(i)
            self.end_sig[ep.signal].append(i)
            self.end_of_node.setdefault(ep.node, i)
            if ep.cell >= 0:
                self.seq_cells.add(ep.cell)
        self.driver = {}                            # yosys bit -> driving cell
        for c in nl.cells:
            for port, bits in c.conns.items():
                if c.dirs.get(port) == "output":
                    for b in bits:
                        if isinstance(b, int):
                            self.driver[b] = c.idx
        self.head = {}                              # absorbed cell -> the cell that models it
        for h, mem in ctx.builder.merged.items():
            for m in mem:
                self.head[m] = h
        self.bit_start = {}                         # yosys bit -> StartPoint (register output / input port)
        for sp in g.starts:
            b = g.bit_of[sp.node]
            if b >= 0:
                self.bit_start.setdefault(b, sp)
        self.pos = [0] * g.n                        # topological position of every node
        for i, v in enumerate(sta.order):
            self.pos[v] = i
        self.rows = None                            # per end group summary (lazy)


def _ctx(rep, mode):
    m = graph_mode(rep, mode)
    ctx = rep.results[m]._ctx
    ix = getattr(ctx, "_gui", None)
    if ix is None:
        ix = ctx._gui = _Index(ctx)
    return m, ctx, ix


# ------------------------------------------------------------------------- scaling
def _clock_of(ctx, ep):
    doms = ctx.sta.domains
    return ep.domain or (doms[0] if doms else None)


def _ratio(rep, mode, clock) -> float:
    """Ensemble factor (calibrated word+SOG / word model) of one capture clock."""
    key = clock or "*"
    a = (rep.estimate.get("clocks") or {}).get(key)
    b = rep.results[mode].clocks.get(key)
    if a and b and b["min_period_ps"] > 0 and a["min_period_ps"] > 0:
        return a["min_period_ps"] / b["min_period_ps"]
    return 1.0


def _adj(raw_slack, period, win, ratio):
    """Slack after scaling arrival+setup+uncertainty by the ensemble factor (as in combine())."""
    return win * period - ratio * (win * period - raw_slack)


def _er_slack(rep, mode, ctx, er):
    clk = _clock_of(ctx, er.ep)
    return _adj(er.slack, ctx.tech.period_for(clk), er.window, _ratio(rep, mode, clk))


# ------------------------------------------------------------------------- summary
def end_rows(rep, mode=None) -> list:
    """One row per endpoint group (register / port vector), worst slack first."""
    mode, ctx, ix = _ctx(rep, mode)
    if ix.rows is not None:
        return ix.rows
    rows: dict = {}
    for er in ctx.endpoints:
        grp = er.ep.group
        sl = _er_slack(rep, mode, ctx, er)
        r = rows.get(grp)
        if r is None:
            rows[grp] = r = {"group": grp, "kind": er.ep.kind, "bits": len(ix.end_idx.get(grp, ())),
                             "timed_bits": 0, "slack": sl, "worst_bit": er.ep.signal,
                             "start_group": er.start.group if er.start else None,
                             "start_signal": er.start.signal if er.start else None,
                             "clock": _clock_of(ctx, er.ep), "violating": 0,
                             "arrival": _num(er.arrival * _ratio(rep, mode, _clock_of(ctx, er.ep)))}
        r["timed_bits"] += 1
        if sl < 0:
            r["violating"] += 1
        if sl < r["slack"]:
            r["slack"] = sl
            r["worst_bit"] = er.ep.signal
            r["start_group"] = er.start.group if er.start else None
            r["start_signal"] = er.start.signal if er.start else None
            r["arrival"] = _num(er.arrival * _ratio(rep, mode, _clock_of(ctx, er.ep)))
    out = sorted(rows.values(), key=lambda r: r["slack"])
    for r in out:
        r["slack"] = _num(r["slack"])
    ix.rows = out
    return out


def summary(rep, mode=None, max_rows: int = 3000) -> dict:
    mode, ctx, ix = _ctx(rep, mode)
    est = dict(rep.estimate)
    base = rep.results[mode]
    rows = end_rows(rep, mode)
    ratio = {k: round(_ratio(rep, mode, None if k == "*" else k), 4) for k in (est.get("clocks") or {"*": 1})}
    return clean({
        "top": rep.top, "files": [Path(f).name for f in rep.files], "tech": rep.tech, "mode": mode,
        "modes": list(rep.results), "estimate": est, "ratio": ratio,
        "warnings": base.warnings[:40], "loops": base.loops[:5], "stats": base.stats,
        "runtime": {m: r.runtime for m, r in rep.results.items()},
        "graph_size": base.graph_size, "domains": base.domains, "calibration": rep.calibration,
        "endpoints": rows[:max_rows], "n_endpoint_groups": len(rows),
        "exceptions": base.exceptions_applied, "n_suggestions": len(getattr(rep, "suggestions", []) or []),
        "suggestions": getattr(rep, "suggestions", []) or [],
        "has_llm": bool(getattr(rep, "llm", None)),
        "paths": [_path_dict(rep, mode, ctx, p) for p in base.paths],
    })


def _path_dict(rep, mode, ctx, p) -> dict:
    """PathReport as a dict, scaled like the headline estimate."""
    d = asdict(p)
    clk = p.capture_clock or (ctx.sta.domains[0] if ctx.sta.domains else None)
    r = _ratio(rep, mode, clk)
    if abs(r - 1.0) > 1e-9:
        per = ctx.tech.period_for(clk)
        win = (p.required + p.setup + ctx.tech.uncertainty) / per if per > 0 else 1.0   # capture periods available
        d["slack"] = _num(_adj(p.slack, per, win, r))
        for k in ("arrival", "data_delay", "start_arrival", "setup"):
            d[k] = _num(d[k] * r)
        for s in d["steps"]:
            s["delay"] = _num(s["delay"] * r, 2)
            s["arrival"] = _num(s["arrival"] * r, 2)
    d["ratio"] = round(r, 4)
    return d


# ------------------------------------------------------------------------- Reg2Reg overview
def _group_node(ctx, ix, group, rows_by_group) -> dict:
    g = ctx.graph
    kinds, doms, bits = set(), set(), 0
    s_idx, e_idx = ix.start_idx.get(group, ()), ix.end_idx.get(group, ())
    for i in s_idx:
        kinds.add(g.starts[i].kind)
        doms.add(g.starts[i].domain)
    for i in e_idx:
        kinds.add(g.ends[i].kind)
        doms.add(g.ends[i].domain)
    bits = max(len(s_idx), len(e_idx))
    kind = ("reg" if "reg" in kinds else "mem" if "mem" in kinds else "blackbox" if "blackbox" in kinds else
            "latch" if "latch" in kinds else "output" if "output" in kinds else "input" if "input" in kinds else
            next(iter(kinds), "reg"))
    row = rows_by_group.get(group)
    return {"id": group, "label": group, "kind": kind, "bits": bits,
            "role": "both" if (s_idx and e_idx) else "dst" if e_idx else "src",
            "domain": next((d for d in doms if d), None), "slack": row["slack"] if row else None,
            "violating": row["violating"] if row else 0}


def _backward_dist(ctx, ix, end_nodes) -> dict:
    """Longest nominal delay from every node of the fan-in cone of `end_nodes` to those nodes."""
    sta, g = ctx.sta, ctx.graph
    cone = set(end_nodes)
    stack = list(end_nodes)
    dis = sta.disabled
    while stack:
        v = stack.pop()
        for e in sta.in_e[v]:
            if dis[e]:
                continue
            u = g.e_src[e]
            if u not in cone:
                cone.add(u)
                stack.append(u)
    ends = set(end_nodes)
    dist: dict = {}
    for v in sorted(cone, key=ix.pos.__getitem__, reverse=True):
        best = 0.0 if v in ends else NEG
        for e in sta.out_e[v]:
            if dis[e]:
                continue
            d = dist.get(g.e_dst[e])
            if d is not None and sta.ed[e] + d > best:
                best = sta.ed[e] + d
        if best != NEG:
            dist[v] = best
    return dist


def _collect_pairs(rep, mode, ctx, ix, res, pairs, only_src=None):
    g = ctx.graph
    for er in res["endpoints"]:
        if er.start is None:
            continue
        key = (er.start.group, er.ep.group)
        sl = _er_slack(rep, mode, ctx, er)
        p = pairs.get(key)
        if p is None:
            clk = _clock_of(ctx, er.ep)
            rt = _ratio(rep, mode, clk)
            cells = [g.e_cell[e] for e in er.edges if g.e_cell[e] >= 0 and g.e_cell[e] not in ix.seq_cells]
            pairs[key] = p = {
                "id": f"{key[0]}→{key[1]}", "from": key[0], "to": key[1], "slack": sl, "bits": 0,
                "delay": _num((er.arrival - ctx.sta.start_arrival(er.start)) * rt), "arrival": _num(er.arrival * rt),
                "ops": len(set(cells)), "levels": _num(sum(g.e_lv[e] for e in er.edges)),
                "from_signal": er.start.signal, "to_signal": er.ep.signal, "note": er.note,
                "cycles": er.cycles, "cdc": False, "clock": clk}
        p["bits"] += 1
        if sl < p["slack"]:
            rt = _ratio(rep, mode, _clock_of(ctx, er.ep))
            cells = [g.e_cell[e] for e in er.edges if g.e_cell[e] >= 0 and g.e_cell[e] not in ix.seq_cells]
            p.update(slack=sl, delay=_num((er.arrival - ctx.sta.start_arrival(er.start)) * rt), arrival=_num(er.arrival * rt),
                     ops=len(set(cells)), levels=_num(sum(g.e_lv[e] for e in er.edges)),
                     from_signal=er.start.signal, to_signal=er.ep.signal, note=er.note, cycles=er.cycles)
    for er in res["cdc"]:
        if er.start is None:
            continue
        key = (er.start.group, er.ep.group)
        if key not in pairs:
            pairs[key] = {"id": f"{key[0]}→{key[1]}", "from": key[0], "to": key[1], "slack": None, "bits": 1,
                          "delay": None, "arrival": None, "ops": 0, "levels": None, "from_signal": er.start.signal,
                          "to_signal": er.ep.signal, "note": "clock-domain crossing (not timed)", "cycles": 1,
                          "cdc": True, "clock": er.ep.domain}


def overview(rep, mode=None, n_end: int = 16, n_src: int = 3, focus: str | None = None,
             direction: str = "in", limit: int = 14) -> dict:
    """Reg2Reg graph: nodes are register / port / memory groups, an edge S -> E is a combinational
    path from S to E (worst slack, delay, operator count).  Without `focus` it shows the `n_end`
    most critical endpoint groups with their `n_src` slowest sources; with `focus` it expands one
    group (`direction` 'in': its sources, 'out': the endpoints it feeds)."""
    mode, ctx, ix = _ctx(rep, mode)
    sta, g = ctx.sta, ctx.graph
    exc = getattr(rep, "_exceptions", None)
    rows = end_rows(rep, mode)
    by_group = {r["group"]: r for r in rows}
    pairs: dict = {}
    if focus is not None and focus not in ix.start_idx and focus not in ix.end_idx:
        raise ViewError(f"unknown register or port: {focus}")
    if focus is not None and direction == "out":
        if focus in ix.start_idx:
            res = sta.analyze(exc, annotate=False, start_filter=ix.start_idx[focus])
            _collect_pairs(rep, mode, ctx, ix, res, pairs)
        keep = sorted(pairs.values(), key=lambda p: (p["slack"] is None, p["slack"] or 0.0))[:limit]
        pairs = {(p["from"], p["to"]): p for p in keep}
        groups = [focus]
    else:
        groups = [focus] if focus is not None else [r["group"] for r in rows[:n_end]]
        groups = [x for x in groups if x in ix.end_idx]
        cands: dict = {}
        for E in groups:
            ends = [g.ends[i].node for i in ix.end_idx[E]]
            dist = _backward_dist(ctx, ix, ends)
            best: dict = {}
            for v, d in dist.items():
                sp = ix.start_of.get(v)
                if sp is not None and ctx.sta.start_arrival(sp) + d > best.get(sp.group, NEG):
                    best[sp.group] = ctx.sta.start_arrival(sp) + d
            ranked = [s for s, _ in sorted(best.items(), key=lambda kv: -kv[1])[:(n_src * 2 if focus else n_src)]]
            crit = by_group[E]["start_group"] if E in by_group else None
            # the ranking is an approximation: the engine's own critical source is always shown
            cands[E] = ([crit] if crit and crit in ix.start_idx else []) + [s for s in ranked if s != crit]
        by_src: dict = defaultdict(set)
        for E, ss in cands.items():
            for s in ss:
                by_src[s].add(E)
        for s, Es in by_src.items():
            eidx = [i for E in Es for i in ix.end_idx[E]]
            res = sta.analyze(exc, annotate=False, start_filter=ix.start_idx[s], end_filter=eidx)
            _collect_pairs(rep, mode, ctx, ix, res, pairs)
    names = set(groups)
    for (a, b) in pairs:
        names.add(a)
        names.add(b)
    nodes = [_group_node(ctx, ix, n, by_group) for n in sorted(names)]
    edges = sorted(pairs.values(), key=lambda p: (p["slack"] is None, p["slack"] or 0.0))
    crit = rows[0]["group"] if rows else None
    clk = ctx.tech.period
    return clean({"nodes": nodes, "edges": edges, "focus": focus, "direction": direction, "mode": mode,
                  "period_ps": clk, "critical_group": crit, "n_groups": len(rows),
                  "note": "slack and delays use the ensemble factor of the headline estimate"})


# ------------------------------------------------------------------------- operator graph
def _out_name(nl, c) -> tuple[str, int]:
    """(readable name of the signal an operator drives, its width).  Yosys-internal names
    ('~sshr@alu32.v:15') become 'line alu32.v:15'."""
    name = c.pretty_name
    width = 0
    for port, bits in c.conns.items():
        if c.dirs.get(port) == "output" and bits:
            ints = [b for b in bits if isinstance(b, int)]
            if ints:
                name, width = nl.bit_base(ints[0]), len(bits)
                break
    if name.startswith("~"):
        name = name[1:]
        if "@" in name:
            name = "line " + name.split("@", 1)[1]
    return name, width


def _src_lines(c) -> list:
    return [f"{Path(f).name}:{a}" + (f"-{b}" if b != a else "") for f, a, b in c.src]


def ops_view(rep, mode=None, end: str | None = None, start: str | None = None, max_ops: int = 220) -> dict:
    """Operator graph of the fan-in cone of endpoint group `end` (optionally only the paths that
    start at register / port group `start`).  Sources (left), operators (middle), sink (right);
    slack and arrival are those of the paths into `end`, so the operators of the critical path stand
    out and the others show their margin."""
    mode, ctx, ix = _ctx(rep, mode)
    g, sta, nl = ctx.graph, ctx.sta, ctx.nl
    if end is None or end not in ix.end_idx:
        raise ViewError(f"unknown endpoint group: {end}")
    if start is not None and start not in ix.start_idx:
        raise ViewError(f"unknown startpoint group: {start}")
    eidx = list(ix.end_idx[end])
    eset = set(eidx)
    res = sta.analyze(getattr(rep, "_exceptions", None), annotate=True,
                      start_filter=ix.start_idx[start] if start else None, end_filter=eidx)
    eps = res["endpoints"]
    if not eps:
        pairs = {}
        _collect_pairs(rep, mode, ctx, ix, res, pairs)
        msg = ("every path into this endpoint crosses a clock domain (not timed)" if pairs else
               "no timed path reaches this endpoint (constant, false-pathed or unconnected)")
        return clean({"nodes": [], "edges": [], "message": msg, "end": end, "start": start, "mode": mode})
    worst = eps[0]
    clk = _clock_of(ctx, worst.ep)
    per, win, rt = ctx.tech.period_for(clk), worst.window, _ratio(rep, mode, clk)
    e_slack, e_arr, e_dly = res["edge_slack"], res["edge_arrival"], res["edge_delay"]
    crit_edges = set(worst.edges)
    crit_cells = {g.e_cell[e] for e in crit_edges if g.e_cell[e] >= 0}

    ops: dict = {}                     # operator cell -> metrics
    links: dict = {}                   # (from key, to key) -> link
    srcs: dict = {}                    # source group -> {"arr", "signals", "kind"}
    snks: dict = {}                    # sink group  -> {"arr", "signals", "kind"}
    seq = ix.seq_cells

    def head(c):
        return ix.head.get(c, c)

    def add_link(a, b, bit, e, tag=""):
        if a == b:
            return
        L = links.get((a, b))
        if L is None:
            L = links[(a, b)] = {"bits": set(), "crit": False, "slack": POS, "names": set(), "tag": tag}
        if bit is not None:
            L["bits"].add(bit)
            L["names"].add(nl.bit_name(bit))
        L["slack"] = min(L["slack"], e_slack[e])
        if e in crit_edges:
            L["crit"] = True
        if tag and not L["tag"]:
            L["tag"] = tag

    for e in range(g.m):
        if e_slack[e] == POS:
            continue
        c = g.e_cell[e]
        u, d = g.e_src[e], g.e_dst[e]
        comb = c >= 0 and c not in seq
        c = head(c) if comb else c
        # where does the signal come from?
        sp = ix.start_of.get(u)
        skey = None
        sbit = g.bit_of[u]
        if sp is not None:
            skey = ("src", sp.group)
            s = srcs.setdefault(sp.group, {"arr": ctx.sta.start_arrival(sp), "signals": set(), "kind": sp.kind})
            s["arr"] = max(s["arr"], ctx.sta.start_arrival(sp))
            s["signals"].add(sp.signal)
        elif sbit >= 0:
            a = ix.driver.get(sbit)
            if a is not None:
                a = head(a)
                if a not in seq:
                    skey = ("op", a)
        if comb:
            m = ops.setdefault(c, {"slack": POS, "arr": NEG, "dly": 0.0, "crit": c in crit_cells})
            m["slack"] = min(m["slack"], e_slack[e])
            m["arr"] = max(m["arr"], e_arr[e])
            m["dly"] = max(m["dly"], e_dly[e])
            if skey is not None:
                add_link(skey, ("op", c), sbit if sbit >= 0 else None, e)
            ei = ix.end_of_node.get(d)
            if ei is not None and ei in eset:          # operator output is a primary output bit
                ep = g.ends[ei]
                sk = snks.setdefault(ep.group, {"arr": NEG, "signals": set(), "kind": ep.kind})
                sk["signals"].add(ep.signal)
                sk["arr"] = max(sk["arr"], e_arr[e])
                add_link(("op", c), ("snk", ep.group), g.bit_of[d] if g.bit_of[d] >= 0 else None, e)
        else:
            ei = ix.end_of_node.get(d)
            if ei is None or ei not in eset:
                continue
            ep = g.ends[ei]
            sk = snks.setdefault(ep.group, {"arr": NEG, "signals": set(), "kind": ep.kind})
            sk["signals"].add(ep.signal)
            sk["arr"] = max(sk["arr"], e_arr[e])
            if skey is not None:
                add_link(skey, ("snk", ep.group), sbit if sbit >= 0 else None, e, g.tags[g.e_tag[e]])

    # structural links the timing arcs do not show: the model absorbs inverters and merges chains of
    # AND / OR / adders into one tree, so an operator can read a net whose driver has no arc into it
    def weak(a, b, bit, slack):
        if a != b and (a, b) not in links:
            links[(a, b)] = {"bits": {bit}, "crit": False, "slack": slack, "names": {nl.bit_name(bit)}, "tag": "",
                             "weak": True}

    for c in list(ops):
        for x in [c] + sorted(m for m in ctx.builder.merged.get(c, ()) if m != c):
            cell = nl.cells[x]
            for port, bits in cell.conns.items():
                if cell.dirs.get(port) == "output":
                    continue
                for b in bits:
                    if not isinstance(b, int):
                        continue
                    sp = ix.bit_start.get(b)
                    if sp is not None:
                        if sp.group in srcs:
                            weak(("src", sp.group), ("op", c), b, ops[c]["slack"])
                        continue
                    a = ix.driver.get(b)
                    if a is not None and head(a) in ops:
                        weak(("op", head(a)), ("op", c), b, ops[c]["slack"])
    for grp in snks:
        dbits = set()
        for i in ix.end_idx[grp]:
            ep = g.ends[i]
            if ep.cell >= 0:
                dbits.update(b for b in nl.cells[ep.cell].conns.get("D", []) if isinstance(b, int))
            elif grp in nl.ports:
                dbits.update(b for b in nl.ports[grp].bits if isinstance(b, int))
        for b in dbits:
            a = ix.driver.get(b)
            if a is not None and head(a) in ops:
                weak(("op", head(a)), ("snk", grp), b, ops[head(a)]["slack"])

    # drop operators outside the requested size (most critical first); the critical path always stays
    total_ops = len(ops)
    truncated = total_ops > max_ops
    if truncated:
        keep = set(sorted(ops, key=lambda c: (c not in crit_cells, ops[c]["slack"]))[:max_ops])
        ops = {c: m for c, m in ops.items() if c in keep}
        links = {k: v for k, v in links.items()
                 if (k[0][0] != "op" or k[0][1] in keep) and (k[1][0] != "op" or k[1][1] in keep)}
        live_src = {k[0][1] for k in links if k[0][0] == "src"}
        live_snk = {k[1][1] for k in links if k[1][0] == "snk"}
        srcs = {k: v for k, v in srcs.items() if k in live_src}
        snks = {k: v for k, v in snks.items() if k in live_snk}

    def key_id(k):
        return f"{k[0]}:{k[1]}"

    # incremental delay of an operator = its latest output arrival minus the latest arrival of its inputs
    arr_of = {("op", c): m["arr"] for c, m in ops.items()}
    arr_of.update({("src", k): v["arr"] for k, v in srcs.items()})
    inc: dict = defaultdict(list)
    for (a, b) in links:
        if a in arr_of:
            inc[b].append(arr_of[a])

    nodes = []
    for k, v in sorted(srcs.items()):
        sig = sorted(v["signals"])
        nodes.append({"id": key_id(("src", k)), "kind": "src", "cat": v["kind"], "label": k,
                      "sub": sig[0] if len(sig) == 1 else f"{len(sig)} bits", "width": len(sig),
                      "arrival": _num(v["arr"] * rt), "slack": None, "delay": None, "lines": [], "type": v["kind"],
                      "crit": bool(worst.start and worst.start.group == k)})
    for c, m in ops.items():
        cell = nl.cells[c]
        sym, cat = op_style(cell.type)
        name, width = _out_name(nl, cell)
        pred = max(inc.get(("op", c), [0.0]))
        merged = sorted(ix_m for ix_m in ctx.builder.merged.get(c, ()) if ix_m != c)
        nodes.append({
            "id": key_id(("op", c)), "kind": "op", "cat": cat, "sym": sym, "type": cell.type.lstrip("$"),
            "label": sym, "sub": name + (f"[{width - 1}:0]" if width > 1 else ""), "width": width,
            "delay": _num(max(0.0, m["arr"] - pred) * rt), "arrival": _num(m["arr"] * rt),
            "slack": _num(_adj(m["slack"], per, win, rt)), "crit": bool(m["crit"]), "lines": _src_lines(cell),
            "cls": CLASSES[cell_class(cell)], "name": cell.pretty_name,
            "merged": [nl.cells[x].pretty_name for x in merged][:8]})
    worst_slack = _num(_adj(worst.slack, per, win, rt))
    for k, v in sorted(snks.items()):
        nodes.append({"id": key_id(("snk", k)), "kind": "snk", "cat": v["kind"], "label": k,
                      "sub": f"setup {worst.ep.setup * rt:.0f} ps" if v["kind"] != "output" else "output",
                      "width": len(v["signals"]), "arrival": _num(v["arr"] * rt if v["arr"] != NEG else None),
                      "slack": worst_slack, "delay": None, "lines": [], "type": v["kind"], "crit": k == end})
    edges = []
    for (a, b), L in links.items():
        names = sorted(L["names"])
        label = names[0] if len(names) == 1 else (f"{names[0]} …" if names else "")
        edges.append({"from": key_id(a), "to": key_id(b), "width": max(1, len(L["bits"])), "label": label,
                      "crit": bool(L["crit"]), "slack": _num(_adj(L["slack"], per, win, rt)) if L["slack"] != POS else None,
                      "tag": L["tag"], "weak": bool(L.get("weak"))})
    path = _path_dict(rep, mode, ctx, _path_report(1, worst, sta, nl))
    from ..advise import path_hints

    return clean({"nodes": nodes, "edges": edges, "end": end, "start": start, "mode": mode, "truncated": truncated,
                  "hints": path_hints(path),
                  "total_ops": total_ops, "shown_ops": len(ops), "path": path, "slack": worst_slack,
                  "period_ps": per, "clock": clk, "ratio": round(rt, 4),
                  "critical_start": worst.start.group if worst.start else None})


# ------------------------------------------------------------------------- source
def source_view(rep, mode=None) -> dict:
    mode, ctx, ix = _ctx(rep, mode)
    base = rep.results[mode]
    clk = ctx.sta.domains[0] if ctx.sta.domains else None
    per, rt = ctx.tech.period_for(clk), _ratio(rep, mode, clk)
    files = []
    for fpath, text in rep.sources.items():
        ls = _match_lines(base.line_slack, fpath)
        files.append({"path": fpath, "name": Path(fpath).name, "lines": text.splitlines(),
                      "slack": {str(k): [_num(_adj(v[0], per, 1.0, rt)), _num(v[1] * rt)] for k, v in ls.items()}})
    return clean({"files": files, "period_ps": per})
