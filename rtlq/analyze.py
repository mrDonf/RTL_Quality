"""Orchestration: front-end -> timing graph -> STA -> structured results."""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .builder import Builder
from .netlist import Netlist
from .sta import NEG, POS, STA, EndpointResult, Exceptions
from .tech import Tech
from .yosys import FrontendOptions, run_frontends


@dataclass
class PathStep:
    cell: str
    cell_type: str
    desc: str
    src: list
    from_sig: str
    to_sig: str
    delay: float
    levels: float
    arrival: float


@dataclass
class PathReport:
    rank: int
    endpoint: str
    endpoint_group: str
    endpoint_kind: str
    startpoint: str
    startpoint_group: str
    startpoint_kind: str
    launch_clock: str | None
    capture_clock: str | None
    arrival: float
    required: float
    slack: float
    data_delay: float
    start_arrival: float
    setup: float
    gate_levels: float
    n_cells: int
    steps: list
    note: str = ""


@dataclass
class ModelResult:
    mode: str
    top: str
    tech: str
    clock_period: float
    min_period: float
    fmax_mhz: float
    wns: float
    tns: float
    n_endpoints: int
    n_violating: int
    critical_data_delay: float
    critical_levels: float
    paths: list
    cdc_paths: list
    loops: list
    warnings: list
    stats: dict
    line_slack: dict          # file -> {line: [slack, arrival]}
    runtime: dict
    domains: list
    graph_size: dict
    exceptions_applied: dict = field(default_factory=dict)
    endpoint_groups: dict = field(default_factory=dict)   # group -> worst (arrival+setup)
    clocks: dict = field(default_factory=dict)            # capture clock -> period / min period / slack
    untimed_endpoints: int = 0                            # endpoints reached only across clock domains

    def to_dict(self) -> dict:
        return asdict(self)


def _cap_clock(ep, domains) -> str | None:
    return ep.domain or (domains[0] if domains else None)


def _steps(sta: STA, nl: Netlist, edges: list, delays: list, start_arr: float) -> list:
    g = sta.g
    steps = []
    t = start_arr
    cur = None
    for k, e in enumerate(edges):
        c = g.e_cell[e]
        d = delays[k] if k < len(delays) else sta.ed[e]
        lv = g.e_lv[e]
        if d != sta.ed[e] and sta.tg[g.e_dst[e]] > 0:
            lv += round((d - sta.ed[e]) / sta.tg[g.e_dst[e]])
        t += d
        src_lbl = g.label[g.e_src[e]]
        dst_lbl = g.label[g.e_dst[e]]
        if cur is not None and cur["c"] == c:
            cur["d"] += d
            cur["lv"] += lv
            cur["t"] = t
            if dst_lbl:
                cur["to"] = dst_lbl
            continue
        if cur is not None:
            steps.append(cur)
        cur = {"c": c, "d": d, "lv": lv, "t": t, "from": src_lbl or (steps[-1]["to"] if steps else ""),
               "to": dst_lbl or "", "tag": g.tags[g.e_tag[e]]}
    if cur is not None:
        steps.append(cur)
    out = []
    for s in steps:
        if s["c"] >= 0:
            cell = nl.cells[s["c"]]
            name, ctype, src = cell.pretty_name, cell.type, [f"{Path(f).name}:{a}" + (f"-{b}" if b != a else "")
                                                             for f, a, b in cell.src]
        else:
            name, ctype, src = "-", "-", []
        out.append(PathStep(name, ctype, s["tag"], src, s["from"], s["to"] or "(internal)",
                            round(s["d"], 2), round(s["lv"], 1), round(s["t"], 2)))
    return out


def _path_report(rank, r: EndpointResult, sta, nl) -> PathReport:
    sp = r.start
    start_arr = sp.arrival if sp else 0.0
    steps = _steps(sta, nl, r.edges, r.delays, start_arr)
    lv = sum(s.levels for s in steps)
    ncell = len({s.cell for s in steps if s.cell != "-"})
    return PathReport(
        rank=rank, endpoint=r.ep.signal, endpoint_group=r.ep.group, endpoint_kind=r.ep.kind,
        startpoint=sp.signal if sp else "?", startpoint_group=sp.group if sp else "?",
        startpoint_kind=sp.kind if sp else "?", launch_clock=sp.domain if sp else None,
        capture_clock=r.ep.domain, arrival=round(r.arrival, 2), required=round(r.required, 2),
        slack=round(r.slack, 2), data_delay=round(r.arrival - start_arr, 2), start_arrival=round(start_arr, 2),
        setup=round(r.ep.setup, 2), gate_levels=round(lv, 1), n_cells=ncell, steps=steps, note=r.note)


