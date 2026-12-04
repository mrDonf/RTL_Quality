"""Text and HTML reports."""

from __future__ import annotations

import html
import json
from pathlib import Path

from . import __version__


def _ps(v) -> str:
    return f"{v:,.0f}" if isinstance(v, (int, float)) else str(v)


def _period_of(est) -> float:
    """Period of the only clock (per-clock override included), else the default period."""
    clocks = est.get("clocks") or {}
    if len(clocks) == 1:
        return next(iter(clocks.values()))["period_ps"]
    return est["clock_period_ps"]


def _fmt_path(p, indent="     ") -> list:
    out = [f" #{p.rank}  {p.startpoint} ({p.startpoint_kind}) -> {p.endpoint} ({p.endpoint_kind})"
           f"   arrival {_ps(p.arrival)} ps  required {_ps(p.required)} ps  slack {p.slack:+.0f} ps"
           f"   [{p.gate_levels:.0f} gate levels, {p.n_cells} operators]" + (f"  ({p.note})" if p.note else "")]
    out.append(f"{indent}{'delay':>7} {'arrival':>8}  {'operator / arc':<46} {'RTL':<18} to")
    out.append(f"{indent}{_ps(p.start_arrival):>7} {_ps(p.start_arrival):>8}  "
               f"{'launch: ' + p.startpoint_kind + ' ' + p.startpoint_group:<46} {'':<18}")
    for s in p.steps:
        if s.delay == 0 and s.cell_type in ("$dff", "$sdff", "$adff"):
            continue
        rtl = ",".join(s.src)[:18]
        out.append(f"{indent}{s.delay:7.0f} {s.arrival:8.0f}  {s.desc[:46]:<46} {rtl:<18} {s.to_sig[:28]}")
    out.append(f"{indent}{p.setup:7.0f} {p.arrival + p.setup:8.0f}  {'setup / output delay':<46}")
    return out


def format_text(rep, top_paths: int = 5, show_sog: bool = False) -> str:
    est = rep.estimate
    L = []
    L.append(f"rtlq {__version__} - synthesis-free RTL timing estimate")
    L.append("=" * 100)
    files = ", ".join(Path(f).name for f in rep.files)
    L.append(f" Design      : {rep.top}   ({files})")
    L.append(f" Technology  : {rep.tech['name']}   clock period {_ps(est['clock_period_ps'])} ps")
    L.append("-" * 100)
    mp = est["nominal_min_period_ps"]
    if est.get("n_endpoints", 1) == 0:
        L.append(" Critical path (min clock period) : no timed path (no endpoint is reached from a startpoint "
                 "of the same clock)")
    else:
        L.append(f" Critical path (min clock period) : {_ps(mp)} ps   ->  Fmax ~ {est['nominal_fmax_mhz']:,.0f} MHz"
                 f"   [{est.get('model')}]")
    if est.get("expected_error_pct"):
        L.append(f" Expected error (leave-one-out)   : +/-{est['expected_error_pct']:.0f}% (MAPE on the calibration set)")
    clocks = est.get("clocks") or {}
    multi = len(clocks) > 1
    lbl = "Worst slack (all clocks)" if multi else f"Slack @ {_ps(_period_of(est))} ps"
    L.append(f" {lbl:<33s}: {est['wns_ps']:+,.0f} ps"
             + ("   ** TIMING VIOLATION **" if est["wns_ps"] < 0 else ""))
    if multi:
        for ck, v in clocks.items():
            L.append(f"   clock {ck:<24.24s}   : period {_ps(v['period_ps'])} ps, min period {_ps(v['min_period_ps'])} ps"
                     f" (Fmax ~ {v['fmax_mhz']:,.0f} MHz), slack {v['wns_ps']:+,.0f} ps")
    if est.get("untimed_endpoints"):
        L.append(f" ** {est['untimed_endpoints']} endpoint(s) NOT timed: reached only through clock-domain crossings"
                 " (see warnings) **")
    w = rep.results.get("word")
    s = rep.results.get("sog")
    if w and s:
        L.append(f" Representations (cross-check)    : word-level {_ps(w.min_period)} ps | bit-level SOG "
                 f"{_ps(s.min_period)} ps   (agreement: {est.get('model_agreement')})")
    base = w or s
    if base:
        L.append(f" Critical endpoint                : {est.get('critical_startpoint')} -> {est.get('critical_endpoint')}"
                 f"   data path {_ps(base.critical_data_delay)} ps, {base.critical_levels:.0f} gate levels")
        L.append(f" Endpoints                        : {est.get('n_endpoints', base.n_endpoints)} "
                 f"({est.get('n_violating', base.n_violating)} violating, TNS {est.get('tns_ps', base.tns):,.0f} ps)"
                 f"   clocks: {', '.join(base.domains) or 'none (combinational)'}")
        st = base.stats
        inv = []
        for k, lbl in (("_ff_bits", "FF bits"), ("_latch_bits", "latch bits"), ("_mem_bits", "memory bits"),
                       ("_multipliers", "multipliers"), ("_dividers", "dividers")):
            if st.get(k):
                inv.append(f"{st[k]} {lbl}")
        if inv:
            L.append(f" Inventory                        : " + ", ".join(inv))
    for r in [x for x in (w, s) if x is not None]:
        if r is s and not show_sog and w is not None:
            continue
        L.append("-" * 100)
        L.append(f" Top {min(top_paths, len(r.paths))} critical paths ({'word-level operator model' if r.mode == 'word' else 'bit-level SOG model'}, one per endpoint signal)")
        for p in r.paths[:top_paths]:
            L += _fmt_path(p)
            L.append("")
        if r.cdc_paths:
            L.append(f" Clock-domain crossings (not timed): " + "; ".join(
                f"{p.startpoint}({p.launch_clock}) -> {p.endpoint}({p.capture_clock})" for p in r.cdc_paths))
    if getattr(rep, "suggestions", None):
        L.append("-" * 100)
        L.append(" Suggested RTL changes (rule-based, from the critical paths; rtlq does not edit the design)")
        for h in rep.suggestions[:4]:
            lat = ", latency +" if h.get("changes_latency") else ""
            L.append(f"   - {h['title']} @ {', '.join(h['lines'][:3]) or h.get('endpoint')}: {h['why']}")
            L.append(f"     -> {h['technique']}{lat}")
    if base and (base.warnings or base.loops):
        L.append("-" * 100)
        L.append(" Warnings / RTL quality issues")
        for wmsg in base.warnings[:15]:
            L.append(f"   - {wmsg}")
        for lp in base.loops[:5]:
            L.append(f"   - combinational loop through: {', '.join(lp[:8])}")
    if rep.llm:
        L.append("-" * 100)
        L += format_llm(rep.llm)
    L.append("-" * 100)
    rt = []
    for m, r in rep.results.items():
        rt.append(f"{m}: frontend {r.runtime['frontend_s']:.2f}s graph {r.runtime['graph_s']:.2f}s "
                  f"STA {r.runtime['sta_s']:.2f}s ({r.graph_size['nodes']} nodes)")
    L.append(" Runtime  " + " | ".join(rt))
    return "\n".join(L)


