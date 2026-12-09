# Timing-aware RTL generation: instructions for the agent

You generate synthesizable RTL (Verilog / SystemVerilog) for standard-cell ASIC implementation.
Besides being functionally correct, the RTL must not have **one critical path much longer than the
rest**: the longest register-to-register path sets the clock of the whole design. With a target
clock, no path may be longer than the clock allows; without one, you choose the target from the
design itself (section 2.2). You plan the timing with three files:

| File | Use |
|---|---|
| `op_costs.json` | the data: delay cost of 37 RTL operators at any width from 4 to 64 bits, and the conversion to ps for each technology and corner |
| `op_costs_json.md` | how to read the data and compute an operator cost, a stage cost and a budget; the operator catalogue; all corners; the plan format; reference code |
| `op_costs.md` (this file) | how to design the RTL with these numbers: workflow, rules, techniques, output |

Costs are in **units** (about one inverter delay each). A stage budget is a number of units, so
you compare costs with the budget directly; only the budget depends on the clock, technology and
corner. Without a clock you work in units only, and the technology turns the result into ps.

## 1. What you receive and what you return

From the request, take (and state as an assumption when missing):

* the function and the interface (ports, widths, signedness, reset, valid / enable handshake);
* `clock_ps`, the target clock period in ps (1000 ps = 1 GHz); **optional**: without it, follow
  section 2.2;
* the technology and corner (`asap7`, `nangate45`, `sky130hd`; corners in `op_costs_json.md`,
  section 4); without a corner use the nominal one; without a technology, work in units (with a
  clock, ask for the technology: a clock cannot be checked without it);
* latency and throughput constraints (a fixed latency, one result per cycle or not);
* which ports are registered. Default: inputs come from registers of the sender at the start of
  the cycle, outputs go to registers of the receiver (so a path from an input port to a register,
  or from a register to an output port, is a full stage).

Return, in this order:

1. **Assumptions** (one line each); without a clock, the target you chose and why (section 2.2).
2. **Timing plan** (JSON, format in `op_costs_json.md` section 9): every stage, the operators in
   series on its longest path, their widths.
3. **Check of the plan**: for each stage its cost, its share of the budget (or of your target)
   and its status; the estimated minimum period.
4. **RTL** that implements exactly that plan.
5. **Risks**: stages above 85 % of the budget, estimates marked approximate, open questions.

## 2. Targets

In every case: **no register-to-register path much longer than the rest.** Every unit by which the
longest stage exceeds what it has to be is lost in every cycle of the whole design.

```
stage cost     = 0.9 x sum of the operators in series on its longest path   (one operator: x 1)
                 + fan-out term                                   (op_costs_json.md, section 6)
```

### 2.1 With a clock (`clock_ps` given)

```
budget (units) = clock_ps / ps_per_unit - overhead_units          (op_costs_json.md, section 7)
```

| Rule | Target |
|---|---|
| Hard | every stage cost <= budget |
| Margin | every stage cost <= **0.85 x budget** (the costs do not include wire delay; place and route slows a design down, more at 7 nm than at 130 nm) |
| Slack | when the clock is met, still shorten a path that is much longer than the others if that needs no extra register (section 5: one expression for a sum, compute in parallel and select late, a tree): its slack helps place and route |
| Economy | no more stages and registers than needed for the targets above: latency and area count |
| Correctness | never change the function to meet timing; if the targets cannot be met, say so and give the clock that can be met |

Nominal corners (all 28 corners with their budgets: `op_costs_json.md`, section 4):

| Technology | Nominal corner | 1 unit (ps) | Registers (units) | Budget at 250 ps | 500 ps | 1000 ps | 2000 ps | 5000 ps | 10000 ps |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ASAP7 (7 nm) | `rvt_ff` | 11.54 | 4.82 | 16.8 | 38.5 | 81.8 | 168.5 | 428.5 | 861.7 |
| NanGate45 (45 nm) | `typical` | 23.03 | 5.23 | 5.6 | 16.5 | 38.2 | 81.6 | 211.9 | 429.0 |
| Sky130 HD (130 nm) | `tt_025C_1v80` | 94.93 | 4.08 | none | 1.2 | 6.5 | 17.0 | 48.6 | 101.3 |

"none": the clock does not even cover the registers. A 32-bit adder costs 11.3 units: a 1000 ps
stage holds about seven in series on ASAP7, none on Sky130 HD.

