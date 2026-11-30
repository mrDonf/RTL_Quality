"""Equivalence checking of an RTL rewrite against the original design (used by `rtlq optimize`).

Fail-closed: a candidate counts as equivalent only when a check actually ran and found no
difference.  Two engines are used:

* **formal** (always available, Yosys ships with rtlq): both designs are flattened, combined into a
  miter and checked with SAT-based temporal induction (`sat -tempinduct`) from a common reset /
  all-zero state.  Results: ``proven`` (induction closed: equivalent for every input sequence),
  ``bounded`` (no difference for any input sequence of `depth` cycles), ``mismatch`` (with a
  counterexample), or inconclusive (time-out, unsupported construct).
* **simulation** (needs Icarus Verilog): random + corner-value stimulus on several seeds; used to add
  coverage beyond a bounded proof and as an explicitly requested fallback when the formal check is
  inconclusive (arithmetic rewrites such as a different multiplier architecture are hard for SAT).
"""

from __future__ import annotations

import copy
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .yosys import FrontendOptions, YosysError, _q, _wasi_visible, find_yosys, read_commands, work_dir

RESET_RE = re.compile(r"(^|_)[as]?(rst|reset|clr|clear)(_?n|_b|_l)?$", re.I)
ACTIVE_LOW_RE = re.compile(r"(rst|reset|clr|clear)(_?n|_b|_l)$", re.I)

# verification levels accepted by `optimize --verify`
ACCEPT = {
    "formal": {"proven", "bounded"},
    "sim": {"proven", "bounded", "simulation"},
    "none": {"proven", "bounded", "simulation", "unverified", "unchecked"},
}


def design_ports(nl) -> list:
    """[(name, direction, width, is_clock)] of the top module of a Netlist."""
    clk = set()
    for c in nl.cells:
        for k in ("CLK", "C", "RD_CLK", "WR_CLK"):
            for b in c.conns.get(k, []):
                if isinstance(b, int):
                    clk.add(b)
    return [(p.name, p.direction, len(p.bits), len(p.bits) == 1 and p.bits[0] in clk) for p in nl.ports.values()]


def reset_port(ports) -> tuple[str, int] | None:
    """(name, active level) of a single-bit reset input, if any."""
    for n, d, w, is_clk in ports:
        if d == "input" and w == 1 and not is_clk and RESET_RE.search(n):
            return n, (0 if ACTIVE_LOW_RE.search(n) else 1)
    return None


def _opts_for(opts: FrontendOptions | None, top: str, extra_incs=()) -> FrontendOptions:
    o = copy.copy(opts) if opts else FrontendOptions()
    o.top = top
    o.include_dirs = list(extra_incs) + list(o.include_dirs)
    o.ignore_unknown_modules = False
    return o


def _delay_wrapper(top_as: str, ports, latency: int) -> str:
    """Module `gold_dly` = gold with every output delayed by `latency` clock cycles."""
    clk = next((n for n, d, w, c in ports if c), None)
    decl, conn, body = [], [], []
    for n, d, w, _ in ports:
        rng = f"[{w - 1}:0] " if w > 1 else ""
        if d == "input":
            decl.append(f"  input {rng}{n};")
            conn.append(f".{n}({n})")
        elif d == "output":
            decl.append(f"  output {rng}{n};")
            body.append(f"  wire {rng}{n}_d0;")
            conn.append(f".{n}({n}_d0)")
            for k in range(1, latency + 1):
                body.append(f"  reg {rng}{n}_d{k};")
                body.append(f"  always @(posedge {clk}) {n}_d{k} <= {n}_d{k - 1};")
            body.append(f"  assign {n} = {n}_d{latency};")
    names = ", ".join(n for n, d, *_ in ports if d in ("input", "output"))
    return (f"module gold_dly({names});\n" + "\n".join(decl) + "\n" + "\n".join(body) +
            f"\n  {top_as} u_gold({', '.join(conn)});\nendmodule\n")


