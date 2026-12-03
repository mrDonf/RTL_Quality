# Benchmark: DMA controller (`dma_top`)

This benchmark runs the same SystemVerilog RTL through `rtlq` (graph depth, no placement) and
`rtlphys` (pseudo netlist, DREAMPlace, OpenSTA) on two technologies, NanGate45 and ASAP7, and
compares the critical registers they report with a **complete Vivado implementation** (synthesis,
placement, physical optimisation, routing). Every tool ran with **8 CPU threads**.
Result summaries are in [`../benchmarks/dma_top/`](../benchmarks/dma_top/).

![benchmark setup](img/bench_dma.svg)

## 1. Design and setup

| Item | Value |
|---|---|
| Design | `dma_top`: 2-channel DMA controller, AXI masters, APB registers, descriptor engines (SystemVerilog) |
| Size | 107 732 (NanGate45) / 116 895 (ASAP7) SOG cells, 12 881 flip-flops; Vivado: 19 057 LUTs, 8 507 FFs |
| Machine | 24 logical CPUs, 28 GB RAM; Windows 11 + WSL2 (Ubuntu 24.04) |
| Threads | 8 for every tool (`--threads 8`, `--cpus 8`, `set_param general.maxThreads 8`) |
| rtlq | `rtlq analyze --ignore-io` (register-to-register paths, like the out-of-context reference) |
| rtlphys | utilisation 0.6, aspect ratio 1, DREAMPlace, placement parasitics; periods 3.0 ns (NanGate45), 800 ps (ASAP7) |
| Reference | Vivado 2025.2, xc7vx485tffg1761-2, out of context, clock 5.0 ns, `synth_design` → `opt_design` → `place_design` → `phys_opt_design` → `route_design` |
| Secondary references | NanGate45: Yosys + ABC synthesis with NLDM STA (no wires). ASAP7: OpenROAD-flow-scripts after CTS and global routing (800 ps) |

Vivado is an FPGA flow; it is used here only as an independent, fully implemented reference for
**which registers are critical**. The ASIC tools never reason in LUTs or FPGA resources.

## 2. Runtime

| Flow | Technology | Netlist | Floorplan | Placement | Repair + RC + STA | **Total** |
|---|---|---:|---:|---:|---:|---:|
| Vivado implementation | xc7vx485t | synth 249 s | – | place 189 s + phys_opt 42 s | route 103 s | **642 s** |
| rtlq | NanGate45 | | | | | **29 s** |
| rtlq | ASAP7 | | | | | **29 s** |
| rtlphys `--mode congestion` (SOG, no repair) | NanGate45 | 50 s | 4 s | 37 s | 24 s | **119 s** |
| rtlphys `--mode congestion` (SOG, no repair) | ASAP7 | 58 s | 5 s | 38 s | 35 s | **140 s** |
| rtlphys `--mode rank` (SOG + repair_design) | NanGate45 | 49 s | 4 s | 36 s | 50 s | **144 s** |
| rtlphys `--mode rank` (SOG + repair_design) | ASAP7 | 57 s | 5 s | 38 s | 213 s | **315 s** |
| rtlphys `--mode fmax` (SOG + ABC/repair_timing) | NanGate45 | | | | | **804 s** |
| rtlphys `--mode fmax` (SOG + ABC/repair_timing) | ASAP7 | | | | | **923 s** |

Observations:

* On ASAP7, `repair_design` takes 159–167 s of the 213 s timing stage (13 744 buffers on 2 770
  nets); `detailed_placement` after it costs under 10 s and does not change the ranking.
* The ABC view with `repair_timing` alone takes 495–559 s (its timing stage); this is why
  `fmax` costs 3–5× the default mode.
* The netlist step (about 50 s) runs single-threaded in YoWASP Yosys (WebAssembly) because the
  native Yosys of this machine has no yosys-slang plug-in; a native build would shorten it.

## 3. Predicted minimum period

| Flow | NanGate45 | ASAP7 | ASAP7 reference (ORFS, global route) |
|---|---:|---:|---:|
| rtlq (graph depth) | 3.938 ns | 2 882 ps | 2 240 ps |
| rtlphys `rank`, calibrated SOG (LOO 20.3 %) | 9.450 ns (raw, no NanGate45 calibration yet) | 2 374 ps (**+6.0 %**) | 2 240 ps |
| rtlphys `fmax`, calibrated ensemble (LOO 9.8 %) | 6.637 ns (raw) | 2 257 ps (**+0.8 %**) | 2 240 ps |
| NanGate45 synthesis (Yosys + ABC, no wires) | 3.623 ns | – | – |
| Vivado implementation (FPGA, for scale only) | 17.33 ns (WNS −12.333 ns at 5 ns, 49 logic levels) | | |

The NanGate45 platform has no calibration file yet, so its rtlphys values are raw placed values
(pessimistic, as on ASAP7 before calibration); adding one full-flow reference with
`rtlphys calibrate` fixes that.

## 4. Critical registers against Vivado implementation

Scoring is per register group (an RTL register or bus, e.g. `g_ch[1].u_ch.u_ragen.s_nxt`), worst
slack per group, names matched to the RTL registers (526–627 groups matched).

* **rank ρ**: Spearman correlation of the group slacks over all matched groups;
* **top-10 / top-20**: overlap of the 10 / 20 worst groups;
* **Vivado #1 at**: rank, in the tool's list, of Vivado's worst group;
* **near-critical hit**: share of Vivado's near-critical groups (within 10 % of its minimum
  period) that the tool also puts in its own worst set of the same size;
