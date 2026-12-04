# rtlq accuracy on ASAP7 (OpenROAD-flow-scripts reference)

Reference: OpenROAD-flow-scripts, ASAP7 7.5-track RVT, BC (FF) corner, flat synthesis with timing-driven ABC, utilisation 60 %, register-to-register minimum period after CTS + global route (global-route parasitics). Clock target 0.75 x the raw rtlq estimate, so that synthesis and repair are pushed; the minimum period is period - worst setup slack over the register data pins.

## Summary

* **86 designs** with an OpenROAD reference (38 generated, 6 ORFS designs, 11 public RTL cores, 31 small examples), 107 to 257,576 cells after placement.
* **Minimum period, leave-one-out:** 14.6 % MAPE over all designs, **10.7 %** for the 52 designs of 10k cells and more (bias +1.7 %), 13.6 % for the 17 real-world cores (bias +5.9 %).
* **Held-out designs** (never seen by the calibration): see section 5.
* rtlq runs in seconds to a minute, the OpenROAD flow to global route in minutes to an hour.

rtlq: `--tech asap7 --ignore-io`. Errors are **leave-one-out** (each design predicted by a calibration fitted on all the others), `error = rtlq / reference - 1`.

## How this calibration was built

The general method is in [README section 3.6](../../README.md#36-step-5-calibration-and-ensemble). For ASAP7:

1. **Cell delays.** `rtlq techgen` on the ASAP7 RVT FF Liberty files, without the cells ORFS may not use (`--dont-use "*x1p*_ASAP7* *xp*_ASAP7* SDF* ICG*"`); interconnect model `wire:` (square root of the fan-out), fan-out load in its own class, `arch.adder_ripple_frac: 0.1`.
2. **Reference runs.** Every design through ORFS (synthesis, floorplan, placement, CTS, global route) at a clock of 0.75 x the raw rtlq estimate; minimum period = period - worst setup slack over the register data pins (asynchronous-reset recovery checks excluded). Runs whose timing was not valid (no clock found, failed step) were fixed and run again, not dropped.
3. **Designs.** 86 designs: 38 generated families (MAC arrays, crossbars, FIR, ChaCha, sorters, register-file datapaths, DMA controllers, FFT, CRC, dividers) at several sizes, the 6 ORFS example designs, 11 public cores (sources and commits in [asap7_public_designs.md](asap7_public_designs.md)) and the 31 small benchmarks of `examples/bench`.
4. **Weights.** Designs below 8k cells count 0.35 (their period is short, so a few gates move the error a lot) and the real-world cores (ORFS designs, public cores) count 2, so the factors follow real RTL rather than the generated families.
5. **Fit.** `rtlq calibrate --truth truth.csv --tech asap7 --ignore-io --cache cache.json --embed rtlq/tech/asap7.yaml`: one factor per delay class for each representation, the wire size exponent, the ensemble weight, and the leave-one-out error reported below.
6. **Held out.** I2C and DMA-350 were never in the calibration; they are the test of section 5.

## 1. Minimum period, leave-one-out

Unweighted over all designs (the calibration itself weights designs below 8k cells by 0.35 and the real-world RTL by 2).

| Model | Designs | MAPE | Bias | Max error | within ±10 % | within ±20 % | Pearson R |
|---|---:|---:|---:|---:|---:|---:|---:|
| word-level | 86 | 15.1 % | +4.8 % | 90.5 % | 57 % | 73 % | 0.935 |
| SOG (bit-level) | 86 | 19.5 % | +5.6 % | 270.3 % | 35 % | 64 % | 0.951 |
| ensemble (default) | 86 | 14.6 % | +4.5 % | 92.0 % | 55 % | 77 % | 0.940 |

Uncalibrated (raw ASAP7 cell delays): word MAPE 26.9 %, SOG MAPE 27.1 %.
Without the `carry` class (prefix-only adders, ablation): ensemble LOO MAPE 16.8 % instead of 14.6 %.

## 2. By design size

| Cells after placement | Designs | MAPE | Bias | Max error |
|---|---:|---:|---:|---:|
| < 10k | 34 | 20.4 % | +8.7 % | 92.0 % |
| 10k - 30k | 17 | 10.4 % | +4.3 % | 40.6 % |
| 30k - 100k | 24 | 10.8 % | +0.4 % | 43.7 % |
| > 100k | 11 | 11.2 % | +0.4 % | 47.4 % |

## 3. By design family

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

## 4. Fitted factors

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

Ensemble weight of the word model: 0.8; interconnect size exponent: word 0.0, SOG 0.25.

## 5. Held-out designs: I2C and DMA-350 (not in the calibration)

### Minimum period

| Design | rtlq | rtlq time | after synthesis | error | after CTS + GRT | error | after detailed route | error | ORFS time (to GRT / full) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| i2c (12943 cells) | 637 ps | 3 s | 559 ps | 14.0 % | 490 ps | 30.0 % | 483 ps | 31.9 % | 380 s / 847 s |
| dma (108169 cells) | 2376 ps | 29 s | 2720 ps | -12.7 % | 2240 ps | 6.0 % | 2209 ps | 7.6 % | 2583 s / 6748 s |

### Top-20 critical paths (one per endpoint bit)

| Design | Reference | registers in both top-20 | structures in both top-20 | bits in both top-20 (1 % tolerance) | reference worst: rank in rtlq (bit / register / structure) | top-20 arrival MAPE | Spearman, all endpoints (bits / registers) |
|---|---|---:|---:|---:|---:|---:|---:|
| i2c | ORFS after synthesis | 75 % | 75 % | 5 % | 40 / 5 / 5 | 1.8 % | 0.87 / 0.90 |
| i2c | ORFS after CTS + GRT | 65 % | 65 % | 5 % | 1 / 1 / 1 | 13.5 % | 0.87 / 0.90 |
| i2c | ORFS after detailed route | 65 % | 65 % | 5 % | 1 / 1 / 1 | 14.1 % | 0.88 / 0.91 |
| i2c | Vivado implementation | 60 % | 60 % | 10 % | 175 / 55 / 55 | - | 0.70 / 0.77 |
| dma | ORFS after synthesis | 95 % | 80 % | 100 % | 175 / 2 / 1 | 12.9 % | 0.93 / 0.94 |
| dma | ORFS after CTS + GRT | 90 % | 75 % | 100 % | 33 / 2 / 1 | 6.2 % | 0.89 / 0.91 |
| dma | ORFS after detailed route | 90 % | 75 % | 100 % | 34 / 2 / 1 | 7.6 % | 0.89 / 0.91 |
| dma | Vivado implementation | 85 % | 45 % | 0 % | None / 2 / 1 | - | 0.62 / 0.65 |

*Register*: a signal (all its bits). *Structure*: a register with the indices of generate blocks / instance arrays replaced by `*` (`g_ch[*].u_ch.u_ragen.s_nxt`): identical instances have identical RTL timing and only placement decides which copy is slower. *1 % tolerance*: a reference top-20 bit counts when its rtlq estimate is within 1 % of rtlq's 20th worst (rtlq gives the bits of a register cone the same delay, so their order is a tie).


Vivado (xc7vx485t) is an FPGA flow: LUTs and carry chains rank paths differently, so only the ranking is compared. Packed-struct registers keep their field names in Vivado, so they are matched per register only.

## 6. Per design

| Design | Family | Cells | Reference | rtlq (LOO) | Error | word | SOG | ORFS time | rtlq time |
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

Runtime over 47 designs: ORFS synthesis to global route 17.6 h in total (4 threads), rtlq 31.4 min (34x faster).

## 7. Known limitations

* **XOR-dominated logic** (parallel CRC): ABC only partly balances very long XOR chains; rtlq over-estimates by ~40 %.
* **ChaCha-style add-rotate-xor rounds**: under-estimated by ~20 % (the adder/XOR interleaving maps worse than modelled).
* **Small designs (< 10k cells)**: absolute delays are short, so the relative error is larger (~20 % MAPE).
* **Identical instances** (generate loops, channel arrays): rtlq cannot know which copy placement makes slowest; ranking is reliable per structure, not per copy.
* **Not modelled**: asynchronous-reset recovery checks, clock skew, hold, I/O timing (`--ignore-io`), congestion-driven detours.