@dataclass
class GraphContext:
    """Objects behind a ModelResult, kept only on request (`keep_graph`) for interactive viewers
    (rtlq gui): the netlist, the timing graph, the STA and its per-endpoint results."""
    nl: Netlist
    tech: Tech
    builder: Builder
    graph: object
    sta: STA
    endpoints: list                   # EndpointResult, worst slack first
    cell_slack: dict                  # cell index -> worst slack of its arcs (ps)
    cell_arr: dict                    # cell index -> latest arrival at its arcs (ps)


def analyze_netlist(nl: Netlist, tech: Tech, mode: str, top_k: int = 5, exceptions: Exceptions | None = None,
                    group_paths: bool = True, frontend_warnings=None, frontend_time=0.0,
                    keep_graph: bool = False) -> ModelResult:
    t0 = time.time()
    b = Builder(nl, tech, mode)
    g = b.build()
    t1 = time.time()
    sta = STA(g, tech, nl)
    res = sta.analyze(exceptions)
    t2 = time.time()
    eps: list[EndpointResult] = res["endpoints"]
    domains = res["domains"]
    # worst path per endpoint group (e.g. one entry per register / port vector)
    picked, seen = [], set()
    for r in eps:
        key = r.ep.group if group_paths else r.ep.signal
        if key in seen:
            continue
        seen.add(key)
        picked.append(r)
        if len(picked) >= top_k:
            break
    paths = [_path_report(i + 1, r, sta, nl) for i, r in enumerate(picked)]
    cdc = [_path_report(i + 1, r, sta, nl) for i, r in enumerate(res["cdc"][:3])]
    # min period: worst (arrival + setup + uncertainty) / number of capture periods available
    # (fraction of a cycle for opposite-edge paths, N cycles for a multicycle-N path)
    min_period = 0.0
    clocks: dict[str, dict] = {}
    ep_need = []                      # (capture clock, need, window) per endpoint, for the ensemble
    for r in eps:
        cap = _cap_clock(r.ep, domains)
        need = (r.arrival + r.ep.setup + tech.uncertainty) / r.window
        ep_need.append((cap, need, r.window))
        min_period = max(min_period, need)
        ck = clocks.setdefault(cap or "*", {"period_ps": tech.period_for(cap), "min_period_ps": 0.0,
                                            "wns_ps": POS, "n_endpoints": 0, "n_violating": 0})
        ck["min_period_ps"] = max(ck["min_period_ps"], need)
        ck["wns_ps"] = min(ck["wns_ps"], r.slack)
        ck["n_endpoints"] += 1
        ck["n_violating"] += r.slack < 0
    for ck in clocks.values():
        ck["min_period_ps"] = round(ck["min_period_ps"], 2)
        ck["fmax_mhz"] = round(1e6 / ck["min_period_ps"], 2) if ck["min_period_ps"] > 0 else 0.0
        ck["wns_ps"] = round(ck["wns_ps"], 2)
    groups: dict[str, float] = {}
    for r in eps:
        need = r.arrival + r.ep.setup
        if need > groups.get(r.ep.group, NEG):
            groups[r.ep.group] = round(need, 2)
    wns = min((r.slack for r in eps), default=0.0)
    tns = sum(r.slack for r in eps if r.slack < 0)
    nviol = sum(1 for r in eps if r.slack < 0)
    crit = eps[0] if eps else None
    # line-level annotation (slack / arrival of the worst arc of each RTL line); the STA computes
    # it per exception scenario, so false / multicycle / cross-domain paths are not mixed in
    e_slack, e_arr = res["edge_slack"], res["edge_arrival"]
    cell_slack: dict[int, float] = {}
    cell_arr: dict[int, float] = {}
    for e in range(g.m):
        c = g.e_cell[e]
        if c < 0:
            continue
        s = e_slack[e]
        if s == POS:
            continue
        if s < cell_slack.get(c, POS):
            cell_slack[c] = s
        if e_arr[e] > cell_arr.get(c, NEG):
            cell_arr[c] = e_arr[e]
    for head, mem in b.merged.items():
        if head in cell_slack:
            for c in mem:
                cell_slack[c] = min(cell_slack.get(c, POS), cell_slack[head])
                cell_arr[c] = max(cell_arr.get(c, NEG), cell_arr.get(head, NEG))
    line_slack: dict[str, dict] = defaultdict(dict)
    for c, s in cell_slack.items():
        for f, l0, l1 in nl.cells[c].src:
            for ln in range(l0, l1 + 1) if l1 - l0 < 50 else (l0,):
                cur = line_slack[f].get(ln)
                if cur is None or s < cur[0]:
                    line_slack[f][ln] = [round(s, 2), round(cell_arr.get(c, 0.0), 2)]
    loops = []
    for comp in res["loops"][:10]:
        names = sorted({g.label[v] for v in comp if g.label[v]})
        loops.append(names[:12])
    warnings = list(frontend_warnings or []) + b.warnings
    if loops:
        warnings.append(f"{len(res['loops'])} combinational loop(s) detected and cut for analysis")
    untimed = len(res["cdc_only_endpoints"])
    if untimed:
        pairs = sorted({f"{r.start.domain if r.start else '?'} -> {_cap_clock(r.ep, domains)}" for r in res["cdc"]})
        warnings.insert(0, f"{untimed} endpoint(s) are reached only through clock-domain crossings "
                           f"({', '.join(pairs[:4])}{' ...' if len(pairs) > 4 else ''}) and are NOT timed; "
                           "if these clocks are synchronous, check how the clock network is described")
    unknown_clk = sorted(set(tech.clock_periods) - set(domains))
    if unknown_clk:
        warnings.append(f"clock period given for {', '.join(unknown_clk)} but the design clocks are "
                        f"{', '.join(domains) or 'none'}")
    stats = {k: v for k, v in sorted(b.stats.items())}
    exc = {}
    if exceptions and not exceptions.empty():
        exc = {"false_paths": exceptions.false_paths, "multicycle": exceptions.multicycle,
               "disable_cells": exceptions.disable_cells}
    out = ModelResult(
        mode=mode, top=nl.top, tech=tech.name, clock_period=tech.period,
        min_period=round(min_period, 2), fmax_mhz=round(1e6 / min_period, 2) if min_period > 0 else 0.0,
        wns=round(wns, 2), tns=round(tns, 2), n_endpoints=len(eps), n_violating=nviol,
        critical_data_delay=round(crit.arrival - (crit.start.arrival if crit and crit.start else 0.0), 2) if crit else 0.0,
        critical_levels=paths[0].gate_levels if paths else 0.0,
        paths=paths, cdc_paths=cdc, loops=loops, warnings=warnings, stats=stats,
        line_slack={k: v for k, v in line_slack.items()},
        runtime={"frontend_s": round(frontend_time, 3), "graph_s": round(t1 - t0, 3), "sta_s": round(t2 - t1, 3)},
        domains=res["domains"], graph_size={"nodes": g.n, "edges": g.m, "startpoints": len(g.starts),
                                            "endpoints": len(g.ends)},
        exceptions_applied=exc, endpoint_groups=groups, clocks=clocks, untimed_endpoints=untimed,
    )
    out._ep_need = ep_need            # not serialised (one entry per endpoint)
    out._ctx = GraphContext(nl, tech, b, g, sta, eps, cell_slack, cell_arr) if keep_graph else None
    return out


