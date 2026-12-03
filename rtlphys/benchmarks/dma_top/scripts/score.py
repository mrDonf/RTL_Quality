"""DMA benchmark: rank agreement of rtlq / rtlphys register-group criticality with Vivado
implementation (post-route) and with the ASIC references of each technology.

python validation/dma_bench/score.py  (Windows Python; rtlphys endpoint dumps must exist)
Writes validation/dma_bench/score.json and prints a table.
"""
import json, math, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
B = ROOT / "validation/dma_bench"
sys.path.insert(0, str(ROOT / "rtlphys"))
from rtlphys.refcompare import spearman, overlap  # noqa: E402


def g_of(name: str) -> str:
    return re.sub(r"\[\d+\]$", "", name)


def vivado_group(pin: str):
    """'g_ch[1].u_ch/u_ragen/s_nxt_reg[addr][5]/D' -> 'g_ch[1].u_ch.u_ragen.s_nxt' (register data,
    enable and synchronous set/reset pins; asynchronous CLR / PRE and RAM pins are skipped)."""
    m = re.match(r"(.*)/(D|CE|R|S)$", pin)
    if not m:
        return None
    n = m.group(1).replace("/", ".")
    n = re.sub(r"\.FSM_(?:onehot|sequential)_", ".", n)
    m = re.match(r"(.*?)_reg(?:_rep)?(\[.*)?(_\d+)?$", n)
    return m.group(1) if m else None


def vivado_groups(tsv: Path) -> dict:
    g = {}
    for line in tsv.read_text().splitlines():
        f = line.split("	")
        if len(f) < 3 or not f[2]:
            continue
        k = vivado_group(f[0])
        if k:
            g[k] = min(g.get(k, 1e18), float(f[2]))           # slack, ns
    return g


def rtlq_groups(js: Path) -> dict:
    d = json.loads(js.read_text())
    w = (d.get("calibration") or {}).get("ensemble_weight_word", 0.5)
    word = d["results"]["word"]["endpoint_groups"]
    sog = d["results"].get("sog", {}).get("endpoint_groups", {})
    out = {}
    for k in set(word) | set(sog):
        a = [x for x in (word.get(k), sog.get(k)) if x is not None]
        v = w * word[k] + (1 - w) * sog[k] if (k in word and k in sog) else a[0]
        out[k] = -v                                            # higher arrival = more critical
    return out


def tsv_groups(tsv: Path) -> dict:
    g = {}
    for line in tsv.read_text().splitlines():
        k, _, v = line.partition("\t")
        if "/" not in k:
            continue
        try:
            x = float(v)
        except ValueError:
            continue
        if not math.isfinite(x) or abs(x) > 1e20:
            continue
        n = re.sub(r"/D$", "", k.replace("\\", ""))
        n = re.sub(r"\$_[A-Za-z0-9_]+$", "", n)
        kk = g_of(n)
        g[kk] = min(g.get(kk, 1e18), x)
    return g


def score(ref: dict, est: dict, margin: float) -> dict:
    """margin: near-critical band in the reference's own unit (10 % of its minimum period)."""
    keys = sorted(set(ref) & set(est))
    if len(keys) < 3:
        return {"groups": len(keys)}
    rr = sorted(keys, key=lambda k: ref[k])
    er = sorted(keys, key=lambda k: est[k])
    near = {k for k in keys if ref[k] <= ref[rr[0]] + margin}
    top_est = set(er[:len(near)])
    return {"groups": len(keys), "rank_corr": spearman([ref[k] for k in keys], [est[k] for k in keys]),
            "top10_overlap": overlap(rr, er, 10), "top20_overlap": overlap(rr, er, 20),
            "ref_worst": rr[0], "ref_worst_rank": er.index(rr[0]) + 1,
            "est_worst": er[0], "est_worst_rank_in_ref": rr.index(er[0]) + 1,
            "near_n": len(near), "near_hit": round(len(near & top_est) / len(near), 2),
            "top50_rank_corr": spearman([ref[k] for k in rr[:50]], [est[k] for k in rr[:50]]),
            "module_rank_corr": _module_corr(ref, est, keys),
            "ref_top5": rr[:5], "est_top5": er[:5]}


