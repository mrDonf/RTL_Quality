# `op_costs.json`: specification and guide for RTL-generation flows

`op_costs.json` (schema `rtlq.op_costs/2`) gives the delay cost of 37 RTL operators (adders,
compares, multipliers, muxes, shifters, ...) for any operand width from 4 to 64 bits, and the
conversion of that cost to picoseconds for three standard-cell libraries at 28 process / voltage /
temperature corners. This page tells an RTL generation agent how to read the file and how to
compute, from it, the cost of an operator, the cost of a pipeline stage and the logic budget of a
stage at a target clock. How to use these numbers to design the RTL is in `op_costs.md`.

Contents:

1. the layout of the file and every field (sections 2-4), with all corners and their budgets;
2. the rules to compute a cost, a stage and a budget (sections 5-7);
3. the plan format (section 9);
4. a reference implementation in standard-library Python (section 10) and worked examples to check
   your own arithmetic (section 11).

The JSON file is the source of truth: the numbers quoted here are examples taken from it.

## 1. Quick start

```
1. Choose the technology and corner           -> ps_per_unit, overhead_units      (section 4)
2. Budget of one stage at the target clock    =  clock_ps / ps_per_unit - overhead_units   (units)
   (no clock: choose a target T in units yourself                 (op_costs.md, section 2.2))
3. For every stage, list the operators in series on its longest register-to-register path,
   with their operand widths                                     (op_costs.md, section 6)
4. Stage cost  = 0.9 x sum of their costs (1 operator alone: x 1) + fan-out term     (sections 5, 6)
5. Every stage must satisfy  stage cost <= budget (aim for 0.85 x budget), or <= T without a
   clock, and no stage may be much longer than the rest without a reason; otherwise move a
   register, split a stage, or restructure                       (section 7, op_costs.md)
```

Delay in ps of anything expressed in units = units x `ps_per_unit`.

The costs are what timing-driven synthesis achieves for each operator between registers, on
standard cells and **without wire delay**: keep the margin given in `op_costs.md` (section 2).

## 2. Layout of the file

The fields you need (everything else is background):

```
operators.<op>.fo4                  cost in units at the tabulated widths     {"4": 5.24, "8": 7.55, ...}
operators.<op>.formula              cost at any width                         {"1": a, "L": b, "W": c, "WL": d}
operators.<op>.data_input_fo4       muxes: cost through a data input          2.2
operators.<op>.data_input_factor    shifters: factor through the data input   0.73
operators.<op>.rtl / description / result_width / note    what the operator is, and advice
unit.corners.<tech>.<corner>.ps_per_unit                  ps of one unit                       14.99
unit.corners.<tech>.<corner>.overhead_units               flip-flop clock-to-Q + setup, units  5.36
unit.nominal_corner.<tech>          the corner to use when none is given      "rvt_ff"
chaining.factor                     operators in series                       0.9
fanout.free_up_to, fanout.fo4_per_x4    fan-out term                          4, 2.0
register_overhead_fo4               registers, for a technology not in the file   4.7
```

| Key | Type | Content |
|---|---|---|
| `schema` | string | `"rtlq.op_costs/2"`. A change of the major number (`/3`) may change the meaning of fields |
| `description` | string | one paragraph on the table (background) |
| `formula` | object | the width formula shared by all operators, in words: `expression`, `terms` (meaning of the keys `1`, `L`, `W`, `WL`), `width_range`, `note` (section 5) |
| `unit` | object | the cost unit, its length in ps per technology and corner (section 4) |
| `register_overhead_fo4` | number | clock-to-Q + setup in units, mean of the three libraries; for a technology that is not in the file |
| `register_overhead_by_technology` | object | background, not needed (use `unit.corners`) |
| `widths` | `[min, max]` | the width range of the table: `[4, 64]` |
| `operators` | object | one entry per operator, keyed by its name (section 3) |
| `fanout` | object | extra delay of a signal with many loads (section 6) |
| `chaining` | object | how operators in series add up (section 6) |
| `accuracy` | object | background, not needed |
| `measured_on` | object | background, not needed |

Ignore keys that are not described here; new keys may be added without a schema change.

## 3. Operator entries

`operators.<name>`, e.g. `operators.add`:

```json
{
  "category": "arith",
  "description": "adder (W-bit result)",
  "rtl": ["a + b"],
  "result_width": "W",
  "formula": {"1": 1.4192, "L": 2.0285},
  "fo4": {"4": 5.24, "6": 7.06, "8": 7.55, "12": 9.07, "16": 9.37, "24": 10.73, "32": 11.26, "48": 12.8, "64": 13.44}
}
```

