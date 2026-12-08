# `op_costs.json`: specification and guide for RTL-generation flows

`op_costs.json` (schema `rtlq.op_costs/2`, in this repository at `rtlq/prompts/op_costs.json`) is a
table of the delays of 37 RTL operators (adders, compares, multipliers, muxes, shifters, ...) for
any operand width from 4 to 64 bits, with the conversion to picoseconds for three standard-cell
libraries at 28 process / voltage / temperature corners. It is meant for any flow that generates
RTL (an LLM agent, a script, a high-level synthesis tool) and wants every register-to-register stage
to fit a target clock without one path much longer than the others.

This page is self-contained: with the JSON file and this page a flow can compute operator costs,
stage budgets and check a pipeline plan, without the rtlq tool. It defines

1. the layout of the file and every field (sections 2-4),
2. the rules to compute a cost, a stage and a budget, precisely enough to reimplement (sections 5-7),
3. how RTL constructs map to operator names (section 8),
4. a plan format and its check (section 9),
5. a reference implementation in standard-library Python (section 10) and test vectors any
   implementation must reproduce (section 11).

The JSON file is the source of truth. Numbers quoted on this page are examples taken from the file
at the time of writing (`rtlq.op_costs/2`); an implementation must read them from the file.

How the table was measured and how accurate it is: [op_costs.md](op_costs.md). All corners as
tables in ps: [op_costs_corners.md](op_costs_corners.md).

## 1. Quick start

```
1. Choose the technology and corner           -> ps_per_unit, overhead_units      (section 4)
2. Budget of one stage at the target clock    =  clock_ps / ps_per_unit - overhead_units   (units)
3. For every stage, list the operators in series on its longest register-to-register path,
   with their operand widths                                                        (section 8)
4. Stage cost  = 0.9 x sum of their costs (1 operator alone: x 1) + fan-out term     (sections 5, 6)
5. Every stage must satisfy  stage cost <= budget, and should be >= 0.6 x the longest stage;
   otherwise move a register (split a stage, merge two short ones)                  (section 7)
```

Delay in ps of anything measured in units = units x `ps_per_unit`.

Scope of the numbers: synchronous logic on standard cells, register to register, after
timing-driven synthesis (logic optimization, mapping, buffering, sizing), **without wires**: a
placed and routed design is slower (section 12).

## 2. Layout of the file

| Key | Type | Content |
|---|---|---|
| `schema` | string | `"rtlq.op_costs/2"`. A change of the major number (`/3`) may change the meaning of fields |
| `description` | string | one paragraph on the table |
| `formula` | object | the width formula shared by all operators (section 5) |
| `unit` | object | the cost unit, its length in ps per technology and corner (section 4) |
| `register_overhead_fo4` | number | clock-to-Q + setup in units, mean of the three libraries; for a technology that is not in the file |
| `register_overhead_by_technology` | object | the same per library, in FO4 of that library (informative; use `unit.corners`) |
| `widths` | `[min, max]` | the width range of the table: `[4, 64]` |
| `operators` | object | one entry per operator, keyed by its name (section 3) |
| `fanout` | object | extra delay of a signal with many loads (section 6) |
| `chaining` | object | how operators in series add up (section 6) |
| `accuracy` | object | summary of the checks of the table (section 12) |
| `measured_on` | object | library and corners of each technology |

Readers must ignore keys they do not know; new keys may be added without a schema change.

## 3. Operator entries

`operators.<name>`, e.g. `operators.add`:

```json
{
  "category": "arith",
  "description": "adder (W-bit result)",
  "rtl": ["a + b"],
  "result_width": "W",
  "formula": {"1": 1.4192, "L": 2.0285},
  "fo4": {"4": 5.24, "6": 7.06, "8": 7.55, "12": 9.07, "16": 9.37, "24": 10.73, "32": 11.26, "48": 12.8, "64": 13.44},
  "fo4_range": {"8": [6.1, 9.2], "16": [7.3, 11.2], "32": [9.3, 13.0], "64": [11.0, 15.9]},
  "per_technology": {"32": {"nangate45": 11.86, "sky130hd": 12.96, "asap7": 9.29}},
  "accuracy": {"formula_max_err_pct_at_fit_widths": 5.6, "formula_mape_pct_at_test_widths": 2.4,
               "test_widths": [5, 7, 10, 13, 20, 27, 40, 53, 61]}
}
```

| Field | Required | Meaning |
|---|---|---|
| `fo4` | yes | **cost in units at the measured widths**; key = width in bits as a string. The name is historical: the values are *units* (section 4), not FO4 of a particular library |
| `formula` | yes | coefficients of the width formula (section 5) |
| `rtl` | yes | RTL patterns the cost applies to; the first is the canonical one |
| `description`, `category` | yes | what the operator is; category: logic, reduction, compare, arith, mult, div, mux, fanout, shift, decode, encode |
| `result_width` | yes | width of the result as an expression of W (and S = select / amount bits) |
| `data_input_fo4` | mux2, mux4, mux16 | cost when only a **data** input is on the path (the default cost is through the select) |
| `data_input_factor` | shl, shr, sra, rot | factor on the cost when only the **data** input is on the path (the default cost is through the shift amount) |
| `note` | no | advice for the RTL writer |
| `fo4_range` | no | lowest and highest of the `per_technology` values at 8, 16, 32 and 64 bits: how much the cost varies between libraries |
| `per_technology` | no | the cost measured on each library, in FO4 of that library (informative; not used by the rules) |
| `accuracy` | no | error of the formula: largest at the measured widths, mean at the held-out `test_widths` |

### Operator catalogue

W is the width the cost is indexed by (third column); S = log2 W (the select, shift-amount or
count bits). Measured widths: the range of the keys of `fo4` (`dot2` and `dot4` have no 48-bit
point); outside it the formula is used. Notes come from `description` and `note` of the file.

| Operator | RTL | W is | Result bits | Measured W | Data input | Note |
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
| `corners.<tech>.<corner>.residual_mape_pct` | mean error of `cost x ps_per_unit` against the operators measured at that corner |
| `nominal_corner.<tech>` | the corner to use when none is given (it is also in `corners`) |
| `ps`, `technology_scale`, `cells`, `definition` | FO4 at the nominal corner, its factor, the inverter cell, how FO4 was measured (informative) |
| `from_rtlq_inv` | rtlq-internal (unit from an rtlq technology file); other flows ignore it |

**Choosing the unit (normative):**

1. Technology in `unit.corners` and a corner given: use that corner's `ps_per_unit` and
   `overhead_units`. An unknown corner name is an error (do not fall back silently).
2. Technology in `unit.corners`, no corner: use the corner `unit.nominal_corner[tech]`.
3. Technology not in the file, its FO4 delay known in ps (an inverter driving 4 copies of itself,
   mean of rise and fall, from the library or a quick STA): `ps_per_unit = FO4`,
   `overhead_units = register_overhead_fo4`. Expect a larger error: the three measured libraries
   need factors from 0.80 to 1.18 on their FO4.
4. Otherwise: error. Costs in units can still be compared with each other (balance), but not with
   a clock.

Technologies and corners in the file: NanGate45 (45 nm) `fast`, `typical`, `slow`; Sky130 HD
(130 nm) 16 corners named `<process>_<temperature>C_<voltage>`, e.g. `ss_n40C_1v28` = slow-slow,
-40 °C, 1.28 V; ASAP7 (7 nm predictive) `<vt>_<process>` with vt in rvt / lvt / slvt and process in
ff / tt / ss.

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
   * Else (outside the measured widths): `c = formula(op, W)`.
4. If `via == "data"` and `d` has `data_input_factor`: `c = c x data_input_factor`.
5. Return `c`. (`via == "data"` on any other operator changes nothing.)

