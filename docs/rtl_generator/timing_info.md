# Timing info for RTL generation: the three files

This page describes the operator timing package used by the `rtl-generator` agent skill: what
each of its three files contains, what an RTL generation agent gets from it, how the numbers were
produced and how accurate they are, and how the package is used. The trial of the skill on two IPs
is in [trial_results.md](trial_results.md).

## 1. Purpose

An LLM that writes RTL sees the function and not the delay of what it writes. Typical results:
- a 5-operand sum built from chained adders;
- an `if / else if` chain where a parallel `case` would do;
- an array indexed in the middle of an adder tree;
- a control signal fanned out to a thousand flip-flops.

Each of these is correct, and each of them sets the clock of the whole design.

The package gives the agent the delay of every RTL operator **before** it writes the RTL. With it,
the agent plans every register-to-register stage, places the registers, and restructures the long
stages. The goal: **no register-to-register path much longer than the rest**:
- with a target clock, no stage longer than the clock allows;
- without one, the longest stage set only by what cannot be shortened (a feedback loop, an
  operator kept in one piece).

## 2. The package

```
.claude/skills/rtl-generator/          Claude Code skill (project scope)
  SKILL.md                             when to use the skill, procedure, rules
  timing_info/
    op_costs.json                      the data
    op_costs_json.md                   how to read and compute with the data (specification)
    op_costs.md                        how to design RTL with the numbers (agent instructions)
```

The three files are self-contained. They refer to each other by file name only, so they can be
given to any agent flow, not only Claude Code. Their sources in this repository are
`rtlq/prompts/op_costs.json`, `docs/op_costs_json.md` and `docs/op_costs.md`.

| File | Size | Role | What the agent gets | What the agent does with it |
|---|---:|---|---|---|
| `op_costs.json` | 52 KB | data | delay of 37 RTL operators at any width from 4 to 64 bits, in units; ps per unit and register overhead for 3 technologies and 28 corners; chaining and fan-out rules | looks up operator costs; converts a clock into a stage budget, and units into ps |
| `op_costs_json.md` | 34 KB | specification | which fields to read; normative rules for operator cost, stage cost, budget and status; the operator catalogue; all 28 corners with stage budgets; the timing plan format; a reference implementation; worked examples | computes costs exactly and consistently; checks its own timing plan with the reference code |
| `op_costs.md` | 23 KB | design instructions | targets with and without a clock; an 8-step workflow; a cost cheat sheet; techniques to shorten a path, with numbers; RTL-to-operator mapping; RTL writing rules; a worked 32-bit MAC example; a checklist; limits | plans the stages, restructures the stages over target, writes RTL that matches the plan, reports risks |

## 3. `op_costs.json`: the data

### 3.1 Unit

Costs are in **units**. One unit is the FO4 delay of the library: the smallest inverter driving
four copies of itself, mean of rise and fall, at converged slew (`INVx1` on ASAP7, `INV_X1` on
NanGate45, `inv_1` on sky130hd). A cost in units is roughly the same number on every library, so a
plan written in units holds for all of them; only the conversion to ps changes:

```
ps = units x ps_per_unit(technology, corner)
stage budget (units) = clock_ps / ps_per_unit - overhead_units
```

`overhead_units` is the clock-to-Q plus setup of a flip-flop of that corner, in units.

### 3.2 Top-level layout

| Key | Content | Needed by the agent |
|---|---|---|
| `schema` | `rtlq.op_costs/2` | check only |
| `operators.<op>` | one entry per operator (section 3.3) | yes |
| `unit.corners.<tech>.<corner>` | `ps_per_unit`, `overhead_units`, `fo4_ps`, `scale` | yes |
| `unit.nominal_corner` | the corner used when none is given: asap7 `rvt_ff`, nangate45 `typical`, sky130hd `tt_025C_1v80` | yes |
| `chaining` | `factor` 0.9 and its rule | yes |
| `fanout` | `free_up_to` 4, `fo4_per_x4` 2.0: a net with N > 4 loads adds `2 x log4(N / 4)` units | yes |
| `register_overhead_fo4` | 4.7 units, for a technology that is not in the file | rarely |
| `formula` | the width formula, in words | reference |
| `widths` | `[4, 64]` | reference |
| `description`, `measured_on`, `accuracy`, `register_overhead_by_technology`, `operators.<op>.fo4_range / per_technology / accuracy`, `chaining.measured / prediction_*` | how the data was measured and how accurate it is | no (background) |

