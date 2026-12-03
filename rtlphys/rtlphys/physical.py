"""Physical steps: auto floorplan (OpenROAD), placement (DREAMPlace, or OpenROAD RePlAce as
fallback), parasitic estimation + STA (OpenROAD/OpenSTA), optional global routing."""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .config import TCL_DIR, PKG_DIR, Platform, Tools, tool_env


@dataclass
class PhysOptions:
    utilization: float = 0.6
    aspect_ratio: float = 1.0
    core_margin_um: float | None = None
    target_density: float | None = None     # default: utilization + 0.1
    placer: str = "dreamplace"              # dreamplace | replace
    io: str = "opt"                         # opt (2 passes) | random
    repair: str = "design"                  # none | design (buffer/size to the platform's slew and
                                            # fanout targets) | timing (+ repair_timing, slower)
    grt: bool = False                       # FastRoute global routing + routed congestion
    wire: str = "placement"                 # placement | grt   (parasitics source)
    npaths: int = 50
    route_bins: int = 0                     # 0 = auto (about 2-4 rows per bin)
    iterations: int = 1000
    seed: int = 1000
    threads: int = 0                        # 0 = the process budget (config.MAX_THREADS)
    mode: str = ""                          # rank | standard | fmax (cli --mode), "" = custom


# ----------------------------------------------------------------------------- helpers
def _tcl_list(items) -> str:
    return "{" + " ".join("{" + str(i) + "}" for i in items) + "}"


def _header(plat: Platform, **kv) -> str:
    lines = [f"set lefs {_tcl_list(plat.lefs)}",
             f"set libs {_tcl_list(plat.libs())}",
             f"set dont_use {_tcl_list(plat.raw.get('dont_use', []))}",
             f"set thread_count {config.MAX_THREADS}",
             f"source {{{TCL_DIR / 'common.tcl'}}}",
             f"set_thread_count {config.MAX_THREADS}"]
    for k, v in kv.items():
        if isinstance(v, (list, tuple)):
            lines.append(f"set {k} {_tcl_list(v)}")
        else:
            lines.append(f"set {k} {{{v}}}")
    return "\n".join(lines) + "\n"


def run_openroad(tools: Tools, script: str, path: Path, timeout: float = 7200) -> tuple[str, float]:
    path = Path(path).resolve()
    path.write_text(script, encoding="utf-8")
    log = path.with_suffix(".log")
    t0 = time.perf_counter()
    with open(log, "w", encoding="utf-8") as lf:
        r = subprocess.run([tools.openroad, "-no_init", "-no_splash", "-exit", str(path)],
                           stdout=lf, stderr=subprocess.STDOUT, env=tool_env(), timeout=timeout,
                           cwd=str(path.parent))
    dt = time.perf_counter() - t0
    text = log.read_text(errors="replace")
    if r.returncode != 0 or re.search(r"^\[ERROR ", text, re.M):
        tail = "\n".join(text.splitlines()[-30:])
        raise RuntimeError(f"OpenROAD failed ({path.name}):\n{tail}")
    return text, dt


def parse_marked(text: str) -> tuple[dict, dict]:
    """@@RP <tag> ... @@RP_END blocks and @@RV key value lines."""
    blocks, values = {}, {}
    cur, buf = None, []
    for line in text.splitlines():
        if line.startswith("@@RP_END"):
            if cur:
                blocks[cur] = "\n".join(buf)
            cur, buf = None, []
        elif line.startswith("@@RP "):
            cur, buf = line[5:].strip(), []
        elif line.startswith("@@RV "):
            k, _, v = line[5:].partition(" ")
            values[k] = v.strip()
        elif cur is not None:
            buf.append(line)
    return blocks, values


def _num(s: str) -> float | None:
    m = re.findall(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s or "")
    return float(m[-1]) if m else None


