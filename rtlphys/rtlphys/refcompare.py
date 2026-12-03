"""Compare an rtlphys run with a full-flow reference (an OpenROAD .odb from synthesis + P&R):
are the critical paths and the congested logic the same?

Both sides are measured the same way:
  * timing: OpenSTA on each flow's own placement, same SDC, ideal clocks, placement parasitics;
    one slack per register bit (D pin) and per output port;
  * congestion: the same RUDY computation (net bounding boxes, clock / high-fanout nets left
    out) on each flow's own DEF, on a grid normalised to the die.
Registers are matched by their RTL name: the reference keeps it in the flip-flop instance name
(`u_ctrl.r_cnt[3]$_DFF_PN0_`), rtlphys in the name of the net its flip-flop drives.

Absolute slacks differ (the prediction step deals with that); the question here is ranking:
which registers and which RTL blocks are critical / congested.
"""
from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from pathlib import Path

from . import physical
from .config import TCL_DIR, Platform, Tools

DUMP = r"""
proc rp_dump_endpoints {path} {
  set f [open $path w]
  foreach pin [all_registers -data_pins] {
    set n [get_full_name $pin]
    if {![regexp {/D$} $n]} { continue }
    puts $f "$n\t[get_property $pin slack_max]"
  }
  foreach port [all_outputs] {
    puts $f "[get_full_name $port]\t[get_property $port slack_max]"
  }
  close $f
}
"""


# ----------------------------------------------------------------------------- OpenSTA dumps
def _libs_tcl(plat: Platform) -> str:
    return "\n".join(f"read_liberty {{{p}}}" for p in plat.libs())


def dump_rtlphys(tools: Tools, plat: Platform, work: Path, out: Path) -> Path:
    tsv = out / "rtlphys_endpoints.tsv"
    s = physical._header(plat) + DUMP + f"""
rp_load_libs
read_def {{{work / '3_timing' / 'final.def'}}}
read_sdc {{{work / 'constraints.sdc'}}}
source {{{plat.rc_tcl}}}
estimate_parasitics -placement
rp_dump_endpoints {{{tsv}}}
"""
    physical.run_openroad(tools, s, out / "dump_rtlphys.tcl")
    return tsv


def dump_reference(tools: Tools, plat: Platform, odb: Path, sdc: Path, out: Path) -> tuple[Path, Path]:
    tsv, d = out / "ref_endpoints.tsv", out / "ref.def"
    s = f"source {{{TCL_DIR / 'common.tcl'}}}\n" + DUMP + _libs_tcl(plat) + f"""
read_db {{{odb}}}
read_sdc {{{sdc}}}
source {{{plat.rc_tcl}}}
estimate_parasitics -placement
rp_dump_endpoints {{{tsv}}}
write_def {{{d}}}
"""
    physical.run_openroad(tools, s, out / "dump_ref.tcl")
    return tsv, d


def sdc_period(sdc: Path) -> float | None:
    """First clock period of an SDC (also the ORFS style `set clk_period N`)."""
    try:
        t = Path(sdc).read_text(errors="replace")
    except OSError:
        return None
    m = re.search(r"-period\s+([\d.]+)", t) or re.search(r"set\s+clk_period\s+([\d.]+)", t)
    return float(m.group(1)) if m else None


def read_tsv(path: Path) -> dict[str, float]:
    out = {}
    for line in Path(path).read_text(errors="replace").splitlines():
        k, _, v = line.partition("\t")
        try:
            x = float(v)
        except ValueError:
            continue
        if math.isfinite(x) and abs(x) < 1e20:
            out[k] = x
    return out


# ----------------------------------------------------------------------------- names
_SFX = re.compile(r"\$_[A-Za-z0-9_]+$")


def norm(name: str) -> str:
    """'\\u_ctrl.r_cnt[3]$_DFF_PN0_/D' -> 'u_ctrl.r_cnt[3]'; 'bus_4_' (split port) -> 'bus[4]'."""
    n = name.replace("\\", "")
    n = re.sub(r"/D$", "", n)
    n = _SFX.sub("", n)
    return n


def group(name: str) -> str:
    return re.sub(r"\[\d+\]$", "", name)


def module_of(name: str) -> str:
    return name.split(".")[0] if "." in name else "(top)"


