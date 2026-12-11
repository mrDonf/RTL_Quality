# rtlq on open-source IPs: comparison with OpenSTA and Vivado

This page compares what `rtlq analyze` predicts from the RTL of five open-source IPs with two
references: OpenSTA timing in an ASIC flow (OpenROAD-flow-scripts on ASAP7) and Vivado
post-synthesis timing on an FPGA. It belongs with:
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
* **Vivado ps do not transfer to an ASIC.**
  - The Virtex-7 period is 6.0 to 8.8 times the ASAP7 period, and the factor depends on the
    design.
  - Over the five IPs, Vivado correlates with the ASIC result at R = 0.89, rtlq at R = 0.98.
* **Critical registers: rtlq is as good a guide to the ASIC critical registers as Vivado
  synthesis, and orders the registers better.**
  - Of the 20 most critical registers after global route, rtlq finds 72 % among its own top 20;
    Vivado finds 71 %.
  - Rank correlation over all registers: rtlq 0.83, Vivado 0.69.
* **The three tools agree on where the critical logic is**, with one exception:
  - SHA-256: the round registers `a` / `e` and the message schedule;
  - `wb_conmax`: slave 15's arbiter into the register file;
  - cv32e40p: the ID → EX operand registers;
  - exception: the UART, a small design whose paths are all short and close to each other.
* **Speed.** rtlq took 4-18 s per IP. Vivado synthesis took 56-355 s, and the ASIC flow to global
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

## 2. Flows and metrics

