"""Text and HTML reports."""
from __future__ import annotations

import html
import json
from pathlib import Path


def _f(v, nd=1, dash="-"):
    return dash if v is None else f"{v:.{nd}f}"


def text_report(r: dict, npaths: int = 10) -> str:
    u = r["time_unit"]
    t, nw, pre = r.get("timing", {}), r.get("timing_nowire", {}), r.get("timing_before_repair", {})
    fp = r["floorplan"]
    L = []
    L.append(f"rtlphys  {r['design']}  on {r['platform']} ({r['corner']})   placer: {r['placer']}, "
             f"timing from: {r['timing_source']}")
    o = r.get("options", {})
    mode = o.get("mode") or "custom"
    L.append(f"Mode             {mode}: netlist {r.get('spec') or r['netlist']['mapper']}, repair {o.get('repair', 'design')}"
             + ("  (congestion only: without repair the timing ranking and period are not reliable)"
                if o.get("repair") == "none" else ""))
    L.append("")
    n = r["netlist"]
    L.append(f"{n['mapper'].upper():<4} netlist     {n['cells']} cells, {n['flops']} flops, {n['area_um2']:.1f} um2 ({n['mapper']})")
    d = fp.get("die_um", [0, 0, 0, 0])
    L.append(f"Floorplan        die {d[2]-d[0]:.1f} x {d[3]-d[1]:.1f} um, utilization "
             f"{_f(fp.get('final_utilization', fp.get('utilization')), 2)}, "
             f"repair: +{fp.get('repair_buffers', 0)} buffers, {fp.get('repair_resized', 0)} resized")
    if r.get("hpwl_um"):
        L.append(f"Wirelength       HPWL {r['hpwl_um']:.0f} um" +
                 (f", global route {r['grt']['wirelength_um']:.0f} um" if r.get("grt", {}).get("wirelength_um") else ""))
    L.append("")
    nd = 3 if u == "ns" else 1                       # digits for times in the library unit
    pr = r.get("prediction") or {}
    if pr.get("clocks"):
        loo = pr.get("fit", {}).get("loo_mape_pct")
        if not pr.get("calibrated"):
            tag = ("not calibrated for runs without repair: use it to compare designs, not as Fmax"
                   if r.get("options", {}).get("repair") == "none" else "uncalibrated: raw placed value")
        elif pr.get("ensemble"):
            tag = f"ensemble of calibrated {pr['view'].upper()} views" + (f", leave-one-out error {loo}%" if loo is not None else "")
        else:
            tag = (f"calibrated {pr['view'].upper()} (a={pr['a']:.2f}, b={pr['b']:.2f}"
                   + (f", leave-one-out error {loo}%" if loo is not None else "") + ")")
        L.append(f"PREDICTION ({tag})")
        for clk, c in pr["clocks"].items():
            L.append(f"  {clk:<14} min period {c['period_min']:.{nd}f} {u}   Fmax {c['fmax_mhz']} MHz   "
                     f"logic {c['cell_part']:.{nd}f} + wires {c['wire_part']:.{nd}f} ({100 * (c['wire_share'] or 0):.0f}%)")
            if c.get("per_view"):
                L.append("                 per view: " + ", ".join(f"{k.upper()} {v:.1f}" for k, v in c["per_view"].items())
                         + f"  (spread {c['spread_pct']}%)")
        L.append("")
    L.append(f"Measured on the placed {n['mapper'].upper()} netlist ({u}) {'with wires':>9} {'no wires':>10} {'pre-repair':>11}")
    L.append(f"  WNS             {_f(t.get('wns'), nd + 1):>12} {_f(nw.get('wns'), nd + 1):>10} {_f(pre.get('wns'), nd + 1):>11}")
    L.append(f"  TNS             {_f(t.get('tns'), nd):>12} {_f(nw.get('tns'), nd):>10} {_f(pre.get('tns'), nd):>11}")
    for clk, c in t.get("clocks", {}).items():
        cn = nw.get("clocks", {}).get(clk, {})
        L.append(f"  {clk:<14} period_min {_f(c['period_min'], nd):>6} {_f(cn.get('period_min'), nd):>10}"
                 f"   Fmax {_f(c['fmax'], 0)} MHz" if u == "ps" else
                 f"  {clk:<14} period_min {_f(c['period_min'], 3)}  Fmax {_f(c['fmax'], 1)} MHz")
        if cn.get("period_min"):
            share = 1 - cn["period_min"] / c["period_min"] if c["period_min"] else 0
            L.append(f"                 wires account for {100*share:.0f}% of the minimum period")
    L.append("")
    c = r.get("congestion", {})
    if c:
        L.append(f"Congestion (DREAMPlace RUDY, {r['congestion_map']['bins'][0]}x{r['congestion_map']['bins'][1]} bins)")
        L.append(f"  mean {c['mean']:.2f}  p95 {c['p95']:.2f}  max {c['max']:.2f}   "
                 f"overflow bins {c['overflow_bins']} ({c['overflow_bins_pct']}%)   -> {c['kind']}")
        if r.get("grt", {}).get("overflow") is not None:
            g = r["grt"]
            L.append(f"  global route: usage {g['usage_pct']}%, overflow {g['overflow']}")
        if r.get("congestion_rtl"):
            L.append("  RTL lines with the most cells in congested bins:")
            for x in r["congestion_rtl"][:8]:
                L.append(f"    {x['src']:<32} {x['cells_in_hotspots']:>6} cells ({100*x['share']:.0f}% of the line's cells)")
        L.append("")
    L.append(f"Critical paths (top {min(npaths, len(r['paths']))}):  slack | cell | wire RC | wire impact | levels | span")
    for p in r["paths"][:npaths]:
        L.append(f"  {_f(p['slack'], 1):>8} {_f(p['cell_delay'], 1):>7} {_f(p['wire_delay'], 1):>7} "
                 f"{_f(p['wire_impact'], 1):>7} {p['levels']:>4} {p['span_um']:>8.1f}um  "
                 f"{p['startpoint']} -> {p['endpoint']}")
        if p["rtl_lines"]:
            L.append("           via " + " > ".join(p["rtl_lines"][:8]) + (" ..." if len(p["rtl_lines"]) > 8 else ""))
    if r.get("rtl_lines"):
        L.append("")
        L.append("RTL lines on critical paths (worst slack first):")
        for x in r["rtl_lines"][:15]:
            L.append(f"  {x['src']:<32} slack {_f(x['worst_slack'], 1):>8}  wire impact {_f(x['max_wire_impact'], 1):>6}  "
                     f"cells {x['cells']}")
    L.append("")
    rt = r["runtime_s"]
    L.append("Runtime  " + "  ".join(f"{k} {v:.1f}s" for k, v in rt.items()))
    return "\n".join(L)


