# Trial of the rtl-generator skill: SHA-256 and UART 16550

The skill `rtl-generator` with the timing info of [timing_info.md](timing_info.md) generated two
medium-size IPs from public specifications: an algorithm IP (SHA-256) and a protocol IP (UART
16550). Each was compared with a straightforward version and with an open-source implementation of
the same specification. All versions were measured with Vivado, `rtlq analyze`, and an ASIC flow
(OpenROAD-flow-scripts, synthesis to global route, with STA). How far rtlq can be trusted on
open-source IPs, against OpenSTA and Vivado, is in [rtlq_open_source_eval.md](rtlq_open_source_eval.md).

## Summary

* **Both IPs work**:
  - SHA-256 passed 133 blocks of 63 messages, including the FIPS 180-4 examples, with 0 errors;
  - UART 16550 passed 368 register-level checks against the PC16550D datasheet behaviour, with
    0 errors.
* **SHA-256: the timing info made the design 39 % faster and 20 % smaller than the
  straightforward version.** The skill's first version closes at 505 ps after CTS and global routing
  on ASAP7; the straightforward version needs 831 ps. The plan predicted exactly this ratio
  (332 / 547 = 0.61 predicted, 505 / 831 = 0.61 measured). It is also 48 % faster and 17 % smaller
  than the open-source secworks/sha256 core (967 ps, 1520 µm²).
* **The stages of the SHA-256 core are balanced.** The five datapath stages lie within 12 % of each
  other. The critical path is the round's feedback loop, which the plan identified as the floor of
  the design.
* **UART 16550: comparable to OpenCores, not better.**
  - Final skill version: 313 ps and 465 µm²;
  - OpenCores uart16550: 292 ps and 555 µm².

  A protocol IP has short paths. Here the timing info mainly avoided mistakes; it did not create a
  large gain.
* **The plans' weak point is completeness, not the numbers.** The first plans missed two paths:
  - SHA-256: a select signal with a fan-out of about 1,100;
  - UART: a control chain from the baud tick through the transmitter state to the FIFO counter.

  `rtlq analyze` found both. With them added, the plans rank the stages in the same order as the
  measurements.
* **Absolute values.** The ASIC flow after CTS and global route measures 1.05 to 2 times the plan's
  estimate, typically 1.3 to 1.6 times: the table has no wires and no clock tree. The ratio is stable
  for a given stage (the SHA-256 round: 1.52, 1.52 and 1.53 in three versions). The plan therefore
  ranks structures correctly, but its ps values are not sign-off numbers.
* **Two synthesis effects** are not captured by the table and are worth an RTL rule each (section 8):
  - a literal constant inside a multi-operand sum made Yosys build chained adders instead of one
    carry-save sum (648 ps instead of 339 ps for a 4-operand sum);
  - Yosys `opt_share` merged a separate increment and decrement back into one adder.

## 1. Setup

### 1.1 The two IPs

| | SHA-256 core | UART 16550 |
|---|---|---|
| Kind | algorithm (datapath) | protocol (control, FIFOs) |
| Specification | NIST FIPS 180-4, section 6.2 (compression function) | TI / National PC16550D datasheet, section 8 (registers, FIFO operation, interrupts) |
| Interface | `init` / `next` pulse, `block[511:0]`, `ready`, `digest[255:0]`, `digest_valid` | AMBA APB3 slave (`PADDR[4:2]` = A2..A0, data in `[7:0]`, no wait states); `sin` / `sout`, modem pins, `intr`, `rxrdy_n` / `txrdy_n` |
| Function | one 512-bit block per call, 1 round per cycle, 66 cycles per block | 16-byte TX / RX FIFOs; 5-8 data bits; parity even / odd / stick; 1 / 1.5 / 2 stop bits; PE / FE / BI / OE; LSR7; 4 interrupt levels with character timeout; modem status and control; loopback; DMA modes 0 / 1; 16450 mode |
| Size of the skill's RTL | 203 lines (v2) | 363 lines (v1) |
| Timing request | none: the skill chooses the target | none |

### 1.2 Versions

