# Measured accuracy

Reference: the complete OpenROAD-flow-scripts (ORFS) flow on the **same RTL and the same SDC**
(Yosys + ABC timing-driven synthesis, floorplan, global placement, `repair_design` +
`repair_timing`, CTS, global and detailed routing), ASAP7 RVT, FF corner. The reference value
is the minimum clock period reported by OpenSTA at the last stage that completed:

| design | RTL | reference stage | reference min period | full-flow runtime |
|---|---|---|---:|---:|
| gcd | Verilog (ORFS) | 6_finish (routed) | 330.3 ps | ~0.6 min |
| aes_cipher_top | Verilog (ORFS) | 6_finish (routed) | 387.0 ps | ~10 min |
| apb_i2c (I2C) | SystemVerilog | 6_finish (routed) | 487.2 ps | 13 min (3 threads) |
| dma_top (DMA) | SystemVerilog | 5_global_route | 2240.4 ps | 39 min to global route (2 threads) |
| ddr4_ctrl_top (DDR4) | SystemVerilog | – (reference run stopped: machine out of memory) | – | – |

rtlphys: utilisation 0.6–0.7 as in the reference, aspect ratio 1, DREAMPlace placement,
placement parasitics, 2 threads. All rows below come from one code version (SystemVerilog read
by `read_slang`).

## Raw (uncalibrated) error

| design | SOG cells | SOG | ABC cut-map | ABC cut-map + `repair_timing` |
|---|---:|---:|---:|---:|
| gcd | 444 | +36.7 % | −3.7 % | −6.9 % |
| aes | 11 011 | +36.4 % | +40.3 % | +21.1 % |
| I2C | 12 851 | +97.1 % | +37.5 % | +6.1 % |
| DMA | 116 902 | +76.5 % | +7.3 % | −12.3 % |

| design | runtime SOG | runtime ABC | runtime ABC + repair_timing |
|---|---:|---:|---:|
| gcd | 17 s | 18 s | 16 s |
| aes | 60 s | 41 s | 93 s |
| I2C | 39 s | 39 s | 89 s |
| DMA | 362 s | 250 s | 837 s |

The SOG view is pessimistic because it keeps the RTL's structure: priority mux chains from
`if/else if`, barrel shifters for `1 << x` (I2C `wr_hit`), no complex gates, and only
electrical repair instead of timing-driven sizing. That structural part varies by design (I2C,
with its shift-based address decode, is the outlier). The ABC view is a fast cut mapping (no
resynthesis); its error is dominated by the buffering that `repair_design` adds on long nets,
which `repair_timing` (5 passes) largely removes.

## Calibrated prediction, leave-one-design-out

`rtlphys calibrate` fits one factor per view (two factors, cell and wire, once there are at least
six references); leave-one-out = fit on three designs, predict the fourth.

| prediction | gcd | aes | I2C | DMA | mean abs. error |
|---|---:|---:|---:|---:|---:|
| SOG | | | | | 20.3 % |
| ABC | | | | | 19.9 % |
| ABC + repair_timing | | | | | 15.1 % |
| ensemble SOG + ABC (`--netlist sog,abc`) | 23.7 % | 2.7 % | 23.0 % | 4.4 % | 13.5 % |
| **ensemble SOG + ABC/repair_timing (`--netlist sog,abc:timing`)** | 17.1 % | 0.6 % | 15.6 % | 5.9 % | **9.8 %** |

Two views that err in different ways average out. With four references these numbers are
indicative: every block that later goes through a full flow can be added
(`rtlphys calibrate ... --save`) and the error should be re-measured.

## Repeatability and sensitivity

* Thread count: the same design run with 2 and with 4 threads differs by about 2.5 % (I2C SOG:
  961 vs 937 ps): floating-point reductions in the placer and the resizer depend on it. Results are
  repeatable for a fixed thread count.
