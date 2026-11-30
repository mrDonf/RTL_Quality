"""Black-and-white flow diagrams of docs/flow.md (SVG, no dependencies).

    python docs/make_diagrams.py docs/img

Text is monospace; every line is checked against its box width (0.602 em per character, the
widest common monospace font), so a label that would overflow stops the script."""
import html
import sys
from pathlib import Path

FONT = "'DejaVu Sans Mono', Menlo, Consolas, 'Liberation Mono', monospace"
FS, CW, LH, PAD = 13, 7.83, 17, 10       # font size, char width (0.602 em), line height, padding
INSET = 14                               # hexagon point depth


def hgt(n):
    return 2 * PAD + n * LH - 4


def esc(s):
    return html.escape(s, quote=False)


class Box:
    def __init__(self, x, y, w, h):
        self.x, self.y, self.w, self.h = x, y, w, h

    x2 = property(lambda s: s.x + s.w)
    y2 = property(lambda s: s.y + s.h)
    cx = property(lambda s: s.x + s.w / 2)
    cy = property(lambda s: s.y + s.h / 2)

    def top(self, dx=0):
        return (self.cx + dx, self.y)

    def bot(self, dx=0):
        return (self.cx + dx, self.y2)

    def left(self):
        return (self.x, self.cy)

    def right(self):
        return (self.x2, self.cy)