def format_critical_paths(paths: list, details: bool = False, title: str | None = None) -> str:
    """Table of the --critical-paths report (one path per endpoint bit, worst slack first); with
    `details` the operators of every path follow the table."""
    if not paths:
        return " No critical path to report (no timed endpoint)."
    L = [title or f" Top {len(paths)} critical paths (one per endpoint bit, final estimate scale)"]
    L.append(f" {'#':>4} {'slack':>9} {'arrival':>9} {'required':>9} {'levels':>6}  startpoint -> endpoint")
    for p in paths:
        lv = p.get("gate_levels")
        L.append(f" {p['rank']:>4} {p['slack_ps']:>+9.1f} {p['arrival_ps']:>9.1f} {p['required_ps']:>9.1f} "
                 f"{(f'{lv:.0f}' if lv is not None else '-'):>6}  {p.get('startpoint') or '?'}"
                 f" ({p.get('startpoint_kind', '?')}) -> {p['endpoint']} ({p.get('endpoint_kind', '?')})")
    if details:
        for p in paths:
            L.append("")
            L.append(f" #{p['rank']}  {p.get('startpoint')} -> {p['endpoint']}   arrival {p['arrival_ps']:.0f} ps"
                     f"  required {p['required_ps']:.0f} ps  slack {p['slack_ps']:+.0f} ps   [{p.get('model')} model"
                     f" x{p.get('scale', 1.0):.3f}]")
            L.append(f"     {'delay':>7} {'arrival':>8}  {'operator / arc':<46} {'RTL':<18} to")
            for st in p.get("steps", []):
                if st["delay_ps"] == 0 and not st["rtl"]:
                    continue
                L.append(f"     {st['delay_ps']:7.0f} {st['arrival_ps']:8.0f}  {st['operator'][:46]:<46} "
                         f"{','.join(st['rtl'])[:18]:<18} {st['to'][:28]}")
            L.append(f"     {p['setup_ps']:7.0f} {p['arrival_ps'] + p['setup_ps']:8.0f}  {'setup / output delay':<46}")
    return "\n".join(L)