### 3.3 Operator entries

There are 37 operators in 11 categories:

| Category | Operators |
|---|---|
| logic | `not`, `and` (also `or`), `xor` |
| reduction | `red_and` (also `red_or`), `red_xor` |
| compare | `eq`, `eq_const`, `lt`, `lt_signed`, `lt_const` |
| arithmetic | `inc`, `add`, `sub`, `add_cout`, `add3`, `add4`, `neg`, `abs`, `min`, `sat_add` |
| multiply | `mul`, `mul_lo`, `mul_const`, `dot2`, `dot4` |
| divide | `div` |
| multiplexer | `mux2`, `mux4`, `mux16` |
| fan-out | `bcast` |
| shift | `shl`, `shr`, `sra`, `rot` |
| decode | `decode` |
| encode | `prio_enc`, `popcount` |

The entry of `add` (background fields shortened):

```json
"add": {
  "category": "arith",
  "description": "adder (W-bit result)",
  "rtl": ["a + b"],
  "result_width": "W",
  "formula": {"1": 1.4192, "L": 2.0285},
  "fo4": {"4": 5.24, "6": 7.06, "8": 7.55, "12": 9.07, "16": 9.37, "24": 10.73, "32": 11.26, "48": 12.8, "64": 13.44},
  "per_technology": {"32": {"nangate45": 11.86, "sky130hd": 12.96, "asap7": 9.29}},
  "accuracy": {"formula_max_err_pct_at_fit_widths": 5.6, "formula_mape_pct_at_test_widths": 2.4}
}
```

| Field | Meaning |
|---|---|
| `fo4` | measured cost in units at 9 widths (4, 6, 8, 12, 16, 24, 32, 48, 64 bits); between them, interpolate linearly in log2 W |
| `formula` | cost at any width: `max(0, a + b·log2 W + c·W + d·W·log2 W)` with W clamped to at least 2; keys `1`, `L`, `W`, `WL`, a missing key is 0. Used outside the tabulated widths (`div` above 32 bits) |
| `rtl` | RTL patterns the cost applies to, as code (`a + b`) or in words (`for loop: sum of a[i]`) |
| `result_width`, `description`, `note` | what the operator computes, its W definition, usage advice |
| `data_input_fo4` | multiplexers: cost when only a data input is on the path (select ready early): `mux2` 2.2, `mux4` 2.6, `mux16` 6.8 units |
| `data_input_factor` | shifters and rotators: cost through the data input = 0.73 x the table cost (shift amount ready early) |

W is the operand width: the widest operand for most operators, the width of each operand for
`mul` (16 x 16 → W = 16), the data width of a multiplexer, the number of outputs of `decode`, and
the number of input bits of `prio_enc`, `popcount` and the reductions.

Costs at 32 bits, relative to the 32-bit adder (11.3 units):

| Class | Cost / adder |
|---|---|
| bitwise AND / OR / XOR | 0.1-0.15 |
| equality with a constant, reduction AND / OR, decode | 0.4-0.5 |
| equality of two variables, compare with a constant, 2:1 mux through the select | 0.5 |
| magnitude compare, 4:1 mux, increment, negate, abs | 0.7-0.8 |
| add, sub, min / max, saturating add, variable shift, 16:1 mux | 1.0-1.15 |
| 3-operand sum, priority encoder (`for` loop) | 1.3-1.4 |
| 4-operand sum | 1.6 |
| popcount | 2.1 |
| multiplier 32 x 32, its low half | 3.6-4.1 |
| sum of 2 / 4 products | 5.2-5.9 |
| combinational divider | 38 |

### 3.4 Technologies and corners

`ps_per_unit` / `overhead_units` (units) per corner, sorted from fast to slow:

| Technology | Corners | ps_per_unit range | Nominal corner |
|---|---:|---|---|
| asap7 (7.5-track) | 9: RVT / LVT / SLVT x FF / TT / SS | 8.17 (slvt_ff) to 22.91 (rvt_ss); overhead 4.7-5.4 | `rvt_ff`: 11.54 ps, 4.82 |
| nangate45 | 3: fast, typical, slow | 13.77 to 79.89; overhead 4.9-5.4 | `typical`: 23.03 ps, 5.23 |
| sky130hd | 16 PVT corners (ff / tt / ss, −40 to 100 °C, 1.28 to 1.95 V) | 60.50 (ff_100C_1v95) to 635.84 (ss_n40C_1v28); overhead 3.9-4.8 | `tt_025C_1v80`: 94.93 ps, 4.08 |

Stage budgets at the nominal corners:

| Clock | asap7 rvt_ff | nangate45 typical | sky130hd tt |
|---|---:|---:|---:|
| 250 ps (4 GHz) | 16.8 | 5.6 | - |
| 500 ps (2 GHz) | 38.5 | 16.5 | 1.2 |
| 1000 ps (1 GHz) | 81.8 | 38.2 | 6.5 |
| 2000 ps (500 MHz) | 168.5 | 81.6 | 17.0 |
| 5000 ps (200 MHz) | 428.5 | 211.9 | 48.6 |

### 3.5 Rules carried by the data

```
operator cost  c(op, W)  = fo4[W], interpolated in log2 W, or the formula outside the table
stage cost               = 0.9 x (sum of the operators in series on the longest path)   (one operator: x 1)
                           + 2 x log4(N / 4) when the largest fan-out on the path is N > 4
budget                   = clock_ps / ps_per_unit - overhead_units
status                   = over budget (> 100 %), tight (> 90 %), ok           with a clock
                           over target (> T), ok                               without a clock
```

## 4. `op_costs_json.md`: how to read the data

The normative specification, written so that any agent or program computes the same numbers.

| Section | Content |
|---|---|
| 1. Quick start | the five steps from a clock to a checked plan |
| 2. Layout | the fields to read (11 paths with example values), the fields to ignore |
| 3. Operator entries | fields, W definition per operator, the catalogue (name, RTL, W, width range, data input, description, note) |
| 4. Units and ps | choosing the unit (technology and corner, nominal corner, a FO4 delay given directly); all 28 corners with PVT, ps per unit, register overhead and stage budgets at 250 to 10000 ps |
| 5. Operator cost | lookup, interpolation in log2 W, formula outside the table, data inputs; normative |
| 6. Stage cost | chaining factor 0.9, fan-out term; normative |
| 7. Budget and goal | budget, 0.85 margin, statuses, estimated minimum period `(longest stage + overhead) x ps_per_unit`, the no-clock target |
| 8. Mapping | pointer to `op_costs.md` section 6 |
| 9. Plan format | JSON plan: `clock_ps` or `target_units`, `technology`, `corner`, `stages[]` with `ops[]` (`op`, `width`, `count`, `via`, `rtl`) and `max_fanout` |
| 10. Reference implementation | Python 3.8+, standard library only: `python op_costs_ref.py op_costs.json plan.json [tech] [corner]` prints the check of a plan |
| 11. Worked examples | operator costs at tabulated, interpolated and extrapolated widths; units; plans with and without a clock |

The reference implementation was checked against the `rtlq opcost` implementation of this
repository on every operator at widths 1 to 100, all 28 corners and 3,000 random plans.

## 5. `op_costs.md`: how to design with the data

| Section | Content |
|---|---|
| 1. Inputs and outputs | what to take from the request (function, interface, clock, technology, latency, registered ports); what to return (assumptions, timing plan, plan check, RTL, risks) |
| 2. Targets | with a clock: hard limit 100 %, design target 85 % of the budget; without a clock: target T = max(feedback loops, operators kept whole, 20 units) |
| 3. Workflow | dataflow → feedback loops first → cost the feed-forward logic → place registers → no dominant path → check the plan → write the RTL → review |
| 4. Cost cheat sheet | relative costs and the full operator table at 4 to 64 bits with formulas |
| 5. Techniques | 14 situations with the better structure and its effect in units (table below) |
| 6. Mapping RTL to operators | W per operator, muxes and `case`, data inputs, multi-operand sums, constants, operators not in the table, fan-out |
| 7. Plan statuses | what to do for over budget, tight, over target |
| 8. Writing the RTL | stage naming, a cost comment above every stage, one expression per multi-operand sum, `case` for exclusive conditions, explicit widths, no latches, every planned register present |
| 9. Worked example | 32-bit multiply-accumulate in three versions (55.2 → 45.7 / 14.1 → 36.6 / 19.7 units), with and without a clock, RTL simulated against a reference model |
| 10-11. Checklist, limits | review list; what the numbers do not include |

