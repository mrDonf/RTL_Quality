"""DMA benchmark, rtlphys side (run inside WSL):

    python3 validation/dma_bench/run_rtlphys.py [threads]

For each technology (NanGate45, ASAP7) and netlist spec it runs the full rtlphys flow, records the
wall time, and dumps the per-endpoint setup slack of every view with OpenSTA (for the scoring).
"""
import json, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
B = ROOT / "validation/dma_bench"
sys.path.insert(0, str(ROOT / "rtlphys"))
from rtlphys import refcompare                      # noqa: E402
from rtlphys.config import Tools, load_platform, set_threads   # noqa: E402

threads = int(sys.argv[1]) if len(sys.argv) > 1 else 8
set_threads(threads)
PERIOD = {"nangate45": "3.0ns", "asap7": "800ps"}
# netlist specs, or mode=<rank|standard|fmax> for a --mode preset
SPECS = sys.argv[2:] or ["sog", "sog,abc:timing"]
SUFFIX = "" if not sys.argv[2:] else "_" + "_".join(x.replace("mode=", "") for x in SPECS)
tools = Tools.discover()
runs = []
for tech, period in PERIOD.items():
    plat = load_platform(tech)
    for spec in SPECS:
        tag = f"rtlphys_{tech}_{spec.replace(',', '+').replace(':', '-').replace('mode=', 'mode-')}"
        out = B / tag
        cmd = [sys.executable, "-m", "rtlphys", "run", "-f", str(ROOT / "RTL/filelists/dma_top.f"),
               "--top", "dma_top", "--platform", tech, "--period", period, "--threads", str(threads),
               *(["--mode", spec[5:]] if spec.startswith("mode=") else ["--map", spec]), "-o", str(out)]
        t0 = time.time()
        p = subprocess.run(cmd, cwd=ROOT / "rtlphys", capture_output=True, text=True)
        wall = round(time.time() - t0, 1)
        (B / f"{tag}.log").write_text(p.stdout + "\n" + p.stderr)
        if p.returncode:
            print(tag, "FAILED", p.stderr[-600:], flush=True)
            continue
        r = json.loads((out / "result.json").read_text())
        subs = [json.loads(Path(v["result"]).read_text()) for v in r.get("views", [])] or [r]
        for s in subs:
            view = s["netlist"]["mapper"] + {"timing": "_rt", "none": "_nr"}.get(s.get("options", {}).get("repair"), "")
            d = out / f"endpoints_{view}"
            d.mkdir(exist_ok=True)
            tsv = refcompare.dump_rtlphys(tools, plat, Path(s["work_dir"]), d)
            c = next(iter(s["timing"]["clocks"].values()))
            runs.append({"tool": "rtlphys", "tech": tech, "spec": spec, "view": view, "runtime_s": wall,
                         "stage_s": s["runtime_s"], "cells": s["netlist"]["cells"],
                         "period_min": c["period_min"], "unit": s["time_unit"],
                         "congestion": s.get("congestion"), "hpwl_um": s.get("hpwl_um"),
                         "groups_from": str(tsv.relative_to(B))})
        pr = r.get("prediction") or {}
        pc = next(iter(pr.get("clocks", {}).values()), {})
        runs.append({"tool": "rtlphys", "tech": tech, "spec": spec, "view": "prediction", "runtime_s": wall,
                     "period_min": pc.get("period_min"), "unit": r["time_unit"],
                     "calibrated": pr.get("calibrated"), "loo_pct": (pr.get("fit") or {}).get("loo_mape_pct")})
        print(json.dumps(runs[-1]), flush=True)
(B / f"runs_rtlphys{SUFFIX}.json").write_text(json.dumps(runs, indent=1))
