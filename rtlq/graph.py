"""Timing graph data structure.

Nodes are net bits or virtual (model-internal) points.  Two node kinds:

* MAX  - classic STA node:  arr(v) = max_e (arr(u) + d_e)
* TREE - associative reduction (AND/OR/XOR trees, priority-mux OR planes) that a
         timing-driven synthesiser would *re-balance*.  Its arrival is computed with
         arrival-aware Huffman merging (the optimal tree for unequal input arrival
         times, as used in timing-driven decomposition):
             repeatedly combine the two earliest signals: t = max(a, b) + g
"""

from __future__ import annotations

from dataclasses import dataclass, field

MAX = 0
TREE = 1

# delay classes (for per-class calibration factors, see Tech.class_scale)
# `wire` is the interconnect delay of the nets (tech `wire:` model, see Builder.wire_delay) and
# `load` the fan-out (load + buffer tree) delay of the nets when the technology keeps it apart
# (`load.separate_class`); both are kept per edge (`e_w`, `e_l`), apart from the cell delay of the
# edge's own class, so that a calibration can scale them on their own.
# `carry` is the width-proportional (ripple) part of carry chains (tech `arch.adder_ripple_frac`):
# logic synthesis keeps long chained carries partly rippled, which a prefix model alone misses.
CLASSES = ("logic", "xor", "arith", "mult", "mux", "seq", "wire", "load", "carry")
LOGIC, XOR, ARITH, MULT, MUX, SEQ, WIRE, LOAD, CARRY = range(9)


@dataclass
class StartPoint:
    node: int
    arrival: float
    kind: str            # 'reg' | 'input' | 'mem' | 'latch' | 'undriven'
    signal: str          # bit name
    group: str           # signal base name (for grouping / exceptions)
    domain: str | None   # launching clock net name (None for inputs/undriven)
    phase: float = 0.0   # 0.0 = rising edge, 0.5 = falling edge
    cell: int = -1
    wire: float = 0.0    # interconnect delay of the launching net (class `wire`), not in `arrival`
    load: float = 0.0    # fan-out delay of the launching net when kept apart (class `load`)


@dataclass
class EndPoint:
    node: int
    kind: str            # 'reg' | 'output' | 'mem' | 'latch'
    signal: str
    group: str
    domain: str | None   # capturing clock
    phase: float = 0.0
    setup: float = 0.0   # setup (or output delay) to subtract from the capture edge
    cell: int = -1
    pin: str = "D"


@dataclass
class TimingGraph:
    n: int = 0
    kind: list = field(default_factory=list)
    tree_g: list = field(default_factory=list)
    n_cls: list = field(default_factory=list)     # delay class of TREE nodes
    tree_k: list = field(default_factory=list)    # fan-in of one tree level (2-input gates)
    label: list = field(default_factory=list)     # bit name for real nodes, None for virtual
    bit_of: list = field(default_factory=list)    # yosys bit id or -1
    e_src: list = field(default_factory=list)
    e_dst: list = field(default_factory=list)
    e_d: list = field(default_factory=list)
    e_w: list = field(default_factory=list)       # interconnect (wire) delay of the arc, class `wire`
    e_l: list = field(default_factory=list)       # fan-out (load) delay of the arc, class `load`
    e_c: list = field(default_factory=list)       # ripple part of a carry chain, class `carry`
    e_lv: list = field(default_factory=list)      # approx. gate levels of the arc
    e_cell: list = field(default_factory=list)    # cell index or -1
    e_tag: list = field(default_factory=list)     # index into tags (short arc description)
    e_cls: list = field(default_factory=list)     # delay class (CLASSES)
    tags: list = field(default_factory=list)
    _tag_idx: dict = field(default_factory=dict)
    starts: list = field(default_factory=list)
    ends: list = field(default_factory=list)
    cur_cls: int = 0
    default_k: int = 2

    def new_node(self, kind: int = MAX, g: float = 0.0, label: str | None = None, bit: int = -1) -> int:
        self.kind.append(kind)
        self.tree_g.append(g)
        self.n_cls.append(self.cur_cls)
        self.tree_k.append(self.default_k)
        self.label.append(label)
        self.bit_of.append(bit)
        self.n += 1
        return self.n - 1

    def tag(self, s: str) -> int:
        i = self._tag_idx.get(s)
        if i is None:
            i = len(self.tags)
            self.tags.append(s)
            self._tag_idx[s] = i
        return i

    def add_edge(self, u: int, v: int, d: float, lv: float, cell: int, tag: int, w: float = 0.0,
                 load: float = 0.0, carry: float = 0.0) -> None:
        self.e_src.append(u)
        self.e_dst.append(v)
        self.e_d.append(d)
        self.e_w.append(w)
        self.e_l.append(load)
        self.e_c.append(carry)
        self.e_lv.append(lv)
        self.e_cell.append(cell)
        self.e_tag.append(tag)
        self.e_cls.append(self.cur_cls)

    @property
    def has_wire(self) -> bool:
        return any(self.e_w) or any(self.e_l) or any(self.e_c)

    def scaled(self, scale: list) -> tuple[list, list]:
        """(edge delays, tree gate delays) multiplied by per-class factors; the wire part of each
        edge is scaled by the `wire` factor."""
        scale = list(scale) + [1.0] * (len(CLASSES) - len(scale))
        wire = self.has_wire
        if all(abs(s - 1.0) < 1e-12 for s in scale) and not wire:
            return self.e_d, self.tree_g
        sw, sl, sc = scale[WIRE], scale[LOAD], scale[CARRY]
        if wire:
            ed = [d * scale[c] + w * sw + ld * sl + r * sc
                  for d, c, w, ld, r in zip(self.e_d, self.e_cls, self.e_w, self.e_l, self.e_c)]
        else:
            ed = [d * scale[c] for d, c in zip(self.e_d, self.e_cls)]
        return ed, [gd * scale[c] for gd, c in zip(self.tree_g, self.n_cls)]

    @property
    def m(self) -> int:
        return len(self.e_src)