def timing_summary(blocks: dict, tag: str) -> dict:
    out = {"wns": _num(blocks.get(f"{tag} wns", "")),
           "tns": _num(blocks.get(f"{tag} tns", "")),
           "worst_slack": _num(blocks.get(f"{tag} worst_slack", "")),
           "clocks": {}}
    for line in blocks.get(f"{tag} fmax", "").splitlines():
        m = re.match(r"\s*(\S+)\s+period_min\s*=\s*([-\d.]+)\s+fmax\s*=\s*(\S+)", line)
        if m and not m.group(1).startswith("vclk"):
            fmax = m.group(3)
            out["clocks"][m.group(1)] = {"period_min": float(m.group(2)),
                                         "fmax": float(fmax) if fmax != "inf" else None}
    return out


# ----------------------------------------------------------------------------- LEF / DEF
def routing_capacity(tech_lef: Path, min_layer: str, max_layer: str, adjustment: float) -> dict:
    """Tracks per micron for horizontal and vertical layers between min and max."""
    text = tech_lef.read_text(errors="replace")
    layers = []
    for m in re.finditer(r"^\s*LAYER\s+(\S+)(.*?)^\s*END\s+\1", text, re.S | re.M):
        name, body = m.group(1), m.group(2)
        if not re.search(r"TYPE\s+ROUTING", body):
            continue
        d = re.search(r"DIRECTION\s+(HORIZONTAL|VERTICAL)", body)
        p = re.search(r"\bPITCH\s+([\d.]+)(?:\s+([\d.]+))?", body)
        if d and p:
            pitch = float(p.group(2) if (p.group(2) and d.group(1) == "HORIZONTAL") else p.group(1))
            layers.append((name, d.group(1), pitch))
    names = [l[0] for l in layers]
    i0 = names.index(min_layer) if min_layer in names else 0
    i1 = names.index(max_layer) if max_layer in names else len(names) - 1
    h = v = 0.0
    used = []
    for name, d, pitch in layers[i0:i1 + 1]:
        tracks = (1.0 - adjustment) / pitch
        used.append(name)
        if d == "HORIZONTAL":
            h += tracks
        else:
            v += tracks
    return {"h_per_um": h, "v_per_um": v, "layers": used}


def dreamplace_lefs(plat) -> list[str]:
    """DREAMPlace only places plain CORE / BLOCK macros: CORE TIEHIGH / TIELOW / SPACER /
    ANTENNACELL / WELLTAP cells in the netlist would be rejected.  Give it a copy of the cell
    LEFs with those sub-classes folded into CORE (cached)."""
    from .config import cache_dir
    out = [str(plat.tech_lef)]
    for lef in plat.sc_lefs:
        dst = cache_dir() / "lef" / plat.name / lef.name
        if not dst.exists() or dst.stat().st_mtime < lef.stat().st_mtime:
            dst.parent.mkdir(parents=True, exist_ok=True)
            text = lef.read_text(errors="replace")
            text = re.sub(r"\b(CLASS\s+CORE)\s+(TIEHIGH|TIELOW|SPACER|ANTENNACELL|WELLTAP)\b", r"\1", text)
            dst.write_text(text, encoding="utf-8")
        out.append(str(dst))
    return out


def def_dbu(def_path: Path) -> float:
    with open(def_path, errors="replace") as f:
        for line in f:
            m = re.match(r"\s*UNITS\s+DISTANCE\s+MICRONS\s+(\d+)", line)
            if m:
                return float(m.group(1))
    return 1000.0


def def_components(def_path: Path) -> dict:
    """instance -> (x_um, y_um) from a placed DEF."""
    dbu = def_dbu(def_path)
    out = {}
    text = Path(def_path).read_text(errors="replace")
    m = re.search(r"^COMPONENTS\s+\d+\s*;(.*?)^END COMPONENTS", text, re.S | re.M)
    if not m:
        return out
    # one component per "- name cell ... ;" (DREAMPlace puts "+ PLACED" on its own line)
    for c in re.finditer(r"-\s+(\S+)\s+\S+[^;]*?\+\s+(?:PLACED|FIXED)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)", m.group(1)):
        out[c.group(1).replace("\\", "")] = (int(c.group(2)) / dbu, int(c.group(3)) / dbu)
    return out


