/* rtlphys desktop app (pywebview).  All data comes from result.json of a run; Python is reached
   through window.pywebview.api.  No network. */
"use strict";
window.__rpErrors = [];
window.addEventListener("error", e => window.__rpErrors.push(String(e.message)));

const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v)) ? "–" : Number(v).toFixed(d);
const base = p => String(p).split(/[\\/]/).pop();

const RP = window.RP = {result: null, file: null, src: {}, selPath: 0, heatDrawn: false, files: [],
  critBySrc: {}, congBySrc: {}, byBase: {}};

function api(name, ...args) {
  return new Promise((res, rej) => {
    const go = () => window.pywebview.api[name](...args).then(res, rej);
    if (window.pywebview && window.pywebview.api) go();
    else window.addEventListener("pywebviewready", go, {once: true});
  });
}

/* ------------------------------------------------------------------ tabs */
RP.tab = name => {
  $$(".tab").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "v-" + name));
  if (name === "layout") drawHeat();
};
$$(".tab").forEach(b => b.onclick = () => RP.tab(b.dataset.tab));

/* ------------------------------------------------------------------ load */
async function load(path) {
  const r = await api("load_result", path);
  RP.result = r;
  RP.selPath = 0;
  RP.src = {};
  indexSources(r);
  $("#empty").hidden = true;
  const mode = (r.options && r.options.mode) || "custom";
  $("#designChip").textContent = `${r.design} · ${r.platform} ${r.corner} · ${r.netlist.mapper.toUpperCase()} · ${mode}`;
  const c = firstClock(r.prediction);
  const pc = $("#predChip");
  if (c) {
    pc.hidden = false;
    const raw = r.options && r.options.repair === "none";
    pc.textContent = raw ? `raw ${fmt(c.period_min)} ${r.time_unit} (no repair: not an Fmax)`
                         : `predicted ${fmt(c.period_min)} ${r.time_unit} · ${fmt(c.fmax_mhz, 0)} MHz`;
  }
  renderOverview(); renderPaths(); renderCongLines(); renderFiles(); renderReview(r._review);
  RP.heatDrawn = false;
  if ($("#v-layout").classList.contains("active")) drawHeat();
  refreshRecent();
}
const firstClock = p => p && p.clocks ? Object.values(p.clocks)[0] : null;

function indexSources(r) {
  RP.critBySrc = {}; RP.congBySrc = {}; RP.byBase = {};
  const files = new Set((r.rtl && r.rtl.files) || []);
  const add = (src, map, val, better) => {
    if (!src) return;
    files.add(src.slice(0, src.lastIndexOf(":")));
    if (!(src in map) || better(val, map[src])) map[src] = val;
  };
  (r.rtl_lines || []).forEach(x => add(x.src_full, RP.critBySrc, x, (a, b) => a.worst_slack < b.worst_slack));
  (r.paths || []).forEach((p, i) => (p.stages || []).forEach(s =>
    add(s.src, RP.critBySrc, {worst_slack: p.slack, endpoint: p.endpoint, path: i}, (a, b) => a.worst_slack < b.worst_slack)));
  (r.congestion_rtl || []).forEach(x => add(x.src_full, RP.congBySrc, x, () => false));
  RP.files = Array.from(files).sort();
  RP.files.forEach(f => { RP.byBase[base(f)] = f; });
}

function resolveSrc(s) {          // "file:line" with a full or a short file name
  const i = String(s).lastIndexOf(":");
  if (i < 0) return null;
  let f = s.slice(0, i), line = parseInt(s.slice(i + 1), 10);
  if (!RP.files.includes(f) && RP.byBase[base(f)]) f = RP.byBase[base(f)];
  return {file: f, line: Number.isFinite(line) ? line : 1};
}
const srcLink = (s, label) => `<a class="link" data-src="${esc(s)}">${esc(label || shortSrc(s))}</a>`;
const shortSrc = s => { const r = resolveSrc(s); return r ? `${base(r.file)}:${r.line}` : s; };
document.addEventListener("click", e => {
  const a = e.target.closest("[data-src]");
  if (a) { e.preventDefault(); openSrc(a.dataset.src); }
});

