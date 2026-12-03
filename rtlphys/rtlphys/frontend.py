"""RTL -> bit-level operator graph (BOG) netlist (Yosys), placeable and timeable.

Yosys elaborates the RTL, runs only technology-independent passes (FSM, datapath extraction,
Booth multipliers, wreduce, constant folding) and lowers everything to simple gates:

  sog   AND/OR/XOR/MUX/NOT          (simple operator graph, default)
  aig   AND + NOT                   (and-inverter graph)
  xag   AND/XOR + NOT
  aimg  AND/MUX + NOT

Every gate is then bound 1:1 to a standard cell of the target library so the placer and the
timer get real footprints, pin capacitances and delay tables (INV/AND2/OR2/XOR2/...,
MUX2 = INV + AO22 when the library has no MUX2); flip-flops go through dfflibmap.  No ABC,
no restructuring, no sizing: no technology mapping in the synthesis sense.  The systematic
difference to a synthesised netlist is removed later by calibration (calibrate.py).

`abc` runs a fast ABC cut mapping instead (no resynthesis), as an optional reference view.
"""
from __future__ import annotations

import functools
import json
import re
import shlex
import subprocess
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .config import Platform, tool_env


@dataclass
class RtlInput:
    files: list[str]
    top: str | None = None
    include_dirs: list[str] = field(default_factory=list)
    defines: dict[str, str] = field(default_factory=dict)
    frontend: str = "auto"      # auto | verilog | slang


def parse_filelist(path: str, depth: int = 0) -> RtlInput:
    """Minimal simulator-style file list: files, -f/-F, +incdir+, +define+, -I, -D, $VAR."""
    import os

    base = Path(path).resolve().parent
    out = RtlInput(files=[])
    if depth > 8:
        raise SystemExit(f"file list nesting too deep: {path}")
    toks = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = re.sub(r"//.*|#.*", "", line).strip()
        if line:
            toks += shlex.split(os.path.expandvars(line))
    it = iter(toks)

    def rel(p):
        q = Path(p)
        return str(q if q.is_absolute() else (base / q).resolve())

    for t in it:
        if t in ("-f", "-F"):
            sub = parse_filelist(rel(next(it)), depth + 1)
            out.files += sub.files
            out.include_dirs += sub.include_dirs
            out.defines.update(sub.defines)
        elif t.startswith("+incdir+"):
            out.include_dirs += [rel(d) for d in t[8:].split("+") if d]
        elif t.startswith("+define+"):
            for d in t[8:].split("+"):
                if d:
                    k, _, v = d.partition("=")
                    out.defines[k] = v
        elif t.startswith("-I"):
            out.include_dirs.append(rel(t[2:] or next(it)))
        elif t.startswith("-D"):
            k, _, v = (t[2:] or next(it)).partition("=")
            out.defines[k] = v
        elif t.startswith(("-", "+")):
            continue          # simulator options we do not need
        else:
            out.files.append(rel(t))
    return out


# --------------------------------------------------------------------------- cell binding
def techmap_verilog(plat: Platform) -> str:
    """Verilog techmap that binds Yosys internal gates 1:1 to library cells."""
    c = plat.raw["pseudo_cells"]

    def inst(kind, conns):
        cell, *pins = c[kind]
        body = ", ".join(f".{p}({s})" for p, s in zip(pins, conns))
        return f"  {cell} _TECHMAP_REPLACE_ ({body});"

    def inst2(kind, name, conns):
        cell, *pins = c[kind]
        body = ", ".join(f".{p}({s})" for p, s in zip(pins, conns))
        return f"  {cell} {name} ({body});"

    m = []
    m.append("(* techmap_celltype = \"$_NOT_\" *)\nmodule _pm_not (input A, output Y);\n"
             + inst("NOT", ["A", "Y"]) + "\nendmodule")
    for yc, k in (("$_AND_", "AND"), ("$_OR_", "OR"), ("$_NAND_", "NAND"), ("$_NOR_", "NOR"),
                  ("$_XOR_", "XOR"), ("$_XNOR_", "XNOR")):
        m.append(f"(* techmap_celltype = \"{yc}\" *)\nmodule _pm_{k.lower()} (input A, B, output Y);\n"
                 + inst(k, ["A", "B", "Y"]) + "\nendmodule")
    # A & ~B and A | ~B
    m.append("(* techmap_celltype = \"$_ANDNOT_\" *)\nmodule _pm_andnot (input A, B, output Y);\n  wire nb;\n"
             + inst2("NOT", "inv", ["B", "nb"]) + "\n" + inst("AND", ["A", "nb", "Y"]) + "\nendmodule")
    m.append("(* techmap_celltype = \"$_ORNOT_\" *)\nmodule _pm_ornot (input A, B, output Y);\n  wire nb;\n"
             + inst2("NOT", "inv", ["B", "nb"]) + "\n" + inst("OR", ["A", "nb", "Y"]) + "\nendmodule")
    # Y = S ? B : A   (without a MUX2 cell: see mux_map_verilog, applied first)
    if "MUX" in c:
        cell, pa, pb, ps, py = c["MUX"]
        m.append("(* techmap_celltype = \"$_MUX_\" *)\nmodule _pm_mux (input A, B, S, output Y);\n"
                 f"  {cell} _TECHMAP_REPLACE_ (.{pa}(A), .{pb}(B), .{ps}(S), .{py}(Y));\nendmodule")
    else:
        m.append("(* techmap_celltype = \"$_MUX_\" *)\nmodule _pm_mux (input A, B, S, output Y);\n  wire ns;\n"
                 + inst2("NOT", "inv", ["S", "ns"]) + "\n" + inst("AO22", ["A", "ns", "B", "S", "Y"])
                 + "\nendmodule")
    return "\n\n".join(m) + "\n"