def critical_paths_csv(paths: list) -> str:
    import csv
    import io

    buf = io.StringIO()
    wr = csv.writer(buf, lineterminator="\n")
    wr.writerow(["rank", "slack_ps", "arrival_ps", "required_ps", "gate_levels", "n_operators", "startpoint",
                 "startpoint_kind", "endpoint", "endpoint_kind", "launch_clock", "capture_clock", "rtl_lines"])
    for p in paths:
        lines = sorted({x for st in p.get("steps", []) for x in st["rtl"]})
        wr.writerow([p["rank"], p["slack_ps"], p["arrival_ps"], p["required_ps"], p.get("gate_levels"),
                     p.get("n_operators"), p.get("startpoint"), p.get("startpoint_kind"), p["endpoint"],
                     p.get("endpoint_kind"), p.get("launch_clock"), p.get("capture_clock"), " ".join(lines)])
    return buf.getvalue()


def format_llm(llm: dict) -> list:
    L = [f" LLM review ({llm.get('model', '?')})"]
    if llm.get("error"):
        L.append(f"   (failed: {llm['error']})")
        return L
    rv = llm.get("review") or {}
    if rv.get("summary"):
        L.append("   " + rv["summary"].replace("\n", "\n   "))
    for p in rv.get("paths", []):
        L.append(f"   path #{p.get('path_id')}: {p.get('verdict')} (confidence {p.get('confidence', 0):.2f}) - {p.get('reason', '')}")
    for c in rv.get("model_caveats", []):
        L.append(f"   caveat (path #{c.get('path_id')}): {c.get('issue')} -> likely {c.get('direction')} "
                 f"~{c.get('magnitude_pct', 0):.0f}%")
    if rv.get("optimizations"):
        L.append("   Suggested RTL changes (to apply by hand; the tool does not rewrite the design):")
        for o in rv["optimizations"]:
            lat = " [changes latency]" if o.get("changes_latency") else ""
            L.append(f"   * {o.get('technique')} @ {o.get('location')}: {o.get('description')}"
                     f" (expected -{o.get('expected_improvement_pct', 0):.0f}%){lat}")
            for ln in str(o.get("rtl_sketch") or "").strip().splitlines()[:16]:
                L.append(f"       | {ln}")
    for q in rv.get("quality_issues", []):
        L.append(f"   [{q.get('severity')}] {q.get('location')}: {q.get('issue')}")
    props = llm.get("exception_proposals") or []
    if props:
        L.append("   Exceptions proposed by the LLM (claims, NOT verified):")
        for p in props:
            what = f"{p['verdict']}{' x' + str(p['cycles']) if p.get('cycles') else ''} {p.get('from')} -> {p.get('to')}"
            st = "proposed" if p["status"] == "proposed" else f"rejected: {p.get('rejected_because')}"
            L.append(f"   - path #{p.get('path_id')}: {what}  [{st}]")
    if llm.get("after_exceptions"):
        a = llm["after_exceptions"]
        L.append(f"   What-if with the proposed exceptions (on top of yours): min period {a['min_period_ps']:.0f} ps "
                 f"(estimate {a['before_ps']:.0f} ps, {a['change_pct']:+.0f}%)"
                 + (f"  ** {a['flag']} **" if a.get("flag") else ""))
        L.append("   (advisory: the estimate and the slack check above are unchanged; review the proposals and "
                 "pass the ones you accept with --exceptions)")
    if llm.get("adjusted"):
        a = llm["adjusted"]
        L.append(f"   LLM-adjusted estimate (bounded +/-30%, advisory): {a['min_period_ps']:.0f} ps  ({a['note']})")
    return L