/* ------------------------------------------------------------------ overview */
function renderOverview() {
  const r = RP.result, u = r.time_unit, p = r.prediction || {};
  const cards = [];
  Object.entries(p.clocks || {}).forEach(([clk, c]) => {
    const cell = c.cell_part || 0, wire = c.wire_part || 0, tot = cell + wire || 1;
    cards.push(`<div class="card"><div class="k">Predicted min period · ${esc(clk)}</div>
      <div class="v">${fmt(c.period_min)} ${u}</div><div class="s">${fmt(c.fmax_mhz, 0)} MHz ·
      ${p.calibrated ? (p.ensemble ? "ensemble " : "calibrated ") + esc(p.view.toUpperCase()) + (p.fit && p.fit.loo_mape_pct != null ? ` (±${p.fit.loo_mape_pct}% LOO)` : "") : "uncalibrated"}
      ${c.per_view ? "<br>" + Object.entries(c.per_view).map(([k, v]) => `${esc(k.toUpperCase())} ${fmt(v)}`).join(" · ") + ` · spread ${fmt(c.spread_pct)}%` : ""}</div>
      <div class="bar"><div class="c" style="width:${100 * cell / tot}%"></div><div class="w" style="width:${100 * wire / tot}%"></div></div>
      <div class="s">logic ${fmt(cell)} · wires ${fmt(wire)} (${fmt(100 * (c.wire_share || 0), 0)}%)</div></div>`);
  });
  const t = r.timing || {}, nw = r.timing_nowire || {}, cg = r.congestion || {}, n = r.netlist, fp = r.floorplan;
  const d = fp.die_um || [0, 0, 0, 0];
  cards.push(`<div class="card"><div class="k">WNS / TNS (placed)</div><div class="v">${fmt(t.wns)}</div>
    <div class="s">TNS ${fmt(t.tns)} ${u} · zero-wire WNS ${fmt(nw.wns)}</div></div>`);
  if (cg.max !== undefined) cards.push(`<div class="card"><div class="k">Congestion (RUDY)</div><div class="v">${fmt(cg.max, 2)}</div>
    <div class="s">max · mean ${fmt(cg.mean, 2)} · p95 ${fmt(cg.p95, 2)} · overflow ${fmt(cg.overflow_bins_pct, 2)}%<br>${esc(cg.kind)}</div></div>`);
  cards.push(`<div class="card"><div class="k">Netlist (${esc(n.mapper.toUpperCase())})</div><div class="v">${n.cells.toLocaleString()}</div>
    <div class="s">cells · ${n.flops.toLocaleString()} flops · ${fmt(n.area_um2, 0)} µm²<br>die ${fmt(d[2] - d[0])} × ${fmt(d[3] - d[1])} µm · util ${fmt(fp.final_utilization, 2)}</div></div>`);
  const rt = r.runtime_s || {};
  cards.push(`<div class="card"><div class="k">Runtime</div><div class="v">${fmt(rt.total)} s</div>
    <div class="s">${Object.entries(rt).filter(([k]) => k !== "total").map(([k, v]) => `${k} ${fmt(v)}`).join(" · ")}</div></div>`);
  const lines = (r.rtl_lines || []).slice(0, 15).map(x => `<tr data-src="${esc(x.src_full)}"><td>${srcLink(x.src_full)}</td>
     <td class="${x.worst_slack < 0 ? "neg" : ""}">${fmt(x.worst_slack)}</td><td>${fmt(x.max_wire_impact)}</td><td>${x.cells}</td></tr>`).join("");
  const cl = (r.congestion_rtl || []).slice(0, 10).map(x => `<tr data-src="${esc(x.src_full)}"><td>${srcLink(x.src_full)}</td>
     <td>${x.cells_in_hotspots}</td><td>${fmt(100 * x.share, 0)}%</td></tr>`).join("");
  const sb = r.sta_bundle || {};
  $("#overview").innerHTML = `<div class="cards">${cards.join("")}</div>
    <h2>RTL lines on critical paths</h2><table class="grid"><thead><tr><th>line</th><th>worst slack</th><th>wire impact</th><th>cells</th></tr></thead><tbody>${lines}</tbody></table>
    ${cl ? `<h2>RTL lines behind congestion</h2><table class="grid"><thead><tr><th>line</th><th>cells in hotspots</th><th>share of the line</th></tr></thead><tbody>${cl}</tbody></table>` : ""}
    <h2>STA hand-off</h2><div class="muted mono">${Object.entries(sb).map(([k, v]) => `${k}: ${esc(v)}`).join("<br>") || "–"}</div>`;
}

