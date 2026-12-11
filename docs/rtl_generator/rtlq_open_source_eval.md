# rtlq on open-source IPs: comparison with OpenSTA and Vivado

This page compares what `rtlq analyze` predicts from the RTL of five open-source IPs with two
references:
- OpenSTA timing in an ASIC flow (OpenROAD-flow-scripts on ASAP7): the minimum period and the
  critical paths;
- Vivado post-synthesis timing on an FPGA: the critical paths only. An FPGA and a 7 nm standard-cell
  library are different technologies, so their periods are not compared.

It belongs with:
- [timing_info.md](timing_info.md): the operator timing info used by the `rtl-generator` skill;
- [trial_results.md](trial_results.md): the trial of the skill.

The trial uses rtlq to check generated RTL, so this page shows how far that check can be trusted on
RTL written by others.

## Summary

* **Minimum period: rtlq tracks the ASIC flow closely.** Against OpenSTA after CTS and global
  route:
  - the SHA-256 cores and the Wishbone interconnect are within 1-3 %;
  - the RISC-V core and the UART are 18-23 % pessimistic;
  - over the five IPs: mean absolute error 9.4 %, never optimistic, Pearson R = 0.98.
* **rtlq sees routing that synthesis-only STA misses.** On `wb_conmax`:
  - OpenSTA right after synthesis gives 355 ps;
  - after placement and routing the interconnect needs 492 ps;
  - rtlq, calibrated on routed results, says 498 ps.
* **Critical paths, against OpenSTA after global route.** The 20 most critical paths of each IP
  were compared, 100 in total:
  - **72 of 100** end at a register that rtlq also has among its 20 most critical;
  - **27 of 100** match completely: same end register and same start register.
* **Vivado does no better on the same 100 ASIC paths.** Vivado synthesis matches 71 end registers
  and 21 complete paths.
* **The worst path.** OpenSTA's single worst path is matched exactly by rtlq in both SHA-256 IPs,
  as rtlq's 2nd path. In `cv32e40p` and `wb_conmax` its end register is 7th and 11th in rtlq. In the
  UART, rtlq misses it.
* **Why complete matches are rarer than end-register matches.** The critical paths of a register
  are often nearly equal. Two tools then pick a different start register in the same block, for
  example `s15.msel.pri_out` and `s15.msel.arb3.state` in `wb_conmax`.
* **Speed.** rtlq took 3-17 s per IP. Vivado synthesis took 56-355 s, and the ASIC flow to global
  route 280-565 s.

## 1. Scope