| Field | Required | Meaning |
|---|---|---|
| `fo4` | yes | **cost in units at the tabulated widths**; key = width in bits as a string. Despite the name the values are *units* (section 4) |
| `formula` | yes | coefficients of the width formula (section 5) |
| `rtl` | yes | RTL patterns the cost applies to, as code (`a + b`) or in words (`for loop: sum of a[i]`); the first is the canonical one |
| `description`, `category` | yes | what the operator is; category: logic, reduction, compare, arith, mult, div, mux, fanout, shift, decode, encode |
| `result_width` | yes | width of the result as an expression of W (and S = select / amount bits) |
| `data_input_fo4` | mux2, mux4, mux16 | cost when only a **data** input is on the path (the default cost is through the select) |
| `data_input_factor` | shl, shr, sra, rot | factor on the cost when only the **data** input is on the path (the default cost is through the shift amount) |
| `note` | no | advice for the RTL writer |
| `fo4_range`, `per_technology`, `accuracy` | no | background, not needed: use `fo4` and `formula` |

### Operator catalogue

W is the width the cost is indexed by (third column); S = log2 W (the select, shift-amount or
count bits). Table widths: the range of the keys of `fo4` (`dot2` and `dot4` have no 48-bit
point); outside it the formula is used. The last column is `description` and `note` of the file.

| Operator | RTL | W is | Result bits | Table W | Data input | Note |
|---|---|---|---|---|---|---|
| `not` | `~a` | widest operand | W | 4-64 |  | bitwise NOT. Usually free: synthesis absorbs the inverter into the next gate or the flip-flop. |
| `and` | `a & b`, `a \| b` | widest operand | W | 4-64 |  | bitwise AND / OR. One gate level. |
| `xor` | `a ^ b`, `a ~^ b` | widest operand | W | 4-64 |  | bitwise XOR |
| `red_and` | `&a`, `\|a`, `a == '1`, `a != 0` | input bits | 1 | 4-64 |  | reduction AND / OR (all-ones / any-set test) |
| `red_xor` | `^a` | input bits | 1 | 4-64 |  | reduction XOR (parity) |
| `eq` | `a == b`, `a != b` | widest operand | 1 | 4-64 |  | equality of two variables |
| `eq_const` | `a == K`, `case (a) K:` | widest operand | 1 | 4-64 |  | equality with a constant. Compare with a constant: AND tree. |
| `lt` | `a < b`, `a >= b` | widest operand | 1 | 4-64 |  | unsigned magnitude compare (<, >, <=, >=) |
| `lt_signed` | `$signed(a) < $signed(b)` | widest operand | 1 | 4-64 |  | signed compare |
| `lt_const` | `a < K`, `a > K` | widest operand | 1 | 4-64 |  | compare with a constant (range / overflow check). Compare with a constant: much cheaper than comparing two variables. |
| `inc` | `a + 1`, `a - 1` | widest operand | W | 4-64 |  | increment / decrement (counter) |
| `add` | `a + b` | widest operand | W | 4-64 |  | adder (W-bit result) |
| `sub` | `a - b` | widest operand | W | 4-64 |  | subtractor |
| `add_cout` | `{c, s} = a + b` | widest operand | W+1 | 4-64 |  | adder with carry out |
| `add3` | `a + b + c` | widest operand | W | 4-64 |  | three-operand add (carry-save + one adder). Three operands: one carry-save level + one adder, much cheaper than two adders in series. |
| `add4` | `a + b + c + d` | widest operand | W | 4-64 |  | four-operand add (carry-save tree + one adder). Write multi-operand sums as one expression: synthesis builds one carry-save tree. |
| `dot2` | `a * b + c * d` | operand width | 2*W+1 | 4-64 |  | sum of two products (one carry-save tree). Sum of products in one expression: one shared carry-save tree, far less than mul + add. |
| `dot4` | `a*b + c*d + e*f + g*h` | operand width | 2*W+2 | 4-64 |  | sum of four products (one carry-save tree). Sum of products in one expression: one shared carry-save tree, far less than mul + add. |
| `neg` | `-a` | widest operand | W | 4-64 |  | two's complement negate |
| `abs` | `a[W-1] ? -a : a` | widest operand | W | 4-64 |  | absolute value |
| `min` | `(a < b) ? a : b` | widest operand | W | 4-64 |  | min / max (compare + mux) |
| `sat_add` | `(a + b) clamped to max` | widest operand | W | 4-64 |  | unsigned saturating add |
| `mul` | `a * b (2W-bit result)` | operand width | 2*W | 4-64 |  | multiplier, full 2W-bit product. Booth / Wallace tree + final adder. Pipeline above ~16 bits at high clock rates. |
| `mul_lo` | `a * b (W-bit result)` | operand width | W | 4-64 |  | multiplier, low W bits of the product |
| `mul_const` | `a * K` | widest operand | W+8 | 4-64 |  | multiply by a constant (3 non-zero bits: x37) |
| `div` | `a / b`, `a % b` | operand width | W | 4-32 |  | unsigned divider (combinational). Combinational divider: never in one cycle above 8 bits; iterate (1 bit / cycle) or pipeline it. |
| `mux2` | `s ? a : b`, `if (s) y = a; else y = b;` | data word width | W | 4-64 | `data_input_fo4` 2.2 | 2:1 mux (ternary). Value through the select input, whose fan-out is the width. Through a data input: data_input_fo4. |
| `bcast` | `a & {W{en}}` | loads | W | 4-64 |  | one bit driving W gates (fan-out W): enable / select broadcast. Extra cost of one signal fanning out to W loads; see the fan-out rule. |
| `mux4` | `case (s[1:0])` | data word width | W | 4-64 | `data_input_fo4` 2.6 | 4:1 mux (case on 2 select bits). Through the select. A data input costs data_input_fo4. |
| `mux16` | `arr[idx]`, `case on 4 bits` | data word width | W | 4-64 | `data_input_fo4` 6.8 | 16:1 mux (indexed array read). Through the select (indexed read of an array). A data input costs data_input_fo4. |
| `shl` | `a << s` | data width | W | 4-64 | `data_input_factor` 0.73 | variable shift left (barrel shifter). Through the shift amount. Data through the shifter: data_input_factor x this cost. |
| `shr` | `a >> s` | data width | W | 4-64 | `data_input_factor` 0.73 | variable logical shift right. Through the shift amount. Data through the shifter: data_input_factor x this cost. |
| `sra` | `$signed(a) >>> s` | data width | W | 4-64 | `data_input_factor` 0.73 | variable arithmetic shift right. Through the shift amount. Data through the shifter: data_input_factor x this cost. |
| `rot` | `{a, a} >> s` | data width | W | 4-64 | `data_input_factor` 0.73 | variable rotate. Through the rotate amount. Data through the rotator: data_input_factor x this cost. |
| `decode` | `1 << s`, `onehot[s]` | outputs (2^S) | W | 4-64 |  | binary to one-hot decoder (S -> W) |
| `prio_enc` | `for loop: first set bit / leading-zero count` | input bits | S+1 | 4-64 |  | priority encoder / leading-zero count (for loop). Written as a for loop it stays a priority chain: linear in W. A tree (log W) is much faster. |
| `popcount` | `for loop: sum of a[i]`, `$countones(a)` | input bits | S+1 | 4-64 |  | population count (for loop) |

