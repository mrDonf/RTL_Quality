# rtlq compared with the OpenROAD full flow on ASAP7

This page describes how rtlq was evaluated against a complete ASIC implementation flow (OpenROAD-flow-scripts, ASAP7) and what the comparison showed. The flow scripts, the RTL of the designs and the raw results are not part of this repository; the page describes them so that the numbers can be judged and the comparison repeated with your own flow (section 10).

## Summary

* **86 designs** with a full-flow reference: 38 generated designs in 10 families, the 6 ORFS example designs, 11 widely used public cores and the 31 small benchmarks of `examples/bench`, 107 to 257,576 cells after placement.
* **Minimum clock period**, leave-one-out: **10.7 % mean absolute error** for the 52 designs of 10k cells and more (bias +1.7 %), 13.6 % for the 17 real-world cores, 14.6 % over all 86 designs; 27 % before calibration.
* **Held-out designs** (never used by the calibration): DMA-350 +6 % against the reference after global route, I2C +30 %. The slowest register of the reference is rtlq's #1 (I2C) and #2 (DMA-350; #1 counting its identical channel instances as one); 65 % (I2C) and 90 % (DMA-350) of the 20 most critical registers after detailed route are also in rtlq's 20.
* **Runtime:** rtlq takes seconds to a few minutes per design, the flow to global route minutes to over an hour (section 8).

## 1. How the comparison was made

### 1.1 Reference: the OpenROAD full flow

| Item | Setting |
|---|---|
| Flow | OpenROAD-flow-scripts (ORFS): Yosys synthesis, floorplan, placement, clock-tree synthesis (CTS), global route (GRT), detailed route and parasitic extraction, with ORFS's timing repair after placement and CTS |
| Platform | ASAP7, 7.5-track RVT cells, BC (fast) corner, the ORFS default |
| Synthesis | Flat hierarchy, timing-driven ABC, Kogge-Stone adders with full / half-adder extraction |
| Floorplan | Core utilisation 60 % (35 % for designs below 3k cells), I/O pins on the boundary |
| Clock | One period for all clocks, set to 0.75 x rtlq's raw estimate, so that synthesis and repair work on timing; several clocks are asynchronous to each other |
| Stages compared | **after synthesis** (mapped netlist, no placement, no repair), **after CTS + global route** (placed, repaired, global-route parasitics; the calibration reference) and **after detailed route** (extracted parasitics; run for the two held-out designs) |
| Timing extracted | Setup slack of every register data pin; the 300 worst paths with their startpoints |

**Minimum period of the reference** = clock period - worst setup slack over the register data pins (register-to-register paths; inputs and outputs are not constrained). Recovery checks of asynchronous resets are excluded: before placement the reset net is not buffered yet and would dominate. A run whose timing was not valid (no clock found, a failed step) was fixed and run again, never dropped.

### 1.2 The rtlq run

rtlq reads the same RTL with the same top module, defines and include directories:

```bash
rtlq analyze -f design.f --top <top> --tech asap7 --ignore-io --critical-paths 200 --json rtlq.json
```

`--ignore-io` times register-to-register paths only, like the reference. The **minimum period** is rtlq's headline estimate; the **per-endpoint** values come from `endpoint_bits` in the JSON (the required period of every register bit, on the calibrated scale). rtlq never sees the reference.

### 1.3 Matching endpoints

Every endpoint is a register bit named after the RTL register, `u_ctrl.r_cnt[3]`. Reference pins (`u_ctrl.r_cnt[3]$_DFFE_PN0P_/D`) are reduced to that name; memories are folded to their write ports; on the Vivado side the `_reg` suffix and FSM re-encoding prefixes are removed. A **register** is a signal with all its bits (`u_ctrl.r_cnt`); a **structure** is a register with the indices of generate blocks and instance arrays replaced by `*` (`g_ch[*].u_ch.u_ragen.s_nxt`): identical instances have identical RTL timing, and only placement decides which copy is slower.

### 1.4 Metrics