_ROW = re.compile(r"^\s+(\d+|init)\s+\\(\S+)\s+(\S+)\s+(\S+)\s+([01xz]+)\s*$")


def _counterexample(log: str, limit: int = 12) -> list:
    """Time steps of a SAT counterexample: [{step, inputs{}, gold{}, gate{}}]."""
    i = log.rfind("model found")
    if i < 0:
        return []
    steps: dict = {}
    for line in log[i:].splitlines():
        m = _ROW.match(line)
        if not m or m.group(1) == "init":
            continue
        t, name, hexv, binv = int(m.group(1)), m.group(2), m.group(4), m.group(5)
        val = hexv if hexv != "--" else (hex(int(binv, 2)) if set(binv) <= {"0", "1"} else binv)
        st = steps.setdefault(t, {"step": t, "inputs": {}, "gold": {}, "gate": {}})
        for pre, key in (("in_", "inputs"), ("gold_", "gold"), ("gate_", "gate")):
            if name.startswith(pre):
                st[key][name[len(pre):]] = val
    return [steps[k] for k in sorted(steps)][:limit]


def _yosys_run(lines: list, workdir: str, name: str, timeout: float) -> tuple[str, str]:
    """Run a Yosys script; returns ("ok" | "timeout", log text)."""
    script = Path(workdir, f"{name}.ys")
    script.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log_path = Path(workdir, f"{name}.log")
    fwd = lambda p: str(Path(p).resolve()).replace("\\", "/")  # noqa: E731  (WASI needs forward slashes)
    cmd = find_yosys() + ["-l", fwd(log_path), "-s", fwd(script)]
    try:
        proc = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=max(1.0, timeout),
                              errors="replace")
        out, state = proc.stdout + "\n" + proc.stderr, "ok"
    except subprocess.TimeoutExpired:
        out, state = "", "timeout"
    log = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    return state, log + "\n" + out


def _errors(log: str) -> str:
    errs = list(dict.fromkeys(l.strip() for l in log.splitlines() if "ERROR" in l and "-verify" not in l))
    return "\n".join(errs[-3:]) or "unexpected Yosys output"