def mux_map_verilog(plat: Platform) -> str | None:
    """Without a MUX2 cell, $_MUX_ becomes ~S feeding an AO22.  Mapping it first to a generic
    $_NOT_ + the library AO22 lets opt_merge share one inverter per select signal (a synthesised
    netlist would never invert the same select once per bit)."""
    c = plat.raw["pseudo_cells"]
    if "MUX" in c or "AO22" not in c:
        return None
    cell, a1, a2, b1, b2, y = c["AO22"]
    return "\n".join([
        '(* techmap_celltype = "$_MUX_" *)',
        "module _pm_mux_split (input A, B, S, output Y);",
        "  wire ns;",
        "  \\$_NOT_ inv (.A(S), .Y(ns));",
        f"  {cell} _TECHMAP_REPLACE_ (.{a1}(A), .{a2}(ns), .{b1}(B), .{b2}(S), .{y}(Y));",
        "endmodule", ""])


def _q(p) -> str:
    return '"' + str(p) + '"'


def slang_available(yosys: str) -> bool:
    return (Path(yosys).resolve().parent.parent / "share/yosys/plugins/slang.so").exists()


def find_yowasp() -> str | None:
    """YoWASP Yosys (WebAssembly) ships with yosys-slang built in: used to elaborate
    SystemVerilog when the native Yosys has no slang plugin."""
    import os
    import shutil
    cands = [os.environ.get("YOWASP_YOSYS"),
             str(Path(os.environ.get("EDA_HOME", "~/eda")).expanduser() / "dreamplace/venv/bin/yowasp-yosys"),
             shutil.which("yowasp-yosys")]
    return next((c for c in cands if c and Path(c).exists()), None)


def is_sv(rtl: "RtlInput") -> bool:
    return rtl.frontend == "slang" or (
        rtl.frontend == "auto" and any(f.lower().endswith((".sv", ".svh")) for f in rtl.files))


def elaborate_slang(rtl: "RtlInput", out: Path, yowasp: str, timeout: float = 3600,
                    cwd: Path | None = None) -> Path:
    """read_slang in YoWASP Yosys -> flat Verilog with src attributes, for flows that need plain
    Verilog (e.g. a reference synthesis run).  rtlphys itself does not use it: re-parsing that
    Verilog is slow on large designs, so build_netlist runs its script in YoWASP directly."""
    d = " ".join(f"-D {k}={v}" if v else f"-D {k}" for k, v in rtl.defines.items())
    i = " ".join(f"-I {x}" for x in rtl.include_dirs)
    t = f"--top {rtl.top}" if rtl.top else ""
    h = f"hierarchy -check -top {rtl.top}" if rtl.top else "hierarchy -check -auto-top"
    ev = out / "elab.v"
    script = "\n".join([f"read_slang -j 1 {t} {d} {i} " + " ".join(rtl.files),
                        h, "proc", "flatten", "opt_clean",
                        # cells the Verilog writer can only emit as instances of internal cells
                        "bwmuxmap", "bmuxmap", "demuxmap",
                        f"write_verilog -sv {ev}", ""])
    (out / "elab.ys").write_text(script, encoding="utf-8")
    log = out / "elab.log"
    with open(log, "w", encoding="utf-8") as lf:
        r = subprocess.run([yowasp, "-q", "-s", str(out / "elab.ys")], stdout=lf,
                           stderr=subprocess.STDOUT, env=tool_env(), timeout=timeout, cwd=str(cwd or out))
    if r.returncode != 0 or not ev.exists():
        tail = log.read_text(errors="replace").splitlines()[-25:]
        raise RuntimeError("SystemVerilog elaboration (yowasp-yosys read_slang) failed:\n"
                           + "\n".join(tail))
    return ev