| Version | How it was made | Difference |
|---|---|---|
| **SHA-256 v1** | written directly from FIPS 180-4, without the techniques (the skill's step 3: "start with the straightforward structure and cost it") | `T1 = h + S1 + Ch + K[t] + W[t]`, `a = T1 + T2`; K read by the round index; message schedule in a 16-word circular buffer read by index |
| **SHA-256 v2** | **skill, first pass** (plan → RTL → testbench, no synthesis feedback) | `h + K + W` precomputed one round early; each round sum in one expression; K read one round early into a register; schedule as a shift window with fixed taps |
| SHA-256 v3 | skill, second pass, after `rtlq analyze` | v2 + every load multiplexer selected by an `idle` register instead of `load = idle & (init \| next)` |
| SHA-256 secworks | open source ([secworks/sha256](https://github.com/secworks/sha256), `sha256_core` + `sha256_w_mem` + `sha256_k_constants`) | 1 round per cycle; K read by the round index; from round 16, the new schedule word computed in the cycle of the round that uses it |
| **UART v1** | **skill, first pass** | PRDATA read in the APB setup phase and registered; parity accumulated bit by bit; timeout threshold precomputed into a register; one error flag per FIFO entry for LSR7 |
| UART v2 | skill, second pass, after `rtlq analyze` | v1 + the 16x baud tick as a look-ahead register; FIFO counters as increment / decrement selected by `case` |
| UART OpenCores | open source ([freecores/uart16550](https://github.com/freecores/uart16550), `uart_top`, 32-bit Wishbone) | the classic 16550-compatible OpenCores core |

### 1.3 Flows

| Flow | Version | Settings | Reported |
|---|---|---|---|
| Timing plan | `op_costs_ref.py` (reference implementation of `op_costs_json.md`) | ASAP7 `rvt_ff`: 11.54 ps per unit, 4.82 units register overhead | stage costs, estimated minimum period |
| Simulation | Icarus Verilog 12.0 | self-checking testbenches | checks, errors |
| Lint | Verilator 5.020 | `--lint-only -Wall` | warnings |
| rtlq | `rtlq analyze --tech asap7 --ignore-io` | calibrated ensemble (86 designs, ORFS ASAP7 after CTS + global route) | estimated minimum period, critical path |
| ASIC flow | OpenROAD-flow-scripts (Oct 2026), Yosys 0.68+, OpenROAD | ASAP7 7.5-track RVT FF, flat synthesis with timing-driven ABC, utilisation 60 %, density 0.70, floorplan → place → CTS → global route with timing repair; clock 330 ps (SHA) / 210 ps (UART) for every version of an IP; register-to-register STA after synthesis and after CTS + global route (global-route parasitics, propagated clock) | minimum period, worst endpoint per register group, cell area |
| FPGA | Vivado 2025.2 | out-of-context synthesis on xc7vx485tffg1761-2, clock 3.0 ns (SHA) / 2.0 ns (UART), 1 thread | post-synthesis minimum period, LUT / FF |

**Minimum period** = clock period − worst slack. **Register group** = the bits of one RTL register
(`a`, `w`, `tx_cnt`, …). The period of a group is the period its worst endpoint needs. Input and
output ports are not timed (register-to-register only). Every run used at most 4 CPU threads.

## 2. Verification

| | SHA-256 (v1, v2, v3) | UART (v1, v2) |
|---|---|---|
| Testbench | 63 messages (FIPS "abc", the 448-bit two-block example, the empty message, 60 random messages with lengths at the padding boundaries 55, 56, 63, 64, 65 bytes and up to 399 bytes) padded in Python, 133 blocks; the digest after every block is compared with a Python model; final digests checked against `hashlib` | APB bus functional model, serial driver and monitor (parity and stop length checked). Covers: reset values (datasheet table I); scratch and divisor latches; 6 frame formats × 20 TX + 12 RX characters; PE / FE / BI and LSR7; overrun in FIFO and 16450 modes; trigger level, character timeout, RLS priority, THRE (enable, IIR read, THR write) and modem interrupts; MSR deltas including TERI; modem outputs; loopback; DMA pins |
| Result | 133 blocks, **0 errors**, for every version (v1 passed at its first simulation) | 368 checks, **0 errors**, for both versions |
| Fixes needed | none | one RTL change in v1 (receiver recovery after a framing error: wait for marking instead of resynchronising on the low stop bit); testbench fixes (bit-period initialisation, monitor stop-bit check, expected THRE / TEMT bits) |
| Lint (Verilator `-Wall`) | v2: 0 warnings | v1: 5 warnings, all benign (32-bit loop variable compared with 4-bit pointers, unused `PADDR[1:0]`, unused top bits of an intermediate) |
| Latches, combinational loops | none | none |

## 3. Results

| Design | Plan | rtlq | ORFS synth | ORFS after GRT | Critical group (GRT) | Area (µm²) | Vivado | LUT / FF |
|---|---:|---:|---:|---:|---|---:|---:|---:|
| SHA-256 v1, straightforward | 547 ps | 808 ps | 979 ps | **831 ps** | `a` | 1568 | 4.86 ns | 1895 / 1044 |
| **SHA-256 v2, skill, first pass** | 332 ps | 502 ps | 574 ps | **505 ps** | `a` | **1259** | 4.04 ns | 1539 / 1106 |
| SHA-256 v3, skill, second pass | 332 ps | 470 ps | 545 ps | **508 ps** | `a` | 1281 | 4.09 ns | 1485 / 1107 |
| SHA-256 secworks (open source) | - | 996 ps | 990 ps | **967 ps** | `a_reg` | 1520 | 5.91 ns | 1793 / 1052 |
| **UART v1, skill, first pass** | 234 ps | 450 ps | 380 ps | **337 ps** | `tx_cnt` | 474 | 2.77 ns | 352 / 200 |
| UART v2, skill, second pass | 243 ps | 393 ps | 406 ps | **313 ps** | `tx_cnt` | **465** | 2.57 ns | 341 / 201 |
| UART OpenCores (open source) | - | 358 ps | 334 ps | **292 ps** | `regs.dlc` | 555 | 2.50 ns | 510 / 350 |

Columns:
- **Plan:** the plan's estimated minimum period at ASAP7 `rvt_ff`.
- **rtlq:** estimate from the RTL.
- **ORFS synth / GRT:** minimum period after synthesis without wires and without repair, and after
  CTS + global route.
- **Area:** cell area after global route.
- **Vivado:** post-synthesis minimum period.

## 4. SHA-256

### 4.1 Plans of the first two versions

No clock was given. Following `op_costs.md` section 2.2, the skill took the target from the round's
feedback loop, which cannot be pipelined: **T = 24.0 units**.

| Stage | v1 (straightforward) | units | v2 (skill) | units |
|---|---|---:|---|---:|
| round (`a`) | `w[t]` by index (`mux16`) → 5-operand T1 → `T1 + T2` → load mux | **42.6** (178 %) | Σ0 → one 5-operand sum (`add4` + one 3:2 level) → load mux | **24.0** (100 %), floor |
| round (`e`) | (inside the same path) | | Σ1 → `add3` → load mux | 18.8 |
| message schedule (`w`) | indexed reads (`mux16`) → σ0 / σ1 → `add4` → write | **32.4** (136 %) | fixed taps → σ1 → `add4` → load mux | 21.0 |
| `pre` = h + K + W of the next round | | | load mux → `add4` | 18.1 |
| `k_q` (constant table) | (inside the round) | | 64-entry table on `kidx` | 10.9 (approximate) |
| digest | `add` → mux | 12.1 | `add` → mux | 12.1 |
| **Estimated minimum period** | | **547 ps** | | **332 ps** |

The 5-operand sum is not in the table. The plan composes it as `add4` plus one carry-save level
(two `xor`) and marks it approximate. The v2 round sum, as written in the RTL:

```verilog
// stage round_a: one round (feedback loop)
wire [31:0] a_new = pre_a + S1 + ch + S0 + maj;   // one 5-operand sum
wire [31:0] e_new = pre_e + S1 + ch;              // one 3-operand sum
...
wire [31:0] pre_a_new = pre_h + pre_k + pre_w;          // h + K + W of the next round
wire [31:0] pre_e_new = pre_d + pre_h + pre_k + pre_w;  // d + h + K + W
```

### 4.2 What the techniques bought (v1 → v2), measured

| Register group | v1, ORFS after GRT | v2, ORFS after GRT | Change |
|---|---:|---:|---:|
| `a` (round, critical) | 831 ps | 505 ps | −39 % |
| `e` | 824 ps | 448 ps | −46 % |
| `w` (message schedule) | 790 ps | 462 ps | −42 % |
| design | 831 ps, 1568 µm², 14,126 instances | 505 ps, 1259 µm², 10,716 instances | −39 %, −20 %, −24 % |

Each technique did what the table said it would do. The indexed reads (`mux16`) left the round and
the schedule, `h + K + W` left the loop, and the round sums became single carry-save sums. The
ASIC flow confirms the structure: the critical path of v2 runs `e → Σ1 → three full-adder levels
→ carry-propagate adder → a`.

### 4.3 What the first plan missed, and the second pass

In the first plan, the load multiplexers had no `max_fanout`. In v2,
`load = idle & (init | next)` selects about 1,100 flip-flop inputs: `a..h`, the 512-bit window, `pre`
and `k_q`. In front of `pre`, the select path is `load` → mux → `add4`. Checked again with the
fan-out (`sha256_v2_plan_fanout.json`), that stage costs **30.7 units, over the target**. After
synthesis without repair, it was the critical path (`state → pre_e`, 574 ps, five buffers in
series). After CTS and global route, the timing repair brought it to 501 ps, just under the loop
(505 ps).

Second pass (v3):
- every load multiplexer is selected by a register `idle`, so the datapath loads the block in
  every idle cycle;
- the plan lists the select path with its fan-out (29.6 units, marked as a risk).

| | v2 | v3 |
|---|---:|---:|
| rtlq | 502 ps (`ready → pre_e`) | 470 ps (`a → a`, the loop) |
| ORFS synthesis | 574 ps (`pre_e`) | 545 ps (`pre_e`) |
| ORFS after GRT | 505 ps (`a`) | 508 ps (`a`) |

The second pass removed the dominant select path at synthesis (−5 %). After global route, both
versions are limited by the loop, as planned, so the final period is unchanged.

A **select-late variant** of `pre` was tried first: both sums, then the select. rtlq estimated it at
683 ps, worse. The sums of the load branch contain the literal constant `K[0]`. Yosys did not merge
a sum with a literal in the middle into one carry-save sum: it built three adders in series. A
4-operand test confirms it:

| Expression (32 bits, registered operands) | rtlq, ASAP7 |
|---|---:|
| `x + y + k + z` (k a register) | 339 ps |
| `x + y + z + 32'h428a2f98` (literal last) | 425 ps |
| `x + y + 32'h428a2f98 + z` (literal in the middle) | 648 ps |

The variant was rejected. This is a rule the timing info does not have yet (section 8).

### 4.4 Comparison with secworks/sha256

The secworks core implements the same function: 1 round per cycle. Like v1, it reads K by round
index inside the round. Its W memory is a shift window with fixed taps. From round 16 on, however,
the new schedule word (σ0, σ1 and a 4-operand sum) is computed in the same cycle as the round that
uses it, and feeds T1 directly.

| | secworks | v1 | v2 (skill) |
|---|---:|---:|---:|
| ORFS after GRT | 967 ps | 831 ps | **505 ps** |
| ORFS synthesis | 990 ps | 979 ps | 574 ps |
| rtlq | 996 ps | 808 ps | 502 ps |
| Area after GRT | 1520 µm² | 1568 µm² | **1259 µm²** |
| Instances / registers | 12,916 / 1034 | 14,126 / 1034 | 10,716 / 1136 |
| Critical groups (GRT) | `a_reg` 967, `e_reg` 949, then `w_mem` 507 | `a` 831, `e` 824, `w` 790 | `a` 505, `pre_e` 501, `pre_a` 483, `w` 462, `e` 448 |
| Cells on the critical path | 48 | | 21 |

The critical path of secworks runs from `w_mem[1]` through σ0 and the schedule sum, then the
5-operand T1, then `T1 + T2`, into `a_reg`: three carry-propagate adders in series, 48 cells. The
schedule and the round share one cycle. The skill's plan separated them (`wsched` and `round_a`
are separate stages), and its round has one carry-save sum and one carry-propagate adder (21 cells).
- **Speed:** v2 is 48 % faster than secworks after global route.
- **Area:** v2 is 17 % smaller, although it has 102 more flip-flops (the `pre` and `k_q`
  registers). Shorter paths need less upsizing and buffering in the timing repair.

secworks is balanced in a different way. Its schedule (`w_mem`, 507 ps) and its digest (about
400 ps) are half as long as its round. The round alone sets the clock, and it is almost twice the
round of v2.

### 4.5 FPGA (Vivado)

| | v1 | v2 | v3 | secworks |
|---|---:|---:|---:|---:|
| Post-synthesis minimum period | 4.86 ns | 4.04 ns | 4.09 ns | 5.91 ns |
| Logic levels on the critical path | 17 | 11 | 12 | 19 |
| LUT / FF | 1895 / 1044 | 1539 / 1106 | 1485 / 1107 | 1793 / 1052 |

On the FPGA, the v2 critical path starts at `k_q`. Vivado mapped the 64-entry constant table into a
block RAM, whose clock-to-output is about 2 ns. This is an FPGA effect outside the scope of the
(ASIC) table; the ASIC flow builds the table from gates. Even so, v2 is 17 % faster than v1 and
32 % faster than secworks on the FPGA.

## 5. UART 16550

### 5.1 First plan (v1)

No feedback loop or operator above 20 units, so the target is the minimum **T = 20 units**.

| Stage | Path | Units | Estimate |
|---|---|---:|---:|
| IIR → PRDATA | `rx_cnt >= level` → trigger mux → 3-level priority → read mux | 15.5 | 234 ps |
| RX FIFO count | full → push → `rx_cnt + push − pop` (`add3`, 5 bits) → mux, fan-out 16 | 14.8 | 226 ps |
| PRDATA | `rx_mem[rx_rp]` (`mux16`, 8 bits) → read mux | 13.7 | 214 ps |
| TX load | `tx_mem[tx_rp]` → shift register | 11.3 | 186 ps |
| baud | `bcnt == 1` → reload mux, fan-out 16 | 9.7 | 168 ps |
| timeout | `tmo_cnt >= tmo_thr` → mux | 9.3 | 163 ps |
| bus write | write decode → FIFO entry enable | 8.5 | 154 ps |

Techniques the skill applied:
- **PRDATA:** the read value is computed in the APB setup phase and registered. The read side
  effects (FIFO pop, LSR / MSR clear, THRE clear) use the captured value in the access phase, so
  that no event between the two phases is lost.
- **Parity:** accumulated bit by bit, so no reduction XOR sits behind the FIFO read.
- **Character timeout:** the threshold (4 character times) is precomputed from LCR into a register.
- **LSR7:** an error flag per FIFO entry, instead of an error counter behind a FIFO read.

### 5.2 Measured: one path the plan did not list

| Register group | ORFS after GRT | Plan stage | Ratio |
|---|---:|---|---:|
| `tx_cnt` | **337 ps** | (not in the plan) | |
| `rx_cnt` | 308 ps | RX FIFO count, 226 ps | 1.36 |
| `rx_mem` | 268 ps | bus / receiver write | |
| `prdata_q` | 245 ps | IIR → PRDATA, 234 ps | 1.05 |
| `tsr` | 258 ps | TX load, 186 ps | 1.39 |
| `bcnt` | 234 ps | baud, 168 ps | 1.40 |
| `tmo_cnt` | 243 ps | timeout, 163 ps | 1.49 |

The critical path (rtlq and ORFS agree) runs
`bcnt → (bcnt == 1) = tick → t_bit_end → t_load → tx_cnt + push − pop → tx_cnt`. It is a control
chain across three blocks (baud generator, transmitter state machine, FIFO counter), and the plan
listed each block separately. rtlq reported a second effect: the 5-bit `cnt + push − pop` is
synthesized as one 3-operand adder (a Yosys `$macc` cell): 177 ps, 44 % of the path's data delay.
Added to the plan, the missed stage costs 18.5 units: under the target, but the longest stage.

### 5.3 Second pass (v2) and comparison with OpenCores

v2 changes:
- the tick is a look-ahead register: `tick <= (bcnt_next == 1)`;
- the counters are written as `case ({push, pop})`: `+1` / `−1` / hold.

| | UART v1 | UART v2 | OpenCores |
|---|---:|---:|---:|
| rtlq | 450 ps | 393 ps | 358 ps |
| ORFS synthesis | 380 ps | 406 ps | 334 ps |
| ORFS after GRT | **337 ps** | **313 ps** | **292 ps** |
| Cell area after GRT | 474 µm² | 465 µm² | 555 µm² |
| Flip-flops | 509 | 510 | 606 |
| Vivado | 2.77 ns | 2.57 ns | 2.50 ns |
| Vivado LUT / FF | 352 / 200 | 341 / 201 | 510 / 350 |

v2 is 7 % faster than v1 after global route.
- **New critical path:** it still ends at `tx_cnt`. It now starts at the line control register
  `lcr`: the frame format decides when the transmitter takes the next character from the FIFO.
- **Why the counter change did less than planned:** synthesis did not keep the separate increment
  and decrement. Yosys `opt_share` merges mutually exclusive operators into one adder behind a
  multiplexer, which restores the original structure. The same happened on the receive side (`rx_cnt`
  303 ps, plan 165 ps). The receive control chain (tick → sample → push → count) was again missing
  from the plan.

OpenCores is 7 % faster and 19 % larger.
- **Its critical paths:** the divisor counter `dlc` (292 ps), the bus read data `wb_dat_o`
  (292 ps), the LSR flags (291 ps).
- **Its balance:** 30 register groups lie within 20 % of the critical one, against 7 for v2.

**Conclusion for the UART:** for a protocol IP with short paths, the timing info gives a correct,
compact design of similar speed. The remaining gap comes from control chains that a stage-by-stage
plan does not see.

## 6. Accuracy of the plans

Measured period of each register group (ORFS after CTS + GRT) divided by the plan's estimate of its
stage:

| Design | Stage → register group | Plan | Measured | Ratio |
|---|---|---:|---:|---:|
| SHA v1 | round → `a` | 547 | 831 | 1.52 |
| SHA v1 | schedule → `w` | 430 | 790 | 1.84 |
| SHA v2 | round → `a` | 333 | 505 | 1.52 |
| SHA v2 | schedule → `w` | 298 | 462 | 1.55 |
| SHA v2 | round → `e` | 273 | 448 | 1.64 |
| SHA v2 | `k_q` | 181 | 279 | 1.54 |
| SHA v2 | pre, with the fan-out (re-checked plan) | 410 | 501 | 1.22 |
| SHA v2 | pre, first plan (fan-out missing) | 264 | 501 | 1.90 |
| SHA v2 | digest → `H` | 195 | 373 | 1.91 |
| SHA v3 | round → `a` | 333 | 508 | 1.53 |
| UART v1 | IIR → PRDATA | 234 | 245 | 1.05 |
| UART v1 | TX load → `tsr` | 186 | 258 | 1.39 |
| UART v1 | baud → `bcnt` | 168 | 234 | 1.40 |
| UART v1 | missed stage, added → `tx_cnt` | 269 | 337 | 1.25 |
| UART v2 | tx control → `tx_cnt` | 243 | 313 | 1.29 |

* **Ranking.** Once the omitted paths are added, the plan orders the long stages of each design
  as measured. In SHA-256 v2, the plan's order is round `a` > schedule > round `e` > `k_q`. The
  measured order is the same, with `pre` between them, where the fan-out puts it.
* **Ratio between versions.** Predicted v2 / v1 = 0.61, measured 0.61. UART v2 / v1 (with the missed
  stage): predicted 0.90, measured 0.93. **Decisions based on the plan are therefore correct.**
* **Absolute scale.** The measured period is 1.5-1.6 times the estimate for the SHA-256 datapath
  stages and 1.05-1.5 times for the UART. The table is measured with ideal wires (no load), an ideal
  clock and operands driven by dedicated registers. In the designs, the operands are high fan-out
  nets (each bit of `e` drives Σ1, Ch, `f` and the digest adder) and the clock tree adds skew.
* **The largest ratios (about 1.9)** are stages with a wide select that the plan did not count as a
  fan-out:
  - `pre` in the first plan (1.22 once the fan-out was added);
  - the digest `H`, whose 256 registers choose between the initial value, the sum and hold on a
    decoded state.
* **rtlq** (calibrated on ORFS after CTS + GRT) was within 3 % for SHA-256 v1, v2 and secworks, and
  7 % for v3. For the UARTs it was 23-34 % pessimistic: their paths are short and the clock tree and
  setup make up a larger share. It found both omitted paths.

## 7. Are the timing paths balanced?

Distribution of the required period over all register endpoints (ORFS after CTS + GRT):

| Design | Endpoints | Critical | Groups within 10 % / 20 % of the critical | Endpoints ≥ 90 % / ≥ 80 % | Median / critical |
|---|---:|---:|---|---:|---:|
| SHA v1 (straightforward) | 1034 | 831 (`a`) | `a`, `e`, `w` / same; then `H` at 46 % | 267 / 465 | 77 % |
| SHA secworks | 1034 | 967 (`a_reg`) | `a_reg`, `e_reg` / same; then `w_mem` at 52 % | 26 / 40 | 32 % |
| **SHA v2 (skill, first pass)** | 1136 | 505 (`a`) | `a`, `pre_e`, `pre_a`, `w`, `e` (all within 12 %) | 48 / 104 | 61 % |
| SHA v3 | 1137 | 508 (`a`) | `a`, `pre_e`, `pre_a`, `w`, `e` | 36 / 96 | 54 % |
| **UART v1 (skill, first pass)** | 509 | 337 (`tx_cnt`) | `tx_cnt`, `rx_cnt` only | **4 / 8** | 72 % |
| UART v2 | 510 | 313 (`tx_cnt`) | `tx_cnt`, `rx_cnt`, `rx_mem` / 7 groups | 37 / 209 | 72 % |
| UART OpenCores | 606 | 292 (`dlc`) | 7 groups / 30 groups | 33 / 151 | 75 % |

* **SHA-256 v2 is balanced.** No single path dominates: the five datapath stages are within 12 %,
  and the critical one is the loop that cannot be shortened. In v1, three stages are equally long,
  but all three are 1.6 times longer than in v2.
* **secworks has one dominant stage.** Its round (`a_reg`, `e_reg`) is twice as long as anything
  else. Half of its endpoints need less than a third of its period.
* **UART v1 has one dominant pair.** The two FIFO counters (5 bits each) are 15-25 % above the bulk
  of the design. Most of the logic lies at 240-270 ps, close to the plan's longest listed stage
  (234 ps). This is the situation the timing info is meant to prevent. It came from the path the
  plan did not list. v2 spreads the top: 37 endpoints within 10 % instead of 4.

## 8. Does the timing info help the flow?

| Aspect | Verdict | Evidence |
|---|---|---|
| Choosing the structure of a datapath | **yes, strongly** | SHA-256: −39 % period and −20 % area against the straightforward version, with the gain predicted exactly by the plan; −48 % period and −17 % area against secworks |
| Balancing the stages | **yes, when the plan is complete** | SHA-256 v2: five stages within 12 %, critical = the floor. UART v1: one dominant pair, from an unplanned path |
| Choosing a target without a clock | yes | SHA-256: T = 24 units from the round loop, and the measured critical path is that loop. UART: T = 20 units; every planned stage, and the missed one once added, is under T |
| Predicting ps | no, by itself | the measurement after CTS and global route is 1.05-2 times the estimate; use rtlq or STA for numbers |
| Finding every path | no | two omissions, a high fan-out select and a cross-block control chain; `rtlq analyze` found both |
| Protocol / control IP | small effect | UART: 7 % slower than OpenCores with 16 % less area; timing is rarely the limiting factor of such IPs |

**Verdict.** The timing info is effective for what it was designed for: choosing structures and
placing registers. For SHA-256 its predictions translated one-to-one into measured gains. It does
not replace a timing check of the written RTL. The best flow is plan → RTL → `rtlq analyze` →
re-plan.

### Proposed additions to the timing info

1. **`op_costs.md` section 8 (RTL rules):** keep literal constants out of multi-operand sums. Fold
   them into one operand, or put them in a register. Yosys-class synthesis does not merge
   `x + y + K + z` into one carry-save sum (648 ps instead of 339 ps above).
2. **Checklist:** for every select or enable that drives more than 64 flip-flops, add a stage entry
   with its `max_fanout`. Drive wide load multiplexers from a register, not from logic that
   combines state and inputs.
3. **Checklist:** trace the control chains across blocks: counter compare → state machine → FIFO
   pointers and counts, on both the transmit and receive sides.
4. **Workflow:** after the RTL, run an RTL timing estimate and re-plan the stages it reports.
5. **Limits:** state the expected ratio to a placed and routed result (typically 1.3-1.6 times at
   ASAP7 after CTS and global route). Note that `opt_share` can merge exclusive `+1` / `−1` operators
   back into one adder.

## 9. Files

Not part of this repository:
- the generated RTL, plans, testbenches and run scripts (kept in the local measurement workspace,
  `validation/rtlgen/`);
- the open-source references (`third_party/`).

Per version, the workspace holds:
- `sha256/sha256_core_v{1,2,3}.v` and `uart16550/uart16550_apb{,_v2}.v`: RTL; the header of each
  file holds its plan, techniques and assumptions;
- `*/plan/*.json`: timing plans, including the re-checked plans with the missed paths;
- `*/tb/`: testbenches and the SHA-256 vector generator;
- `collect.py`, `balance.py`, `stage_report.py`: the tables of this page.

ORFS reports are in `validation/asap7/ref/rtlgen_*`, and Vivado reports in
`validation/rtlgen/vivado/`.