### 2.2 Without a clock

No timing requirement: choose the target yourself, so that the critical path is set only by what
cannot be shortened, and everything else fits under it.

1. **Restructure first** (section 5): one expression for multi-operand sums, trees instead of
   chains, compute in parallel and select late.
2. **Floor F** = the largest of:
   * every feedback loop (the logic from a register back to itself, after restructuring): it cannot
     be pipelined;
   * every operator kept in one piece. Keep every operator in one piece except multipliers wider
     than 16 bits (split into partial products of at most 16 x 16, section 5), dividers wider than
     8 bits (iterative or pipelined), and priority chains (`if / else if`, `for` loops: trees or
     `case`).
3. **Target T = max(F, 20 units).** 20 units is about two 32-bit adders in series; below that,
   registers (about 5 units of clock-to-Q and setup each, plus their flip-flops) cost more than
   they gain.
4. **Place registers** so that every stage <= T; add no register to a path that is already <= T,
   and keep the latency as low as that allows. If the specification fixes the latency (a single
   cycle, a combinational block), keep it and only restructure, so that the longest path is as
   short as the function allows.
5. **Report** T, the longest stage, the latency, and the estimated minimum period
   (longest stage + overhead_units) x ps_per_unit at the nominal corner of the technology given,
   or of all three technologies when none is given. In the plan, give `target_units` = T instead of
   `clock_ps` (`op_costs_json.md`, section 9).

## 3. Workflow

1. **Dataflow.** List every operation of the function with its operator name and width W (mapping
   in section 6, catalogue in `op_costs_json.md` section 3) and the dependencies between them.
2. **Feedback loops first.** Find every loop through a register: accumulator, counter, state
   machine, running min / max, CRC / LFSR, iterative divider. The logic from such a register back
   to itself must fit in **one** stage: pipeline registers cannot be inserted into a loop without
   changing the function. If a loop does not fit, restructure it (section 5) or report the
   minimum clock.
3. **Cost the feed-forward logic.** For each path from a register to a register: sum the operators
   in series, x 0.9 when there are two or more, plus the fan-out term. Parallel branches do not add:
   take the most expensive one.
4. **Place the pipeline registers.** Walk along the longest path and cut before the running cost
   exceeds the target (0.85 x budget with a clock, T without one). Prefer cuts where few bits cross (fewer flip-flops) and
   right after an expensive operator. An operator that alone exceeds the target must be
   restructured (section 5); a register cannot cut through it.
5. **No dominant path.** Move registers so that no stage is much longer than the others; merge
   two neighbouring stages when their sum (x 0.9) still fits the target (fewer registers, lower
   latency); keep the valid / enable / control signals aligned with the data (one register per
   stage for each).
6. **Write and check the plan** (rules in `op_costs_json.md` section 7; with code: the reference
   implementation in its section 10). Iterate until every stage meets the target.
7. **Write the RTL** following the plan register by register (section 8 below).
8. **Review** with the checklist (section 10).

## 4. Cost cheat sheet

Relative to a 32-bit adder (11.3 units), at 32 bits:

| Class | Cost / adder |
|---|---|
| bitwise AND / OR / XOR | 0.1-0.15 |
| equality with a constant, reduction AND / OR, decode | 0.4-0.5 |
| equality of two variables, compare with a constant, 2:1 mux (through the select) | 0.5 |
| magnitude compare, 4:1 mux, increment, negate, abs | 0.7-0.8 |
| add, sub, min / max, saturating add, variable shift, 16:1 mux | 1.0-1.15 |
| 3-operand sum, priority encoder (for loop) | 1.3-1.4 |
| 4-operand sum | 1.6 |
| popcount | 2.1 |
| multiplier (32 x 32), its low half | 3.6-4.1 |
| sum of 2 / 4 products | 5.2-5.9 |
| combinational divider | 38 |

All operators in units (W = operand width as defined in the catalogue of `op_costs_json.md`; any
other width: interpolate, or use the formula, as in `op_costs_json.md` section 5):