def _module_corr(ref, est, keys):
    """rank correlation of the worst slack per RTL module instance (parent of the register)"""
    mr, me = {}, {}
    for k in keys:
        m = k.rsplit(".", 1)[0] if "." in k else "(top)"
        mr[m] = min(mr.get(m, 1e18), ref[k])
        me[m] = min(me.get(m, 1e18), est[k])
    ms = sorted(mr)
    return spearman([mr[m] for m in ms], [me[m] for m in ms]) if len(ms) >= 3 else None


runs = [r for f in ["runs_rtlq.json", *sorted(x.name for x in B.glob("runs_rtlphys*.json"))]
        if (B / f).exists() for r in json.loads((B / f).read_text()) if r.get("groups_from")]
viv = vivado_groups(ROOT / "validation/vivado_impl/dma_top/endpoints.tsv")
VIV_PERIOD = json.loads((ROOT / "validation/vivado_impl/dma_top/result.json").read_text())["period_ns"]
m_viv = 0.10 * (VIV_PERIOD - min(viv.values()))
refs = {"nangate45": None, "asap7": None}
margins = {}
ng_ref = ROOT / "validation/results/asic_designs/dma_top_ref.json"
if ng_ref.exists():
    e = json.loads(ng_ref.read_text())["endpoints"]          # arrival ps per endpoint (synthesis + STA)
    gg = {}
    for k, v in e.items():
        kk = g_of(k)
        gg[kk] = min(gg.get(kk, 1e18), -v)
    refs["nangate45"] = gg
    margins["nangate45"] = 0.10 * -min(gg.values())          # 10 % of the synthesized min period (ps)
asap_ref = B / "orfs_asap7_endpoints.tsv"
if asap_ref.exists():
    refs["asap7"] = tsv_groups(asap_ref)
    margins["asap7"] = 0.10 * (800.0 - min(refs["asap7"].values()))     # ORFS DMA SDC: 800 ps
def _norm_slack(g: dict) -> dict:
    """slack per group divided by the spread of the view (so two views can be averaged)"""
    v = sorted(g.values())
    s = (v[len(v) // 2] - v[0]) or 1.0
    return {k: x / s for k, x in g.items()}


ens = {}
for r in runs:
    if r["tool"] == "rtlphys" and "," in r["spec"]:
        ens.setdefault(r["tech"], []).append(r)
for tech, rs in ens.items():
    gs = [_norm_slack(tsv_groups(B / r["groups_from"])) for r in rs]
    keys = set.intersection(*(set(g) for g in gs))
    runs.append({"tool": "rtlphys", "tech": tech, "spec": rs[0]["spec"], "view": "ensemble",
                 "runtime_s": rs[0]["runtime_s"], "period_min": None,
                 "_groups": {k: sum(g[k] for g in gs) / len(gs) for k in keys}})
out = []
for r in runs:
    if "_groups" in r:
        est = r.pop("_groups")
    else:
        src = B / r["groups_from"]
        est = rtlq_groups(src) if r["tool"] == "rtlq" else tsv_groups(src)
    row = {k: r[k] for k in ("tool", "tech", "view", "runtime_s", "period_min")}
    row["vs_vivado"] = score(viv, est, m_viv)
    if refs.get(r["tech"]):
        row["vs_asic_ref"] = score(refs[r["tech"]], est, margins[r["tech"]])
    out.append(row)
if refs["nangate45"] and refs["asap7"]:
    out.append({"tool": "baseline", "tech": "-", "view": "NanGate45 synthesis vs Vivado",
                "vs_vivado": score(viv, refs["nangate45"], m_viv)})
    out.append({"tool": "baseline", "tech": "-", "view": "ASAP7 ORFS vs Vivado",
                "vs_vivado": score(viv, refs["asap7"], m_viv)})
(B / "score.json").write_text(json.dumps(out, indent=1))
for o in out:
    v = o["vs_vivado"]
    a = o.get("vs_asic_ref", {})
    print(f"{o['tool']:<8} {o['tech']:<10} {o['view']:<28} t={o.get('runtime_s')}  P={o.get('period_min')}  "
          f"vivado: rho {v.get('rank_corr')} top10 {v.get('top10_overlap')} worst#{v.get('ref_worst_rank')} "
          f"near {v.get('near_hit')} of {v.get('near_n')} mod {v.get('module_rank_corr')} rho50 {v.get('top50_rank_corr')} | asic: rho {a.get('rank_corr')} top10 {a.get('top10_overlap')} "
          f"worst#{a.get('ref_worst_rank')} near {a.get('near_hit')} of {a.get('near_n')}")