def formal_check(gold_files, gate_files, top: str, ports, fe_gold=None, fe_gate=None, latency: int = 0,
                 depth: int = 12, timeout: float = 120.0, gate_incs=()) -> dict:
    """SAT-based equivalence of `gate` against `gold`, in up to three time-boxed Yosys runs:

    1. unbounded proof by structural induction: `equiv_make` pairs equally named signals,
       `equiv_induct` proves that once they agree for N cycles they agree forever, and a bounded
       check of ALL paired signals from reset supplies the base case (equiv_induct alone does not);
       fast when the rewrite keeps register names, even around multipliers;
    2. bounded model check of the outputs from reset (or the all-zero state) for `depth` cycles on
       a miter in which the logic both designs share is merged: finds counterexamples quickly and
       gives a *bounded* proof;
    3. unbounded proof by temporal induction on the output miter (`sat -tempinduct`).
    With a latency change only step 2 runs (original outputs delayed by `latency` cycles)."""
    clocks = [n for n, d, w, c in ports if c]
    if len(clocks) > 1:
        return {"status": "inconclusive", "reason": "several clocks (the SAT model has one global clock)"}
    if latency and not clocks:
        return {"status": "inconclusive", "reason": "latency change without a clock port"}
    workdir = work_dir("rtlq_eq_")
    rst = reset_port(ports)
    try:
        og, ot = _opts_for(fe_gold, top), _opts_for(fe_gate, top, gate_incs)
        gold_files, og = _wasi_visible(list(gold_files), og, workdir)
        gate_files, ot = _wasi_visible(list(gate_files), ot, workdir)
        prep = ["proc", "flatten", "async2sync", "memory", "opt_clean"]
        base = read_commands(gold_files, og) + prep + [f"rename {top} gold", "design -stash gold"]
        base += read_commands(gate_files, ot) + prep + [f"rename {top} gate", "design -stash gate"]
        base += ["design -copy-from gold -as gold gold"]
        ref = "gold"
        if latency:
            # reference = original with every output delayed by `latency` cycles (built before the
            # rewrite is copied in, since `hierarchy -top` drops the modules it does not use)
            wrap = Path(workdir, "gold_dly.v")
            wrap.write_text(_delay_wrapper("gold", ports, latency))
            base += [f"read_verilog {_q(wrap)}", "hierarchy -top gold_dly", "proc", "flatten"]
            ref = "gold_dly"
        base += ["design -copy-from gate -as gate gate"]
        # opt merges the logic both designs share, so SAT only sees what the rewrite changed
        miter = base + [f"miter -equiv -flatten -make_outputs -ignore_gold_x {ref} gate miter",
                        "hierarchy -top miter", "opt -fast", "opt_clean"]
        rst_set = f" -set-at 1 in_{rst[0]} {rst[1]}" if rst else ""
        info = {"reset": rst[0] if rst else None}
        n = 4
        if not latency:
            # 1) structural induction over equally named signals + base case on all of them
            eq_rst = f" -set-at 1 {rst[0]} {rst[1]}" if rst else ""
            state, log = _yosys_run(base + ["equiv_make gold gate equiv", "hierarchy -top equiv", "async2sync",
                                            f"equiv_simple -seq {n}", f"equiv_induct -seq {n}", "equiv_status -assert",
                                            "equiv_miter -assert equiv_m equiv", "hierarchy -top equiv_m", "opt -fast",
                                            f"sat -verify -prove-asserts -set-init-zero{eq_rst} -seq {n + 1} equiv_m"],
                                    workdir, "induct", timeout * 0.3)
            if state == "ok" and "Equivalence successfully proven" in log and "no model found: SUCCESS" in log:
                return {"status": "proven", "method": "equiv_induct + base case (signals paired by name)", **info}
        # 2) bounded model check of the outputs from reset (incremental: the depth reached so far is
        #    known even on a time-out); counterexamples come from here
        t_bmc = timeout * (1.0 if latency else 0.5)
        if latency:
            sat = (f"sat -verify -prove trigger 0 -set-init-zero -show-inputs -show-outputs{rst_set} "
                   f"-seq {depth + latency} -prove-skip {latency + (1 if rst else 0)} miter")
        else:
            sat = (f"sat -verify -tempinduct -tempinduct-baseonly -prove trigger 0 -set-init-zero -show-inputs "
                   f"-show-outputs{rst_set} -maxsteps {depth} miter")
        state, log = _yosys_run(miter + [sat], workdir, "bmc", t_bmc)
        if "model found: FAIL" in log or "model found for base case: FAIL" in log:
            return {"status": "mismatch", "method": "SAT bounded model check", "counterexample": _counterexample(log),
                    **info}
        if state == "timeout":
            k = [int(x) for x in re.findall(r"Base case for induction length (\d+) proven", log)]
            return {"status": "inconclusive", "reason": f"SAT time-out after {t_bmc:.0f} s", "depth_reached":
                    max(k) if k else 0, **info}
        if "no model found: SUCCESS" not in log and "proved base case" not in log:
            return {"status": "error", "reason": _errors(log), **info}
        bounded = {"status": "bounded", "depth": depth, "method": "SAT bounded model check", **info}
        if latency:
            return bounded
        # 3) temporal induction on the output miter
        state, log = _yosys_run(miter + [f"sat -verify -tempinduct -prove trigger 0 -set-init-zero{rst_set} "
                                         f"-maxsteps {depth} miter"], workdir, "tempinduct", timeout * 0.2)
        if state == "ok" and "Induction step proven: SUCCESS" in log:
            return {"status": "proven", "method": "SAT temporal induction", **info}
        return bounded
    except YosysError as exc:
        return {"status": "error", "reason": str(exc)}
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ------------------------------------------------------------------ simulation
def make_testbench(top: str, ports: list, cycles: int = 2000, seed: int = 1) -> str:
    """Random + corner-value stimulus (zero, all-ones, hold) with reset at the start."""
    ins = [p for p in ports if p[1] == "input"]
    outs = [p for p in ports if p[1] == "output"]
    clk = next((p for p in ins if p[3]), None)
    rst = reset_port(ports)
    L = ["`timescale 1ns/1ps", "module rtlq_tb;"]
    for n, d, w, _ in ins:
        L.append(f"  reg  [{w - 1}:0] {n} = 0;")
    for n, d, w, _ in outs:
        L.append(f"  wire [{w - 1}:0] {n};")
    conns = ", ".join(f".{n}({n})" for n, *_ in ins + outs)
    L.append(f"  {top} dut({conns});")
    L.append("  integer i; integer seed; reg [31:0] sel;")
    L.append("  initial begin")
    L.append(f"    seed = {seed};")
    if rst:
        L.append(f"    {rst[0]} = {rst[1]};")
    L.append(f"    for (i = 0; i < {cycles}; i = i + 1) begin")
    if clk:
        L.append(f"      {clk[0]} = 0; #5;")
    for n, d, w, is_clk in ins:
        if is_clk or (rst and n == rst[0]):
            continue
        rnd = ", ".join(["$random(seed)"] * ((w + 31) // 32))
        L.append("      sel = $random(seed);")
        L.append(f"      if (sel[3:0] == 0) {n} = 0; else if (sel[3:0] == 1) {n} = ~0; "
                 f"else if (sel[3:0] > 3) {n} = {{{rnd}}};")
    if rst:
        L.append(f"      if (i == 4) {rst[0]} = {1 - rst[1]};")
    L.append(f"      #4 {clk[0]} = 1; #1;" if clk else "      #5;")
    fmt = " ".join("%h" for _ in outs)
    args = ", ".join(n for n, *_ in outs)
    L.append(f'      $display("%0d {fmt}", i{", " + args if args else ""});')
    L.append("    end")
    L.append("    $finish;")
    L.append("  end")
    L.append("endmodule")
    return "\n".join(L) + "\n"


def _same(gold: str, gate: str) -> bool:
    """Trace lines equal, ignoring digits where the original is x/z (undefined)."""
    a, b = gold.split(), gate.split()
    if len(a) != len(b):
        return False
    for x, y in zip(a[1:], b[1:]):
        if len(x) != len(y):
            return False
        for cx, cy in zip(x, y):
            if cx not in "xXzZ" and cx != cy:
                return False
    return True


def sim_check(gold_files, gate_files, top: str, ports, fe_gold=None, fe_gate=None, latency: int = 0,
              cycles: int = 2000, seeds=(1, 7, 42, 1234), timeout: float = 300.0, gate_incs=()) -> dict:
    iv, vvp = shutil.which("iverilog"), shutil.which("vvp")
    if not iv or not vvp:
        return {"status": "skipped", "reason": "iverilog not found"}

    def flags(o, extra=()):
        o = o or FrontendOptions()
        return ([f"-D{k}={v}" if v != "" else f"-D{k}" for k, v in o.defines.items()] +
                [f"-I{d}" for d in list(extra) + list(o.include_dirs)] + [f"-y{d}" for d in o.lib_dirs])

    work = tempfile.mkdtemp(prefix="rtlq_sim_")
    try:
        for seed in seeds:
            tb = Path(work, f"tb_{seed}.v")
            tb.write_text(make_testbench(top, ports, cycles, seed))
            traces = {}
            for tag, fl, fo, extra in (("orig", gold_files, fe_gold, ()), ("new", gate_files, fe_gate, gate_incs)):
                exe = str(Path(work, f"{tag}_{seed}.vvp"))
                try:
                    r = subprocess.run([iv, "-g2012"] + flags(fo, extra) + ["-o", exe, str(tb)] + list(fl),
                                       capture_output=True, text=True, timeout=timeout)
                    if r.returncode != 0:
                        return {"status": "compile_error", "which": tag, "log": (r.stderr or r.stdout)[-1500:]}
                    r = subprocess.run([vvp, "-n", exe], capture_output=True, text=True, timeout=timeout)
                except subprocess.TimeoutExpired:
                    return {"status": "timeout", "which": tag}
                lines = [l for l in r.stdout.splitlines() if l and l[0].isdigit()]
                if r.returncode != 0 or len(lines) != cycles:
                    return {"status": "sim_error", "which": tag, "lines": len(lines),
                            "log": (r.stderr or r.stdout)[-800:]}
                traces[tag] = lines
            a, b = traces["orig"], traces["new"]
            for i in range(cycles - latency):
                if not _same(a[i], b[i + latency]):
                    return {"status": "mismatch", "seed": seed, "cycle": i, "orig": a[i], "new": b[i + latency]}
        return {"status": "pass", "cycles": cycles * len(seeds)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_equivalence(gold_files, gate_files, top: str, ports, fe_gold=None, fe_gate=None, latency: int = 0,
                      depth: int = 12, timeout: float = 120.0, simulate: bool = True, gate_incs=()) -> dict:
    """Formal check first; simulation adds coverage (bounded proofs) or is the fallback.

    Final status: proven | bounded | simulation | mismatch | unverified."""
    f = formal_check(gold_files, gate_files, top, ports, fe_gold, fe_gate, latency, depth, timeout, gate_incs)
    res = {"formal": f}
    if f["status"] in ("proven", "mismatch"):
        res["status"] = f["status"]
        return res
    s = (sim_check(gold_files, gate_files, top, ports, fe_gold, fe_gate, latency, gate_incs=gate_incs)
         if simulate else {"status": "skipped", "reason": "disabled"})
    res["simulation"] = s
    if s["status"] == "mismatch":
        res["status"] = "mismatch"
    elif f["status"] == "bounded":
        res["status"] = "bounded"
    elif s["status"] == "pass":
        res["status"] = "simulation"
    else:
        res["status"] = "unverified"
    return res


def describe(res: dict) -> str:
    """One-line human / LLM readable summary of an equivalence result."""
    st = res.get("status")
    f, s = res.get("formal", {}), res.get("simulation", {})
    if st == "proven":
        return f"formally proven equivalent ({f.get('method', 'SAT')})"
    if st == "bounded":
        return f"no difference for any input sequence of {f.get('depth')} cycles (bounded proof)" + \
            (", random simulation passed" if s.get("status") == "pass" else "")
    if st == "simulation":
        return f"formal check inconclusive ({f.get('reason', f.get('status'))}); random simulation passed"
    if st == "mismatch":
        cex = f.get("counterexample") or []
        if cex:
            rows = []
            for c in cex[-3:]:                      # the last steps lead to the difference
                diff = {k: (v, c["gate"].get(k)) for k, v in c["gold"].items() if c["gate"].get(k) != v}
                rows.append(f"cycle {c['step']}: inputs {c['inputs']}" +
                            (f" -> original {', '.join(f'{k}={a}' for k, (a, b) in diff.items())}, rewrite "
                             f"{', '.join(f'{k}={b}' for k, (a, b) in diff.items())}" if diff else ""))
            return "NOT equivalent (SAT counterexample): " + "; ".join(rows)
        if s.get("status") == "mismatch":
            return (f"NOT equivalent (simulation, seed {s.get('seed')}, cycle {s.get('cycle')}): "
                    f"original `{s.get('orig')}` vs rewrite `{s.get('new')}`")
        return "NOT equivalent"
    if st == "unchecked":
        return "not checked (--verify none)"
    reached = f", bounded depth reached {f['depth_reached']}" if f.get("depth_reached") else ""
    return (f"could not be verified: formal {f.get('status')} ({f.get('reason', '')}{reached})"
            + (f", simulation {s.get('status')} ({s.get('reason', '')})" if s else ""))


__all__ = ["ACCEPT", "check_equivalence", "describe", "design_ports", "formal_check", "make_testbench",
           "reset_port", "sim_check"]