MAPPERS = ("sog", "sog_opt", "aig", "xag", "aimg", "abc")


def yosys_script(rtl: RtlInput, plat: Platform, out: Path, mapper: str = "sog",
                 slang_ok: bool = True, elab: Path | None = None, slang_builtin: bool = False) -> str:
    libs = plat.libs()
    seq = plat.seq_libs()
    tie_hi, tie_lo = plat.raw["tie"]["hi"], plat.raw["tie"]["lo"]
    buf = plat.raw["buffer"]
    use_slang = rtl.frontend == "slang" or (
        rtl.frontend == "auto" and slang_ok and any(f.lower().endswith((".sv", ".svh")) for f in rtl.files))
    L = []
    if elab is not None:
        L.append(f"read_verilog -sv {_q(elab)}")
    elif use_slang:
        if not slang_builtin:            # YoWASP Yosys has read_slang built in
            L.append("plugin -i slang")
        d = " ".join(f"-D {k}={v}" if v else f"-D {k}" for k, v in rtl.defines.items())
        i = " ".join(f"-I {x}" for x in rtl.include_dirs)
        t = f"--top {rtl.top}" if rtl.top else ""
        L.append(f"read_slang -j 1 {t} {d} {i} " + " ".join(rtl.files))
    else:
        d = " ".join(f"-D{k}={v}" if v else f"-D{k}" for k, v in rtl.defines.items())
        i = " ".join(f"-I{x}" for x in rtl.include_dirs)
        for f in rtl.files:
            L.append(f"read_verilog -sv {d} {i} {_q(f)}")
    # cells of the library are black boxes for the front-end
    for lib in libs:
        L.append(f"read_liberty -lib -ignore_miss_dir -setattr blackbox {_q(lib)}")
    L.append(f"hierarchy -check -top {rtl.top}" if rtl.top else "hierarchy -check -auto-top")
    # Technology-independent passes only (the coarse/fine part of `synth`, no ABC):
    # FSM extraction, width reduction, Booth multipliers, datapath extraction (alumacc),
    # memories to flops, lowering to $_AND_/$_OR_/$_XOR_/$_MUX_/$_NOT_ gates.  Resource
    # sharing and memory port-priority optimisation are skipped: they cost minutes on large
    # designs and change little for timing estimation.
    # The passes run per module first; the design is flattened once the registers are named.
    L += ["proc", "opt_expr", "opt_clean", "opt -nodffe -nosdff", "fsm", "opt",
          "wreduce", "peepopt", "opt_clean", "booth", "alumacc", "opt",
          "opt_mem", "memory_dff", "memory_collect", "opt_clean",
          "memory_map", "opt -fast", "techmap", "opt -fast",
          # flip-flops and latches take the name of the RTL register they implement, inside
          # their own module and before flattening (u_ctrl.r_cnt[3]$_DFF_PN0_, the way a
          # synthesis flow names them): readable reports, and the key to compare with a full flow
          "rename -wire t:$_*DFF* t:$_*DLATCH* t:$_SR_* %u %u",
          "flatten", "opt -fast",
          # chains of 2-input AND/OR/XOR gates (a && b && c ..., parity, wide compares) become
          # $reduce_* cells and are lowered again as balanced trees: depth log2(n), not n
          "extract_reduce", "techmap", "opt -fast", "opt_clean -purge"]
    # bit-level operator graph (BOG) variant: SOG keeps AND/OR/XOR/MUX/NOT; AIG lowers all
    # combinational gates to AND + NOT; XAG keeps XOR/XNOR; AIMG keeps MUX.
    keep = {"aig": [], "xag": ["$_XOR_", "$_XNOR_"], "aimg": ["$_MUX_"]}.get(mapper)
    if keep is not None:
        sel = "t:$_*" + "".join(f" t:{k}" for k in keep) + (" %u" * (len(keep) - 1)) + (" %d" if keep else "")
        L += [f"select -set rp_aig {sel}", "aigmap @rp_aig", "opt_clean -purge"]
    L.append("tee -q -o " + _q(out / "generic_stat.txt") + " stat")
    # flip-flops
    L.append("dfflibmap " + " ".join(f"-liberty {_q(x)}" for x in seq)
             + " " + " ".join(f"-dont_use {d}" for d in plat.raw.get("dont_use", [])))
    # flip-flops without a register name (rare) get a stable one; the generic and the mapped
    # netlist share these names (see rtlmap.py)
    L.append("select -set rp_ffs c:$* t:$_* %d")
    L.append("rename -enumerate -pattern ff% @rp_ffs")
    if mapper in ("abc", "sog_opt"):
        L.append(f"write_json {_q(out / 'generic.json')}")
    if mapper == "sog_opt":
        # technology-independent restructuring: AIG with structural choices, then mapped back to
        # the generic SOG gate set (unit gates, no Liberty, no sizing).  Removes what only the
        # RTL's way of writing put there (mux chains of if/else, barrel shifters with constant
        # data, unbalanced decoders) and keeps the result a SOG.
        L.append('abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX -script "+strash;dch -f;map"')
        L.append("opt_clean -purge")
    if mapper == "abc":
        # mapping only: structural choices + delay-oriented cut mapping, no fraig/scorr/dc2
        # resynthesis (the default ABC script) -> a few seconds even on large blocks
        dont = " ".join(f"-dont_use {d}" for d in plat.raw.get("dont_use", []))
        L.append("abc -script \"+strash;&get -n;&dch -f;&nf;&put\" "
                 + " ".join(f"-liberty {_q(x)}" for x in libs) + " " + dont)
    else:
        if (out / "mux_split.v").exists():
            L += [f"techmap -map {_q(out / 'mux_split.v')}", "opt_merge", "opt_clean"]
        L.append(f"techmap -map {_q(out / 'pseudo_cells.v')}")
    L.append("opt_clean -purge")
    L.append(f"hilomap -singleton -hicell {tie_hi[0]} {tie_hi[1]} -locell {tie_lo[0]} {tie_lo[1]}")
    L.append("setundef -zero")
    L.append("splitnets -ports -format __")
    L.append(f"insbuf -buf {buf[0]} {buf[1]} {buf[2]}")
    L.append("opt_clean -purge")
    # simple, placer-friendly instance names; the RTL source of each cell is kept in cells.json
    L.append("rename -enumerate -pattern g%")
    L.append("tee -q -o " + _q(out / "stat.txt") + " stat " + " ".join(f"-liberty {_q(x)}" for x in libs))
    L.append(f"write_json {_q(out / 'pseudo.json')}")
    L.append(f"write_verilog -noattr -noexpr -nohex -nodec {_q(out / 'pseudo.v')}")
    return "\n".join(L) + "\n"


