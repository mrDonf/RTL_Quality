"""Black-and-white diagrams of the rtlphys documentation (SVG, no dependencies).

    python rtlphys/docs/make_diagrams.py rtlphys/docs/img

Uses the drawing helpers of the rtlq diagrams (docs/make_diagrams.py), so both documents share one
visual style; a label that would overflow its box stops the script."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "docs"))
from make_diagrams import Fig  # noqa: E402

LEGEND = [("data", "input / output"), ("proc", "processing step"), ("key", "main result"),
          ("adv", "optional or advisory")]


def flow():
    f = Fig("flow", 900, "rtlphys: flow overview")
    X, W = 20, 600            # main column
    SX, SW = 650, 230         # side column
    a = f.box(X, 20, W, ["RTL sources", ".v / .sv files or a file list (-f), top, clock period / SDC"], "data")
    b = f.box(X, a.y2 + 30, W, ["1  Front-end: Yosys + slang (read_slang, IEEE 1800)",
                                "elaborate per module, keep RTL register names, flatten",
                                "no technology mapping, no timing-driven synthesis"])
    f.arrow(a.bot(), b.top())
    w2 = 290
    c1 = f.box(X, b.y2 + 34, w2, ["2a  SOG view", "simple gates, 1:1 onto the", "smallest library cells"])
    c2 = f.box(X + W - w2, b.y2 + 34, w2, ["2b  ABC view (optional)", "cut-based mapping onto the", "same gates, no sizing"])
    ym = b.y2 + 17
    f.arrow(b.bot(), (b.cx, ym), (c1.cx, ym), c1.top())
    f.arrow((b.cx, ym), (c2.cx, ym), c2.top(), dashed=True)
    d = f.box(X, c1.y2 + 30, W, ["Pseudo netlist (bound to ASAP7 / NanGate45 cells)",
                                 "gate -> RTL file:line, flip-flop -> RTL register"], "data")
    f.arrow(c1.bot(), (c1.cx, d.y))
    f.arrow(c2.bot(), (c2.cx, d.y), dashed=True)
    e = f.box(X, d.y2 + 30, W, ["3  Floorplan (OpenROAD)", "die from cell area and target utilization, rows, tracks"])
    f.arrow(d.bot(), e.top())
    g = f.box(X, e.y2 + 30, W, ["4  Placement (DREAMPlace)", "global placement -> IO pin placement -> global,",
                                "legalization, detailed placement   (DEF)"])
    f.arrow(e.bot(), g.top())
    w3 = 290
    h1 = f.box(X, g.y2 + 34, w3, ["5a  Congestion", "RUDY H/V demand per bin vs", "track capacity -> heatmap"])
    h2 = f.box(X + W - w3, g.y2 + 34, w3, ["5b  Electrical repair", "repair_design (slew, fanout)",
                                           "optional repair_timing"])
    ym = g.y2 + 17
    f.arrow(g.bot(), (g.cx, ym), (h1.cx, ym), h1.top())
    f.arrow((g.cx, ym), (h2.cx, ym), h2.top())
    i = f.box(X + W - w3, h2.y2 + 30, w3, ["6  RC extraction", "estimate_parasitics -placement",
                                           "-> SPEF, SDF, netlist, SDC"])
    f.arrow(h2.bot(), i.top())
    j = f.box(X + W - w3, i.y2 + 30, w3, ["7  Static timing (OpenSTA)", "slack per endpoint,",
                                          "cell vs wire delay per path"])
    f.arrow(i.bot(), j.top())
    k = f.box(X, j.y2 + 30, W, ["8  Prediction", "calibrated min period per view, ensemble of views",
                                "critical paths and congested bins mapped back to RTL lines"], "key")
    f.arrow(j.bot(), (j.cx, k.y))
    f.arrow(h1.bot(), (h1.cx, k.y))
    l1 = f.box(X, k.y2 + 34, w3, ["Reports and desktop app", "heatmap, paths, cross-probe", "to the RTL line"], "data")
    l2 = f.box(X + W - w3, k.y2 + 34, w3, ["9  LLM review (Claude)", "reads the results, proposes",
                                           "RTL restructuring"], "adv")
    ym = k.y2 + 17
    f.arrow(k.bot(), (k.cx, ym), (l1.cx, ym), l1.top())
    f.arrow((k.cx, ym), (l2.cx, ym), l2.top(), dashed=True)
    # side column: what each step costs and what it replaces
    s1 = f.box(SX, b.y, SW, ["rtlq (kept)", "same RTL, timing from", "combinational depth of", "the graph, seconds"], "adv")
    f.arrow((a.x2, a.cy), (SX + SW / 2, a.cy), (SX + SW / 2, s1.y), dashed=True)
    s2 = f.box(SX, g.y, SW, ["Not run", "timing-driven synthesis,", "CTS, detailed routing"], "adv")
    f.legend(l1.y2 + 30, LEGEND)
    return f


def bench():
    f = Fig("bench_dma", 900, "rtlphys: DMA benchmark setup")
    a = f.box(250, 20, 400, ["dma_top RTL (SystemVerilog)", "RTL/filelists/dma_top.f, clock clk"], "data")
    W3 = 270
    xs = [20, 315, 610]
    t1 = f.box(xs[0], a.y2 + 40, W3, ["rtlq", "graph depth, no placement", "NanGate45 / ASAP7 delays",
                                      "--ignore-io, 8 CPUs"])
    t2 = f.box(xs[1], a.y2 + 40, W3, ["rtlphys", "pseudo netlist + DREAMPlace", "+ OpenSTA, NanGate45 / ASAP7",
                                      "SOG, ABC + repair, 8 CPUs"])
    t3 = f.box(xs[2], a.y2 + 40, W3, ["Vivado 2025.2 (reference)", "synth, opt, place, phys_opt,", "route on xc7vx485t-2",
                                      "out of context, 8 threads"], "key")
    ym = a.y2 + 20
    f.arrow(a.bot(), (a.cx, ym), (t1.cx, ym), t1.top())
    f.arrow((a.cx, ym), t2.top())
    f.arrow((a.cx, ym), (t3.cx, ym), t3.top())
    o = f.box(xs[0], t1.y2 + 30, W3, ["Slack per register", "(graph arrival)"], "data")
    p = f.box(xs[1], t2.y2 + 30, W3, ["Slack per register", "(OpenSTA, placed RC)"], "data")
    q = f.box(xs[2], t3.y2 + 30, W3, ["Slack per register", "(post-route timing)"], "data")
    for s, t in ((t1, o), (t2, p), (t3, q)):
        f.arrow(s.bot(), t.top())
    r = f.box(20, o.y2 + 40, 860, ["Scoring per register group (bus), names matched to the RTL registers",
                                   "Spearman rank correlation, top-10 / top-20 overlap, rank of the reference's worst group,",
                                   "precision / recall of the near-critical set (10 % of the reference period), wall time"],
              "key")
    for s in (o, p, q):
        f.arrow(s.bot(), (s.cx, r.y))
    ra = f.box(20, r.y2 + 30, 860, ["Secondary ASIC references (same scoring)",
                                    "NanGate45: Yosys + ABC synthesis with NLDM STA;  ASAP7: OpenROAD flow after CTS and",
                                    "global routing (800 ps)"], "adv")
    f.arrow(r.bot(), ra.top(), dashed=True)
    f.legend(ra.y2 + 30, LEGEND)
    return f


def modes():
    f = Fig("modes", 900, "rtlphys: choosing a run mode")
    a = f.box(300, 20, 300, ["What is the run for?"], "data")
    d1 = f.box(250, a.y2 + 30, 400, ["Need an absolute Fmax", "(sign-off budget, spec)?"], "dec")
    f.arrow(a.bot(), d1.top())
    m3 = f.box(640, d1.y2 + 40, 240, ["--mode fmax", "SOG + ABC/repair_timing", "ensemble, calibrated", "slowest"], "key")
    f.arrow(d1.right(), (m3.cx, d1.cy), m3.top(), label="yes", at=(m3.cx - 6, d1.cy - 6), anchor="end")
    d2 = f.box(270, d1.y2 + 40, 360, ["Need the critical-path", "ranking (timing)?"], "dec")
    f.arrow(d1.bot(), d2.top(), label="no", at=(d1.cx + 6, d1.y2 + 24))
    m2 = f.box(20, d2.y2 + 40, 260, ["--mode rank (default)", "SOG + repair_design", "paths, congestion, period"], "key")
    f.arrow(d2.left(), (m2.cx, d2.cy), m2.top(), label="yes", at=(m2.cx + 6, d2.cy - 6))
    m1 = f.box(320, d2.y2 + 40, 260, ["--mode congestion", "SOG, no repair", "heat map only, fastest"], "key")
    f.arrow(d2.bot(), m1.top(), label="no", at=(d2.cx + 6, d2.y2 + 24))
    o = f.box(20, max(m1.y2, m2.y2, m3.y2) + 34, 860,
              ["Every mode: congestion heat map, RTL cross-probing, STA bundle, desktop app, LLM review"],
              "data")
    for m in (m1, m2, m3):
        f.arrow(m.bot(), (m.cx, o.y))
    f.legend(o.y2 + 30, [("data", "input / output"), ("dec", "decision"), ("key", "run mode")])
    return f


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parent / "img")
    out.mkdir(parents=True, exist_ok=True)
    for fn in (flow, bench, modes):
        fig = fn()
        fig.save(out)
        print("wrote", out / f"{fig.name}.svg")
