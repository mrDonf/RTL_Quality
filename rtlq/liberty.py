"""Minimal Liberty (.lib) reader + NLDM table evaluation + tech-file extraction.

Only READS the characterised cell tables - no mapping/synthesis is performed.
Used by ``rtlq techgen`` to derive the per-gate delays of a technology file; the NLDM
table helpers (``Library.arc_eval`` / ``constraint_eval``) can also drive a reference STA on a
mapped netlist.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

_TOK = re.compile(r'"(?:[^"\\]|\\.)*"|[{}();:,]|[^\s{}();:,"]+')
_COMMENT = re.compile(r"/\*.*?\*/", re.S)


@dataclass
class Group:
    gtype: str
    args: list
    attrs: dict = field(default_factory=dict)
    groups: list = field(default_factory=list)

    def get(self, key, default=None):
        return self.attrs.get(key, default)

    def sub(self, gtype):
        return [g for g in self.groups if g.gtype == gtype]


def _unq(s: str) -> str:
    return s[1:-1] if len(s) >= 2 and s[0] == '"' and s[-1] == '"' else s


SKIP_GROUPS = {"internal_power", "leakage_power", "receiver_capacitance", "output_current_rise",
               "output_current_fall", "ccsn_first_stage", "ccsn_last_stage", "power_lut_template",
               "dynamic_current", "intrinsic_parasitic", "normalized_driver_waveform",
               "output_ccb", "input_ccb", "char_config"}


def parse_liberty(path: str) -> Group:
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    text = _COMMENT.sub(" ", text)
    text = text.replace("\\\r\n", " ").replace("\\\n", " ")
    toks = _TOK.findall(text)
    pos = 0
    n = len(toks)

    def parse_body(grp: Group | None):
        nonlocal pos
        while pos < n:
            t = toks[pos]
            if t == "}":
                pos += 1
                return
            if t in (";", ","):
                pos += 1
                continue
            name = t
            pos += 1
            if pos >= n:
                return
            t2 = toks[pos]
            if t2 == ":":
                pos += 1
                val = []
                while pos < n and toks[pos] not in (";", "}"):
                    val.append(toks[pos])
                    pos += 1
                if pos < n and toks[pos] == ";":
                    pos += 1
                if grp is not None:
                    grp.attrs[name] = _unq(" ".join(val))
            elif t2 == "(":
                pos += 1
                args = []
                while pos < n and toks[pos] != ")":
                    if toks[pos] != ",":
                        args.append(_unq(toks[pos]))
                    pos += 1
                pos += 1  # ')'
                if pos < n and toks[pos] == "{":
                    pos += 1
                    if name in SKIP_GROUPS:
                        depth = 1
                        while pos < n and depth:
                            if toks[pos] == "{":
                                depth += 1
                            elif toks[pos] == "}":
                                depth -= 1
                            pos += 1
                        continue
                    sub = Group(name, args)
                    parse_body(sub)
                    if grp is not None:
                        grp.groups.append(sub)
                else:
                    if pos < n and toks[pos] == ";":
                        pos += 1
                    if grp is not None:
                        if name in grp.attrs:
                            prev = grp.attrs[name]
                            grp.attrs[name] = (prev if isinstance(prev, list) and prev and isinstance(prev[0], list)
                                               else [prev]) + [args]
                        else:
                            grp.attrs[name] = args
            else:
                # malformed statement: skip
                continue

    # top: library (name) { ... }
    while pos < n and toks[pos] != "library":
        pos += 1
    if pos >= n:
        raise ValueError("not a liberty file")
    pos += 1
    args = []
    if toks[pos] == "(":
        pos += 1
        while toks[pos] != ")":
            args.append(_unq(toks[pos]))
            pos += 1
        pos += 1
    lib = Group("library", args)
    if toks[pos] == "{":
        pos += 1
    parse_body(lib)
    return lib


# ------------------------------------------------------------------ tables
def _floats(s) -> list:
    if isinstance(s, list):
        out = []
        for x in s:
            out += _floats(x)
        return out
    return [float(x) for x in re.split(r"[,\s]+", str(s).strip().strip('"')) if x]


@dataclass
class Table:
    vars: tuple            # (var1, var2)
    idx1: list
    idx2: list
    vals: list             # 2-D list [i1][i2]

    def lookup(self, **kw) -> float:
        def axis(var):
            if var is None:
                return None
            for k, v in kw.items():
                if k in var:
                    return v
            return None
        x = axis(self.vars[0])
        y = axis(self.vars[1]) if len(self.vars) > 1 else None
        return _interp2(self.idx1, self.idx2, self.vals, x, y)


def _interp1(xs, ys, x):
    if len(xs) == 1 or x is None:
        return ys[0]
    i = 0
    while i < len(xs) - 2 and x > xs[i + 1]:
        i += 1
    x0, x1 = xs[i], xs[i + 1]
    if x1 == x0:
        return ys[i]
    return ys[i] + (ys[i + 1] - ys[i]) * (x - x0) / (x1 - x0)


def _interp2(i1, i2, vals, x, y):
    if not i2 or len(vals) == 0 or not isinstance(vals[0], list):
        flat = vals if not (vals and isinstance(vals[0], list)) else [v[0] for v in vals]
        return _interp1(i1, flat, x)
    col = [_interp1(i2, row, y) for row in vals]
    return _interp1(i1, col, x)


class Library:
    def __init__(self, path: str):
        self.path = path
        self.root = parse_liberty(path)
        r = self.root
        tu = str(r.get("time_unit", "1ns")).lower().replace('"', "")
        m = re.match(r"([\d.]+)\s*(ps|ns|us)", tu)
        mult = float(m.group(1)) if m else 1.0
        unit = m.group(2) if m else "ns"
        self.t2ps = mult * {"ps": 1.0, "ns": 1000.0, "us": 1e6}[unit]
        cl = r.get("capacitive_load_unit", ["1", "pf"])
        if isinstance(cl, list) and len(cl) >= 2:
            self.c2ff = float(cl[0]) * (1000.0 if str(cl[1]).lower().startswith("p") else 1.0)
        else:
            self.c2ff = 1000.0
        self.templates = {}
        for g in r.groups:
            if g.gtype in ("lu_table_template",):
                self.templates[g.args[0] if g.args else ""] = g
        self.cells = {}
        for g in r.groups:
            if g.gtype == "cell" and g.args:
                self.cells[g.args[0]] = g
        self.default_slew = self._guess_default_slew()

    def table(self, g: Group | None) -> Table | None:
        if g is None:
            return None
        tmpl = self.templates.get(g.args[0]) if g.args else None
        v1 = (tmpl.get("variable_1") if tmpl else None) or "input_net_transition"
        v2 = (tmpl.get("variable_2") if tmpl else None)
        idx1 = _floats(g.get("index_1")) if g.get("index_1") is not None else (
            _floats(tmpl.get("index_1")) if tmpl and tmpl.get("index_1") is not None else [0.0])
        idx2 = _floats(g.get("index_2")) if g.get("index_2") is not None else (
            _floats(tmpl.get("index_2")) if tmpl and tmpl.get("index_2") is not None else [])
        raw = g.get("values")
        rows = []
        if isinstance(raw, list):
            for r in raw:
                rows.append(_floats(r))
        elif raw is not None:
            rows = [_floats(raw)]
        if not rows:
            return None
        if len(rows) == 1 and idx2 and len(rows[0]) == len(idx1) * len(idx2) and len(idx1) > 1:
            flat = rows[0]
            rows = [flat[i * len(idx2):(i + 1) * len(idx2)] for i in range(len(idx1))]
        if not idx2 or (len(rows) == 1 and len(idx1) > 1):
            vals = rows[0] if len(rows) == 1 else [r[0] for r in rows]
            return Table((v1, None), idx1, [], vals)
        return Table((v1, v2), idx1, idx2, rows)

    def _guess_default_slew(self) -> float:
        for name, c in self.cells.items():
            for pin in c.sub("pin"):
                for t in pin.sub("timing"):
                    for kind in ("rise_transition", "cell_rise"):
                        for tg in t.sub(kind):
                            tb = self.table(tg)
                            if tb and tb.idx1:
                                return tb.idx1[min(2, len(tb.idx1) - 1)]
        return 0.05

    # convenience
    def pins(self, cell: Group) -> dict:
        out = {}
        for p in cell.sub("pin"):
            for nm in p.args:
                out[nm] = p
        for bus in cell.sub("bus"):
            for p in bus.sub("pin"):
                for nm in p.args:
                    out[nm] = p
        return out

    def pin_cap(self, cell: Group, pin: str) -> float:
        p = self.pins(cell).get(pin)
        if p is None:
            return 0.0
        c = p.get("capacitance")
        if c is None:
            c = max(float(p.get("rise_capacitance", 0) or 0), float(p.get("fall_capacitance", 0) or 0))
        return float(c)

    def arcs(self, cell: Group, out_pin: str):
        p = self.pins(cell).get(out_pin)
        if p is None:
            return []
        return p.sub("timing")

    def arc_eval(self, t: Group, slew: float, load: float):
        """-> (delay, out_slew) in library units: worst of rise/fall."""
        d = []
        s = []
        for k in ("cell_rise", "cell_fall"):
            for tg in t.sub(k):
                tb = self.table(tg)
                if tb:
                    d.append(tb.lookup(input_net_transition=slew, total_output_net_capacitance=load,
                                       input_transition_time=slew, constrained_pin_transition=slew,
                                       related_pin_transition=slew))
        for k in ("rise_transition", "fall_transition"):
            for tg in t.sub(k):
                tb = self.table(tg)
                if tb:
                    s.append(tb.lookup(input_net_transition=slew, total_output_net_capacitance=load,
                                       input_transition_time=slew))
        if not d:
            for k in ("intrinsic_rise", "intrinsic_fall"):
                if t.get(k) is not None:
                    d.append(float(t.get(k)))
        return (max(d) if d else 0.0, max(s) if s else slew, (sum(d) / len(d)) if d else 0.0)

    def constraint_eval(self, t: Group, slew_d: float, slew_ck: float) -> float:
        vals = []
        for k in ("rise_constraint", "fall_constraint"):
            for tg in t.sub(k):
                tb = self.table(tg)
                if tb:
                    vals.append(tb.lookup(constrained_pin_transition=slew_d, related_pin_transition=slew_ck))
        return max(vals) if vals else 0.0


# ----------------------------------------------------- boolean functions
def _tokenize_fn(s: str):
    return re.findall(r"[A-Za-z_][A-Za-z0-9_\[\]\.]*|[!'()&|^*+]|[01]", s)


def eval_function(expr: str, env: dict) -> int:
    toks = _tokenize_fn(expr)
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else None

    def p_or():
        nonlocal pos
        v = p_xor()
        while peek() in ("|", "+"):
            pos += 1
            v = v | p_xor()
        return v

    def p_xor():
        nonlocal pos
        v = p_and()
        while peek() == "^":
            pos += 1
            v = v ^ p_and()
        return v

    def p_and():
        nonlocal pos
        v = p_not()
        while True:
            t = peek()
            if t in ("&", "*"):
                pos += 1
                v = v & p_not()
            elif t is not None and (t == "(" or t == "!" or re.match(r"[A-Za-z_01]", t)):
                v = v & p_not()   # juxtaposition = AND
            else:
                return v

    def p_not():
        nonlocal pos
        if peek() == "!":
            pos += 1
            v = 1 - p_not()
        else:
            v = p_atom()
        while peek() == "'":
            pos += 1
            v = 1 - v
        return v

    def p_atom():
        nonlocal pos
        t = peek()
        pos += 1
        if t == "(":
            v = p_or()
            if peek() == ")":
                pos += 1
            return v
        if t in ("0", "1"):
            return int(t)
        return int(env.get(t, 0))

    return p_or() & 1


def truth_table(expr: str, inputs: list) -> tuple:
    out = []
    for vals in itertools.product((0, 1), repeat=len(inputs)):
        out.append(eval_function(expr, dict(zip(inputs, vals))))
    return tuple(out)


TARGETS = {
    "inv": (1, lambda a: 1 - a),
    "buf": (1, lambda a: a),
    "nand2": (2, lambda a, b: 1 - (a & b)),
    "nor2": (2, lambda a, b: 1 - (a | b)),
    "and2": (2, lambda a, b: a & b),
    "or2": (2, lambda a, b: a | b),
    "xor2": (2, lambda a, b: a ^ b),
    "xnor2": (2, lambda a, b: 1 - (a ^ b)),
    "aoi21": (3, lambda a, b, c: 1 - ((a & b) | c)),
    "oai21": (3, lambda a, b, c: 1 - ((a | b) & c)),
    "mux2": (3, lambda a, b, s: b if s else a),
    "maj3": (3, lambda a, b, c: (a & b) | (a & c) | (b & c)),
    "xor3": (3, lambda a, b, c: a ^ b ^ c),
}


def _target_tt(fn, k, perm):
    out = []
    for vals in itertools.product((0, 1), repeat=k):
        args = [vals[perm[i]] for i in range(k)]
        out.append(fn(*args))
    return tuple(out)


def classify_cell(lib: Library, cell: Group) -> dict:
    """-> {output_pin: (target_name, {target_var_index: input_pin})}"""
    pins = lib.pins(cell)
    ins = sorted(n for n, p in pins.items() if p.get("direction") == "input")
    res = {}
    if cell.sub("ff") or cell.sub("latch") or cell.sub("statetable"):
        return res
    for n, p in pins.items():
        if p.get("direction") != "output" or not p.get("function"):
            continue
        fn = p.get("function")
        used = [i for i in ins if re.search(rf"(?<![A-Za-z0-9_]){re.escape(i)}(?![A-Za-z0-9_])", fn)]
        k = len(used)
        tt = truth_table(fn, used)
        for name, (tk, f) in TARGETS.items():
            if tk != k:
                continue
            for perm in itertools.permutations(range(k)):
                if _target_tt(f, k, perm) == tt:
                    # perm[i] = index into `used` providing target variable i
                    res[n] = (name, {i: used[perm[i]] for i in range(k)})
                    break
            if n in res:
                break
    return res


def find_dff(lib: Library):
    best = None
    for name, c in lib.cells.items():
        ffs = c.sub("ff")
        if len(ffs) != 1:
            continue
        ff = ffs[0]
        if ff.get("clear") or ff.get("preset"):
            continue
        ns = str(ff.get("next_state", "")).strip()
        ck = str(ff.get("clocked_on", "")).strip()
        pins = lib.pins(c)
        if ns not in pins or ck not in pins:
            continue
        if any(p.get("direction") == "input" and n not in (ns, ck) for n, p in pins.items()):
            continue
        q = None
        for n, p in pins.items():
            if p.get("direction") == "output" and str(p.get("function", "")).strip() in ff.args[:1]:
                q = n
        if q is None:
            continue
        area = float(c.get("area", 1e9) or 1e9)
        if best is None or area < best[0]:
            best = (area, name, ns, ck, q)
    return best


def extract_tech(lib_path: str, fanout: float = 3.0, name: str | None = None, dont_use=()) -> dict:
    """Derive a rtlq tech description from a liberty file (typical stage delays).  `dont_use`:
    cell-name globs the synthesis flow may not use (its DONT_USE list), skipped here as well."""
    import fnmatch

    lib = Library(lib_path)
    t2ps = lib.t2ps
    found: dict[str, list] = {}
    special = re.compile(r"(lpflow|clk|dly|probe|conb|tap|fill|decap|diode|tie|sleep|iso|lsbuf|bleeder|einv|ebuf)",
                         re.I)
    for cname, c in lib.cells.items():
        if str(c.get("dont_use", "false")).lower() == "true" or special.search(cname):
            continue
        if any(fnmatch.fnmatchcase(cname, pat) for pat in dont_use):
            continue
        area = float(c.get("area", 1e9) or 1e9)
        for opin, (tname, varmap) in classify_cell(lib, c).items():
            found.setdefault(tname, []).append((area, cname, opin, varmap))
    for k in found:
        found[k].sort()
    if "inv" not in found:
        raise ValueError("no inverter found in library")
    _, inv_name, inv_out, inv_vm = found["inv"][0]
    inv = lib.cells[inv_name]
    cin_inv = lib.pin_cap(inv, inv_vm[0])
    # converge on a typical slew: output slew of an inverter driving FO-k inverters
    slew = lib.default_slew
    inv_arc = [t for t in lib.arcs(inv, inv_out)]
    for _ in range(4):
        if not inv_arc:
            break
        _, slew, _ = lib.arc_eval(inv_arc[0], slew, fanout * cin_inv)

    def stage(tname, pin_filter=None):
        if tname not in found:
            return None, None
        _, cname, opin, vm = found[tname][0]
        c = lib.cells[cname]
        load = fanout * cin_inv
        per_pin: dict = {}
        for t in lib.arcs(c, opin):
            rp = str(t.get("related_pin", "")).strip()
            if pin_filter is not None and rp not in pin_filter(vm):
                continue
            tt = str(t.get("timing_type", "combinational"))
            if "combinational" not in tt:
                continue
            mx, _, avg = lib.arc_eval(t, slew, load)
            per_pin.setdefault(rp, []).append((str(t.get("timing_sense", "")).strip(), mx, avg))
        ds = []
        for rp, arcs in per_pin.items():
            senses = {a[0] for a in arcs}
            # non-unate pins (XOR, FA sum, mux select) - explicit or split into +/- unate arcs:
            # STA propagates the worse of rise/fall at each such stage
            if "non_unate" in senses or {"positive_unate", "negative_unate"} <= senses:
                ds.append(max(a[1] for a in arcs))
            else:
                ds.append(sum(a[2] for a in arcs) / len(arcs))
        if not ds:
            return None, cname
        return sum(ds) / len(ds) * t2ps, cname

    gates, cellmap = {}, {}
    for tname in ("inv", "buf", "nand2", "nor2", "and2", "or2", "xor2", "xnor2", "aoi21", "oai21"):
        d, cn = stage(tname)
        if d is not None:
            gates[tname] = round(d, 2)
            cellmap[tname] = cn
    d, cn = stage("mux2", lambda vm: {vm[0], vm[1]})
    if d is not None:
        gates["mux2"] = round(d, 2)
        cellmap["mux2"] = cn
    d, _ = stage("mux2", lambda vm: {vm[2]})
    if d is not None:
        gates["mux2_sel"] = round(d, 2)
    d, cn = stage("xor3")
    gates["fa_sum"] = round(d, 2) if d is not None else round(2 * gates.get("xor2", 40.0), 2)
    if cn:
        cellmap["fa_sum"] = cn
    d, cn = stage("maj3")
    gates["fa_carry"] = round(d, 2) if d is not None else round(gates.get("aoi21", 30) + gates.get("inv", 10), 2)
    if cn:
        cellmap["fa_carry"] = cn
    # fill gaps
    gates.setdefault("buf", round(2 * gates["inv"], 2))
    gates.setdefault("xnor2", gates.get("xor2", 2.5 * gates["inv"]))
    gates.setdefault("and2", round(gates.get("nand2", 1.5 * gates["inv"]) + gates["inv"], 2))
    gates.setdefault("or2", round(gates.get("nor2", 2 * gates["inv"]) + gates["inv"], 2))
    gates.setdefault("aoi21", round(1.3 * gates.get("nor2", 2 * gates["inv"]), 2))
    gates.setdefault("oai21", round(1.3 * gates.get("nand2", 1.5 * gates["inv"]), 2))
    gates.setdefault("mux2", round(gates.get("xor2", 3 * gates["inv"]) * 1.1, 2))
    gates.setdefault("mux2_sel", round(gates["mux2"] * 1.15, 2))
    # fanout slope: extra delay of a NAND2 per additional FO1 load
    slope = 0.0
    if "nand2" in found:
        _, cname, opin, vm = found["nand2"][0]
        c = lib.cells[cname]
        arcs = [t for t in lib.arcs(c, opin) if "combinational" in str(t.get("timing_type", "combinational"))]
        if arcs:
            cin = lib.pin_cap(c, vm[0])
            d1 = lib.arc_eval(arcs[0], slew, fanout * cin)[2]
            d2 = lib.arc_eval(arcs[0], slew, (fanout + 1) * cin)[2]
            slope = max(0.0, (d2 - d1) * t2ps)
    # sequential
    seq = {"clk_to_q": 0.0, "setup": 0.0}
    dff = find_dff(lib)
    if dff:
        _, dname, dpin, ckpin, qpin = dff
        c = lib.cells[dname]
        cellmap["dff"] = dname
        cq = []
        for t in lib.arcs(c, qpin):
            if "edge" in str(t.get("timing_type", "")):
                cq.append(lib.arc_eval(t, slew, fanout * cin_inv)[2])
        su = []
        for t in lib.pins(c).get(dpin).sub("timing"):
            if "setup" in str(t.get("timing_type", "")):
                su.append(lib.constraint_eval(t, slew, slew))
        seq["clk_to_q"] = round((sum(cq) / len(cq)) * t2ps, 2) if cq else 0.0
        seq["setup"] = round(max(su) * t2ps, 2) if su else 0.0
    libname = name or (lib.root.args[0] if lib.root.args else Path(lib_path).stem)
    return {
        "name": libname,
        "description": f"extracted from {Path(lib_path).name} by rtlq techgen "
                       f"(FO{fanout:g} load, typical slew {slew * t2ps:.1f}ps)",
        "time_unit": "ps",
        "gates": gates,
        "load": {"fanout_delay": round(slope, 2), "max_fanout": 8, "buffer_branching": 4},
        "sequential": {"clk_to_q": seq["clk_to_q"], "setup": seq["setup"], "enable_mux": True,
                       "sync_reset_gate": True},
        "source_cells": cellmap,
    }