`formula(op, W)`: with `Wf = max(2, W)`,
`max(0, a + b x log2 Wf + c x Wf + d x Wf x log2 Wf)` where a, b, c, d are the values of the keys
`"1"`, `"L"`, `"W"`, `"WL"` of `d.formula` (a missing key is 0). The formula alone is a valid
simpler alternative to step 3: within 4.1 % of the measurements on average at widths it was not
fitted on (the interpolation: 3.7 %). Widths above 64 are an extrapolation: use with care, and
note that the measured range of `div` ends at 32 bits.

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
* `chaining.measured` lists the measured ratio (path / sum of the operators) of 11 chains at 16
  and 32 bits; `chaining.prediction_mape_pct` is the error of the rule on the 14 of them not used to
  derive the data-input costs (7.5 %, at most 15 %).

## 7. Budget and goal (normative)

```
budget (units)             = clock_ps / ps_per_unit - overhead_units
utilisation of a stage     = stage / budget
estimated minimum period   = (longest stage + overhead_units) x ps_per_unit        (ps)
```

Status of a stage, as reported by the reference check:

| Status | Condition |
|---|---|
| `over budget` | utilisation > 1.0 (or budget <= 0: the clock does not even cover the registers) |
| `tight` | 0.9 < utilisation <= 1.0 |
| `under-used` | utilisation <= 0.9 and stage < 0.6 x the longest stage |
| `ok` | otherwise |

A plan **meets** the clock when no stage is over budget. Goal of the generator: every stage within
the budget and none under 0.6 x the longest one (otherwise registers are wasted, or the longest
stage could have been shortened). A stage over budget is split (pipeline register), or the operator
is restructured (a tree instead of a chain, a multi-operand sum written as one expression, an
iterative divider).

Example, ASAP7 `rvt_tt`, clock 1000 ps: budget = 1000 / 14.99 - 5.36 = 61.35 units. A 16-bit
multiplier followed by a 32-bit adder: 0.9 x (36.58 + 11.26) = 43.06 units, utilisation 0.70,
minimum period (43.06 + 5.36) x 14.99 = 726 ps.

## 8. Mapping RTL to operators

* **W** is the operand width in bits as in the catalogue: for most operators the widest operand;
  for `mul` the operand width (16 x 16 -> W = 16, product 32 bits); for a mux the data word width;
  for `decode` the number of outputs; for `prio_enc`, `popcount` and the reductions the number of
  input bits; for `bcast` the number of loads.
* **No logic, cost 0:** wires, bit selects and part selects with constant indices, concatenation,
  zero / sign extension, shifts and rotates by a constant, register-to-register copies.
* **Constant operands** are cheaper: use `eq_const`, `lt_const`, `mul_const` (a constant with 3
  non-zero bits; more bits cost more), `inc` (`a + 1`).
* **Muxes:** `c ? a : b` and `if / else` assigning one signal: `mux2`; a `case` on 2 bits: `mux4`;
  an indexed array read `arr[idx]` with 16 entries or a `case` on 4 bits: `mux16`. A chain of
  `if / else if` is a chain of `mux2` in series (`count`). When the path enters a mux through a data
  input (the result of an adder selected by an enable), use `via: "data"`; through the select (a
  compare driving the select), the default cost.
* **Shifters:** variable shift by an amount: `shl` / `shr` / `sra` / `rot`; with the data (not the
  amount) on the path, `via: "data"`.
* **Multi-operand sums:** `a + b + c` in one expression is `add3` (one carry-save level and one
  adder), not two `add` in series; likewise `add4`, `dot2` (`a*b + c*d`), `dot4`. Written as
  separate statements through registers they are separate operators.
* **for loops:** a loop that scans bits for the first set one is `prio_enc` (a chain, linear in
  W); a loop summing bits is `popcount`.