| Flow | Tool | Settings |
|---|---|---|
| rtlq | `rtlq analyze -f design.f --top <top> --tech asap7 --ignore-io --critical-paths 200 --json rtlq.json` | the installed ASAP7 calibration; 4 threads |
| OpenSTA, after synthesis | OpenROAD-flow-scripts (Yosys 0.68+, OpenROAD / OpenSTA), ASAP7 7.5-track RVT, FF corner | flat timing-driven synthesis; register-to-register STA of the mapped netlist, no wires, no repair |
| OpenSTA, after CTS + global route | same run | utilisation 60 %, placement density 0.70, timing repair after placement and CTS; global-route parasitics, propagated clock |
| Vivado | Vivado 2025.2 | out-of-context `synth_design` on Virtex-7 `xc7vx485tffg1761-2`, clock 2.0 ns (`sha256_core`: 3.0 ns, the trial's run), 1 thread; post-synthesis STA, worst path of up to 5,000 endpoints |

The ASIC clock was:
- 945 ps (`cv32e40p`), 688 ps (`sha256`), 507 ps (`wb_conmax`): 0.75 times rtlq's raw estimate,
  as in the calibration set;
- 330 ps (`sha256_core`), 210 ps (`uart16550`): as in the trial.

Every clock is tight enough that synthesis and repair work on timing. Inputs and outputs are not
timed in any flow; only register-to-register paths count.

| Metric | Definition |
|---|---|
| Minimum period | clock period − worst setup slack over the register data pins |
| Error | `rtlq / reference − 1`: positive = rtlq is pessimistic |
| Top-20 registers | share of the reference's 20 most critical registers (all bits of an RTL register) that are also among the estimate's 20 |
| Worst-register rank | position, in the estimate's ordering, of the register that holds the reference's worst endpoint (1 = same) |
| Spearman (registers) | rank correlation of the required period over all matched registers |
| Matched | share of the reference's register endpoints found by name in the estimate |

Endpoints are matched by the name of the RTL register bit, as in
[benchmarks/README.md](../benchmarks/README.md):
- `u_x.r_cnt[3]$_DFFE_PN0P_/D` (ORFS) and `u_x/r_cnt_reg[3]/D` (Vivado) both become `u_x.r_cnt[3]`;
- memories are folded to their write port.

## 3. Minimum period

| IP | rtlq | rtlq LOO | OpenSTA synth | OpenSTA GRT | rtlq vs GRT | rtlq vs synth | Vivado | Vivado levels | Vivado / GRT |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `cv32e40p` | 1112 ps | 1132 ps | 957 ps | 943 ps | **+17.9 %** | +16.2 % | 8.30 ns | 13 | 8.8 |
| `sha256` | 1001 ps | 1006 ps | 985 ps | 979 ps | **+2.2 %** | +1.6 % | 5.91 ns | 19 | 6.0 |
| `wb_conmax` | 498 ps | 498 ps | 355 ps | 492 ps | **+1.3 %** | +40.3 % | 3.35 ns | 4 | 6.8 |
| `sha256_core` | 996 ps | - | 990 ps | 967 ps | **+3.0 %** | +0.6 % | 5.91 ns | 19 | 6.1 |
| `uart16550` | 358 ps | - | 334 ps | 292 ps | **+22.5 %** | +7.2 % | 2.50 ns | 4 | 8.6 |

Over the five IPs:

| Estimate → reference | Mean absolute error | Bias | Pearson R |
|---|---:|---:|---:|
| rtlq → OpenSTA after GRT | **9.4 %** | +9.4 % | **0.982** |
| rtlq → OpenSTA after synthesis | 13.2 % | +13.2 % | 0.977 |
| OpenSTA after synthesis → OpenSTA after GRT | 9.3 % | −1.9 % | 0.980 |
| Vivado → OpenSTA after GRT | (scale 6.0-8.8) | | 0.887 |
| rtlq → Vivado | (scale 5.9-7.5) | | 0.955 |

Leave-one-out, for the three calibration designs: +20.0 %, +2.8 % and +1.2 %, close to the installed
values. The calibration does not simply memorise these designs.

* **SHA-256 (`sha256`, `sha256_core`): within 3 %.** All three flows find the same structure,
  41-48 cells in OpenSTA and 19 logic levels in Vivado:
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
* **Vivado.**
  - The FPGA period is 6-9 times the ASAP7 period.
  - The factor depends on how the logic maps: adders on carry chains (SHA-256, 6.0) map better
    than wide multiplexing and control (cv32e40p 8.8, UART 8.6).
  - Vivado ranks the five IPs like rtlq (R = 0.955), but its ps cannot predict an ASIC period.

## 4. Critical paths and critical registers

Worst register-to-register path reported by each tool:

| IP | rtlq | OpenSTA after GRT | Vivado |
|---|---|---|---|
| `cv32e40p` | `ex_stage_i.mult_i.mulh_CS` → `id_stage_i.alu_operand_a_ex_o` | `id_stage_i.mult_operand_b_ex_o` → `id_stage_i.register_file_i.mem` (write port) | `id_stage_i.mult_operand_a_ex_o` → `id_stage_i.mult_operand_b_ex_o` |
| `sha256` | `core.w_mem_inst.w_mem[14]` → `core.e_reg` | `core.w_mem_inst.w_mem[1]` → `core.a_reg` | `core.w_mem_inst.w_mem[1]` → `core.a_reg` |
| `wb_conmax` | `s15.msel.arb3.state` → `rf.rf_dout` | `s15.msel.pri_out` → `rf.conf2` | `s15.msel.arb1.state` → `rf.rf_dout` (reset pin) |
| `sha256_core` | `w_mem_inst.w_mem[1]` → `e_reg` | `w_mem_inst.w_mem[1]` → `a_reg` | `w_mem_inst.w_mem[1]` → `a_reg` |
| `uart16550` | `wb_interface.wb_sel_is` → `regs.block_cnt` | `regs.dlc` → `regs.dlc` (divisor counter) | `wb_interface.wb_sel_is` → `regs.block_cnt` |

Agreement on the critical registers. In each cell: top-20 registers / worst-register rank /
Spearman (registers).

| IP | rtlq vs OpenSTA synth | rtlq vs OpenSTA GRT | rtlq vs Vivado | Vivado vs OpenSTA GRT |
|---|---|---|---|---|
| `cv32e40p` | 0.70 / 3 / 0.88 | 0.60 / 7 / 0.83 | 0.30 / 4 / 0.85 | 0.30 / - / 0.79 |
| `sha256` | 0.90 / 2 / 0.95 | 0.90 / 2 / 0.85 | 0.90 / 2 / 0.49 | 0.95 / 1 / 0.72 |
| `wb_conmax` | 0.90 / 8 / 0.86 | 0.85 / 11 / 0.88 | 0.95 / 1 / 0.89 | 0.85 / 8 / 0.83 |
| `sha256_core` | 0.90 / 2 / 0.91 | 0.90 / 2 / 0.92 | 0.90 / 2 / 0.42 | 0.95 / 1 / 0.36 |
| `uart16550` | 0.35 / 51 / 0.64 | 0.35 / 51 / 0.66 | 0.60 / 1 / 0.77 | 0.50 / 6 / 0.73 |
| **Mean** | **0.75 / - / 0.85** | **0.72 / - / 0.83** | **0.73 / - / 0.68** | **0.71 / - / 0.69** |
| Matched endpoints | 88 % | 88 % | 87 % | 69 % |

* **SHA-256: all three tools agree.** The top three registers are the same everywhere:
  - the round registers `a_reg`, `e_reg`;
  - the message schedule `w_mem`.

  rtlq puts `e_reg` first and `a_reg` second; both references put `a_reg` first. The two round
  sums differ by one operand (`T2`), and the routed result separates them by about 2 %.
* **Low Spearman against Vivado.** The rank correlation of rtlq against Vivado (0.42-0.49) and of
  Vivado against OpenSTA (0.36-0.72) is low for SHA-256. Below the top three, the tools rank the
  less critical registers differently:
  - Vivado puts the round registers `b_reg`, `c_reg`, `d_reg` among them;
  - OpenSTA and rtlq put the digest registers `H*` next.
* **`wb_conmax`: the same source, a different end register.**
  - In all three tools the worst path starts in slave 15's master selector.
  - OpenSTA ends it in a configuration register `rf.conf*`; rtlq and Vivado end it in the register
    file output `rf.rf_dout`.
  - The configuration registers fill the rest of all three top-20 lists, hence the high overlap
    (0.85-0.95).
* **`cv32e40p`: the same pipeline boundary.**
  - Every tool's critical registers are the ID → EX operand registers (`alu_operand_*_ex_o`,
    `mult_operand_*_ex_o`).
  - After global route, OpenSTA's worst endpoint becomes the register file write port, which is
    7th in rtlq.
  - Only 38 % of Vivado's endpoint names match. Vivado names the register-file flip-flops after
    their generate blocks (`gen_rf[10].mem[10][31]`), where ORFS and rtlq use one flattened array
    (`mem[767]`).
  - Its top-20 overlap with either side is therefore low (0.30), and the register file gets no
    rank in Vivado. This is a naming effect, not a timing disagreement.