| IP | Source | Top | Function | ASIC cells after GRT | Register bits |
|---|---|---|---|---:|---:|
| `cv32e40p` | [openhwgroup/cv32e40p](https://github.com/openhwgroup/cv32e40p) (b353438) | `cv32e40p_core` | RV32IMC CPU core, 4-stage pipeline, FPU off | 30,149 | 2,125 |
| `sha256` | [secworks/sha256](https://github.com/secworks/sha256) (9242d91) | `sha256` | SHA-256 core with its 32-bit register interface | 16,441 | 1,805 |
| `wb_conmax` | [freecores/wb_conmax](https://github.com/freecores/wb_conmax) (c2597a1) | `wb_conmax_top` | Wishbone interconnect matrix, 8 masters x 16 slaves, priority arbiters | 30,682 | 786 |
| `sha256_core` | [secworks/sha256](https://github.com/secworks/sha256) (ccb3c08) | `sha256_core` | the SHA-256 core alone (the reference of the skill trial) | 12,916 | 1,034 |
| `uart16550` | [freecores/uart16550](https://github.com/freecores/uart16550) (2b0ad80) | `uart_top` | 16550-compatible UART, 32-bit Wishbone | 4,504 | 305 |

Register bits are counted as compared: a memory counts as one endpoint per write port.

**Only IPs with complete results are included.** That means an rtlq run, OpenSTA after synthesis
and after global route, and a finished Vivado synthesis.

**Calibration status.** rtlq's ASAP7 model is calibrated on 86 designs
([benchmarks/asap7.md](../benchmarks/asap7.md)):
- `cv32e40p`, `sha256` and `wb_conmax` are among them, so their **leave-one-out** estimate is given
  as well: the estimate with a calibration that never saw the design;
- `sha256_core` is the core inside `sha256`;
- `uart16550` was never used in any calibration.

## 2. Flows and definitions

| Flow | Tool | Settings |
|---|---|---|
| rtlq | `rtlq analyze -f design.f --top <top> --tech asap7 --ignore-io --critical-paths 5000 --json rtlq.json` | the installed ASAP7 calibration; 4 threads. 5,000 traced paths give every register the start register of its worst path; the estimate does not depend on this option |
| OpenSTA, after synthesis | OpenROAD-flow-scripts (Yosys 0.68+, OpenROAD / OpenSTA), ASAP7 7.5-track RVT, FF corner | flat timing-driven synthesis; register-to-register STA of the mapped netlist, no wires, no repair |
| OpenSTA, after CTS + global route | same run | utilisation 60 %, placement density 0.70, timing repair after placement and CTS; global-route parasitics, propagated clock |
| Vivado | Vivado 2025.2 | out-of-context `synth_design` on Virtex-7 `xc7vx485tffg1761-2`, 1 thread; worst path of up to 5,000 endpoints, with its start register. Used for the critical paths only |

OpenSTA's worst path into every register endpoint, with its start register, was reported from the
same databases (`find_timing_paths`, one path per endpoint).

The ASIC clock was:
- 945 ps (`cv32e40p`), 688 ps (`sha256`), 507 ps (`wb_conmax`): 0.75 times rtlq's raw estimate,
  as in the calibration set;
- 330 ps (`sha256_core`), 210 ps (`uart16550`): as in the trial.

Every clock is tight enough that synthesis and repair work on timing. Inputs and outputs are not
timed in any flow; only register-to-register paths count.

| Term | Definition |
|---|---|
| Minimum period | clock period − worst setup slack over the register data pins |
| Error | `rtlq / reference − 1`: positive = rtlq is pessimistic |
| End register | all bits of one RTL register (`u_x.r_cnt[0..7]` → `u_x.r_cnt`) |
| Critical paths of a tool | its 20 most critical end registers, each with the worst path into it (start register → end register) |
| End register matched | a reference critical path whose end register is also among rtlq's 20 most critical end registers |
| Path matched | an end register matched, **and** rtlq's worst path into that register starts at the same start register |

Endpoints are matched by the name of the RTL register bit, as in
[benchmarks/README.md](../benchmarks/README.md):
- `u_x.r_cnt[3]$_DFFE_PN0P_/D` (ORFS) and `u_x/r_cnt_reg[3]/D` (Vivado) both become `u_x.r_cnt[3]`;
- memories are folded to their write port.

## 3. Minimum period (rtlq against OpenSTA)

| IP | rtlq | rtlq leave-one-out | OpenSTA after synthesis | OpenSTA after GRT | rtlq vs GRT | rtlq vs synthesis |
|---|---:|---:|---:|---:|---:|---:|
| `cv32e40p` | 1112 ps | 1132 ps | 957 ps | 943 ps | **+17.9 %** | +16.2 % |
| `sha256` | 1001 ps | 1006 ps | 985 ps | 979 ps | **+2.2 %** | +1.6 % |
| `wb_conmax` | 498 ps | 498 ps | 355 ps | 492 ps | **+1.3 %** | +40.3 % |
| `sha256_core` | 996 ps | - | 990 ps | 967 ps | **+3.0 %** | +0.6 % |
| `uart16550` | 358 ps | - | 334 ps | 292 ps | **+22.5 %** | +7.2 % |

Over the five IPs:

| Estimate → reference | Mean absolute error | Bias | Pearson R |
|---|---:|---:|---:|
| rtlq → OpenSTA after GRT | **9.4 %** | +9.4 % | **0.982** |
| rtlq → OpenSTA after synthesis | 13.2 % | +13.2 % | 0.977 |
| OpenSTA after synthesis → OpenSTA after GRT | 9.3 % | −1.9 % | 0.980 |

Leave-one-out, for the three calibration designs: +20.0 %, +2.8 % and +1.2 %, close to the installed
values. The calibration does not simply memorise these designs.

* **SHA-256 (`sha256`, `sha256_core`): within 3 %.** OpenSTA's critical path has 41-48 cells:
  - the next schedule word, computed in the cycle of the round that uses it;
  - then the round's 5-operand sum `T1`;
  - then `T1 + T2`.
* **`wb_conmax`: rtlq matches the routed result, synthesis-only STA does not.**
  - After synthesis, OpenSTA reports 355 ps; after placement and global route, 492 ps (+39 %).
  - The interconnect is large (31k cells) with little logic per path: placement and wires add the
    most.
  - rtlq's estimate (498 ps) includes wire and fan-out effects through its calibration on routed
    designs.
  - For this IP, a synthesis-only STA would have been 28 % optimistic.
* **`cv32e40p`: +18 % (leave-one-out +20 %).**
  - OpenSTA's critical path after synthesis runs from the multiplier's state register
    `mult_i.mulh_CS` into the ID → EX operand registers (41 cells).
  - rtlq reports the same start register and the same register group.
  - Its delay is higher than what timing-driven synthesis and repair achieve on this core.
* **`uart16550`: +22.5 %.**
  - A small design (4.5k cells) whose paths are all short.
  - The register overhead and the clock tree are a large share of the period.
  - The ASAP7 benchmark reports the same pessimism of about 20 % below 10k cells.

## 4. Critical paths

### 4.1 Matched critical paths

Each cell is **end registers matched / paths matched**, out of the reference's 20 critical paths.

| IP | rtlq vs OpenSTA after GRT | rtlq vs OpenSTA after synthesis | rtlq vs Vivado | Vivado vs OpenSTA after GRT (baseline) |
|---|---:|---:|---:|---:|
| `cv32e40p` | 12 / 6 | 14 / 8 | 6 / 0 | 6 / 0 |
| `sha256` | 18 / 7 | 18 / 7 | 18 / 3 | 19 / 3 |
| `wb_conmax` | 17 / 0 | 18 / 0 | 19 / 0 | 17 / 0 |
| `sha256_core` | 18 / 10 | 18 / 10 | 18 / 7 | 19 / 8 |
| `uart16550` | 7 / 4 | 7 / 3 | 12 / 10 | 10 / 10 |
| **Total (of 100)** | **72 / 27** | **75 / 28** | **73 / 20** | **71 / 21** |

The last column treats Vivado's critical paths as the estimate of the ASIC ones. It is a baseline:
what a real synthesis run, on another technology, gets right about the ASIC critical paths.

### 4.2 The worst path

| IP | OpenSTA after GRT: worst path | Its end register in rtlq | rtlq's worst path into it | Same path? |
|---|---|---:|---|---|
| `cv32e40p` | `id_stage_i.mult_operand_b_ex_o` → `id_stage_i.register_file_i.mem` | 7th | from `ex_stage_i.mult_i.mulh_CS` | no |
| `sha256` | `core.w_mem_inst.w_mem` → `core.a_reg` | 2nd | from `core.w_mem_inst.w_mem` | **yes** |
| `wb_conmax` | `s15.msel.pri_out` → `rf.conf2` | 11th | from `s15.msel.arb3.state` | no (same block `s15.msel`) |
| `sha256_core` | `w_mem_inst.w_mem` → `a_reg` | 2nd | from `w_mem_inst.w_mem` | **yes** |
| `uart16550` | `regs.dlc` → `regs.dlc` | 51st | from `regs.dl` | no |

rtlq's own worst path for comparison:
- `cv32e40p`: `ex_stage_i.mult_i.mulh_CS` → `id_stage_i.alu_operand_a_ex_o`;
- `sha256`: `core.w_mem_inst.w_mem` → `core.e_reg`;
- `wb_conmax`: `s15.msel.arb3.state` → `rf.rf_dout`;
- `sha256_core`: `w_mem_inst.w_mem` → `e_reg`;
- `uart16550`: `wb_interface.wb_sel_is` → `regs.block_cnt`.

Vivado's worst path for the same IPs:
- `cv32e40p`: `mult_operand_a_ex_o` → `mult_operand_b_ex_o`;
- `sha256` and `sha256_core`: `w_mem` → `a_reg`, as OpenSTA;
- `wb_conmax`: `s15.msel.arb1.state` → `rf.rf_dout`, the same end register as rtlq;
- `uart16550`: `wb_sel_is` → `block_cnt`, the same path as rtlq.

### 4.3 Per IP

* **`sha256_core`: 18 / 10 against OpenSTA.**
  - The 10 complete matches are the round and digest paths:
    - `w_mem` → `a_reg`, `e_reg` and `w_mem`;
    - `a_reg` → `H0_reg`, `b_reg` → `H1_reg` … `g_reg` → `H6_reg`.
  - **Missed end registers (2):** the controller register `sha256_ctrl_reg` and `digest_valid_reg`.
  - **Matched end registers, different start (8):**
    - `b_reg` … `h_reg` and `t_ctr_reg`: OpenSTA starts them at the control state `sha256_ctrl_reg`,
      rtlq at the `ready` register. Both are registers of the core's controller, driving the load
      enable of these registers.
    - `H7_reg`: OpenSTA starts at `h_reg`, rtlq at `H7_reg` itself.
* **`sha256`: 18 / 7 against OpenSTA.**
  - **Complete matches (7):** round and digest paths, as in `sha256_core`: `a_reg`, `e_reg`,
    `w_mem`, `H0_reg`, `H1_reg`, `H2_reg`, `H4_reg`.
  - **Matched end registers, different start (11):**
    - `b_reg` … `h_reg` and `t_ctr_reg`: OpenSTA starts them in the register interface
      (`init_reg`), rtlq at the core's `ready` register.
    - `H3_reg`, `H5_reg`-`H7_reg`: rtlq starts them at the register itself.
  - **Missed end registers (2):** `digest_reg` and `digest_valid_reg` of the interface.
* **`wb_conmax`: 17 / 0 against OpenSTA, 19 / 0 against Vivado.**
  - **End registers:** all three tools put the same registers on top: the register file
    configuration registers `rf.conf0`-`rf.conf15` and `rf.rf_dout`.
  - **Start registers:** every path starts in slave 15's master selector `s15.msel`, but at a
    different register in each tool:
    - OpenSTA: the priority output `pri_out`;
    - rtlq: the state of arbiter 3;
    - Vivado: the state of arbiters 0 and 1.
  - These are parallel paths of nearly the same delay. The count of complete matches is 0 for a
    reason that does not change where the critical logic is.
* **`cv32e40p`: 12 / 6 against OpenSTA.**
  - **Matched completely (6):** the ID → EX operand registers (`alu_operand_a/b/c_ex_o`,
    `mult_operand_a/b/c_ex_o`), all from the multiplier state `mulh_CS`.
  - **Matched end register, different start (6):**
    - the register file write port (OpenSTA's worst path, rtlq's 7th);
    - five fetch and control registers (`obi_addr_q`, `trans_addr_q`, `pc_q`,
      `instr_rdata_id_o`, `debug_fsm_cs`): OpenSTA starts them at `instr_rdata_id_o` or
      `alu_operand_b_ex_o`, rtlq at `alu_operator_ex_o`.
  - **Missed end registers (8):**
    - the divider operands and the multiplier carry;
    - the clock-gate enable, the prefetch FIFO and `pc_id_o`;
    - two ID → EX control registers.

    rtlq ranks them 23rd to 69th.
  - **Against Vivado, only 6 end registers match, and no complete path.** Of Vivado's top 20, 14
    are rows of the register file. Vivado names them after the generate block
    (`gen_rf[10].mem`), where rtlq and ORFS use one array (`mem`), so they cannot be matched by
    name.
* **`uart16550`: 7 / 4 against OpenSTA, 12 / 10 against Vivado.**
  - OpenSTA's top paths are the divisor counter `dlc` (a path from itself) and the line-status
    flags `lsr*`, which start at the receive FIFO.
  - rtlq's top paths are the Wishbone byte select `wb_sel_is` → `block_cnt` and the register
    writes. Vivado agrees with rtlq on its worst path and on 10 complete paths.
  - The design has no long path: after global route, 30 register groups lie within 20 % of the
    critical one ([trial_results.md](trial_results.md), section 5.3). Which of them comes first
    depends on how synthesis and repair treat each one.

### 4.4 Reading the counts

* **End registers: rtlq finds about 3 of 4 of the ASIC flow's critical registers** (72 of 100). In
  the datapath and interconnect IPs it finds 17-18 of 20; in the CPU core 12; in the UART 7. A
  real Vivado synthesis finds 71 of the same 100.
* **Complete paths: about 1 in 4** (27 of 100). Vivado gets 21.
  - The start register is the weaker point of any estimate made before placement. A register is
    often reached by several paths of nearly equal delay, and placement and repair decide which
    one ends up worst.
  - In `wb_conmax` and the SHA-256 control paths, the start registers differ only within one block.
* **The worst path:**
  - found exactly in 2 of 5 IPs, both times as rtlq's 2nd path;
  - its end register within rtlq's top 11 in 4 of 5 IPs;
  - missed only in the UART, which has no dominant path.

## 5. Runtime

| IP | rtlq | Vivado synthesis (1 thread) | ORFS, synthesis to global route |
|---|---:|---:|---:|
| `cv32e40p` | 14.4 s | 355 s | 542 s (4 threads) |
| `sha256` | 3.8 s | 159 s | 293 s (4 threads) |
| `wb_conmax` | 16.5 s | 237 s | 565 s (4 threads) |
| `sha256_core` | 3.4 s | 56 s | 313 s (3 threads) |
| `uart16550` | 3.1 s | 79 s | 280 s (3 threads) |
| Total | **41 s** | 886 s | 1,993 s |

rtlq took 41 s for all five IPs, with 5,000 traced paths each: 21 times less than Vivado synthesis
and 48 times less than the ASIC flow to global route.

## 6. Conclusions

1. **Minimum period: rtlq is a good early estimate of the ASIC result.**
   - Error to OpenSTA after global route: 1-3 % on datapath and interconnect IPs, 18-23 %
     (pessimistic) on a CPU core and a small UART.
   - Correlation 0.98 over the five IPs.
2. **rtlq includes routing effects that synthesis-only STA cannot see.** `wb_conmax` gets 39 %
   slower from synthesis to global route; rtlq's estimate is within 1 % of the routed value.
3. **Critical paths:**
   - 72 of the ASIC flow's 100 critical end registers are in rtlq's top 20 of the same IP;
   - 27 of the 100 paths match exactly, start register included;
   - a Vivado synthesis of the same RTL does not do better (71 and 21).

   Use rtlq's list to find the critical registers and blocks. The exact start register is less
   reliable when several paths into a register are nearly equal.
4. **Limits of this comparison.**
   - Five IPs only.
   - Three of them are in rtlq's calibration set (leave-one-out values given).
   - Vivado is an FPGA flow, used only for the critical paths.
   - Matching is by register name, so a tool that renames registers loses matches, as Vivado does
     with the `cv32e40p` register file.

## 7. Repeating the comparison

The rtlq side needs only the RTL:

```bash
rtlq analyze -f design.f --top <top> --tech asap7 --ignore-io --critical-paths 5000 --json rtlq.json
```

`endpoint_bits` in the JSON gives, for every register bit, its slack and the start register of its
worst path.

The reference flows were run outside this repository:
- ORFS ASAP7 with register-to-register extraction after synthesis and after CTS + global route,
  including the worst path of every register endpoint;
- Vivado out-of-context synthesis with an endpoint report.

The matching of endpoint names follows [benchmarks/README.md](../benchmarks/README.md).