* **An operator not in the table:** compose it from listed operators in series (e.g. `min` of three
  values: two `min` in series), or take the closest listed operator and mark the estimate as
  approximate. Do not extrapolate a mux of N inputs beyond `mux16`, or widths far above 64.
* **Fan-out:** an enable or select driving many flip-flops or gates on the path: `max_fanout`.
  `bcast` is the same effect as an operator (the gate and its fan-out); use one or the other.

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
             {"op": "mux2", "width": 64, "via": "data", "rtl": "en ? acc + prod_q : acc"}],
     "max_fanout": 64}
  ]
}
```

| Field | Required | Meaning |
|---|---|---|
| `clock_ps` | yes | target clock period in ps (1000 = 1 GHz) |
| `technology`, `corner` | no | section 4; without a technology a FO4 delay must be given to the checker |
| `stages[].name` | yes | stage name (e.g. the registers it ends in) |
| `stages[].ops` | yes | operators in series along the longest path, in order: `op` (name), `width` (W), optional `count` (default 1), `via` (`""` or `"data"`), `rtl` (for the reader) |
| `stages[].from`, `to` | no | launching and capturing registers, for the reader |
| `stages[].max_fanout` | no | largest fan-out on the path (section 6), default 0 |

The check (section 7) returns per stage its cost in units and ps, utilisation and status, and for
the plan the budget, whether it meets the clock and the estimated minimum period. In this repository
the JSON schema of the plan is `rtlq/prompts/timing_plan_schema.json` and the check is
`rtlq opcost --check plan.json`; the reference implementation below does the same (rtlq rounds the
cost of each operator to 0.1 unit before adding, so its stage costs can differ from the reference by
a few tenths of a unit).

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
TIGHT, BALANCE_MIN = 0.9, 0.6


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
    """Every stage of a plan against the budget of its clock (section 7)."""
    ps, ovh = unit(table, tech or plan.get("technology"), corner or plan.get("corner"), fo4_ps)
    budget = float(plan["clock_ps"]) / ps - ovh
    stages = []
    for i, st in enumerate(plan["stages"]):
        c = stage_cost(table, st["ops"], int(st.get("max_fanout", 0) or 0))
        use = c / budget if budget > 0 else float("inf")
        status = "over budget" if use > 1.0 else ("tight" if use > TIGHT else "ok")
        stages.append({"name": st.get("name", f"stage {i + 1}"), "units": c, "ps": c * ps,
                       "utilisation": use, "status": status})
    longest = max((s["units"] for s in stages), default=0.0)
    for s in stages:
        if s["status"] == "ok" and s["units"] < BALANCE_MIN * longest:
            s["status"] = "under-used"
    return {"ps_per_unit": ps, "overhead_units": ovh, "budget_units": budget, "stages": stages,
            "meets": all(s["status"] != "over budget" for s in stages),
            "estimated_min_period_ps": (longest + ovh) * ps}


if __name__ == "__main__":
    table = load(sys.argv[1])
    with open(sys.argv[2], encoding="utf-8") as f:
        plan = json.load(f)
    r = check_plan(table, plan, *sys.argv[3:5])
    print(f"budget {r['budget_units']:.1f} units/stage, 1 unit = {r['ps_per_unit']:.2f} ps")
    for s in r["stages"]:
        print(f"  {s['name']:20s} {s['units']:7.1f} units {s['ps']:8.0f} ps {100 * s['utilisation']:5.0f} %  {s['status']}")
    print(f"meets: {r['meets']}, estimated minimum period {r['estimated_min_period_ps']:.0f} ps")
    sys.exit(0 if r["meets"] else 1)
```

## 11. Test vectors

An implementation is correct when it reproduces these values (from the file of schema
`rtlq.op_costs/2` at the time of writing) within 0.05 units, 0.5 ps and 0.005 for ratios. They cover
the measured widths, interpolation, the formula below and above the measured range, data inputs,
the units, chaining, fan-out and the plan check.

