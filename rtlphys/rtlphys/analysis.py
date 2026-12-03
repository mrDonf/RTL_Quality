"""Turn OpenSTA paths, DREAMPlace congestion maps and cell locations into RTL-level results:
per-path cell vs wire delay, path span on the die, RTL lines on each path, congestion hotspots
traced back to RTL lines (the cross-probing RTL Architect offers)."""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path

UNIT_SCALE = {"ps": 1e12, "ns": 1e9}


def _src_short(src: str) -> str:
    if not src:
        return ""
    f, _, line = src.rpartition(":")
    return f"{Path(f).name}:{line}"


def load_paths(path: Path | None) -> list[dict]:
    if not path or not Path(path).exists():
        return []
    try:
        return json.loads(Path(path).read_text(errors="replace")).get("checks", [])
    except json.JSONDecodeError:
        return []


def analyse_paths(checks: list[dict], nowire: list[dict], cells: dict, locs: dict,
                  unit: str) -> list[dict]:
    k = UNIT_SCALE.get(unit, 1e12)
    nw_by_end = {c["endpoint"]: c for c in nowire}
    out = []
    for c in checks:
        sp = c.get("source_path", [])
        cell_d = wire_d = 0.0
        clk = c.get("source_clock_path") or []
        if sp and clk:      # clock-to-Q of the launching register
            cell_d = (sp[0]["arrival"] - clk[-1]["arrival"]) * k
        stages = []
        span = 0.0
        prev = None
        for e in sp:
            if prev is not None:
                d = (e["arrival"] - prev["arrival"]) * k
                is_input = "capacitance" not in e
                if is_input:
                    wire_d += d
                    a, b = locs.get(prev.get("instance")), locs.get(e.get("instance"))
                    if a and b:
                        span += abs(a[0] - b[0]) + abs(a[1] - b[1])
                else:
                    cell_d += d
            if "capacitance" in e and e.get("instance"):
                inst = e["instance"]
                stages.append({"inst": inst, "cell": e.get("cell", ""),
                               "src": cells.get(inst, {}).get("src", ""),
                               "net": e.get("net", ""),
                               "arrival": round(e["arrival"] * k, 2),
                               "xy": locs.get(inst)})
            prev = e
        arr = c.get("data_arrival_time", 0) * k
        nw = nw_by_end.get(c["endpoint"])
        arr_nw = nw.get("data_arrival_time", 0) * k if nw else None
        lines = []
        for s in stages:
            if s["src"] and s["src"] not in lines:
                lines.append(s["src"])
        launch = (sp[0]["arrival"] * k) if sp else 0.0
        out.append({
            "startpoint": c.get("startpoint"), "endpoint": c.get("endpoint"),
            "group": c.get("path_group"),
            "slack": round(c.get("slack", 0) * k, 2),
            "arrival": round(arr, 2),
            "required": round(c.get("required_time", 0) * k, 2),
            "launch": round(launch, 2),
            "cell_delay": round(cell_d, 2),
            "wire_delay": round(wire_d, 2),          # RC delay of the nets (input-pin arcs)
            "arrival_nowire": round(arr_nw, 2) if arr_nw is not None else None,
            # total wire impact = RC delay + extra cell delay from wire load and slew
            "wire_impact": round(arr - arr_nw, 2) if arr_nw is not None else None,
            "levels": len(stages),
            "span_um": round(span, 2),
            "rtl_lines": [_src_short(x) for x in lines],
            "rtl_lines_full": lines,
            "stages": stages,
        })
    return out