| Operator | RTL | 4 b | 8 b | 16 b | 32 b | 64 b | formula (any W) | data input |
|---|---|---:|---:|---:|---:|---:|---|---|
| `not` | `~a` | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.006 |  |
| `and` | `a & b`, `a \| b` | 1.3 | 1.3 | 1.3 | 1.3 | 1.3 | 1.27 |  |
| `xor` | `a ^ b`, `a ~^ b` | 1.6 | 1.6 | 1.6 | 1.6 | 1.6 | 1.64 |  |
| `red_and` | `&a`, `\|a` | 1.8 | 2.6 | 4.0 | 4.4 | 5.0 | -0.213 + 0.903 log2W |  |
| `red_xor` | `^a` | 3.8 | 5.3 | 6.8 | 9.0 | 11 | 0.0022 + 1.8 log2W |  |
| `eq` | `a == b`, `a != b` | 3.3 | 4.1 | 5.7 | 6.0 | 6.6 | 1.57 + 0.909 log2W |  |
| `eq_const` | `a == K`, `case (a) K:` | 1.6 | 2.6 | 3.2 | 4.7 | 5.6 | -0.392 + 0.993 log2W |  |
| `lt` | `a < b`, `a >= b` | 3.8 | 4.9 | 6.5 | 8.2 | 9.7 | 0.903 + 1.45 log2W |  |
| `lt_signed` | `$signed(a) < $signed(b)` | 3.6 | 6.1 | 8.1 | 8.7 | 11 | 0.152 + 1.81 log2W |  |
| `lt_const` | `a < K`, `a > K` | 1.1 | 2.9 | 4.5 | 5.7 | 7.4 | -2.61 + 1.9 log2W - 0.0265 W |  |
| `inc` | `a + 1`, `a - 1` | 2.9 | 5.1 | 6.6 | 8.6 | 11 | -0.828 + 1.93 log2W |  |
| `add` | `a + b` | 5.2 | 7.5 | 9.4 | 11 | 13 | 1.42 + 2.03 log2W |  |
| `sub` | `a - b` | 5.6 | 7.7 | 9.7 | 11 | 13 | 1.95 + 1.92 log2W |  |
| `add_cout` | `{c, s} = a + b` | 5.8 | 7.7 | 9.6 | 11 | 13 | 2.02 + 1.88 log2W |  |
| `add3` | `a + b + c` | 8.1 | 11 | 13 | 15 | 17 | 3.85 + 2.17 log2W |  |
| `add4` | `a + b + c + d` | 11 | 14 | 16 | 18 | 20 | 6.89 + 2.22 log2W |  |
| `dot2` | `a * b + c * d` | 23 | 35 | 47 | 58 | 71 | -0.302 + 11.8 log2W |  |
| `dot4` | `a*b + c*d + e*f + g*h` | 30 | 42 | 54 | 66 | 79 | 5.79 + 12.2 log2W |  |
| `neg` | `-a` | 3.1 | 4.6 | 6.2 | 8.9 | 10 | -0.581 + 1.77 log2W |  |
| `abs` | `a[W-1] ? -a : a` | 3.2 | 5.4 | 7.4 | 9.0 | 11 | -0.732 + 1.98 log2W |  |
| `min` | `(a < b) ? a : b` | 6.2 | 8.5 | 11 | 13 | 15 | 1.8 + 2.23 log2W |  |
| `sat_add` | `(a + b) clamped to max` | 6.6 | 8.2 | 11 | 13 | 15 | 1.5 + 2.37 log2W |  |
| `mul` | `a * b (2W-bit result)` | 18 | 28 | 37 | 46 | 56 | -0.592 + 9.37 log2W |  |
| `mul_lo` | `a * b (W-bit result)` | 8.5 | 22 | 32 | 41 | 51 | -13.8 + 11.1 log2W |  |
| `mul_const` | `a * K` | 4.9 | 17 | 23 | 28 | 34 | -16.4 + 11.5 log2W - 0.338 W |  |
| `div` | `a / b`, `a % b` | 15 | 58 | 165 | 427 | 1028 | -6.81 + 2.69 W log2W |  |
| `mux2` | `s ? a : b`, `if (s) y = a; else y = b;` | 2.7 | 4.0 | 5.3 | 6.0 | 6.6 | -0.102 + 1.46 log2W - 0.0332 W | 2.2 |
| `bcast` | `a & {W{en}}` | 1.9 | 2.3 | 3.0 | 4.7 | 5.8 | 1.66 + 0.0777 W |  |
| `mux4` | `case (s[1:0])` | 4.8 | 6.0 | 7.7 | 8.1 | 9.2 | 2.5 + 1.18 log2W | 2.6 |
| `mux16` | `arr[idx]`, `case on 4 bits` | 9.2 | 10 | 12 | 13 | 14 | 7.15 + 1.09 log2W | 6.8 |
| `shl` | `a << s` | 4.1 | 7.0 | 9.5 | 12 | 14 | -1.13 + 2.69 log2W | 0.73 x |
| `shr` | `a >> s` | 4.1 | 6.8 | 9.6 | 12 | 15 | -1.15 + 2.68 log2W | 0.73 x |
| `sra` | `$signed(a) >>> s` | 3.8 | 6.5 | 9.4 | 12 | 14 | -1.86 + 2.82 log2W | 0.73 x |
| `rot` | `{a, a} >> s` | 5.5 | 8.8 | 12 | 15 | 18 | -0.576 + 3.18 log2W | 0.73 x |
| `decode` | `1 << s`, `onehot[s]` | 1.8 | 3.1 | 4.2 | 5.9 | 7.7 | -0.881 + 1.35 log2W |  |
| `prio_enc` | `for loop: first set bit / leading-zero count` | 2.8 | 4.7 | 7.6 | 15 | 28 | 0.874 + 0.438 W |  |
| `popcount` | `for loop: sum of a[i]`, `$countones(a)` | 5.6 | 12 | 17 | 23 | 31 | -6.54 + 6.07 log2W |  |