## 4. Units and picoseconds

Costs are in **units**. One unit is about one FO4 delay (an inverter driving four copies of itself),
corrected per library so that one set of costs fits all libraries. Its length in ps depends on the
technology and the corner:

```json
"unit": {
  "name": "FO4",
  "ps": {"nangate45": 21.98, "sky130hd": 80.29, "asap7": 14.37},
  "technology_scale": {"nangate45": 1.048, "sky130hd": 1.182, "asap7": 0.803},
  "nominal_corner": {"nangate45": "typical", "sky130hd": "tt_025C_1v80", "asap7": "rvt_ff"},
  "corners": {
    "asap7": {"rvt_tt": {"fo4_ps": 19.55, "scale": 0.767, "ps_per_unit": 14.99, "overhead_units": 5.36,
                         "residual_mape_pct": 8.0}, "...": {}},
    "...": {}
  }
}
```

| Field | Meaning |
|---|---|
| `corners.<tech>.<corner>.ps_per_unit` | **ps of one unit at that corner** |
| `corners.<tech>.<corner>.overhead_units` | **clock-to-Q of the launching flip-flop + setup of the capturing one, in units** |
| `corners.<tech>.<corner>.fo4_ps`, `scale` | FO4 of the corner and its factor: `ps_per_unit = fo4_ps x scale` |
| `nominal_corner.<tech>` | the corner to use when none is given (it is also in `corners`) |
| `ps`, `technology_scale`, `cells`, `definition`, `from_rtlq_inv`, `corner_note`, `residual_mape_pct` | background, not needed |

**Choosing the unit (normative):**

1. Technology in `unit.corners` and a corner given: use that corner's `ps_per_unit` and
   `overhead_units`. An unknown corner name is an error (do not fall back silently).
2. Technology in `unit.corners`, no corner: use the corner `unit.nominal_corner[tech]`.
3. Technology not in the file, its FO4 delay known in ps (an inverter driving 4 copies of itself,
   mean of rise and fall, from the library or a quick STA): `ps_per_unit = FO4`,
   `overhead_units = register_overhead_fo4`. Expect a larger error: for the three libraries of
   the file, one unit is 0.80 to 1.18 FO4.
4. Otherwise: no ps. Costs in units can still be compared with each other and with a target in
   units (a plan without a clock), but not with a clock.

Technologies and corners in the file: NanGate45 (45 nm) `fast`, `typical`, `slow`; Sky130 HD
(130 nm) 16 corners named `<process>_<temperature>C_<voltage>`, e.g. `ss_n40C_1v28` = slow-slow,
-40 °C, 1.28 V; ASAP7 (7 nm predictive) `<vt>_<process>` with vt in rvt / lvt / slvt and process in
ff / tt / ss. All of them, fastest first, with the stage budget (section 7) at common clocks
("none": the clock does not cover the registers):