| Metric | Definition |
|---|---|
| Error | `rtlq / reference - 1` of the minimum period (positive: rtlq is pessimistic) |
| MAPE, bias | Mean of the absolute errors, mean of the signed errors |
| Leave-one-out (LOO) | Each design is predicted with a calibration fitted on all the other designs, so the design never helps predict itself: the error to expect on a new design |
| Registers in both top-20 | Share of the 20 most critical registers of the reference that are also among rtlq's 20 most critical registers |
| Structures in both top-20 | The same with identical instances merged |
| Bits in both top-20 (1 % tolerance) | Share of the reference's 20 worst bits whose rtlq value is within 1 % of rtlq's 20th worst bit: rtlq gives all bits of one logic cone the same delay, so the order inside such a tie is arbitrary |
| Reference worst: rank in rtlq | Position of the reference's slowest bit / register / structure in rtlq's ordering (1 = rtlq also puts it first) |
| Same start register | For the reference's 20 worst endpoints, share whose startpoint register is the one rtlq reports |
| Top-20 arrival MAPE | For the reference's 20 worst bits, rtlq's required period of the same bits against the reference's |
| Spearman | Rank correlation of the required period over all matched endpoint bits / registers (1 = same order) |

### 1.5 Calibration and held-out designs

The ASAP7 technology file of rtlq was calibrated on the GRT minimum periods of the 86 designs (method in [README section 3.6](../../README.md#36-step-5-calibration-and-ensemble)):

1. **Cell delays:** `rtlq techgen` on the ASAP7 RVT FF Liberty files, without the cells the flow may not use (`--dont-use "*x1p*_ASAP7* *xp*_ASAP7* SDF* ICG*"`); interconnect model `wire:` (square root of the fan-out), fan-out load in its own class, `arch.adder_ripple_frac: 0.1`.
2. **Weights:** designs below 8k cells count 0.35 (a few gates move their error a lot), the real-world cores (ORFS designs, public cores) 2, so that the factors follow real RTL more than the generated families.
3. **Fit:** `rtlq calibrate --truth truth.csv --tech asap7 --ignore-io --cache cache.json --embed rtlq/tech/asap7.yaml`.
4. **Held out:** the I2C and DMA-350 controllers were never in the calibration set; they test the shipped calibration as a user would use it (section 5).

Designs: the generated families are parameterised RTL generators (MAC arrays, crossbars, FIR filters, ChaCha rounds, bitonic sorters, register-file datapaths, DMA controllers, FFT butterflies, parallel CRC, pipelined dividers) at several sizes; the public cores with their sources and commits are listed in [asap7_public_designs.md](asap7_public_designs.md); every design with its numbers is in [asap7_designs.csv](asap7_designs.csv).

## 2. Minimum period over all designs (leave-one-out)

| rtlq model | Designs | MAPE | Bias | Max error | within ±10 % | within ±20 % | Pearson R |
|---|---:|---:|---:|---:|---:|---:|---:|
| word-level operators | 86 | 15.1 % | +4.8 % | 90.5 % | 57 % | 73 % | 0.935 |
| bit-level gates (SOG) | 86 | 19.5 % | +5.6 % | 270.3 % | 35 % | 64 % | 0.951 |
| **ensemble (the estimate rtlq prints)** | 86 | 14.6 % | +4.5 % | 92.0 % | 55 % | 77 % | 0.940 |

Unweighted over all designs. Before calibration (raw ASAP7 cell delays) the word model is 26.9 % off and the SOG model 27.1 %.
Without the `carry` class (adders modelled as pure prefix trees) the ensemble error is 16.8 % instead of 14.6 %: in long chained arithmetic, synthesis leaves part of the carry as a ripple.

**Reading:** the ensemble combines the two models and is the estimate rtlq prints. The largest errors are small benchmarks (a priority encoder of 213 cells: +92 %), where a few gates are a large share of the period; section 3 shows that the error does not grow with design size.

## 3. By design size

| Cells after placement | Designs | MAPE | Bias | Max error |
|---|---:|---:|---:|---:|
| < 10k | 34 | 20.4 % | +8.7 % | 92.0 % |
| 10k - 30k | 17 | 10.4 % | +4.3 % | 40.6 % |
| 30k - 100k | 24 | 10.8 % | +0.4 % | 43.7 % |
| > 100k | 11 | 11.2 % | +0.4 % | 47.4 % |

From 10k cells up the error is about 11 % in every size range, with little bias: the interconnect model keeps up with design size. Below 10k cells the error is larger and rtlq leans pessimistic.

## 4. By design family

| Family | Source | Designs | MAPE | Bias |
|---|---|---:|---:|---:|
| parallel CRC | generated | 3 | 43.9 % | +43.9 % |
| ChaCha rounds | generated | 4 | 21.2 % | -21.2 % |
| small benchmark | rtlq examples | 31 | 20.1 % | +7.6 % |
| ORFS design | ORFS | 6 | 15.8 % | -0.7 % |
| public RTL | public | 11 | 12.3 % | +9.5 % |
| register-file datapath | generated | 4 | 9.2 % | +2.3 % |
| systolic MAC array | generated | 6 | 8.3 % | +8.3 % |
| FFT butterflies | generated | 3 | 6.3 % | -6.3 % |
| pipelined divider | generated | 3 | 5.0 % | -5.0 % |
| crossbar | generated | 4 | 4.4 % | -4.1 % |
| FIR filter | generated | 4 | 4.3 % | -1.9 % |
| DMA controller | generated | 4 | 3.9 % | +0.5 % |
| bitonic sorter | generated | 3 | 3.6 % | -0.7 % |

Two families are systematically off: **parallel CRC** (+44 %: very wide XOR matrices that synthesis balances better than rtlq's XOR trees assume) and **ChaCha rounds** (-21 %: long add-rotate-xor chains that map worse than modelled). Every size of these families errs in the same direction, so the error comes from the logic style, not from the size. Datapath and control designs (DMA controllers, crossbars, FIR, sorters, dividers) are within 4-9 %.

## 5. Held-out designs: I2C and DMA-350

These two controllers (SystemVerilog, [I2C](https://github.com/mrDonf/I2C-Controller), [DMA-350](https://github.com/mrDonf/DMA-Controller)) were not used by the calibration. rtlq ran with the shipped `asap7` technology file, exactly as a user would; the reference is the same ORFS flow, read at three stages.

### 5.1 Minimum period at each stage of the flow

| Design | Cells | rtlq | rtlq time | after synthesis | after CTS + GRT | after detailed route | flow time (to GRT / complete) |
|---|---:|---:|---:|---:|---:|---:|---:|
| APB I2C controller | 12,943 | **637 ps** | 3 s | 559 ps (+14.0 %) | 490 ps (+30.0 %) | 483 ps (+31.9 %) | 6 min / 14 min |
| DMA-350 controller | 108,169 | **2376 ps** | 29 s | 2720 ps (-12.7 %) | 2240 ps (+6.0 %) | 2209 ps (+7.6 %) | 43 min / 112 min |

The percentage is rtlq's error against that stage. rtlq is calibrated to the **CTS + global route** stage, the first one where placement, buffering and gate sizing are done; detailed route changes the period by only 1-2 % from there. **After synthesis** the netlist is not yet repaired: on DMA-350 it is 21 % slower than after placement (unbuffered high-fan-out nets), on I2C 14 %.

* **DMA-350** (108k cells): +6 % after global route, +8 % after detailed route, inside the expected error printed by rtlq (±12 %).
* **I2C** (13k cells): +30 % after global route. The critical register is the right one (next table), and rtlq over-estimates all of the reference's 20 worst endpoints by a similar amount (top-20 arrival bias +14 % on top of a 490 ps period), so the ranking holds; the absolute error is the pessimism seen on small designs (section 3), where timing repair after placement gains more than rtlq's model assumes.

### 5.2 The 20 most critical paths

One path per endpoint bit, top 20 of each side, compared as defined in section 1.4.

| Design | Reference | registers in both top-20 | structures in both top-20 | bits in both top-20 (1 % tolerance) | reference worst: rank in rtlq (bit / register / structure) | same start register | top-20 arrival MAPE | Spearman (bits / registers) |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| APB I2C controller | ORFS after synthesis | 75 % | 75 % | 5 % | 40 / 5 / 5 | 0 % | 1.8 % | 0.87 / 0.90 |
| APB I2C controller | ORFS after CTS + GRT | 65 % | 65 % | 5 % | 1 / 1 / 1 | 0 % | 13.5 % | 0.87 / 0.90 |
| APB I2C controller | ORFS after detailed route | 65 % | 65 % | 5 % | 1 / 1 / 1 | 0 % | 14.1 % | 0.88 / 0.91 |
| APB I2C controller | Vivado implementation (FPGA) | 60 % | 60 % | 10 % | 175 / 55 / 55 | 13 % | - | 0.70 / 0.77 |
| DMA-350 controller | ORFS after synthesis | 95 % | 80 % | 100 % | 175 / 2 / 1 | 0 % | 12.9 % | 0.93 / 0.94 |
| DMA-350 controller | ORFS after CTS + GRT | 90 % | 75 % | 100 % | 33 / 2 / 1 | 0 % | 6.2 % | 0.89 / 0.91 |
| DMA-350 controller | ORFS after detailed route | 90 % | 75 % | 100 % | 34 / 2 / 1 | 0 % | 7.6 % | 0.89 / 0.91 |
| DMA-350 controller | Vivado implementation (FPGA) | 85 % | 45 % | 0 % | - / 2 / 1 | - | - | 0.62 / 0.65 |

**Reading the table:**

* **I2C:** the reference's slowest endpoint (`u_dma_ch.r_req_type[1]`) is rtlq's slowest as well, after global and after detailed route; 13 of the 20 most critical registers are shared, and the order of all matched endpoints correlates at 0.88 (bits) / 0.91 (registers). At bit level only 1 of the reference's 20 worst bits is in rtlq's top 20, but all 20 are in rtlq's top 100: the reference's list is filled by the bits of the command-FIFO pointers (`u_cmd_fifo.r_wptr`, `r_rptr`) and of the controller counter `u_ctrl.r_cnt`, which rtlq ranks between 70 and 93.
* **DMA-350:** the critical structure is the address generator `g_ch[*].u_ch.u_ragen.s_nxt`, rtlq's #1. The design has two identical channels; the reference finds channel 1 slowest, rtlq lists channel 0 first (equal RTL delay), hence rank 33-34 for the exact bit and 2 for the register. With the tie counted, all 20 of the reference's worst bits are in rtlq's top 20, and 18 of the 20 registers are shared.
* **Start register:** rtlq finds the right endpoints, but on these two designs it names another launching register for the worst paths than the reference does (several registers feed the same cone with nearly equal delays; placement decides which one is last). Use the endpoint and the operators of a path, not its exact startpoint.
* **After synthesis** the I2C order differs more (worst bit at rank 40): before placement, unbuffered fan-out changes the order of near-equal paths.
* **Vivado** (Virtex-7 xc7vx485t, 3 ns / 5 ns clock, implementation with routing) is an FPGA flow: carry chains and LUTs make other paths critical (the I2C FIFO mark logic is Vivado's worst, rank 55 in rtlq), so only the ranking is compared, and it still correlates (0.62-0.77). On DMA-350, Vivado keeps the field names of packed structs (`s_nxt[addr][5]`), so only 64 % of the endpoint bits can be matched; at register level the overlap is 85 %.

## 6. Fitted factors

Multipliers of the raw cell delays per delay class, for each rtlq model (1.0 = the Liberty delay as it is):

| Class | word | SOG |
|---|---:|---:|
| logic | 0.844 | 1.243 |
| xor | 0.536 | 0.755 |
| arith | 1.189 | 1.000 |
| mult | 1.111 | 1.000 |
| mux | 0.702 | 0.723 |
| seq | 0.874 | 0.821 |
| wire | 0.894 | 0.932 |
| load | 0.617 | 0.588 |
| carry | 1.277 | 1.000 |

Ensemble weight of the word model: 0.8; interconnect size exponent: word 0.0, SOG 0.25. Read physically: synthesis builds muxes and XOR trees faster than the raw cell sum (0.70, 0.54), long carry chains slower (1.28), and the fan-out load is lighter after buffering and sizing (0.62).

## 7. Per design

*Cells*: instances after placement (including buffers). *Reference*: minimum period after CTS + global route. *rtlq (LOO)*: the ensemble estimate with a calibration fitted **without** that design (the shipped calibration includes it, so it is closer). *word*, *SOG*: the error of each model alone, also leave-one-out. *flow time*: ORFS synthesis to global route, 4 threads. *rtlq time*: one `rtlq analyze` run. A dash: not recorded for that design.

| Design | Family | Cells | Reference | rtlq (LOO) | Error | word | SOG | flow time | rtlq time |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| bench_fsm_seqdet | small benchmark | 107 | 149 ps | 205 ps | 37.2 % | 44.1 % | 12.4 % | 34 s | - |
| bench_add8_reg | small benchmark | 170 | 209 ps | 206 ps | -1.8 % | -1.1 % | -4.2 % | 42 s | - |
| bench_lfsr_gray | small benchmark | 176 | 118 ps | 114 ps | -3.3 % | -4.9 % | 2.9 % | 49 s | - |
| bench_prio_enc32 | small benchmark | 213 | 149 ps | 286 ps | 92.0 % | 90.5 % | 98.5 % | 46 s | - |
| bench_parity64 | small benchmark | 275 | 190 ps | 153 ps | -19.5 % | -23.0 % | -3.3 % | 49 s | - |
| bench_popcount32 | small benchmark | 276 | 423 ps | 632 ps | 49.2 % | 70.0 % | -11.4 % | 48 s | - |
| bench_uart_tx | small benchmark | 324 | 222 ps | 246 ps | 11.0 % | 10.2 % | 14.4 % | 53 s | - |
| bench_crc32_byte | small benchmark | 348 | 223 ps | 266 ps | 19.1 % | 20.4 % | 13.7 % | 60 s | - |
| bench_bcd_add4 | small benchmark | 358 | 694 ps | 781 ps | 12.5 % | 26.2 % | -29.0 % | 74 s | - |
| bench_sat_add16 | small benchmark | 440 | 349 ps | 461 ps | 31.9 % | 33.8 % | 24.5 % | 40 s | - |
| bench_ripple_add32 | small benchmark | 488 | 1060 ps | 574 ps | -45.9 % | -50.6 % | -21.9 % | 47 s | - |
| bench_mul8_reg | small benchmark | 604 | 427 ps | 448 ps | 4.8 % | 5.8 % | 1.2 % | 66 s | - |
| bench_timer32 | small benchmark | 636 | 269 ps | 277 ps | 3.0 % | 2.2 % | 6.3 % | 75 s | - |
| bench_add32_reg | small benchmark | 661 | 299 ps | 306 ps | 2.2 % | 1.5 % | 4.8 % | 52 s | - |
| bench_lzc_norm32 | small benchmark | 818 | 299 ps | 484 ps | 61.9 % | 31.6 % | 270.3 % | 58 s | - |
| bench_ifelse_chain | small benchmark | 1199 | 211 ps | 200 ps | -5.6 % | -3.1 % | -14.9 % | 62 s | - |
| bench_barrel_rot32 | small benchmark | 1297 | 289 ps | 374 ps | 29.6 % | 25.4 % | 47.7 % | 52 s | - |
| bench_sort4 | small benchmark | 1302 | 700 ps | 708 ps | 1.1 % | 3.2 % | -6.7 % | 103 s | - |
| bench_add64_reg | small benchmark | 1342 | 333 ps | 406 ps | 21.9 % | 23.9 % | 14.4 % | 62 s | - |
| bench_max8x16 | small benchmark | 1479 | 668 ps | 699 ps | 4.6 % | 6.7 % | -3.3 % | 100 s | - |
| bench_mul16_reg | small benchmark | 1955 | 558 ps | 548 ps | -1.7 % | -2.3 % | 1.0 % | 119 s | - |
| bench_div16 | small benchmark | 2114 | 2865 ps | 2991 ps | 4.4 % | 1.9 % | 14.7 % | 188 s | - |
| bench_mux64 | small benchmark | 2284 | 267 ps | 241 ps | -9.7 % | -6.4 % | -22.0 % | 93 s | - |
| bench_mac16 | small benchmark | 2431 | 829 ps | 679 ps | -18.0 % | -20.3 % | -8.4 % | 88 s | - |
| bench_alu32 | small benchmark | 2638 | 380 ps | 422 ps | 10.9 % | 12.3 % | 5.5 % | 84 s | - |
| bench_fir8 | small benchmark | 3366 | 1033 ps | 696 ps | -32.7 % | -32.3 % | -34.1 % | 82 s | - |
| bench_regfile16x32 | small benchmark | 3997 | 247 ps | 155 ps | -37.0 % | -36.9 % | -37.3 % | 81 s | - |
| wb_dma | public RTL | 4195 | 263 ps | 396 ps | 50.1 % | 54.5 % | 33.9 % | 144 s | 11.3 s |
| tv80 | public RTL | 5452 | 724 ps | 838 ps | 15.8 % | 12.5 % | 29.8 % | 151 s | 6.1 s |
| bench_mul32_reg | small benchmark | 6450 | 739 ps | 673 ps | -8.9 % | -7.9 % | -13.0 % | 271 s | - |
| bench_pipe_mul32 | small benchmark | 6794 | 638 ps | 579 ps | -9.2 % | -11.6 % | 1.0 % | 284 s | - |
| bench_dot4_fixed | small benchmark | 7522 | 947 ps | 1158 ps | 22.3 % | 24.5 % | 14.0 % | 159 s | - |
| bench_matvec4 | small benchmark | 8101 | 664 ps | 732 ps | 10.2 % | 10.7 % | 8.5 % | 274 s | - |
| xbar_8x8_w32 | crossbar | 8937 | 490 ps | 464 ps | -5.3 % | -4.0 % | -10.3 % | - | 3.3 s |
| rfcpu_l1_r32_w32 | register-file datapath | 11689 | 580 ps | 628 ps | 8.1 % | 5.9 % | 17.4 % | 157 s | 2.7 s |
| divpipe_w32_s4_l2 | pipelined divider | 15254 | 1342 ps | 1290 ps | -3.9 % | -0.5 % | -16.2 % | 415 s | 23.1 s |
| dmactl_c8 | DMA controller | 16187 | 870 ps | 934 ps | 7.3 % | 10.0 % | -2.8 % | 349 s | 5.1 s |
| sha256 | public RTL | 16441 | 979 ps | 1006 ps | 2.8 % | 4.0 % | -1.9 % | 293 s | 3.1 s |
| fir_t16_w12_p0 | FIR filter | 16562 | 923 ps | 968 ps | 4.9 % | 6.8 % | -2.1 % | 246 s | 10.4 s |
| chacha_l1_r1 | ChaCha rounds | 17362 | 2429 ps | 2066 ps | -15.0 % | -14.9 % | -15.3 % | 421 s | 16.0 s |
| crc_d256_k4 | parallel CRC | 17460 | 2006 ps | 2821 ps | 40.6 % | 45.5 % | 22.5 % | - | 16.9 s |
| axi_crossbar | public RTL | 18046 | 418 ps | 488 ps | 16.7 % | 18.2 % | 10.8 % | 334 s | 7.5 s |
| aes | ORFS design | 18990 | 369 ps | 371 ps | 0.3 % | -1.1 % | 6.3 % | 579 s | - |
| rfcpu_l2_r32_w32_mul | register-file datapath | 22810 | 875 ps | 858 ps | -1.9 % | -2.9 % | 2.2 % | 374 s | 4.9 s |
| des_perf | public RTL | 23127 | 281 ps | 273 ps | -2.7 % | -3.8 % | 1.8 % | 391 s | 1.5 s |
| picorv32 | ORFS design | 23237 | 777 ps | 694 ps | -10.7 % | -9.6 % | -14.9 % | 593 s | - |
| ibex | ORFS design | 23831 | 966 ps | 1272 ps | 31.7 % | 30.5 % | 36.6 % | 1960 s | - |
| sysmac_6x6_w8 | systolic MAC array | 23980 | 476 ps | 534 ps | 12.2 % | 7.8 % | 32.1 % | 406 s | 10.5 s |
| aes_inv | public RTL | 24025 | 456 ps | 416 ps | -8.8 % | -10.5 % | -1.7 % | 410 s | 1.7 s |
| xbar_16x16_w32 | crossbar | 26628 | 602 ps | 578 ps | -4.0 % | -4.7 % | -1.3 % | 607 s | 4.2 s |
| fftbf_p8_w16 | FFT butterflies | 28082 | 924 ps | 884 ps | -4.3 % | -4.8 % | -2.6 % | 533 s | 18.0 s |
| cv32e40p | public RTL | 30149 | 943 ps | 1132 ps | 20.0 % | 18.2 % | 27.6 % | 542 s | 11.5 s |
| wb_conmax | public RTL | 30682 | 492 ps | 498 ps | 1.2 % | -3.9 % | 24.3 % | 565 s | 19.0 s |
| dmactl_c16 | DMA controller | 31766 | 920 ps | 934 ps | 1.5 % | 3.9 % | -7.6 % | 599 s | 11.7 s |
| bsort_n16_w32_e2 | bitonic sorter | 33510 | 619 ps | 622 ps | 0.5 % | 6.5 % | -20.4 % | 801 s | 7.3 s |
| sha512 | public RTL | 33935 | 1174 ps | 1126 ps | -4.1 % | -2.7 % | -9.6 % | 513 s | 8.4 s |
| sysmac_8x8_w8 | systolic MAC array | 42108 | 475 ps | 535 ps | 12.7 % | 8.2 % | 33.2 % | 734 s | 28.4 s |
| xbar_16x16_w64 | crossbar | 47271 | 642 ps | 592 ps | -7.8 % | -8.4 % | -5.2 % | 816 s | 4.4 s |
| tinyrocket | public RTL | 54790 | 848 ps | 944 ps | 11.4 % | 11.3 % | 11.8 % | 1005 s | 25.8 s |
| divpipe_w64_s8_l2 | pipelined divider | 55374 | 3588 ps | 3206 ps | -10.6 % | -3.6 % | -34.1 % | 1679 s | 112.5 s |
| fftbf_p16_w16 | FFT butterflies | 55731 | 945 ps | 885 ps | -6.3 % | -6.9 % | -4.0 % | 1444 s | 35.2 s |
| fir_t32_w16_p0 | FIR filter | 55827 | 1178 ps | 1094 ps | -7.1 % | -5.2 % | -14.2 % | 1075 s | 32.5 s |
| jpeg | ORFS design | 55958 | 605 ps | 585 ps | -3.2 % | -7.8 % | 17.3 % | 885 s | - |
| tpu | ORFS design | 57129 | 730 ps | 828 ps | 13.4 % | 14.2 % | 10.3 % | 1207 s | - |
| chacha_l2_r2 | ChaCha rounds | 57540 | 5468 ps | 4050 ps | -25.9 % | -26.5 % | -23.6 % | 2633 s | 76.1 s |
| ethmac | ORFS design | 59774 | 741 ps | 476 ps | -35.7 % | -34.5 % | -40.3 % | 1828 s | - |
| fir_t32_w16_p1 | FIR filter | 61203 | 716 ps | 710 ps | -0.8 % | 4.7 % | -20.0 % | 1430 s | 32.1 s |
| dmactl_c32 | DMA controller | 62166 | 984 ps | 938 ps | -4.7 % | -3.1 % | -11.0 % | 1169 s | 18.6 s |
| divpipe_w64_s4_l4 | pipelined divider | 63563 | 1676 ps | 1668 ps | -0.5 % | 6.9 % | -25.3 % | 1421 s | 225.9 s |
| chacha_l4_r1 | ChaCha rounds | 66039 | 2522 ps | 2066 ps | -18.1 % | -18.2 % | -17.6 % | 2000 s | 77.3 s |
| biriscv | public RTL | 66071 | 1429 ps | 1458 ps | 2.1 % | 3.4 % | -3.2 % | 1790 s | 23.9 s |
| crc_d512_k8 | parallel CRC | 66707 | 3878 ps | 5574 ps | 43.7 % | 48.6 % | 25.7 % | 1741 s | 64.5 s |
| rfcpu_l4_r32_w64 | register-file datapath | 67901 | 678 ps | 778 ps | 14.8 % | 14.2 % | 17.4 % | 988 s | 8.8 s |
| bsort_n32_w32_e3 | bitonic sorter | 92439 | 873 ps | 907 ps | 3.9 % | 10.0 % | -17.3 % | 1767 s | 23.0 s |
| sysmac_12x12_w8 | systolic MAC array | 92651 | 489 ps | 535 ps | 9.4 % | 4.7 % | 30.1 % | 1877 s | 57.5 s |
| fftbf_p32_w16 | FFT butterflies | 110480 | 967 ps | 886 ps | -8.3 % | -9.1 % | -5.2 % | 2398 s | 56.1 s |
| dmactl_c64 | DMA controller | 113184 | 1138 ps | 1116 ps | -1.9 % | -5.9 % | 15.9 % | 1526 s | 42.5 s |
| rfcpu_l8_r64_w32 | register-file datapath | 113412 | 720 ps | 634 ps | -12.0 % | -15.0 % | 1.1 % | 1923 s | 13.6 s |
| fir_t64_w16_p1 | FIR filter | 122270 | 863 ps | 825 ps | -4.5 % | 1.7 % | -25.8 % | 3026 s | 50.1 s |
| sysmac_8x8_w16 | systolic MAC array | 123593 | 673 ps | 696 ps | 3.4 % | -1.0 % | 23.0 % | 2347 s | 72.7 s |
| crc_d1024_k8 | parallel CRC | 133501 | 7504 ps | 11058 ps | 47.4 % | 52.3 % | 29.4 % | 4303 s | 86.1 s |
| bsort_n64_w16_e2 | bitonic sorter | 134881 | 532 ps | 497 ps | -6.5 % | -5.6 % | -10.1 % | 1918 s | 35.7 s |
| xbar_32x32_w64 | crossbar | 153305 | 786 ps | 792 ps | 0.7 % | -1.0 % | 7.5 % | 1751 s | 11.3 s |
| sysmac_16x16_w8 | systolic MAC array | 160835 | 498 ps | 535 ps | 7.5 % | 2.9 % | 28.4 % | 3031 s | 97.6 s |
| chacha_l8_r2 | ChaCha rounds | 227977 | 5486 ps | 4064 ps | -25.9 % | -26.7 % | -22.6 % | 4870 s | 257.1 s |
| sysmac_20x20_w8 | systolic MAC array | 257576 | 511 ps | 535 ps | 4.8 % | 0.1 % | 25.7 % | 4482 s | 128.1 s |

## 8. Runtime

Over the 47 designs where both were recorded: the flow from synthesis to global route took 17.6 h in total (4 threads per design), rtlq 31.4 min (34x less). Detailed route adds as much again on large designs (DMA-350: 43 min to global route, 112 min in total, 12.5 GB of memory).

## 9. Known limitations

* **XOR-dominated logic** (parallel CRC): over-estimated by about 40 %.
* **Add-rotate-xor chains** (ChaCha): under-estimated by about 20 %.
* **Small designs (< 10k cells)**: about 20 % error, leaning pessimistic.
* **Identical instances** (generate loops, channel arrays): rtlq cannot know which copy placement makes slowest; its ranking is reliable per structure, not per copy.
* **Startpoints** of near-equal paths can differ from the reference (section 5.2).
* **Not modelled**: asynchronous-reset recovery checks, clock skew, hold, I/O timing (`--ignore-io`), congestion detours.

## 10. Repeating the comparison with your own flow

1. Run your flow on a design and export the setup slack of every register data pin, and the minimum period (period - worst slack over those pins).
2. Run `rtlq analyze ... --ignore-io --critical-paths 200 --json rtlq.json` on the same RTL; `estimate.nominal_min_period_ps` is the estimate and `endpoint_bits` gives `[slack, arrival, startpoint]` for every register bit (required period = clock period - slack).
3. Match the endpoints by register bit name as in section 1.3 and compute the metrics of section 1.4.
4. With 20-30 such designs, `rtlq calibrate` fits rtlq to your flow (README section 6.6).