@dataclass
class DesignReport:
    files: list
    top: str
    tech: dict
    results: dict                 # mode -> ModelResult
    estimate: dict                # final numbers
    sources: dict = field(default_factory=dict)
    llm: dict | None = None
    calibration: dict | None = None
    suggestions: list = field(default_factory=list)   # rule-based RTL change suggestions (rtlq.advise)

    def to_dict(self) -> dict:
        return {
            "files": self.files, "top": self.top, "tech": self.tech,
            "estimate": self.estimate,
            "results": {k: v.to_dict() for k, v in self.results.items()},
            "suggestions": self.suggestions,
            "llm": self.llm, "calibration": self.calibration,
        }


def analyze_design(files: list[str], tech: Tech, top: str | None = None, modes=("word", "sog"),
                   top_k: int = 5, exceptions: Exceptions | None = None, fe_opts: FrontendOptions | None = None,
                   calibration=None, group_paths: bool = True, keep_graph: bool = False,
                   progress=None) -> DesignReport:
    """`keep_graph` keeps the netlist / timing graph / STA behind each result (for interactive
    viewers); `progress(stage)` is called with 'frontend' and 'timing' when those steps start."""
    fe_opts = fe_opts or FrontendOptions(top=top)
    if top and not fe_opts.top:
        fe_opts.top = top
    if calibration is None:
        from .calibrate import Calibration
        calibration = Calibration.from_tech(tech)
    if progress:
        progress("frontend")
    fes = run_frontends(files, list(modes), fe_opts)
    if progress:
        progress("timing")
    sources = {}
    for f in files:
        try:
            sources[str(Path(f).resolve())] = Path(f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    rep = _report_from_frontends(fes, files, tech, tuple(modes), top_k, exceptions, calibration, group_paths,
                                 keep_graph)
    rep.sources = sources
    rep._fe_opts = fe_opts
    return rep


def _report_from_frontends(fes, files, tech, modes, top_k, exceptions, calibration, group_paths,
                           keep_graph: bool = False) -> DesignReport:
    results = {}
    found_top = None
    for mode in modes:
        fr = fes[mode]
        found_top = fr.top
        nl = Netlist(fr.netlist_json, fr.top)
        tm = calibration.tech_for(tech, mode) if calibration else tech
        results[mode] = analyze_netlist(nl, tm, mode, top_k, exceptions, group_paths,
                                        fr.warnings if mode == modes[0] else [], fr.runtime_s, keep_graph)
    est = combine(results, tech, calibration)
    rep = DesignReport(files=[str(Path(f).resolve()) for f in files], top=found_top or "?",
                       tech=tech.summary(), results=results, estimate=est,
                       calibration=calibration.describe() if calibration else None)
    from .advise import suggest

    rep.suggestions = suggest(rep)
    # kept (not serialised) so that the same netlists can be re-analysed without Yosys
    rep._fe, rep._tech, rep._calib, rep._exceptions = fes, tech, calibration, exceptions
    rep._options = {"modes": modes, "top_k": top_k, "group_paths": group_paths, "keep_graph": keep_graph}
    return rep


def merge_exceptions(*excs) -> Exceptions:
    out = Exceptions()
    for e in excs:
        if e is None:
            continue
        out.false_paths += list(e.false_paths)
        out.multicycle += list(e.multicycle)
        out.disable_cells += list(e.disable_cells)
    return out


def reanalyze(rep: DesignReport, extra_exceptions: Exceptions | None = None, replace: bool = False) -> DesignReport:
    """Re-run graph construction and STA on the netlists of `rep` (no new Yosys run), with the same
    technology, calibration and options.  `extra_exceptions` are added to the report's own
    exceptions (user exceptions are kept), or replace them when `replace` is true."""
    opts = rep._options
    exc = extra_exceptions if replace else merge_exceptions(rep._exceptions, extra_exceptions)
    out = _report_from_frontends(rep._fe, rep.files, rep._tech, opts["modes"], opts["top_k"], exc, rep._calib,
                                 opts["group_paths"], opts.get("keep_graph", False))
    out.sources = rep.sources
    out._fe_opts = getattr(rep, "_fe_opts", None)
    return out


def combine(results: dict, tech: Tech, calibration=None) -> dict:
    """Final estimate.  The word-level operator model is the nominal estimator
    (it emulates timing-driven datapath synthesis); the bit-level SOG model is a
    structural cross-check (RTL-Timer-style multi-representation).  A fitted
    calibration (see `rtlq calibrate`) can combine their features."""
    w = results.get("word")
    s = results.get("sog")
    base = w or s
    est = {
        "nominal_min_period_ps": base.min_period,
        "nominal_fmax_mhz": base.fmax_mhz,
        "critical_data_delay_ps": base.critical_data_delay,
        "critical_gate_levels": base.critical_levels,
        "wns_ps": base.wns, "tns_ps": base.tns,
        "clock_period_ps": tech.period,
        "critical_endpoint": base.paths[0].endpoint if base.paths else None,
        "critical_startpoint": base.paths[0].startpoint if base.paths else None,
        "model": base.mode,
    }
    if w and s:
        est["sog_min_period_ps"] = s.min_period
        ratio = (s.min_period / w.min_period) if w.min_period > 0 else 1.0
        est["sog_to_word_ratio"] = round(ratio, 3)
        est["model_agreement"] = ("n/a" if not (w.min_period > 0 and s.min_period > 0) else
                                  "good" if 0.8 <= ratio <= 1.25 else ("fair" if 0.65 <= ratio <= 1.6 else "poor"))
        est["range_ps"] = [round(min(w.min_period, s.min_period), 1), round(max(w.min_period, s.min_period), 1)]
    # per capture clock: nominal min period (calibrated ensemble when available)
    ratio = {}
    clocks = {}
    pred = calibration.predict(results, tech) if calibration else None
    for ck, bc in base.clocks.items():
        p = bc["min_period_ps"]
        if pred is not None:
            pw = w.clocks.get(ck, {}).get("min_period_ps") if w else None
            ps = s.clocks.get(ck, {}).get("min_period_ps") if s else None
            pc = calibration.combine(pw, ps)
            if pc is not None:
                p = pc
        ratio[ck] = (p / bc["min_period_ps"]) if bc["min_period_ps"] > 0 else 1.0
        clocks[ck] = {"period_ps": bc["period_ps"], "min_period_ps": round(p, 2),
                      "fmax_mhz": round(1e6 / p, 2) if p > 0 else 0.0}
    if pred is not None:
        # calibrated ensemble becomes the nominal estimate
        est["nominal_min_period_ps"] = round(pred, 2)
        est["nominal_fmax_mhz"] = round(1e6 / pred, 2) if pred > 0 else 0.0
        est["model"] = "calibrated ensemble" if (w and s) else f"calibrated {base.mode}"
        est["calibration"] = calibration.describe()
        loo = est["calibration"].get("loo_mape_pct")
        if loo:
            est["expected_error_pct"] = loo
    # slack / TNS / violations from ONE source: every endpoint of the nominal model, its arrival
    # scaled by the ensemble factor of its capture clock, against that clock's own period
    # (window = capture periods available: <1 for opposite-edge paths, N for multicycle-N)
    slacks, per_ck = [], {}
    for cap, need, win in getattr(base, "_ep_need", []):
        key = cap or "*"
        sl = win * (tech.period_for(cap) - need * ratio.get(key, 1.0))
        slacks.append(sl)
        if sl < per_ck.get(key, POS):
            per_ck[key] = sl
    for ck, v in clocks.items():
        v["wns_ps"] = round(per_ck.get(ck, v["period_ps"]), 2)
    est["wns_ps"] = round(min(slacks), 2) if slacks else 0.0
    est["tns_ps"] = round(sum(x for x in slacks if x < 0), 2)
    est["n_violating"] = sum(1 for x in slacks if x < 0)
    est["n_endpoints"] = len(slacks)
    est["clocks"] = clocks
    est["untimed_endpoints"] = base.untimed_endpoints
    return est


def design_features(results: dict) -> dict:
    """Feature vector used by calibration (MasterRTL/RTL-Timer style)."""
    w = results.get("word")
    s = results.get("sog")
    f = {}
    for tag, r in (("w", w), ("s", s)):
        if r is None:
            continue
        f[f"{tag}_period"] = r.min_period
        f[f"{tag}_data"] = r.critical_data_delay
        f[f"{tag}_levels"] = r.critical_levels
        f[f"{tag}_ncells"] = r.paths[0].n_cells if r.paths else 0
    if w:
        st = Counter(w.stats)
        f["n_mult"] = st.get("_multipliers", 0)
        f["ff_bits"] = st.get("_ff_bits", 0)
    return f