| Technology | Corner | PVT | 1 unit (ps) | Registers (units) | Budget at 250 ps | 500 ps | 1000 ps | 2000 ps | 5000 ps | 10000 ps |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| ASAP7 (7 nm) | `slvt_ff` | SLVT, FF | 8.17 | 4.82 | 25.8 | 56.4 | 117.6 | 240.0 | 607.2 | 1219.2 |
| ASAP7 (7 nm) | `lvt_ff` | LVT, FF | 9.26 | 4.76 | 22.2 | 49.2 | 103.2 | 211.2 | 535.2 | 1075.2 |
| ASAP7 (7 nm) | `slvt_tt` | SLVT, TT | 10.39 | 4.83 | 19.2 | 43.3 | 91.4 | 187.7 | 476.4 | 957.6 |
| ASAP7 (7 nm) | `rvt_ff` (nominal) | RVT, FF | 11.54 | 4.82 | 16.8 | 38.5 | 81.8 | 168.5 | 428.5 | 861.7 |
| ASAP7 (7 nm) | `lvt_tt` | LVT, TT | 11.86 | 5.08 | 16.0 | 37.1 | 79.2 | 163.6 | 416.5 | 838.1 |
| ASAP7 (7 nm) | `slvt_ss` | SLVT, SS | 14.26 | 4.74 | 12.8 | 30.3 | 65.4 | 135.5 | 345.9 | 696.5 |
| ASAP7 (7 nm) | `rvt_tt` | RVT, TT | 14.99 | 5.36 | 11.3 | 28.0 | 61.4 | 128.1 | 328.2 | 661.8 |
| ASAP7 (7 nm) | `lvt_ss` | LVT, SS | 17.09 | 5.17 | 9.5 | 24.1 | 53.3 | 111.9 | 287.4 | 580.0 |
| ASAP7 (7 nm) | `rvt_ss` | RVT, SS | 22.91 | 5.26 | 5.7 | 16.6 | 38.4 | 82.0 | 213.0 | 431.2 |
| NanGate45 (45 nm) | `fast` | FF | 13.77 | 5.42 | 12.7 | 30.9 | 67.2 | 139.8 | 357.7 | 720.8 |
| NanGate45 (45 nm) | `typical` (nominal) | TT | 23.03 | 5.23 | 5.6 | 16.5 | 38.2 | 81.6 | 211.9 | 429.0 |
| NanGate45 (45 nm) | `slow` | SS | 79.89 | 4.94 | none | 1.3 | 7.6 | 20.1 | 57.6 | 120.2 |
| Sky130 HD (130 nm) | `ff_100C_1v95` | FF, 100 °C, 1.95 V | 60.50 | 4.11 | 0.0 | 4.2 | 12.4 | 28.9 | 78.5 | 161.2 |
| Sky130 HD (130 nm) | `ff_n40C_1v95` | FF, -40 °C, 1.95 V | 61.08 | 4.09 | 0.0 | 4.1 | 12.3 | 28.7 | 77.8 | 159.6 |
| Sky130 HD (130 nm) | `ff_n40C_1v76` | FF, -40 °C, 1.76 V | 73.49 | 4.06 | none | 2.7 | 9.5 | 23.2 | 64.0 | 132.0 |
| Sky130 HD (130 nm) | `ff_100C_1v65` | FF, 100 °C, 1.65 V | 78.52 | 4.02 | none | 2.3 | 8.7 | 21.5 | 59.7 | 123.3 |
| Sky130 HD (130 nm) | `ff_n40C_1v65` | FF, -40 °C, 1.65 V | 83.21 | 4.10 | none | 1.9 | 7.9 | 19.9 | 56.0 | 116.1 |
| Sky130 HD (130 nm) | `ff_n40C_1v56` | FF, -40 °C, 1.56 V | 93.89 | 4.16 | none | 1.2 | 6.5 | 17.1 | 49.1 | 102.3 |
| Sky130 HD (130 nm) | `tt_025C_1v80` (nominal) | TT, 25 °C, 1.80 V | 94.93 | 4.08 | none | 1.2 | 6.5 | 17.0 | 48.6 | 101.3 |
| Sky130 HD (130 nm) | `tt_100C_1v80` | TT, 100 °C, 1.80 V | 96.52 | 3.96 | none | 1.2 | 6.4 | 16.8 | 47.8 | 99.6 |
| Sky130 HD (130 nm) | `ss_n40C_1v76` | SS, -40 °C, 1.76 V | 163.57 | 3.94 | none | none | 2.2 | 8.3 | 26.6 | 57.2 |
| Sky130 HD (130 nm) | `ss_100C_1v60` | SS, 100 °C, 1.60 V | 200.09 | 4.10 | none | none | 0.9 | 5.9 | 20.9 | 45.9 |
| Sky130 HD (130 nm) | `ss_n40C_1v60` | SS, -40 °C, 1.60 V | 221.42 | 4.15 | none | none | 0.4 | 4.9 | 18.4 | 41.0 |
| Sky130 HD (130 nm) | `ss_100C_1v40` | SS, 100 °C, 1.40 V | 279.14 | 4.45 | none | none | none | 2.7 | 13.5 | 31.4 |
| Sky130 HD (130 nm) | `ss_n40C_1v44` | SS, -40 °C, 1.44 V | 328.00 | 4.50 | none | none | none | 1.6 | 10.7 | 26.0 |
| Sky130 HD (130 nm) | `ss_n40C_1v40` | SS, -40 °C, 1.40 V | 377.85 | 4.58 | none | none | none | 0.7 | 8.7 | 21.9 |
| Sky130 HD (130 nm) | `ss_n40C_1v35` | SS, -40 °C, 1.35 V | 454.78 | 4.71 | none | none | none | none | 6.3 | 17.3 |
| Sky130 HD (130 nm) | `ss_n40C_1v28` | SS, -40 °C, 1.28 V | 635.84 | 4.84 | none | none | none | none | 3.0 | 10.9 |