def congestion_hotspots(cong: dict, cells: dict, locs: dict, threshold: float = 0.9,
                        top_lines: int = 20) -> dict:
    if not cong or "h_util" not in cong:
        return {}
    nbx, nby = cong["bins"]
    x0, y0, x1, y1 = cong["die_um"]
    bw, bh = (x1 - x0) / nbx, (y1 - y0) / nby
    util = [[max(cong["h_util"][i][j], cong["v_util"][i][j]) for j in range(nby)] for i in range(nbx)]
    flat = sorted(v for row in util for v in row)
    n = len(flat)

    def pct(p):
        return flat[min(n - 1, int(p * n))] if n else 0.0

    mean = sum(flat) / n if n else 0.0
    # absolute hotspots (>= threshold of the track capacity); without any, the densest 3 % of
    # the bins, so the designer still sees which logic concentrates the wiring
    relative = bool(flat) and flat[-1] < threshold
    thr = pct(0.97) if relative else threshold
    hot = {(i, j) for i in range(nbx) for j in range(nby) if util[i][j] >= thr and util[i][j] > 0}
    over = sum(1 for v in flat if v > 1.0)
    per_line = Counter()
    per_line_all = Counter()
    hot_cells = 0
    for inst, (x, y) in locs.items():
        src = cells.get(inst, {}).get("src", "")
        i = min(nbx - 1, max(0, int((x - x0) / bw)))
        j = min(nby - 1, max(0, int((y - y0) / bh)))
        if src:
            per_line_all[src] += 1
        if (i, j) in hot:
            hot_cells += 1
            if src:
                per_line[src] += 1
    lines = []
    for src, cnt in per_line.most_common(top_lines):
        lines.append({"src": _src_short(src), "src_full": src, "cells_in_hotspots": cnt,
                      "cells_total": per_line_all[src],
                      "share": round(cnt / max(1, per_line_all[src]), 3)})
    # Global (utilisation/floorplan-driven) vs local (logic-driven) congestion: when the
    # average demand is already near capacity the whole block is short of tracks; when the
    # average is low but a few bins overflow, specific logic (wide muxes, crossbars,
    # high-fanout nets) concentrates the wiring.
    p95 = pct(0.95)
    if over == 0 and p95 < threshold:
        kind = "none"
    elif mean >= 0.7:
        kind = "floorplan/utilization-induced"
    else:
        kind = "logic-induced"
    return {"threshold": round(thr, 3), "relative": relative, "mean": round(mean, 3), "p95": round(p95, 3),
            "max": round(flat[-1], 3) if flat else 0.0,
            "overflow_bins": over, "overflow_bins_pct": round(100 * over / max(1, n), 2),
            "hot_bins": len(hot), "cells_in_hotspots": hot_cells, "kind": kind,
            "lines": lines}


def bin_rtl_lines(cong: dict, cells: dict, locs: dict, top: int = 5, min_util: float = 0.5,
                  max_bins: int = 4000) -> dict:
    """Per congestion bin ("i,j"): cell count and the RTL lines with the most cells in it, for
    the bins at or above min_util x the map maximum (the app cross-probes from here)."""
    if not cong or "h_util" not in cong:
        return {}
    nbx, nby = cong["bins"]
    x0, y0, x1, y1 = cong["die_um"]
    bw, bh = (x1 - x0) / nbx, (y1 - y0) / nby
    util = {(i, j): max(cong["h_util"][i][j], cong["v_util"][i][j]) for i in range(nbx) for j in range(nby)}
    vmax = max(util.values()) if util else 0.0
    keep = sorted((k for k, v in util.items() if v >= min_util * vmax), key=lambda k: -util[k])[:max_bins]
    keep = set(keep)
    per = defaultdict(Counter)
    for inst, (x, y) in locs.items():
        i = min(nbx - 1, max(0, int((x - x0) / bw)))
        j = min(nby - 1, max(0, int((y - y0) / bh)))
        if (i, j) in keep:
            per[(i, j)][cells.get(inst, {}).get("src", "")] += 1
    out = {}
    for k in keep:
        c = per.get(k, Counter())
        out[f"{k[0]},{k[1]}"] = {"util": round(util[k], 3), "cells": sum(c.values()),
                                 "lines": [[s, n] for s, n in c.most_common(top) if s]}
    return out


def rtl_line_table(paths: list[dict], cells: dict, top: int = 30, counts: dict | None = None) -> list[dict]:
    """RTL lines ranked by the worst slack of the reported paths that cross them.
    counts: cells per RTL line (default: from `cells`; after ABC, from the generic netlist)."""
    worst = {}
    wire = defaultdict(float)
    count = counts if counts is not None else Counter(c["src"] for c in cells.values() if c.get("src"))
    for p in paths:
        for src in p["rtl_lines_full"]:
            if src not in worst or p["slack"] < worst[src]["slack"]:
                worst[src] = {"slack": p["slack"], "endpoint": p["endpoint"]}
        if p.get("wire_impact") is not None:
            for src in set(p["rtl_lines_full"]):
                wire[src] = max(wire[src], p["wire_impact"])
    rows = [{"src": _src_short(s), "src_full": s, "worst_slack": w["slack"],
             "endpoint": w["endpoint"], "cells": count.get(s, 0),
             "max_wire_impact": round(wire.get(s, 0.0), 2)} for s, w in worst.items()]
    rows.sort(key=lambda r: r["worst_slack"])
    return rows[:top]