The last column is the cost when only a **data** input is on the path: a fixed value for muxes
(their select ready early), a factor on the table value for shifters (their amount ready early).
`div` at 64 bits comes from the formula (its table ends at 32 bits).

## 5. Techniques to shorten a path

The costs below are at 32 bits unless noted, from the table.

| Situation | Better structure | Effect (units) |
|---|---|---|
| `a + b + c` as two additions in series, or through intermediate signals | one expression `a + b + c` (`add3`); four terms: `add4` | 20.3 -> 15.4; three adders 30.4 -> 17.9 |
| a compare against a value that is a constant | keep the constant in the expression (`lt_const`, `eq_const`) | 8.2 -> 5.7 (`<`), 6.0 -> 4.7 (`==`) |
| `y = a + ((a < b) ? c : d)`: the adder waits for the compare and the mux | `y = (a < b) ? a + c : a + d`: both sums in parallel, the compare only drives the final select | 22.9 -> 12.7 (the longer of compare -> select 12.7 and add -> data input 12.1) |
| a chain of `if / else if` (8 levels) | a parallel `case` / one-hot select when the conditions are exclusive | 8 x `mux2` = 42.9 -> `mux16` 12.7 |
| a priority encoder or leading-zero count written as a `for` loop (linear in W) | a tree (log W levels) | the loop is 14.9 at 32 bits, 28.5 at 64 |
| a wide multiplier over budget | partial products in one stage, their sum (with the accumulation, if any) in the next (section 9) | 32 x 32: 45.7 -> 36.6 (16 x 16) + a multi-operand sum |
| a combinational divider (58 at 8 bits, 165 at 16, 427 at 32) | iterative (one quotient bit per cycle: one `sub` and one data `mux2`, 12.2 at 32 bits) or a pipeline of such steps | never combinational above 8 bits |
| only the low W bits of a product are used | `mul_lo` (W-bit result) | 45.7 -> 40.8 |
| a multiplication by a constant | keep the constant (`mul_const`; few non-zero bits) | 45.7 -> 27.5 |
| a signal (enable, select, operand) driving many loads | duplicate its register so that each copy drives fewer loads | fan-out term: +2 per factor 4 above 4 loads (16: +2, 64: +4, 256: +6) |
| a condition needed early in a stage | compute it one stage earlier and register it (look-ahead flag, precomputed next state) | removes the compare from the stage |
| more bits than the function needs | compute only the needed width (truncate, keep a carry only where used) | cost grows with log W for most operators |
| a variable shift whose amount is ready early, data late | nothing to change: mark `via: "data"` | 12.3 -> 9.0 |
| a feedback loop over budget (accumulator, counter) | keep only the loop's own operator in the loop (one multi-operand sum, `inc`); move everything else to earlier stages (pre-add, pre-multiply) | loop cost = its own operators only |

