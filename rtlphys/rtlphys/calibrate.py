"""From the placed bit-level netlist to a prediction of the synthesised + placed-and-routed design.

The BOG netlist is placed and timed for real, but it is not the netlist a synthesis tool
would produce: more logic levels (no restructuring, no complex gates) and only electrical
repair instead of timing optimisation.  Those differences are systematic, so they are removed
with two factors per netlist view, fitted on designs that went through a full flow:

    P_pred = a * P_cell + b * P_wire

    P_cell = minimum period of the same placement with zero wire RC   (logic + gate load)
    P_wire = P_placed - P_cell                                        (what the wires add)

`a` absorbs the logic-depth / sizing difference of the view, `b` the difference between the
wire-length-driven placement here and a timing-driven flow (buffering, sizing on long nets).
Without a calibration the prediction is the raw placed value (a = b = 1).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from .config import PLATFORM_DIR


def calib_path(platform: str) -> Path:
    return PLATFORM_DIR / f"{platform}.calib.json"


def load(platform: str) -> dict:
    p = calib_path(platform)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def _components(result: dict) -> dict:
    """clock -> (P_cell, P_wire) from a result.json."""
    out = {}
    tim = result.get("timing", {}).get("clocks", {})
    nw = result.get("timing_nowire", {}).get("clocks", {})
    for clk, c in tim.items():
        p = c.get("period_min")
        p0 = nw.get(clk, {}).get("period_min")
        if p and p0:
            out[clk] = (p0, max(0.0, p - p0))
    return out


def view_key(result: dict) -> str:
    """Calibration key: netlist view, plus '_rt' when the run used repair_timing (a different
    netlist on the critical paths, so a different factor) or '_nr' without any repair (unbuffered
    high-fanout nets: the raw period is pessimistic and is only used for ranking)."""
    mapper = result.get("netlist", {}).get("mapper", "sog")
    rep = result.get("options", {}).get("repair", "design")
    return mapper + {"timing": "_rt", "none": "_nr"}.get(rep, "")


def predict(result: dict, calibration: dict | None = None) -> dict:
    mapper = view_key(result)
    cal = calibration if calibration is not None else load(result.get("platform", ""))
    f = cal.get(mapper) if cal else None
    a, b = (f["a"], f["b"]) if f else (1.0, 1.0)
    unit = result.get("time_unit", "ps")
    clocks = {}
    for clk, (pc, pw) in _components(result).items():
        pp = a * pc + b * pw
        fmax = (1e6 / pp if unit == "ps" else 1e3 / pp) if pp > 0 else None
        clocks[clk] = {"period_min": round(pp, 4), "fmax_mhz": round(fmax, 1) if fmax else None,
                       "cell_part": round(a * pc, 4), "wire_part": round(b * pw, 4),
                       "wire_share": round(b * pw / pp, 3) if pp > 0 else None}
    return {"calibrated": bool(f), "view": mapper, "a": a, "b": b,
            "fit": {k: f[k] for k in ("n", "loo_mape_pct", "designs") if f and k in f},
            "clocks": clocks}


MIN_TWO_FACTOR = 6


def _fit(rows: list[tuple[float, float, float]]) -> tuple[float, float]:
    """Least squares on relative error: minimise sum ((a*pc + b*pw)/ref - 1)^2."""
    if not rows:
        return 1.0, 1.0
    # normal equations for x=[a,b] with features (pc/ref, pw/ref) and target 1
    s11 = sum((pc / r) ** 2 for pc, pw, r in rows)
    s22 = sum((pw / r) ** 2 for pc, pw, r in rows)
    s12 = sum((pc / r) * (pw / r) for pc, pw, r in rows)
    t1 = sum(pc / r for pc, pw, r in rows)
    t2 = sum(pw / r for pc, pw, r in rows)
    det = s11 * s22 - s12 * s12
    # two factors only with enough references: with a handful of designs they overfit
    # (measured: 4 designs, leave-one-out 21 % with a,b vs 17 % with one factor on SOG)
    if len(rows) >= MIN_TWO_FACTOR and abs(det) > 1e-12:
        a = (t1 * s22 - t2 * s12) / det
        b = (s11 * t2 - s12 * t1) / det
        if a > 0 and b > 0:
            return a, b
    # too few designs or a degenerate fit: one common scale factor
    k = t1 + t2
    q = sum(((pc + pw) / r) ** 2 for pc, pw, r in rows)
    k = k / q if q else 1.0
    return k, k


def fit(refs: list[dict]) -> dict:
    """refs: [{"result": <result.json path or dict>, "ref_period": float, "clock": optional}]
    -> {view: {"a", "b", "n", "loo_mape_pct", "designs"}}"""
    by_view: dict[str, list] = {}
    for r in refs:
        res = r["result"] if isinstance(r["result"], dict) else json.loads(Path(r["result"]).read_text())
        comps = _components(res)
        if not comps:
            continue
        clk = r.get("clock") or next(iter(comps))
        pc, pw = comps[clk]
        by_view.setdefault(view_key(res), []).append(
            (pc, pw, float(r["ref_period"]), res["design"]))
    out = {}
    # ensemble of views: geometric mean of the per-view calibrated predictions, scored
    # leave-one-design-out on the designs that have every view
    views = sorted(by_view)
    if len(views) >= 2:
        per = {v: {d: (pc, pw, ref) for pc, pw, ref, d in rows} for v, rows in by_view.items()}
        common = sorted(set.intersection(*(set(x) for x in per.values())))
        if len(common) >= 3:
            errs = []
            for d in common:
                prod = 1.0
                for v in views:
                    a, b = _fit([per[v][t] for t in common if t != d])
                    pc, pw, _ = per[v][d]
                    prod *= a * pc + b * pw
                errs.append(abs(prod ** (1 / len(views)) / per[views[0]][d][2] - 1))
            out["ensemble:" + "+".join(views)] = {
                "views": views, "n": len(common), "designs": common,
                "loo_mape_pct": round(100 * sum(errs) / len(errs), 1),
                "loo_per_design_pct": dict(zip(common, [round(100 * e, 1) for e in errs]))}
    for view, rows in by_view.items():
        data = [(pc, pw, ref) for pc, pw, ref, _ in rows]
        a, b = _fit(data)
        errs = []
        for i in range(len(data)):
            if len(data) < 2:
                break
            ai, bi = _fit(data[:i] + data[i + 1:])
            pc, pw, ref = data[i]
            errs.append(abs((ai * pc + bi * pw) / ref - 1))
        out[view] = {"a": round(a, 4), "b": round(b, 4), "n": len(data),
                     "loo_mape_pct": round(100 * sum(errs) / len(errs), 1) if errs else None,
                     "raw_mape_pct": round(100 * sum(abs((pc + pw) / ref - 1) for pc, pw, ref in data) / len(data), 1),
                     "designs": [d for *_, d in rows]}
    return out


def predict_ensemble(results: list[dict], calibration: dict | None = None) -> dict:
    """Combine the per-view predictions (geometric mean); the spread between views is shown as
    an uncertainty hint next to the leave-one-out error of the ensemble fit."""
    preds = [predict(r, calibration) for r in results]
    views = sorted(p["view"] for p in preds)
    cal = calibration if calibration is not None else load(results[0].get("platform", ""))
    ens = (cal or {}).get("ensemble:" + "+".join(views), {})
    unit = results[0].get("time_unit", "ps")
    clocks = {}
    for clk in preds[0]["clocks"]:
        vals = [p["clocks"][clk]["period_min"] for p in preds if clk in p["clocks"]]
        if not vals:
            continue
        g = math.prod(vals) ** (1 / len(vals))
        ws = [p["clocks"][clk]["wire_share"] or 0 for p in preds if clk in p["clocks"]]
        share = sum(ws) / len(ws)
        clocks[clk] = {"period_min": round(g, 4), "fmax_mhz": round((1e6 if unit == "ps" else 1e3) / g, 1),
                       "cell_part": round(g * (1 - share), 4), "wire_part": round(g * share, 4),
                       "wire_share": round(share, 3), "per_view": dict(zip([p["view"] for p in preds], vals)),
                       "spread_pct": round(100 * (max(vals) / min(vals) - 1), 1)}
    return {"calibrated": all(p["calibrated"] for p in preds), "view": "+".join(views), "a": None, "b": None,
            "ensemble": True, "fit": {k: ens[k] for k in ("n", "loo_mape_pct", "designs") if k in ens},
            "clocks": clocks}


def save(platform: str, fitted: dict) -> Path:
    cur = load(platform)
    cur.update(fitted)
    p = calib_path(platform)
    p.write_text(json.dumps(cur, indent=1), encoding="utf-8")
    return p