* **module ρ**: Spearman correlation of the worst slack per RTL module instance.

| Flow | Tech | rank ρ | top-10 | top-20 | Vivado #1 at | near-critical hit | module ρ |
|---|---|---:|---:|---:|---:|---:|---:|
| rtlq | NanGate45 | 0.68 | 0.9 | 0.80 | 2 | 4 / 4 | 0.62 |
| rtlq | ASAP7 | 0.70 | 0.9 | 0.80 | 2 | 4 / 4 | 0.71 |
| rtlphys `congestion` (no repair) | NanGate45 | 0.73 | 0.6 | 0.40 | 8 | 3 / 6 | 0.84 |
| rtlphys `congestion` (no repair) | ASAP7 | 0.67 | 0.2 | 0.10 | 35 | 2 / 6 | 0.77 |
| rtlphys `rank` (SOG) | NanGate45 | 0.69 | 0.6 | 0.80 | 3 | 2 / 6 | 0.86 |
| rtlphys `rank` (SOG) | ASAP7 | 0.75 | 0.6 | 0.80 | 3 | 2 / 6 | 0.86 |
| rtlphys `fmax`, ABC + repair_timing view | NanGate45 | 0.68 | 0.8 | 0.80 | 2 | 4 / 6 | 0.87 |
| rtlphys `fmax`, ABC + repair_timing view | ASAP7 | 0.71 | 0.7 | 0.80 | 3 | 5 / 6 | 0.88 |
| rtlphys `fmax`, ensemble | ASAP7 | 0.72 | 0.6 | 0.75 | 2 | 5 / 6 | 0.88 |
| *NanGate45 synthesis vs Vivado (baseline)* | | *0.67* | *0.8* | *0.80* | *4* | *4 / 4* | *0.81* |
| *ASAP7 ORFS vs Vivado (baseline)* | | *0.70* | *0.9* | *0.85* | *1* | *6 / 6* | *0.85* |

Against the ASIC references of the same technology the agreement is higher (rank ρ 0.90–0.95
for rtlq, `rank` and `fmax`; ASAP7 ensemble: ρ 0.95, top-10 0.7, ORFS #1 at rank 2, near-critical
4 / 4; module ρ 0.96). Full table: `results/score.json`.

How to read it:

1. **All tools find the same critical structure as Vivado**: the next-state registers of the read
   and write address generators (`u_ragen.s_nxt`, `u_wagen.s_nxt`) of both channels. Vivado's
   worst group is ranked 2nd to 4th by every repaired view.
2. **The ceiling is about ρ 0.7 against an FPGA**: two real ASIC flows agree with Vivado only at
   ρ 0.67–0.70 themselves, because LUT/carry-chain mapping weights logic differently from standard
   cells. Within that ceiling, rtlq and rtlphys are as close to Vivado as the ASIC flows are.
3. **rtlphys is better at module level** (module ρ 0.86–0.88 against 0.62–0.71 for rtlq): with
   placement, wire delay and fanout buffering, the blocks that are physically spread out move up.
4. **The SOG view ranks `s_cur` just ahead of `s_nxt`** (the register that feeds the address
   adder), because it keeps the RTL structure that synthesis restructures; the ABC view and the
   ensemble put `s_nxt` first, as Vivado and ORFS do.
5. **Without repair the timing ranking breaks down** (ASAP7: Vivado's worst group at rank 35,
   top-10 overlap 0.2): unbuffered nets with hundreds of sinks dominate every path. That is why
   `--mode congestion` is limited to the congestion map, and the default `rank` mode keeps
   `repair_design`.

## 5. Congestion

| Flow | Result |
|---|---|
| Vivado | no congestion window above level 5, neither after placement nor in the initial router estimate |
| rtlphys NanGate45 `rank` | RUDY mean 0.22, p95 0.45, max 0.70 of capacity, 0 overflow bins → `none` |
| rtlphys ASAP7 `rank` | RUDY mean 0.18, p95 0.37, max 0.55, 0 overflow bins → `none` |
| rtlphys ASAP7 ABC + repair_timing | mean 0.23, max 0.76, 0 overflow bins → `none` |
| rtlphys NanGate45 ABC + repair_timing | mean 0.30, max 1.04, 2 overflow bins (0.05 %) → local, logic-induced |

Both flows agree that the block routes without congestion at 60 % utilisation. The densest bins
of rtlphys lie on the register file and address generators (`dma_ch_regs.sv:611-612`,
`dma_ch_agen.sv:148-346`), the same RTL lines that carry the critical paths.

## 6. Choosing a run mode (from this benchmark)

| Goal | Mode | DMA, ASAP7 |
|---|---|---:|
| Is the block routable? Where are the dense regions? | `--mode congestion` | 140 s |
| Which registers and RTL lines limit the frequency, by how much, and is it routable? | `--mode rank` (default) | 315 s |
| Absolute Fmax for a budget or a specification | `--mode fmax` | 923 s |
| Quick structural check of many RTL variants | `rtlq` | 29 s |

## 7. Reproducing

The scripts in [`../benchmarks/dma_top/scripts/`](../benchmarks/dma_top/scripts/) were run from a
local workspace that also holds the DMA RTL and the reference flows (not distributed):
`vivado_impl_dma.tcl` (Vivado implementation), `run_rtlq.py`, `run_rtlphys.py` (WSL),
`dump_orfs_ref.sh` (ORFS endpoint slacks) and `score.py`. `results/group_slack.json` holds the
worst slack per register group of every run and reference, which is enough to recompute
`score.json`.