# --------------------------------------------------------------------- HTML
_CSS = """
:root{--bg:#ffffff;--fg:#1d2330;--muted:#5b6475;--card:#f5f7fa;--line:#e2e6ec;--accent:#2b6cb0;
--bad:#c53030;--warn:#b7791f;--ok:#2f855a;--code:#fbfcfd;--h1:#fde2e1;--h2:#fdebd3;--h3:#fdf6d8;--h4:#eef6ea}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#14171c;--fg:#e6e9ef;--muted:#9aa3b2;
--card:#1d222a;--line:#2c333d;--accent:#7fb3ff;--bad:#ff7a7a;--warn:#f6c26b;--ok:#7bd88f;--code:#171b21;
--h1:#4a1f22;--h2:#4a3320;--h3:#3e3a1e;--h4:#1f3324}}
:root[data-theme="dark"]{--bg:#14171c;--fg:#e6e9ef;--muted:#9aa3b2;--card:#1d222a;--line:#2c333d;--accent:#7fb3ff;
--bad:#ff7a7a;--warn:#f6c26b;--ok:#7bd88f;--code:#171b21;--h1:#4a1f22;--h2:#4a3320;--h3:#3e3a1e;--h4:#1f3324}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px 16px 64px}h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 10px}
.sub{color:var(--muted)}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:12px;margin-top:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card .k{color:var(--muted);font-size:12px}.card .v{font-size:22px;font-weight:600;margin-top:2px}
.bad{color:var(--bad)}.ok{color:var(--ok)}.warn{color:var(--warn)}
.tw{overflow-x:auto;border:1px solid var(--line);border-radius:10px}table{border-collapse:collapse;width:100%;font-size:13px}
th,td{padding:6px 10px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}th{background:var(--card);font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums}details{margin:10px 0}summary{cursor:pointer;font-weight:600}
pre.src{margin:0;background:var(--code);font:12.5px/1.45 ui-monospace,Consolas,monospace;overflow-x:auto}
.ln{display:flex}.ln .no{width:52px;text-align:right;padding-right:10px;color:var(--muted);user-select:none;flex:none}
.ln .sl{width:86px;text-align:right;padding-right:12px;color:var(--muted);flex:none}.ln .tx{white-space:pre}
.l1{background:var(--h1)}.l2{background:var(--h2)}.l3{background:var(--h3)}.l4{background:var(--h4)}
.legend span{display:inline-block;padding:2px 8px;border-radius:6px;margin-right:6px;font-size:12px}
ul{margin:6px 0 0 18px;padding:0}li{margin:3px 0}
"""


