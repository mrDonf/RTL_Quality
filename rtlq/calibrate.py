"""Calibration of the analytical timing model against ground-truth timing.

Like MasterRTL / RTL-Timer, a small amount of labelled data (designs synthesised, or placed and
routed, ONCE with the target flow/library) is used to correct systematic model bias.  Instead
of a black-box regressor we fit a handful of physically meaningful factors:

    * one multiplicative factor per delay class (logic, xor, arith, mult, mux, seq, wire)
      for each representation (word-level operator graph, bit-level SOG);
    * when the technology has an interconnect model (`wire:`), the exponent of the design-size
      term of the wire delay, (design_size / size_ref) ** size_exp (chosen on a grid);
    * an ensemble weight w combining both representations (geometric mean):
          T = exp(w*ln T_word + (1-w)*ln T_sog)

Few parameters => works with a few dozen labelled designs; leave-one-out (LOO) error is reported
so users can judge the expected accuracy on unseen designs.  Designs can carry a weight (for
instance to emphasise the size range a calibration is meant for).
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from .builder import Builder
from .graph import CARRY, CLASSES, LOAD, WIRE
from .netlist import Netlist
from .sta import STA
from .tech import Tech
from .yosys import FrontendOptions, run_frontends

NCLS = len(CLASSES)
EXP_GRID = (0.0, 0.25, 0.5, 0.75, 1.0)


# ------------------------------------------------------------- data model
@dataclass
class Sample:
    name: str
    files: list
    top: str
    truth: float
    include_dirs: list = field(default_factory=list)
    defines: dict = field(default_factory=dict)
    weight: float = 1.0


def read_truth(path: str) -> list[Sample]:
    """Ground-truth minimum clock periods, one design per row.

    * CSV with columns ``name,files,top,period_ps`` (files separated by ';', relative to the CSV)
      and the optional columns ``incdirs`` (';'-separated), ``defines`` (``A=1;B``) and ``weight``;
    * or JSON ``{"designs_dir": "...", "rows": [{"design": top, "file": path, "ref": period_ps}, ...]}``.
    """
    p = Path(path)
    out = []
    if p.suffix.lower() == ".json":
        d = json.loads(p.read_text())
        for r in d.get("rows", []):
            if "error" in r or not r.get("ref"):
                continue
            f = r.get("file") or str(Path(d.get("designs_dir", "examples/bench")) / f"{r['design']}.v")
            if not Path(f).exists():
                continue
            out.append(Sample(r["design"], [f], r["design"], float(r["ref"])))
        return out

    def paths(txt):
        xs = [x.strip() for x in (txt or "").split(";") if x.strip()]
        return [str((p.parent / x).resolve()) if not Path(x).is_absolute() else x for x in xs]

    with open(p, newline="") as fh:
        for row in csv.DictReader(fh):
            defs = {}
            for d in (row.get("defines") or "").split(";"):
                if d.strip():
                    k, _, v = d.strip().partition("=")
                    defs[k] = v
            out.append(Sample(row.get("name") or row["top"], paths(row["files"]), row["top"],
                              float(row["period_ps"]), paths(row.get("incdirs")), defs,
                              float(row.get("weight") or 1.0)))
    return out


@dataclass
class PathVec:
    const: float               # start arrival + setup (+uncertainty), unscaled, without wire
    cls: list                  # per-class delay along the path (wire included, at the build exponent)
    frac: float = 1.0


@dataclass
class DesignCache:
    name: str
    truth: float
    paths: dict = field(default_factory=dict)   # mode -> [PathVec]
    size: float = 0.0                           # design size (bit-level gates)
    weight: float = 1.0

    def predict(self, mode: str, scale: list, wire_mult: float = 1.0) -> float:
        """Minimum period with the given class factors; `wire_mult` rescales the wire class (used
        to move the size exponent away from the one the vectors were built with)."""
        best = 0.0
        sc = list(scale)
        if wire_mult != 1.0:
            sc[WIRE] = sc[WIRE] * wire_mult
        for pv in self.paths.get(mode, []):
            v = (pv.const + sum(s * d for s, d in zip(sc, pv.cls))) / pv.frac
            if v > best:
                best = v
        return best

    def to_json(self) -> dict:
        return {"name": self.name, "truth": self.truth, "size": self.size, "weight": self.weight,
                "paths": {m: [[pv.const, pv.frac] + pv.cls for pv in v] for m, v in self.paths.items()}}

    @classmethod
    def from_json(cls, d: dict) -> "DesignCache":
        dc = cls(d["name"], d["truth"], size=d.get("size", 0.0), weight=d.get("weight", 1.0))
        for m, v in d["paths"].items():
            dc.paths[m] = [PathVec(r[0], list(r[2:]) + [0.0] * (NCLS - len(r[2:])), r[1]) for r in v]
        return dc


def _prune(vecs: list) -> list:
    """Drop duplicate and dominated path vectors (never critical whatever the positive factors)."""
    uniq = {}
    for pv in vecs:
        key = (round(pv.const, 3), round(pv.frac, 4), tuple(round(x, 3) for x in pv.cls))
        uniq[key] = pv
    vs = sorted(uniq.values(), key=lambda p: -(p.const + sum(p.cls)) / p.frac)
    keep = []
    for pv in vs:
        dom = False
        for q in keep:
            if q.frac <= pv.frac and q.const >= pv.const and all(a >= b for a, b in zip(q.cls, pv.cls)):
                dom = True
                break
        if not dom:
            keep.append(pv)
    return keep


def _path_vectors(sta: STA, top_k: int = 12, uncertainty: float = 0.0) -> list:
    """Class decomposition of the worst path of the top_k endpoint groups (unscaled delays)."""
    g = sta.g
    res = sta.analyze(annotate=False)
    eps = res["endpoints"]
    out = []
    seen = set()
    for r in eps[: max(top_k, 1) * 4]:
        if len(out) >= top_k:
            break
        key = r.ep.group
        if key in seen:
            continue
        seen.add(key)
        vec = [0.0] * NCLS
        for e, d in zip(r.edges, r.delays):
            vec[g.e_cls[e]] += g.e_d[e]
            vec[WIRE] += g.e_w[e]
            vec[LOAD] += g.e_l[e]
            vec[CARRY] += g.e_c[e]
            extra = d - sta.ed[e]          # re-balanced tree delay at the arc's destination
            if extra:
                c2 = g.n_cls[g.e_dst[e]]
                vec[c2] += extra / (sta._scale[c2] or 1.0)
        sp = r.start
        if sp is not None:
            vec[WIRE] += sp.wire
            vec[LOAD] += sp.load
        out.append(PathVec((sp.arrival if sp else 0.0) + r.ep.setup + uncertainty, vec, r.window))
    return out


def build_cache(samples: list[Sample], tech: Tech, modes=("word", "sog"), log=print,
                checkpoint=None) -> list[DesignCache]:
    """Path vectors of every sample.  The STA runs with each class factor doubled in turn, so that
    the paths that become critical for other factor values are in the cache as well."""
    from .analyze import design_size

    caches = []
    for s in samples:
        dc = DesignCache(s.name, s.truth, weight=s.weight)
        try:
            fes = run_frontends(s.files, list(modes), FrontendOptions(top=s.top, include_dirs=list(s.include_dirs),
                                                                     defines=dict(s.defines)))
            nls = {m: Netlist(fes[m].netlist_json, fes[m].top) for m in modes}
        except Exception as exc:  # noqa: BLE001
            log(f"  [skip {s.name}] {exc}")
            caches.append(dc)
            continue
        dc.size = design_size(nls)
        for mode in modes:
            try:
                nl = nls[mode]
                g = Builder(nl, tech, mode, dc.size).build()
                sta = STA(g, tech, nl)
                vecs = []
                for k in range(-1, NCLS):
                    sc = [1.0] * NCLS
                    if k >= 0:
                        sc[k] = 2.0
                    sta.ed, sta.tg = g.scaled(sc)
                    sta.wire_scale = sc[WIRE]
                    sta.load_scale = sc[LOAD]
                    sta._scale = sc
                    vecs += _path_vectors(sta, uncertainty=tech.uncertainty)
                dc.paths[mode] = _prune(vecs)
            except Exception as exc:  # noqa: BLE001
                log(f"  [skip {s.name}/{mode}] {exc}")
        caches.append(dc)
        if checkpoint:
            checkpoint(caches)
        log(f"  cached {s.name}: " + ", ".join(f"{m}={dc.predict(m, [1.0] * NCLS):.0f}ps" for m in dc.paths)
            + f"  truth={s.truth:.0f}ps  size={dc.size:.0f}")
    return caches


def save_cache(caches: list[DesignCache], path: str, tech: Tech) -> None:
    Path(path).write_text(json.dumps({"tech": tech.name, "size_ref": tech.wire_ref, "size_exp": tech.wire_exp,
                                      "classes": list(CLASSES), "designs": [dc.to_json() for dc in caches]}))


def load_cache(path: str) -> tuple[list[DesignCache], dict]:
    d = json.loads(Path(path).read_text())
    return [DesignCache.from_json(x) for x in d["designs"]], d


# ---------------------------------------------------------------- fitting
def nelder_mead(f, x0, step=0.3, iters=400, tol=1e-7):
    n = len(x0)
    pts = [list(x0)]
    for i in range(n):
        x = list(x0)
        x[i] += step
        pts.append(x)
    vals = [f(p) for p in pts]
    for _ in range(iters):
        order = sorted(range(n + 1), key=lambda i: vals[i])
        pts = [pts[i] for i in order]
        vals = [vals[i] for i in order]
        if abs(vals[-1] - vals[0]) < tol:
            break
        cen = [sum(p[j] for p in pts[:-1]) / n for j in range(n)]
        xr = [cen[j] + (cen[j] - pts[-1][j]) for j in range(n)]
        fr = f(xr)
        if fr < vals[0]:
            xe = [cen[j] + 2 * (cen[j] - pts[-1][j]) for j in range(n)]
            fe = f(xe)
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = [cen[j] + 0.5 * (pts[-1][j] - cen[j]) for j in range(n)]
            fc = f(xc)
            if fc < vals[-1]:
                pts[-1], vals[-1] = xc, fc
            else:
                for i in range(1, n + 1):
                    pts[i] = [pts[0][j] + 0.5 * (pts[i][j] - pts[0][j]) for j in range(n)]
                    vals[i] = f(pts[i])
    i = min(range(n + 1), key=lambda k: vals[k])
    return pts[i], vals[i]


class _Fit:
    """Loss over a set of designs for one representation and one size exponent."""

    def __init__(self, caches, mode, exp_delta=0.0, size_ref=10000.0, free=None):
        self.c = [dc for dc in caches if dc.paths.get(mode) and dc.truth > 0]
        self.mode = mode
        self.wm = [(max(dc.size, 1.0) / size_ref) ** exp_delta for dc in self.c]
        # classes that occur on some cached path (the others keep factor 1.0)
        self.free = free if free is not None else [k for k in range(NCLS) if any(
            pv.cls[k] > 0 for dc in self.c for pv in dc.paths[mode])]

    def scales(self, logs):
        sc = [1.0] * NCLS
        for k, v in zip(self.free, logs):
            sc[k] = math.exp(min(2.5, max(-2.5, v)))
        return sc

    def loss(self, logs, reg):
        sc = self.scales(logs)
        err = wsum = 0.0
        for dc, wm in zip(self.c, self.wm):
            p = dc.predict(self.mode, sc, wm)
            if p > 0:
                err += dc.weight * math.log(p / dc.truth) ** 2
                wsum += dc.weight
        return err / max(wsum, 1e-9) + reg * sum(v * v for v in logs)

    def fit(self, reg=0.01, x0=None, iters=600):
        x0 = x0 or [0.0] * len(self.free)
        x, _ = nelder_mead(lambda v: self.loss(v, reg), x0, iters=iters)
        return self.scales(x), x


def fit_mode(caches, mode, reg=0.01, x0=None, iters=600):
    """(class factors, log-factors of the fitted classes) - kept for API compatibility."""
    return _Fit(caches, mode).fit(reg, x0, iters)


def _metrics(pred, truth, weights=None):
    n = len(truth)
    weights = weights or [1.0] * n
    ws = sum(weights)
    mape = 100.0 * sum(w * abs(p - t) / t for p, t, w in zip(pred, truth, weights)) / max(ws, 1e-9)
    mx, my = sum(pred) / n, sum(truth) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(pred, truth))
    sxx = sum((a - mx) ** 2 for a in pred)
    syy = sum((b - my) ** 2 for b in truth)
    r = sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else float("nan")
    return {"MAPE_pct": round(mape, 2), "pearson_R": round(r, 4),
            "max_abs_err_pct": round(max(100 * abs(p - t) / t for p, t in zip(pred, truth)), 1),
            "bias_pct": round(100.0 * (math.exp(sum(math.log(p / t) for p, t in zip(pred, truth)) / n) - 1), 2)}


def calibrate(caches: list[DesignCache], modes=("word", "sog"), reg=0.01, log=print, size_ref=10000.0,
              build_exp=0.5, exp_grid=None, loo=True) -> dict:
    """Fit the class factors (and the wire size exponent when the cache has wire delays) and the
    ensemble weight; report in-sample and leave-one-out errors."""
    caches = [dc for dc in caches if all(dc.paths.get(m) for m in modes) and dc.truth > 0]
    out = {"classes": list(CLASSES), "n_designs": len(caches), "modes": {}}
    truth = [dc.truth for dc in caches]
    wts = [dc.weight for dc in caches]
    has_wire = any(pv.cls[WIRE] > 0 for dc in caches for m in modes for pv in dc.paths[m])
    grid = (exp_grid or EXP_GRID) if has_wire else (build_exp,)
    loo_pred: dict[str, list] = {}
    for mode in modes:
        base = [dc.predict(mode, [1.0] * NCLS) for dc in caches]
        best = None
        for ex in grid:
            fobj = _Fit(caches, mode, ex - build_exp, size_ref)
            sc, x = fobj.fit(reg)
            ls = fobj.loss(x, 0.0)
            log(f"  [{mode}] size_exp {ex:.2f}: in-sample loss {ls:.5f}")
            if best is None or ls < best[0]:
                best = (ls, ex, sc, x, fobj)
        _, ex, sc, x, fobj = best
        wm = fobj.wm
        fitted = [dc.predict(mode, sc, w) for dc, w in zip(caches, wm)]
        loo_p = []
        if loo:
            for i in range(len(caches)):
                rest = caches[:i] + caches[i + 1:]
                fi = _Fit(rest, mode, ex - build_exp, size_ref, free=fobj.free)
                sci, _ = fi.fit(reg, x0=x, iters=250)
                loo_p.append(caches[i].predict(mode, sci, wm[i]))
        else:
            loo_p = fitted
        loo_pred[mode] = loo_p
        out["modes"][mode] = {
            "class_scale": {c: round(v, 4) for c, v in zip(CLASSES, sc)},
            "wire_size_exp": ex if has_wire else None,
            "uncalibrated": _metrics(base, truth, wts),
            "fitted_in_sample": _metrics(fitted, truth, wts),
            "leave_one_out": _metrics(loo_p, truth, wts),
        }
        log(f"  [{mode}] uncal MAPE={out['modes'][mode]['uncalibrated']['MAPE_pct']}%  "
            f"fit MAPE={out['modes'][mode]['fitted_in_sample']['MAPE_pct']}%  "
            f"LOO MAPE={out['modes'][mode]['leave_one_out']['MAPE_pct']}%  size_exp={ex}  "
            f"scale={out['modes'][mode]['class_scale']}")
    if len(loo_pred) == 2 and "word" in loo_pred and "sog" in loo_pred:
        best = None
        for k in range(11):
            w = k / 10
            pred = [math.exp(w * math.log(a) + (1 - w) * math.log(b)) if a > 0 and b > 0 else (a or b)
                    for a, b in zip(loo_pred["word"], loo_pred["sog"])]
            m = _metrics(pred, truth, wts)
            if best is None or m["MAPE_pct"] < best[1]["MAPE_pct"]:
                best = (w, m, pred)
        out["ensemble_weight_word"] = best[0]
        out["ensemble_leave_one_out"] = best[1]
        loo_pred["ensemble"] = best[2]
        log(f"  [ensemble] w_word={best[0]}  LOO MAPE={best[1]['MAPE_pct']}%  R={best[1]['pearson_R']}")
    out["per_design"] = []
    for i, dc in enumerate(caches):
        row = {"name": dc.name, "truth": dc.truth, "size": round(dc.size), "weight": dc.weight}
        for m in loo_pred:
            row[f"{m}_loo"] = round(loo_pred[m][i], 1)
        out["per_design"].append(row)
    return out


# ---------------------------------------------------------- application
class Calibration:
    def __init__(self, data: dict):
        self.data = data

    @classmethod
    def load(cls, path: str) -> "Calibration":
        return cls(json.loads(Path(path).read_text()))

    @classmethod
    def from_tech(cls, tech: Tech) -> "Calibration | None":
        d = tech.cfg.get("calibration")
        return cls(d) if isinstance(d, dict) and d.get("modes") else None

    def scale_for(self, mode: str) -> dict | None:
        m = self.data.get("modes", {}).get(mode)
        return m.get("class_scale") if m else None

    @property
    def weight(self) -> float:
        return float(self.data.get("ensemble_weight_word", 1.0))

    def tech_for(self, tech: Tech, mode: str) -> Tech:
        sc = self.scale_for(mode)
        if not sc:
            return tech
        ex = self.data.get("modes", {}).get(mode, {}).get("wire_size_exp")
        return _with_scale(tech, sc, ex)

    def describe(self) -> dict:
        d = {"n_designs": self.data.get("n_designs"), "ensemble_weight_word": self.weight}
        ens = self.data.get("ensemble_leave_one_out") or self.data.get("modes", {}).get("word", {}).get(
            "leave_one_out", {})
        d["loo_mape_pct"] = ens.get("MAPE_pct")
        d["loo_pearson_R"] = ens.get("pearson_R")
        if self.data.get("reference"):
            d["reference"] = self.data["reference"]
        return d

    def combine(self, word_period, sog_period):
        """Ensemble of the two representations' min periods (weighted geometric mean)."""
        if word_period and sog_period and word_period > 0 and sog_period > 0:
            a = self.weight
            return math.exp(a * math.log(word_period) + (1 - a) * math.log(sog_period))
        return word_period or sog_period or None

    def predict(self, results: dict, tech: Tech):
        w, s = results.get("word"), results.get("sog")
        return self.combine(w.min_period if w else None, s.min_period if s else None)


def _with_scale(tech: Tech, sc: dict, size_exp=None) -> Tech:
    import copy

    cfg = copy.deepcopy(tech.cfg)
    cfg["class_scale"] = dict(sc)
    if size_exp is not None:
        cfg.setdefault("wire", {})["size_exp"] = float(size_exp)
    t = Tech(cfg)
    t._derive()
    return t