Delay in ps of an operator at a corner = its cost x `ps_per_unit`; e.g. a 32-bit adder (11.26
units) is 169 ps at ASAP7 `rvt_tt` and 1,069 ps at Sky130 HD `tt_025C_1v80`.

## 5. Cost of one operator (normative)

`cost(op, W, via)` in units, for operator `op`, width `W` (integer, >= 1) and `via` = `""` or
`"data"`:

1. `d = operators[op]`. An operator not in the table is an error (map it first, section 8).
2. If `via == "data"` and `d` has `data_input_fo4`: return `data_input_fo4` (independent of W).
3. Let `ws` = the keys of `d.fo4` as integers, sorted.
   * If `W` is in `ws`: `c = fo4[W]`.
   * Else if `ws[0] < W < ws[-1]`: `lo` = largest key below W, `hi` = smallest key above W,
     `c = fo4[lo] + (log2 W - log2 lo) / (log2 hi - log2 lo) x (fo4[hi] - fo4[lo])`
     (linear interpolation in log2 W).
   * Else (outside the tabulated widths): `c = formula(op, W)`.
4. If `via == "data"` and `d` has `data_input_factor`: `c = c x data_input_factor`.
5. Return `c`. (`via == "data"` on any other operator changes nothing.)

`formula(op, W)`: with `Wf = max(2, W)`,
`max(0, a + b x log2 Wf + c x Wf + d x Wf x log2 Wf)` where a, b, c, d are the values of the keys
`"1"`, `"L"`, `"W"`, `"WL"` of `d.formula` (a missing key is 0; the top-level `formula` object of
the file states the same in words). The formula alone is a valid
simpler alternative to step 3 (a few percent from the tabulated values). Widths above 64 are an
extrapolation: use with care; the table of `div` ends at 32 bits.

Example: a 20-bit adder, between 16 (9.37) and 24 (10.73) bits:
(log2 20 - 4) / (log2 24 - 4) = 0.550, cost = 9.37 + 0.550 x 1.36 = **10.12 units**
(the formula: 1.4192 + 2.0285 x log2 20 = 10.19).

## 6. Cost of one stage (normative)

A stage is the logic between two register ranks. Its cost is that of its **longest path**: the
operators the signal passes **in series** from a launching register (or input) to a capturing
register (or output). Operators side by side (in parallel) do not add up; only the most expensive
branch counts.

```
stage(ops, max_fanout) = k x sum over ops of cost(op, W, via) x count  +  fanout(max_fanout)
k = chaining.factor (0.9) if the total count of operators is > 1, else 1
fanout(N) = fanout.fo4_per_x4 x log4(N / fanout.free_up_to)   if N > fanout.free_up_to (4), else 0
```

* `count`: the same operator repeated in series (e.g. two adders one after the other: `count: 2`).
* `max_fanout`: the largest number of loads of a signal on the path (an enable, a select, an operand
  broadcast to many gates). 16 loads add 2 units, 64 loads 4. The select fan-out of a mux of W bits
  is already in the mux's cost; do not add it again.
* `chaining.rule` repeats the rule in words; the other keys of `chaining` are background.

## 7. Budget and goal (normative)

```
budget (units)             = clock_ps / ps_per_unit - overhead_units   (with a clock)
                           = target_units                              (without: the target T you chose)
utilisation of a stage     = stage / budget
estimated minimum period   = (longest stage + overhead_units) x ps_per_unit        (ps)
```

Status of a stage, as reported by the reference check:

| Status | Condition |
|---|---|
| `over budget` | with a clock: utilisation > 1.0 (or budget <= 0: the clock does not even cover the registers) |
| `tight` | with a clock: 0.9 < utilisation <= 1.0 |
| `over target` | without a clock: utilisation > 1.0 against `target_units` |
| `ok` | otherwise (and always when the plan has neither a clock nor a target) |

A plan **meets** its clock or target when no stage is over it. Goal of the generator: every stage
within the budget (with the margin of `op_costs.md`: 0.85 x budget) or within its own target T,
and no stage much longer than the rest without a reason (a feedback loop, an operator kept in one
piece). A stage over budget is split (pipeline register), or the operator is restructured
(`op_costs.md`, section 5).