Techniques, with numbers from the table (32 bits):

| Situation | Better structure | Effect (units) |
|---|---|---|
| `a + b + c` as two additions | one expression (`add3`); four terms: `add4` | 20.3 → 15.4; three adders 30.4 → 17.9 |
| compare with a value that is a constant | keep the constant in the expression | `<` 8.2 → 5.7, `==` 6.0 → 4.7 |
| `y = a + (cond ? c : d)` | `y = cond ? a + c : a + d` (compute in parallel, select late) | 22.9 → 12.7 |
| `if / else if` chain of 8 | parallel `case` / one-hot | 42.9 → 12.7 |
| priority encoder as a `for` loop | tree | 14.9 at 32 bits, 28.5 at 64 |
| wide multiplier | partial products, then their sum in the next stage | 45.7 → 36.6 + a multi-operand sum |
| combinational divider | iterative or pipelined | 427 → 12.2 per step |
| only the low half of a product used | `mul_lo` | 45.7 → 40.8 |
| multiply by a constant | keep the constant | 45.7 → 27.5 |
| high fan-out signal | duplicate its register | +2 per factor 4 above 4 loads |
| condition needed early | compute one stage earlier (look-ahead flag) | removes the compare |
| more bits than needed | compute only the needed width | cost grows with log W |
| shift with an early amount | mark `via: "data"` | 12.3 → 9.0 |
| feedback loop over target | keep only the loop's own operator in the loop | loop cost = its own operators |

## 6. How the data was produced

Every number in `op_costs.json` is measured. None is estimated from a cell count or a textbook
model.