def rtlphys_register_names(work: Path, seq_types: set[str]) -> dict[str, list[str]]:
    """flip-flop instance -> candidate RTL register names (public nets on Q / behind QN's inverter)."""
    data = json.loads((work / "1_netlist" / "pseudo.json").read_text(encoding="utf-8"))
    top = json.loads((work / "1_netlist" / "cells.json").read_text(encoding="utf-8"))["top"]
    mod = data["modules"][top]
    bitnames = defaultdict(list)
    for nn, w in mod["netnames"].items():
        if w.get("hide_name") or nn.startswith("$"):
            continue
        bits = w["bits"]
        off = w.get("offset", 0)
        for i, b in enumerate(bits):
            if isinstance(b, int):
                bitnames[b].append(f"{nn}[{i + off}]" if len(bits) > 1 else nn)
    sinks = defaultdict(list)
    for cn, c in mod["cells"].items():
        dirs = c.get("port_directions", {})
        for pin, bits in c["connections"].items():
            if dirs.get(pin) == "input":
                for b in bits:
                    sinks[b].append(cn)
    out = {}
    for cn, c in mod["cells"].items():
        if c["type"] not in seq_types:
            continue
        dirs = c.get("port_directions", {})
        cands = []
        for pin, bits in c["connections"].items():
            if dirs.get(pin) != "output":
                continue
            for b in bits:
                cands += bitnames.get(b, [])
                if pin.upper().startswith("QN"):          # dfflibmap: QN -> INV -> register net
                    for s in sinks.get(b, []):
                        sc = mod["cells"][s]
                        if len(sc["connections"]) == 2:
                            for p2, b2 in sc["connections"].items():
                                if sc.get("port_directions", {}).get(p2) == "output":
                                    for bb in b2:
                                        cands += bitnames.get(bb, [])
        cands = [norm(re.sub(r"_(\d+)_$", r"[\1]", x)) for x in cands] + [norm(x) for x in cands]
        out[cn] = list(dict.fromkeys([norm(cn)] + cands))     # named after its register (rename -wire)
    return out


# ----------------------------------------------------------------------------- statistics
def _ranks(v: list[float]) -> list[float]:
    order = sorted(range(len(v)), key=lambda i: v[i])
    r = [0.0] * len(v)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    num = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    den = math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))
    return round(num / den, 3) if den else None


def overlap(ref: list[str], est: list[str], k: int) -> float | None:
    if not ref or not est:
        return None
    a, b = set(ref[:k]), set(est[:k])
    return round(len(a & b) / min(k, len(a)), 3)


# ----------------------------------------------------------------------------- DEF + RUDY
def parse_def(path: Path) -> dict:
    text = Path(path).read_text(errors="replace")
    dbu = physical.def_dbu(path)
    die = re.search(r"DIEAREA\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)", text)
    die = [int(x) / dbu for x in die.groups()] if die else [0, 0, 1, 1]
    comps = physical.def_components(path)
    pins = {}
    m = re.search(r"^PINS\s+\d+\s*;(.*?)^END PINS", text, re.S | re.M)
    if m:
        for p in re.finditer(r"-\s+(\S+)[^;]*?\+\s+(?:PLACED|FIXED)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)", m.group(1)):
            pins[p.group(1).replace("\\", "")] = (int(p.group(2)) / dbu, int(p.group(3)) / dbu)
    nets, net_insts = [], []
    m = re.search(r"^NETS\s+\d+\s*;(.*?)^END NETS", text, re.S | re.M)
    if m:
        for blk in m.group(1).split(";"):
            if "- " not in blk:
                continue
            if re.search(r"\+\s+USE\s+(CLOCK|POWER|GROUND)", blk):
                continue
            head = blk.split("+")[0]
            pts, insts = [], []
            for a, _b in re.findall(r"\(\s*(\S+)\s+(\S+)\s*\)", head):
                a = a.replace("\\", "")
                if a == "PIN":
                    p = pins.get(_b.replace("\\", ""))
                else:
                    p = comps.get(a)
                    insts.append(a)
                if p:
                    pts.append(p)
            if len(pts) >= 2:
                nets.append(pts)
                net_insts.append(insts)
    return {"die": die, "comps": comps, "nets": nets, "net_insts": net_insts}


