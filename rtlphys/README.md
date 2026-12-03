<h1 align="center">rtlphys</h1>

<p align="center">
  <b>Physically aware timing and congestion prediction for RTL, without logic synthesis</b><br>
  Pseudo netlist (bit-level operator graph) · DREAMPlace placement · RC extraction · OpenSTA · desktop app · Claude review
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/python-3.10%2B-blue">
  <img alt="Platform" src="https://img.shields.io/badge/platform-Linux%20%7C%20Windows%20(WSL2)-lightgrey">
  <img alt="Technologies" src="https://img.shields.io/badge/PDK-ASAP7%20%7C%20NanGate45-success">
</p>

---

## Contents

1. [Overview](#1-overview)
2. [Flow](#2-flow)
3. [Features](#3-features)
4. [Run modes](#4-run-modes)
5. [Results](#5-results)
6. [Installation](#6-installation)
7. [Usage](#7-usage)
8. [Platforms and calibration](#8-platforms-and-calibration)
9. [Limitations](#9-limitations)
10. [Source layout](#10-source-layout)
11. [Documentation](#11-documentation)

---

## 1. Overview

`rtlphys` is the physical companion of [`rtlq`](../README.md). `rtlq` estimates the critical
path from the combinational depth of the RTL graph in seconds. Below 10 nm that is not enough:
wire RC is a large share of every path and depends on where the cells land, and congestion
depends on how the logic spreads over the die.

`rtlphys` answers three questions in minutes, before any synthesis run, in the spirit of
Synopsys RTL Architect and Cadence Joules/RTL Design Studio but with open-source engines:

* **How fast will the block run?** Minimum period and Fmax per clock, split into logic and wires.
* **Which registers and RTL lines limit it?** Critical paths named after RTL registers, with the
  `file:line` of every gate on them.
* **Will it route, and which RTL causes the dense regions?** A routing-demand heat map with the
  RTL lines inside every hot bin.

An LLM agent (Claude) reads these results and the RTL, and proposes RTL restructuring; every
number it quotes comes from the flow.

## 2. Flow

![rtlphys flow](docs/img/flow.svg)

| Step | Engine | Output |
|---|---|---|
| 1. Front-end | Yosys + slang (`read_slang`) | elaborated RTL, flattened, RTL register names kept |
| 2. Pseudo netlist | Yosys, no technology mapping | bit-level operator graph (SOG; ABC view optional), each gate bound 1:1 to a library cell |
| 3. Floorplan | OpenROAD | die, rows, tracks from cell area and utilisation |
| 4. Placement | DREAMPlace | global, legalised and detailed placement (DEF) |
| 5. Congestion | DREAMPlace RUDY kernel | H/V routing demand per bin against the LEF track capacity, heat map, hot bins → RTL lines |
| 6. Repair | OpenROAD `repair_design` (optional `repair_timing`) | slew / fanout repaired netlist |
| 7. RC extraction | OpenROAD `estimate_parasitics -placement` | SPEF, SDF, netlist, SDC (STA bundle) |
| 8. Timing | OpenSTA | slack per endpoint, cell vs wire delay per path, wire share of the period |
| 9. Prediction | calibration per view | calibrated minimum period; ensemble of views for the best accuracy |
| 10. Review | Claude (optional) | findings and RTL restructuring proposals, optionally checked by re-running the flow |

The full description of every step is in [docs/flow.md](docs/flow.md).

## 3. Features

* **No synthesis, no technology mapping:** the pseudo netlist is built by Yosys and slang in
  about a minute even for 100 k-gate blocks; placement uses real cell footprints and timing uses
  real NLDM tables.
* **Congestion and heat map** from the placed netlist (RUDY, horizontal and vertical), verdict
  `none` / `logic-induced` / `floorplan-induced`, optional FastRoute global routing (`--grt`).
* **RC extraction and STA hand-off:** `final.v`, `final.spef`, `final.sdf`, `constraints.sdc`
  and `run_sta.tcl`, readable by OpenSTA, OpenTimer, HeteroSTA or a sign-off timer.
* **Cross-probing:** every gate keeps its RTL `file:line`; every flip-flop keeps its RTL register
  name; hot bins and critical paths are mapped back to RTL lines.
* **Calibrated prediction** with an honest error figure (leave-one-design-out).
* **Desktop app** (`rtlphys gui`, native window): overview, heat map with the critical path
  drawn on the die, click a bin → RTL lines → source, path table, RTL viewer, LLM review, new runs.
* **LLM review** (`rtlphys review`): Claude proposes RTL restructuring (pipelining, retiming,
  parallel instead of priority logic, one-hot decoding, fanout duplication, floorplan changes);
  `--allow-runs` checks proposals on a patched copy of the RTL. Your files are never modified.
* **Runs next to rtlq:** the graph-depth estimate of `rtlq` is unchanged and remains the fastest
  check (seconds).

## 4. Run modes

`--mode` selects what the run is for; explicit `--netlist` / `--repair` override it.

![choosing a run mode](docs/img/modes.svg)

| Mode | Netlist and repair | Reliable outputs | DMA, ASAP7, 8 threads |
|---|---|---|---:|
| `congestion` | SOG, no repair | congestion map, hot bins → RTL lines | 140 s |
| `rank` (default) | SOG + `repair_design` | + critical registers and RTL lines, calibrated period | 315 s |
| `fmax` | SOG + ABC/`repair_timing` ensemble | + most accurate absolute period (LOO 9.8 %) | 923 s |

Without `repair_design`, unbuffered high-fanout nets dominate the timing and the ranking of
critical registers is not reliable (DMA: Vivado's worst register group drops to rank 35), which
is why the timing ranking always keeps the repair step.

## 5. Results

### DMA controller, against Vivado implementation (8 threads)

![benchmark setup](docs/img/bench_dma.svg)

| Flow | Runtime | Vivado's worst register group found at | Top-10 overlap | Module-level rank ρ | Predicted period (ASAP7) |
|---|---:|---:|---:|---:|---:|
| Vivado synth + place + route (reference) | 642 s | 1 | – | – | – |
| rtlq, NanGate45 / ASAP7 | 29 s | 2 | 0.9 | 0.62 / 0.71 | 2 882 ps |
| rtlphys `rank`, NanGate45 / ASAP7 | 144 s / 315 s | 3 | 0.6 | 0.86 / 0.86 | 2 374 ps (+6.0 %) |
| rtlphys `fmax`, ASAP7 | 923 s | 2 | 0.6–0.7 | 0.88 | 2 257 ps (+0.8 %) |
| *ASAP7 OpenROAD flow vs Vivado (baseline)* | *39 min* | *1* | *0.9* | *0.85* | *2 240 ps (reference)* |

Every tool identifies the same critical structure as Vivado (the next-state registers of the
DMA address generators). Two real ASIC flows agree with Vivado at register-group rank ρ ≈ 0.7;
rtlq and rtlphys reach the same level (0.68–0.75), and rtlphys is clearly better at module level.
Both Vivado and rtlphys report no congestion at 60 % utilisation. Details:
[docs/benchmark_dma.md](docs/benchmark_dma.md); result files: [benchmarks/dma_top/](benchmarks/dma_top/).

### Calibrated prediction (ASAP7, leave-one-design-out on gcd, aes, I2C, DMA)

| View | Error |
|---|---:|
| SOG | 20.3 % |
| ABC | 19.9 % |
| ABC + repair_timing | 15.1 % |
| Ensemble SOG + ABC/repair_timing | **9.8 %** |

### I2C controller, critical registers against synthesis

Register-group rank ρ 0.92–0.95 against Vivado synthesis and 0.86–0.91 against ORFS synthesis
(baseline Vivado vs ORFS: 0.87). See [docs/validation.md](docs/validation.md).

## 6. Installation

Linux, or Windows with WSL2 (the flow runs inside WSL; the app and the LLM review run on Windows).

| Tool | Used for | Notes |
|---|---|---|
| Yosys + slang | front-end, pseudo netlist | native Yosys with the yosys-slang plug-in (`bash wsl/setup_slang.sh`), or YoWASP Yosys (`pip install yowasp-yosys`, slang built in, single-threaded) |
| OpenROAD (with OpenSTA) | floorplan, pins, repair, RC extraction, STA, global route | |
| DREAMPlace (CPU) + PyTorch | placement, RUDY | `bash wsl/setup_dreamplace.sh` (torch 2.5.1 CPU, numpy < 2) |
| Platform files | LEF, Liberty, RC | ASAP7 and NanGate45 from OpenROAD-flow-scripts (`$ORFS_ROOT/flow/platforms`) |
| pywebview, anthropic | desktop app, LLM review | Windows-side Python; `ANTHROPIC_API_KEY` or `ant auth login` |

```bash
bash wsl/setup_dreamplace.sh        # once, inside WSL
python3 -m rtlphys doctor           # checks tools and platforms
```

## 7. Usage

```bash
# Linux / WSL
python3 -m rtlphys run -f design.f --top my_top --period 400ps                  # default: --mode rank
python3 -m rtlphys run -f design.f --top my_top --sdc my.sdc --mode fmax         # accurate Fmax
python3 -m rtlphys run rtl/*.sv --top my_top --platform nangate45 --period 2ns --threads 8

# Windows: same arguments, paths are translated to WSL
rtlphys.cmd run C:\work\rtl\my_top.sv --top my_top --period 2.5GHz
rtlphys.cmd gui runs\my_top\result.json
rtlphys.cmd review runs\my_top\result.json --allow-runs
```

| Option | Default | Meaning |
|---|---|---|
| `--mode` | rank | `congestion`, `rank`, `fmax` (see above) |
| `--period` / `--clock PORT=T` / `--sdc` | | clock for every detected clock port, per port, or your SDC |
| `--platform`, `--corner` | asap7, FF | `asap7` or `nangate45`; library corner |
| `--netlist` | from mode | `sog`, `sog_opt`, `aig`, `xag`, `aimg`, `abc`; a list (`sog,abc:timing`) for an ensemble |
| `--repair` | from mode | `none`, `design`, `timing` |
| `--util`, `--ar`, `--density` | 0.6, 1, util+0.1 | utilisation, aspect ratio, placement density |
| `--grt`, `--wire grt` | | add global routing; take parasitics from the global routes |
| `--threads` | 4 | CPU threads of every tool |
| `-o DIR` | runs/<top> | output directory |

Other commands: `calibrate RESULT_JSON=REF_PERIOD ... --save`, `review`, `context` (export the
LLM prompt), `gui`, `sweep --utils 0.5,0.6,0.7 --ars 1,2`, `compare` (against an OpenROAD
reference database), `doctor`.

## 8. Platforms and calibration

A platform is a JSON file in `rtlphys/platforms/`: LEF, Liberty per corner, site, RC script,
tracks, I/O and routing layers, tie and buffer cells, the cells of the 1:1 binding and the repair
targets. `asap7` ships with calibration factors (`asap7.calib.json`); `nangate45` is ready to
use and reports raw values until a reference is added with
`rtlphys calibrate result.json=<reference period> --save`.

## 9. Limitations

* The calibration covers four ASAP7 blocks; treat its error as indicative and add references
  from your own implementation runs.
* Ideal clocks (no CTS); false and multicycle paths only through your SDC.
* Hierarchy is flattened; macros and SRAMs without LEF are not placed.
* Exact top-1 path is not stable across tools ("slack wall"); use the ranking of register groups
  and modules.
* Results vary slightly (about 2–3 %) with the thread count.

## 10. Source layout

```
rtlphys/
├── rtlphys/
│   ├── cli.py            command line, run modes
│   ├── frontend.py       Yosys / slang scripts, pseudo netlist views, RTL source mapping
│   ├── physical.py       OpenROAD floorplan, pins, repair, RC extraction, STA
│   ├── dp_driver.py      DREAMPlace driver, RUDY congestion
│   ├── analysis.py       path analysis, hot bins, RTL line tables
│   ├── calibrate.py      calibration and ensemble prediction
│   ├── refcompare.py     comparison with an OpenROAD reference (endpoints, congestion)
│   ├── agent.py          Claude review agent and its tools
│   ├── gui/              desktop app (pywebview)
│   ├── platforms/        asap7, nangate45 (+ calibration)
│   └── tcl/              OpenROAD / OpenSTA helpers
├── benchmarks/dma_top/   benchmark scripts and result summaries
├── docs/                 flow, architecture, research, validation, benchmark
├── tests/                unit tests (python -m pytest tests)
└── wsl/                  DREAMPlace and slang setup scripts
```

## 11. Documentation

| Document | Content |
|---|---|
| [docs/flow.md](docs/flow.md) | every step of the flow, outputs, run modes |
| [docs/architecture.md](docs/architecture.md) | how flow, calibration, scripts and the LLM agent fit together |
| [docs/research.md](docs/research.md) | RTL Architect and the related literature |
| [docs/validation.md](docs/validation.md) | accuracy against OpenROAD-flow-scripts, I2C against synthesis |
| [docs/benchmark_dma.md](docs/benchmark_dma.md) | DMA: rtlq and rtlphys on NanGate45 / ASAP7 against Vivado implementation |
| [docs/overview_vi.md](docs/overview_vi.md) | overview in Vietnamese |