/* ------------------------------------------------------------------ layout / congestion */
function mapOf(kind) {
  const m = RP.result.congestion_map || {};
  if (!m.bins) return null;
  if (kind === "h") return m.h_util;
  if (kind === "v") return m.v_util;
  if (kind === "pin") return m.pin_util;
  return m.h_util.map((col, i) => col.map((v, j) => Math.max(v, m.v_util[i][j])));
}
function color(v) {
  if (v > 1) { const a = Math.min(1, 0.55 + 0.45 * (v - 1)); return `rgba(214,69,61,${a})`; }
  const t = Math.max(0, v);
  const r = Math.round(242 + (224 - 242) * t), g = Math.round(240 + (138 - 240) * t), b = Math.round(234 + (30 - 234) * t);
  return `rgb(${r},${g},${b})`;
}
function drawHeat() {
  const r = RP.result; if (!r) return;
  const m = r.congestion_map || {}, cv = $("#heat"), wrap = cv.parentElement;
  if (!m.bins) { cv.width = 10; cv.height = 10; return; }
  const [nbx, nby] = m.bins, [x0, y0, x1, y1] = m.die_um;
  const W = wrap.clientWidth - 16, H = wrap.clientHeight - 16, ar = (y1 - y0) / (x1 - x0);
  let w = W, h = W * ar; if (h > H) { h = H; w = H / ar; }
  cv.width = Math.max(50, Math.floor(w)); cv.height = Math.max(50, Math.floor(h));
  const g = cv.getContext("2d"), data = mapOf($("#mapKind").value) || [];
  const bw = cv.width / nbx, bh = cv.height / nby;
  let vmax = 0; data.forEach(col => col.forEach(v => { if (v > vmax) vmax = v; }));
  const k = ($("#relScale").checked && vmax > 0) ? 1 / vmax : 1;
  for (let i = 0; i < nbx; i++) for (let j = 0; j < nby; j++) {
    g.fillStyle = color(Math.min(k === 1 ? 99 : 1, ((data[i] || [])[j] || 0) * k));
    g.fillRect(i * bw, cv.height - (j + 1) * bh, Math.ceil(bw), Math.ceil(bh));
  }
  if (RP.selBin) {
    const [i, j] = RP.selBin; g.strokeStyle = "#2f5bd3"; g.lineWidth = 2;
    g.strokeRect(i * bw, cv.height - (j + 1) * bh, bw, bh);
  }
  const p = (r.paths || [])[RP.selPath];
  if ($("#showPath").checked && p) {
    const pts = (p.stages || []).filter(s => s.xy).map(s => [(s.xy[0] - x0) / (x1 - x0) * cv.width, cv.height - (s.xy[1] - y0) / (y1 - y0) * cv.height]);
    if (pts.length) {
      g.strokeStyle = "#1d3fbf"; g.lineWidth = 2; g.beginPath();
      pts.forEach(([x, y], k) => k ? g.lineTo(x, y) : g.moveTo(x, y)); g.stroke();
      g.fillStyle = "#1d3fbf"; pts.forEach(([x, y]) => { g.beginPath(); g.arc(x, y, 3, 0, 7); g.fill(); });
      g.fillStyle = "#d6453d"; g.beginPath(); g.arc(pts[pts.length - 1][0], pts[pts.length - 1][1], 5, 0, 7); g.fill();
    }
  }
  RP.heatDrawn = true;
}
function binAt(ev) {
  const r = RP.result, m = r.congestion_map, cv = $("#heat"), b = cv.getBoundingClientRect();
  const fx = (ev.clientX - b.left) / b.width, fy = 1 - (ev.clientY - b.top) / b.height;
  return [Math.min(m.bins[0] - 1, Math.floor(fx * m.bins[0])), Math.min(m.bins[1] - 1, Math.floor(fy * m.bins[1]))];
}
$("#heat").onmousemove = ev => {
  const r = RP.result; if (!r || !r.congestion_map || !r.congestion_map.bins) return;
  const [i, j] = binAt(ev), m = r.congestion_map;
  $("#hoverInfo").textContent = `bin (${i},${j})  H ${fmt(m.h_util[i][j], 2)}  V ${fmt(m.v_util[i][j], 2)}`;
};
$("#heat").onclick = ev => { if (RP.result && RP.result.congestion_map.bins) selectBin(binAt(ev)); };
function selectBin([i, j]) {
  RP.selBin = [i, j]; drawHeat();
  const m = RP.result.congestion_map, b = (RP.result.congestion_bins || {})[`${i},${j}`];
  let h = `<div>bin (${i},${j}) · H ${fmt(m.h_util[i][j], 2)} · V ${fmt(m.v_util[i][j], 2)}</div>`;
  if (b) {
    h += `<div class="muted">${b.cells} cells</div>` + b.lines.map(([s, n]) => `<div class="lrow">${srcLink(s)}<span>${n} cells</span></div>`).join("");
  } else h += `<div class="muted">Below the hotspot threshold: cell attribution is kept only for the hottest bins.</div>`;
  $("#binInfo").innerHTML = h;
  return b ? b.lines.length : 0;
}
RP.selectHottestBin = () => {
  const bins = Object.entries(RP.result.congestion_bins || {});
  if (!bins.length) return 0;
  bins.sort((a, b) => b[1].util - a[1].util);
  RP.tab("layout");
  return selectBin(bins[0][0].split(",").map(Number));
};
function renderCongLines() {
  const r = RP.result, c = r.congestion || {};
  $("#congLines").innerHTML = `<div class="muted">${esc(c.kind || "")} · mean ${fmt(c.mean, 2)} · max ${fmt(c.max, 2)}${c.relative ? ` · no bin near capacity: densest 3% of bins (≥ ${fmt(c.threshold, 2)})` : ""}</div>` +
    (r.congestion_rtl || []).slice(0, 25).map(x => `<div class="lrow">${srcLink(x.src_full)}<span>${x.cells_in_hotspots} (${fmt(100 * x.share, 0)}%)</span></div>`).join("");
}
$("#mapKind").onchange = drawHeat; $("#showPath").onchange = drawHeat; $("#relScale").onchange = drawHeat;
window.addEventListener("resize", () => { if ($("#v-layout").classList.contains("active")) drawHeat(); });