class Fig:
    def __init__(self, name, width, title):
        self.name, self.w, self.title = name, width, title
        self.out, self.ymax = [], 0

    def _ext(self, y):
        self.ymax = max(self.ymax, y)

    def box(self, x, y, w, lines, kind="proc", h=None, align="middle", bold_first=True):
        n = len(lines)
        h = h or hgt(n)
        inset = INSET if kind == "dec" else 0
        for ln in lines:
            need = len(ln) * CW + 2 * PAD + 2 * inset
            if need > w + 0.5:
                raise SystemExit(f"{self.name}: {ln!r} needs {need:.0f} px > {w}")
        if kind == "dec":
            pts = [(x + inset, y), (x + w - inset, y), (x + w, y + h / 2), (x + w - inset, y + h),
                   (x + inset, y + h), (x, y + h / 2)]
            self.out.append(f'<polygon points="{" ".join(f"{a:g},{b:g}" for a, b in pts)}" class="s"/>')
        else:
            rx = {"data": 10, "term": h / 2}.get(kind, 0)
            cls = {"key": "k", "adv": "d"}.get(kind, "s")
            self.out.append(f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" rx="{rx:g}" class="{cls}"/>')
        y0 = y + (h - (n * LH - 4)) / 2 + 10.5
        tx = x + w / 2 if align == "middle" else x + PAD + inset
        for i, ln in enumerate(lines):
            b = ' class="b"' if (i == 0 and bold_first) else ""
            self.out.append(f'<text x="{tx:g}" y="{y0 + i * LH:g}" text-anchor="{align}"{b}>{esc(ln)}</text>')
        self._ext(y + h)
        return Box(x, y, w, h)

    def arrow(self, *pts, dashed=False, head=True, label=None, at=None, anchor="start"):
        d = " ".join(f"{a:g},{b:g}" for a, b in pts)
        cls = "a ad" if dashed else "a"
        mk = ' marker-end="url(#h)"' if head else ""
        self.out.append(f'<polyline points="{d}" class="{cls}"{mk}/>')
        if label:
            self.label(at[0], at[1], label, anchor)

    def label(self, x, y, text, anchor="start", cls="lb", rotate=0):
        rot = f' transform="rotate({rotate} {x:g} {y:g})"' if rotate else ""
        self.out.append(f'<text x="{x:g}" y="{y:g}" text-anchor="{anchor}" class="{cls}"{rot}>{esc(text)}</text>')
        self._ext(y + 6)

    def vlabel(self, x, y, text):
        """Text written along a vertical line at x (bottom to top), centred on y."""
        self.label(x + 4, y, text, "middle", "lb it", rotate=-90)

    def group(self, x, y, w, h, text):
        self.out.append(f'<rect x="{x:g}" y="{y:g}" width="{w:g}" height="{h:g}" class="g"/>')
        self.label(x + w - 8, y + h - 8, text, "end", "lb it")
        self._ext(y + h)
        return Box(x, y, w, h)

    def legend(self, y, items):
        x = 20
        for kind, text in items:
            if kind == "arrow":
                self.arrow((x, y + 9), (x + 34, y + 9), dashed=False)
            elif kind == "darrow":
                self.arrow((x, y + 9), (x + 34, y + 9), dashed=True)
            else:
                rx = 6 if kind == "data" else 0
                cls = {"key": "k", "adv": "d"}.get(kind, "s")
                if kind == "dec":
                    pts = [(x + 7, y), (x + 27, y), (x + 34, y + 9), (x + 27, y + 18), (x + 7, y + 18), (x, y + 9)]
                    self.out.append(f'<polygon points="{" ".join(f"{a:g},{b:g}" for a, b in pts)}" class="s"/>')
                else:
                    self.out.append(f'<rect x="{x}" y="{y}" width="34" height="18" rx="{rx}" class="{cls}"/>')
            self.label(x + 42, y + 13, text, cls="sm")
            x += 42 + len(text) * 7.3 + 22
        self._ext(y + 18)

    def save(self, out_dir):
        h = int(self.ymax + 20)
        head = (f'<?xml version="1.0" encoding="UTF-8"?>\n'
                f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{h}" '
                f'viewBox="0 0 {self.w} {h}" xml:space="preserve" role="img">\n'
                f'<title>{esc(self.title)}</title>\n'
                '<defs><marker id="h" viewBox="0 0 10 10" refX="10" refY="5" markerUnits="userSpaceOnUse" '
                'markerWidth="9" markerHeight="9" orient="auto"><path d="M0,0.5 L10,5 L0,9.5 z" fill="#000"/>'
                '</marker></defs>\n'
                '<style>\n'
                f'text {{ font-family: {FONT}; font-size: {FS}px; fill: #000; white-space: pre; }}\n'
                '.b { font-weight: bold; }\n'
                '.s { fill: #fff; stroke: #000; stroke-width: 1.4; }\n'
                '.k { fill: #fff; stroke: #000; stroke-width: 3; }\n'
                '.d { fill: #fff; stroke: #000; stroke-width: 1.4; stroke-dasharray: 6 4; }\n'
                '.g { fill: none; stroke: #000; stroke-width: 1; stroke-dasharray: 2 3; }\n'
                '.a { fill: none; stroke: #000; stroke-width: 1.4; }\n'
                '.ad { stroke-dasharray: 6 4; }\n'
                '.sm { font-size: 12px; }\n'
                '.lb { font-size: 12px; paint-order: stroke; stroke: #fff; stroke-width: 5px; '
                'stroke-linejoin: round; }\n'
                '.it { font-style: italic; }\n'
                '</style>\n'
                f'<rect width="{self.w}" height="{h}" fill="#fff"/>\n')
        with open(Path(out_dir, f"{self.name}.svg"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(head + "\n".join(self.out) + "\n</svg>\n")


LEGEND = [("data", "input / output"), ("proc", "processing step"), ("dec", "decision / check"),
          ("key", "main result"), ("adv", "optional or advisory")]


# --------------------------------------------------------------------------------------- figures
def overview():
    f = Fig("overview", 840, "rtlq: flow overview")
    X, W, SX, SW = 20, 520, 590, 230
    a = f.box(X, 20, W, ["RTL sources", ".v / .sv files or a file list (-f)", "defines, include and library directories"],
              "data")
    b = f.box(X, a.y2 + 30, W, ["1  Front-end: Yosys, no cell library", "parse, elaborate, flatten, coarse optimisation",
                                "one run produces both netlists"])
    f.arrow(a.bot(), b.top())
    w2 = 250
    c1 = f.box(X, b.y2 + 34, w2, ["2a  WORD netlist", "word-level operators", "($add, $mul, $mux, $dff, ...)"])
    c2 = f.box(X + W - w2, b.y2 + 34, w2, ["2b  SOG netlist", "bit-level gates", "(AND, OR, XOR, MUX, NOT, FF)"])
    ym = b.y2 + 17
    f.arrow(b.bot(), (b.cx, ym), (c1.cx, ym), c1.top())
    f.arrow((b.cx, ym), (c2.cx, ym), c2.top())
    gy = c1.y2 + 20
    d = f.box(X + 24, gy + 28, W - 48, ["3  Timing graph", "one node per signal bit, arcs between bits",
                                        "operator delays from ASIC standard-cell delays"])
    f.arrow(c1.bot(), (c1.cx, d.y))
    f.arrow(c2.bot(), (c2.cx, d.y))
    e = f.box(X + 24, d.y2 + 30, W - 48, ["4  Static timing analysis", "arrival, required time and slack per endpoint",
                                          "top-K paths, CDC, loops, slack per RTL line"])
    f.arrow(d.bot(), e.top())
    fr = f.group(X + 10, gy, W - 20, e.y2 + 34 - gy, "runs once on WORD and once on SOG")
    g = f.box(X, fr.y2 + 30, W, ["5  Calibration + ensemble", "WORD and SOG combined, per clock",
                                 "minimum period, Fmax, slack, WNS / TNS"], "key")
    f.arrow(e.bot(), g.top())
    ow, oy = 170, g.y2 + 40
    o1 = f.box(X, oy, ow, ["Reports", "text, JSON, HTML", "(slack per line)"], "data")
    o2 = f.box(X + (W - ow) / 2, oy, ow, ["Quality gate", "--fail-on-violation", "(exit code)"], "data")
    o3 = f.box(X + W - ow, oy, ow, ["6  LLM layer", "review, optimize,", "context"], "adv")
    ym = g.y2 + 20
    f.arrow(g.bot(), o2.top())
    f.arrow((g.cx, ym), (o1.cx, ym), o1.top())
    f.arrow((g.cx, ym), (o3.cx, ym), o3.top())
    t = f.box(SX, d.cy - hgt(4) / 2, SW, ["Technology file", "cell delays in ps", "nangate45, sky130hd, unit",
                                          "or rtlq techgen (.lib)"], "data")
    f.arrow(t.left(), d.right())
    k = f.box(SX, e.cy - hgt(4) / 2, SW, ["Constraints", "clock periods, I/O delays", "false / multicycle paths",
                                          "disabled cells or lines"], "data")
    f.arrow(k.left(), e.right())
    cal = f.box(SX, g.cy - hgt(4) / 2, SW, ["Calibration", "6 class factors per model", "ensemble weight w",
                                            "expected error (LOO)"], "data")
    f.arrow(cal.left(), g.right())
    f.legend(o1.y2 + 34, [it for it in LEGEND if it[0] != "dec"])
    return f


def frontend():
    f = Fig("frontend", 820, "rtlq: front-end")
    X, W = 110, 600
    a = f.box(X, 20, W, ["Command line and file lists (-f / -F)",
                         "files, -I, +incdir+, -D, +define+, -v, -y +libext+, -top, $VAR"], "data")
    b = f.box(X, a.y2 + 30, W, ["Read the file lists (simulator syntax)",
                                "source files, defines, include dirs, library dirs, top"])
    f.arrow(a.bot(), b.top())
    c = f.box(410 - 170, b.y2 + 30, 340, ["SystemVerilog (.sv) source", "or --frontend slang?"], "dec")
    f.arrow(b.bot(), c.top())
    LX, RX, BW = 60, 460, 300
    e1 = f.box(LX, c.y2 + 40, BW, ["Unknown modules (optional)", "--ignore-unknown-modules generates",
                                   "(* blackbox *) stubs:", "1 list the unknown modules", "2 port names from the instances",
                                   "3 probe port directions, widths", "4 write the final stubs"], "adv", align="start")
    d1 = f.box(LX, e1.y2 + 30, BW, ["read_slang (yosys-slang)", "stubs + sources, IEEE 1800"])
    f.arrow(e1.bot(), d1.top())
    d2 = f.box(RX, c.y2 + 40, BW, ["read_verilog -sv", "one command per file"])
    e2 = f.box(RX, d2.y2 + 30, BW, ["Unknown modules (optional)", "--ignore-unknown-modules: hierarchy",
                                    "without -check keeps unknown", "instances as black boxes"], "adv", align="start")
    f.arrow(d2.bot(), e2.top())
    f.arrow(c.left(), (e1.cx, c.cy), e1.top(), label="yes", at=(e1.cx + 6, c.cy - 6))
    f.arrow(c.right(), (d2.cx, c.cy), d2.top(), label="no", at=(d2.cx - 6, c.cy - 6), anchor="end")
    g = f.box(X, max(d1.y2, e2.y2) + 30, W, ["Elaborate and optimise (shared, no cell library)",
                                             "hierarchy -top (or -auto-top) → proc → flatten → opt",
                                             "→ fsm → opt_expr -mux_bool -fine → wreduce → peepopt",
                                             "design -save, then one branch per netlist"])
    f.arrow(d1.bot(), (d1.cx, g.y))
    f.arrow(e2.bot(), (e2.cx, g.y))
    h1 = f.box(LX, g.y2 + 30, BW, ["WORD branch", "alumacc → opt → memory -nomap", "→ netlist_word.json"])
    h2 = f.box(RX, g.y2 + 30, BW, ["SOG branch", "booth → alumacc → opt → memory", "-nomap → techmap → opt -fast",
                                   "→ netlist_sog.json"])
    f.arrow((h1.cx, g.y2), h1.top())
    f.arrow((h2.cx, g.y2), h2.top())
    i = f.box(X, max(h1.y2, h2.y2) + 30, W, ["Two JSON netlists + front-end warnings",
                                             "(latches, generated stubs, ...) → timing graph"], "data")
    f.arrow(h1.bot(), (h1.cx, i.y))
    f.arrow(h2.bot(), (h2.cx, i.y))
    return f


def sta():
    f = Fig("sta", 830, "rtlq: static timing analysis")
    X, W, SX, SW = 20, 540, 600, 210
    a = f.box(X, 20, W, ["Timing graph of one representation",
                         "startpoints: flip-flop Q, input ports, black-box outputs",
                         "endpoints:   flip-flop D, output ports, black-box inputs",
                         "clock of a flip-flop = its root clock (through gating,",
                         "inversion, buffers; a divided clock → its source clock)"], "data", align="start")
    b = f.box(X, a.y2 + 30, W, ["1  Order the graph", "topological order (Kahn); combinational loops are found",
                                "(Tarjan SCC), cut and reported"], align="start")
    c = f.box(X, b.y2 + 30, W, ["2  Disable timing", "remove the arcs of cells matched by --disable",
                                "(instance name pattern or file:line)"], align="start")
    d = f.box(X, c.y2 + 30, W, ["3  Classify every (startpoint, endpoint) pair",
                                "all exception rules together, order does not matter:",
                                "  false path    → pair removed",
                                "  multicycle N  → N periods (most specific rule wins)",
                                "  no rule       → one period"], align="start")
    e = f.box(X, d.y2 + 30, W, ["4  Propagate arrival times", "one forward pass per class and launching clock;",
                                "worst path traced back from every endpoint"], align="start")
    q = f.box(X + 70, e.y2 + 30, W - 140, ["launch and capture clock", "in the same domain?"], "dec")
    g = f.box(X, q.y2 + 50, W, ["5  Check at the capture edge",
                                "required = T·(frac + N − 1) − setup − uncertainty",
                                "slack = required − arrival"], align="start")
    h = f.box(X, g.y2 + 30, W, ["6  Required times and line slack",
                                "backward pass per class: required time of every node,",
                                "slack of every arc, worst slack of every RTL line"], align="start")
    r = f.box(X, h.y2 + 30, W, ["Result (one per representation)",
                                "endpoints sorted by slack; top-K paths, one per signal",
                                "minimum period per clock: max (arrival + setup + unc) / window",
                                "CDC paths, untimed endpoints, loops, line slack"], "key", align="start")
    for u, v in ((a, b), (b, c), (c, d), (d, e), (e, q), (g, h), (h, r)):
        f.arrow(u.bot(), v.top())
    f.arrow(q.bot(), g.top(), label="yes", at=(q.cx + 8, q.y2 + 30))
    exc = f.box(SX, c.y + 5, SW, ["Exceptions", "--false-path F:T", "--multicycle F:T:N", "--disable P",
                                  "--exceptions f.yaml"], "data")
    f.arrow((SX, c.cy), c.right())
    f.arrow(exc.bot(), (exc.cx, d.cy), d.right())
    cdc = f.box(SX, q.cy - hgt(5) / 2, SW, ["CDC path", "listed, not timed;", "an endpoint reached",
                                            "only this way is", "reported as untimed"], "data")
    f.arrow(q.right(), cdc.left(), label="no", at=((q.x2 + SX) / 2, q.cy - 6), anchor="middle")
    clk = f.box(SX, g.cy - hgt(4) / 2, SW, ["Clock periods", "--clock PS", "--clock NAME=PS", "clock uncertainty"],
                "data")
    f.arrow(clk.left(), g.right())
    return f


def estimate():
    f = Fig("estimate", 820, "rtlq: from two models to one estimate")
    X, W = 110, 600
    a = f.box(X, 20, W, ["Calibration (technology file or --calib)",
                         "per model: 6 class factors (logic xor arith mult mux seq)",
                         "ensemble weight w, leave-one-out error"], "data")
    b1 = f.box(40, a.y2 + 50, 340, ["WORD model", "graph + STA with scaled delays", "→ minimum period per clock T_word"])
    b2 = f.box(440, a.y2 + 50, 340, ["SOG model", "graph + STA with scaled delays", "→ minimum period per clock T_sog"])
    f.arrow((b1.cx, a.y2), b1.top())
    f.arrow((b2.cx, a.y2), b2.top())
    f.label(410, a.y2 + 29, "factors scale the cell delays", "middle")
    c = f.box(X, b1.y2 + 40, W, ["Ensemble, per clock", "T = exp( w·ln T_word + (1 − w)·ln T_sog )",
                                 "agreement: T_sog / T_word → good / fair / poor"])
    f.arrow(b1.bot(), (b1.cx, c.y))
    f.arrow(b2.bot(), (b2.cx, c.y))
    d = f.box(X, c.y2 + 30, W, ["One slack model for every number",
                                "need   = (arrival + setup + uncertainty) / window",
                                "ratio  = T / T_word for the clock of the endpoint",
                                "slack  = window · (period − need · ratio)"], align="start")
    f.arrow(c.bot(), d.top())
    e = f.box(X, d.y2 + 30, W, ["Estimate", "minimum period, Fmax, expected error ± LOO",
                                "per clock: period, minimum period, Fmax, worst slack",
                                "WNS, TNS, violating endpoints, untimed endpoints"], "key")
    f.arrow(d.bot(), e.top())
    ow, oy = 180, e.y2 + 40
    outs = [["Text report", "paths operator by", "operator, file:line"],
            ["JSON (--json)", "for scripts and", "pipelines"],
            ["HTML (--html)", "RTL coloured by", "line slack"],
            ["Exit code", "--fail-on-violation", "worst slack < 0 → 1"]]
    ym = e.y2 + 20
    for k, txt in enumerate(outs):
        o = f.box(20 + k * (ow + 20), oy, ow, txt, "data")
        f.arrow((e.cx, e.y2), (e.cx, ym), (o.cx, ym), o.top())
    return f


def review():
    f = Fig("review", 830, "rtlq analyze --llm: review")
    X, W, SX, SW = 40, 520, 600, 210
    a = f.box(X, 20, W, ["Analysis report", "netlists, top-K paths, your exceptions, calibration"], "data")
    b = f.box(X, a.y2 + 30, W, ["1  Build the context", "summary, top-K paths as operator tables (file:line),",
                                "line-numbered RTL: comments removed, marked untrusted"])
    c = f.box(X, b.y2 + 30, W, ["2  Claude, structured output (JSON schema)",
                                "per path: real / false_path / multicycle + confidence",
                                "model caveats, optimisations, RTL quality issues"])
    d = f.box(X + 10, c.y2 + 30, W - 20, ["3  Check each false / multicycle verdict",
                                          "confidence ≥ 0.8, no wildcard, signals = the path's",
                                          "own start and end, multicycle cycles in 2..16"], "dec")
    rj = f.box(SX, d.cy - hgt(3) / 2, SW, ["Rejected", "reason recorded", "in the report"], "data")
    f.arrow(d.right(), rj.left(), label="fails", at=((d.x2 + SX) / 2, d.cy - 6), anchor="middle")
    e = f.box(X, d.y2 + 40, W, ["4  What-if STA (no new Yosys run)", "same netlists and calibration,",
                                "your exceptions + the proposed ones"])
    f.arrow(d.bot(), e.top(), label="passes", at=(d.cx + 8, d.y2 + 24))
    q = f.box(X + 10, e.y2 + 30, W - 20, ["minimum period cut by more than 25 %",
                                          "(--llm-max-impact) or no timed path left?"], "dec")
    fl = f.box(SX, q.cy - hgt(3) / 2, SW, ["Flagged", "implausible for an", "unreviewed claim"], "data")
    f.arrow(q.right(), fl.left(), label="yes", at=((q.x2 + SX) / 2, q.cy - 6), anchor="middle")
    g = f.box(X, q.y2 + 40, W, ["5  Advisory result", "proposals + what-if minimum period (+ caveat",
                                "adjustment, capped at ±30 %); never changes the",
                                "estimate, --fail-on-violation or a ranking"], "adv")
    f.arrow(q.bot(), g.top(), label="no", at=(q.cx + 8, q.y2 + 24))
    f.arrow(fl.bot(), (fl.cx, g.cy), g.right())
    h = f.box(X, g.y2 + 30, W, ["Human review", "--llm-exceptions-out proposed.yaml; a designer",
                                "checks each entry against the RTL"], "data")
    i = f.box(X, h.y2 + 30, W, ["Accepted entries → --exceptions", "they enter the estimate of the next analysis"])
    for u, v in ((a, b), (b, c), (c, d), (e, q), (g, h), (h, i)):
        f.arrow(u.bot(), v.top())
    f.arrow(i.left(), (20, i.cy), (20, a.cy), a.left(), dashed=True)
    f.vlabel(20, (a.cy + i.cy) / 2, "next run")
    return f


def optimize():
    f = Fig("optimize", 820, "rtlq optimize: rewrite loop")
    X, W, SX, SW = 40, 520, 620, 180
    a = f.box(X, 20, W, ["Original RTL", "baseline estimate; best version = original"], "data")
    b = f.box(X, a.y2 + 30, W, ["1  Claude rewrites the best version",
                                "context of the best version + latency policy",
                                "+ the reasons of rejected attempts (feedback)"])
    f.arrow(a.bot(), b.top())
    c = f.box(X, b.y2 + 30, W, ["Candidate in out/iterN/", "files, latency_change_cycles, explanation"], "data")
    f.arrow(b.bot(), c.top())
    checks = ["source files returned?", "latency policy respected? (--allow-latency-change)",
              "elaborates and still has timed paths?", "same ports: names, directions, widths?",
              "estimate better by ≥ --min-gain (5 %)?", "equivalent at the --verify level?"]
    ks, y = [], c.y2 + 30
    for k, txt in enumerate(checks):
        kb = f.box(X + 20, y, W - 40, [f"{k + 2}  {txt}"], "dec", bold_first=False)
        ks.append(kb)
        y = kb.y2 + 24
    f.arrow(c.bot(), ks[0].top())
    for u, v in zip(ks, ks[1:]):
        f.arrow(u.bot(), v.top())
    rj = f.box(SX, ks[0].y, SW, ["Rejected", "", "the reason is kept", "in the summary and", "given to Claude in",
                                  "the next round"], h=ks[-1].y2 - ks[0].y)
    for kb in ks:
        f.arrow(kb.right(), (SX, kb.cy))
        f.label((kb.x2 + SX) / 2, kb.cy - 5, "no", "middle")
    f.arrow(rj.top(), (rj.cx, b.cy), b.right(), label="feedback", at=(rj.cx + 6, (b.cy + rj.y) / 2))
    acc = f.box(X, ks[-1].y2 + 34, W, ["Accepted: new best version", "its estimate and equivalence result are kept"],
                "key")
    f.arrow(ks[-1].bot(), acc.top(), label="yes", at=(acc.cx + 8, ks[-1].y2 + 22))
    f.arrow(acc.left(), (20, acc.cy), (20, b.cy), b.left(), dashed=True)
    f.vlabel(20, (b.cy + acc.cy) / 2, "next round")
    s = f.box(X, acc.y2 + 40, W, ["After the last round: optimize_summary.json",
                                  "best version, gain, equivalence result; a note when",
                                  "the gain is inside the estimator's error band"], "data")
    f.arrow(acc.bot(), s.top(), label="after --iterations rounds", at=(acc.cx + 8, acc.y2 + 24))
    return f


def equivalence():
    f = Fig("equivalence", 820, "rtlq optimize: equivalence check")
    X, W, SX, SW = 40, 470, 590, 200
    a = f.box(X, 20, W, ["Original (gold) + rewrite (gate)", "declared latency L, time budget --equiv-timeout",
                         "several clocks → A–C skipped (inconclusive)"], "data")
    s1 = f.box(X, a.y2 + 30, W, ["A  Structural induction      (only if L = 0)",
                                 "equiv_make pairs equally named signals,",
                                 "equiv_induct + SAT base case from reset"], align="start")
    s2 = f.box(X, s1.y2 + 40, W, ["B  Bounded model check of the outputs",
                                  "miter from reset, N cycles (--equiv-depth 12);",
                                  "L > 0: original outputs delayed by L cycles"], align="start")
    s3 = f.box(X, s2.y2 + 40, W, ["C  Temporal induction        (only if L = 0)",
                                  "sat -tempinduct on the output miter"], align="start")
    s4 = f.box(X, s3.y2 + 40, W, ["D  Random simulation (Icarus Verilog)",
                                  "4 seeds × 2000 cycles, corner values, reset;",
                                  "after a bounded proof, or when A–C are inconclusive"], align="start")
    f.arrow(a.bot(), s1.top())
    f.arrow(s1.bot(), s2.top(), label="not proven", at=(s1.cx + 8, s1.y2 + 24))
    f.arrow(s2.bot(), s3.top(), label="no difference in N cycles", at=(s2.cx + 8, s2.y2 + 24))
    f.arrow(s3.bot(), s4.top(), label="not proven → bounded", at=(s3.cx + 8, s3.y2 + 24))
    for s, txt, lab in ((s1, ["PROVEN"], "proven"), (s2, ["MISMATCH", "+ counterexample"], "differs"),
                        (s3, ["PROVEN"], "proven"), (s4, ["MISMATCH"], "differs")):
        t = f.box(SX, s.cy - hgt(len(txt)) / 2, SW, txt, "term")
        f.arrow(s.right(), t.left(), label=lab, at=((s.x2 + SX) / 2, s.cy - 6), anchor="middle")
    e = f.box(X, s4.y2 + 30, W, ["Result",
                                 "proven      formal proof, every input sequence",
                                 "bounded     no difference within N cycles",
                                 "simulation  formal inconclusive, simulation passed",
                                 "mismatch    with the counterexample",
                                 "unverified  nothing could be checked"], "key", align="start")
    f.arrow(s4.bot(), e.top())
    g = f.box(X, e.y2 + 30, W, ["Accepted by optimize --verify",
                                "formal (default)  proven, bounded",
                                "sim               + simulation",
                                "none              anything (no check)"], "data", align="start")
    f.arrow(e.bot(), g.top())
    return f


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "img")
    out.mkdir(parents=True, exist_ok=True)
    for fn in (overview, frontend, sta, estimate, review, optimize, equivalence):
        fn().save(out)
        print("wrote", fn.__name__)
