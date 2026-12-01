/* rtlq GUI - single-page front end, no external libraries. */
'use strict';
(() => {
const TOKEN = document.querySelector('meta[name=rtlq-token]').content;
/* desktop app (pywebview): no server, the page calls Python through window.pywebview.api */
const DESKTOP = TOKEN === '__desktop__';
if (DESKTOP) document.documentElement.classList.add('desktop');
window.__rtlqErrors = [];
let _bridge = null;
function bridge() {
  if (_bridge) return _bridge;
  _bridge = (window.pywebview && window.pywebview.api) ? Promise.resolve(window.pywebview.api)
    : new Promise(res => window.addEventListener('pywebviewready', () => res(window.pywebview.api), { once: true }));
  return _bridge;
}
const NS = 'http://www.w3.org/2000/svg';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

// ------------------------------------------------------------------ DOM helpers
function setAttrs(e, a) {
  for (const [k, v] of Object.entries(a || {})) {
    if (v == null || v === false) continue;
    if (k === 'text') e.textContent = v;
    else if (k === 'html') e.innerHTML = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else e.setAttribute(k, v === true ? '' : v);
  }
}
function put(e, kids) {
  for (const k of kids.flat(Infinity)) {
    if (k == null || k === false) continue;
    e.append(k.nodeType ? k : document.createTextNode(String(k)));
  }
  return e;
}
const el = (tag, a, ...kids) => { const e = document.createElement(tag); setAttrs(e, a); return put(e, kids); };
const sv = (tag, a, ...kids) => { const e = document.createElementNS(NS, tag); setAttrs(e, a); return put(e, kids); };
/* preferences: localStorage in the browser; in the desktop app a JSON file in the user's config
   directory (read at start-up into window.RTLQ_PREFS, written back through the bridge) */
const PREFS = DESKTOP ? Object.assign({}, window.RTLQ_PREFS || {}) : null;
let prefsT = 0;
const store = {
  get(k, d) {
    if (PREFS) return k in PREFS ? PREFS[k] : d;
    try { const v = localStorage.getItem('rtlq.' + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; }
  },
  set(k, v) {
    if (PREFS) {
      PREFS[k] = v; clearTimeout(prefsT);
      prefsT = setTimeout(() => bridge().then(b => b.save_prefs(PREFS)).catch(() => {}), 300);
      return;
    }
    try { localStorage.setItem('rtlq.' + k, JSON.stringify(v)); } catch (e) { /* private mode */ }
  },
};
const MINUS = '−';
const fmt0 = v => (v == null ? '–' : Math.round(v).toLocaleString('en-US'));
const fps = v => (v == null ? '–' : fmt0(v) + ' ps');
const fsl = v => (v == null ? '–' : (v >= 0 ? '+' : MINUS) + fmt0(Math.abs(v)));
const short = (s, n = 28) => { s = String(s); if (s.length <= n) return s; const a = Math.ceil((n - 1) * 0.4); return s.slice(0, a) + '…' + s.slice(-(n - 1 - a)); };
const _cv = document.createElement('canvas').getContext('2d');
const tw = (txt, font = '650 12px system-ui, sans-serif') => { _cv.font = font; return _cv.measureText(txt).width; };
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

// ------------------------------------------------------------------ i18n
const I18N = {
  en: {
    appName: 'RTL timing', newAnalysis: 'New analysis', export: 'Export', formTitle: 'Estimate the critical path of an RTL design',
    formSub: 'No synthesis needed: pick the RTL, press Analyze, then explore the register-to-register graph.',
    files: '1. Design files', browse: 'Browse files…', examples: 'Examples ▾', pathPh: 'or paste a path (file or .f list) and press Enter',
    top: '2. Top module', topPh: 'auto-detect', tech: '3. Technology', clockPeriod: 'Clock period (ps)', clockPh: 'technology default',
    fast: 'Fast mode (word-level model only)', advanced: 'Advanced options', defines: 'Defines (one per line, NAME or NAME=VALUE)',
    includes: 'Include directories (one per line)', exceptions: 'Timing exceptions',
    excHint: 'false_path FROM:TO, multicycle FROM:TO:N, disable PATTERN. Patterns are globs on signal names (*, ?, {a,b}, name[7:0]).',
    frontend: 'Front end', blackbox: 'Unknown modules are black boxes', ignoreIo: 'Do not time input/output paths',
    direct: 'direct connection (no logic)', fitAll: 'Fit the whole graph', fitCrit: 'Focus on the critical path',
    cancel: 'Cancel', analyze: 'Analyze', filterPh: 'Filter endpoints…', violOnly: 'violating only',
    tabReg: 'Reg2Reg', tabOps: 'Operators', tabPaths: 'Paths', tabSrc: 'Source', close: 'Close', allFiles: 'all files', add: 'Add selected',
    noFiles: 'Add at least one RTL file (or a .f list).', stage_queued: 'Starting…', stage_frontend: 'Reading the RTL with Yosys…',
    stage_timing: 'Building the timing graph and running STA…', analyzing: 'Analyzing', elapsed: 'elapsed {0} s',
    minPeriod: 'Minimum period', fmax: 'Fmax', slackAt: 'Slack @ {0}', worstSlack: 'Worst slack', violating: 'Violating endpoints', tns: 'TNS',
    model: 'Model', expErr: 'expected error ±{0}% (leave-one-out)', agree: 'word / SOG agreement', clocks: 'Clocks', noEndpoints: 'No timed endpoint',
    regHelp: 'Registers and ports are nodes; an edge is a combinational path (colour = slack). Click to inspect, double-click an edge for its operators.',
    nEnd: 'Endpoints', nSrc: 'Sources each', fit: 'Fit', reset: 'Reset', regEmpty: 'No register-to-register path to show.',
    opsHelp: 'Left: launching registers / inputs. Middle: operators. Right: the capturing register. Red = critical path; dashed = structural link.',
    maxOps: 'Max operators', critOnly: 'Critical path only', allSources: 'all sources', pickEnd: 'Pick an endpoint on the left, or double-click a node in Reg2Reg.',
    truncated: 'Showing the {0} most critical of {1} operators', slack: 'Slack', arrival: 'Arrival', delay: 'Delay', width: 'Width', type: 'Type',
    rtlLines: 'RTL lines', merged: 'Merged cells', bits: 'Bits', kind: 'Kind', clock: 'Clock', operators: 'Operators', levels: 'Gate levels',
    from: 'From', to: 'To', worstBit: 'Worst bit', startpoint: 'Startpoint', endpoint: 'Endpoint', note: 'Note', openOps: 'Open operator graph',
    expandIn: 'More sources', expandOut: 'Show what it feeds', falsePath: 'Treat as false path', whatIf: 'What-if', undo: 'Undo',
    designInfo: 'Design', tech2: 'Technology', filesLbl: 'Files', runtime: 'Runtime', warnings: 'Warnings', inventory: 'Inventory', none: 'none',
    whatIfChip: 'What-if: {0}', whatIfBefore: 'min period {0} (was {1})', curPath: 'Path of the current operator view', topPaths: 'Most critical paths',
    pathHdr: '{0} → {1}', arrivalAt: 'arrival', setup: 'setup', launch: 'launch', opArc: 'operator / arc', rtl: 'RTL', signal: 'signal',
    srcLegend: 'worst slack of the operators on each line', noSource: 'No source available.', file: 'File',
    err: 'Error', busy: 'An analysis is already running.', copied: 'Copied', quitAsk: 'Stop the rtlq server?', stopped: 'Server stopped. You can close this tab.',
    ep: 'endpoint', online: 'ok', sourceTiming: 'timing', whatifRunning: 'Re-analysing…', slackLegend: 'slack',
    legNeg: 'violating', legLow: '<10% of period', legMid: '<30%', legOk: 'met', legNa: 'n/a', cdc: 'clock-domain crossing (not timed)',
    exportHtml: 'HTML report', exportJson: 'JSON', crit: 'critical', cycles: 'multicycle', tryAnother: 'Try another endpoint.',
    saved: 'Saved: {0}', tabSug: 'Suggestions', shortcuts: 'Keys: F fit · C critical path · Esc clear · 1-5 tabs',
    sugIntro: 'rtlq never edits your RTL. These suggestions show where and how the critical paths can be shortened: apply the ones you accept, then analyse again to measure them.',
    sugRules: 'From the timing paths (rule-based, no LLM)', sugCur: 'For the current operator view',
    sugNone: 'No known slow structure on the critical paths: the operators are already in their fast form. Ask Claude for design-specific ideas.',
    sugLlm: 'Claude review: design-specific suggestions', askClaude: 'Ask Claude…',
    consent: 'This sends the RTL source of this design (comments removed) and its timing report to the Claude API (Anthropic). Continue?',
    copyPrompt: 'Copy the prompt for another LLM', pasteAnswer: 'Paste an answer', applyAnswer: 'Read the answer',
    answerPh: 'Paste the JSON answer of the LLM here', noSdk: 'The anthropic package is not installed (pip install anthropic): use the prompt with another LLM.',
    noKey: 'ANTHROPIC_API_KEY is not set for the server: the call may fail.', llmRunning: 'Asking Claude… (this can take a minute)',
    stage_llm: 'Waiting for Claude…', share: '{0}% of the path', latency: 'changes latency', noLatency: 'same latency',
    pattern: 'Pattern of the change', sketch: 'Sketch of the change', expected: 'expected −{0}%',
    verdicts: 'Path verdicts (proposals, not applied)', caveats: 'Model caveats', quality: 'RTL quality issues',
    whatifLlm: 'What-if with the proposed exceptions: {0} (estimate {1})', hintsChip: '{0} suggestion(s)',
    relatedHints: 'Suggestions for this operator', structural: 'Structural links', promptBox: 'Prompt (copy it by hand if the clipboard is blocked)',
    copiedPrompt: 'Prompt copied ({0} characters): paste it into any LLM, then paste its JSON answer here.', llmDone: 'Claude review added',
    noLlmYet: 'No review yet.', opGraph: 'Operator graph', changes: 'Suggested RTL changes',
    hk_serial_chain: 'Bit-serial chain written as a loop', hk_serial_mux: 'Loop-carried selection chain',
    hk_priority_chain: 'Priority if / else-if chain', hk_multiplier: 'Multiplier fills the cycle', hk_mac: 'Multiply-accumulate in one cycle',
    hk_divider: 'Combinational divider', hk_arith_series: 'Arithmetic operators in series', hk_shift_amount: 'Shift amount computed in the same cycle',
    hk_control_depth: 'Deep control logic over many lines', hk_input_path: 'Critical path starts at an input port',
  },
  vi: {
    appName: 'Timing RTL', newAnalysis: 'Phân tích mới', export: 'Xuất', formTitle: 'Ước lượng critical path của thiết kế RTL',
    formSub: 'Không cần synthesis: chọn RTL, bấm Phân tích rồi xem đồ thị register-to-register.',
    files: '1. File thiết kế', browse: 'Chọn file…', examples: 'Ví dụ ▾', pathPh: 'hoặc dán đường dẫn (file hoặc danh sách .f) rồi Enter',
    top: '2. Module top', topPh: 'tự phát hiện', tech: '3. Công nghệ', clockPeriod: 'Chu kỳ clock (ps)', clockPh: 'mặc định của công nghệ',
    fast: 'Chế độ nhanh (chỉ mô hình word-level)', advanced: 'Tùy chọn nâng cao', defines: 'Define (mỗi dòng một, NAME hoặc NAME=VALUE)',
    includes: 'Thư mục include (mỗi dòng một)', exceptions: 'Timing exception',
    excHint: 'false_path FROM:TO, multicycle FROM:TO:N, disable PATTERN. Pattern là glob trên tên tín hiệu (*, ?, {a,b}, name[7:0]).',
    frontend: 'Front end', blackbox: 'Module không định nghĩa là black box', ignoreIo: 'Không tính đường input/output',
    direct: 'nối trực tiếp (không có logic)', fitAll: 'Vừa toàn bộ đồ thị', fitCrit: 'Tập trung vào critical path',
    cancel: 'Hủy', analyze: 'Phân tích', filterPh: 'Lọc endpoint…', violOnly: 'chỉ endpoint vi phạm',
    tabReg: 'Reg2Reg', tabOps: 'Operator', tabPaths: 'Path', tabSrc: 'Mã nguồn', close: 'Đóng', allFiles: 'tất cả file', add: 'Thêm mục đã chọn',
    noFiles: 'Hãy thêm ít nhất một file RTL (hoặc danh sách .f).', stage_queued: 'Đang khởi động…', stage_frontend: 'Đang đọc RTL bằng Yosys…',
    stage_timing: 'Đang dựng timing graph và chạy STA…', analyzing: 'Đang phân tích', elapsed: 'đã chạy {0} s',
    minPeriod: 'Chu kỳ tối thiểu', fmax: 'Fmax', slackAt: 'Slack @ {0}', worstSlack: 'Slack tệ nhất', violating: 'Endpoint vi phạm', tns: 'TNS',
    model: 'Mô hình', expErr: 'sai số kỳ vọng ±{0}% (leave-one-out)', agree: 'độ khớp word / SOG', clocks: 'Clock', noEndpoints: 'Không có endpoint được tính',
    regHelp: 'Register và port là node; mỗi cạnh là đường tổ hợp (màu = slack). Bấm để xem, nháy đúp cạnh để mở operator.',
    nEnd: 'Endpoint', nSrc: 'Nguồn mỗi endpoint', fit: 'Vừa khung', reset: 'Đặt lại', regEmpty: 'Không có đường register-to-register để hiển thị.',
    opsHelp: 'Trái: register/input phát. Giữa: operator. Phải: register bắt. Đỏ = critical path; nét đứt = liên kết cấu trúc.',
    maxOps: 'Số operator tối đa', critOnly: 'Chỉ critical path', allSources: 'tất cả nguồn', pickEnd: 'Chọn một endpoint ở bên trái, hoặc nháy đúp một node trong Reg2Reg.',
    truncated: 'Hiển thị {0} operator tới hạn nhất trong {1}', slack: 'Slack', arrival: 'Arrival', delay: 'Trễ', width: 'Độ rộng', type: 'Loại',
    rtlLines: 'Dòng RTL', merged: 'Cell gộp', bits: 'Số bit', kind: 'Kiểu', clock: 'Clock', operators: 'Operator', levels: 'Số tầng cổng',
    from: 'Từ', to: 'Đến', worstBit: 'Bit tệ nhất', startpoint: 'Startpoint', endpoint: 'Endpoint', note: 'Ghi chú', openOps: 'Mở đồ thị operator',
    expandIn: 'Thêm nguồn', expandOut: 'Xem nó cấp cho đâu', falsePath: 'Coi là false path', whatIf: 'Giả định', undo: 'Hoàn tác',
    designInfo: 'Thiết kế', tech2: 'Công nghệ', filesLbl: 'File', runtime: 'Thời gian chạy', warnings: 'Cảnh báo', inventory: 'Thống kê', none: 'không có',
    whatIfChip: 'Giả định: {0}', whatIfBefore: 'chu kỳ tối thiểu {0} (trước: {1})', curPath: 'Path của đồ thị operator hiện tại', topPaths: 'Các path tới hạn nhất',
    pathHdr: '{0} → {1}', arrivalAt: 'arrival', setup: 'setup', launch: 'phát', opArc: 'operator / cung', rtl: 'RTL', signal: 'tín hiệu',
    srcLegend: 'slack tệ nhất của các operator trên mỗi dòng', noSource: 'Không có mã nguồn.', file: 'File',
    err: 'Lỗi', busy: 'Đang có một phân tích chạy.', copied: 'Đã sao chép', quitAsk: 'Dừng server rtlq?', stopped: 'Đã dừng server. Bạn có thể đóng tab này.',
    ep: 'endpoint', online: 'ok', sourceTiming: 'timing', whatifRunning: 'Đang phân tích lại…', slackLegend: 'slack',
    legNeg: 'vi phạm', legLow: '<10% chu kỳ', legMid: '<30%', legOk: 'đạt', legNa: 'n/a', cdc: 'qua clock domain (không tính)',
    exportHtml: 'Báo cáo HTML', exportJson: 'JSON', crit: 'critical', cycles: 'multicycle', tryAnother: 'Hãy thử endpoint khác.',
    saved: 'Đã lưu: {0}', tabSug: 'Gợi ý', shortcuts: 'Phím: F vừa khung · C critical path · Esc bỏ chọn · 1-5 chuyển tab',
    sugIntro: 'rtlq không sửa RTL của bạn. Các gợi ý dưới đây chỉ ra chỗ và cách rút ngắn critical path: bạn áp dụng gợi ý nào mình đồng ý, rồi phân tích lại để đo hiệu quả.',
    sugRules: 'Từ các timing path (theo luật, không dùng LLM)', sugCur: 'Cho đồ thị operator hiện tại',
    sugNone: 'Không thấy cấu trúc chậm quen thuộc nào trên critical path: các operator đã ở dạng nhanh. Hãy hỏi Claude để có gợi ý riêng cho design.',
    sugLlm: 'Review bằng Claude: gợi ý riêng cho design', askClaude: 'Hỏi Claude…',
    consent: 'Thao tác này gửi mã nguồn RTL của design (đã bỏ comment) và báo cáo timing tới Claude API (Anthropic). Tiếp tục?',
    copyPrompt: 'Sao chép prompt cho LLM khác', pasteAnswer: 'Dán câu trả lời', applyAnswer: 'Đọc câu trả lời',
    answerPh: 'Dán câu trả lời JSON của LLM vào đây', noSdk: 'Chưa cài gói anthropic (pip install anthropic): hãy dùng prompt với một LLM khác.',
    noKey: 'Server chưa có ANTHROPIC_API_KEY: lời gọi có thể lỗi.', llmRunning: 'Đang hỏi Claude… (có thể mất một phút)',
    stage_llm: 'Đang chờ Claude…', share: '{0}% path', latency: 'đổi latency', noLatency: 'giữ latency',
    pattern: 'Mẫu thay đổi', sketch: 'Phác thảo thay đổi', expected: 'kỳ vọng −{0}%',
    verdicts: 'Kết luận về path (đề xuất, chưa áp dụng)', caveats: 'Lưu ý về mô hình', quality: 'Vấn đề chất lượng RTL',
    whatifLlm: 'Giả định với các exception được đề xuất: {0} (ước lượng {1})', hintsChip: '{0} gợi ý',
    relatedHints: 'Gợi ý cho operator này', structural: 'Liên kết cấu trúc', promptBox: 'Prompt (sao chép thủ công nếu clipboard bị chặn)',
    copiedPrompt: 'Đã sao chép prompt ({0} ký tự): dán vào LLM bất kỳ, rồi dán câu trả lời JSON vào đây.', llmDone: 'Đã thêm review của Claude',
    noLlmYet: 'Chưa có review.', opGraph: 'Đồ thị operator', changes: 'Thay đổi RTL được gợi ý',
    hk_serial_chain: 'Chuỗi nối tiếp từng bit viết bằng vòng lặp', hk_serial_mux: 'Chuỗi chọn nối tiếp qua vòng lặp',
    hk_priority_chain: 'Chuỗi if / else-if ưu tiên', hk_multiplier: 'Bộ nhân chiếm hết chu kỳ', hk_mac: 'Nhân-cộng dồn trong một chu kỳ',
    hk_divider: 'Bộ chia tổ hợp', hk_arith_series: 'Các toán tử số học nối tiếp', hk_shift_amount: 'Lượng dịch tính ngay trong cùng chu kỳ',
    hk_control_depth: 'Logic điều khiển sâu qua nhiều dòng', hk_input_path: 'Critical path bắt đầu từ cổng input',
  },
};
let lang = store.get('lang', (navigator.language || 'en').toLowerCase().startsWith('vi') ? 'vi' : 'en');
const t = (k, ...a) => {
  let s = (I18N[lang] && I18N[lang][k]) ?? I18N.en[k] ?? k;
  a.forEach((v, i) => { s = s.replace('{' + i + '}', v); });
  return s;
};
function applyLang() {
  document.documentElement.lang = lang;
  $$('[data-i18n]').forEach(e => { e.textContent = t(e.dataset.i18n); });
  $$('[data-i18n-ph]').forEach(e => { e.placeholder = t(e.dataset.i18nPh); });
  $('#lang').value = lang;
}

// ------------------------------------------------------------------ API
async function api(path, opt = {}) {
  if (DESKTOP) {
    const b = await bridge(), i = path.indexOf('?');
    const r = await b.call(opt.method || (opt.body ? 'POST' : 'GET'), i < 0 ? path : path.slice(0, i), i < 0 ? '' : path.slice(i + 1),
      opt.body || null);
    if (!r || r.status >= 400) throw new Error((r && r.data && r.data.error) || 'request failed');
    return r.data;
  }
  const r = await fetch('/api/' + path, {
    method: opt.method || (opt.body ? 'POST' : 'GET'),
    headers: Object.assign({ 'X-RTLQ-Token': TOKEN }, opt.body ? { 'Content-Type': 'application/json' } : {}),
    body: opt.body ? JSON.stringify(opt.body) : undefined,
  });
  let d = null;
  try { d = await r.json(); } catch (e) { /* not json */ }
  if (!r.ok) throw new Error((d && d.error) || ('HTTP ' + r.status));
  return d;
}
const sapi = (what, q) => api(`s/${S.session}/${what}` + (q ? '?' + new URLSearchParams(q) : ''));

// ------------------------------------------------------------------ state
const S = {
  info: null, session: null, sum: null, tab: 'reg', period: 1000, sel: null,
  reg: { nodes: new Map(), edges: new Map(), nEnd: 16, nSrc: 3 },
  ops: null, opsReq: { end: null, start: null, max: 220, critOnly: false }, srcData: null, hl: null,
  regEls: null, opsEls: null, epFilter: '', onlyViol: false,
};
const F = { files: [], filelist: [] };      // form state

const heat = (sl, P) => (sl == null ? 'na' : sl < 0 ? 'neg' : (P ? sl / P : 1) < 0.1 ? 'low' : (P ? sl / P : 1) < 0.3 ? 'mid' : 'ok');
const heatCls = { neg: 'neg', low: 'low', mid: 'mid', ok: 'okc', na: '' };

// ------------------------------------------------------------------ tooltip / toast
const tipEl = $('#tip');
function showTip(ev, html) {
  tipEl.innerHTML = html; tipEl.hidden = false;
  const r = tipEl.getBoundingClientRect();
  let x = ev.clientX + 14, y = ev.clientY + 14;
  if (x + r.width > innerWidth - 8) x = ev.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = ev.clientY - r.height - 14;
  tipEl.style.left = Math.max(4, x) + 'px'; tipEl.style.top = Math.max(4, y) + 'px';
}
const hideTip = () => { tipEl.hidden = true; };
function bindTip(node, fn) {
  node.addEventListener('mousemove', ev => showTip(ev, fn()));
  node.addEventListener('mouseleave', hideTip);
}
let toastT = 0;
function toast(msg) {
  const e = $('#toast'); e.textContent = msg; e.hidden = false;
  clearTimeout(toastT); toastT = setTimeout(() => { e.hidden = true; }, 2600);
}
const esc = s => String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

// ================================================================== DAG layout
function pava(v) {
  const bl = [];
  for (const x of v) {
    bl.push({ s: x, n: 1 });
    while (bl.length > 1) {
      const b = bl[bl.length - 1], a = bl[bl.length - 2];
      if (a.s / a.n <= b.s / b.n) break;
      a.s += b.s; a.n += b.n; bl.pop();
    }
  }
  const out = [];
  for (const b of bl) { const m = b.s / b.n; for (let i = 0; i < b.n; i++) out.push(m); }
  return out;
}

/* Layered layout of a directed graph (cycles allowed): returns node rectangles and edge routes. */
function layoutDag(nodes, edges, o = {}) {
  const gapX = o.gapX || 80, gapY = o.gapY || 18;
  const N = nodes.length, idx = new Map(nodes.map((n, i) => [n.id, i]));
  const ed = [];
  edges.forEach((e, i) => { const a = idx.get(e.from), b = idx.get(e.to); if (a != null && b != null) ed.push({ i, a, b }); });
  // --- feedback edges (DFS)
  const adj = Array.from({ length: N }, () => []), hasIn = new Uint8Array(N);
  ed.forEach(e => { if (e.a !== e.b) { adj[e.a].push(e); hasIn[e.b] = 1; } });
  const st = new Uint8Array(N), back = new Set();
  const roots = [...Array(N).keys()].sort((a, b) => (hasIn[a] - hasIn[b]) || (a - b));
  for (const r of roots) {
    if (st[r]) continue;
    st[r] = 1;
    const stack = [[r, 0]];
    while (stack.length) {
      const top = stack[stack.length - 1], v = top[0];
      if (top[1] < adj[v].length) {
        const e = adj[v][top[1]++];
        if (st[e.b] === 0) { st[e.b] = 1; stack.push([e.b, 0]); } else if (st[e.b] === 1) back.add(e.i);
      } else { st[v] = 2; stack.pop(); }
    }
  }
  const dag = ed.filter(e => e.a !== e.b && !back.has(e.i));
  // --- layers (longest path)
  const indeg = new Int32Array(N), dout = Array.from({ length: N }, () => []);
  dag.forEach(e => { indeg[e.b]++; dout[e.a].push(e.b); });
  const layer = new Int32Array(N), q = [];
  for (let i = 0; i < N; i++) if (!indeg[i]) q.push(i);
  for (let h = 0; h < q.length; h++) {
    const v = q[h];
    for (const w of dout[v]) { layer[w] = Math.max(layer[w], layer[v] + 1); if (--indeg[w] === 0) q.push(w); }
  }
  let maxL = 0; for (let i = 0; i < N; i++) maxL = Math.max(maxL, layer[i]);
  if (o.sinksRight) for (let i = 0; i < N; i++) if (nodes[i].sink && dout[i].length === 0) layer[i] = maxL;
  // --- long edges get dummy nodes so that they can be routed and ordered
  const W = nodes.map(n => n.w), H = nodes.map(n => n.h), L = Array.from(layer);
  const pred = Array.from({ length: N }, () => []), succ = Array.from({ length: N }, () => []);
  const chain = new Map();
  for (const e of dag) {
    let prev = e.a; const ch = [e.a];
    for (let l = L[e.a] + 1; l < L[e.b]; l++) {
      const d = W.length; W.push(0); H.push(6); L.push(l); pred.push([]); succ.push([]);
      succ[prev].push(d); pred[d].push(prev); prev = d; ch.push(d);
    }
    succ[prev].push(e.b); pred[e.b].push(prev); ch.push(e.b);
    chain.set(e.i, ch);
  }
  const M = W.length, lay = Array.from({ length: maxL + 1 }, () => []);
  for (let i = 0; i < M; i++) lay[L[i]].push(i);
  // --- crossing reduction (barycentre sweeps)
  const posIn = new Float64Array(M);
  const setPos = () => lay.forEach(a => a.forEach((v, i) => { posIn[v] = i; }));
  setPos();
  for (let it = 0; it < 12; it++) {
    for (let l = it % 2 ? maxL - 1 : 1; it % 2 ? l >= 0 : l <= maxL; l += it % 2 ? -1 : 1) {
      const nb = it % 2 ? succ : pred;
      const key = new Map(lay[l].map(v => [v, nb[v].length ? nb[v].reduce((s, u) => s + posIn[u], 0) / nb[v].length : posIn[v]]));
      lay[l].sort((a, b) => key.get(a) - key.get(b));
      lay[l].forEach((v, i) => { posIn[v] = i; });
    }
  }
  // --- vertical coordinates: minimise displacement towards neighbours under separation constraints
  const Y = new Float64Array(M);
  const place = (arr, target) => {
    const off = []; let o2 = 0;
    arr.forEach((v, i) => { if (i) o2 += (H[arr[i - 1]] + H[v]) / 2 + (W[v] === 0 || W[arr[i - 1]] === 0 ? 6 : gapY); off.push(o2); if (!i) off[0] = 0; });
    const z = pava(arr.map((v, i) => target[i] - off[i]));
    arr.forEach((v, i) => { Y[v] = z[i] + off[i]; });
  };
  lay.forEach(a => place(a, a.map((v, i) => i * 60)));
  for (let it = 0; it < 8; it++) {
    const down = it % 2 === 0;
    for (let k = 0; k <= maxL; k++) {
      const l = down ? k : maxL - k, nb = down ? pred : succ;
      place(lay[l], lay[l].map(v => (nb[v].length ? nb[v].reduce((s, u) => s + Y[u], 0) / nb[v].length : Y[v])));
    }
  }
  // --- horizontal coordinates
  const colW = lay.map(a => a.reduce((m, v) => Math.max(m, W[v]), 0)), X = [];
  let x0 = 0; colW.forEach((w, l) => { X.push(x0); x0 += w + (w ? gapX : gapX * 0.4); });
  const cx = v => X[L[v]] + colW[L[v]] / 2;
  const pos = new Map();
  nodes.forEach((n, i) => pos.set(n.id, { x: cx(i) - W[i] / 2, y: Y[i] - H[i] / 2, w: W[i], h: H[i], layer: L[i] }));
  // --- routes
  const routes = new Array(edges.length).fill(null);
  let loopK = 0;
  for (const e of ed) {
    const A = pos.get(nodes[e.a].id), B = pos.get(nodes[e.b].id);
    if (e.a === e.b) {
      routes[e.i] = { self: true, pts: [[A.x + A.w * 0.7, A.y], [A.x + A.w * 0.25, A.y]], a: A };
    } else if (back.has(e.i)) {
      routes[e.i] = { back: true, pts: [[A.x + A.w, A.y + A.h / 2], [B.x, B.y + B.h / 2]], k: loopK++ };
    } else {
      const ch = chain.get(e.i), pts = [[A.x + A.w, A.y + A.h / 2]];
      for (let j = 1; j < ch.length - 1; j++) pts.push([cx(ch[j]), Y[ch[j]]]);
      pts.push([B.x, B.y + B.h / 2]);
      routes[e.i] = { pts };
    }
  }
  let x1 = 1e9, y1 = 1e9, x2 = -1e9, y2 = -1e9;
  pos.forEach(p => { x1 = Math.min(x1, p.x); y1 = Math.min(y1, p.y); x2 = Math.max(x2, p.x + p.w); y2 = Math.max(y2, p.y + p.h); });
  if (!pos.size) { x1 = y1 = 0; x2 = y2 = 1; }
  if (back.size || ed.some(e => e.a === e.b)) y1 -= 90;
  return { pos, routes, bbox: [x1, y1, x2, y2] };
}

function routeD(r) {
  const p = r.pts;
  if (r.self) { const [a, b] = p; return `M${a[0]},${a[1]} C${a[0]},${a[1] - 36} ${b[0]},${b[1] - 36} ${b[0]},${b[1]}`; }
  if (r.back) {
    const top = Math.min(p[0][1], p[1][1]) - 60 - (r.k % 5) * 12;
    return `M${p[0][0]},${p[0][1]} C${p[0][0] + 70},${top} ${p[1][0] - 70},${top} ${p[1][0]},${p[1][1]}`;
  }
  let d = `M${p[0][0]},${p[0][1]}`;
  for (let i = 1; i < p.length; i++) {
    const [x0, y0] = p[i - 1], [x1, y1] = p[i], dx = Math.max(18, (x1 - x0) * 0.5);
    d += ` C${x0 + dx},${y0} ${x1 - dx},${y1} ${x1},${y1}`;
  }
  return d;
}
function routeMid(r, tt = 0.5) {
  const p = r.pts;
  if (!r.self && !r.back && tt !== 0.5) {
    const [x0, y0] = p[p.length - 2], [x1, y1] = p[p.length - 1], dx = Math.max(18, (x1 - x0) * 0.5), u = 1 - tt;
    const bz = (a, b, c, d) => u * u * u * a + 3 * u * u * tt * b + 3 * u * tt * tt * c + tt * tt * tt * d;
    return [bz(x0, x0 + dx, x1 - dx, x1), bz(y0, y0, y1, y1)];
  }
  if (r.self) return [(p[0][0] + p[1][0]) / 2, p[0][1] - 28];
  if (r.back) return [(p[0][0] + p[1][0]) / 2, Math.min(p[0][1], p[1][1]) - 48 - (r.k % 5) * 9];
  const i = Math.floor((p.length - 1) / 2), [x0, y0] = p[i], [x1, y1] = p[i + 1];
  return [(x0 + x1) / 2, (y0 + y1) / 2];
}

// ================================================================== graph canvas (pan / zoom)
class Canvas {
  constructor(svg, prefix, minReadable = 0.6) {
    this.svg = svg; this.prefix = prefix; this.minReadable = minReadable; this.k = 1; this.x = 0; this.y = 0; this.bbox = null; this.pend = false;
    this.vp = sv('g', { class: 'vp' });
    const defs = sv('defs');
    for (const c of ['n', 'neg', 'low', 'mid', 'ok', 'na']) {
      defs.append(sv('marker', { id: `${prefix}-mk-${c}`, viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 9, markerHeight: 9, orient: 'auto', markerUnits: 'userSpaceOnUse' },
        sv('path', { d: 'M0,1 L10,5 L0,9 z', class: 'mk-' + c })));
    }
    svg.replaceChildren(defs, this.vp);
    this.empty = null;
    svg.addEventListener('wheel', ev => {
      ev.preventDefault();
      const r = svg.getBoundingClientRect();
      this.zoomAt(Math.exp(-ev.deltaY * 0.0016), ev.clientX - r.left, ev.clientY - r.top);
    }, { passive: false });
    let drag = null;
    svg.addEventListener('pointerdown', ev => {
      if (ev.button !== 0 || ev.target.closest('.node, .edge')) return;
      drag = { x: ev.clientX, y: ev.clientY, ox: this.x, oy: this.y };
      svg.setPointerCapture(ev.pointerId); svg.classList.add('drag');
    });
    svg.addEventListener('pointermove', ev => {
      if (!drag) return;
      this.x = drag.ox + ev.clientX - drag.x; this.y = drag.oy + ev.clientY - drag.y; this.apply();
    });
    const end = () => { drag = null; svg.classList.remove('drag'); };
    svg.addEventListener('pointerup', end); svg.addEventListener('pointercancel', end);
    svg.addEventListener('dblclick', ev => { if (!ev.target.closest('.node, .edge')) this.fit(); });
  }
  apply() { this.vp.setAttribute('transform', `translate(${this.x},${this.y}) scale(${this.k})`); }
  zoomAt(f, px, py) {
    const k = clamp(this.k * f, 0.05, 4);
    this.x = px - (px - this.x) * (k / this.k); this.y = py - (py - this.y) * (k / this.k); this.k = k; this.apply();
  }
  zoomCenter(f) { const r = this.svg.getBoundingClientRect(); this.zoomAt(f, r.width / 2, r.height / 2); }
  /* all=false: fit everything, but when that would make the text unreadable (k < 0.6) show the
     critical region instead; all=true: always everything; `focus` (critical region) always. */
  fit(all = false, focus = false) {
    const r = this.svg.getBoundingClientRect();
    if (!this.bbox) return;
    if (r.width < 20) { this.pend = true; return; }
    this.pend = false;
    const LEG = 46;                         // the legend sits on the bottom edge: keep the graph above it
    const fitBox = (box, pad, kmax) => {
      const [x1, y1, x2, y2] = box, bw = Math.max(1, x2 - x1), bh = Math.max(1, y2 - y1);
      const k = clamp(Math.min((r.width - 2 * pad) / bw, (r.height - 2 * pad - LEG) / bh), 0.05, kmax);
      return { k, x: (r.width - bw * k) / 2 - x1 * k, y: (r.height - LEG - bh * k) / 2 - y1 * k };
    };
    let box = this.bbox, pad = 34, v = fitBox(box, pad, 1.25);
    if ((focus || (!all && v.k < this.minReadable)) && this.focusBox) { box = this.focusBox; pad = 70; v = fitBox(box, pad, 1.1); }
    const floor = this.minReadable * 0.85;
    if (!all && v.k < floor) {              // too long to read at once: start at a legible scale, at the left of the region
      v = { k: floor, x: pad - box[0] * floor, y: r.height / 2 - ((box[1] + box[3]) / 2) * floor };
    }
    this.k = v.k; this.x = v.x; this.y = v.y; this.apply();
  }
  clear(msg) {
    this.vp.replaceChildren(); this.bbox = null; this.k = 1; this.x = 0; this.y = 0; this.apply();
    const host = this.svg.parentElement;
    $$('.empty', host).forEach(e => e.remove());
    if (msg) host.append(el('div', { class: 'empty', text: msg }));
  }
  setData(bbox, focusBox = null) { this.bbox = bbox; this.focusBox = focusBox; $$('.empty', this.svg.parentElement).forEach(e => e.remove()); this.fit(); }
  focusOn(rect) {
    const r = this.svg.getBoundingClientRect();
    this.x = r.width / 2 - (rect.x + rect.w / 2) * this.k; this.y = r.height / 2 - (rect.y + rect.h / 2) * this.k; this.apply();
  }
}
let regCv, opsCv;

function zoomButtons(host, cv) {
  host.replaceChildren(
    el('button', { title: '+', onclick: () => cv().zoomCenter(1.25), text: '+' }),
    el('button', { title: '−', onclick: () => cv().zoomCenter(0.8), text: MINUS }),
    el('button', { title: t('fitAll'), onclick: () => cv().fit(true), html: '&#9635;' }),
    el('button', { title: t('fitCrit'), onclick: () => cv().fit(false, true), html: '&#9678;' }));
}
const boxOf = (lay, ids) => {
  let x1 = 1e9, y1 = 1e9, x2 = -1e9, y2 = -1e9;
  ids.forEach(id => { const p = lay.pos.get(id); if (p) { x1 = Math.min(x1, p.x); y1 = Math.min(y1, p.y); x2 = Math.max(x2, p.x + p.w); y2 = Math.max(y2, p.y + p.h); } });
  return x1 > x2 ? null : [x1, y1, x2, y2];
};

// hover: highlight a node with its edges and neighbours, dim the rest
function hoverHL(els, adj, id, on) {
  const nbr = on ? (adj.get(id) || { nodes: new Set(), edges: new Set() }) : null;
  els.nodes.forEach((g, k) => g.classList.toggle('dimmed', !!on && k !== id && !nbr.nodes.has(k)));
  els.edges.forEach((e, k) => { e.vis.classList.toggle('dimmed', !!on && !nbr.edges.has(k)); if (e.lbl) e.lbl.style.opacity = on && !nbr.edges.has(k) ? 0.1 : 1; });
}
function buildAdj(edges) {
  const adj = new Map();
  const get = id => { if (!adj.has(id)) adj.set(id, { nodes: new Set(), edges: new Set() }); return adj.get(id); };
  edges.forEach(e => { const k = e.key; get(e.from).nodes.add(e.to); get(e.from).edges.add(k); get(e.to).nodes.add(e.from); get(e.to).edges.add(k); });
  return adj;
}

// ================================================================== sidebar
function slackClass(sl) { return heatCls[heat(sl, S.period)]; }
function renderSide() {
  const d = S.sum, e = d.estimate, P = S.period;
  const clocks = e.clocks || {}, nclk = Object.keys(clocks).length;
  const card = (k, v, cls = '', wide = false, sub = '') => el('div', { class: `cardx ${cls} ${wide ? 'wide' : ''}` }, el('div', { class: 'k', text: k }), el('div', { class: 'v' }, v), sub ? el('div', { class: 'sub', style: 'font-size:11.5px', text: sub }) : null);
  const cards = [
    card(t('minPeriod'), fps(e.nominal_min_period_ps), '', false, ''),
    card(t('fmax'), fmt0(e.nominal_fmax_mhz) + ' MHz'),
    card(nclk > 1 ? t('worstSlack') : t('slackAt', fps(P)), fsl(e.wns_ps) + ' ps', e.wns_ps < 0 ? 'bad' : 'ok'),
    card(t('violating'), `${e.n_violating ?? 0} / ${e.n_endpoints ?? 0}`, e.n_violating ? 'bad' : '', false, e.n_violating ? t('tns') + ' ' + fsl(e.tns_ps) : ''),
  ];
  const model = [e.model || ''];
  if (e.expected_error_pct) model.push(t('expErr', Math.round(e.expected_error_pct)));
  cards.push(el('div', { class: 'cardx wide' }, el('div', { class: 'k', text: t('model') }),
    el('div', { style: 'font-weight:600;font-size:13px', text: model[0] }),
    model[1] ? el('div', { class: 'sub', style: 'font-size:12px', text: model[1] }) : null,
    e.model_agreement ? el('div', { class: 'sub', style: 'font-size:12px', text: `${t('agree')}: ${e.model_agreement}` }) : null));
  if (nclk > 1) {
    cards.push(el('div', { class: 'cardx wide' }, el('div', { class: 'k', text: t('clocks') }),
      ...Object.entries(clocks).map(([k, v]) => el('div', { style: 'font-size:12.5px;display:flex;justify-content:space-between;gap:8px' },
        el('span', { class: 'mono', text: short(k, 16) }), el('span', { class: v.wns_ps < 0 ? 'neg' : 'okc', text: `${fps(v.min_period_ps)} · ${fsl(v.wns_ps)}` })))));
  }
  $('#cards').replaceChildren(...cards);
  renderEpList();
}
function renderEpList() {
  const f = S.epFilter.toLowerCase(), P = S.period;
  let rows = S.sum.endpoints;
  if (S.onlyViol) rows = rows.filter(r => r.slack < 0);
  if (f) rows = rows.filter(r => r.group.toLowerCase().includes(f));
  const cur = S.sel && S.sel.type === 'node' ? S.sel.id : S.opsReq.end;
  const items = rows.slice(0, 600).map(r => {
    const h = heat(r.slack, P), crit = clamp(1 - (r.slack < 0 ? 0 : r.slack / (P || 1)), 0.04, 1);
    const li = el('li', { class: r.group === cur ? 'on' : '', 'data-g': r.group },
      el('span', { class: 'nm', title: r.group, text: r.group }), el('span', { class: 'sl ' + heatCls[h], text: fsl(r.slack) }),
      el('span', { class: 'mt', text: `${r.bits} bit · ${r.kind}` + (r.start_group ? ` · ← ${short(r.start_group, 22)}` : '') }),
      el('span', { class: 'bar' }, el('i', { style: `width:${(crit * 100).toFixed(0)}%;background:var(--s-${h})` })));
    li.addEventListener('click', () => { selectEnd(r.group); });
    li.addEventListener('dblclick', () => { openOps(r.group, null); });
    return li;
  });
  if (rows.length > 600) items.push(el('li', { class: 'sub', text: `… ${rows.length - 600} more (use the filter)` }));
  if (!rows.length) items.push(el('li', { class: 'sub', text: t('noEndpoints') }));
  $('#epList').replaceChildren(...items);
}

// ================================================================== Reg2Reg view
function kindLabel(k) { return ({ reg: 'register', input: 'input port', output: 'output port', mem: 'memory', blackbox: 'black box', latch: 'latch' })[k] || k; }
function regNodeShape(k, w, h) {
  if (k === 'input') return `M0,0 H${w - 14} L${w},${h / 2} L${w - 14},${h} H0 Z`;
  if (k === 'output') return `M14,0 H${w} V${h} H14 L0,${h / 2} Z`;
  return `M8,0 H${w - 8} Q${w},0 ${w},8 V${h - 8} Q${w},${h} ${w - 8},${h} H8 Q0,${h} 0,${h - 8} V8 Q0,0 8,0 Z`;
}
const nodeSub = n => `${n.bits} bit · ${kindLabel(n.kind)}${n.slack != null ? ' · ' + fsl(n.slack) + ' ps' : ''}`;
async function loadReg(reset = true) {
  if (reset) S.reg.nodes.clear(), S.reg.edges.clear();
  const d = await sapi('overview', { n: S.reg.nEnd, src: S.reg.nSrc });
  mergeReg(d);
  renderReg(true);
}
function mergeReg(d) {
  d.nodes.forEach(n => { S.reg.nodes.set(n.id, Object.assign(S.reg.nodes.get(n.id) || {}, n)); });
  d.edges.forEach(e => S.reg.edges.set(e.id, e));
  S.reg.crit = d.critical_group || S.reg.crit;
}
function renderReg(fit) {
  const nodes = [...S.reg.nodes.values()], edges = [...S.reg.edges.values()].filter(e => S.reg.nodes.has(e.from) && S.reg.nodes.has(e.to));
  const P = S.period;
  regBar();
  if (!nodes.length) { regCv.clear(t('regEmpty')); return; }
  nodes.forEach(n => { n.w = clamp(Math.max(tw(short(n.label, 30)), tw(nodeSub(n), '10.5px system-ui, sans-serif')) + 44, 130, 270); n.h = 50; });
  const lay = layoutDag(nodes, edges, { gapX: 120, gapY: 24 });
  regCv.vp.replaceChildren();
  const worst = edges.reduce((m, e) => (e.slack != null && (m == null || e.slack < m) ? e.slack : m), null);
  const els = { nodes: new Map(), edges: new Map() };
  const ge = sv('g'), gl = sv('g'), gn = sv('g');
  edges.forEach((e, i) => {
    const r = lay.routes[i]; if (!r) return;
    e.key = e.id;
    const h = e.cdc ? 'na' : heat(e.slack, P), crit = e.slack != null && e.slack === worst && e.slack < (P || 1) * 0.3;
    const w = 1.6 + Math.min(2.6, Math.log2(Math.max(1, e.bits)) / 3.2);
    const d = routeD(r);
    const vis = sv('path', { d, class: `edge e-${h}${crit ? ' crit' : ''}${r.back || r.self ? ' back' : ''}`, 'marker-end': `url(#reg-mk-${crit ? 'neg' : h})`, style: `stroke-width:${crit ? w + 1 : w}px` });
    if (e.cdc) vis.setAttribute('stroke-dasharray', '3 5');
    const hit = sv('path', { d, class: 'edge hit' });
    const mid = routeMid(r, 0.68);
    // labels on every edge only for small graphs; otherwise on the critical ones (the tooltip has the rest)
    const showLbl = edges.length <= 40 || e.cdc || (e.slack != null && e.slack < (P || 1) * 0.1);
    const lbl = sv('text', { class: 'elabel', x: mid[0], y: mid[1] - 4, text: !showLbl ? '' : e.cdc ? 'CDC' : fsl(e.slack) });
    const act = () => selectEdge(e.id);
    hit.addEventListener('click', act); hit.addEventListener('dblclick', () => openOps(e.to, e.from));
    bindTip(hit, () => edgeTip(e));
    ge.append(vis, hit); gl.append(lbl);
    els.edges.set(e.id, { vis, hit, lbl, e });
  });
  nodes.forEach(n => {
    const p = lay.pos.get(n.id);
    const h = heat(n.slack, P);
    const g = sv('g', { class: `node k-${n.kind} s-${h}${n.id === S.reg.crit ? ' crit' : ''}`, transform: `translate(${p.x},${p.y})` });
    g.append(sv('path', { class: 'box', d: regNodeShape(n.kind, p.w, p.h) }));
    if (n.kind === 'reg' || n.kind === 'latch') g.append(sv('path', { class: 'clk', d: `M10,${p.h} l5,-7 l5,7` }));
    if (n.kind === 'mem' || n.kind === 'blackbox') g.append(sv('path', { class: 'clk', d: `M8,6 H${p.w - 8} M8,${p.h - 6} H${p.w - 8}` }));
    if (n.slack != null) g.append(sv('rect', { class: 'stripe', x: 0, y: 0, width: 5, height: p.h, rx: 2 }));
    const cxm = p.w / 2 + (n.kind === 'input' ? -4 : n.kind === 'output' ? 6 : 3);
    g.append(sv('text', { class: 't1', x: cxm, y: 21, 'text-anchor': 'middle', text: short(n.label, 30) }),
      sv('text', { class: 't2', x: cxm, y: 38, 'text-anchor': 'middle', text: nodeSub(n) }));
    g.addEventListener('click', () => selectRegNode(n.id));
    g.addEventListener('dblclick', () => { if (n.role !== 'src') openOps(n.id, null); else expandNode(n.id, 'out'); });
    g.addEventListener('mouseenter', () => hoverHL(els, adj, n.id, true)); g.addEventListener('mouseleave', () => hoverHL(els, adj, n.id, false));
    bindTip(g, () => `<b>${esc(n.label)}</b>\n<span class="m">${kindLabel(n.kind)} · ${n.bits} bit${n.domain ? ' · clock ' + esc(n.domain) : ''}${n.slack != null ? '\nworst slack ' + fsl(n.slack) + ' ps' : ''}</span>`);
    els.nodes.set(n.id, g); gn.append(g);
  });
  const adj = buildAdj(edges);
  regCv.vp.append(ge, gl, gn);
  S.regEls = els; S.regLay = lay;
  const worstE = edges.find(e => e.slack === worst && !e.cdc);
  regCv.setData(lay.bbox, worstE ? boxOf(lay, [worstE.from, worstE.to]) : null);
  markSel();
  $('#legReg').replaceChildren(...legendHeat());
}
function edgeTip(e) {
  if (e.cdc) return `<b>${esc(e.from)} → ${esc(e.to)}</b>\n<span class="m">${t('cdc')}</span>`;
  return `<b>${esc(e.from)} → ${esc(e.to)}</b>\n<span class="m">${t('slack')} ${fsl(e.slack)} ps · ${t('delay')} ${fps(e.delay)}\n${e.ops} ${t('operators').toLowerCase()} · ${e.bits} bit · ${t('levels').toLowerCase()} ${e.levels ?? '–'}\n${esc(e.from_signal || '')} → ${esc(e.to_signal || '')}${e.note ? '\n' + esc(e.note) : ''}</span>`;
}
function legendHeat() {
  return [['neg', t('legNeg')], ['low', t('legLow')], ['mid', t('legMid')], ['ok', t('legOk')]].map(([h, l]) =>
    el('span', {}, el('i', { style: `background:var(--s-${h})` }), l));
}
function regBar() {
  const mk = (id, vals, cur, fn) => { const s = el('select', { id, onchange: ev => fn(+ev.target.value) }, vals.map(v => el('option', { value: v, text: v, selected: v === cur }))); return s; };
  $('#barReg').replaceChildren(
    el('span', { class: 'title', text: t('tabReg') }),
    el('label', {}, t('nEnd'), mk('selN', [8, 16, 32, 48], S.reg.nEnd, v => { S.reg.nEnd = v; loadReg(true).catch(showErr); })),
    el('label', {}, t('nSrc'), mk('selS', [2, 3, 5, 8], S.reg.nSrc, v => { S.reg.nSrc = v; loadReg(true).catch(showErr); })),
    el('button', { class: 'btn sm', text: t('reset'), onclick: () => loadReg(true).catch(showErr) }),
    el('button', { class: 'btn sm', text: t('fit'), onclick: () => regCv.fit(true) }),
    el('span', { class: 'sub', text: t('regHelp') }));
}
async function expandNode(id, dir) {
  const d = await sapi('overview', { focus: id, dir });
  const before = S.reg.edges.size;
  mergeReg(d);
  renderReg(true);
  toast(`${S.reg.edges.size - before} →`);
  selectRegNode(id);
}

// ================================================================== Operators view
function opSize(n) {
  if (n.kind === 'op') { n.w = clamp(Math.max(tw(n.sub, '500 10.5px system-ui') + 30, tw(String(n.label), '700 17px system-ui') + 64, 100), 100, 250); n.h = 56; } else { n.w = clamp(Math.max(tw(short(n.label, 28)), tw(n.sub || '', '10.5px system-ui') + 14) + 36, 104, 260); n.h = 48; }
}
async function loadOps(end, start) {
  S.opsReq.end = end; S.opsReq.start = start || null;
  const q = { end, max: S.opsReq.max };
  if (start) q.start = start;
  S.ops = await sapi('ops', q);
  renderOps(true);
  renderPaths();
}
function renderOps(fit) {
  const d = S.ops;
  opsBar();
  if (!d) { opsCv.clear(t('pickEnd')); $('#legOps').replaceChildren(); return; }
  if (!d.nodes.length) { opsCv.clear((d.message || '') + ' ' + t('tryAnother')); $('#legOps').replaceChildren(); return; }
  let nodes = d.nodes, edges = d.edges;
  const showWeak = S.opsReq.structural ?? (d.shown_ops <= 40);
  if (!showWeak) edges = edges.filter(e => !e.weak);
  const soft = d.shown_ops > 25;                  // busy graph: non-critical edges in the background
  if (S.opsReq.critOnly) {
    const keep = new Set(nodes.filter(n => n.crit).map(n => n.id));
    nodes = nodes.filter(n => keep.has(n.id)); edges = edges.filter(e => keep.has(e.from) && keep.has(e.to) && e.crit);
  }
  nodes = nodes.map(n => Object.assign({}, n, { sink: n.kind === 'snk' })); nodes.forEach(opSize);
  const lay = layoutDag(nodes, edges, { gapX: 78, gapY: 16, sinksRight: true });
  opsCv.vp.replaceChildren();
  const P = d.period_ps || S.period, els = { nodes: new Map(), edges: new Map() }, ge = sv('g'), gn = sv('g');
  edges.forEach((e, i) => {
    const r = lay.routes[i]; if (!r) return;
    e.key = i;
    const dd = routeD(r), w = 1.1 + Math.min(2.6, Math.log2(Math.max(1, e.width)) * 0.42);
    const vis = sv('path', { d: dd, class: `edge${e.crit ? ' crit' : ''}${e.weak ? ' weak' : ''}${r.back ? ' back' : ''}${soft && !e.crit ? ' soft' : ''}`, 'marker-end': `url(#ops-mk-${e.crit ? 'neg' : 'n'})`, style: e.crit ? '' : `stroke-width:${w}px` });
    const hit = sv('path', { d: dd, class: 'edge hit' });
    bindTip(hit, () => `<b>${esc(e.label || '')}</b>\n<span class="m">${e.width} bit${e.tag ? ' · ' + esc(e.tag) : ''}${e.slack != null ? '\n' + t('slack') + ' ' + fsl(e.slack) + ' ps' : ''}${e.weak ? '\nstructural link' : ''}</span>`);
    ge.append(vis, hit); els.edges.set(i, { vis, hit, e });
  });
  nodes.forEach(n => {
    const p = lay.pos.get(n.id), h = heat(n.slack, P);
    const g = sv('g', { class: `node ${n.kind === 'op' ? 'c-' + n.cat : 'k-' + (n.kind === 'src' ? (n.cat === 'input' ? 'input' : 'reg') : (n.cat === 'output' ? 'output' : 'reg'))} s-${h}${n.crit ? ' crit' : ''}`, transform: `translate(${p.x},${p.y})` });
    if (n.kind === 'op') {
      g.append(sv('rect', { class: 'box', width: p.w, height: p.h, rx: 9 }), sv('rect', { class: 'stripe', width: 6, height: p.h, rx: 3 }),
        sv('text', { class: 'sym', x: 14, y: 23, text: n.label }),
        sv('text', { class: 't2', x: p.w - 8, y: 19, 'text-anchor': 'end', text: n.width > 1 ? `[${n.width}]` : '' }),
        sv('text', { class: 't1', x: 14, y: 37, style: 'font-size:10.5px;font-weight:500', text: short(n.sub, Math.floor(p.w / 5.6)) }),
        sv('text', { class: 't3', x: 14, y: 51, text: `Δ ${fmt0(n.delay)} · ${fsl(n.slack)} ps` }));
    } else {
      g.append(sv('path', { class: 'box', d: regNodeShape(n.kind === 'src' ? (n.cat === 'input' ? 'input' : 'reg') : (n.cat === 'output' ? 'output' : 'reg'), p.w, p.h) }));
      if (n.slack != null) g.append(sv('rect', { class: 'stripe', width: 5, height: p.h, rx: 2 }));
      g.append(sv('text', { class: 't1', x: p.w / 2, y: 20, 'text-anchor': 'middle', text: short(n.label, 28) }),
        sv('text', { class: 't2', x: p.w / 2, y: 36, 'text-anchor': 'middle', text: n.kind === 'src' ? `${n.sub} · @${fmt0(n.arrival)} ps` : `${n.sub}${n.arrival != null ? ' · @' + fmt0(n.arrival) : ''}` }));
    }
    g.addEventListener('click', () => selectOp(n.id));
    g.addEventListener('dblclick', () => { if (n.lines && n.lines.length) openSource(n.lines); else if (n.kind === 'src') openOps(S.opsReq.end, n.label); });
    g.addEventListener('mouseenter', () => hoverHL(els, adj, n.id, true)); g.addEventListener('mouseleave', () => hoverHL(els, adj, n.id, false));
    bindTip(g, () => opTip(n));
    els.nodes.set(n.id, g); gn.append(g);
  });
  const adj = buildAdj(edges);
  opsCv.vp.append(ge, gn);
  S.opsEls = els; S.opsLay = lay;
  opsCv.setData(lay.bbox, boxOf(lay, nodes.filter(n => n.crit).map(n => n.id)));
  markSel();
  const cats = [...new Set(d.nodes.filter(n => n.kind === 'op').map(n => n.cat))];
  $('#legOps').replaceChildren(...legendHeat(), ...cats.map(c => el('span', {}, el('i', { style: `background:var(--c-${c})` }), c)),
    el('span', {}, el('i', { style: 'background:transparent;border:2px solid var(--s-neg)' }), t('crit')));
}
function opTip(n) {
  if (n.kind !== 'op') return `<b>${esc(n.label)}</b>\n<span class="m">${esc(n.sub || '')}\n${n.slack != null ? t('slack') + ' ' + fsl(n.slack) + ' ps' : ''}</span>`;
  return `<b>${esc(n.type)}</b> ${esc(n.sub)}\n<span class="m">${t('delay')} ${fps(n.delay)} · ${t('arrival')} ${fps(n.arrival)}\n${t('slack')} ${fsl(n.slack)} ps\n${esc((n.lines || []).join(', '))}</span>`;
}
function opsBar() {
  const d = S.ops, r = S.opsReq;
  const kids = [el('span', { class: 'title', text: r.end ? r.end : t('tabOps') })];
  if (r.end) {
    kids.push(el('span', { class: 'sub', text: '←' }),
      el('span', { class: 'sel' }, r.start ? el('b', { text: r.start }) : el('span', { text: t('allSources') }),
        r.start ? el('button', { class: 'btn sm', text: '×', onclick: () => openOps(r.end, null) }) : null));
    kids.push(el('label', {}, t('maxOps'), el('select', { onchange: ev => { r.max = +ev.target.value; loadOps(r.end, r.start).catch(showErr); } },
      [60, 120, 220, 500, 1000].map(v => el('option', { value: v, text: v, selected: v === r.max })))));
    kids.push(el('label', {}, el('input', { type: 'checkbox', checked: r.critOnly, onchange: ev => { r.critOnly = ev.target.checked; renderOps(true); } }), t('critOnly')));
    kids.push(el('label', { title: 'dashed links: operators that the model merges into one tree' },
      el('input', { type: 'checkbox', checked: r.structural ?? (d ? d.shown_ops <= 40 : true), onchange: ev => { r.structural = ev.target.checked; renderOps(true); } }), t('structural')));
    kids.push(el('button', { class: 'btn sm', text: t('fit'), onclick: () => opsCv.fit(true) }), el('button', { class: 'btn sm', text: t('fitCrit'), onclick: () => opsCv.fit(false, true) }));
    if (d && d.truncated) kids.push(el('span', { class: 'chip warn', text: t('truncated', d.shown_ops, d.total_ops) }));
    if (d && d.slack != null) kids.push(el('span', { class: 'chip ' + (d.slack < 0 ? 'warn' : ''), text: `${t('slack')} ${fsl(d.slack)} ps` }));
    if (d && (d.hints || []).length) kids.push(el('button', { class: 'chip warn', text: '\u{1F4A1} ' + t('hintsChip', d.hints.length), onclick: () => showTab('sug') }));
  }
  kids.push(el('span', { class: 'sub', text: t('opsHelp') }));
  $('#barOps').replaceChildren(...kids);
}

// ================================================================== Paths tab
function pathCard(p, title, startG, endG) {
  const P = S.period;
  const rows = [el('tr', {}, el('td', { class: 'n', text: fmt0(p.start_arrival) }), el('td', { class: 'n', text: fmt0(p.start_arrival) }),
    el('td', { text: `${t('launch')}: ${p.startpoint_kind} ${p.startpoint_group}` }), el('td'), el('td', { text: p.startpoint }))];
  p.steps.forEach(s => {
    if (s.delay === 0 && /^\$(a|s)?dff/.test(s.cell_type)) return;
    const tr = el('tr', { class: s.src.length ? 'steprow' : '' }, el('td', { class: 'n', text: fmt0(s.delay) }), el('td', { class: 'n', text: fmt0(s.arrival) }),
      el('td', { text: s.desc }), el('td', { class: 'mono', text: s.src.join(', ') }), el('td', { text: s.to_sig }));
    if (s.src.length) tr.addEventListener('click', () => openSource(s.src));
    rows.push(tr);
  });
  if (!p.steps.length) rows.splice(1, 0, el('tr', {}, el('td'), el('td'), el('td', { class: 'sub', text: t('direct') }), el('td'), el('td')));
  rows.push(el('tr', {}, el('td', { class: 'n', text: fmt0(p.setup) }), el('td', { class: 'n', text: fmt0(p.arrival + p.setup) }), el('td', { text: t('setup') }), el('td'), el('td', { text: p.endpoint })));
  return el('div', { class: 'pcard' },
    el('header', {}, el('b', { text: title }), el('span', { class: 'mono', text: t('pathHdr', p.startpoint, p.endpoint) }),
      el('span', { class: 'tag ' + heatCls[heat(p.slack, P)], text: `${t('slack')} ${fsl(p.slack)} ps` }),
      el('span', { class: 'tag', text: `${t('arrivalAt')} ${fps(p.arrival)}` }), el('span', { class: 'tag', text: `${p.gate_levels} ${t('levels').toLowerCase()}` }),
      el('span', { class: 'spacer' }),
      el('button', { class: 'btn sm', text: t('openOps'), onclick: () => openOps(endG, startG) })),
    el('div', { class: 'tw' }, el('table', { class: 't' }, el('thead', {}, el('tr', {}, ['delay (ps)', 'arrival (ps)', t('opArc'), t('rtl'), t('signal')].map((h, i) => el('th', { class: i < 2 ? 'n' : '', text: h })))), el('tbody', {}, rows))));
}
function renderPaths() {
  const box = $('#v-paths'), kids = [];
  if (S.ops && S.ops.path) kids.push(el('h3', { class: 'sub', text: t('curPath') }), pathCard(S.ops.path, `${S.ops.end}`, S.ops.path.startpoint_group, S.ops.path.endpoint_group));
  kids.push(el('h3', { class: 'sub', text: t('topPaths') }));
  (S.sum.paths || []).forEach(p => kids.push(pathCard(p, `#${p.rank}`, p.startpoint_group, p.endpoint_group)));
  box.replaceChildren(...kids);
}

// ================================================================== Source tab
async function ensureSource() {
  if (S.srcData && S.srcData.session === S.session) return S.srcData;
  const d = await sapi('source'); d.session = S.session; d.cur = 0; S.srcData = d; return d;
}
async function renderSource() {
  const d = await ensureSource(), bar = $('#barSrc'), body = $('#srcBody');
  if (!d.files.length) { bar.replaceChildren(); body.replaceChildren(el('div', { class: 'empty', text: t('noSource') })); return; }
  if (S.hl) { const i = d.files.findIndex(f => f.name === S.hl.file); if (i >= 0) d.cur = i; }
  const f = d.files[d.cur], P = d.period_ps || S.period;
  bar.replaceChildren(el('span', { class: 'title', text: t('file') }),
    el('select', { onchange: ev => { d.cur = +ev.target.value; S.hl = null; renderSource(); } }, d.files.map((x, i) => el('option', { value: i, text: x.name, selected: i === d.cur }))),
    el('span', { class: 'sub', text: t('srcLegend') }), el('span', { class: 'legend' }, ...legendHeat()));
  const frag = document.createDocumentFragment();
  f.lines.forEach((line, i) => {
    const n = i + 1, s = f.slack[String(n)];
    let cls = '';
    if (s) { const fr = P ? s[0] / P : 1; cls = s[0] < 0 || fr < 0.05 ? 'h-neg' : fr < 0.2 ? 'h-low' : fr < 0.4 ? 'h-mid' : 'h-ok'; }
    const pick = S.hl && S.hl.file === f.name && n >= S.hl.a && n <= S.hl.b;
    frag.append(el('div', { class: `ln ${cls}${pick ? ' pick' : ''}`, id: 'L' + n }, el('span', { class: 'no', text: n }), el('span', { class: 'sl', text: s ? fsl(s[0]) : '' }), el('span', { class: 'tx', text: line })));
  });
  body.replaceChildren(el('div', { class: 'src' }, frag));
  if (S.hl) { const e = $('#L' + S.hl.a, body); if (e) e.scrollIntoView({ block: 'center' }); }
}
function openSource(lines) {
  const m = /^(.*):(\d+)(?:-(\d+))?$/.exec(lines[0] || '');
  if (!m) return;
  S.hl = { file: m[1], a: +m[2], b: +(m[3] || m[2]) };
  showTab('src');
}

// ================================================================== Suggestions tab
const srcLink = l => el('button', { class: 'linkbtn mono', text: l, onclick: () => openSource([l]) });
function hintCard(h) {
  const tags = [];
  if (h.share_pct != null) tags.push(el('span', { class: 'tag low', text: t('share', Math.round(h.share_pct)) }));
  if (h.path_rank) tags.push(el('span', { class: 'tag', text: `#${h.path_rank} ${h.startpoint} → ${h.endpoint}` }));
  tags.push(el('span', { class: 'tag ' + (h.changes_latency ? 'mid' : 'okc'), text: h.changes_latency ? t('latency') : t('noLatency') }));
  return el('div', { class: 'hcard' },
    el('header', {}, el('b', { text: t('hk_' + h.kind) === 'hk_' + h.kind ? h.title : t('hk_' + h.kind) }), ...tags),
    el('p', { text: h.why }),
    el('div', { class: 'tech' }, '→ ', el('b', { text: h.technique })),
    el('div', { class: 'btnrow' }, ...(h.lines || []).map(srcLink),
      h.endpoint ? el('button', { class: 'btn sm', text: t('opGraph'), onclick: () => openOps(h.endpoint, h.startpoint || null) }) : null),
    el('details', {}, el('summary', { text: t('pattern') }), el('pre', { class: 'sketch', text: h.sketch })));
}
function llmChangeCard(o) {
  const loc = String(o.location || '');
  const locs = loc.split(/[,;]\s*/).filter(x => /:\d+/.test(x));
  return el('div', { class: 'hcard llm' },
    el('header', {}, el('b', { text: o.technique || '' }),
      o.expected_improvement_pct ? el('span', { class: 'tag low', text: t('expected', Math.round(o.expected_improvement_pct)) }) : null,
      o.path_id ? el('span', { class: 'tag', text: '#' + o.path_id }) : null,
      el('span', { class: 'tag ' + (o.changes_latency ? 'mid' : 'okc'), text: o.changes_latency ? t('latency') : t('noLatency') })),
    el('p', { text: o.description || '' }),
    el('div', { class: 'btnrow' }, ...(locs.length ? locs.map(srcLink) : [el('span', { class: 'sub mono', text: loc })])),
    o.rtl_sketch ? el('details', { open: true }, el('summary', { text: t('sketch') }), el('pre', { class: 'sketch', text: o.rtl_sketch })) : null);
}
function llmResult(llm) {
  const rv = llm.review || {}, out = [];
  if (rv.summary) out.push(el('p', { text: rv.summary }));
  if ((rv.optimizations || []).length) {
    out.push(el('h3', { text: t('changes') }));
    rv.optimizations.forEach(o => out.push(llmChangeCard(o)));
  }
  const props = llm.exception_proposals || [];
  if (props.length) {
    out.push(el('h3', { text: t('verdicts') }), el('ul', { class: 'plist' }, props.map(p => el('li', {},
      el('b', { text: `#${p.path_id} ${p.verdict}${p.cycles ? ' x' + p.cycles : ''}` }), ` ${p.from} → ${p.to} — `,
      el('span', { class: p.status === 'proposed' ? 'low' : 'sub', text: p.status === 'proposed' ? 'proposed' : 'rejected: ' + p.rejected_because }),
      p.reason ? el('div', { class: 'sub', text: p.reason }) : null))));
    const a = llm.after_exceptions;
    if (a) out.push(el('p', { class: 'note', text: t('whatifLlm', fps(a.min_period_ps), fps(a.before_ps)) + (a.flag ? ' — ' + a.flag : '') }));
  }
  if ((rv.model_caveats || []).length) out.push(el('h3', { text: t('caveats') }), el('ul', { class: 'plist' },
    rv.model_caveats.map(c => el('li', { text: `#${c.path_id}: ${c.issue} (${c.direction} ~${Math.round(c.magnitude_pct || 0)}%)` }))));
  if ((rv.quality_issues || []).length) out.push(el('h3', { text: t('quality') }), el('ul', { class: 'plist' },
    rv.quality_issues.map(q => el('li', {}, el('b', { text: `[${q.severity}] ` }), el('span', { class: 'mono', text: q.location + ': ' }), q.issue))));
  out.push(el('div', { class: 'note', text: `${llm.model || ''}${llm.usage && llm.usage.input_tokens ? ` · ${llm.usage.input_tokens} + ${llm.usage.output_tokens} tokens` : ''}` }));
  return out;
}
async function llmJob(body, title) {
  try {
    const { job } = await api(`s/${S.session}/review`, { body });
    await waitJob(job, title);
    S.sug = null; toast(t('llmDone'));
    await renderSuggestions();
  } catch (e) { showErr(e); }
}
async function copyPrompt(box) {
  try {
    const { prompt } = await sapi('prompt');
    let ok = false;
    try { await navigator.clipboard.writeText(prompt); ok = true; } catch (e) { /* clipboard blocked */ }
    if (!ok) {                                  // older WebView / opaque origin: classic copy through a textarea
      const tmp = el('textarea', { style: 'position:fixed;left:-9999px', text: prompt });
      document.body.append(tmp); tmp.select();
      try { ok = document.execCommand('copy'); } catch (e) { /* ignore */ }
      tmp.remove();
    }
    if (ok) toast(t('copiedPrompt', prompt.length));
    box.replaceChildren(el('details', { open: !ok }, el('summary', { text: t('promptBox') }),
      el('textarea', { class: 'answer', rows: 10, readonly: true, text: prompt })));
  } catch (e) { showErr(e); }
}
function llmActions() {
  const info = (S.info && S.info.llm) || {};
  const ta = el('textarea', { class: 'answer', rows: 8, placeholder: t('answerPh'), hidden: true, spellcheck: 'false' });
  const apply = el('button', { class: 'btn primary sm', text: t('applyAnswer'), hidden: true, onclick: () => llmJob({ answer: ta.value }, t('analyzing')) });
  const promptBox = el('div');
  const bar = el('div', { class: 'llmbar' },
    el('button', { class: 'btn primary sm', text: t('askClaude'), disabled: !info.sdk, title: info.sdk ? '' : t('noSdk'),
      onclick: () => { if (confirm(t('consent'))) llmJob({ consent: true }, t('llmRunning')); } }),
    el('button', { class: 'btn sm', text: t('copyPrompt'), onclick: () => copyPrompt(promptBox) }),
    el('button', { class: 'btn sm', text: t('pasteAnswer'), onclick: () => { ta.hidden = !ta.hidden; apply.hidden = ta.hidden; if (!ta.hidden) ta.focus(); } }));
  const notes = [];
  if (!info.sdk) notes.push(el('div', { class: 'note', text: t('noSdk') }));
  else if (!info.key) notes.push(el('div', { class: 'note', text: t('noKey') }));
  return el('div', {}, bar, ...notes, promptBox, ta, el('div', { class: 'btnrow' }, apply));
}
async function renderSuggestions() {
  const box = $('#v-sug');
  if (!S.sum) return;
  if (!S.sug) S.sug = await sapi('suggest');
  const d = S.sug, kids = [el('p', { class: 'sub', text: t('sugIntro') })];
  const key = h => h.kind + '|' + (h.lines || []).slice(0, 3).join();
  const shown = new Set();
  if (S.ops && (S.ops.hints || []).length) {
    kids.push(el('h3', { text: `${t('sugCur')}: ${S.ops.end}${S.ops.start ? ' ← ' + S.ops.start : ''}` }));
    S.ops.hints.forEach(h => { shown.add(key(h)); kids.push(hintCard(h)); });
  }
  const rest = (d.hints || []).filter(h => !shown.has(key(h)));
  kids.push(el('h3', { text: t('sugRules') }));
  if (rest.length) rest.forEach(h => kids.push(hintCard(h)));
  else kids.push(el('p', { class: 'sub', text: (d.hints || []).length ? '—' : t('sugNone') }));
  kids.push(el('h3', { text: t('sugLlm') }), llmActions());
  if (d.llm && !d.llm.error) kids.push(...llmResult(d.llm)); else kids.push(el('p', { class: 'sub', text: t('noLlmYet') }));
  box.replaceChildren(el('div', { class: 'sugwrap' }, ...kids));
}
/* suggestions whose RTL lines overlap the given ones ("file.v:12" or "file.v:5-17") */
function relatedHints(lines) {
  const parse = s => { const m = /^(.*):(\d+)(?:-(\d+))?$/.exec(s || ''); return m ? [m[1], +m[2], +(m[3] || m[2])] : null; };
  const mine = (lines || []).map(parse).filter(Boolean);
  const all = [...((S.ops && S.ops.hints) || []), ...((S.sum && S.sum.suggestions) || [])];
  const seen = new Set(), out = [];
  for (const h of all) {
    const hit = (h.lines || []).map(parse).filter(Boolean).some(([f, a, b]) => mine.some(([g, c, d]) => f === g && a <= d && c <= b));
    const key = h.kind + (h.lines || []).join();
    if (hit && !seen.has(key)) { seen.add(key); out.push(h); }
  }
  return out;
}
function setBadge() {
  const n = (S.sum && S.sum.n_suggestions) || 0, b = $('#sugBadge');
  b.hidden = !n; b.textContent = n;
}

// ================================================================== detail panel
function kv(rows) { return el('dl', { class: 'kv' }, rows.filter(Boolean).flatMap(([k, v]) => [el('dt', { text: k }), el('dd', {}, v)])); }
function renderDetail() {
  const box = $('#detail'), sel = S.sel, P = S.period;
  if (!S.sum) { box.replaceChildren(); return; }
  const kids = [];
  if (sel && sel.type === 'op') {
    const n = S.ops.nodes.find(x => x.id === sel.id);
    if (n && n.kind === 'op') {
      kids.push(el('h2', { text: `${n.label}  ${n.sub}` }), el('div', {}, el('span', { class: 'tag ' + heatCls[heat(n.slack, P)], text: `${t('slack')} ${fsl(n.slack)} ps` }), n.crit ? el('span', { class: 'tag neg', text: t('crit') }) : null),
        kv([[t('type'), '$' + n.type], [t('width'), n.width], [t('delay'), fps(n.delay)], [t('arrival'), fps(n.arrival)], ['class', n.cls], [t('rtlLines'), n.lines.length ? el('span', {}, n.lines.map(l => [el('button', { class: 'linkbtn', text: l, onclick: () => openSource([l]) }), ' '])) : '–']]));
      if (n.merged && n.merged.length) kids.push(el('h3', { text: t('merged') }), el('div', { class: 'mono sub', style: 'font-size:12px', text: n.merged.join(', ') }));
      const rel = relatedHints(n.lines);
      if (rel.length) {
        kids.push(el('h3', { text: t('relatedHints') }), ...rel.map(h => el('div', { class: 'hcard', style: 'padding:8px 10px' },
          el('b', { text: t('hk_' + h.kind) === 'hk_' + h.kind ? h.title : t('hk_' + h.kind) }),
          el('div', { class: 'sub', style: 'font-size:12.5px', text: '→ ' + h.technique }),
          el('button', { class: 'linkbtn', style: 'font-size:12.5px', text: t('tabSug') + ' →', onclick: () => showTab('sug') }))));
      }
    } else if (n) {
      kids.push(el('h2', { text: n.label }), kv([[t('kind'), n.cat], [t('bits'), n.width], [t('arrival'), fps(n.arrival)], [t('slack'), n.slack != null ? fsl(n.slack) + ' ps' : '–']]));
      const b = el('div', { class: 'btnrow' });
      if (n.kind === 'src') b.append(el('button', { class: 'btn sm', text: t('tabOps') + ': ' + n.label, onclick: () => openOps(S.opsReq.end, n.label) }));
      kids.push(b);
    }
  } else if (sel && sel.type === 'edge') {
    const e = S.reg.edges.get(sel.id);
    if (e) {
      kids.push(el('h2', { text: `${e.from} → ${e.to}` }), el('div', {}, el('span', { class: 'tag ' + heatCls[e.cdc ? 'na' : heat(e.slack, P)], text: e.cdc ? 'CDC' : `${t('slack')} ${fsl(e.slack)} ps` }), e.note ? el('span', { class: 'tag', text: e.note }) : null),
        kv([[t('delay'), fps(e.delay)], [t('arrival'), fps(e.arrival)], [t('operators'), e.ops], [t('levels'), e.levels], [t('bits'), e.bits], [t('startpoint'), e.from_signal], [t('endpoint'), e.to_signal], [t('clock'), e.clock]]));
      kids.push(el('div', { class: 'btnrow' }, el('button', { class: 'btn primary sm', text: t('openOps'), onclick: () => openOps(e.to, e.from) }),
        e.cdc ? null : el('button', { class: 'btn sm', text: t('falsePath'), onclick: () => whatIf({ false_paths: [{ from: e.from, to: e.to }] }) })));
    }
  } else if (sel && sel.type === 'node') {
    const n = S.reg.nodes.get(sel.id) || {}, r = S.sum.endpoints.find(x => x.group === sel.id);
    kids.push(el('h2', { text: sel.id }), el('div', {}, el('span', { class: 'tag', text: kindLabel(n.kind || (r && r.kind)) }), r ? el('span', { class: 'tag ' + heatCls[heat(r.slack, P)], text: `${t('slack')} ${fsl(r.slack)} ps` }) : null));
    const rows = [[t('bits'), n.bits || (r && r.bits)], [t('clock'), n.domain || (r && r.clock)]];
    if (r) rows.push([t('worstBit'), r.worst_bit], [t('startpoint'), r.start_signal], [t('arrival'), fps(r.arrival)], [t('violating'), `${r.violating} / ${r.timed_bits}`]);
    kids.push(kv(rows));
    const b = el('div', { class: 'btnrow' });
    if (r) b.append(el('button', { class: 'btn primary sm', text: t('openOps'), onclick: () => openOps(sel.id, null) }), el('button', { class: 'btn sm', text: t('expandIn'), onclick: () => expandNode(sel.id, 'in').catch(showErr) }));
    if (n.role !== 'dst') b.append(el('button', { class: 'btn sm', text: t('expandOut'), onclick: () => expandNode(sel.id, 'out').catch(showErr) }));
    kids.push(b);
  }
  if (!kids.length || (sel && sel.type === 'design')) {
    const d = S.sum, e = d.estimate;
    kids.length = 0;
    kids.push(el('h2', { text: d.top }), el('div', { class: 'sub', text: [d.tech.name, d.tech.description].filter(Boolean).join(' · ') }),
      kv([[t('filesLbl'), d.files.join(', ')], [t('clock'), fps(S.period)], [t('model'), e.model],
        [t('runtime'), Object.entries(d.runtime).map(([m, r]) => `${m} ${(r.frontend_s + r.graph_s + r.sta_s).toFixed(1)} s`).join(' · ')],
        ['graph', `${fmt0(d.graph_size.nodes)} nodes, ${fmt0(d.graph_size.edges)} arcs`]]));
    const inv = Object.entries(d.stats || {}).filter(([k]) => k.startsWith('_') && !k.includes('instances')).map(([k, v]) => [k.replace(/^_/, '').replace(/_/g, ' '), v]);
    if (inv.length) kids.push(el('h3', { text: t('inventory') }), kv(inv));
    kids.push(el('h3', { text: `${t('warnings')} (${(d.warnings || []).length})` }));
    kids.push((d.warnings || []).length ? el('ul', { class: 'warnlist' }, d.warnings.slice(0, 14).map(w => el('li', { title: w, text: w.replace(/(?:[A-Za-z]:)?(?:[\\/][^\\/\s:]+)+[\\/]([^\\/\s:]+\.(?:s?vh?))/g, '$1') }))) : el('div', { class: 'sub', text: t('none') }));
  }
  if (sel && sel.type !== 'design') kids.unshift(el('button', { class: 'linkbtn', style: 'font-size:12px;margin-bottom:8px', text: '← ' + t('designInfo'), onclick: () => { S.sel = { type: 'design' }; markSel(); renderDetail(); } }));
  box.replaceChildren(...kids);
}

// ================================================================== selection
function markSel() {
  const sel = S.sel;
  if (S.regEls) {
    S.regEls.nodes.forEach((g, k) => g.classList.toggle('sel', !!sel && sel.type === 'node' && sel.id === k));
    S.regEls.edges.forEach((e, k) => e.vis.classList.toggle('sel', !!sel && sel.type === 'edge' && sel.id === k));
  }
  if (S.opsEls) S.opsEls.nodes.forEach((g, k) => g.classList.toggle('sel', !!sel && sel.type === 'op' && sel.id === k));
  $$('#epList li').forEach(li => li.classList.toggle('on', li.dataset.g === (sel && sel.type === 'node' ? sel.id : S.opsReq.end)));
}
function select(sel) { S.sel = sel; markSel(); renderDetail(); $('#detail').classList.add('show'); }
function selectRegNode(id) { select({ type: 'node', id }); }
function selectEdge(id) { select({ type: 'edge', id }); }
function selectOp(id) { select({ type: 'op', id }); }
function selectEnd(group) {
  select({ type: 'node', id: group });
  if (!S.reg.nodes.has(group)) expandNode(group, 'in').catch(showErr);
  else if (S.regEls && S.regEls.nodes.has(group)) { const p = S.regLay.pos.get(group); if (p && S.tab === 'reg') regCv.focusOn(p); }
  if (S.tab === 'ops' || S.tab === 'paths') openOps(group, null);
}
async function openOps(end, start) {
  showTab('ops');
  try { await loadOps(end, start); } catch (e) { showErr(e); return; }
  S.sel = { type: 'design' }; markSel(); renderDetail();
}

// ================================================================== tabs
function showTab(tab) {
  S.tab = tab;
  $$('#tabs .tab').forEach(b => b.classList.toggle('on', b.dataset.tab === tab));
  $$('#views .view').forEach(v => v.classList.toggle('on', v.id === 'v-' + tab));
  if (tab === 'reg' && regCv.pend) regCv.fit();
  if (tab === 'ops' && opsCv.pend) opsCv.fit();
  if (tab === 'src') renderSource().catch(showErr);
  if (tab === 'paths') renderPaths();
  if (tab === 'sug') renderSuggestions().catch(showErr);
}

// ================================================================== session loading / what-if
async function loadSession(sid, opt = {}) {
  S.session = sid;
  const d = await sapi('summary');
  S.sum = d;
  const clocks = Object.values(d.estimate.clocks || {});
  S.period = clocks.length === 1 ? clocks[0].period_ps : d.estimate.clock_period_ps;
  S.srcData = null; S.ops = null; S.sug = null; S.sel = { type: 'design' };
  S.opsReq = { end: null, start: null, max: S.opsReq.max || 220, critOnly: false, structural: S.opsReq.structural ?? null };
  setBadge();
  S.reg.nodes.clear(); S.reg.edges.clear();
  $('#welcome').hidden = true; $('#app').hidden = false;
  const chip = $('#designChip');
  chip.hidden = false; chip.textContent = `${d.top} · ${d.tech.name} · ${fps(S.period)}`;
  const wc = $('#whatifChip');
  if (d.session.parent && d.parent) {
    wc.hidden = false;
    wc.replaceChildren(t('whatIfChip', d.session.label), ' · ', t('whatIfBefore', fps(d.estimate.nominal_min_period_ps), fps(d.parent.min_period_ps)),
      el('button', { text: t('undo'), onclick: () => loadSession(d.parent.id).catch(showErr) }));
  } else wc.hidden = true;
  $('#menuExport').hidden = false;
  const saveAs = fmt => async () => {          // desktop: native save dialog
    $('#menuExport').classList.remove('open');
    try { const p = await (await bridge()).save_export(sid, fmt); if (p) toast(t('saved', p)); } catch (e) { showErr(e); }
  };
  $('#exportBody').replaceChildren(...(DESKTOP ? [
    el('button', { text: t('exportHtml'), onclick: saveAs('html') }), el('button', { text: t('exportJson'), onclick: saveAs('json') })] : [
    el('a', { href: `/api/s/${sid}/export?fmt=html&t=${encodeURIComponent(TOKEN)}`, text: t('exportHtml') }),
    el('a', { href: `/api/s/${sid}/export?fmt=json&t=${encodeURIComponent(TOKEN)}`, text: t('exportJson') })]));
  renderSide(); renderDetail(); regBar(); opsBar();
  const first = d.endpoints[0];
  showTab(opt.tab || 'reg');
  await loadReg(true);
  if (first) { S.opsReq.end = first.group; try { await loadOps(first.group, null); } catch (e) { /* view stays empty */ } }
  renderSide(); showTab(S.tab);
  store.set('lastSession', sid);
}
async function whatIf(body) {
  try {
    const { job } = await api(`s/${S.session}/whatif`, { body });
    const r = await waitJob(job, t('whatifRunning'));
    await loadSession(r.session, { tab: S.tab });
  } catch (e) { showErr(e); }
}

// ================================================================== jobs / busy overlay
function busy(show, title = '') {
  $('#busy').hidden = !show;
  $('#spin').hidden = false; $('#busyErr').hidden = true; $('#busyClose').hidden = true;
  $('#busyTitle').textContent = title; $('#busyStage').textContent = '';
}
function showErr(e) {
  const msg = (e && e.message) || String(e);
  $('#busy').hidden = false; $('#spin').hidden = true;
  $('#busyTitle').textContent = t('err'); $('#busyStage').textContent = '';
  $('#busyErr').hidden = false; $('#busyErr').textContent = msg; $('#busyClose').hidden = false;
}
async function waitJob(id, title) {
  busy(true, title || t('analyzing'));
  for (;;) {
    const j = await api('job/' + id);
    $('#busyStage').textContent = `${t('stage_' + j.stage) === 'stage_' + j.stage ? j.stage : t('stage_' + j.stage)} — ${t('elapsed', j.elapsed_s)}`;
    if (j.state === 'done') { busy(false); return j; }
    if (j.state === 'error') { $('#busy').hidden = true; throw new Error(j.error || 'failed'); }
    await new Promise(r => setTimeout(r, 350));
  }
}

// ================================================================== form
function renderChips() {
  const chips = [];
  F.files.forEach((p, i) => chips.push(el('span', { class: 'fchip', title: p }, el('b', { text: p.split(/[\\/]/).pop() }), el('button', { type: 'button', text: '×', onclick: () => { F.files.splice(i, 1); renderChips(); } }))));
  F.filelist.forEach((p, i) => chips.push(el('span', { class: 'fchip f', title: p }, el('b', { text: p.split(/[\\/]/).pop() }), el('button', { type: 'button', text: '×', onclick: () => { F.filelist.splice(i, 1); renderChips(); } }))));
  $('#fileChips').replaceChildren(...chips);
}
function addPath(p) {
  p = p.trim().replace(/^"|"$/g, '');
  if (!p) return;
  const isList = /\.(f|vlist|vf)$/i.test(p);
  const arr = isList ? F.filelist : F.files;
  if (!arr.includes(p)) arr.push(p);
  renderChips();
}
const lines = id => $(id).value.split('\n').map(x => x.trim()).filter(Boolean);
function formReq() {
  return { files: F.files, filelist: F.filelist, top: $('#top').value, tech: $('#tech').value, clock: $('#clock').value, fast: $('#fast').checked,
    defines: lines('#defines'), includes: lines('#includes'), exceptions: $('#exceptions').value, frontend: $('#frontend').value,
    ignore_unknown_modules: $('#ignoreUnknown').checked, ignore_io: $('#ignoreIo').checked };
}
function fillForm(r) {
  F.files = [...(r.files || [])]; F.filelist = [...(r.filelist ? (Array.isArray(r.filelist) ? r.filelist : [r.filelist]) : [])];
  $('#top').value = r.top || ''; if (r.tech) $('#tech').value = r.tech;
  $('#clock').value = Array.isArray(r.clock) ? r.clock.join(', ') : (r.clock || ''); $('#fast').checked = !!r.fast;
  $('#defines').value = (r.defines || []).join('\n'); $('#includes').value = (r.includes || []).join('\n');
  $('#exceptions').value = r.exceptions || ''; if (r.frontend) $('#frontend').value = r.frontend;
  $('#ignoreUnknown').checked = !!r.ignore_unknown_modules; $('#ignoreIo').checked = !!r.ignore_io;
  renderChips();
}
async function runForm(ev) {
  ev && ev.preventDefault();
  const req = formReq(), err = $('#formError');
  err.hidden = true;
  if (!req.files.length && !req.filelist.length) { err.textContent = t('noFiles'); err.hidden = false; return; }
  store.set('form', req);
  try {
    const { job } = await api('analyze', { body: req });
    const j = await waitJob(job);
    await loadSession(j.session);
  } catch (e) {
    $('#busy').hidden = true;
    err.textContent = e.message; err.hidden = false;
    $('#welcome').hidden = false; $('#app').hidden = true; $('#btnCancelNew').hidden = !S.sum;
  }
}

// ------------------------------------------------------------------ file browser dialog
const FS = { path: '', sel: new Set(), all: false };
async function fsLoad(path) {
  try {
    const q = new URLSearchParams({ all: FS.all ? '1' : '0' }); if (path) q.set('path', path);
    const d = await api('fs?' + q);
    FS.path = d.path; FS.parent = d.parent; FS.data = d;
    $('#fsPath').value = d.path === '@drives' ? '' : d.path;
    const items = d.entries.map(e => {
      const li = el('li', { class: FS.sel.has(e.path) ? 'on' : '' }, el('span', { class: 'ic', text: e.dir ? '📁' : '📄' }), el('span', { class: e.dir ? '' : 'mono', text: e.name }),
        e.dir ? null : el('span', { class: 'sz', text: e.size > 1024 ? Math.round(e.size / 1024) + ' KB' : e.size + ' B' }));
      li.addEventListener('click', () => {
        if (e.dir) { fsLoad(e.path); return; }
        if (FS.sel.has(e.path)) FS.sel.delete(e.path); else FS.sel.add(e.path);
        li.classList.toggle('on'); $('#fsCount').textContent = FS.sel.size ? `${FS.sel.size} ✓` : '';
      });
      li.addEventListener('dblclick', () => { if (!e.dir) { FS.sel.add(e.path); fsAdd(); } });
      return li;
    });
    $('#fsList').replaceChildren(...items);
  } catch (e) { toast(e.message); }
}
function fsAdd() { FS.sel.forEach(addPath); FS.sel.clear(); $('#fsCount').textContent = ''; $('#dlgFs').close(); }

// ================================================================== init
function applyTheme(th) {
  if (th) document.documentElement.dataset.theme = th; else delete document.documentElement.dataset.theme;
}
function wire() {
  $('#lang').addEventListener('change', ev => { lang = ev.target.value; store.set('lang', lang); applyLang(); if (S.sum) { renderSide(); renderDetail(); regBar(); opsBar(); renderReg(); renderOps(); renderPaths(); if (S.tab === 'sug') renderSuggestions(); zoomButtons($('#zoomReg'), () => regCv); zoomButtons($('#zoomOps'), () => opsCv); } });
  $('#btnTheme').addEventListener('click', () => {
    const cur = document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    const nx = cur === 'dark' ? 'light' : 'dark'; applyTheme(nx); store.set('theme', nx);
  });
  $('#btnQuit').addEventListener('click', async () => {
    if (!confirm(t('quitAsk'))) return;
    try { await api('quit', { body: {} }); } catch (e) { /* server is gone */ }
    document.body.replaceChildren(el('main', { class: 'welcome' }, el('div', { class: 'card form', text: t('stopped') })));
  });
  $('#btnNew').addEventListener('click', () => { $('#welcome').hidden = false; $('#app').hidden = true; $('#btnCancelNew').hidden = !S.sum; });
  $('#btnCancelNew').addEventListener('click', () => { $('#welcome').hidden = true; $('#app').hidden = false; });
  $('#form').addEventListener('submit', runForm);
  $('#btnBrowse').addEventListener('click', async () => {
    if (DESKTOP) {                              // native open dialog
      try { (await (await bridge()).pick_files()).forEach(addPath); } catch (e) { showErr(e); }
      return;
    }
    $('#dlgFs').showModal(); fsLoad(FS.path || (F.files[0] ? F.files[0].replace(/[^\\/]*$/, '') : ''));
  });
  $('#fsUp').addEventListener('click', () => { if (FS.parent) fsLoad(FS.parent); });
  $('#fsPath').addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); fsLoad($('#fsPath').value); } });
  $('#fsAll').addEventListener('change', ev => { FS.all = ev.target.checked; fsLoad(FS.path); });
  $('#fsCancel').addEventListener('click', () => $('#dlgFs').close());
  $('#fsOk').addEventListener('click', fsAdd);
  $('#pathInput').addEventListener('keydown', ev => { if (ev.key === 'Enter') { ev.preventDefault(); addPath(ev.target.value); ev.target.value = ''; } });
  $('#busyClose').addEventListener('click', () => { $('#busy').hidden = true; });
  document.addEventListener('click', ev => { $$('.menu.open').forEach(m => { if (!m.contains(ev.target)) m.classList.remove('open'); }); });
  $('#btnExamples').addEventListener('click', ev => { ev.stopPropagation(); $('#btnExamples').parentElement.classList.toggle('open'); });
  $('#btnExport').addEventListener('click', ev => { ev.stopPropagation(); $('#menuExport').classList.toggle('open'); });
  $$('#tabs .tab').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));
  $('#epFilter').addEventListener('input', ev => { S.epFilter = ev.target.value; renderEpList(); });
  $('#onlyViol').addEventListener('change', ev => { S.onlyViol = ev.target.checked; renderEpList(); });
  addEventListener('error', ev => {
    window.__rtlqErrors.push(String(ev.message));
    const d = $('#formError'); if (d) { d.textContent = 'JS error: ' + ev.message; d.hidden = false; }
  });
  if (DESKTOP) $('#btnQuit').hidden = true;     // the window has its own close button
  addEventListener('unhandledrejection', ev => showErr(ev.reason));
  // keyboard: F fit, C critical path, Esc clear the selection, 1-5 tabs
  document.addEventListener('keydown', ev => {
    if (ev.ctrlKey || ev.metaKey || ev.altKey || $('#app').hidden || !$('#busy').hidden) return;
    if (ev.target.closest('input, textarea, select, dialog')) return;
    const cv = S.tab === 'ops' ? opsCv : S.tab === 'reg' ? regCv : null, k = ev.key.toLowerCase();
    if (k === 'f' && cv) cv.fit(true);
    else if (k === 'c' && cv) cv.fit(false, true);
    else if (k === 'escape') { S.sel = { type: 'design' }; markSel(); renderDetail(); }
    else if ('12345'.includes(k) && k) showTab(['reg', 'ops', 'paths', 'src', 'sug'][+k - 1]);
    else return;
    ev.preventDefault();
  });
}