| Step | Method |
|---|---|
| Samples | each operator in a register-to-register harness (`a, b, c, s <= inputs; y <= OP(a, b, c, s)`) at **18 widths**: 9 fit widths (4, 6, 8, 12, 16, 24, 32, 48, 64) and 9 held-out widths (5, 7, 10, 13, 20, 27, 40, 53, 61) |
| Synthesis | Yosys with delay-oriented ABC mapping, buffering and sizing: the same synthesis family as OpenROAD-flow-scripts |
| Timing | Liberty NLDM STA with separate rise / fall arcs per unateness; no wires (`set_load 0`), register-to-register only |
| Operator delay | minimum period of the sample minus the minimum period of a plain register-to-register `wire` design of the same width, which removes clock-to-Q, setup and the register output load |
| Libraries | NanGate45 (typical, fast, slow), sky130_fd_sc_hd (16 PVT corners), ASAP7 7.5-track (RVT / LVT / SLVT x FF / TT / SS, ORFS dont-use cells removed) |
| Functional check | every synthesized sample is simulated with the Liberty functions of its cells against the operator: **2,701 samples, 0 failures** |
| Normalisation | delay / FO4 of the library = units; the shared value of the table is the geometric mean of the three nominal corners |
| Width formula | the smallest subset of the terms `1, log2 W, W, W·log2 W` that best predicts left-out widths (leave-one-out over the fit widths), then tested on the held-out widths |
| Corners | `ps_per_unit` = FO4 of the corner x its scale (median ratio of the corner's operator costs to the shared values); `overhead_units` = clock-to-Q + setup of the corner in units |
| Chaining | 14 operator chains measured as one stage: 0.9 x the sum of their table costs predicts them |
| Data inputs | mux and shifter data-input costs derived from measured chains `add → mux / shifter`, consistent with the 0.9 chaining rule |
| Fan-out | `bcast` (one signal driving W gates) measured at 4 to 64 loads; the fan-out rule adds one buffer level of 2 units per factor 4 of loads above 4 |

### 6.1 Accuracy

| Check | Result |
|---|---|
| Measurement STA against OpenSTA 3.1 (same netlist) | 165 designs: mean absolute deviation 0.7 %, maximum 4.6 % |
| Ideal buffering of the measurement against OpenROAD `repair_design` + `repair_timing` (same netlists) | 165 designs: periods +5.3 % on average (the table is slightly pessimistic), range −11 % to +31 % |
| Consistency of the three libraries (cost ratios) | MAPE 7.5 %, p90 16.4 % |
| Width formula at held-out widths | 298 points: MAPE 4.1 %, p90 9.5 % |
| Interpolation between tabulated widths | MAPE 3.7 %, p90 8.9 % |
| Shared value against each library | MAPE: nangate45 8.6 %, sky130hd 9.8 %, asap7 10.7 % |
| 28 corners (unit scale) | residual MAPE 8.0 % |
| Chaining factor 0.9 | 14 chains: MAPE 7.5 %, maximum 15.1 % |
| End-to-end plans: timing plans written from the RTL of 12 benchmark designs, against the reference flow | nominal corners: MAPE 8.6 % (36 plans, maximum 35 %); 6 extreme corners: MAPE 10.2 % (72 plans, maximum 40 %) |

The table was measured without wires and without a clock tree. After placement, clock tree
synthesis and global routing, the minimum period is longer. On the two designs of the trial, the
measured period was 1.05 to 2 times the plan's estimate (typically 1.3 to 1.6), depending on the
stage (see [trial_results.md](trial_results.md), section 6). The table is for comparing structures
and placing registers. It is not a sign-off number.

## 7. Using the package

**In an agent.** The skill `rtl-generator` (`SKILL.md`) orders the work:
1. specification;
2. timing target;
3. micro-architecture;
4. timing plan and its check, iterated with the techniques until no stage is over target;
5. RTL;
6. self-checking testbench;
7. delivery: assumptions, plan, plan check, RTL, testbench result, risks.

Rules: ASIC standard cells only; no timing gain at the cost of correctness; numbers from the table,
not guesses; a construct the table does not cover is marked approximate.

A minimal plan and its check:

```json
{"target_units": 24.0, "technology": "asap7",
 "stages": [
  {"name": "round_a", "ops": [{"op": "xor", "width": 32, "count": 2},
                              {"op": "add4", "width": 32},
                              {"op": "mux2", "width": 32, "via": "data"}]},
  {"name": "pre", "ops": [{"op": "mux2", "width": 32}, {"op": "add4", "width": 32}], "max_fanout": 1100}]}
```

```
$ python op_costs_ref.py op_costs.json plan.json asap7
target 24.0 units/stage (no clock), 1 unit = 11.54 ps
  round_a                 21.0 units      243 ps    88 %  ok
  pre                     29.6 units      341 ps   123 %  over target
meets: False, longest stage 29.6 units, estimated minimum period 397 ps
```

**From the command line.** `rtlq opcost` gives the same rules in this repository:
- `--format card`: a compact timing card for a prompt;
- `--format corners`: the corner tables;
- `--check plan.json --tech asap7`: the check of a plan.

**Together with an RTL timing estimate.** A plan only covers the paths the agent writes into it.
The trial found two paths that the first plans omitted (a high fan-out select and a control chain
through a counter). The RTL estimate (`rtlq analyze`) found both at once. The recommended loop is
therefore: plan → RTL → `rtlq analyze` → re-plan the stages it reports. The accuracy of
`rtlq analyze` on open-source IPs, against OpenSTA and Vivado, is in
[rtlq_open_source_eval.md](rtlq_open_source_eval.md).

## 8. Limits

* Costs are for timing-driven synthesis of standard cells, without wires and clock skew. Long
  wires, congestion and the clock tree add to them (section 6.1).
* An operator that is not in the table is composed from listed operators or taken from the closest
  one, and marked approximate. Multiplexers above 16 inputs and widths far above 64 bits are split.
* The numbers describe what Yosys / ABC-class synthesis builds from the RTL as written. Two effects
  seen in the trial depend on the synthesis tool:
  - a literal constant inside a multi-operand sum prevented the merge into one carry-save sum;
  - `opt_share` merged an increment and a decrement into one adder behind a mux.
* FPGA timing is out of scope. The trial's Vivado results differ in places: the constant table was
  mapped into a block RAM, and small counters fit in one LUT.