@dataclass
class NetlistResult:
    verilog: Path
    top: str
    cells: dict          # instance -> {"type", "src"}
    ports: dict          # port -> direction
    clocks: list[str]    # top-level ports that drive flip-flop clock pins
    area_um2: float
    n_cells: int
    n_ffs: int
    runtime_s: float
    log: Path
    src_map: dict = field(default_factory=dict)   # staged file name -> original path


def stage_sources(rtl: RtlInput, stage: Path) -> tuple[RtlInput, dict]:
    """Copy the RTL into <stage>/ under plain file names and read it from there.  Yosys builds
    automatic object names from the source path, and those names decide the cell order, hence
    the placement: reading by relative name makes the run independent of where the RTL lives
    (a patched copy of the design places like the original).  Returns the staged input and
    staged-name -> original-path."""
    import shutil
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    names, mapping = [], {}
    for k, f in enumerate(rtl.files):
        n = Path(f).name
        if n in mapping:
            n = f"{k}_{n}"
        shutil.copyfile(f, stage / n)
        mapping[n] = str(Path(f).resolve())
        names.append(n)
    inc = list(rtl.include_dirs)
    for f in rtl.files:                       # `include "x.vh"` next to the original file
        d = str(Path(f).resolve().parent)
        if d not in inc:
            inc.append(d)
    return RtlInput(files=names, top=rtl.top, include_dirs=inc, defines=dict(rtl.defines),
                    frontend=rtl.frontend), mapping