# ----------------------------------------------------------------------------- steps
@dataclass
class PhysResult:
    floorplan: dict = field(default_factory=dict)
    timing: dict = field(default_factory=dict)       # tag -> summary
    paths_json: Path | None = None
    paths_nowire_json: Path | None = None
    congestion: dict = field(default_factory=dict)
    grt: dict = field(default_factory=dict)
    final_def: Path | None = None
    runtimes: dict = field(default_factory=dict)
    placer: str = ""


def write_sdc(path: Path, clocks: dict, io_pct: float, unit: str):
    """clocks: port -> period (library time unit)."""
    L = []
    for i, (port, period) in enumerate(clocks.items()):
        name = port if len(clocks) > 1 else "clk"
        L.append(f"create_clock -name {name} -period {period} [get_ports {{{port}}}]")
    if clocks:
        first = next(iter(clocks))
        name = first if len(clocks) > 1 else "clk"
        per = clocks[first]
        L.append(f"set_input_delay {per * io_pct:.4g} -clock {name} "
                 f"[delete_from_list [all_inputs] [get_ports {{{' '.join(clocks)}}}]]")
        L.append(f"set_output_delay {per * io_pct:.4g} -clock {name} [all_outputs]")
    path.write_text("\n".join(L) + "\n", encoding="utf-8")


def floorplan(tools, plat, netlist: Path, top: str, sdc: Path, out: Path, o: PhysOptions) -> dict:
    margin = o.core_margin_um if o.core_margin_um is not None else plat.raw.get("core_margin_um", 1.0)
    tracks = plat.tracks_tcl
    io = plat.raw["io_layers"]
    s = _header(plat) + f"""
rp_load_libs
read_verilog {{{netlist}}}
link_design {top}
read_sdc {{{sdc}}}
initialize_floorplan -utilization {o.utilization * 100:.3f} -aspect_ratio {o.aspect_ratio} -core_space {margin} -site {plat.site}
{"source {" + str(tracks) + "}" if tracks and tracks.exists() else "make_tracks"}
place_pins -hor_layers {io['hor']} -ver_layers {io['ver']} -random
rp_floorplan_info
rp_mark area; report_design_area; rp_end
write_def {{{out / 'floorplan.def'}}}
"""
    text, dt = run_openroad(tools, s, out / "1_floorplan.tcl")
    blocks, vals = parse_marked(text)
    fp = {"die_um": [float(x) for x in vals.get("die_um", "0 0 0 0").split()],
          "core_um": [float(x) for x in vals.get("core_um", "0 0 0 0").split()],
          "dbu": float(vals.get("dbu", 1000)), "runtime_s": dt}
    m = re.search(r"area\s+([\d.]+)\s+\S+\s+([\d.]+)%", blocks.get("area", ""))
    if m:
        fp["cell_area_um2"], fp["utilization"] = float(m.group(1)), float(m.group(2)) / 100
    return fp


