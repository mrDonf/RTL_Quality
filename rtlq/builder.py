"""Build a bit-accurate timing graph from a Yosys netlist using technology-
parameterised operator delay models.

Design notes (see README "Models"):
* Dependencies are tracked per bit (adder bit i depends only on input bits <= i,
  bitwise ops only on bit i, ...) so word-level "false loops" of LLM-style code
  (e.g. ``assign c[7:1] = g | p & c[6:0]``) are handled exactly.
* Arithmetic is modelled as a timing-driven synthesiser would implement it:
  parallel-prefix adders, Booth radix-4 + Wallace/Dadda CSA tree + final CPA for
  multipliers / merged multiply-accumulate ($macc_v2 from Yosys ``alumacc``),
  CSD shift-add for constant multipliers, restoring arrays for dividers.
* Associative chains (AND/OR/XOR) and priority-mux chains are re-balanced with
  arrival-time-aware decomposition (TREE nodes), mimicking logic restructuring.
* Fan-out load: every driver pays tech.load_delay(physical fan-out) where the
  physical fan-out accounts for word-level pins that fan out internally
  (e.g. a mux select or register enable drives WIDTH gates).
"""

from __future__ import annotations

from collections import Counter, defaultdict

from .graph import ARITH, LOGIC, MAX, MULT, MUX, SEQ, TREE, XOR, EndPoint, StartPoint, TimingGraph
from .netlist import CONST_BITS, Cell, Netlist, param_bit, param_fields
from .tech import Tech, clog2, csa_levels

FF_WORD = {"$dff", "$dffe", "$adff", "$adffe", "$aldff", "$aldffe", "$sdff", "$sdffe",
           "$sdffce", "$dffsr", "$dffsre", "$ff"}
LATCH_WORD = {"$dlatch", "$adlatch", "$dlatchsr"}
IGNORE = {"$assert", "$assume", "$live", "$fair", "$cover", "$print", "$check", "$scopeinfo",
          "$specify2", "$specify3", "$specrule", "$meminit", "$meminit_v2", "$initstate",
          "$equiv", "$set_tag", "$get_tag", "$overwrite_tag", "$original_tag", "$future_ff",
          "$connect", "$input_port"}
FREE_INPUT_CELLS = {"$anyconst", "$anyseq", "$anyinit", "$allconst", "$allseq"}

FAMILY = {
    "$and": "AND", "$_AND_": "AND", "$reduce_and": "AND",
    "$or": "OR", "$_OR_": "OR", "$reduce_or": "OR", "$reduce_bool": "OR",
    "$xor": "XOR", "$xnor": "XOR", "$_XOR_": "XOR", "$_XNOR_": "XOR",
    "$reduce_xor": "XOR", "$reduce_xnor": "XOR",
}
BITWISE = {"$and", "$or", "$xor", "$xnor"}
REDUCE = {"$reduce_and", "$reduce_or", "$reduce_bool", "$reduce_xor", "$reduce_xnor"}
GATE2 = {"$_AND_", "$_OR_", "$_XOR_", "$_XNOR_"}
MUXES = {"$mux", "$_MUX_"}
def _is_ff(t: str) -> bool:
    return t in FF_WORD or t.startswith(("$_DFF", "$_SDFF", "$_ALDFF", "$_FF_"))


def _is_latch(t: str) -> bool:
    return t in LATCH_WORD or t.startswith("$_DLATCH")


def csd_nonzeros(v: int) -> int:
    """Number of non-zero digits in the canonical signed-digit (NAF) form of v."""
    v = abs(v)
    k = 0
    while v:
        if v & 1:
            z = 2 - (v & 3)
            v -= z
            k += 1
        v >>= 1
    return k


def const_value(bits) -> int | None:
    """Integer value of an all-constant bit list (LSB first), else None."""
    val = 0
    for i, b in enumerate(bits):
        if isinstance(b, int):
            return None
        if b == "1":
            val |= 1 << i
    return val


_ARITH_T = {"$add", "$sub", "$alu", "$neg", "$lt", "$le", "$gt", "$ge", "$div", "$mod", "$divfloor",
            "$modfloor", "$pow", "$fa", "$lcu"}
_MUX_T = {"$mux", "$_MUX_", "$pmux", "$bmux", "$demux", "$bwmux", "$shl", "$shr", "$sshl", "$sshr", "$shift", "$shiftx",
          "$mem_v2", "$_NMUX_", "$_MUX4_", "$_MUX8_", "$_MUX16_"}


def cell_class(c) -> int:
    t = c.type
    if _is_ff(t) or _is_latch(t):
        return SEQ
    if t == "$mul" or (t == "$macc_v2" and c.p("NPRODUCTS") > 0) or             t in ("$div", "$mod", "$divfloor", "$modfloor", "$pow"):
        return MULT        # complex arithmetic (multipliers, dividers)
    if t in _ARITH_T or t == "$macc_v2":
        return ARITH
    if t in _MUX_T:
        return MUX
    return LOGIC


def const_add_levels(K: int, n: int, ci) -> list:
    """Carry depth (in AND/OR levels) of x + K + ci for a constant K.

    Constant propagation through the carry chain: c[i+1] = k_i ? (x_i | c_i) : (x_i & c_i).
    Runs of equal constant bits form associative OR/AND chains that a synthesiser
    balances; a run that starts with a constant carry may keep it constant.  The depth
    is also bounded by a parallel-prefix implementation.
    Returns a list of length n+1: entry i = carry INTO bit i (None = constant)."""
    out = [None if ci in (0, 1) else 0]
    cconst = ci if ci in (0, 1) else None
    depth = 0
    run_op, run_len, base = None, 0, 0
    for i in range(n):
        k = (K >> i) & 1
        if cconst is not None:
            if k == cconst:            # x|1 = 1, x&0 = 0
                out.append(None)
                continue
            cconst = None              # carry becomes x_i
            depth, run_op, run_len, base = 0, None, 0, 0
            out.append(0)
            continue
        op = 1 if k else 0
        if op == run_op:
            run_len += 1
        else:
            base, run_op, run_len = depth, op, 1
        depth = max(base, clog2(run_len)) + 1
        depth = min(depth, clog2(i + 2) + 1)
        out.append(depth)
    return out