def rudy(d: dict, nb: int = 32, max_degree: int = 100) -> list[list[float]]:
    """RUDY demand map on an nb x nb grid over the die (wire length per bin area; relative)."""
    x0, y0, x1, y1 = d["die"]
    bw, bh = (x1 - x0) / nb, (y1 - y0) / nb
    g = [[0.0] * nb for _ in range(nb)]
    for pts in d["nets"]:
        if len(pts) > max_degree:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        lx, hx, ly, hy = min(xs), max(xs), min(ys), max(ys)
        w, h = max(hx - lx, bw * 0.5), max(hy - ly, bh * 0.5)
        dens = (w + h) / (w * h)            # wire length per unit area inside the bounding box
        i0, i1 = int((lx - x0) / bw), int((lx + w - x0) / bw)
        j0, j1 = int((ly - y0) / bh), int((ly + h - y0) / bh)
        for i in range(max(0, i0), min(nb - 1, i1) + 1):
            ox = min(lx + w, x0 + (i + 1) * bw) - max(lx, x0 + i * bw)
            if ox <= 0:
                continue
            for j in range(max(0, j0), min(nb - 1, j1) + 1):
                oy = min(ly + h, y0 + (j + 1) * bh) - max(ly, y0 + j * bh)
                if oy > 0:
                    g[i][j] += dens * ox * oy / (bw * bh)
    return g


def _at(g, d, xy):
    x0, y0, x1, y1 = d["die"]
    nb = len(g)
    i = min(nb - 1, max(0, int((xy[0] - x0) / (x1 - x0) * nb)))
    j = min(nb - 1, max(0, int((xy[1] - y0) / (y1 - y0) * nb)))
    return g[i][j]


