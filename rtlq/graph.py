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
CLASSES = ("logic", "xor", "arith", "mult", "mux", "seq")
LOGIC, XOR, ARITH, MULT, MUX, SEQ = range(6)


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

    def add_edge(self, u: int, v: int, d: float, lv: float, cell: int, tag: int) -> None:
        self.e_src.append(u)
        self.e_dst.append(v)
        self.e_d.append(d)
        self.e_lv.append(lv)
        self.e_cell.append(cell)
        self.e_tag.append(tag)
        self.e_cls.append(self.cur_cls)

    def scaled(self, scale: list) -> tuple[list, list]:
        """(edge delays, tree gate delays) multiplied by per-class factors."""
        if all(abs(s - 1.0) < 1e-12 for s in scale):
            return self.e_d, self.tree_g
        return ([d * scale[c] for d, c in zip(self.e_d, self.e_cls)],
                [gd * scale[c] for gd, c in zip(self.tree_g, self.n_cls)])

    @property
    def m(self) -> int:
        return len(self.e_src)