/* ------------------------------------------------------------------ paths */
function renderPaths() {
  const r = RP.result;
  $("#pathTable tbody").innerHTML = (r.paths || []).map((p, i) => `<tr data-i="${i}" class="${i === RP.selPath ? "sel" : ""}">
    <td>${i}</td><td class="${p.slack < 0 ? "neg" : ""}">${fmt(p.slack)}</td><td>${fmt(p.cell_delay)}</td><td>${fmt(p.wire_delay)}</td>
    <td>${fmt(p.wire_impact)}</td><td>${p.levels}</td><td>${fmt(p.span_um)}</td><td class="mono">${esc(p.startpoint)} → ${esc(p.endpoint)}</td></tr>`).join("");
  $$("#pathTable tbody tr").forEach(tr => tr.onclick = () => selectPath(+tr.dataset.i));
  if ((r.paths || []).length) selectPath(RP.selPath);
}
function selectPath(i) {
  RP.selPath = i;
  $$("#pathTable tbody tr").forEach(tr => tr.classList.toggle("sel", +tr.dataset.i === i));
  const p = RP.result.paths[i], u = RP.result.time_unit;
  $("#pathDetail").innerHTML = `<div><b>${esc(p.startpoint)} → ${esc(p.endpoint)}</b></div>
    <div class="muted">slack ${fmt(p.slack)} ${u} · arrival ${fmt(p.arrival)} · cells ${fmt(p.cell_delay)} · wire RC ${fmt(p.wire_delay)} ·
    wire impact ${fmt(p.wire_impact)} · ${p.levels} levels · span ${fmt(p.span_um)} µm</div>
    <h3>RTL lines</h3>${(p.rtl_lines || []).map(s => `<div>${srcLink(s)}</div>`).join("") || "<span class='muted'>–</span>"}
    <h3>Stages</h3>${(p.stages || []).map(s => `<div class="stage"><span>${fmt(s.arrival)}</span><span><span class="mono">${esc(s.inst)}</span>
      <span class="muted">${esc(s.cell)}</span><br>${s.src ? srcLink(s.src) : ""} <span class="muted mono">${esc(s.net)}</span></span></div>`).join("")}
    <p><button id="btnShowPath">Show on layout</button></p>`;
  $("#btnShowPath").onclick = () => { $("#showPath").checked = true; RP.tab("layout"); };
}
RP.openFirstLine = () => {
  const x = (RP.result.rtl_lines || [])[0] || (RP.result.congestion_rtl || [])[0];
  if (!x) return false;
  openSrc(x.src_full);
  return true;
};