Example, ASAP7 `rvt_tt`, clock 1000 ps: budget = 1000 / 14.99 - 5.36 = 61.35 units. A 16-bit
multiplier followed by a 32-bit adder: 0.9 x (36.58 + 11.26) = 43.06 units, utilisation 0.70,
minimum period (43.06 + 5.36) x 14.99 = 726 ps.

## 8. Mapping RTL to operators

How RTL constructs map to operator names and widths (muxes, `if / else` chains, multi-operand
sums, constants, data inputs, operators not in the table): `op_costs.md`, section 6. The `rtl`
field of each operator lists its canonical patterns.

## 9. Plan format and check

A plan lists the stages of a design and the operators on the longest path of each. JSON:

```json
{
  "clock_ps": 600,
  "technology": "asap7",
  "corner": "rvt_tt",
  "stages": [
    {"name": "prod_q", "from": "a_q, b_q", "to": "prod_q",
     "ops": [{"op": "mul", "width": 32, "rtl": "prod_q <= a_q * b_q"}]},
    {"name": "acc", "from": "prod_q, acc", "to": "acc",
     "ops": [{"op": "add", "width": 64, "rtl": "acc + prod_q"},
             {"op": "mux2", "width": 64, "via": "data", "rtl": "en ? acc + prod_q : acc"}]}
  ]
}
```

| Field | Required | Meaning |
|---|---|---|
| `clock_ps` | no | target clock period in ps (1000 = 1 GHz), when the request gives one |
| `target_units` | no | without a clock: the stage target T you chose (`op_costs.md`, section 2.2) |
| `technology`, `corner` | no | section 4; needed with `clock_ps` (or a FO4 delay given to the checker); without them the check is in units only |
| `stages[].name` | yes | stage name (e.g. the registers it ends in) |
| `stages[].ops` | yes | operators in series along the longest path, in order: `op` (name), `width` (W), optional `count` (default 1), `via` (`""` or `"data"`), `rtl` (for the reader) |
| `stages[].from`, `to` | no | launching and capturing registers, for the reader |
| `stages[].max_fanout` | no | largest fan-out on the path (section 6), default 0 |

The check (section 7) returns per stage its cost in units (and ps with a technology), utilisation
and status, and for the plan the budget, the longest stage, whether it meets the clock or target
and the estimated minimum period. The reference implementation below does it. A plan without a
clock, as the agent writes it when the request has no timing requirement:

```json
{"target_units": 36.6, "technology": "asap7",
 "stages": [
  {"name": "pp", "ops": [{"op": "mul", "width": 16}]},
  {"name": "acc", "ops": [{"op": "add4", "width": 64}, {"op": "mux2", "width": 64, "via": "data"}]}]}
```

## 10. Reference implementation

Python 3.8 or later, standard library only. Save as `op_costs_ref.py`; usage:
`python op_costs_ref.py op_costs.json plan.json [tech] [corner]` prints the check of a plan, or
import it.