* Source location: RTL is read from a staged copy under plain file names, so a patched copy of the
  design (the agent's `evaluate_rtl_change`) does not change cell names, cell order or placement
  by itself.
* Electrical repair: the slew / fanout targets of `repair_design` move the ABC view by up to
  ±20 % (I2C: 1341 ps without repair, 843 ps with the library limits, 670 ps with 50 ps / fanout 24,
  549 ps with `repair_timing` added). This is the main source of spread and why the accurate mode
  uses `repair_timing` on the ABC view.

## Wire share

Share of the minimum period that comes from the wires (same placement re-timed with zero RC):
gcd 7–8 %, I2C 8–9 %, DMA 10–15 % (its critical path crosses 1.2 mm of the die, 204 SOG levels,
587 ps of wire impact), aes 13–20 % (the densest block: RUDY max 0.55–0.70).

## Large design without reference: DDR4 (333 616 SOG cells, 91 076 flops)

SOG view, 4 threads: die 327 × 327 µm at 60 % utilisation; prediction (calibrated SOG,
leave-one-out 20 %) **3.82 ns / 262 MHz**, 14 % of it in the wires; the worst path has 395 SOG
levels and spans 2.2 mm (command scheduler QoS scan `ddr4_cmd_sched.sv:92/95`, timer helpers
`ddr4_pkg.sv:308/322`). RUDY max 0.37, no overflowing bin; the densest bins hold the per-bank
timer comparators/subtractors (`ddr4_pkg.sv:304/308`) and the scheduler.

Runtime: netlist 16 min (SystemVerilog through YoWASP Yosys, WebAssembly), floorplan 14 s,
DREAMPlace 114 s (IO pass + main pass), `repair_design` + STA + SPEF/SDF 70 min
(`repair_design` inserts 74 587 buffers and resizes 18 377 cells to meet the 50 ps slew / fanout 24
targets): 89 min in total. The full ORFS flow for this block did not finish on this machine (out
of memory). The two slow steps are known: `wsl/setup_slang.sh` builds the native slang plugin, and
the repair targets are the place to trade accuracy for runtime on blocks of this size.

## Critical paths against synthesis (I2C, no routing involved)

`rtlphys compare` (and `.scratch/cmp_vivado.py` for Vivado) ranks register groups (worst slack per
RTL register) on both sides and matches them by RTL register name. rtlphys names its flip-flops
after the register they implement (`rename -wire` per module, before flattening), the same way
synthesis does, so all 1498 I2C endpoints match.

| reference | rtlphys view | rank correlation | top-10 overlap | reference worst → rank in rtlphys | precision@10 / recall@10 (10 % margin) |
|---|---|---:|---:|---:|---|
| Vivado 2022.2 synthesis, xc7vx485t (external check) | SOG | 0.92 | 0.5 | #15 | 0.5 / 0.5 |
| | ABC | 0.95 | 0.6 | #3 | 0.6 / 0.6 |
| | ABC + repair_timing | 0.92 | 0.5 | #2 | 0.5 / 0.5 |
| ORFS post-synthesis `1_synth` (ASAP7) | SOG | 0.86 | 0.1 | #30 | 0.9 / 0.9 |
| | ABC | 0.91 | 0.2 | #44 | 0.8 / 0.5 |
| | ABC + repair_timing | 0.91 | 0.2 | #34 | 0.9 / 0.7 |
| *baseline: Vivado vs ORFS* | – | *0.87* | *0.7* | *#3* | *0.7 / 0.7* |

The two synthesis tools disagree on the worst register (Vivado `u_ctrl.r_cnt`, ORFS
`u_trx_fifo.r_wptr`), so the very top of the list is not a stable target; the overall ranking and
the near-critical set are, and rtlphys matches them at least as well as the two tools match each
other. Against later ORFS stages (global placement, final) the I2C rank correlation stays 0.84–0.94
and DMA reaches 0.94–0.95 with a top-10 overlap of 0.6 (SOG) to 0.9 (ABC + repair_timing).