/* ------------------------------------------------------------------ RTL viewer */
function renderFiles() {
  const cnt = f => Object.keys(RP.critBySrc).filter(s => s.startsWith(f + ":")).length +
                   Object.keys(RP.congBySrc).filter(s => s.startsWith(f + ":")).length;
  $("#fileList").innerHTML = RP.files.map(f => `<div class="file" data-file="${esc(f)}" title="${esc(f)}">${esc(base(f))}<span class="n">${cnt(f) || ""}</span></div>`).join("");
  $$("#fileList .file").forEach(d => d.onclick = () => showFile(d.dataset.file));
}
async function showFile(f, line) {
  RP.file = f;
  $$("#fileList .file").forEach(d => d.classList.toggle("sel", d.dataset.file === f));
  $("#srcName").textContent = f;
  if (!RP.src[f]) RP.src[f] = await api("read_source", f);
  const s = RP.src[f];
  if (s.error) { $("#code").textContent = s.error; return; }
  const lines = s.text.split("\n");
  $("#code").innerHTML = lines.map((t, k) => {
    const key = `${f}:${k + 1}`, cr = RP.critBySrc[key], cg = RP.congBySrc[key];
    const cls = (cr ? " crit" : "") + (cg ? " cong" : "");
    return `<div class="ln${cls}" data-line="${k + 1}"><span class="no">${k + 1}</span><span class="mk"></span><span>${esc(t) || " "}</span></div>`;
  }).join("");
  $$("#code .ln.crit, #code .ln.cong").forEach(d => d.onclick = () => lineInfo(f, +d.dataset.line));
  if (line) {
    const el = $(`#code .ln[data-line="${line}"]`);
    if (el) { el.classList.add("focus"); el.scrollIntoView({block: "center"}); }
    lineInfo(f, line);
  }
}
function openSrc(s) {
  const r = resolveSrc(s); if (!r) return;
  RP.tab("rtl"); showFile(r.file, r.line);
}
function lineInfo(f, line) {
  const key = `${f}:${line}`, cr = RP.critBySrc[key], cg = RP.congBySrc[key], u = RP.result.time_unit;
  const paths = (RP.result.paths || []).map((p, i) => [p, i]).filter(([p]) => (p.stages || []).some(s => s.src === key) ||
    (p.rtl_lines || []).includes(`${base(f)}:${line}`)).slice(0, 12);
  const bins = Object.entries(RP.result.congestion_bins || {}).filter(([, b]) => b.lines.some(([s]) => s === key));
  $("#lineInfo").innerHTML = `<div class="mono">${esc(base(f))}:${line}</div>
    ${cr ? `<h3>Timing</h3><div>worst slack <b>${fmt(cr.worst_slack)}</b> ${u}${cr.max_wire_impact !== undefined ? ` · wire impact ${fmt(cr.max_wire_impact)}` : ""}</div>` : ""}
    ${paths.length ? `<div class="muted">${paths.length} reported path(s):</div>` + paths.map(([p, i]) =>
      `<div class="lrow"><a class="link" data-path="${i}">#${i} ${esc(p.endpoint)}</a><span>${fmt(p.slack)}</span></div>`).join("") : ""}
    ${cg ? `<h3>Congestion</h3><div>${cg.cells_in_hotspots} of the line's ${cg.cells_total} cells sit in congested bins (${fmt(100 * cg.share, 0)}%)</div>` : ""}
    ${bins.length ? `<div class="muted">in ${bins.length} hot bin(s)</div>` + bins.slice(0, 10).map(([k, b]) =>
      `<div class="lrow"><a class="link" data-bin="${k}">bin ${k}</a><span>util ${fmt(b.util, 2)}</span></div>`).join("") : ""}`;
  $$("#lineInfo [data-path]").forEach(a => a.onclick = () => { selectPath(+a.dataset.path); RP.tab("paths"); });
  $$("#lineInfo [data-bin]").forEach(a => a.onclick = () => { RP.tab("layout"); selectBin(a.dataset.bin.split(",").map(Number)); });
}
$("#btnEditor").onclick = () => {
  const el = $("#code .ln.focus"); if (RP.file) api("open_in_editor", RP.file, el ? +el.dataset.line : 1);
};

/* ------------------------------------------------------------------ LLM review */
function renderReview(d) {
  if (!d) { $("#review").innerHTML = `<p class="muted">No review yet. The review sends the report and the RTL lines it reads to the Claude API (ANTHROPIC_API_KEY or <code>ant auth login</code>).</p>`; return; }
  const v = d.verdict || {}, m = d._meta || {};
  $("#review").innerHTML = `<p>${esc(d.summary)}</p>
    <p class="muted">timing <b>${esc(v.timing)}</b> · congestion <b>${esc(v.congestion)}</b> · main bottleneck <b>${esc(v.main_bottleneck)}</b>
    · ${esc(m.model || "")} ${m.seconds ? "· " + m.seconds + " s" : ""} ${m.runs && m.runs.length ? "· checked runs: " + m.runs.join(", ") : ""}</p>
    <h2>Findings</h2>${(d.findings || []).map(f => `<div class="finding ${esc(f.severity)}"><b>[${esc(f.id)}] ${esc(f.category)}</b>
      <span class="badge">${esc(f.severity)}</span><div>${(f.locations || []).map(s => srcLink(s, s)).join(" · ")}</div>
      <div>${esc(f.explanation)}</div><div class="muted">evidence: ${esc(f.evidence)}</div></div>`).join("")}
    <h2>Suggested RTL changes</h2>${(d.suggestions || []).map(s => `<div class="sugg"><b>${esc(s.technique)}</b> ${srcLink(s.location, s.location)}
      <span class="badge ${s.checked ? "ok" : ""}">${s.checked ? "checked" : "unchecked"}</span>
      <div>${esc(s.description)}</div><pre>${esc(s.before)}</pre><pre>${esc(s.after)}</pre>
      <div>expected: ${esc(s.expected_effect)} · cost: ${esc(s.cost)}</div>${s.checked ? `<div class="muted">measured: ${esc(s.measured)}</div>` : ""}</div>`).join("")}
    ${(d.limits || []).length ? `<h2>Limits</h2><ul>${d.limits.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
    <p class="muted">${esc(m.advisory || "")}</p>`;
}
$("#btnReview").onclick = async () => {
  if (!RP.result) return;
  const id = await api("start_review", RP.result._path, $("#allowRuns").checked, $("#effort").value, 3);
  poll(id, "#reviewStatus", null, j => { if (j.status === "done") { renderReview(j.result); } });
};
$("#btnPrompt").onclick = async () => {
  if (!RP.result) return;
  const t = await api("export_prompt", RP.result._path);
  try { await navigator.clipboard.writeText(t); $("#reviewStatus").textContent = "prompt copied to the clipboard"; }
  catch { $("#review").innerHTML = `<pre class="log">${esc(t)}</pre>`; }
};

/* ------------------------------------------------------------------ jobs / run form */
async function poll(id, statusSel, logSel, done) {
  let since = 0;
  const tick = async () => {
    const j = await api("job", id, since);
    since = j.n || since;
    if (logSel && j.log && j.log.length) { const el = $(logSel); el.textContent += j.log.join("\n") + "\n"; el.scrollTop = el.scrollHeight; }
    $(statusSel).textContent = j.status === "running" ? `running… ${j.seconds}s ${(j.log || []).slice(-1)[0] || ""}` :
      j.status === "done" ? `done in ${j.seconds}s` : `failed: ${j.error || ""}`;
    if (j.status === "running") setTimeout(tick, 1000); else done && done(j);
  };
  tick();
}
$("#runForm").onsubmit = async e => {
  e.preventDefault();
  const files = $("#fFiles").dataset.files ? JSON.parse($("#fFiles").dataset.files) : [];
  const form = {files, filelist: $("#fList").value, top: $("#fTop").value, period: $("#fPeriod").value, sdc: $("#fSdc").value,
    mode: $("#fMode").value, netlist: $("#fNet").value, util: $("#fUtil").value, ar: $("#fAr").value, grt: $("#fGrt").checked, out: $("#fOut").value};
  $("#runLog").textContent = "";
  const id = await api("start_run", form);
  poll(id, "#runStatus", "#runLog", j => { if (j.status === "done" && j.result) load(j.result).then(() => RP.tab("overview")); });
};
$("#pickFiles").onclick = async () => { const f = await api("pick_files", "rtl"); if (f.length) { $("#fFiles").value = f.map(base).join(", "); $("#fFiles").dataset.files = JSON.stringify(f); } };
$("#pickList").onclick = async () => { const f = await api("pick_files", "f"); if (f.length) $("#fList").value = f[0]; };
$("#pickSdc").onclick = async () => { const f = await api("pick_files", "sdc"); if (f.length) $("#fSdc").value = f[0]; };
$("#pickOut").onclick = async () => { const f = await api("pick_folder"); if (f) $("#fOut").value = f; };
$("#btnNew").onclick = () => RP.tab("run");
$("#btnOpen").onclick = async () => { const p = await api("pick_result"); if (p) load(p); };
$("#recent").onchange = e => { if (e.target.value) load(e.target.value); e.target.value = ""; };
async function refreshRecent() {
  const r = await api("recent");
  $("#recent").innerHTML = `<option value="">Recent…</option>` + r.map(p => `<option value="${esc(p)}">${esc(p)}</option>`).join("");
}

/* ------------------------------------------------------------------ start */
(async () => {
  refreshRecent();
  const init = await api("initial");
  if (init) load(init).catch(e => window.__rpErrors.push(String(e)));
})();