def place_dreamplace(tools, plat, def_in: Path, out: Path, o: PhysOptions, fp: dict,
                     ignore_nets: list[str], iterations=None, detailed=True, tag="dp") -> dict:
    rd = out / tag
    rd.mkdir(parents=True, exist_ok=True)
    cap = routing_capacity(plat.tech_lef, plat.raw["routing_layers"]["min"],
                           plat.raw["routing_layers"]["max"],
                           plat.raw["routing_layers"].get("adjustment", 0.0))
    die = fp["die_um"]
    w, h = die[2] - die[0], die[3] - die[1]
    if o.route_bins:
        nb = (o.route_bins, o.route_bins)
    else:
        # ~1.5 um bins at 7nm-class pitch, capped to keep maps small
        pitch_um = max(1.0, (w * h / 4096) ** 0.5)
        nb = (max(8, min(256, round(w / pitch_um))), max(8, min(256, round(h / pitch_um))))
    job = {
        "dreamplace_root": tools.dreamplace_root,
        "lefs": dreamplace_lefs(plat),
        "def_in": str(def_in),
        "result_dir": str(rd),
        "threads": o.threads or config.MAX_THREADS,
        "target_density": o.target_density or min(0.95, o.utilization + 0.1),
        "iterations": iterations or o.iterations,
        "legalize": 1 if detailed else 0,
        "detailed": 1 if detailed else 0,
        "route_bins": list(nb),
        "h_cap_per_um": cap["h_per_um"],
        "v_cap_per_um": cap["v_per_um"],
        "dbu_per_um": fp["dbu"],
        "ignore_nets": ignore_nets,
        "seed": o.seed,
    }
    (rd / "job.json").write_text(json.dumps(job, indent=1), encoding="utf-8")
    log = rd / "dreamplace.log"
    t0 = time.perf_counter()
    with open(log, "w", encoding="utf-8") as lf:
        r = subprocess.run([tools.dreamplace_python, str(PKG_DIR / "dp_driver.py"), str(rd / "job.json")],
                           stdout=lf, stderr=subprocess.STDOUT, env=tool_env(), cwd=str(rd))
    dt = time.perf_counter() - t0
    if r.returncode != 0 or not (rd / "placed.def").exists():
        tail = "\n".join(log.read_text(errors="replace").splitlines()[-30:])
        raise RuntimeError(f"DREAMPlace failed:\n{tail}")
    cong = json.loads((rd / "congestion.json").read_text())
    cong["capacity"] = cap
    cong["runtime_s"] = dt
    return {"def": rd / "placed.def", "congestion": cong}


def place_io(tools, plat, placed_def: Path, sdc: Path, out: Path) -> Path:
    io = plat.raw["io_layers"]
    s = _header(plat) + f"""
rp_load_libs
read_def {{{placed_def}}}
read_sdc {{{sdc}}}
place_pins -hor_layers {io['hor']} -ver_layers {io['ver']}
write_def {{{out / 'floorplan_io.def'}}}
"""
    run_openroad(tools, s, out / "2b_place_io.tcl")
    return out / "floorplan_io.def"


def place_replace(tools, plat, def_in: Path, sdc: Path, out: Path, o: PhysOptions) -> dict:
    io = plat.raw["io_layers"]
    td = o.target_density or min(0.95, o.utilization + 0.1)
    s = _header(plat) + f"""
rp_load_libs
read_def {{{def_in}}}
read_sdc {{{sdc}}}
global_placement -skip_io -density {td}
{"place_pins -hor_layers " + io['hor'] + " -ver_layers " + io['ver'] if o.io == 'opt' else ''}
global_placement -density {td}
detailed_placement
write_def {{{out / 'placed.def'}}}
"""
    _, dt = run_openroad(tools, s, out / "2_place_replace.tcl")
    return {"def": out / "placed.def", "congestion": {}, "runtime_s": dt}