```python
"""Reference implementation of the op_costs.json rules (schema rtlq.op_costs/2)."""
import json
import math
import sys

TERMS = {"1": lambda W: 1.0, "L": lambda W: math.log2(W), "W": lambda W: float(W),
         "WL": lambda W: W * math.log2(W)}
TIGHT = 0.9


def load(path):
    with open(path, encoding="utf-8") as f:
        table = json.load(f)
    if not str(table.get("schema", "")).startswith("rtlq.op_costs/2"):
        raise ValueError(f"unsupported schema {table.get('schema')!r}")
    return table


def formula(table, op, W):
    Wf = max(2.0, float(W))
    return max(0.0, sum(float(k) * TERMS[t](Wf) for t, k in table["operators"][op]["formula"].items()))


def cost(table, op, W, via=""):
    """Cost of one operator in units (section 5)."""
    if op not in table["operators"]:
        raise KeyError(f"operator {op!r} is not in the table")
    d = table["operators"][op]
    if via == "data" and "data_input_fo4" in d:
        return float(d["data_input_fo4"])
    ws = sorted(int(w) for w in d["fo4"])
    if W in ws:
        c = float(d["fo4"][str(W)])
    elif ws[0] < W < ws[-1]:
        lo = max(w for w in ws if w < W)
        hi = min(w for w in ws if w > W)
        a, b = float(d["fo4"][str(lo)]), float(d["fo4"][str(hi)])
        c = a + (math.log2(W) - math.log2(lo)) / (math.log2(hi) - math.log2(lo)) * (b - a)
    else:
        c = formula(table, op, W)
    if via == "data":
        c *= float(d.get("data_input_factor", 1.0))
    return c


def unit(table, tech=None, corner=None, fo4_ps=None):
    """(ps_per_unit, overhead_units) of a technology / corner, or of a given FO4 delay (section 4)."""
    cs = table["unit"]["corners"]
    if tech in cs:
        corner = corner or table["unit"]["nominal_corner"][tech]
        if corner not in cs[tech]:
            raise ValueError(f"unknown corner {corner!r} of {tech} (known: {', '.join(cs[tech])})")
        c = cs[tech][corner]
        return float(c["ps_per_unit"]), float(c["overhead_units"])
    if fo4_ps:
        return float(fo4_ps), float(table["register_overhead_fo4"])
    raise ValueError(f"technology {tech!r} is not in the table: give its FO4 delay in ps")


def stage_cost(table, ops, max_fanout=0):
    """Cost of the longest path of one stage in units (section 6)."""
    total, n = 0.0, 0
    for o in ops:
        k = int(o.get("count", 1) or 1)
        total += cost(table, o["op"], int(o["width"]), o.get("via", "") or "") * k
        n += k
    if n > 1:
        total *= float(table["chaining"]["factor"])
    fo = table["fanout"]
    if max_fanout and max_fanout > fo["free_up_to"]:
        total += float(fo["fo4_per_x4"]) * math.log(max_fanout / fo["free_up_to"], 4)
    return total


def check_plan(table, plan, tech=None, corner=None, fo4_ps=None):
    """Every stage of a plan against the budget of its clock, or the target it gives (section 7)."""
    tech, corner = tech or plan.get("technology"), corner or plan.get("corner")
    clock = plan.get("clock_ps")
    if clock or fo4_ps or tech in table["unit"]["corners"]:
        ps, ovh = unit(table, tech, corner, fo4_ps)        # errors on an unknown technology / corner
    else:
        ps, ovh = None, None                               # units only
    if clock:
        budget, mode = float(clock) / ps - ovh, "clock"
    elif plan.get("target_units"):
        budget, mode = float(plan["target_units"]), "target"
    else:
        budget, mode = None, "none"
    stages = []
    for i, st in enumerate(plan["stages"]):
        c = stage_cost(table, st["ops"], int(st.get("max_fanout", 0) or 0))
        use = None if budget is None else (c / budget if budget > 0 else float("inf"))
        if use is None or use <= (TIGHT if mode == "clock" else 1.0):
            status = "ok"
        elif use <= 1.0:
            status = "tight"
        else:
            status = "over budget" if mode == "clock" else "over target"
        stages.append({"name": st.get("name", f"stage {i + 1}"), "units": c,
                       "ps": None if ps is None else c * ps, "utilisation": use, "status": status})
    longest = max((s["units"] for s in stages), default=0.0)
    return {"mode": mode, "ps_per_unit": ps, "overhead_units": ovh, "budget_units": budget,
            "stages": stages, "longest_units": longest,
            "meets": all(not s["status"].startswith("over") for s in stages),
            "estimated_min_period_ps": None if ps is None else (longest + ovh) * ps}


if __name__ == "__main__":
    table = load(sys.argv[1])
    with open(sys.argv[2], encoding="utf-8") as f:
        plan = json.load(f)
    r = check_plan(table, plan, *sys.argv[3:5])
    head = {"clock": f"budget {r['budget_units']:.1f} units/stage at {plan.get('clock_ps')} ps",
            "target": f"target {r['budget_units']:.1f} units/stage (no clock)",
            "none": "no clock, no target: stage costs only"}[r["mode"]]
    print(head + (f", 1 unit = {r['ps_per_unit']:.2f} ps" if r["ps_per_unit"] else ""))
    for s in r["stages"]:
        ps = f"{s['ps']:8.0f} ps" if s["ps"] is not None else ""
        use = f"{100 * s['utilisation']:5.0f} %" if s["utilisation"] is not None else ""
        print(f"  {s['name']:20s} {s['units']:7.1f} units {ps} {use}  {s['status']}")
    period = r["estimated_min_period_ps"]
    print(f"meets: {r['meets']}, longest stage {r['longest_units']:.1f} units"
          + (f", estimated minimum period {period:.0f} ps" if period else ""))
    sys.exit(0 if r["meets"] else 1)
```

## 11. Worked examples

Use these to check your own arithmetic (by hand or with code): an implementation of sections 4-7
reproduces them within 0.05 units, 0.5 ps and 0.005 for utilisations. They cover the tabulated
widths, interpolation, the formula below and above the table range, data inputs, units, chaining,
fan-out and the plan check.

