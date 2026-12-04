# rtlq compared with synthesis on NanGate45 / Sky130 and with Vivado

This page describes the first evaluation of rtlq: a timing-driven open-source synthesis flow on NanGate45 and Sky130 HD, three real designs held out from the calibration, and an independent cross-check against Vivado. The reference scripts and raw results are not part of this repository.

## 1. How the comparison was made

| Item | Setting |
|---|---|
| ASIC reference | Yosys `synth -booth` (Kogge-Stone carry logic), delay-oriented ABC mapping onto the library (`strash; balance; dch -f; map -D; topo; buffer -p; upsize; dnsize`), then a static timing analysis with the Liberty NLDM tables: delay and slew from the actual load, worst of rise / fall, buffer trees where `max_capacitance` is exceeded. No placement, no wires. |
| Libraries | NanGate45 Open Cell Library, typical; SkyWater SKY130 `sky130_fd_sc_hd`, tt_025C_1v80 |
| Designs | The 31 benchmarks of `examples/bench` (adders, multipliers, MAC, divider, ALU, FSM, shifters, muxes, CRC, popcount, sort, and typical LLM coding styles); held out: three SystemVerilog controllers, [DMA-350](https://github.com/mrDonf/DMA-Controller), [APB I2C](https://github.com/mrDonf/I2C-Controller), [DDR4](https://github.com/mrDonf/DDR4-Memory-Controller) |
| Minimum period | Register-to-register: the largest arrival + setup over the register inputs |
| rtlq | `rtlq analyze <design> --tech nangate45` (or `sky130hd`), default options |
| Cross-check | Vivado 2022.2, Virtex-7 `xc7vx485tffg1761-2`, out-of-context `synth_design` at a 2 ns clock; minimum period = requirement - slack of the worst register path. An FPGA flow, so only rankings and correlations are compared. |

Metrics: error = `rtlq / reference - 1`; MAPE = mean absolute error; Pearson R and Spearman ρ between the periods of all designs; **leave-one-out**: each benchmark predicted by a calibration fitted on the other 30. The NanGate45 calibration shipped with rtlq was fitted on these 31 benchmarks; Sky130 HD reuses the NanGate45 factors unchanged.

## 2. The 31 benchmarks (NanGate45)

| Setting | Pearson R | Spearman ρ | MAPE |
|---|---:|---:|---:|
| NanGate45, uncalibrated (word) | 0.968 | 0.898 | 21.8 % |
| NanGate45, calibrated, **leave-one-out**, ensemble | 0.987 | 0.932 | **14.1 %** |
| Sky130 HD, factors transferred from NanGate45 (ensemble) | 0.860 | 0.748 | 21.3 % |

Leave-one-out per model: word 17.43 %, SOG 15.39 %, ensemble 14.08 % (weight of the word model 0.4). With the shipped calibration (the design itself in the fit) the error is 12.1 %. On Sky130 HD, with the NanGate45 factors unchanged, the error is 21 %: a new library needs its own calibration (README section 6.6).

Per-endpoint arrival times correlate at R ≈ 0.99 on average, and the reference's critical endpoint is rtlq's first in 30 of the 31 designs and within its first two in all of them.

| Design | Cells | Reference | rtlq (LOO) | Error | rtlq (shipped) | Error | synthesis + STA | rtlq |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| fsm_seqdet | 60 | 310 ps | 340 ps | +9.7 % | 336 ps | +8.6 % | 2.0 s | 1.1 s |
| lfsr_gray | 78 | 331 ps | 301 ps | -9.1 % | 304 ps | -8.2 % | 1.8 s | 1.1 s |
| add8_reg | 113 | 378 ps | 347 ps | -8.3 % | 349 ps | -7.6 % | 1.6 s | 0.9 s |
| uart_tx | 228 | 382 ps | 433 ps | +13.4 % | 419 ps | +9.7 % | 1.6 s | 1.1 s |
| add32_reg | 652 | 474 ps | 436 ps | -8.2 % | 441 ps | -7.1 % | 2.0 s | 1.0 s |
| sat_add16 | 320 | 483 ps | 775 ps | +60.4 % | 753 ps | +55.9 % | 1.4 s | 1.1 s |
| crc32_byte | 391 | 496 ps | 724 ps | +46.0 % | 691 ps | +39.3 % | 2.0 s | 0.8 s |
| timer32 | 636 | 503 ps | 518 ps | +3.0 % | 517 ps | +2.7 % | 2.2 s | 1.0 s |
| regfile16x32 | 3,969 | 504 ps | 347 ps | -31.1 % | 362 ps | -28.1 % | 2.8 s | 0.9 s |
| mux64 | 1,472 | 519 ps | 562 ps | +8.3 % | 558 ps | +7.5 % | 2.2 s | 1.1 s |
| add64_reg | 1,634 | 537 ps | 485 ps | -9.7 % | 492 ps | -8.4 % | 2.8 s | 1.0 s |
| barrel_rot32 | 1,067 | 593 ps | 831 ps | +40.3 % | 805 ps | +35.9 % | 1.7 s | 0.9 s |
| parity64 | 276 | 602 ps | 480 ps | -20.3 % | 514 ps | -14.7 % | 3.4 s | 1.2 s |
| ifelse_chain | 809 | 642 ps | 460 ps | -28.4 % | 480 ps | -25.2 % | 2.0 s | 1.2 s |
| prio_enc32 | 105 | 714 ps | 719 ps | +0.7 % | 718 ps | +0.6 % | 1.4 s | 0.9 s |
| alu32 | 2,236 | 717 ps | 736 ps | +2.7 % | 726 ps | +1.3 % | 3.1 s | 1.1 s |
| popcount32 | 337 | 770 ps | 930 ps | +20.7 % | 900 ps | +16.9 % | 2.2 s | 1.5 s |
| mul8_reg | 704 | 941 ps | 907 ps | -3.6 % | 909 ps | -3.4 % | 3.4 s | 1.1 s |
| bcd_add4 | 261 | 986 ps | 982 ps | -0.5 % | 973 ps | -1.4 % | 1.4 s | 0.7 s |
| lzc_norm32 | 532 | 999 ps | 1314 ps | +31.5 % | 1227 ps | +22.8 % | 2.2 s | 0.9 s |
| mul16_reg | 2,762 | 1144 ps | 1129 ps | -1.3 % | 1130 ps | -1.2 % | 4.0 s | 1.3 s |
| sort4 | 1,455 | 1182 ps | 1033 ps | -12.6 % | 1044 ps | -11.6 % | 3.0 s | 1.4 s |
| max8x16 | 1,571 | 1186 ps | 1022 ps | -13.8 % | 1034 ps | -12.8 % | 2.0 s | 1.1 s |
| pipe_mul32 | 11,183 | 1280 ps | 1276 ps | -0.3 % | 1278 ps | -0.2 % | 12.8 s | 5.0 s |
| matvec4 | 12,900 | 1378 ps | 1493 ps | +8.4 % | 1475 ps | +7.1 % | 10.4 s | 4.0 s |
| ripple_add32 | 248 | 1380 ps | 1060 ps | -23.2 % | 1132 ps | -18.0 % | 1.0 s | 1.2 s |
| mul32_reg | 9,909 | 1386 ps | 1377 ps | -0.7 % | 1377 ps | -0.7 % | 11.7 s | 3.4 s |
| fir8 | 5,898 | 1431 ps | 1428 ps | -0.2 % | 1417 ps | -1.0 % | 10.3 s | 3.6 s |
| mac16 | 3,310 | 1484 ps | 1384 ps | -6.8 % | 1393 ps | -6.2 % | 4.0 s | 1.3 s |
| dot4_fixed | 11,564 | 1950 ps | 2091 ps | +7.2 % | 2087 ps | +7.1 % | 15.2 s | 3.8 s |
| div16 | 4,508 | 5349 ps | 5010 ps | -6.3 % | 5043 ps | -5.7 % | 14.5 s | 3.4 s |

*rtlq (LOO)*: calibration fitted without that design; *rtlq (shipped)*: `--tech nangate45` as installed. Most designs are within ±10 %. The largest errors are small blocks where synthesis restructures the logic more than rtlq's operator models assume: the saturating adder (`sat_add16`, +60 %: the overflow test and the add are merged), the CRC XOR matrix (`crc32_byte`, +46 %) and the barrel rotator (`barrel_rot32`, +40 %) are over-estimated; the register-file read mux (`regfile16x32`, -31 %), the long if-else chain (`ifelse_chain`, -28 %) and the hand-written ripple adder (`ripple_add32`, -23 %) are under-estimated. Above 5k cells (multipliers, FIR, dot product, matrix-vector) every design is within ±9 %.

## 3. Real designs held out from the calibration (NanGate45)

| Design | Cells after synthesis | Reference | rtlq | Error | Endpoint correlation | Reference's critical register: rank in rtlq | Critical registers in both top-10 | rtlq | synthesis + STA |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| DMA-350 | 102,321 | 3623 ps | 3938 ps | +8.7 % | 0.902 | 3 | 8 / 10 | 26.5 s | 177 s |
| I2C | 10,576 | 1057 ps | 1146 ps | +8.4 % | 0.887 | 3 | 5 / 10 | 2.6 s | 18 s |
| DDR4 | 462,359 | 5983 ps | 6622 ps | +10.7 % | 0.997 | 6 | 5 / 10 | 34.1 s | 660 s |

*Endpoint correlation*: Pearson R of the required period over all matched register groups. On all three designs rtlq is 8-11 % above the reference (pessimistic), finds the reference's critical register within its first 3-6 and shares 5-8 of the 10 most critical registers. On DDR4 the reference's worst register is a bank timer (`g_bank[14].u_bank_machine.act_timer_q`) and rtlq's the scheduler's `act_block_s_q`, which feeds it.

## 4. Cross-check against Vivado (Virtex-7)

rtlq runs its ASIC models (NanGate45); Vivado is an independent synthesis of the same RTL. Because the technologies differ, the comparison is about ranking: does rtlq order designs and endpoints like a real synthesis tool?

| Metric | Result |
|---|---|
| Correlation of minimum periods over 34 designs | Pearson R = 0.966, Spearman ρ = 0.864 |
| Mean per-endpoint arrival correlation | 0.94 |
| Vivado's critical endpoint within rtlq's first 1 / first 5 | 84 % / 97 % of the designs |
| Runtime, all designs | rtlq 139 s, Vivado synthesis 3,778 s |

Endpoint metrics were measured when the cross-check was run; the periods above are the current rtlq values.

| Design | Vivado | rtlq (NanGate45) |
|---|---:|---:|
| lfsr_gray | 828 ps | 304 ps |
| add8_reg | 1089 ps | 349 ps |
| regfile16x32 | 1231 ps | 362 ps |
| fsm_seqdet | 1239 ps | 336 ps |
| crc32_byte | 1325 ps | 691 ps |
| add32_reg | 1407 ps | 441 ps |
| mul16_reg | 1538 ps | 1130 ps |
| mux64 | 1581 ps | 558 ps |
| uart_tx | 1657 ps | 419 ps |
| ifelse_chain | 1677 ps | 480 ps |
| parity64 | 1792 ps | 514 ps |
| add64_reg | 1831 ps | 492 ps |
| barrel_rot32 | 1877 ps | 805 ps |
| prio_enc32 | 1977 ps | 718 ps |
| timer32 | 2609 ps | 517 ps |
| mac16 | 2772 ps | 1393 ps |
| sat_add16 | 2780 ps | 753 ps |
| mul32_reg | 2883 ps | 1377 ps |
| pipe_mul32 | 2883 ps | 1278 ps |
| popcount32 | 2929 ps | 900 ps |
| mul8_reg | 3119 ps | 909 ps |
| bcd_add4 | 3242 ps | 973 ps |
| lzc_norm32 | 3347 ps | 1227 ps |
| alu32 | 3412 ps | 726 ps |
| apb_i2c | 4473 ps | 1146 ps |
| sort4 | 4673 ps | 1044 ps |
| ripple_add32 | 4740 ps | 1132 ps |
| max8x16 | 4854 ps | 1034 ps |
| matvec4 | 5377 ps | 1475 ps |
| dot4_fixed | 9313 ps | 2087 ps |
| fir8 | 10153 ps | 1417 ps |
| div16 | 17660 ps | 5043 ps |
| dma_top | 18276 ps | 3938 ps |
| ddr4_ctrl_top | 25507 ps | 6622 ps |

The ratio between the two columns is not constant (FPGA carry chains make adders relatively fast, LUTs make wide logic relatively slow), which is why only correlations are reported.

