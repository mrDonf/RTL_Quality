"""Light-weight representation of a flattened Yosys JSON netlist."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

CONST_BITS = frozenset(("0", "1", "x", "z"))

_SRC_RE = re.compile(r"^(.*):(\d+)(?:\.(\d+))?(?:-(\d+)(?:\.(\d+))?)?$")


def parse_src(src: str | None) -> list[tuple[str, int, int]]:
    """'a.v:12.5-14.20|b.v:3.1-3.9' -> [('a.v', 12, 14), ('b.v', 3, 3)]"""
    out = []
    if not src:
        return out
    for part in str(src).split("|"):
        m = _SRC_RE.match(part.strip())
        if not m:
            continue
        f, l0, l1 = m.group(1), int(m.group(2)), m.group(4)
        out.append((f, l0, int(l1) if l1 else l0))
    return out


_PN_RULES = [
    # $C:/path/file.v:7$shl$8_Y  -> shl@file.v:7
    (re.compile(r"^\$.*?([^/\\$]+\.s?v[h]?):(\d+)\$([A-Za-z_]+)\$\d+(?:_[A-Z]+)?$"), lambda m: f"{m.group(3)}@{m.group(1)}:{m.group(2)}"),
    # $0\norm[31:0] -> norm.next ;  $3\c[0:0] -> c.v3
    (re.compile(r"^\$(\d+)\\([^\[]+)(\[[\d:]+\])?$"), lambda m: f"{m.group(2)}.next" if m.group(1) == "0" else f"{m.group(2)}.v{m.group(1)}"),
    # $auto$alumacc.cc:595:replace_alu$40 -> alu#40
    (re.compile(r"^\$auto\$[A-Za-z_]+\.cc:\d+:(?:replace_)?([A-Za-z_]+)\$(\d+)(?:_[A-Z]+)?$"), lambda m: f"{m.group(1).lower()}#{m.group(2)}"),
    # $procmux$65_Y -> mux#65
    (re.compile(r"^\$proc(mux|dff)\$(\d+)(?:_[A-Z]+)?$"), lambda m: f"{m.group(1)}#{m.group(2)}"),
    # $abc$4525$new_n649 / other $...$id
    (re.compile(r"^\$.*\$([A-Za-z_]+)\$?(\d+)(?:_[A-Z]+)?$"), lambda m: f"{m.group(1)}#{m.group(2)}"),
]


def pretty_net(name: str) -> str:
    """Readable label for Yosys-internal net names."""
    n = name.lstrip("\\")
    if not name.startswith("$"):
        return n
    for rx, fn in _PN_RULES:
        m = rx.match(name)
        if m:
            return "~" + fn(m)
    return "~" + name.split("$")[-1][-32:]


def parse_param(v):
    """Yosys JSON parameters are binary strings (MSB first) or plain strings."""
    if isinstance(v, int):
        return v
    if not isinstance(v, str):
        return v
    if v and all(c in "01" for c in v):
        return int(v, 2)
    if v and all(c in "01xz" for c in v):
        return v
    if v.endswith(" ") and v[:-1] and all(c in "01xz" for c in v[:-1]):
        return v[:-1]  # string parameter that looks binary
    return v


def param_bit(raw, i: int) -> int:
    """bit i (LSB=0) of a raw binary parameter string; x/z -> 0."""
    if isinstance(raw, int):
        return (raw >> i) & 1
    if not isinstance(raw, str) or i >= len(raw):
        return 0
    return 1 if raw[len(raw) - 1 - i] == "1" else 0


def param_fields(raw, n: int, w: int) -> list[int]:
    """Split a packed parameter into n fields of w bits (field 0 at the LSBs)."""
    out = []
    for i in range(n):
        val = 0
        for b in range(w):
            val |= param_bit(raw, i * w + b) << b
        out.append(val)
    return out


@dataclass
class Cell:
    idx: int
    name: str
    type: str
    params: dict
    raw: dict
    attrs: dict
    dirs: dict
    conns: dict
    src: list = field(default_factory=list)

    def p(self, key, default=0):
        v = self.params.get(key, default)
        return v if isinstance(v, int) else default

    def width(self, key):
        return self.p(key, 0)

    @property
    def pretty_name(self) -> str:
        n = self.name
        if n.startswith("$"):
            # $auto$alumacc.cc:427:replace_macc$35 -> keep short
            n = n.split("$")[-1] if "$" in n[1:] else n
            return f"{self.type}#{n}"
        return n.lstrip("\\")


@dataclass
class Port:
    name: str
    direction: str
    bits: list


class Netlist:
    def __init__(self, data: dict, top: str):
        if top not in data.get("modules", {}):
            raise KeyError(f"top module {top} not in netlist")
        m = data["modules"][top]
        self.top = top
        self.ports: dict[str, Port] = {}
        for name, p in m.get("ports", {}).items():
            self.ports[name] = Port(name, p["direction"], list(p["bits"]))
        self.cells: list[Cell] = []
        for i, (name, c) in enumerate(m.get("cells", {}).items()):
            raw = dict(c.get("parameters", {}))
            params = {k: parse_param(v) for k, v in raw.items()}
            attrs = c.get("attributes", {})
            self.cells.append(Cell(i, name, c["type"], params, raw, attrs,
                                   dict(c.get("port_directions", {})),
                                   {k: list(v) for k, v in c.get("connections", {}).items()},
                                   parse_src(attrs.get("src"))))
        self.netnames = m.get("netnames", {})
        self._bitname = self._name_bits()

    # ------------------------------------------------------------------ names
    def _name_bits(self) -> dict:
        best: dict[int, tuple] = {}
        self._reg: dict[int, tuple] = {}     # deepest public name (register declaration scope)
        port_names = set(self.ports)
        for name, nn in self.netnames.items():
            bits = nn.get("bits", [])
            hidden = int(nn.get("hide_name", 0)) == 1 or name.startswith("$")
            attrs = nn.get("attributes", {})
            offset = parse_param(attrs.get("offset", 0)) if "offset" in attrs else 0
            offset = offset if isinstance(offset, int) else 0
            upto = parse_param(attrs.get("upto", 0)) if "upto" in attrs else 0
            upto = upto if isinstance(upto, int) else 0
            w = len(bits)
            clean = pretty_net(name) if name.startswith("$") else name.lstrip("\\")
            for i, b in enumerate(bits):
                if not isinstance(b, int):
                    continue
                idx = (offset + (w - 1 - i)) if upto else (offset + i)
                label = clean if (w == 1 and offset == 0) else f"{clean}[{idx}]"
                # ranking: ports first, then public names, then fewer hierarchy dots, shorter
                rank = (0 if clean in port_names else 1, 1 if hidden else 0,
                        clean.count("."), len(clean))
                cur = best.get(b)
                if cur is None or rank < cur[0]:
                    best[b] = (rank, label, clean, hidden)
                if not hidden:
                    rrank = (-clean.count("."), len(clean))
                    rc = self._reg.get(b)
                    if rc is None or rrank < rc[0]:
                        self._reg[b] = (rrank, label, clean)
        return best

    def bit_name(self, bit) -> str:
        if not isinstance(bit, int):
            return f"1'b{bit}"
        e = self._bitname.get(bit)
        return e[1] if e else f"n{bit}"

    def bit_base(self, bit) -> str:
        """Base signal name of a bit (without index)."""
        if not isinstance(bit, int):
            return "const"
        e = self._bitname.get(bit)
        return e[2] if e else f"n{bit}"

    def name_registers(self, qsrc: dict) -> None:
        """Pick the name of flip-flop output bits from their source location: `qsrc` maps a Q bit
        to the (file, line) of its flip-flop (the always block).  The register is the variable
        assigned in that block, so among the public aliases of the bit the one declared in the
        same file, nearest before that line, wins (a port or `assign` alias of the same bits is
        declared elsewhere); this is also the name synthesis gives the flip-flop instance."""
        if not qsrc:
            return
        best: dict[int, tuple] = {}
        for name, nn in self.netnames.items():
            if int(nn.get("hide_name", 0)) == 1 or name.startswith("$"):
                continue
            bits = nn.get("bits", [])
            if not any(isinstance(b, int) and b in qsrc for b in bits):
                continue
            attrs = nn.get("attributes", {})
            srcs = parse_src(attrs.get("src"))
            if not srcs:
                continue
            f, l0, _ = srcs[0]
            offset = parse_param(attrs.get("offset", 0)) if "offset" in attrs else 0
            offset = offset if isinstance(offset, int) else 0
            upto = parse_param(attrs.get("upto", 0)) if "upto" in attrs else 0
            upto = upto if isinstance(upto, int) else 0
            w = len(bits)
            clean = name.lstrip("\\")
            for i, b in enumerate(bits):
                if not isinstance(b, int) or b not in qsrc:
                    continue
                ff_f, ff_l = qsrc[b]
                same = f == ff_f
                score = (0 if same else 1, 0 if (same and l0 <= ff_l) else 1, (ff_l - l0) if same and l0 <= ff_l else 0,
                         -clean.count("."), len(clean))
                cur = best.get(b)
                if cur is None or score < cur[0]:
                    idx = (offset + (w - 1 - i)) if upto else (offset + i)
                    label = clean if (w == 1 and offset == 0) else f"{clean}[{idx}]"
                    best[b] = (score, label, clean)
        for b, (score, label, clean) in best.items():
            if score[0] == 0:                # only when a declaration in the flip-flop's own file exists
                self._reg[b] = (score, label, clean)

    def reg_name(self, bit) -> str:
        """Name of a register output bit: the deepest public alias, i.e. the variable as declared
        in its own module (port/assign aliases in parent scopes are shallower)."""
        e = self._reg.get(bit) if isinstance(bit, int) else None
        return e[1] if e else self.bit_name(bit)

    def reg_base(self, bit) -> str:
        e = self._reg.get(bit) if isinstance(bit, int) else None
        return e[2] if e else self.bit_base(bit)

    def bit_is_public(self, bit) -> bool:
        e = self._bitname.get(bit) if isinstance(bit, int) else None
        return bool(e) and not e[3]

    def src_files(self) -> list[str]:
        files = []
        for c in self.cells:
            for f, _, _ in c.src:
                if f not in files:
                    files.append(f)
        return files