| Call | Expected | Covers |
|---|---|---|
| `cost("add", 32)` | 11.2600 units | tabulated width |
| `cost("add", 20)` | 10.1185 units | interpolation |
| `cost("add", 3)` | 4.6343 units | formula below the range |
| `cost("add", 80)` | 14.2432 units | formula above the range |
| `cost("mul", 16)` | 36.5800 units | tabulated width |
| `cost("div", 24)` | 284.5900 units | tabulated width |
| `cost("div", 64)` | 1027.7656 units | formula above the table's 32 bits |
| `cost("dot4", 48)` | 73.8960 units | interpolation 32-64 (no 48 in the table) |
| `cost("prio_enc", 40)` | 18.9996 units | interpolation, linear operator |
| `cost("mux2", 32)` | 5.9600 units | through the select |
| `cost("mux2", 32, "data")` | 2.2000 units | `data_input_fo4` |
| `cost("shl", 32, "data")` | 8.9644 units | `data_input_factor` |
| `cost("add", 32, "data")` | 11.2600 units | `via` ignored |
| `cost("mul_lo", 2)` | 0.0000 units | formula below the range, clamped at 0 |
| `unit("asap7")` | 11.54 ps, 4.82 units | nominal corner |
| `unit("asap7", "rvt_tt")` | 14.99 ps, 5.36 units | corner |
| `unit("nangate45", "slow")` | 79.89 ps, 4.94 units | corner |
| `unit("sky130hd", "ss_n40C_1v28")` | 635.84 ps, 4.84 units | corner |
| `unit(fo4_ps=50)` | 50.00 ps, 4.70 units | technology not in the file |
| `stage_cost([{"op": "mul", "width": 16}], max_fanout=0)` | 36.5800 units | one operator: no factor |
| `stage_cost([{"op": "mul", "width": 16}, {"op": "add", "width": 32}], max_fanout=0)` | 43.0560 units | chain x 0.9 |
| `stage_cost([{"op": "add", "width": 32, "count": 2}], max_fanout=0)` | 20.2680 units | `count` |
| `stage_cost([{"op": "add", "width": 64}, {"op": "mux2", "width": 64, "via": "data"}], max_fanout=64)` | 18.0760 units | data input + fan-out 64 |
| `stage_cost([{"op": "and", "width": 8}], max_fanout=4)` | 1.2700 units | fan-out 4: free |
| budget, `clock_ps` 1000, asap7 `rvt_tt` | 61.3511 units | section 7 |

Plan checks (`check_plan`; units and ps rounded to 0.1 and 1):

| Plan | Technology, corner | Budget (units) | Stages: units / utilisation / status | Meets | Min. period (ps) |
|---|---|---:|---|---|---:|
| A | asap7, nominal | 47.2 | acc 55.2 / 1.170 / over budget | no | 692 |
| B | asap7, nominal | 47.2 | prod_q 45.7 / 0.968 / tight; acc 14.1 / 0.298 / ok | yes | 583 |
| B | nangate45, fast | 38.2 | prod_q 45.7 / 1.197 / over budget; acc 14.1 / 0.369 / ok | no | 704 |
| C | sky130hd, nominal | 6.5 | s1 36.6 / 5.668 / over budget; s2 20.5 / 3.176 / over budget | no | 3860 |
| C | asap7, rvt_tt | 61.4 | s1 36.6 / 0.596 / ok; s2 20.5 / 0.334 / ok | yes | 629 |
| D | asap7, nominal | 36.6 | pp 36.6 / 0.999 / ok; acc 19.7 / 0.537 / ok | yes | 478 |
| D | sky130hd, nominal | 36.6 | pp 36.6 / 0.999 / ok; acc 19.7 / 0.537 / ok | yes | 3860 |
| E | asap7, nominal | 20.0 | pp 36.6 / 1.829 / over target; acc 19.7 / 0.983 / ok | no | 478 |

Plans: **A** = one stage `mul` 32 -> `add` 64 -> `mux2` 64 via data, clock 600 ps; **B** = the same
split into `mul` 32 | `add` 64 -> `mux2` 64 via data, clock 600 ps; **C** = `mul` 16 | `add` 32 ->
`lt` 32 with `max_fanout` 32, clock 1000 ps; **D** = no clock, `target_units` 36.6: `mul` 16 |
`add4` 64 -> `mux2` 64 via data (the budget column is the target); **E** = the same with a target of
20 units. As JSON:

```
A: {"clock_ps": 600, "stages": [{"name": "acc", "ops": [{"op": "mul", "width": 32}, {"op": "add", "width": 64}, {"op": "mux2", "width": 64, "via": "data"}]}]}
B: {"clock_ps": 600, "stages": [{"name": "prod_q", "ops": [{"op": "mul", "width": 32}]}, {"name": "acc", "ops": [{"op": "add", "width": 64}, {"op": "mux2", "width": 64, "via": "data"}]}]}
C: {"clock_ps": 1000, "stages": [{"name": "s1", "ops": [{"op": "mul", "width": 16}]}, {"name": "s2", "ops": [{"op": "add", "width": 32}, {"op": "lt", "width": 32}], "max_fanout": 32}]}
D: {"target_units": 36.6, "stages": [{"name": "pp", "ops": [{"op": "mul", "width": 16}]}, {"name": "acc", "ops": [{"op": "add4", "width": 64}, {"op": "mux2", "width": 64, "via": "data"}]}]}
E: {"target_units": 20, "stages": [{"name": "pp", "ops": [{"op": "mul", "width": 16}]}, {"name": "acc", "ops": [{"op": "add4", "width": 64}, {"op": "mux2", "width": 64, "via": "data"}]}]}
```
