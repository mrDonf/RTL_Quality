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

    def to_dict(self) -> dict:
        return asdict(self)


def _period_frac(sp, ep) -> float:
    lph = sp.phase if (sp is not None and sp.domain) else 0.0
    f = (ep.phase - lph) % 1.0
    return 1.0 if f <= 1e-9 else f


def _steps(sta: STA, nl: Netlist, edges: list, eff: list, start_arr: float) -> list:
    g = sta.g
    steps = []
    t = start_arr
    cur = None
    for e in edges:
        c = g.e_cell[e]
        d = eff[e]
        lv = g.e_lv[e]
        if eff[e] != sta.ed[e] and sta.tg[g.e_dst[e]] > 0:
            lv += round((eff[e] - sta.ed[e]) / sta.tg[g.e_dst[e]])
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


def _path_report(rank, r: EndpointResult, sta, nl, eff) -> PathReport:
    sp = r.start
    start_arr = sp.arrival if sp else 0.0
    steps = _steps(sta, nl, r.edges, eff, start_arr)
    lv = sum(s.levels for s in steps)
    ncell = len({s.cell for s in steps if s.cell != "-"})
    return PathReport(
        rank=rank, endpoint=r.ep.signal, endpoint_group=r.ep.group, endpoint_kind=r.ep.kind,
        startpoint=sp.signal if sp else "?", startpoint_group=sp.group if sp else "?",
        startpoint_kind=sp.kind if sp else "?", launch_clock=sp.domain if sp else None,
        capture_clock=r.ep.domain, arrival=round(r.arrival, 2), required=round(r.required, 2),
        slack=round(r.slack, 2), data_delay=round(r.arrival - start_arr, 2), start_arrival=round(start_arr, 2),
        setup=round(r.ep.setup, 2), gate_levels=round(lv, 1), n_cells=ncell, steps=steps, note=r.note)


def analyze_netlist(nl: Netlist, tech: Tech, mode: str, top_k: int = 5, exceptions: Exceptions | None = None,
                    group_paths: bool = True, frontend_warnings=None, frontend_time=0.0) -> ModelResult:
    t0 = time.time()
    b = Builder(nl, tech, mode)
    g = b.build()
    t1 = time.time()
    sta = STA(g, tech, nl)
    res = sta.analyze(exceptions)
    t2 = time.time()
    eps: list[EndpointResult] = res["endpoints"]
    eff = res["eff"]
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
    paths = [_path_report(i + 1, r, sta, nl, eff) for i, r in enumerate(picked)]
    cdc = [_path_report(i + 1, r, sta, nl, eff) for i, r in enumerate(res["cdc"][:3])]
    # min period: worst (arrival + setup + uncertainty) / fraction-of-cycle
    min_period = 0.0
    for r in eps:
        if r.note.startswith("multicycle"):
            continue
        need = (r.arrival + r.ep.setup + tech.uncertainty) / _period_frac(r.start, r.ep)
        min_period = max(min_period, need)
    groups: dict[str, float] = {}
    for r in eps:
        need = r.arrival + r.ep.setup
        if need > groups.get(r.ep.group, NEG):
            groups[r.ep.group] = round(need, 2)
    wns = min((r.slack for r in eps), default=0.0)
    tns = sum(r.slack for r in eps if r.slack < 0)
    nviol = sum(1 for r in eps if r.slack < 0)
    crit = eps[0] if eps else None
    # line-level annotation (slack / arrival of the worst arc of each RTL line)
    arr, req = res["arr"], res["req"]
    cell_slack: dict[int, float] = {}
    cell_arr: dict[int, float] = {}
    for e in range(g.m):
        c = g.e_cell[e]
        if c < 0:
            continue
        a = arr[g.e_src[e]]
        rq = req[g.e_dst[e]]
        if a == NEG or rq == POS:
            continue
        s = rq - (a + eff[e])
        if s < cell_slack.get(c, POS):
            cell_slack[c] = s
        at = a + eff[e]
        if at > cell_arr.get(c, NEG):
            cell_arr[c] = at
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
    stats = {k: v for k, v in sorted(b.stats.items())}
    exc = {}
    if exceptions and not exceptions.empty():
        exc = {"false_paths": exceptions.false_paths, "multicycle": exceptions.multicycle,
               "disable_cells": exceptions.disable_cells}
    return ModelResult(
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
        exceptions_applied=exc, endpoint_groups=groups,
    )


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

    def to_dict(self) -> dict:
        return {
            "files": self.files, "top": self.top, "tech": self.tech,
            "estimate": self.estimate,
            "results": {k: v.to_dict() for k, v in self.results.items()},
            "llm": self.llm, "calibration": self.calibration,
        }


def analyze_design(files: list[str], tech: Tech, top: str | None = None, modes=("word", "sog"),
                   top_k: int = 5, exceptions: Exceptions | None = None, fe_opts: FrontendOptions | None = None,
                   calibration=None, group_paths: bool = True) -> DesignReport:
    fe_opts = fe_opts or FrontendOptions(top=top)
    if top and not fe_opts.top:
        fe_opts.top = top
    results = {}
    found_top = top
    if calibration is None:
        from .calibrate import Calibration
        calibration = Calibration.from_tech(tech)
    fes = run_frontends(files, list(modes), fe_opts)
    for mode in modes:
        fr = fes[mode]
        found_top = fr.top
        nl = Netlist(fr.netlist_json, fr.top)
        tm = calibration.tech_for(tech, mode) if calibration else tech
        results[mode] = analyze_netlist(nl, tm, mode, top_k, exceptions, group_paths,
                                        fr.warnings if mode == modes[0] else [], fr.runtime_s)
    est = combine(results, tech, calibration)
    sources = {}
    for f in files:
        try:
            sources[str(Path(f).resolve())] = Path(f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    return DesignReport(files=[str(Path(f).resolve()) for f in files], top=found_top or "?",
                        tech=tech.summary(), results=results, estimate=est, sources=sources,
                        calibration=calibration.describe() if calibration else None)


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
        est["model_agreement"] = "good" if 0.8 <= ratio <= 1.25 else ("fair" if 0.65 <= ratio <= 1.6 else "poor")
        est["range_ps"] = [round(min(w.min_period, s.min_period), 1), round(max(w.min_period, s.min_period), 1)]
    if calibration is not None:
        pred = calibration.predict(results, tech)
        if pred is not None:
            # calibrated ensemble becomes the nominal estimate
            est["nominal_min_period_ps"] = round(pred, 2)
            est["nominal_fmax_mhz"] = round(1e6 / pred, 2) if pred > 0 else 0.0
            est["wns_ps"] = round(tech.period - pred, 2)
            est["model"] = "calibrated ensemble" if (w and s) else f"calibrated {base.mode}"
            est["calibration"] = calibration.describe()
            loo = est["calibration"].get("loo_mape_pct")
            if loo:
                est["expected_error_pct"] = loo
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
