"""Technology description: per-gate delays supplied by the user (or extracted from a
.lib with ``rtlq techgen``), plus architecture assumptions and timing constraints.

All times are stored internally in picoseconds.
"""

from __future__ import annotations

import copy
import fnmatch
import math
from dataclasses import dataclass
from pathlib import Path

import yaml

TECH_DIR = Path(__file__).parent / "tech"

DEFAULTS: dict = {
    "name": "generic",
    "description": "generic 45nm-class defaults (replace with your library values)",
    "time_unit": "ps",
    "gates": {
        "inv": 12.0, "buf": 28.0, "nand2": 17.0, "nor2": 24.0, "and2": 30.0, "or2": 38.0,
        "xor2": 42.0, "xnor2": 42.0, "aoi21": 30.0, "oai21": 30.0, "mux2": 48.0,
        "mux2_sel": 58.0, "fa_sum": 80.0, "fa_carry": 55.0,
    },
    "load": {"fanout_delay": 4.0, "max_fanout": 8, "buffer_branching": 4},
    "sequential": {"clk_to_q": 90.0, "setup": 40.0, "enable_mux": True, "sync_reset_gate": True},
    "memory": {"style": "auto", "sram_min_bits": 4096, "sram_access": 400.0, "sram_setup": 100.0},
    # instances of modules without a body (macros, SRAMs, hard IP): their inputs are endpoints and
    # their outputs startpoints.  `default` applies to every module, other keys (module name or
    # glob) override it; missing values fall back to sequential setup / clk_to_q.
    "blackbox": {"default": {}},
    "arch": {
        "adder": "prefix", "multiplier": "booth", "booth_min_width": 8,
        # width-proportional (ripple) part of variable carry chains, as a fraction of a full-adder
        # carry per bit (class `carry`): 0 = pure prefix adders
        "adder_ripple_frac": 0.0,
        "mux_chain": "restructure", "balance_chains": True,
    },
    "constraints": {
        "clock_period": 1000.0, "input_delay": 0.0, "output_delay": 0.0,
        "clock_uncertainty": 0.0, "clocks": {}, "io_paths": True,
    },
    "operator_overrides": {},
    # interconnect model (off unless the tech file sets unit_ps > 0): every net gets
    #   unit_ps * h(fan-out) * (design_size / size_ref) ** size_exp
    # with h = sqrt(min(fanout, fanout_cap)) or 1 + log2(...); design_size = bit-level gate count
    # of the design.  Placement spreads the sinks of a net over an area that grows with the
    # fan-out, and the whole layout grows with the design (Rent's rule), so wires lengthen with
    # both.  `class_scale.wire` calibrates it against placed-and-routed results.
    "wire": {"unit_ps": 0.0, "fanout_model": "sqrt", "fanout_cap": 64, "size_ref": 10000.0, "size_exp": 0.5},
    "class_scale": {"logic": 1.0, "xor": 1.0, "arith": 1.0, "mult": 1.0, "mux": 1.0, "seq": 1.0, "wire": 1.0,
                    "load": 1.0, "carry": 1.0},
    "derate": 1.0,
}