class Builder:
    def __init__(self, nl: Netlist, tech: Tech, mode: str = "word"):
        self.nl = nl
        self.t = tech
        self.mode = mode
        self.g = TimingGraph()
        self.node_of: dict[int, int] = {}
        self.driver: dict[int, tuple] = {}
        self.sinks: dict[int, list] = defaultdict(list)
        self.fanout: Counter = Counter()
        self.warnings: list[str] = []
        self.stats: Counter = Counter()
        self.absorbed: dict[int, str] = {}
        self.merged: dict[int, set] = defaultdict(set)   # head cell -> absorbed cells
        self.clock_bits: set = set()
        self.compl_bits: dict = defaultdict(set)   # bit -> bits that are its complement
        self.pi_bits: set = set()
        self.po_bits: dict[int, str] = {}
        self._en_cache: dict = {}
        self.balance = bool(tech.arch.get("balance_chains", True))
        self.restructure_mux = str(tech.arch.get("mux_chain", "restructure")) == "restructure"
        self.dup_chains = self.balance and bool(tech.arch.get("duplicate_chains", True))
        self.dup_max = int(tech.arch.get("duplicate_max_fanout", 4))
        self.complex_gates = self.balance and bool(tech.arch.get("complex_gates", True))
        self.cg_factor = float(tech.arch.get("complex_gate_factor", 0.25))
        self.tree_budget = int(tech.arch.get("tree_budget", 96))

    # ================================================================ helpers
    def node(self, bit) -> int | None:
        if not isinstance(bit, int):
            return None
        v = self.node_of.get(bit)
        if v is None:
            v = self.g.new_node(MAX, 0.0, self.nl.bit_name(bit), bit)
            self.node_of[bit] = v
        return v

    def vnode(self, kind=MAX, g=0.0) -> int:
        return self.g.new_node(kind, g)

    def edge(self, u, v, d, lv, cell, tag):
        if u is None or v is None:
            return
        self.g.add_edge(u, v, float(d), float(lv), cell, self.g.tag(tag))

    def drive(self, u, out_bit, d, lv, cell, tag):
        """Edge from internal point u to the net of output bit (adds load delay)."""
        v = self.node(out_bit)
        if u is None or v is None:
            return
        self.edge(u, v, d + self.t.load_delay(self.fanout.get(out_bit, 0)), lv, cell, tag)

    def ext(self, bits, width, signed):
        bits = list(bits[:width])
        if not bits:
            return ["0"] * width
        while len(bits) < width:
            bits.append(bits[-1] if signed else "0")
        return bits

    def hub(self, bits, cell, tag, d=0.0, lv=0.0):
        """MAX node collecting a set of input bits; None if all constant."""
        ins = [self.node(b) for b in bits if isinstance(b, int)]
        if not ins:
            return None
        if len(ins) == 1 and d == 0.0:
            return ins[0]
        h = self.vnode()
        for u in set(ins):
            self.edge(u, h, d, lv, cell, tag)
        return h

    def prefix_nodes(self, cols, cell, tag):
        """cols[i] = list of input bits at position i -> list of prefix-max nodes."""
        out = []
        prev = None
        for bits in cols:
            ins = [self.node(b) for b in bits if isinstance(b, int)]
            if not ins:
                out.append(prev)
                continue
            h = self.vnode()
            if prev is not None:
                self.edge(prev, h, 0.0, 0.0, cell, tag)
            for u in set(ins):
                self.edge(u, h, 0.0, 0.0, cell, tag)
            out.append(h)
            prev = h
        return out

    # ---------------------------------------------------- delay primitives
    def adder_bit(self, i: int, const_b: bool = False) -> tuple[float, float]:
        """Delay (ps, gate levels) from operand bits to sum bit i of a CPA."""
        g = self.t.g
        if str(self.t.arch.get("adder", "prefix")) == "ripple":
            if i == 0:
                return g["xor2"], 1
            return i * g["fa_carry"] + g["fa_sum"], i + 1
        if i == 0:
            return (g["xor2"] if not const_b else g["inv"]), 1
        lv = clog2(i + 1)
        if const_b:  # incrementer / constant adder: AND-prefix + XOR
            return lv * self.t.and_tree + g["xor2"], lv + 1
        return self.t.pg + lv * self.t.pcell + g["xor2"], lv + 2

    def carry_bit(self, i: int, const_b: bool = False) -> tuple[float, float]:
        g = self.t.g
        if str(self.t.arch.get("adder", "prefix")) == "ripple":
            return (i + 1) * g["fa_carry"], i + 1
        lv = clog2(i + 2)
        if const_b:
            return lv * self.t.and_tree, lv
        return self.t.pg + lv * self.t.pcell, lv + 1

    # ========================================================== main entry
    def build(self) -> TimingGraph:
        nl = self.nl
        self._scan()
        if self.balance or self.restructure_mux:
            self._find_absorbable()
        # primary inputs -> startpoints
        for p in nl.ports.values():
            if p.direction in ("input", "inout"):
                for b in p.bits:
                    if isinstance(b, int):
                        self.pi_bits.add(b)
        for p in nl.ports.values():
            if p.direction in ("output", "inout"):
                for b in p.bits:
                    if isinstance(b, int):
                        self.po_bits[b] = p.name
        for b in sorted(self.pi_bits):
            if b in self.clock_bits and not self._used_as_data(b):
                continue
            if not self.t.io_paths:      # unconstrained I/O: no input/output delay given -> not timed
                self.node(b)
                continue
            v = self.node(b)
            arr = self.t.input_delay + self.t.load_delay(self.fanout.get(b, 0))
            self.g.starts.append(StartPoint(v, arr, "input", nl.bit_name(b), nl.bit_base(b), None))
        for c in nl.cells:
            self._build_cell(c)
        # primary outputs -> endpoints
        for p in nl.ports.values():
            if p.direction in ("output", "inout") and self.t.io_paths:
                for b in p.bits:
                    v = self.node(b)
                    if v is None:
                        continue
                    self.g.ends.append(EndPoint(v, "output", nl.bit_name(b), p.name, None, 0.0,
                                                self.t.output_delay, -1, "port"))
        self._undriven()
        return self.g

    # ---------------------------------------------------------- pre-scan
    def _pin_weight(self, c: Cell, port: str) -> int:
        t = c.type
        if t == "$mux" and port == "S":
            return max(1, c.p("WIDTH", 1))
        if t == "$pmux" and port == "S":
            return max(1, c.p("WIDTH", 1))
        if t == "$bmux" and port == "S":
            return max(1, c.p("WIDTH", 1)) * max(1, 1 << max(0, c.p("S_WIDTH", 1) - 1))
        if t == "$demux":
            if port == "S":
                return max(1, c.p("WIDTH", 1)) * max(1, 1 << max(0, c.p("S_WIDTH", 1) - 1))
            if port == "A":
                return 1 << max(0, c.p("S_WIDTH", 1))
        if (t in FF_WORD or t in LATCH_WORD) and port in ("EN", "SRST"):
            return max(1, c.p("WIDTH", 1))
        if t in ("$shl", "$shr", "$sshl", "$sshr", "$shift", "$shiftx"):
            return max(1, c.p("Y_WIDTH", 1)) if port == "B" else 2
        if t == "$alu":
            if port == "BI":
                return max(1, c.p("B_WIDTH", 1))
            return 2
        if t in ("$mul",):
            other = "B_WIDTH" if port == "A" else "A_WIDTH"
            return max(1, (c.p(other, 1) + 1) // 2)
        if t == "$macc_v2" and port in ("A", "B"):
            return 4
        if t in ("$div", "$mod", "$divfloor", "$modfloor") and port == "B":
            return max(1, c.p("A_WIDTH", 1))
        if t == "$mem_v2":
            size = max(1, c.p("SIZE", 1))
            if self._mem_style(c) == "flops":
                if port in ("RD_ADDR", "WR_ADDR"):
                    return max(1, size // 2)
                if port in ("WR_DATA", "WR_EN"):
                    return size
        return 1

    def _scan(self):
        for c in self.nl.cells:
            t = c.type
            clk_ports = ()
            if _is_ff(t):
                clk_ports = ("CLK", "C")
            elif _is_latch(t):
                clk_ports = ("EN", "E")
            elif t == "$mem_v2":
                clk_ports = ("RD_CLK", "WR_CLK")
            for port, bits in c.conns.items():
                d = c.dirs.get(port, "input")
                if d == "output":
                    for i, b in enumerate(bits):
                        if isinstance(b, int):
                            if b in self.driver:
                                self.warnings.append(f"multiple drivers on {self.nl.bit_name(b)}")
                            self.driver[b] = (c.idx, port, i)
                else:
                    if port in clk_ports:
                        for b in bits:
                            if isinstance(b, int):
                                self.clock_bits.add(b)
                        continue
                    w = self._pin_weight(c, port)
                    for i, b in enumerate(bits):
                        if isinstance(b, int):
                            self.sinks[b].append((c.idx, port, i))
                            self.fanout[b] += w
            self.stats[t] += 1
            if t in ("$not", "$_NOT_") or (t == "$logic_not" and len(c.conns.get("A", [])) == 1):
                for a, y in zip(c.conns.get("A", []), c.conns.get("Y", [])):
                    if isinstance(a, int) and isinstance(y, int):
                        self.compl_bits[a].add(y)
        for p in self.nl.ports.values():
            if p.direction in ("output", "inout"):
                for b in p.bits:
                    if isinstance(b, int):
                        self.sinks[b].append((-1, p.name, 0))
                        self.fanout[b] += 1

    def _used_as_data(self, b) -> bool:
        return any(ci >= 0 for ci, _, _ in self.sinks.get(b, []))

    def _find_absorbable(self):
        cells = self.nl.cells
        for b, (ci, port, i) in self.driver.items():
            if b in self.po_bits:
                continue
            sk = self.sinks.get(b, [])
            if len(sk) != 1:
                continue
            sci, sport, si = sk[0]
            if sci < 0:
                continue
            prod, cons = cells[ci], cells[sci]
            pf, cf = self._family(prod), self._family(cons)
            if self.balance and pf and pf == cf and port == "Y" and sport in ("A", "B"):
                if prod.type in REDUCE and i != 0:
                    continue
                self.absorbed[b] = pf
                continue
            if self.complex_gates and pf in ("AND", "OR") and cf in ("AND", "OR") and pf != cf \
                    and port == "Y" and sport in ("A", "B") and not (prod.type in REDUCE and i != 0):
                self.absorbed[b] = "AO"
                continue
            if self.restructure_mux and prod.type in MUXES and cons.type in MUXES \
                    and port == "Y" and sport in ("A", "B"):
                self.absorbed[b] = "MUX"

    def _undriven(self):
        missing = []
        for b in list(self.sinks):
            if b in self.driver or b in self.pi_bits or b in self.clock_bits:
                continue
            if not any(ci >= 0 for ci, _, _ in self.sinks[b]):
                continue
            v = self.node(b)
            self.g.starts.append(StartPoint(v, 0.0, "undriven", self.nl.bit_name(b), self.nl.bit_base(b), None))
            missing.append(self.nl.bit_name(b))
        if missing:
            self.warnings.append(f"{len(missing)} undriven net bit(s) used as inputs (treated as t=0 startpoints): "
                                 + ", ".join(missing[:8]) + (" ..." if len(missing) > 8 else ""))

    # ======================================================== cell dispatch
    def _build_cell(self, c: Cell):
        t = c.type
        if t in IGNORE:
            return
        self.g.cur_cls = cell_class(c)
        if _is_ff(t):
            return self._ff(c)
        if _is_latch(t):
            return self._ff(c, latch=True)
        if t in ("$sr",) or t.startswith("$_SR_"):
            q = c.conns.get("Q", [])
            for b in q:
                v = self.node(b)
                if v is not None:
                    self.g.starts.append(StartPoint(v, self.t.clk_to_q, "latch", self.nl.bit_name(b),
                                                    self.nl.bit_base(b), None, 0.0, c.idx))
            self.warnings.append(f"asynchronous SR latch {c.pretty_name} (treated as startpoint)")
            return
        if t in FREE_INPUT_CELLS:
            return
        if t == "$mem_v2":
            return self._mem(c)
        fn = _DISPATCH.get(t)
        if fn is None:
            if t.startswith("$"):
                self.warnings.append(f"unsupported cell type {t} ({c.pretty_name}); outputs treated as startpoints")
            else:
                self.warnings.append(f"black-box instance {c.pretty_name} of {t}; outputs treated as startpoints")
            for port, bits in c.conns.items():
                if c.dirs.get(port) == "output":
                    for b in bits:
                        v = self.node(b)
                        if v is not None:
                            self.g.starts.append(StartPoint(v, self.t.clk_to_q, "blackbox", self.nl.bit_name(b),
                                                            self.nl.bit_base(b), None, 0.0, c.idx))
            return
        fn(self, c)

    # ------------------------------------------------------ simple gates
    def _gate(self, c: Cell, d: float, lv: float, tag: str, inputs=("A", "B", "C", "D"), out="Y"):
        y = c.conns.get(out, [])
        for i, yb in enumerate(y):
            for p in inputs:
                bits = c.conns.get(p)
                if not bits:
                    continue
                b = bits[i] if i < len(bits) else bits[-1]
                self.drive(self.node(b), yb, d, lv, c.idx, tag)

    def _wire(self, c: Cell):
        a = self.ext(c.conns.get("A", []), len(c.conns.get("Y", [])), bool(c.p("A_SIGNED")))
        for ab, yb in zip(a, c.conns.get("Y", [])):
            self.drive(self.node(ab), yb, 0.0, 0.0, c.idx, f"{c.type[1:]} (wire)")

    def _not(self, c: Cell):
        a = self.ext(c.conns.get("A", []), len(c.conns.get("Y", [])), bool(c.p("A_SIGNED")))
        for ab, yb in zip(a, c.conns.get("Y", [])):
            self.drive(self.node(ab), yb, self.t.g["inv"], 1, c.idx, "not")

    # ------------------------------------------- associative (balanced) ops
    def _family(self, c: Cell):
        f = FAMILY.get(c.type)
        if f is None and c.type in ("$logic_and", "$logic_or") \
                and len(c.conns.get("A", [])) == 1 and len(c.conns.get("B", [])) == 1:
            f = "AND" if c.type == "$logic_and" else "OR"
        return f

    @staticmethod
    def _mux_bits(pc: Cell, i: int):
        if pc.type == "$_MUX_":
            return pc.conns["A"][0], pc.conns["B"][0], pc.conns["S"][0]
        return pc.conns["A"][i], pc.conns["B"][i], pc.conns["S"][0]

    def _bit_fam(self, pc: Cell, i: int):
        """(family, inputs) of output bit i.  A mux bit with exactly one constant data input
        is a gate:  s?1:a = s|a,  s?a:1 = ~s|a,  s?0:a = ~s&a,  s?a:0 = s&a  (vector-wise
        `opt_expr -mux_bool` misses these when only some bits are constant)."""
        if pc.type in MUXES:
            a, b, sl = self._mux_bits(pc, i)
            ca, cb = a in ("0", "1"), b in ("0", "1")
            if ca != cb and isinstance(sl, int):
                v = b if cb else a
                other = a if cb else b
                return ("OR" if v == "1" else "AND"), [sl, other]
            return None, None
        f = self._family(pc)
        return f, (self._fam_inputs(pc, i) if f else None)

    def _fam_inputs(self, pc: Cell, i: int) -> list:
        if pc.type in REDUCE:
            return list(pc.conns.get("A", []))
        if pc.type in GATE2 or pc.type in ("$logic_and", "$logic_or"):
            return [pc.conns["A"][0], pc.conns["B"][0]]
        n = len(pc.conns.get("Y", []))
        sa, sb = bool(pc.p("A_SIGNED")), bool(pc.p("B_SIGNED"))
        return [self.ext(pc.conns.get("A", []), n, sa)[i], self.ext(pc.conns.get("B", []), n, sb)[i]]

    def _inv_input(self, c: Cell, i: int):
        """Input bit of an inverter-like cell ($not, $_NOT_, 1-bit $logic_not), else None."""
        t = c.type
        if t == "$not":
            return self.ext(c.conns.get("A", []), len(c.conns.get("Y", [])), bool(c.p("A_SIGNED")))[i]
        if t == "$_NOT_" or (t == "$logic_not" and len(c.conns.get("A", [])) == 1):
            return c.conns["A"][0]
        return None

    def _leaves(self, bit, fam, acc, merged, budget, depth=0, drop=frozenset(), cg_ok=True, inv=False):
        """Collect the leaf nodes of an associative tree rooted at `bit` (AIG-style view).

        * inverters are free (absorbed into NAND/NOR/AOI cells): the walk looks through them,
          tracking polarity - by De Morgan NOT(AND(x,y)) is an OR node of complemented inputs;
        * same-family producers with fan-out 1 are absorbed (re-balancing);
        * same-family producers with small fan-out are *duplicated* into the tree
          (timing-driven synthesis duplicates prefix-chain logic, e.g. `found |= x[i]`);
        * opposite AND/OR producers are merged as complex gates (AOI/OAI), applying the
          absorption law  p | (q & ~p) = p | q  (and its dual) - the typical
          `if (!found && x) found = 1;` loop pattern collapses to an OR prefix.
        """
        if not isinstance(bit, int) or bit in drop:     # absorption law holds in both polarities
            return
        drv = self.driver.get(bit)
        if drv is not None and depth < 64 and budget[0] > 0:
            pc = self.nl.cells[drv[0]]
            small_fo = bit not in self.po_bits and len(self.sinks.get(bit, ())) <= self.dup_max
            if self.balance and small_fo:
                a = self._inv_input(pc, drv[2])
                if isinstance(a, int):
                    self._leaves(a, fam, acc, merged, budget, depth + 1, drop, cg_ok, not inv)
                    return
            ab = self.absorbed.get(bit)
            pf, pins = self._bit_fam(pc, drv[2])
            if inv and pf in ("AND", "OR"):
                pf = "OR" if pf == "AND" else "AND"      # NOT(AND) == OR of complements
                ab = None
            if pf == fam and (ab == fam or (self.dup_chains and small_fo)):
                if ab == fam:
                    merged.add(pc.idx)
                budget[0] -= 1
                ins = pins
                comp = self._complements(ins) if (fam in ("AND", "OR") and len(ins) == 2
                                                  and pc.type not in MUXES) else None
                for b in ins:
                    d2 = drop
                    if comp:
                        d2 = drop | comp.get(b, frozenset())
                    self._leaves(b, fam, acc, merged, budget, depth + 1, d2, cg_ok, inv)
                return
            if pf in ("AND", "OR") and pf != fam and (ab == "AO" or (self.complex_gates and self.dup_chains
                                                                       and small_fo)):
                if ab == "AO":
                    merged.add(pc.idx)
                budget[0] -= 1
                sub = []
                # an AND-OR pair maps onto one complex gate: discount every other level
                for b in pins:
                    self._leaves(b, pf, sub, merged, budget, depth + 1, drop, not cg_ok, inv)
                sub = list(dict.fromkeys(sub))
                if len(sub) == 1:
                    acc.append(sub[0])
                elif sub:
                    g = self.t.and_tree
                    t = self.vnode(TREE, g)
                    for u in sub:
                        self.edge(u, t, 0.0, 0.0, pc.idx, "complex gate (AOI/OAI)")
                    if cg_ok:
                        v = self.vnode()
                        self.edge(t, v, self.cg_factor * g - g, 0.0, pc.idx, "complex gate (AOI/OAI)")
                        acc.append(v)
                    else:
                        acc.append(t)
                return
        v = self.node(bit)
        if v is not None:
            acc.append(v)

    def _complements(self, ins) -> dict:
        """For a 2-input AND/OR node (p, q): leaves to drop when descending into q
        (the complements of p, absorption law) and vice versa."""
        p, q = ins
        out = {}
        if isinstance(p, int) and p in self.compl_bits:
            out[q] = frozenset(self.compl_bits[p])
        if isinstance(q, int) and q in self.compl_bits:
            out[p] = frozenset(self.compl_bits[q])
        return out

    def _fam_delay(self, fam):
        return self.t.g["xor2"] if fam == "XOR" else self.t.and_tree

    def _tree_out(self, c: Cell, leaves, yb, fam, extra=0.0, extra_lv=0, tag=None):
        merged = set()
        acc = []
        budget = [self.tree_budget]
        for b in leaves:
            self._leaves(b, fam, acc, merged, budget)
        if merged:
            self.merged[c.idx] |= merged
        ins = list(dict.fromkeys(acc))
        if not ins:
            return
        k = len(ins)
        tag = tag or (f"{fam}-tree x{k}" + (" (re-balanced chain)" if merged or k > 2 else ""))
        if len(ins) == 1:
            self.drive(ins[0], yb, extra + (self._fam_delay(fam) if k > 1 else 0.0), extra_lv + (1 if k > 1 else 0),
                       c.idx, tag)
            return
        prev = self.g.cur_cls
        if fam == "XOR":
            self.g.cur_cls = XOR
        tnode = self.vnode(TREE, self._fam_delay(fam))
        for u in ins:
            self.edge(u, tnode, 0.0, 0.0, c.idx, tag)
        self.drive(tnode, yb, extra, extra_lv, c.idx, tag)
        self.g.cur_cls = prev

    def _bitwise(self, c: Cell):
        fam = FAMILY[c.type]
        y = c.conns.get("Y", [])
        n = len(y)
        a = self.ext(c.conns.get("A", []), n, bool(c.p("A_SIGNED")))
        b = self.ext(c.conns.get("B", []), n, bool(c.p("B_SIGNED")))
        gd = {"AND": self.t.g["and2"], "OR": self.t.g["or2"], "XOR": self.t.g["xor2"]}[fam]
        for i, yb in enumerate(y):
            if yb in self.absorbed:
                continue
            if self.balance:
                self._tree_out(c, [a[i], b[i]], yb, fam)
            else:
                self.drive(self.node(a[i]), yb, gd, 1, c.idx, c.type[1:])
                self.drive(self.node(b[i]), yb, gd, 1, c.idx, c.type[1:])

    def _gate2(self, c: Cell):
        fam = FAMILY[c.type]
        yb = c.conns["Y"][0]
        if yb in self.absorbed:
            return
        if self.balance:
            self._tree_out(c, [c.conns["A"][0], c.conns["B"][0]], yb, fam)
        else:
            gd = {"AND": self.t.g["and2"], "OR": self.t.g["or2"], "XOR": self.t.g["xor2"]}[fam]
            self._gate(c, gd, 1, fam.lower() + "2", ("A", "B"))

    def _reduce(self, c: Cell):
        fam = FAMILY[c.type]
        y = c.conns.get("Y", [])
        if not y or y[0] in self.absorbed:
            return
        self._tree_out(c, c.conns.get("A", []), y[0], fam, tag=f"{c.type[1:]} x{len(c.conns.get('A', []))}")

    def _logic_not(self, c: Cell):
        y = c.conns.get("Y", [])
        if y:
            self._tree_out(c, c.conns.get("A", []), y[0], "OR", extra=self.t.g["inv"], extra_lv=1,
                           tag=f"logic_not x{len(c.conns.get('A', []))}")

    def _logic_bin(self, c: Cell):
        y = c.conns.get("Y", [])
        if not y:
            return
        fam = self._family(c)
        if fam and self.balance:          # 1-bit operands: plain AND/OR gate
            if y[0] not in self.absorbed:
                self._tree_out(c, [c.conns["A"][0], c.conns["B"][0]], y[0], fam)
            return
        d = self.t.g["and2"] if c.type == "$logic_and" else self.t.g["or2"]
        for port in ("A", "B"):
            bits = [b for b in c.conns.get(port, []) if isinstance(b, int)]
            if not bits:
                continue
            if len(bits) == 1:
                self.drive(self.node(bits[0]), y[0], d, 1, c.idx, c.type[1:])
            else:
                t = self.vnode(TREE, self.t.and_tree)
                for b in bits:
                    self.edge(self.node(b), t, 0.0, 0.0, c.idx, c.type[1:])
                self.drive(t, y[0], d, 1, c.idx, c.type[1:])

    # ----------------------------------------------------------- compare
    def _eq(self, c: Cell):
        y = c.conns.get("Y", [])
        if not y:
            return
        n = max(len(c.conns.get("A", [])), len(c.conns.get("B", [])))
        signed = bool(c.p("A_SIGNED")) and bool(c.p("B_SIGNED"))
        a = self.ext(c.conns.get("A", []), n, signed)
        b = self.ext(c.conns.get("B", []), n, signed)
        tnode = self.vnode(TREE, self.t.and_tree)
        k = 0
        for i in range(n):
            na, nb = self.node(a[i]), self.node(b[i])
            if na is None and nb is None:
                continue
            k += 1
            if na is None or nb is None:   # compare against constant: literal
                self.edge(na if na is not None else nb, tnode, 0.0, 0.0, c.idx, f"{c.type[1:]} {n}b")
            else:
                x = self.vnode()
                self.edge(na, x, self.t.g["xnor2"], 1, c.idx, f"{c.type[1:]} {n}b")
                self.edge(nb, x, self.t.g["xnor2"], 1, c.idx, f"{c.type[1:]} {n}b")
                self.edge(x, tnode, 0.0, 0.0, c.idx, f"{c.type[1:]} {n}b")
        if k:
            self.drive(tnode, y[0], 0.0, 0, c.idx, f"{c.type[1:]} {n}b")

    def _cmp(self, c: Cell):
        y = c.conns.get("Y", [])
        if not y:
            return
        a, b = c.conns.get("A", []), c.conns.get("B", [])
        n = max(len(a), len(b))
        const_b = const_value(b) is not None or const_value(a) is not None
        if const_b:
            d, lv = clog2(n) * self.t.and_tree + self.t.g["inv"], clog2(n) + 1
        else:
            d, lv = self.carry_bit(n - 1)
        d *= self.t.override_factor("cmp", n, d)
        h = self.hub(list(a) + list(b), c.idx, f"compare {n}b")
        self.drive(h, y[0], d, lv, c.idx, f"compare {n}b ({c.type[1:]})")

    # -------------------------------------------------------- arithmetic
    def _adder(self, c: Cell, a, b, n, ci_bits, invert_b, ys, cos, xs, name):
        """Common carry-propagate adder model (Y = A + B' + CI, B' = ~B if invert_b)."""
        g = self.t.g
        mask = (1 << n) - 1
        ka, kb = const_value(a), const_value(b)
        cic = const_value(ci_bits) if ci_bits else 0
        K = None
        if ka is not None and kb is None:
            K, var = ka & mask, b
        elif kb is not None and ka is None:
            K, var = ((~kb) & mask) if invert_b else (kb & mask), a
        ci_var = [x for x in (ci_bits or []) if isinstance(x, int)]
        cols = [[a[i], b[i]] for i in range(n)]
        if K is not None and invert_b is not None:
            tag = f"{name} {n}b (const operand)"
            pref = self.prefix_nodes([cols[i] + (ci_var if i == 0 else []) for i in range(n)], c.idx, tag)
            lev = const_add_levels(K, n, cic)
            at = self.t.and_tree
            for i, yb in enumerate(ys[:n]):
                cl = lev[i]
                if cl is None:     # constant carry: sum bit is x_i or ~x_i
                    self.drive(self.node(var[i]), yb, 0.0, 0, c.idx, tag)
                else:
                    self.drive(pref[i], yb, cl * at + g["xor2"], cl + 1, c.idx, tag)
            for i, cb in enumerate(cos[:n]):
                cl = lev[i + 1]
                if cl is None:
                    continue
                self.drive(pref[i], cb, cl * at, cl, c.idx, tag + " carry")
        else:
            tag = f"{name} {n}b"
            pref = self.prefix_nodes(cols, c.idx, tag)
            f = self.t.override_factor("add", n, self.adder_bit(n - 1)[0])
            extra = g["inv"] if invert_b is None else 0.0   # variable B inversion (BI)
            for i, yb in enumerate(ys[:n]):
                d, lv = self.adder_bit(i)
                self.drive(pref[i], yb, d * f + extra, lv, c.idx, tag)
            for i, cb in enumerate(cos[:n]):
                d, lv = self.carry_bit(i)
                self.drive(pref[i], cb, d * f + extra, lv, c.idx, tag + " carry")
            # carry-in enters the prefix tree directly (no propagate/generate stage)
            for cb in ci_var:
                cn = self.node(cb)
                for i, yb in enumerate(ys[:n]):
                    lv = clog2(i + 1)
                    self.drive(cn, yb, (lv * self.t.pcell + g["xor2"]) * f, lv + 1, c.idx, tag + " carry-in")
                for i, ob in enumerate(cos[:n]):
                    lv = clog2(i + 2)
                    self.drive(cn, ob, lv * self.t.pcell * f, lv, c.idx, tag + " carry-in")
        for i, xb in enumerate(xs[:n]):
            self.drive(self.node(a[i]), xb, g["xor2"], 1, c.idx, f"{name} {n}b xor")
            self.drive(self.node(b[i]), xb, g["xor2"], 1, c.idx, f"{name} {n}b xor")

    def _addsub(self, c: Cell):
        y = c.conns.get("Y", [])
        n = len(y)
        a = self.ext(c.conns.get("A", []), n, bool(c.p("A_SIGNED")))
        b = self.ext(c.conns.get("B", []), n, bool(c.p("B_SIGNED")))
        sub = c.type == "$sub"
        self._adder(c, a, b, n, ["1"] if sub else ["0"], sub, y, [], [], "sub" if sub else "add")

    def _neg(self, c: Cell):
        y = c.conns.get("Y", [])
        n = len(y)
        a = self.ext(c.conns.get("A", []), n, bool(c.p("A_SIGNED")))
        self._adder(c, ["0"] * n, a, n, ["1"], True, y, [], [], "neg")

    def _alu(self, c: Cell):
        n = c.p("Y_WIDTH", len(c.conns.get("Y", [])))
        a = self.ext(c.conns.get("A", []), n, bool(c.p("A_SIGNED")))
        b = self.ext(c.conns.get("B", []), n, bool(c.p("B_SIGNED")))
        ci = list(c.conns.get("CI", ["0"]))
        biv = const_value(c.conns.get("BI", ["0"]))
        inv = None if biv is None else bool(biv)
        self._adder(c, a, b, n, ci, inv, c.conns.get("Y", []), c.conns.get("CO", []), c.conns.get("X", []), "alu")

    def _product_rows(self, abits, bbits):
        """-> (rows, row_step, pp_delay, pp_levels, description, input_fanout_delay)"""
        g = self.t.g
        ca, cb = const_value(abits), const_value(bbits)
        wa, wb = len(abits), len(bbits)
        if ca is not None or cb is not None:
            k = csd_nonzeros(ca if ca is not None else cb)
            return k, 1, (g["inv"] if k > 1 else 0.0), (1 if k > 1 else 0), f"const-mult CSD({k})", 0.0
        m = min(wa, wb)
        arch = str(self.t.arch.get("multiplier", "booth"))
        if arch == "booth" and m >= int(self.t.arch.get("booth_min_width", 8)):
            rows = (m + 2) // 2
            fo = self.t.load_delay(max(wa, wb))
            return rows, 2, g["xor2"] + g["mux2"], 2, f"booth{wa}x{wb}", fo
        fo = self.t.load_delay(m)
        return m, 1, g["and2"], 1, f"array{wa}x{wb}", fo

    def _macc_terms(self, c: Cell):
        """-> (products [(abits,bbits)], addends [bits])"""
        if c.type == "$mul":
            n = c.p("Y_WIDTH")
            sa, sb = bool(c.p("A_SIGNED")), bool(c.p("B_SIGNED"))
            return [(c.conns.get("A", []), c.conns.get("B", []), sa and sb)], []
        np_ = c.p("NPRODUCTS")
        na = c.p("NADDENDS")
        aw = param_fields(c.raw.get("A_WIDTHS", "0"), np_, 16) if np_ else []
        bw = param_fields(c.raw.get("B_WIDTHS", "0"), np_, 16) if np_ else []
        cw = param_fields(c.raw.get("C_WIDTHS", "0"), na, 16) if na else []
        A, B, C = c.conns.get("A", []), c.conns.get("B", []), c.conns.get("C", [])
        prods, adds = [], []
        ai = bi = 0
        for k in range(np_):
            prods.append((A[ai:ai + aw[k]], B[bi:bi + bw[k]], bool(param_bit(c.raw.get("A_SIGNED", "0"), k))))
            ai += aw[k]
            bi += bw[k]
        ci = 0
        for k in range(na):
            adds.append((C[ci:ci + cw[k]], bool(param_bit(c.raw.get("C_SIGNED", "0"), k))))
            ci += cw[k]
        return prods, adds

    def _macc(self, c: Cell):
        y = c.conns.get("Y", [])
        n = len(y)
        prods, adds = self._macc_terms(c)
        g = self.t.g
        heights = [0] * n
        prod_cols = [[] for _ in range(n)]
        add_cols = [[] for _ in range(n)]
        pp_d, pp_lv, desc, fo_d = 0.0, 0, [], 0.0
        maxw = 1
        for abits, bbits, signed in prods:
            rows, step, d, lv, ds, fo = self._product_rows(abits, bbits)
            desc.append(ds)
            pp_d, pp_lv, fo_d = max(pp_d, d), max(pp_lv, lv), max(fo_d, fo)
            maxw = max(maxw, len(abits), len(bbits))
            for i in range(n):
                heights[i] += min(rows, i // step + 1)
            for j, bit in enumerate(abits):
                if j < n and isinstance(bit, int):
                    prod_cols[j].append(bit)
            for j, bit in enumerate(bbits):
                if j < n and isinstance(bit, int):
                    prod_cols[j].append(bit)
        for bits, signed in adds:
            const = const_value(bits) is not None
            if const and const_value(bits) == 0:
                continue
            for i in range(n):
                if i < len(bits) or signed:
                    heights[i] += 1
            for j, bit in enumerate(bits[:n]):
                if isinstance(bit, int):
                    add_cols[j].append(bit)
        nadd = sum(1 for bits, _ in adds if const_value(bits) != 0)
        desc.append(f"+{nadd} addend(s)" if nadd else "")
        tag = f"macc {' '.join(d for d in desc if d)} -> {n}b"
        op = "mul" if prods else "add"
        hmax = 0
        rows_total = max(heights) if heights else 0
        const_only = all(const_value(a) is not None or const_value(b) is not None for a, b, _ in prods)
        msb_d = 0.0
        delays = []
        for i in range(n):
            hmax = max(hmax, heights[i])
            lvl = csa_levels(hmax)
            cpa_d, cpa_lv = self.adder_bit(i) if rows_total >= 2 else (0.0, 0)
            tree_d = lvl * g["fa_sum"]
            delays.append((tree_d + cpa_d, lvl * 2 + cpa_lv))
        msb_d = delays[-1][0] + (pp_d + fo_d if prods else 0.0) if delays else 0.0
        f = self.t.override_factor(op, maxw if prods else n, msb_d)
        pp = self.prefix_nodes(prod_cols, c.idx, tag) if prods else [None] * n
        pa = self.prefix_nodes(add_cols, c.idx, tag) if any(add_cols) else [None] * n
        for i, yb in enumerate(y):
            d, lv = delays[i]
            if pp[i] is not None:
                self.drive(pp[i], yb, (d + pp_d + fo_d) * f, lv + pp_lv, c.idx, tag)
            if pa[i] is not None:
                self.drive(pa[i], yb, d * f, lv, c.idx, tag)
        if not const_only and prods:
            self.stats["_multipliers"] += 1

    def _divmod(self, c: Cell):
        y = c.conns.get("Y", [])
        a, b = c.conns.get("A", []), c.conns.get("B", [])
        n, m = len(a), len(b)
        cb = const_value(b)
        g = self.t.g
        if cb is not None:
            if cb > 0 and (cb & (cb - 1)) == 0:
                d, lv, tag = (0.0, 0, f"{c.type[1:]} by 2^k (wire)")
                if c.p("A_SIGNED"):
                    d, lv = self.adder_bit(n - 1, True)
                h = self.hub(a, c.idx, tag)
                for yb in y:
                    self.drive(h, yb, d, lv, c.idx, tag)
                return
            # constant divisor: multiply by reciprocal (CSD) + correction adder
            rows = max(1, (n + 1) // 2)
            d = csa_levels(rows) * g["fa_sum"] + self.adder_bit(2 * n - 1)[0] + self.adder_bit(n - 1, True)[0]
            lv = csa_levels(rows) * 2 + clog2(2 * n) + clog2(n) + 4
            tag = f"{c.type[1:]} {n}b by const {cb} (reciprocal mult)"
            d *= self.t.override_factor("div", n, d)
            h = self.hub(a, c.idx, tag)
            for yb in y:
                self.drive(h, yb, d, lv, c.idx, tag)
            self.warnings.append(f"constant division in {c.pretty_name}: modelled as reciprocal multiply (approx.)")
            return
        stage_d, stage_lv = self.carry_bit(m)
        stage_d += g["mux2"]
        stage_lv += 1
        tag = f"{c.type[1:]} {n}/{m}b (array, {n} stages)"
        f = self.t.override_factor("div", n, n * stage_d)
        h = self.hub(list(a) + list(b), c.idx, tag)
        for i, yb in enumerate(y):
            stages = n - i if c.type in ("$div", "$divfloor") else n
            stages = max(1, min(n, stages))
            self.drive(h, yb, stages * stage_d * f, stages * stage_lv, c.idx, tag)
        self.stats["_dividers"] += 1

    def _pow(self, c: Cell):
        y = c.conns.get("Y", [])
        a, b = c.conns.get("A", []), c.conns.get("B", [])
        ca = const_value(a)
        if ca is not None and ca > 0 and (ca & (ca - 1)) == 0:
            return self._shift(c, force_type="$shl")
        n = len(y)
        rows, _, pp_d, _, _, _ = self._product_rows([0] * n, [0] * n)
        mul_d = pp_d + csa_levels(rows) * self.t.g["fa_sum"] + self.adder_bit(n - 1)[0]
        k = max(1, len(b))
        tag = f"pow {n}b (approx. {k} multiplies)"
        h = self.hub(list(a) + list(b), c.idx, tag)
        for yb in y:
            self.drive(h, yb, k * mul_d, k * 10, c.idx, tag)
        self.warnings.append(f"$pow in {c.pretty_name}: very coarse model")

    # ------------------------------------------------------------- shifts
    def _shift(self, c: Cell, force_type=None):
        t = force_type or c.type
        y = c.conns.get("Y", [])
        a, b = list(c.conns.get("A", [])), list(c.conns.get("B", []))
        n = len(y)
        bv = const_value(b)
        if bv is not None and force_type is None:
            # constant shift = wiring
            sa = bool(c.p("A_SIGNED"))
            if t in ("$shift", "$shiftx") and c.p("B_SIGNED") and b and b[-1] == "1":
                bv -= 1 << len(b)
            for i, yb in enumerate(y):
                if t in ("$shl", "$sshl"):
                    j = i - bv
                elif t in ("$shr", "$sshr", "$shift", "$shiftx"):
                    j = i + bv
                else:
                    j = i
                if 0 <= j < len(a):
                    src = a[j]
                elif j >= len(a) and t == "$sshr" and sa and a:
                    src = a[-1]
                else:
                    src = "0"
                self.drive(self.node(src), yb, 0.0, 0, c.idx, f"{t[1:]} const (wire)")
            return
        if t == "$shiftx" and len(a) >= 4:
            per = len(a)
            while per % 2 == 0 and a[:per // 2] == a[per // 2:per] and per // 2 >= n:
                per //= 2
                a_eff = a[:per]
            if per < len(a):   # periodic data: index is taken modulo the period (rotation)
                kb = max(1, clog2(per))
                b = b[:kb]
                a = a[:per]
        av = const_value(a)
        if av is not None and force_type is None and t in ("$shl", "$shr", "$sshl", "$sshr", "$shift"):
            # shifting a constant (e.g. one-hot decode `1 << addr`): each output bit is a
            # decode of the shift amount (AND of its literals) ORed over the set bits of A
            nc = sum(1 for x in b if isinstance(x, int))
            ones = max(1, bin(av).count("1"))
            lv = clog2(max(2, nc)) + clog2(ones)
            tag = f"{t[1:]} const<<{nc}b (decoder, {lv} levels)"
            hb = self.hub(b, c.idx, tag)
            for yb in y:
                self.drive(hb, yb, lv * self.t.and_tree, lv, c.idx, tag)
            return
        nc = sum(1 for x in b if isinstance(x, int))
        width = max(len(a), n, 2)
        levels = max(1, min(nc, clog2(width)))
        extra = 1 if nc > clog2(width) else 0
        g = self.t.g
        d_data = (levels + extra) * g["mux2"]
        d_sel = g["mux2_sel"] + (levels + extra - 1) * g["mux2"]
        tag = f"{t[1:]} {len(a)}b by {nc}b ({levels} mux levels)"
        f = self.t.override_factor("shift", width, d_data)
        ha = self.hub(a, c.idx, tag)
        hb = self.hub(b, c.idx, tag)
        for yb in y:
            self.drive(ha, yb, d_data * f, levels + extra, c.idx, tag)
            self.drive(hb, yb, d_sel * f, levels + extra, c.idx, tag)

    # --------------------------------------------------------------- muxes
    def _mux_collect(self, c: Cell, i: int, path: tuple, terms: list, merged: set, depth=0):
        if c.type == "$_MUX_":
            a, b, s = c.conns["A"][0], c.conns["B"][0], c.conns["S"][0]
        else:
            a, b, s = c.conns["A"][i], c.conns["B"][i], c.conns["S"][0]
        sp = path + ((s,) if isinstance(s, int) else ())
        for d in (b, a):
            if isinstance(d, int) and self.absorbed.get(d) == "MUX" and depth < 512:
                ci, port, j = self.driver[d]
                merged.add(ci)
                self._mux_collect(self.nl.cells[ci], j, sp, terms, merged, depth + 1)
            else:
                terms.append((d, sp))

    def _en_node(self, sels: tuple, cell: int, width: int, tag: str):
        key = (sels, cell)
        v = self._en_cache.get(key)
        if v is not None:
            return v
        ins = [self.node(s) for s in sels if isinstance(s, int)]
        if not ins:
            v = None
        elif len(ins) == 1:
            v = ins[0]
        else:
            v = self.vnode(TREE, self.t.and_tree)
            for u in ins:
                self.edge(u, v, 0.0, 0.0, cell, tag)
        self._en_cache[key] = v
        return v

    def _mux(self, c: Cell):
        g = self.t.g
        y = c.conns.get("Y", [])
        s = c.conns.get("S", ["0"])[0]
        width = len(y)
        for i, yb in enumerate(y):
            if yb in self.absorbed:
                continue
            a = c.conns["A"][i] if c.type == "$mux" else c.conns["A"][0]
            b = c.conns["B"][i] if c.type == "$mux" else c.conns["B"][0]
            if not isinstance(s, int):
                src = b if s == "1" else a
                self.drive(self.node(src), yb, 0.0, 0, c.idx, "mux (const select)")
                continue
            if self.balance and (a in ("0", "1")) != (b in ("0", "1")):
                fam, ins = self._bit_fam(c, i)
                if fam:
                    self._tree_out(c, ins, yb, fam, tag=f"mux with constant input = {fam.lower()} gate")
                    continue
            if a in ("0", "1") and b in ("0", "1"):      # s ? 1 : 0 = s (or ~s)
                self.drive(self.node(s), yb, 0.0 if b == "1" else g["inv"], 0, c.idx, "mux of constants")
                continue
            if a == b:                 # identical data inputs: wire
                self.drive(self.node(a), yb, 0.0, 0, c.idx, "mux (identical inputs)")
                continue
            if (isinstance(a, int) and b in self.compl_bits.get(a, ())) or                     (isinstance(b, int) and a in self.compl_bits.get(b, ())):
                src = a if isinstance(a, int) and b in self.compl_bits.get(a, ()) else b
                self.drive(self.node(src), yb, g["xor2"], 1, c.idx, "mux of x/~x = XOR")
                self.drive(self.node(s), yb, g["xor2"], 1, c.idx, "mux of x/~x = XOR")
                continue
            chained = self.restructure_mux and any(
                isinstance(d, int) and self.absorbed.get(d) == "MUX" for d in (a, b))
            if not chained:
                self.drive(self.node(a), yb, g["mux2"], 1, c.idx, "mux2")
                self.drive(self.node(b), yb, g["mux2"], 1, c.idx, "mux2")
                self.drive(self.node(s), yb, g["mux2_sel"], 1, c.idx, "mux2 select")
                continue
            terms, merged = [], set()
            self._mux_collect(c, i, (), terms, merged)
            self.merged[c.idx] |= merged
            k = len(terms)
            tag = f"priority-mux x{k} (AND-OR restructured)"
            orn = self.vnode(TREE, self.t.and_tree)
            any_in = False
            sel_load = self.t.load_delay(width)
            for d, sels in terms:
                dn = self.node(d)
                en = self._en_node(sels, c.idx, width, tag)
                if dn is None and en is None:
                    continue
                tn = self.vnode(TREE, self.t.and_tree)
                if dn is not None:
                    self.edge(dn, tn, 0.0, 0.0, c.idx, tag)
                if en is not None:
                    self.edge(en, tn, sel_load, 0.0, c.idx, tag)
                self.edge(tn, orn, 0.0, 0.0, c.idx, tag)
                any_in = True
            if any_in:
                self.drive(orn, yb, 0.0, 0, c.idx, tag)

    def _pmux(self, c: Cell):
        y = c.conns.get("Y", [])
        w = len(y)
        A, B, S = c.conns.get("A", []), c.conns.get("B", []), c.conns.get("S", [])
        ns = len(S)
        tag = f"pmux {ns}-way x{w}b (AND-OR)"
        sel_load = self.t.load_delay(w)
        nors = None
        sbits = [s for s in S if isinstance(s, int)]
        if sbits:
            nors = self.vnode(TREE, self.t.and_tree)
            for s in sbits:
                self.edge(self.node(s), nors, 0.0, 0.0, c.idx, tag)
        for i, yb in enumerate(y):
            orn = self.vnode(TREE, self.t.and_tree)
            for j in range(ns):
                d = B[j * w + i] if j * w + i < len(B) else "0"
                sn, dn = self.node(S[j]), self.node(d)
                if sn is None and dn is None:
                    continue
                tn = self.vnode(TREE, self.t.and_tree)
                if dn is not None:
                    self.edge(dn, tn, 0.0, 0.0, c.idx, tag)
                if sn is not None:
                    self.edge(sn, tn, 0.0, 0.0, c.idx, tag)
                self.edge(tn, orn, 0.0, 0.0, c.idx, tag)
            dn = self.node(A[i]) if i < len(A) else None
            a_const = A[i] if (i < len(A) and not isinstance(A[i], int)) else None
            # default term A & ~|S vanishes when A is 0 or x (full / don't-care case)
            if a_const in ("0", "x", "z"):
                pass
            elif dn is not None or nors is not None:
                tn = self.vnode(TREE, self.t.and_tree)
                if dn is not None:
                    self.edge(dn, tn, 0.0, 0.0, c.idx, tag)
                if nors is not None:
                    self.edge(nors, tn, sel_load + self.t.g["inv"], 1, c.idx, tag)
                self.edge(tn, orn, 0.0, 0.0, c.idx, tag)
            self.drive(orn, yb, 0.0, 0, c.idx, tag)

    def _bmux(self, c: Cell):
        y = c.conns.get("Y", [])
        w = len(y)
        A, S = c.conns.get("A", []), c.conns.get("S", [])
        s = len(S)
        g = self.t.g
        tag = f"bmux {1 << s}:1 x{w}b"
        lv = s
        hs = self.hub(S, c.idx, tag)
        for i, yb in enumerate(y):
            hd = self.hub([A[j * w + i] for j in range(1 << s) if j * w + i < len(A)], c.idx, tag)
            self.drive(hd, yb, lv * g["mux2"], lv, c.idx, tag)
            self.drive(hs, yb, g["mux2_sel"] + (lv - 1) * g["mux2"], lv, c.idx, tag)

    def _demux(self, c: Cell):
        y = c.conns.get("Y", [])
        A, S = c.conns.get("A", []), c.conns.get("S", [])
        w = len(A)
        s = len(S)
        g = self.t.g
        tag = f"demux 1:{1 << s} x{w}b"
        hs = self.hub(S, c.idx, tag)
        dec = clog2(max(2, s)) * self.t.and_tree + g["and2"]
        for j, yb in enumerate(y):
            i = j % max(1, w)
            self.drive(self.node(A[i]) if i < len(A) else None, yb, g["and2"], 1, c.idx, tag)
            self.drive(hs, yb, dec + self.t.load_delay(w), clog2(max(2, s)) + 1, c.idx, tag)

    def _bwmux(self, c: Cell):
        """$bwmux: Y[i] = S[i] ? B[i] : A[i] (bit-wise select); $bweqx: Y[i] = A[i] === B[i]."""
        g = self.t.g
        y = c.conns.get("Y", [])
        for i, yb in enumerate(y):
            if c.type == "$bweqx":
                for p in ("A", "B"):
                    self.drive(self.node(c.conns[p][i]), yb, g["xnor2"], 1, c.idx, "bweqx")
                continue
            s = c.conns["S"][i]
            a, b = c.conns["A"][i], c.conns["B"][i]
            if not isinstance(s, int):
                self.drive(self.node(b if s == "1" else a), yb, 0.0, 0, c.idx, "bwmux (const select)")
                continue
            self.drive(self.node(a), yb, g["mux2"], 1, c.idx, "bwmux")
            self.drive(self.node(b), yb, g["mux2"], 1, c.idx, "bwmux")
            self.drive(self.node(s), yb, g["mux2_sel"], 1, c.idx, "bwmux select")

    def _lut(self, c: Cell):
        y = c.conns.get("Y", [])
        a = c.conns.get("A", [])
        k = len(a)
        if c.type == "$lut":
            d, lv = k * self.t.g["mux2"], k
        else:
            d, lv = (clog2(max(2, k)) + clog2(max(2, c.p("DEPTH", 2)))) * self.t.and_tree, clog2(max(2, k)) + 2
        h = self.hub(a, c.idx, c.type[1:])
        for yb in y:
            self.drive(h, yb, d, lv, c.idx, f"{c.type[1:]} {k}-in")

    def _fa(self, c: Cell):
        g = self.t.g
        for p in ("A", "B", "C"):
            for i, b in enumerate(c.conns.get(p, [])):
                if i < len(c.conns.get("Y", [])):
                    self.drive(self.node(b), c.conns["Y"][i], g["fa_sum"], 2, c.idx, "full-adder sum")
                if i < len(c.conns.get("X", [])):
                    self.drive(self.node(b), c.conns["X"][i], g["fa_carry"], 2, c.idx, "full-adder carry")

    def _lcu(self, c: Cell):
        P, G, CI = c.conns.get("P", []), c.conns.get("G", []), c.conns.get("CI", [])
        n = len(P)
        cols = [[P[i], G[i]] + (list(CI) if i == 0 else []) for i in range(n)]
        pref = self.prefix_nodes(cols, c.idx, f"lcu {n}b")
        for i, cb in enumerate(c.conns.get("CO", [])):
            lv = clog2(i + 2)
            self.drive(pref[i], cb, lv * self.t.pcell, lv, c.idx, f"lcu {n}b")

    def _aoi(self, c: Cell):
        g = self.t.g
        d = g["aoi21"] if "AOI" in c.type else g["oai21"]
        self._gate(c, d, 1, c.type.strip("$_").lower(), ("A", "B", "C", "D"))

    def _bigmux(self, c: Cell):
        g = self.t.g
        lv = {"$_MUX4_": 2, "$_MUX8_": 3, "$_MUX16_": 4}[c.type]
        y = c.conns["Y"][0]
        for p, bits in c.conns.items():
            if p == "Y":
                continue
            d = g["mux2_sel"] + (lv - 1) * g["mux2"] if p in ("S", "T", "U", "V") else lv * g["mux2"]
            for b in bits:
                self.drive(self.node(b), y, d, lv, c.idx, c.type.strip("$_").lower())

    # ----------------------------------------------------- sequential cells
    def _ff(self, c: Cell, latch=False):
        t = c.type
        g = self.t.g
        fine = t.startswith("$_")
        if fine:
            parts = t.strip("$").split("_")
            code = parts[2] if len(parts) > 2 else "P"
            pol = code[0] if code else "P"
            phase = 0.0 if pol == "P" else 0.5
            ck = c.conns.get("E" if latch else "C", [None])[0]
            en = c.conns.get("E") if not latch else None
            srst = c.conns.get("R") if t.startswith("$_SDFF") else None
        else:
            if latch:
                ck = c.conns.get("EN", [None])[0]
                phase = 0.0 if c.p("EN_POLARITY", 1) else 0.5
                en = None
            else:
                ck = c.conns.get("CLK", [None])[0]
                phase = 0.0 if c.p("CLK_POLARITY", 1) else 0.5
                en = c.conns.get("EN")
            srst = c.conns.get("SRST") if t in ("$sdff", "$sdffe", "$sdffce") else None
        if t in ("$ff", "$_FF_"):
            dom = "$global_clock"
        elif isinstance(ck, int):
            dom = self.nl.bit_name(ck)
            if ck in self.driver:
                dci = self.driver[ck][0]
                if not _is_ff(self.nl.cells[dci].type):
                    self.stats["_gated_or_derived_clock_ffs"] += 1
        else:
            dom = "$const_clock"
        D, Q = c.conns.get("D", []), c.conns.get("Q", [])
        width = len(Q)
        if latch:
            self.stats["_latch_bits"] += width
        else:
            self.stats["_ff_bits"] += width
        seq = self.t.cfg["sequential"]
        en_mux = bool(seq.get("enable_mux", True)) and en is not None and any(isinstance(b, int) for b in en)
        sr_gate = bool(seq.get("sync_reset_gate", True)) and srst is not None and any(isinstance(b, int) for b in srst)
        d_over = (g["mux2"] if en_mux else 0.0) + (g["and2"] if sr_gate else 0.0)
        kind = "latch" if latch else "reg"
        for i, qb in enumerate(Q):
            qn = self.node(qb)
            if qn is not None:
                arr = self.t.clk_to_q + self.t.load_delay(self.fanout.get(qb, 0))
                self.g.starts.append(StartPoint(qn, arr, kind, self.nl.reg_name(qb), self.nl.reg_base(qb),
                                                dom, phase, c.idx))
            if i >= len(D):
                continue
            ep_node = self.vnode()
            tag = "register input" + (" (enable mux)" if en_mux else "") + (" (sync reset)" if sr_gate else "")
            self.edge(self.node(D[i]), ep_node, d_over, (1 if en_mux else 0) + (1 if sr_gate else 0), c.idx, tag)
            if en_mux:
                self.edge(self.node(en[0]), ep_node, g["mux2_sel"] + (g["and2"] if sr_gate else 0.0), 1, c.idx,
                          "register enable")
            if sr_gate:
                self.edge(self.node(srst[0]), ep_node, g["and2"], 1, c.idx, "register sync reset")
            name = self.nl.reg_name(qb) if isinstance(qb, int) else c.pretty_name
            base = self.nl.reg_base(qb) if isinstance(qb, int) else c.pretty_name
            self.g.ends.append(EndPoint(ep_node, kind, name, base, dom, phase, self.t.setup, c.idx, "D"))

    # ------------------------------------------------------------- memory
    def _mem_style(self, c: Cell) -> str:
        style = str(self.t.mem.get("style", "auto"))
        if style in ("flops", "sram"):
            return style
        bits = c.p("SIZE", 1) * c.p("WIDTH", 1)
        return "sram" if bits >= int(self.t.mem.get("sram_min_bits", 4096)) else "flops"

    def _mem(self, c: Cell):
        g = self.t.g
        size, w, ab = max(1, c.p("SIZE", 1)), max(1, c.p("WIDTH", 1)), max(1, c.p("ABITS", 1))
        nrd, nwr = c.p("RD_PORTS", 0), c.p("WR_PORTS", 0)
        style = self._mem_style(c)
        memid = str(c.params.get("MEMID", c.name)).lstrip("\\")
        self.stats["_mem_bits"] += size * w
        mux_d = clog2(size) * g["mux2"]
        mux_lv = clog2(size)
        acc = float(self.t.mem.get("sram_access", 400.0))
        su = float(self.t.mem.get("sram_setup", 100.0))
        st_arr = self.t.clk_to_q
        RA, RD, RCLK, REN = (c.conns.get(k, []) for k in ("RD_ADDR", "RD_DATA", "RD_CLK", "RD_EN"))
        WA, WD, WCLK, WEN = (c.conns.get(k, []) for k in ("WR_ADDR", "WR_DATA", "WR_CLK", "WR_EN"))
        wdom = self.nl.bit_name(WCLK[0]) if WCLK and isinstance(WCLK[0], int) else None
        for p in range(nrd):
            addr = RA[p * ab:(p + 1) * ab]
            data = RD[p * w:(p + 1) * w]
            clocked = param_bit(c.raw.get("RD_CLK_ENABLE", "0"), p) == 1
            tag = f"memory {memid} {size}x{w} ({style}) read"
            if not clocked:
                h = self.hub(addr, c.idx, tag)
                d = acc if style == "sram" else mux_d
                for i, db in enumerate(data):
                    self.drive(h, db, d, mux_lv, c.idx, tag)
                    v = self.node(db)
                    # stored data launched by the write clock, through the read mux
                    if v is not None and nwr:
                        sv = self.vnode()
                        self.g.starts.append(StartPoint(sv, st_arr, "mem", f"{memid}[*][{i}]", memid,
                                                        wdom, 0.0, c.idx))
                        self.drive(sv, db, d, mux_lv, c.idx, tag + " (storage)")
            else:
                ck = RCLK[p] if p < len(RCLK) else None
                dom = self.nl.bit_name(ck) if isinstance(ck, int) else None
                phase = 0.0 if param_bit(c.raw.get("RD_CLK_POLARITY", "1"), p) else 0.5
                for i, db in enumerate(data):
                    v = self.node(db)
                    if v is not None:
                        arr = (acc if style == "sram" else self.t.clk_to_q) + self.t.load_delay(self.fanout.get(db, 0))
                        self.g.starts.append(StartPoint(v, arr, "mem", self.nl.bit_name(db), self.nl.bit_base(db),
                                                        dom, phase, c.idx))
                ins = list(addr) + ([REN[p]] if p < len(REN) else [])
                ep = self.vnode()
                d = 0.0 if style == "sram" else mux_d
                for b in ins:
                    self.edge(self.node(b), ep, d, mux_lv, c.idx, tag + " address")
                self.g.ends.append(EndPoint(ep, "mem", f"{memid}.rd{p}.addr", memid, dom, phase,
                                            su if style == "sram" else self.t.setup, c.idx, "RD_ADDR"))
        for p in range(nwr):
            addr = WA[p * ab:(p + 1) * ab]
            data = WD[p * w:(p + 1) * w]
            en = WEN[p * w:(p + 1) * w]
            ck = WCLK[p] if p < len(WCLK) else None
            dom = self.nl.bit_name(ck) if isinstance(ck, int) else None
            phase = 0.0 if param_bit(c.raw.get("WR_CLK_POLARITY", "1"), p) else 0.5
            tag = f"memory {memid} {size}x{w} ({style}) write"
            ep = self.vnode()
            if style == "sram":
                for b in list(addr) + list(data) + list(en):
                    self.edge(self.node(b), ep, 0.0, 0, c.idx, tag)
                self.g.ends.append(EndPoint(ep, "mem", f"{memid}.wr{p}", memid, dom, phase, su, c.idx, "WR"))
            else:
                dec = clog2(size) * self.t.and_tree + g["and2"]
                for b in addr:
                    self.edge(self.node(b), ep, dec + g["mux2_sel"], clog2(size) + 2, c.idx, tag + " address decode")
                for b in en:
                    self.edge(self.node(b), ep, g["and2"] + g["mux2_sel"], 2, c.idx, tag + " enable")
                for b in data:
                    self.edge(self.node(b), ep, g["mux2"], 1, c.idx, tag + " data")
                self.g.ends.append(EndPoint(ep, "mem", f"{memid}.wr{p}", memid, dom, phase, self.t.setup,
                                            c.idx, "WR"))


_DISPATCH = {
    "$and": Builder._bitwise, "$or": Builder._bitwise, "$xor": Builder._bitwise, "$xnor": Builder._bitwise,
    "$_AND_": Builder._gate2, "$_OR_": Builder._gate2, "$_XOR_": Builder._gate2, "$_XNOR_": Builder._gate2,
    "$reduce_and": Builder._reduce, "$reduce_or": Builder._reduce, "$reduce_bool": Builder._reduce,
    "$reduce_xor": Builder._reduce, "$reduce_xnor": Builder._reduce,
    "$not": Builder._not, "$pos": Builder._wire, "$buf": Builder._wire, "$barrier": Builder._wire,
    "$tribuf": Builder._wire,
    "$neg": Builder._neg, "$logic_not": Builder._logic_not,
    "$logic_and": Builder._logic_bin, "$logic_or": Builder._logic_bin,
    "$eq": Builder._eq, "$ne": Builder._eq, "$eqx": Builder._eq, "$nex": Builder._eq,
    "$lt": Builder._cmp, "$le": Builder._cmp, "$gt": Builder._cmp, "$ge": Builder._cmp,
    "$add": Builder._addsub, "$sub": Builder._addsub, "$alu": Builder._alu,
    "$mul": Builder._macc, "$macc_v2": Builder._macc,
    "$div": Builder._divmod, "$mod": Builder._divmod, "$divfloor": Builder._divmod, "$modfloor": Builder._divmod,
    "$pow": Builder._pow,
    "$shl": Builder._shift, "$shr": Builder._shift, "$sshl": Builder._shift, "$sshr": Builder._shift,
    "$shift": Builder._shift, "$shiftx": Builder._shift,
    "$mux": Builder._mux, "$_MUX_": Builder._mux, "$pmux": Builder._pmux, "$bmux": Builder._bmux,
    "$demux": Builder._demux, "$lut": Builder._lut, "$sop": Builder._lut,
    "$bwmux": Builder._bwmux, "$bweqx": Builder._bwmux,
    "$fa": Builder._fa, "$lcu": Builder._lcu,
    "$_BUF_": lambda s, c: s._gate(c, 0.0, 0, "buf", ("A",)),
    "$_TBUF_": lambda s, c: s._gate(c, s.t.g["buf"], 1, "tbuf", ("A",)),
    "$_NOT_": lambda s, c: s._gate(c, s.t.g["inv"], 1, "inv", ("A",)),
    "$_NAND_": lambda s, c: s._gate(c, s.t.g["nand2"], 1, "nand2", ("A", "B")),
    "$_NOR_": lambda s, c: s._gate(c, s.t.g["nor2"], 1, "nor2", ("A", "B")),
    "$_ANDNOT_": lambda s, c: s._gate(c, s.t.g["and2"], 1, "andnot", ("A", "B")),
    "$_ORNOT_": lambda s, c: s._gate(c, s.t.g["or2"], 1, "ornot", ("A", "B")),
    "$_NMUX_": lambda s, c: (s._gate(c, s.t.g["mux2"], 1, "nmux", ("A", "B")),
                             s._gate(c, s.t.g["mux2_sel"], 1, "nmux select", ("S",))),
    "$_AOI3_": Builder._aoi, "$_OAI3_": Builder._aoi, "$_AOI4_": Builder._aoi, "$_OAI4_": Builder._aoi,
    "$_MUX4_": Builder._bigmux, "$_MUX8_": Builder._bigmux, "$_MUX16_": Builder._bigmux,
}