| Call | Expected | Covers |
|---|---|---|
| `cost("add", 32)` | 11.2600 units | measured width |
| `cost("add", 20)` | 10.1185 units | interpolation |
| `cost("add", 3)` | 4.6343 units | formula below the range |
| `cost("add", 80)` | 14.2432 units | formula above the range |
| `cost("mul", 16)` | 36.5800 units | measured width |
| `cost("div", 24)` | 284.5900 units | measured width |
| `cost("div", 64)` | 1027.7656 units | formula above the measured 32 bits |
| `cost("dot4", 48)` | 73.8960 units | interpolation 32-64 (no 48 measured) |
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
| B | asap7, nominal | 47.2 | prod_q 45.7 / 0.968 / tight; acc 14.1 / 0.298 / under-used | yes | 583 |
| B | nangate45, fast | 38.2 | prod_q 45.7 / 1.197 / over budget; acc 14.1 / 0.369 / under-used | no | 704 |
| C | sky130hd, nominal | 6.5 | s1 36.6 / 5.668 / over budget; s2 20.5 / 3.176 / over budget | no | 3860 |
| C | asap7, rvt_tt | 61.4 | s1 36.6 / 0.596 / ok; s2 20.5 / 0.334 / under-used | yes | 629 |

Plans: **A** = one stage `mul` 32 -> `add` 64 -> `mux2` 64 via data, clock 600 ps; **B** = the same
split into `mul` 32 | `add` 64 -> `mux2` 64 via data, clock 600 ps; **C** = `mul` 16 | `add` 32 ->
`lt` 32 with `max_fanout` 32, clock 1000 ps. As JSON:

```
A: {"clock_ps": 600, "stages": [{"name": "acc", "ops": [{"op": "mul", "width": 32}, {"op": "add", "width": 64}, {"op": "mux2", "width": 64, "via": "data"}]}]}
B: {"clock_ps": 600, "stages": [{"name": "prod_q", "ops": [{"op": "mul", "width": 32}]}, {"name": "acc", "ops": [{"op": "add", "width": 64}, {"op": "mux2", "width": 64, "via": "data"}]}]}
C: {"clock_ps": 1000, "stages": [{"name": "s1", "ops": [{"op": "mul", "width": 16}]}, {"name": "s2", "ops": [{"op": "add", "width": 32}, {"op": "lt", "width": 32}], "max_fanout": 32}]}
```

## 12. Accuracy and limits

What the numbers are worth (details in [op_costs.md](op_costs.md); the figures are in `accuracy`):

| Check | Result |
|---|---|
| Every synthesized sample simulated against the operator | 2,701 samples, 0 failures (`samples_verified`, `samples_failed`) |
| Width formula at 9 widths not used for fitting | 4.1 % mean error (`width_formula.held_out_widths`) |
| One cost for all libraries, after each library's scale | 7.5 % mean distance (`ratio_consistency_mape_pct`) |
| One unit per corner, 28 corners | 8.0 % mean residual (`corners.residual_mape_pct`) |
| Stage rule on 14 measured chains | 7.5 % mean error (`chaining.prediction_mape_pct`) |
| Plans of 12 benchmark designs against their synthesized minimum period | 8.6 % mean error on the nominal corners, 10.2 % on six extreme corners |

Limits:

* **No wires, no placement.** The costs are those of the synthesized netlist with ideal buffering.
  After place and route a design is slower, by more at advanced nodes; keep a margin (e.g. plan for
  80-85 % of the clock).
* **Register to register.** Inside a larger datapath, synthesis shares and restructures logic:
  arithmetic keeps about its cost, mux and shift selects get cheaper (`accuracy.contexts.ctx`: 0.78
  on average). The table is on the safe side there.
* **Measured operators only.** Designs whose critical path is mostly irregular control logic are
  outside what the table describes.
* **Widths 4 to 64.** Outside, the formula extrapolates.