def format_html(rep) -> str:
    est = rep.estimate
    w = rep.results.get("word")
    s = rep.results.get("sog")
    base = w or s
    e = html.escape
    period = _period_of(est)
    wns = est["wns_ps"]
    clocks = est.get("clocks") or {}
    cards = [
        ("Critical path (min period)", f"{_ps(est['nominal_min_period_ps'])} ps", ""),
        ("Estimated Fmax", f"{est['nominal_fmax_mhz']:,.0f} MHz", ""),
        ("Worst slack (all clocks)" if len(clocks) > 1 else f"Slack @ {_ps(period)} ps", f"{wns:+,.0f} ps",
         "bad" if wns < 0 else "ok"),
        ("Gate levels (critical)", f"{base.critical_levels:.0f}" if base else "-", ""),
    ]
    if len(clocks) > 1:
        for ck, v in clocks.items():
            cards.append((f"{ck} @ {_ps(v['period_ps'])} ps", f"{_ps(v['min_period_ps'])} ps, {v['wns_ps']:+,.0f}",
                          "bad" if v["wns_ps"] < 0 else "ok"))
    if est.get("untimed_endpoints"):
        cards.append(("Endpoints NOT timed (CDC only)", f"{est['untimed_endpoints']}", "warn"))
    if est.get("expected_error_pct"):
        cards.append(("Expected error (LOO)", f"+/-{est['expected_error_pct']:.0f}%", ""))
    if w and s:
        cards.append(("Word / SOG cross-check", f"{_ps(w.min_period)} / {_ps(s.min_period)}",
                      "ok" if est.get("model_agreement") == "good" else "warn"))
    H = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
         f"<title>RTL Timing Report</title><style>{_CSS}</style></head><body><main>"]
    H.append(f"<h1>RTL timing estimate: {e(rep.top)}</h1><div class='sub'>rtlq {__version__} &middot; technology "
             f"{e(rep.tech['name'])} &middot; model: {e(str(est.get('model')))} &middot; no cell-library synthesis</div>")
    H.append("<div class='cards'>" + "".join(
        f"<div class='card'><div class='k'>{e(k)}</div><div class='v {c}'>{e(v)}</div></div>" for k, v, c in cards) + "</div>")
    if base:
        H.append("<h2>Critical paths</h2>")
        for p in base.paths:
            H.append(f"<details {'open' if p.rank == 1 else ''}><summary>#{p.rank} {e(p.startpoint)} &rarr; "
                     f"{e(p.endpoint)} &nbsp; arrival {_ps(p.arrival)} ps, slack "
                     f"<span class='{'bad' if p.slack < 0 else 'ok'}'>{p.slack:+.0f} ps</span>, "
                     f"{p.gate_levels:.0f} levels</summary><div class='tw'><table><tr><th>delay (ps)</th>"
                     f"<th>arrival (ps)</th><th>operator / arc</th><th>RTL</th><th>signal</th></tr>")
            H.append(f"<tr><td class='n'>{p.start_arrival:.0f}</td><td class='n'>{p.start_arrival:.0f}</td>"
                     f"<td>launch ({e(p.startpoint_kind)} {e(p.startpoint_group)})</td><td></td><td>{e(p.startpoint)}</td></tr>")
            for st in p.steps:
                H.append(f"<tr><td class='n'>{st.delay:.0f}</td><td class='n'>{st.arrival:.0f}</td><td>{e(st.desc)}</td>"
                         f"<td>{e(', '.join(st.src))}</td><td>{e(st.to_sig)}</td></tr>")
            H.append(f"<tr><td class='n'>{p.setup:.0f}</td><td class='n'>{p.arrival + p.setup:.0f}</td>"
                     f"<td>setup / output delay</td><td></td><td>{e(p.endpoint)}</td></tr></table></div></details>")
    if getattr(rep, "suggestions", None):
        H.append("<h2>Suggested RTL changes</h2><p class='sub'>Rule-based, from the critical paths. rtlq does not "
                 "edit the design: apply the changes you accept and analyse again.</p><ul>")
        for h in rep.suggestions:
            H.append(f"<li><b>{e(h['title'])}</b> @ {e(', '.join(h['lines'][:4]))}: {e(h['why'])} &rarr; "
                     f"{e(h['technique'])}{' (changes latency)' if h.get('changes_latency') else ''}"
                     f"<details><summary>pattern</summary><pre class='src'>{e(h['sketch'])}</pre></details></li>")
        H.append("</ul>")
    if rep.llm and not rep.llm.get("error"):
        rv = rep.llm.get("review") or {}
        H.append("<h2>LLM review</h2>")
        if rv.get("summary"):
            H.append(f"<p>{e(rv['summary'])}</p>")
        items = []
        for p in rv.get("paths", []):
            items.append(f"<li><b>path #{p.get('path_id')}</b>: {e(str(p.get('verdict')))} "
                         f"({p.get('confidence', 0):.2f}) &ndash; {e(p.get('reason', ''))}</li>")
        for o in rv.get("optimizations", []):
            sketch = str(o.get("rtl_sketch") or "").strip()
            items.append(f"<li><b>{e(o.get('technique', ''))}</b> @ {e(o.get('location', ''))}: "
                         f"{e(o.get('description', ''))} (expected -{float(o.get('expected_improvement_pct') or 0):.0f}%"
                         f"{', changes latency' if o.get('changes_latency') else ''})"
                         + (f"<pre class='src'>{e(sketch)}</pre>" if sketch else "") + "</li>")
        for q in rv.get("quality_issues", []):
            items.append(f"<li><b>[{e(q.get('severity', ''))}]</b> {e(q.get('location', ''))}: {e(q.get('issue', ''))}</li>")
        if items:
            H.append("<ul>" + "".join(items) + "</ul>")
    if base and (base.warnings or base.loops):
        H.append("<h2>Warnings / RTL quality</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in base.warnings[:30]) +
                 "".join(f"<li>combinational loop: {e(', '.join(l[:8]))}</li>" for l in base.loops[:5]) + "</ul>")
    # annotated source
    if base:
        H.append("<h2>Source annotated with slack</h2><div class='legend sub'>worst slack of the operators on each line "
                 f"(clock {_ps(period)} ps): <span class='l1'>&lt;5% of period</span><span class='l2'>&lt;20%</span>"
                 "<span class='l3'>&lt;40%</span><span class='l4'>timed</span></div>")
        for fpath, text in rep.sources.items():
            ls = _match_lines(base.line_slack, fpath)
            H.append(f"<details open><summary>{e(Path(fpath).name)}</summary><div class='tw'><pre class='src'>")
            for i, line in enumerate(text.splitlines(), 1):
                cls, lab = "", ""
                if i in ls:
                    sl = ls[i][0]
                    frac = sl / period if period else 1
                    cls = "l1" if frac < 0.05 else "l2" if frac < 0.2 else "l3" if frac < 0.4 else "l4"
                    lab = f"{sl:+.0f}"
                H.append(f"<div class='ln {cls}'><span class='no'>{i}</span><span class='sl'>{lab}</span>"
                         f"<span class='tx'>{e(line)}</span></div>")
            H.append("</pre></div></details>")
    H.append("</main></body></html>")
    return "\n".join(H)


def _match_lines(line_slack: dict, fpath: str) -> dict:
    name = Path(fpath).name
    for k, v in line_slack.items():
        kk = k.replace("\\", "/")
        if kk == fpath.replace("\\", "/") or Path(kk).name == name:
            return {int(a): b for a, b in v.items()}
    return {}