def _heat_svg(cmap: dict, w: int = 420) -> str:
    if not cmap:
        return ""
    nbx, nby = cmap["bins"]
    x0, y0, x1, y1 = cmap["die_um"]
    h = int(w * (y1 - y0) / (x1 - x0)) if x1 > x0 else w
    cw, ch = w / nbx, h / nby
    out = [f'<svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-label="congestion map">']
    for i in range(nbx):
        for j in range(nby):
            v = max(cmap["h_util"][i][j], cmap["v_util"][i][j])
            # 0 -> pale, 1 -> amber, >1 -> red
            if v <= 1:
                a = 0.08 + 0.75 * v
                col = f"rgba(217,119,6,{a:.2f})"
            else:
                col = f"rgba(220,38,38,{min(1, 0.6 + 0.4 * (v - 1)):.2f})"
            y = h - (j + 1) * ch
            out.append(f'<rect x="{i*cw:.2f}" y="{y:.2f}" width="{cw+0.3:.2f}" height="{ch+0.3:.2f}" '
                       f'fill="{col}"><title>{v:.2f}</title></rect>')
    out.append("</svg>")
    return "".join(out)


def html_report(r: dict) -> str:
    e = html.escape
    txt = text_report(r, npaths=20)
    rows = []
    for p in r["paths"][:50]:
        rows.append("<tr>" + "".join(f"<td>{e(str(x))}</td>" for x in [
            p["slack"], p["cell_delay"], p["wire_delay"], p["wire_impact"], p["levels"], p["span_um"],
            p["startpoint"], p["endpoint"], " > ".join(p["rtl_lines"][:10])]) + "</tr>")
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>rtlphys report</title>
<style>
:root{{--bg:#fafaf9;--fg:#1c1917;--mut:#78716c;--line:#e7e5e4}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1c1917;--fg:#f5f5f4;--mut:#a8a29e;--line:#44403c}}}}
body{{background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,sans-serif;margin:0;padding:16px;max-width:1200px}}
pre{{font:12px/1.4 ui-monospace,monospace;white-space:pre-wrap;border:1px solid var(--line);padding:12px;border-radius:6px}}
table{{border-collapse:collapse;font-size:12px;width:100%}}td,th{{border-bottom:1px solid var(--line);padding:3px 6px;text-align:left}}
th{{color:var(--mut);font-weight:600}}.wrap{{overflow-x:auto}}svg{{border:1px solid var(--line);max-width:100%;height:auto}}
</style></head><body>
<h1>{e(r['design'])} · {e(r['platform'])}</h1>
<pre>{e(txt)}</pre>
<h2>Congestion (RUDY, max of H/V)</h2>{_heat_svg(r.get('congestion_map'))}
<h2>Critical paths ({e(r['time_unit'])})</h2><div class="wrap"><table>
<tr><th>slack</th><th>cell</th><th>wire RC</th><th>wire impact</th><th>levels</th><th>span µm</th><th>start</th><th>end</th><th>RTL lines</th></tr>
{''.join(rows)}</table></div>
</body></html>"""
