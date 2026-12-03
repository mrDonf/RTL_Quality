"""Second-opinion timing with OpenTimer (ot-shell, built with DREAMPlace) on the STA bundle:
the same netlist and placement parasitics (SPEF) as OpenSTA, an independent timer.

OpenTimer's SDC reader takes plain commands only, so the constraints are rewritten per port.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .config import Platform, tool_env


def find_ot_shell() -> str | None:
    import os
    import shutil
    eda = Path(os.environ.get("EDA_HOME", "~/eda")).expanduser()
    for c in (os.environ.get("OT_SHELL"), str(eda / "dreamplace/install/bin/ot-shell"), shutil.which("ot-shell")):
        if c and Path(c).exists():
            return c
    return None


def _ports(verilog: Path, top: str) -> tuple[list[str], list[str]]:
    text = verilog.read_text(errors="replace")
    m = re.search(rf"\bmodule\s+\\?{re.escape(top)}\b.*?;(.*?)\bendmodule", text, re.S)
    body = m.group(1) if m else text
    ins, outs = [], []
    for kind, rng, names in re.findall(r"\b(input|output)\s+(?:wire\s+)?(\[\s*\d+\s*:\s*\d+\s*\])?\s*([^;]+);", body):
        for n in [x.strip() for x in names.split(",") if x.strip()]:
            if rng:
                hi, lo = map(int, re.findall(r"\d+", rng))
                bits = [f"{n}[{i}]" for i in range(min(hi, lo), max(hi, lo) + 1)]
            else:
                bits = [n]
            (ins if kind == "input" else outs).extend(bits)
    return ins, outs


def run_opentimer(bundle: dict, plat: Platform, top: str, clocks: dict, io_delay: float,
                  out: Path) -> dict:
    """clocks: port -> period (library time unit)."""
    ot = find_ot_shell()
    if not ot:
        return {"error": "ot-shell not found"}
    v, spef = Path(bundle["netlist"]), Path(bundle["spef"])
    ins, outs = _ports(v, top)
    L = []
    for port, per in clocks.items():
        L.append(f"create_clock -period {per} -name {port} [get_ports {port}]")
    ref = next(iter(clocks)) if clocks else None
    for p in ins:
        if p not in clocks and ref:
            L.append(f"set_input_delay {io_delay} -min -rise [get_ports {p}] -clock {ref}")
            L.append(f"set_input_delay {io_delay} -max -rise [get_ports {p}] -clock {ref}")
            L.append(f"set_input_delay {io_delay} -min -fall [get_ports {p}] -clock {ref}")
            L.append(f"set_input_delay {io_delay} -max -fall [get_ports {p}] -clock {ref}")
            L.append(f"set_input_transition 0 [get_ports {p}]")
    for p in outs:
        if ref:
            for mm in ("-min", "-max"):
                for rf in ("-rise", "-fall"):
                    L.append(f"set_output_delay {io_delay} {mm} {rf} [get_ports {p}] -clock {ref}")
            L.append(f"set_load 0 [get_ports {p}]")
    sdc = out / "opentimer.sdc"
    sdc.write_text("\n".join(L) + "\n", encoding="utf-8")
    cmds = [f"read_celllib {lib}" for lib in plat.libs()]
    cmds += [f"read_verilog {v}", f"read_spef {spef}", f"read_sdc {sdc}",
             "report_wns", "report_tns", "report_timing"]
    script = out / "opentimer.cmd"
    script.write_text("\n".join(cmds) + "\n", encoding="utf-8")
    r = subprocess.run([ot, "-i", str(script)], capture_output=True, text=True, env=tool_env(), timeout=7200)
    (out / "opentimer.log").write_text(r.stdout + r.stderr, encoding="utf-8")
    nums = re.findall(r"^\s*(-?[\d.]+(?:e[-+]?\d+)?)\s*$", r.stdout, re.M)
    res = {"log": str(out / "opentimer.log")}
    if len(nums) >= 2:
        res["wns"], res["tns"] = float(nums[0]), float(nums[1])
    m = re.search(r"slack\s*[:=]?\s*(-?[\d.]+)", r.stdout)
    if m:
        res["worst_slack"] = float(m.group(1))
    return res
