"""Map timing paths of a mapped netlist back to RTL lines through the generic (pre-ABC) gate
netlist, which still carries Yosys `src` attributes.

Flip-flops get stable names (ff<N>) before technology mapping, so a path startpoint/endpoint
in the final netlist is the same flip-flop in the generic netlist.  Between the two we take
the longest structural chain of generic gates (unit delay, XOR/MUX weighted) and report the
RTL lines along it, in order.
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from .frontend import _first_src, remap_src

_W = {"$_XOR_": 1.5, "$_XNOR_": 1.5, "$_MUX_": 1.5, "$_NOT_": 0.5}


class GenericGraph:
    def __init__(self, json_path: Path, top: str, src_map: dict | None = None):
        data = json.loads(Path(json_path).read_text(encoding="utf-8"))
        mod = data["modules"][top]
        self.driver = {}                 # bit -> (cell, input bits, weight, src)
        self.ff_out = defaultdict(list)  # ff name -> output bits
        self.ff_in = defaultdict(list)   # ff name -> data input bits
        self.port_bits = {}              # "name[i]" / "name" -> bit
        self.src_count = defaultdict(int)  # RTL line -> generic gates
        for name, p in mod["ports"].items():
            bits = p["bits"]
            for i, b in enumerate(bits):
                self.port_bits[name if len(bits) == 1 else f"{name}[{i}]"] = b
        for cname, c in mod["cells"].items():
            dirs = c.get("port_directions", {})
            ins = [b for pin, bs in c["connections"].items() if dirs.get(pin) != "output"
                   for b in bs if isinstance(b, int)]
            outs = [b for pin, bs in c["connections"].items() if dirs.get(pin) == "output"
                    for b in bs if isinstance(b, int)]
            if c["type"].startswith("$_"):
                src = _first_src(c.get("attributes", {}).get("src", ""))
                if src and src_map:
                    src = remap_src(src, src_map)
                if src:
                    self.src_count[src] += 1
                for o in outs:
                    self.driver[o] = (cname, ins, _W.get(c["type"], 1.0), src)
            else:  # mapped sequential cell (or black box): a timing start/end point
                n = cname.lstrip("\\")
                self.ff_out[n] = outs
                clk = {"CLK", "CK", "C", "CLKN", "GCLK"}
                self.ff_in[n] = [b for pin, bs in c["connections"].items()
                                 if dirs.get(pin) != "output" and pin.upper() not in clk
                                 for b in bs if isinstance(b, int)]
        sys.setrecursionlimit(max(10000, sys.getrecursionlimit()))

    def _bits_of(self, pin: str, start: bool) -> list[int]:
        inst = pin.split("/")[0] if "/" in pin else None
        if inst and inst in self.ff_out:
            return self.ff_out[inst] if start else self.ff_in[inst]
        b = self.port_bits.get(pin) or self.port_bits.get(re.sub(r"__(\d+)__$", r"[\1]", pin))
        return [b] if b is not None else []

    def chain(self, startpoint: str, endpoint: str) -> list[str]:
        """RTL lines along the longest generic-gate chain from startpoint to endpoint."""
        starts = set(self._bits_of(startpoint, True))
        ends = self._bits_of(endpoint, False)
        if not starts or not ends:
            return []
        memo = {}
        NEG = float("-inf")

        def L(b, depth=0):
            if b in memo:
                return memo[b][0]
            if b in starts:
                memo[b] = (0.0, None)
                return 0.0
            d = self.driver.get(b)
            if d is None or depth > 5000:
                memo[b] = (NEG, None)
                return NEG
            memo[b] = (NEG, None)       # cycle guard
            best, arg = NEG, None
            for i in d[1]:
                v = L(i, depth + 1)
                if v > best:
                    best, arg = v, i
            val = best + d[2] if best > NEG else NEG
            memo[b] = (val, arg)
            return val

        end = max(ends, key=lambda b: L(b))
        if L(end) == NEG:
            return []
        lines, b = [], end
        while b is not None and b not in starts:
            d = self.driver.get(b)
            if d is None:
                break
            if d[3] and (not lines or lines[-1] != d[3]):
                lines.append(d[3])
            b = memo.get(b, (None, None))[1]
        lines.reverse()
        out = []
        for x in lines:
            if x not in out:
                out.append(x)
        return out