def remap_src(src: str, mapping: dict) -> str:
    if not src:
        return src
    f, _, line = src.rpartition(":")
    return f"{mapping.get(f, mapping.get(Path(f).name, f))}:{line}" if f in mapping or Path(f).name in mapping else src


_SRC_RE = re.compile(r"([^|:]+):(\d+)")


@functools.lru_cache(maxsize=None)
def _exists(path: str) -> bool:
    return Path(path).exists()


@functools.lru_cache(maxsize=1 << 16)
def _first_src(src: str) -> str:
    """'techmap.v:3.1-3.9|a.v:12.3-12.40' -> 'a.v:12' (skips Yosys/rtlphys map templates)"""
    for part in (src or "").split("|"):
        m = _SRC_RE.search(part)
        if not m:
            continue
        f = m.group(1)
        if re.match(r"(mnt|home|tmp|usr|opt|root|data)/", f) and _exists("/" + f):
            f = "/" + f          # YoWASP (WASI) paths have no leading slash
        if f.endswith(("pseudo_cells.v", "mux_split.v", "elab.v")) or "/share/yosys/" in f or "/techmap" in f:
            continue
        return f"{f}:{m.group(2)}"
    return ""


def seq_cell_types(plat: Platform) -> set[str]:
    """Names of the sequential cells (flip-flops, latches, clock gates) of the platform."""
    names = set()
    heads = re.compile(r"\n\s*cell\s*\(\s*\"?([\w$]+)\"?\s*\)\s*\{")
    seq = re.compile(r"\n\s*(ff|ff_bank|latch|latch_bank|statetable)\s*\(|clock_gating_integrated_cell")
    for lib in plat.seq_libs():
        text = Path(lib).read_text(errors="replace")
        ms = list(heads.finditer(text))
        for k, m in enumerate(ms):
            body = text[m.end():ms[k + 1].start() if k + 1 < len(ms) else len(text)]
            if seq.search(body):
                names.add(m.group(1))
    return names


def _clock_ports(mod: dict, seq_types: set[str]) -> list[str]:
    """Top ports whose net reaches a sequential cell's clock pin (through buffers/inverters)."""
    port_bits = {}
    for name, p in mod["ports"].items():
        for b in p["bits"]:
            if isinstance(b, int):
                port_bits[b] = name
    clk_pins = {"CLK", "CK", "C", "CLKN", "GCLK", "GATE", "G", "GN"}
    drivers = {}            # bit -> (cell type, inputs)
    for cname, c in mod["cells"].items():
        dirs = c.get("port_directions", {})
        outs = [b for pin, bits in c["connections"].items() if dirs.get(pin) == "output" for b in bits]
        ins = [b for pin, bits in c["connections"].items() if dirs.get(pin) == "input" for b in bits]
        for b in outs:
            drivers[b] = (c["type"], ins)
    found = set()
    for c in mod["cells"].values():
        if c["type"] not in seq_types:
            continue
        for pin, bits in c["connections"].items():
            if pin.upper() not in clk_pins:
                continue
            for b in bits:
                seen = 0
                while isinstance(b, int) and b not in port_bits and b in drivers and seen < 8:
                    t, ins = drivers[b]
                    if len(ins) != 1:
                        break
                    b = ins[0]
                    seen += 1
                if b in port_bits:
                    found.add(port_bits[b])
    return sorted(found)


def _inherit_src(mod: dict, cells: dict, rounds: int = 1000) -> None:
    """Cells added by the cell binding (input inverters of ANDNOT/MUX, dfflibmap inverters,
    insbuf buffers) carry no RTL location: give them the location of the logic they feed,
    or failing that of the logic that drives them.  After ABC no cell has a location, and this
    attributes each gate to the nearest register (or output) it feeds."""
    drv, sinks = {}, defaultdict(list)
    for n, c in mod["cells"].items():
        dirs = c.get("port_directions", {})
        for pin, bits in c["connections"].items():
            for b in bits:
                if not isinstance(b, int):
                    continue
                if dirs.get(pin) == "output":
                    drv[b] = n
                else:
                    sinks[b].append(n)
    outs = {n: [b for pin, bits in c["connections"].items()
                if c.get("port_directions", {}).get(pin) == "output" for b in bits if isinstance(b, int)]
            for n, c in mod["cells"].items()}
    ins = {n: [b for pin, bits in c["connections"].items()
               if c.get("port_directions", {}).get(pin) != "output" for b in bits if isinstance(b, int)]
           for n, c in mod["cells"].items()}
    for _ in range(rounds):
        changed = False
        for n, info in cells.items():
            if info["src"]:
                continue
            cand = [cells[s]["src"] for b in outs.get(n, []) for s in sinks.get(b, []) if cells[s]["src"]]
            if not cand:
                cand = [cells[drv[b]]["src"] for b in ins.get(n, []) if b in drv and cells[drv[b]]["src"]]
            if cand:
                info["src"] = cand[0]
                changed = True
        if not changed:
            break