/* #tab=ops&end=<group>&start=<group>&sel=<op id>  opens a view directly (handy for bookmarks and tests) */
async function applyHash() {
  const H = new URLSearchParams(location.hash.slice(1));
  if (!S.sum || ![...H.keys()].length) return;
  if (H.get('end')) await openOps(H.get('end'), H.get('start') || null);
  if (H.get('sel')) selectOp(H.get('sel'));
  if (H.get('edge')) selectEdge(H.get('edge'));
  if (H.get('node')) selectRegNode(H.get('node'));
  if (H.get('tab')) showTab(H.get('tab'));
}

async function init() {
  applyTheme(store.get('theme', null));
  applyLang(); wire();
  regCv = new Canvas($('#svgReg'), 'reg', 0.4); opsCv = new Canvas($('#svgOps'), 'ops', 0.6);
  zoomButtons($('#zoomReg'), () => regCv); zoomButtons($('#zoomOps'), () => opsCv);
  regCv.clear(); opsCv.clear(t('pickEnd'));
  const info = S.info = await api('info');
  $('#tech').replaceChildren(...info.techs.map(x => el('option', { value: x.name, text: `${x.name}${x.calibrated ? ' ✓' : ''} – ${x.description}`.slice(0, 80) })));
  $('#exampleBody').replaceChildren(...info.examples.map(x => el('button', { type: 'button', text: x.name, onclick: () => {
    $('#btnExamples').parentElement.classList.remove('open');
    F.files = x.files ? [...x.files] : []; F.filelist = x.filelist ? [x.filelist] : []; $('#top').value = x.top || ''; renderChips();
  } })));
  if (!info.examples.length) $('#btnExamples').hidden = true;
  const saved = store.get('form', null);
  fillForm(Object.assign({}, saved || {}, info.initial && (info.initial.files || []).length ? info.initial : {}));
  if (info.initial && info.initial.tech) $('#tech').value = info.initial.tech;
  if (info.initial && info.initial.error) { $('#formError').textContent = info.initial.error; $('#formError').hidden = false; }
  try {
    if (info.sessions && info.sessions.length) { await loadSession(info.sessions[info.sessions.length - 1].id); await applyHash(); return; }
    if (info.auto_job) { const j = await waitJob(info.auto_job); await loadSession(j.session); await applyHash(); return; }
  } catch (e) { $('#busy').hidden = true; $('#formError').textContent = e.message; $('#formError').hidden = false; }
  $('#welcome').hidden = false;
}
init().catch(e => { document.body.append(el('pre', { class: 'error', text: 'rtlq gui: ' + e.message })); });
})();
