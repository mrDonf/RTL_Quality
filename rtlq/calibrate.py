"""Calibration of the analytical timing model against ground-truth timing.

Like MasterRTL / RTL-Timer, a small amount of labelled data (designs synthesised
ONCE with the target flow/library) is used to correct systematic model bias.  Instead
of a black-box regressor we fit a handful of physically meaningful factors:

    * one multiplicative factor per delay class (logic, xor, arith, mult, mux, seq)
      for each representation (word-level operator graph, bit-level SOG);
    * an ensemble weight w combining both representations (geometric mean):
          T = exp(w*ln T_word + (1-w)*ln T_sog)

Few parameters => works with ~20-30 labelled designs; leave-one-out (LOO) error is
reported so users can judge the expected accuracy on unseen designs.
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

from .builder import Builder
from .graph import CLASSES
from .netlist import Netlist
from .sta import NEG, STA
from .tech import Tech
from .yosys import FrontendOptions, run_frontends

NCLS = len(CLASSES)


# ------------------------------------------------------------- data model
@dataclass
class Sample:
    name: str
    files: list
    top: str
    truth: float


def read_truth(path: str) -> list[Sample]:
    """Ground-truth minimum clock periods, one design per row.

    * CSV with columns ``name,files,top,period_ps`` (files separated by ';', relative to the CSV);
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
    with open(p, newline="") as fh:
        for row in csv.DictReader(fh):
            files = [x.strip() for x in row["files"].split(";") if x.strip()]
            base = p.parent
            files = [str((base / f).resolve()) if not Path(f).is_absolute() else f for f in files]
            out.append(Sample(row.get("name") or row["top"], files, row["top"], float(row["period_ps"])))
    return out


@dataclass
class PathVec:
    const: float               # start arrival + setup (+uncertainty), unscaled
    cls: list                  # per-class delay along the path
    frac: float = 1.0


@dataclass
class DesignCache:
    name: str
    truth: float
    paths: dict = field(default_factory=dict)   # mode -> [PathVec]

    def predict(self, mode: str, scale: list) -> float:
        best = 0.0
        for pv in self.paths.get(mode, []):
            v = (pv.const + sum(s * d for s, d in zip(scale, pv.cls))) / pv.frac
            if v > best:
                best = v
        return best


def _path_vectors(sta: STA, tech: Tech, top_k: int = 12) -> list:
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
            base = sta.ed[e]
            sc = tech.class_scale_list[g.e_cls[e]] or 1.0
            vec[g.e_cls[e]] += base / sc
            extra = d - base
            if extra:
                c2 = g.n_cls[g.e_dst[e]]
                sc2 = tech.class_scale_list[c2] or 1.0
                vec[c2] += extra / sc2
        sp = r.start
        out.append(PathVec((sp.arrival if sp else 0.0) + r.ep.setup + tech.uncertainty, vec, r.window))
    return out


def build_cache(samples: list[Sample], tech: Tech, modes=("word", "sog"), log=print) -> list[DesignCache]:
    caches = []
    for s in samples:
        dc = DesignCache(s.name, s.truth)
        try:
            fes = run_frontends(s.files, list(modes), FrontendOptions(top=s.top))
        except Exception as exc:  # noqa: BLE001
            log(f"  [skip {s.name}] {exc}")
            caches.append(dc)
            continue
        for mode in modes:
            try:
                fr = fes[mode]
                nl = Netlist(fr.netlist_json, fr.top)
                g = Builder(nl, tech, mode).build()
                sta = STA(g, tech, nl)
                vecs = []
                # baseline + perturbed scales -> union of potentially critical paths
                for k in range(-1, NCLS):
                    sc = [1.0] * NCLS
                    if k >= 0:
                        sc[k] = 2.0
                    sta.ed, sta.tg = g.scaled(sc)
                    t2 = _ScaleProxy(tech, sc)
                    vecs += _path_vectors(sta, t2)
                dc.paths[mode] = vecs
            except Exception as exc:  # noqa: BLE001
                log(f"  [skip {s.name}/{mode}] {exc}")
        caches.append(dc)
        log(f"  cached {s.name}: " + ", ".join(f"{m}={dc.predict(m, [1.0] * NCLS):.0f}ps" for m in dc.paths)
            + f"  truth={s.truth:.0f}ps")
    return caches


class _ScaleProxy:
    def __init__(self, tech, sc):
        self.class_scale_list = sc
        self.uncertainty = tech.uncertainty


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