# ----------------------------------------------------------------------------- compare
def compare(result_path: Path, ref_odb: Path, ref_sdc: Path | None, plat: Platform, tools: Tools,
            out: Path | None = None, topk=(5, 10, 20)) -> dict:
    from .frontend import seq_cell_types
    r = json.loads(Path(result_path).read_text(encoding="utf-8"))
    work = Path(r.get("work_dir") or Path(result_path).parent)
    out = Path(out or (work / "compare"))
    out.mkdir(parents=True, exist_ok=True)
    sdc = Path(ref_sdc) if ref_sdc else work / "constraints.sdc"

    # ---- timing
    est = read_tsv(dump_rtlphys(tools, plat, work, out))
    ref_tsv, ref_def = dump_reference(tools, plat, Path(ref_odb), sdc, out)
    ref = read_tsv(ref_tsv)
    ref_n = {norm(k): v for k, v in ref.items()}
    regnames = rtlphys_register_names(work, seq_cell_types(plat))
    est_n = {}
    unmatched = 0
    for k, v in est.items():
        inst = k.split("/")[0]
        cands = [norm(k), norm(re.sub(r"_(\d+)_$", r"[\1]", k))] + regnames.get(inst, [])
        hit = next((c for c in cands if c in ref_n), None)
        if hit:
            est_n[hit] = v
        elif inst in regnames:
            unmatched += 1
    common = sorted(set(est_n) & set(ref_n))
    a = [ref_n[k] for k in common]
    b = [est_n[k] for k in common]

    def worst_by(keyf, src):
        g = {}
        for k in common:
            kk = keyf(k)
            g[kk] = min(g.get(kk, float("inf")), src[k])
        return g
    gr, ge = worst_by(group, ref_n), worst_by(group, est_n)
    gk = sorted(gr)
    ref_rank = sorted(gk, key=lambda k: gr[k])
    est_rank = sorted(gk, key=lambda k: ge[k])
    mr, me = worst_by(module_of, ref_n), worst_by(module_of, est_n)
    mk = sorted(mr)
    # A full flow equalises its violating paths (repair_timing): its top of the list is a
    # "slack wall" where the order is decided by the optimiser, not by the RTL.  So also ask:
    # do the groups rtlphys ranks first lie within a small margin of the reference's worst
    # slack (and vice versa)?  Margin = a fraction of each side's minimum period.
    period = sdc_period(sdc)
    near = {}
    if period and gk:
        wr, we = gr[ref_rank[0]], ge[est_rank[0]]
        pr_, pe_ = period - min(0.0, wr), period - min(0.0, we)
        for frac in (0.05, 0.10):
            ref_set = {k for k in gk if gr[k] <= wr + frac * pr_}
            est_set = {k for k in gk if ge[k] <= we + frac * pe_}
            near[f"{int(frac * 100)}%"] = {
                "ref_near_critical": len(ref_set), "rtlphys_near_critical": len(est_set),
                "precision_at": {k: round(sum(1 for g in est_rank[:k] if g in ref_set) / k, 2) for k in topk},
                # recall: are the reference's worst groups among rtlphys' first |ref set| groups?
                "recall_at": {k: round(sum(1 for g in ref_rank[:k] if g in set(est_rank[:len(ref_set)])) / k, 2)
                              for k in topk},
                "ref_worst_in_rtlphys_set": ref_rank[0] in est_set,
                "rtlphys_worst_in_ref_set": est_rank[0] in ref_set}
        near["rtlphys_worst_gap_in_ref_pct_period"] = round(100 * (gr[est_rank[0]] - wr) / pr_, 1)
        near["ref_worst_gap_in_rtlphys_pct_period"] = round(100 * (ge[ref_rank[0]] - we) / pe_, 1)
    timing = {
        "endpoints": {"reference": len(ref_n), "rtlphys": len(est), "matched": len(common),
                      "rtlphys_flops_unmatched": unmatched},
        "endpoint_spearman": spearman(a, b),
        "register_groups": len(gk),
        "group_spearman": spearman([gr[k] for k in gk], [ge[k] for k in gk]),
        "group_topk_overlap": {k: overlap(ref_rank, est_rank, k) for k in topk},
        "ref_worst_group": ref_rank[0] if ref_rank else None,
        "ref_worst_group_rank_in_rtlphys": (est_rank.index(ref_rank[0]) + 1) if ref_rank else None,
        "rtlphys_worst_group": est_rank[0] if est_rank else None,
        "rtlphys_worst_group_rank_in_ref": (ref_rank.index(est_rank[0]) + 1) if est_rank else None,
        "ref_top10": [(k, round(gr[k], 1), est_rank.index(k) + 1) for k in ref_rank[:10]],
        "rtlphys_top10": [(k, round(ge[k], 1), ref_rank.index(k) + 1) for k in est_rank[:10]],
        "module_spearman": spearman([mr[k] for k in mk], [me[k] for k in mk]),
        "modules": {k: {"ref_worst": round(mr[k], 1), "rtlphys_worst": round(me[k], 1)} for k in mk},
        "near_critical": near,
    }

    # ---- congestion (same RUDY on both placements)
    dr = parse_def(ref_def)
    if len(set(dr["comps"].values())) < 10:      # e.g. a post-synthesis .odb: nothing placed yet
        res = {"design": r["design"], "view": r["netlist"]["mapper"], "reference": str(ref_odb),
               "timing": timing, "congestion": {"skipped": "reference is not placed"}}
        (out / "compare.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
        return res
    de = parse_def(work / "3_timing" / "final.def")
    gref, gest = rudy(dr), rudy(de)

    def stats(g):
        v = sorted(x for row in g for x in row)
        n = len(v)
        return {"mean": round(sum(v) / n, 4), "p95": round(v[int(0.95 * n)], 4), "max": round(v[-1], 4),
                "max_over_mean": round(v[-1] / (sum(v) / n), 2) if sum(v) else None}

    # congestion seen by each register group / module: mean RUDY at its flip-flops
    def per_key(g, d, names: dict[str, str]):
        acc = defaultdict(list)
        for inst, xy in d["comps"].items():
            nm = names.get(inst)
            if nm:
                acc[nm].append(_at(g, d, xy))
        return acc
    ref_names = {inst: norm(inst) for inst in dr["comps"] if norm(inst) in ref_n}
    est_names = {}
    for inst, cands in regnames.items():
        hit = next((c for c in cands if c in ref_n), None)
        if hit:
            est_names[inst] = hit
    pr, pe = per_key(gref, dr, ref_names), per_key(gest, de, est_names)

    def agg(p, keyf):
        out_ = defaultdict(list)
        for k, vals in p.items():
            out_[keyf(k)] += vals
        return {k: sum(v) / len(v) for k, v in out_.items() if v}
    cgr, cge = agg(pr, group), agg(pe, group)
    ck = sorted(set(cgr) & set(cge))
    cref_rank = sorted(ck, key=lambda k: -cgr[k])
    cest_rank = sorted(ck, key=lambda k: -cge[k])
    cmr, cme = agg(pr, module_of), agg(pe, module_of)
    cmk = sorted(set(cmr) & set(cme))
    congestion = {
        "ref": stats(gref), "rtlphys": stats(gest),
        "ref_hpwl_um": round(sum(_hpwl(n) for n in dr["nets"])),
        "rtlphys_hpwl_um": round(sum(_hpwl(n) for n in de["nets"])),
        "group_spearman": spearman([cgr[k] for k in ck], [cge[k] for k in ck]),
        "group_topk_overlap": {k: overlap(cref_rank, cest_rank, k) for k in topk},
        "ref_top10": cref_rank[:10], "rtlphys_top10": cest_rank[:10],
        "module_spearman": spearman([cmr[k] for k in cmk], [cme[k] for k in cmk]),
        "modules": {k: {"ref": round(cmr[k], 3), "rtlphys": round(cme[k], 3)} for k in cmk},
    }
    # Wiring the logic around each register generates, independent of where the block sits:
    # mean bounding-box length of the nets on its flip-flops (wide fanout, crossbars, far
    # operands make it large).  Compared per register group and per module.
    def span(d, names):
        acc = defaultdict(list)
        for pts, insts in zip(d["nets"], d["net_insts"]):
            if len(pts) > 100:
                continue
            l = _hpwl(pts)
            for i in set(insts):
                nm = names.get(i)
                if nm:
                    acc[nm].append(l)
        return acc
    sr, se = span(dr, ref_names), span(de, est_names)
    sgr, sge = agg(sr, group), agg(se, group)
    sk = sorted(set(sgr) & set(sge))
    smr, sme = agg(sr, module_of), agg(se, module_of)
    smk = sorted(set(smr) & set(sme))
    sref_rank = sorted(sk, key=lambda k: -sgr[k])
    sest_rank = sorted(sk, key=lambda k: -sge[k])
    congestion["register_net_span"] = {
        "group_spearman": spearman([sgr[k] for k in sk], [sge[k] for k in sk]),
        "group_topk_overlap": {k: overlap(sref_rank, sest_rank, k) for k in topk},
        "module_spearman": spearman([smr[k] for k in smk], [sme[k] for k in smk]),
        "ref_top10": [(k, round(sgr[k], 1)) for k in sref_rank[:10]],
        "rtlphys_top10": [(k, round(sge[k], 1)) for k in sest_rank[:10]]}
    res = {"design": r["design"], "view": r["netlist"]["mapper"], "reference": str(ref_odb),
           "timing": timing, "congestion": congestion}
    (out / "compare.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    return res


def _hpwl(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (max(xs) - min(xs)) + (max(ys) - min(ys))


def format_compare(c: dict) -> str:
    t, g = c["timing"], c["congestion"]
    L = [f"{c['design']} ({c['view'].upper()}) vs {c['reference']}",
         f"timing: {t['endpoints']['matched']} matched endpoints of {t['endpoints']['reference']} "
         f"(rtlphys flops without a match: {t['endpoints']['rtlphys_flops_unmatched']})",
         f"  endpoint slack rank correlation {t['endpoint_spearman']}, register groups {t['register_groups']}: "
         f"rank correlation {t['group_spearman']}, top-k overlap {t['group_topk_overlap']}",
         f"  reference worst group {t['ref_worst_group']} is #{t['ref_worst_group_rank_in_rtlphys']} in rtlphys; "
         f"rtlphys worst group {t['rtlphys_worst_group']} is #{t['rtlphys_worst_group_rank_in_ref']} in the reference",
         f"  modules: rank correlation {t['module_spearman']}",
         f"  near-critical agreement: {t.get('near_critical')}",
         "  reference top-10 groups (slack, rank in rtlphys): " +
         ", ".join(f"{k} ({s}, #{rk})" for k, s, rk in t["ref_top10"]),
    ]
    if "skipped" in g:
        return "\n".join(L + [f"congestion: {g['skipped']}"])
    L += [f"congestion (same RUDY on both placements): ref {g['ref']}, rtlphys {g['rtlphys']}",
         f"  HPWL ref {g['ref_hpwl_um']} um, rtlphys {g['rtlphys_hpwl_um']} um",
         f"  register groups by local demand: rank correlation {g['group_spearman']}, top-k overlap {g['group_topk_overlap']}",
         f"  modules by local demand: rank correlation {g['module_spearman']}  {g['modules']}"]
    return "\n".join(L)