_TIME_KEYS = {
    "gates": None,  # all
    "load": ("fanout_delay",),
    "wire": ("unit_ps",),
    "sequential": ("clk_to_q", "setup"),
    "memory": ("sram_access", "sram_setup"),
    "constraints": ("clock_period", "input_delay", "output_delay", "clock_uncertainty"),
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _scale_times(cfg: dict, f: float) -> None:
    for sect, keys in _TIME_KEYS.items():
        d = cfg.get(sect, {})
        for k in list(d):
            if (keys is None or k in keys) and isinstance(d[k], (int, float)) and not isinstance(d[k], bool):
                d[k] = float(d[k]) * f
    clocks = cfg.get("constraints", {}).get("clocks", {}) or {}
    for k in list(clocks):
        clocks[k] = float(clocks[k]) * f
    for mod in (cfg.get("blackbox") or {}).values():
        if isinstance(mod, dict):
            for k in ("setup", "clk_to_out"):
                if isinstance(mod.get(k), (int, float)):
                    mod[k] = float(mod[k]) * f
    for op, tbl in (cfg.get("operator_overrides") or {}).items():
        for w in list(tbl):
            tbl[w] = float(tbl[w]) * f


def clog2(n: int) -> int:
    return 0 if n <= 1 else int(math.ceil(math.log2(n)))


# Dadda/Wallace: max column height that k levels of 3:2 compressors reduce to 2 rows
_DADDA = [2]
while _DADDA[-1] < 1 << 20:
    _DADDA.append(int(_DADDA[-1] * 3 // 2))


def csa_levels(h: int) -> int:
    """Number of 3:2 compressor levels needed to reduce a column of height h to 2."""
    if h <= 2:
        return 0
    for k, d in enumerate(_DADDA):
        if d >= h:
            return k
    return len(_DADDA)


@dataclass
class Tech:
    cfg: dict

    # ---------------------------------------------------------------- loading
    @classmethod
    def load(cls, path_or_name: str | None = None, overrides: dict | None = None) -> "Tech":
        cfg = copy.deepcopy(DEFAULTS)
        if path_or_name:
            p = Path(path_or_name)
            if not p.exists():
                cand = TECH_DIR / f"{path_or_name}.yaml"
                if cand.exists():
                    p = cand
                else:
                    raise FileNotFoundError(
                        f"tech file '{path_or_name}' not found (built-ins: {', '.join(available_techs())})")
            user = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            unit = str(user.get("time_unit", "ps")).lower()
            if unit == "ns":
                _scale_times(user, 1000.0)
            elif unit != "ps":
                raise ValueError(f"unsupported time_unit {unit} (use ps or ns)")
            user["time_unit"] = "ps"
            cfg = _merge(cfg, user)
        if overrides:
            cfg = _merge(cfg, overrides)
        t = cls(cfg)
        t._derive()
        return t

    def _derive(self) -> None:
        dr = float(self.cfg.get("derate", 1.0))
        g = self.cfg["gates"]
        self.g = {k: float(v) * dr for k, v in g.items()}
        gg = self.g
        gg.setdefault("buf", 2 * gg["inv"])
        self.nn = 0.5 * (gg["nand2"] + gg["nor2"])                # inverting 2-input stage
        self.and_tree = 0.5 * (gg["and2"] + self.nn)               # per level of AND/OR tree
        self.pcell = 0.5 * (gg["aoi21"] + gg["oai21"])             # prefix (carry-merge) cell
        self.pg = gg["xor2"]                                       # propagate/generate stage
        ld = self.cfg["load"]
        self.fo_delay = float(ld["fanout_delay"]) * dr
        self.max_fo = max(2, int(ld["max_fanout"]))
        self.branching = max(2, int(ld["buffer_branching"]))
        # keep the fan-out delay of the nets in its own calibration class (`load`)
        self.separate_load = bool(ld.get("separate_class", False))
        s = self.cfg["sequential"]
        self.clk_to_q = float(s["clk_to_q"]) * dr
        self.setup = float(s["setup"]) * dr
        c = self.cfg["constraints"]
        self.period = float(c["clock_period"])
        self.input_delay = float(c["input_delay"])
        self.output_delay = float(c["output_delay"])
        self.uncertainty = float(c["clock_uncertainty"])
        self.io_paths = bool(c.get("io_paths", True))
        self.clock_periods = {k: float(v) for k, v in (c.get("clocks") or {}).items()}
        self.arch = self.cfg["arch"]
        self.mem = self.cfg["memory"]
        cs = self.cfg.get("class_scale") or {}
        from .graph import CLASSES
        self.class_scale_list = [float(cs.get(k, 1.0)) for k in CLASSES]
        self.overrides = {k: {int(w): float(d) for w, d in v.items()}
                          for k, v in (self.cfg.get("operator_overrides") or {}).items()}
        wc = self.cfg.get("wire") or {}
        self.wire_unit = float(wc.get("unit_ps", 0.0) or 0.0) * dr
        self.wire_model = str(wc.get("fanout_model", "sqrt"))
        self.wire_cap = max(1, int(wc.get("fanout_cap", 64)))
        self.wire_ref = float(wc.get("size_ref", 10000.0)) or 10000.0
        self.wire_exp = float(wc.get("size_exp", 0.5))

    # ------------------------------------------------------- interconnect
    def wire_size_factor(self, design_size) -> float:
        """unit_ps * (design_size / size_ref) ** size_exp; 0 without a wire model."""
        if self.wire_unit <= 0:
            return 0.0
        n = float(design_size) if design_size else self.wire_ref
        return self.wire_unit * (max(n, 1.0) / self.wire_ref) ** self.wire_exp

    def wire_fanout_term(self, fanout: int) -> float:
        f = min(max(int(fanout), 1), self.wire_cap)
        if self.wire_model == "log":
            return 1.0 + math.log2(f)
        return math.sqrt(f)

    @property
    def name(self) -> str:
        return str(self.cfg.get("name", "tech"))

    def period_for(self, clock_name: str | None) -> float:
        if clock_name and clock_name in self.clock_periods:
            return self.clock_periods[clock_name]
        return self.period

    def blackbox_timing(self, module: str) -> tuple[float, float]:
        """(input setup, clock-to-output) in ps for instances of a body-less module."""
        bb = self.cfg.get("blackbox") or {}
        d = dict(bb.get("default") or {})
        for k, v in bb.items():
            if k != "default" and isinstance(v, dict) and fnmatch.fnmatchcase(module, str(k)):
                d.update(v)
                break
        setup = float(d["setup"]) if d.get("setup") is not None else self.setup
        cko = float(d["clk_to_out"]) if d.get("clk_to_out") is not None else self.clk_to_q
        return setup, cko

    # ----------------------------------------------------------- load model
    def load_delay(self, fanout: int) -> float:
        """Extra delay at a driver caused by its fan-out (linear load + buffer tree).

        Logical-effort-inspired: delay grows linearly with load up to ``max_fanout``;
        beyond that synthesis inserts a buffer tree whose depth grows with
        log_branching(fanout / max_fanout).
        """
        if fanout <= 1:
            return 0.0
        if fanout <= self.max_fo:
            return self.fo_delay * (fanout - 1)
        stages = int(math.ceil(math.log(fanout / self.max_fo, self.branching) - 1e-9))
        stages = max(1, stages)
        return self.fo_delay * (self.max_fo - 1) * 0.5 + stages * (self.g["buf"] + self.fo_delay * (self.branching - 1))

    # --------------------------------------------------- operator overrides
    def override_factor(self, op: str, width: int, analytic_msb: float) -> float:
        tbl = self.overrides.get(op)
        if not tbl or analytic_msb <= 0:
            return 1.0
        pts = sorted(tbl.items())
        x = math.log2(max(1, width))
        xs = [math.log2(max(1, w)) for w, _ in pts]
        ys = [d for _, d in pts]
        if x <= xs[0]:
            y = ys[0] if len(xs) == 1 else ys[0] + (ys[1] - ys[0]) * (x - xs[0]) / max(1e-9, xs[1] - xs[0])
        elif x >= xs[-1]:
            y = ys[-1] if len(xs) == 1 else ys[-1] + (ys[-1] - ys[-2]) * (x - xs[-1]) / max(1e-9, xs[-1] - xs[-2])
        else:
            for i in range(len(xs) - 1):
                if xs[i] <= x <= xs[i + 1]:
                    y = ys[i] + (ys[i + 1] - ys[i]) * (x - xs[i]) / max(1e-9, xs[i + 1] - xs[i])
                    break
        return max(0.05, y / analytic_msb)

    def summary(self) -> dict:
        return {
            "name": self.name,
            "gates_ps": {k: round(v, 2) for k, v in self.g.items()},
            "clk_to_q": self.clk_to_q, "setup": self.setup,
            "fanout_delay": self.fo_delay, "max_fanout": self.max_fo,
            "clock_period": self.period, "arch": dict(self.arch),
            "class_scale": dict(self.cfg.get("class_scale") or {}),
        }


def available_techs() -> list[str]:
    return sorted(p.stem for p in TECH_DIR.glob("*.yaml"))