def _loss(caches, mode, logs, reg):
    sc = [math.exp(min(2.0, max(-2.0, v))) for v in logs]
    err = 0.0
    n = 0
    for dc in caches:
        p = dc.predict(mode, sc)
        if p > 0 and dc.truth > 0:
            err += math.log(p / dc.truth) ** 2
            n += 1
    return err / max(1, n) + reg * sum(v * v for v in logs)


def fit_mode(caches, mode, reg=0.01, x0=None, iters=600):
    x0 = x0 or [0.0] * NCLS
    x, _ = nelder_mead(lambda v: _loss(caches, mode, v, reg), x0, iters=iters)
    return [math.exp(min(2.0, max(-2.0, v))) for v in x], x


def _metrics(pred, truth):
    n = len(truth)
    mape = 100.0 * sum(abs(p - t) / t for p, t in zip(pred, truth)) / max(1, n)
    mx, my = sum(pred) / n, sum(truth) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(pred, truth))
    sxx = sum((a - mx) ** 2 for a in pred)
    syy = sum((b - my) ** 2 for b in truth)
    r = sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else float("nan")
    return {"MAPE_pct": round(mape, 2), "pearson_R": round(r, 4),
            "max_abs_err_pct": round(max(100 * abs(p - t) / t for p, t in zip(pred, truth)), 1)}


def calibrate(caches: list[DesignCache], modes=("word", "sog"), reg=0.01, log=print) -> dict:
    out = {"classes": list(CLASSES), "n_designs": len(caches), "modes": {}}
    truth = [dc.truth for dc in caches]
    loo_pred: dict[str, list] = {}
    for mode in modes:
        if not all(mode in dc.paths for dc in caches):
            continue
        base = [dc.predict(mode, [1.0] * NCLS) for dc in caches]
        sc, x = fit_mode(caches, mode, reg)
        fitted = [dc.predict(mode, sc) for dc in caches]
        loo = []
        for i in range(len(caches)):
            rest = caches[:i] + caches[i + 1:]
            sci, _ = fit_mode(rest, mode, reg, x0=x, iters=250)
            loo.append(caches[i].predict(mode, sci))
        loo_pred[mode] = loo
        out["modes"][mode] = {
            "class_scale": {c: round(v, 4) for c, v in zip(CLASSES, sc)},
            "uncalibrated": _metrics(base, truth),
            "fitted_in_sample": _metrics(fitted, truth),
            "leave_one_out": _metrics(loo, truth),
        }
        log(f"  [{mode}] uncal MAPE={out['modes'][mode]['uncalibrated']['MAPE_pct']}%  "
            f"fit MAPE={out['modes'][mode]['fitted_in_sample']['MAPE_pct']}%  "
            f"LOO MAPE={out['modes'][mode]['leave_one_out']['MAPE_pct']}%  scale={out['modes'][mode]['class_scale']}")
    if "word" in loo_pred and "sog" in loo_pred:
        best = None
        for k in range(11):
            w = k / 10
            pred = [math.exp(w * math.log(a) + (1 - w) * math.log(b)) if a > 0 and b > 0 else (a or b)
                    for a, b in zip(loo_pred["word"], loo_pred["sog"])]
            m = _metrics(pred, truth)
            if best is None or m["MAPE_pct"] < best[1]["MAPE_pct"]:
                best = (w, m)
        out["ensemble_weight_word"] = best[0]
        out["ensemble_leave_one_out"] = best[1]
        log(f"  [ensemble] w_word={best[0]}  LOO MAPE={best[1]['MAPE_pct']}%  R={best[1]['pearson_R']}")
    out["per_design"] = []
    for i, dc in enumerate(caches):
        row = {"name": dc.name, "truth": dc.truth}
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
        return _with_scale(tech, sc)

    def describe(self) -> dict:
        d = {"n_designs": self.data.get("n_designs"), "ensemble_weight_word": self.weight}
        ens = self.data.get("ensemble_leave_one_out") or self.data.get("modes", {}).get("word", {}).get(
            "leave_one_out", {})
        d["loo_mape_pct"] = ens.get("MAPE_pct")
        d["loo_pearson_R"] = ens.get("pearson_R")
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


def _with_scale(tech: Tech, sc: dict) -> Tech:
    import copy

    cfg = copy.deepcopy(tech.cfg)
    cfg["class_scale"] = dict(sc)
    t = Tech(cfg)
    t._derive()
    return t