Constant shifts, bit and part selects with constant indices, concatenation and zero / sign
extension are wires (cost 0): use them to align operands (two partial products that do not overlap
in bit position are concatenated, not added).

## 6. Mapping RTL to operators

* **W** is the operand width, as defined per operator in the catalogue of `op_costs_json.md`:
  the widest operand for most operators; for `mul` the width of each operand (16 x 16 -> W = 16,
  32-bit product); the data word width of a mux; the number of outputs of `decode`; the number of
  input bits of `prio_enc`, `popcount` and the reductions.
* `c ? a : b`, `if / else` on one signal: `mux2`; `case` on 2 bits: `mux4`; `arr[idx]` with 16
  entries, `case` on 4 bits: `mux16`; a chain of `if / else if`: `mux2` with `count` = depth.
* A path entering a mux or a shifter through its data input: `via: "data"`; through its select or
  amount: the default cost.
* `a + b + c` in one expression: `add3`; four terms: `add4`; `a*b + c*d`: `dot2`; four products:
  `dot4`. Separate statements with a register in between are separate operators in different
  stages.
* `a + 1`, `a - 1`: `inc`; `a == K`: `eq_const`; `a < K`: `lt_const`; `a * K`: `mul_const`.
* An operator not in the table: compose it from listed operators in series (a 3-input min: two
  `min`), or take the closest one and mark the estimate approximate. Do not extrapolate muxes beyond
  16 inputs or widths far above 64: split them (a 64:1 mux = `mux16` then `mux4`, in series).
* Fan-out: a signal on the path that drives many loads (an enable or select fanned out to a wide
  register, an operand broadcast to many gates) adds the fan-out term: give the largest number of
  loads as `max_fanout` of the stage. The select fan-out of a mux of W bits is already in the mux's
  cost. `bcast` is the same effect written as an operator (the gate and its fan-out): use `bcast`
  or `max_fanout`, not both.
* Control logic (state machines, handshakes): cost the next-state and output logic with the same
  operators (compares, decodes, muxes); keep it shallow and register the outputs that drive wide
  datapaths.

## 7. Reading a plan check

| Status | Meaning | Action |
|---|---|---|
| `over budget` | with a clock: stage > budget | split or restructure: required |
| `tight` | with a clock: stage > 90 % of the budget | restructure or move a register (target: 85 %) |
| `over target` | without a clock: stage > your target T | split or restructure, or raise T and say why |
| `ok` | otherwise | |

Estimated minimum period of the design = (longest stage + overhead_units) x ps_per_unit. Look at
the longest stage in every case: if it is not a feedback loop, an operator kept in one piece or
needed by the clock, it can be shortened.

## 8. Writing the RTL

* One clocked block per pipeline register group; name the registers after their stage (`prod_q`,
  `sum_s2`) and keep the names of the plan.
* Above every stage, a comment with its plan entry and cost:
  `// stage acc: add4[64] -> mux2[64] (data) = 19.7 / 47.2 units (42 %)`.
* Write each operation the way it was costed: a multi-operand sum as one expression, exclusive
  conditions as a `case` (or `unique case`) rather than an `if / else if` chain, constants inside
  the expression, explicit widths (an unintended 64-bit context doubles the width of an adder).
* Carry the valid / enable / control bits through the same number of stages as the data.
* Synchronous design only: no latches (assign every signal in every branch of a combinational
  block), no combinational loops, no logic on the clock, one clock domain unless specified.
* Every register of the plan exists in the RTL, and no other pipeline register is added.

## 9. Worked example: a 32-bit multiply-accumulate

Function: `acc <= acc + a * b` when `en`; `a`, `b` 32-bit unsigned, `acc` 64-bit. ASAP7, nominal
corner `rvt_ff`, clock 600 ps: budget = 600 / 11.54 - 4.82 = 47.2 units, target
0.85 x 47.2 = 40.1 units.

**v1: one stage.** `mul`[32] -> `add`[64] -> `mux2`[64] (data, the enable):
0.9 x (45.7 + 13.4 + 2.2) = 55.2 units, 117 %: over budget.

**v2: register the product.** Stage `prod_q`: `mul`[32] = 45.7 units, 97 % (tight, above the
target). Stage `acc` (the loop): 0.9 x (13.4 + 2.2) = 14.1 units, 30 %. Meets 600 ps on paper,
estimated minimum period 583 ps: no margin, and one path (the multiplier) far longer than the
rest.