def build_netlist(rtl: RtlInput, plat: Platform, out: Path, yosys: str,
                  mapper: str = "sog", timeout: float = 3600) -> NetlistResult:
    mapper = {"pseudo": "sog"}.get(mapper, mapper)
    if mapper not in MAPPERS:
        raise ValueError(f"unknown netlist view '{mapper}' ({', '.join(MAPPERS)})")
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / "pseudo_cells.v").write_text(techmap_verilog(plat), encoding="utf-8")
    mm = mux_map_verilog(plat)
    if mm:
        (out / "mux_split.v").write_text(mm, encoding="utf-8")
    elif (out / "mux_split.v").exists():
        (out / "mux_split.v").unlink()
    t0 = time.perf_counter()
    stage = out / "src"
    srtl, src_map = stage_sources(rtl, stage)
    slang_ok = slang_available(yosys)
    exe, builtin = yosys, False
    if is_sv(srtl) and not slang_ok:
        # SystemVerilog without the slang plugin: run the whole script in YoWASP Yosys, which has
        # read_slang built in.  (Writing the elaborated design out as Verilog and reading it back
        # in the native Yosys is not an option: that re-parse can take many minutes on large
        # designs, e.g. > 10 min for a 460k-cell DDR4 controller.)
        yw = find_yowasp()
        if not yw:
            raise RuntimeError("SystemVerilog needs the yosys-slang plugin or YoWASP Yosys (pip install yowasp-yosys)")
        if str(out).startswith("/tmp/"):
            raise RuntimeError("YoWASP Yosys maps /tmp to a private directory: use an output directory outside /tmp")
        exe, builtin, slang_ok = yw, True, True
    script = yosys_script(srtl, plat, out, mapper, slang_ok, None, slang_builtin=builtin)
    (out / "netlist.ys").write_text(script, encoding="utf-8")
    log = out / "yosys.log"
    with open(log, "w", encoding="utf-8") as lf:
        r = subprocess.run([exe, "-q", "-l", str(log.with_suffix(".full.log")), "-s", str(out / "netlist.ys")],
                           stdout=lf, stderr=subprocess.STDOUT, env=tool_env(), timeout=timeout, cwd=str(stage))
    dt = time.perf_counter() - t0
    if r.returncode != 0:
        tail = log.with_suffix(".full.log").read_text(errors="replace").splitlines()[-25:]
        raise RuntimeError("yosys failed:\n" + "\n".join(tail))

    data = json.loads((out / "pseudo.json").read_text(encoding="utf-8"))
    mods = {k: v for k, v in data["modules"].items() if not v.get("attributes", {}).get("blackbox")}
    top = rtl.top or next(k for k, v in mods.items() if v.get("attributes", {}).get("top"))
    mod = mods[top]
    cells = {n: {"type": c["type"], "src": remap_src(_first_src(c.get("attributes", {}).get("src", "")), src_map)}
             for n, c in mod["cells"].items()}
    _inherit_src(mod, cells)
    ports = {n: p["direction"] for n, p in mod["ports"].items()}
    seq_types = seq_cell_types(plat)
    clocks = _clock_ports(mod, seq_types)
    stat = (out / "stat.txt").read_text(errors="replace")
    m = re.search(r"Chip area for (?:top )?module.*?:\s*([\d.]+)", stat)
    area = float(m.group(1)) if m else 0.0
    n_ff = sum(1 for c in cells.values() if c["type"] in seq_types)
    (out / "cells.json").write_text(json.dumps({"top": top, "cells": cells, "ports": ports,
                                                "clocks": clocks, "src_map": src_map}, indent=0), encoding="utf-8")
    return NetlistResult(out / "pseudo.v", top, cells, ports, clocks, area, len(cells), n_ff, dt, log, src_map)