* **`uart16550`: the tools disagree.**
  - rtlq and Vivado both report the Wishbone byte select → `block_cnt` path.
  - OpenSTA reports the divisor counter `dlc` and the line-status flags. rtlq ranks `dlc` 51st.
  - The design has no long path: after global route, 30 register groups lie within 20 % of the
    critical one ([trial_results.md](trial_results.md), section 5.3). Which of them comes first
    depends on how synthesis and repair treat each one.
  - For such a design, the top-20 list is less meaningful than the minimum period.
* **Overall.** rtlq agrees with the ASIC critical registers as well as an FPGA synthesis does
  (0.72 against 0.71), and orders all registers more like the ASIC flow (Spearman 0.83 against
  0.69). It needs no synthesis.

## 5. Runtime

| IP | rtlq | Vivado synthesis (1 thread) | ORFS, synthesis to global route |
|---|---:|---:|---:|
| `cv32e40p` | 15.6 s | 355 s | 542 s (4 threads) |
| `sha256` | 5.3 s | 159 s | 293 s (4 threads) |
| `wb_conmax` | 18.2 s | 237 s | 565 s (4 threads) |
| `sha256_core` | 4.8 s | 56 s | 313 s (3 threads) |
| `uart16550` | 3.7 s | 79 s | 280 s (3 threads) |
| Total | **48 s** | 886 s | 1,993 s |

rtlq took 48 s for all five IPs: 18 times less than Vivado synthesis and 41 times less than the
ASIC flow to global route.

## 6. Conclusions

1. **For ASIC timing, rtlq is the better early estimate.**
   - Error to the routed OpenSTA result: 1-3 % on datapath and interconnect IPs, 18-23 %
     (pessimistic) on a CPU core and a small UART.
   - Correlation 0.98, against 0.89 for Vivado's period.
   - Vivado's period has to be scaled by a design-dependent factor of 6-9.
2. **rtlq includes routing effects that synthesis-only STA cannot see.** `wb_conmax` gets 39 %
   slower from synthesis to global route; rtlq's estimate is within 1 % of the routed value.
3. **The critical registers are found at the right place.** In four of the five IPs, rtlq points
   at the same logic as both references:
   - the SHA-256 round;
   - the interconnect's slave arbiter and register file;
   - the CPU's ID → EX operand registers.

   The UART is the exception: a design without a dominant path.
4. **Limits of this comparison.**
   - Five IPs only.
   - Three of them are in rtlq's calibration set (leave-one-out values given).
   - Vivado is an FPGA flow: it is a cross-check of structure and ranking, not of ps.
   - Endpoint names match well against OpenSTA (88 %) but less well against Vivado where it remaps
     registers into LUT RAM or DSP blocks.

## 7. Repeating the comparison

The rtlq side needs only the RTL:

```bash
rtlq analyze -f design.f --top <top> --tech asap7 --ignore-io --critical-paths 200 --json rtlq.json
```

The reference flows were run outside this repository:
- ORFS ASAP7 with register-to-register extraction after synthesis and after CTS + global route;
- Vivado out-of-context synthesis with an endpoint report.

The matching of endpoint names and the metrics follow [benchmarks/README.md](../benchmarks/README.md).