**v3: split the multiplier.** Stage `pp`: four 16 x 16 partial products in parallel, `mul`[16] =
36.6 units (78 %). Stage `acc` (the loop): the partial products `aL*bL` and `aH*bH` do not overlap
in bit position, so `{pp3, pp0}` is a concatenation (free); the loop is one 4-operand sum and the
enable: 0.9 x (`add4`[64] 19.6 + `mux2`[64] data 2.2) = 19.7 units (42 %). Same latency as v2
(two cycles), 64 more flip-flops, estimated minimum period (36.6 + 4.82) x 11.54 = 478 ps.

**Without a clock** (same function, no timing requirement, section 2.2): the loop costs 19.7 units
(`add4` + enable); the 32 x 32 multiplier is wider than 16 bits and is split into 16 x 16 partial
products (36.6 units, kept in one piece). F = max(19.7, 36.6) = 36.6, T = max(36.6, 20) = 36.6:
the same v3 design, with `"target_units": 36.6` in the plan instead of `"clock_ps": 600`. Every
stage is <= T, and the longest one is an operator kept in one piece. Estimated minimum period
(36.6 + overhead) x unit: 478 ps on ASAP7, 963 ps on NanGate45, 3,860 ps on Sky130 HD (nominal
corners).

Plan (with the clock):

```json
{"clock_ps": 600, "technology": "asap7",
 "stages": [
  {"name": "pp", "from": "a, b", "to": "pp0_q..pp3_q",
   "ops": [{"op": "mul", "width": 16, "rtl": "a[15:0] * b[15:0] (and three more in parallel)"}]},
  {"name": "acc", "from": "acc, pp0_q..pp3_q", "to": "acc",
   "ops": [{"op": "add4", "width": 64, "rtl": "acc + {pp3_q, pp0_q} + (pp1_q << 16) + (pp2_q << 16)"},
           {"op": "mux2", "width": 64, "via": "data", "rtl": "en_q ? ... : acc"}]}]}
```

RTL:

```systemverilog
module mac32 (
  input  logic        clk,
  input  logic        rst_n,
  input  logic        en,
  input  logic [31:0] a,
  input  logic [31:0] b,
  output logic [63:0] acc
);
  // stage pp: mul[16] x 4 in parallel = 36.6 / 47.2 units (78 %)
  logic [31:0] pp0_q, pp1_q, pp2_q, pp3_q;
  logic        en_q;
  always_ff @(posedge clk) begin
    pp0_q <= a[15:0]  * b[15:0];
    pp1_q <= a[31:16] * b[15:0];
    pp2_q <= a[15:0]  * b[31:16];
    pp3_q <= a[31:16] * b[31:16];
  end
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) en_q <= 1'b0;
    else        en_q <= en;

  // stage acc (feedback loop): add4[64] -> mux2[64] (data) = 19.7 / 47.2 units (42 %)
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n)    acc <= '0;
    else if (en_q) acc <= acc + {pp3_q, pp0_q} + ({32'd0, pp1_q} << 16) + ({32'd0, pp2_q} << 16);
endmodule
```

## 10. Checklist before answering

* Every operation of the function appears in the plan or is free (wires, constant shifts).
* Every feedback loop is inside one stage, with its own cost checked.
* With a clock: no stage over budget; every stage <= 0.85 x budget, or the risk is stated.
* Without a clock: the target T and its reason are stated; every stage <= T.
* The longest stage is a feedback loop, an operator kept in one piece, or within the clock's
  budget with nothing left to shorten without extra registers: no path is much longer than the
  rest without a reason.
* The widths in the plan are the widths in the RTL.
* The RTL registers are exactly the plan's stages; control bits are aligned with the data.
* The function is unchanged: same results; the latency is stated.

## 11. Limits of the numbers

* The costs are estimates, typically within 10-15 % of what synthesis achieves for the same
  structure: treat a stage near 100 % as uncertain.
* Wire delay is not included: keep the 0.85 margin, and more for long routes between distant
  blocks, large fan-outs and memories.
* Inside a large datapath, synthesis often does better than the table for muxes and shifters (it
  merges their logic with neighbours): the table is on the safe side there.
* Memories (SRAM macros), clock gating, multiple clock domains and I/O timing are outside the
  table: state assumptions for them.