def timing(tools, plat, placed_def: Path, sdc: Path, out: Path, o: PhysOptions) -> PhysResult:
    rl = plat.raw["routing_layers"]
    grt = o.grt or o.wire == "grt"
    s = _header(plat) + f"""
rp_load_libs
read_def {{{placed_def}}}
read_sdc {{{sdc}}}
source {{{plat.rc_tcl}}}
rp_dont_use
estimate_parasitics -placement
rp_timing pre
"""
    if o.repair in ("design", "timing"):
        # A synthesised netlist is electrically clean: no x1 gate drives a long, high-fanout
        # net.  The platform's slew / fanout targets make repair_design size and buffer the
        # pseudo netlist the way synthesis + placement optimisation would (cheap, linear).
        rep = plat.raw.get("repair", {})
        lim = ""
        if rep.get("max_transition"):
            lim += f"set_max_transition {rep['max_transition']} [current_design]\n"
        if rep.get("max_fanout"):
            lim += f"set_max_fanout {rep['max_fanout']} [current_design]\n"
        s += lim + """rp_mark repair; repair_design; rp_end
detailed_placement
estimate_parasitics -placement
"""
        if o.repair == "timing":
            s += """rp_mark repair_timing; repair_timing -setup -max_passes 5 -skip_gate_cloning; rp_end
detailed_placement
estimate_parasitics -placement
"""
    s += f"""
rp_timing placed
rp_paths_json {{{out / 'paths.json'}}} {o.npaths}
rp_mark area; report_design_area; rp_end
write_def {{{out / 'final.def'}}}
write_verilog {{{out / 'final.v'}}}
# STA hand-off: the same netlist, its placement parasitics (Steiner trees, per-layer RC) and
# the resulting delays, for any timer (OpenSTA, OpenTimer, HeteroSTA, PrimeTime) or SDF sim
estimate_parasitics -placement -spef_file {{{out / 'final.spef'}}}
write_sdf -no_timestamp {{{out / 'final.sdf'}}}
"""
    if grt:
        s += f"""
set_routing_layers -signal {rl['min']}-{rl['max']}
set_global_routing_layer_adjustment {rl['min']}-{rl['max']} {rl.get('adjustment', 0.0)}
rp_mark grt
global_route -allow_congestion -verbose -congestion_report_file {{{out / 'grt_congestion.rpt'}}}
rp_end
estimate_parasitics -global_routing
rp_timing grt
rp_paths_json {{{out / 'paths_grt.json'}}} {o.npaths}
"""
    s += f"""
rp_zero_wire_rc
estimate_parasitics -placement
rp_timing nowire
rp_paths_json {{{out / 'paths_nowire.json'}}} {o.npaths}
"""
    text, dt = run_openroad(tools, s, out / "3_timing.tcl")
    blocks, vals = parse_marked(text)
    res = PhysResult()
    for tag in ("pre", "placed", "grt", "nowire"):
        if f"{tag} wns" in blocks:
            res.timing[tag] = timing_summary(blocks, tag)
    m = re.search(r"area\s+([\d.]+)\s+\S+\s+([\d.]+)%", blocks.get("area", ""))
    if m:
        res.floorplan["final_cell_area_um2"] = float(m.group(1))
        res.floorplan["final_utilization"] = float(m.group(2)) / 100
    rep = blocks.get("repair", "")
    ins = re.search(r"Inserted\s+(\d+)\s+buffers", rep)
    rsz = re.search(r"Resized\s+(\d+)\s+instances", rep)
    res.floorplan["repair_buffers"] = int(ins.group(1)) if ins else 0
    res.floorplan["repair_resized"] = int(rsz.group(1)) if rsz else 0
    if grt:
        g = blocks.get("grt", "")
        tot = re.search(r"^\s*Total\s+(\d+)\s+(\d+)\s+([\d.]+)%\s+(\d+)\s*/\s*(\d+)\s*/\s*(\d+)", g, re.M)
        res.grt = {"report": str(out / "grt_congestion.rpt")}
        if tot:
            res.grt.update({"resource": int(tot.group(1)), "demand": int(tot.group(2)),
                            "usage_pct": float(tot.group(3)), "overflow": int(tot.group(6))})
        wl = re.search(r"Total wirelength:\s*([\d.]+)\s*um", g)
        if wl:
            res.grt["wirelength_um"] = float(wl.group(1))
        res.paths_json = out / ("paths_grt.json" if o.wire == "grt" else "paths.json")
    else:
        res.paths_json = out / "paths.json"
    res.paths_nowire_json = out / "paths_nowire.json"
    res.final_def = out / "final.def"
    res.runtimes["sta"] = dt
    return res
