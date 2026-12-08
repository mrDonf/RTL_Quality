# Operator delay costs for RTL generation

When an LLM writes RTL, it decides how much logic goes between two registers without knowing what
that logic costs in time. A design then often has one register-to-register stage much longer than
the others (a multiplier followed by an adder and a compare in the same cycle, a priority encoder
written as a loop), and that one stage sets the clock of the whole design.

This page gives the LLM, or anyone planning a pipeline, the cost of every common RTL operator at any
width from 4 to 64 bits in a technology-independent unit, a budget per stage for a given clock,
technology and corner, and a way to check a pipeline plan before any RTL is written:

| File | Content |
|---|---|
| [`rtlq/prompts/op_costs.json`](../rtlq/prompts/op_costs.json) | The cost table (schema `rtlq.op_costs/2`): 37 operators, measured at 9 widths from 4 to 64 bits, a formula for any width, 3 libraries, 28 corners; every field explained in [op_costs_json.md](op_costs_json.md) |
| `rtlq opcost --format card` | The **timing card**: the compact JSON an RTL-generation agent reads (budget, costs, rules, plan format), 3.4 KB |
| [`rtlq/prompts/timing_plan_schema.json`](../rtlq/prompts/timing_plan_schema.json) | The *timing plan* the agent returns before writing RTL: the operators on the longest path of every stage |
| `rtlq opcost` | Prints the card, a Markdown prompt block or the table, or checks a timing plan |
| [`examples/timing_plan/`](../examples/timing_plan) | Two plans of a 32-bit MAC, one over budget and one that meets the clock |
| `validation/opcost/` (local, not in the repository) | The measurement, the analysis and the checks of this page |

## 1. The unit: FO4

Every delay is expressed in **FO4**: the delay of the smallest inverter of a library driving four
copies of itself, the mean of its rise and fall delays in a chain of such inverters (each with the
slew it produces itself). FO4 is the usual technology-independent unit of logic depth:
high-performance processors use roughly 15-30 FO4 per stage; at 1 GHz on ASAP7 (RVT, TT) a cycle is
about 51 FO4.

| Library, nominal corner | FO4 cell | FO4 | Register overhead (clock-to-Q + setup) |
|---|---|---:|---:|
| NanGate45, typical | `INV_X1` | 22.0 ps | 5.5 FO4 |
| Sky130 HD, tt 25 °C 1.8 V | `sky130_fd_sc_hd__inv_1` | 80.3 ps | 4.8 FO4 |
| ASAP7 RVT, FF | `INVx1_ASAP7_75t_R` | 14.4 ps | 3.9 FO4 |

The logic one register-to-register stage may hold is

```text
budget (units) = clock period / (ps per unit) - register overhead (units)
```

where *ps per unit* is the FO4 of the library and corner times one factor per library and corner
(section 4). `rtlq opcost --clock PS --tech T [--corner C]` computes it.

## 2. How the costs were measured

Every operator was put between registers and synthesised on its own, on the three libraries:

```systemverilog
always_ff @(posedge clk) begin
  a <= a_i; b <= b_i; c <= c_i; d <= d_i; s <= s_i;   // operands from registers
  y <= OP(a, b, c, d, s);                              // result into a register
end
```

* **Widths.** 18 widths per operator: 4, 6, 8, 12, 16, 24, 32, 48 and 64 bits to build the table
  and fit the formula, and 5, 7, 10, 13, 20, 27, 40, 53 and 61 bits, never used in the fit, to test
  it. Multipliers, multi-product sums and the divider at fewer widths (the divider up to 32 bits).
* **Synthesis:** Yosys with Kogge-Stone carry logic and Booth multipliers, then ABC mapping onto the
  library for minimum delay (`strash; balance; dch -f; map -D; topo; buffer -p; upsize; dnsize`). On
  ASAP7 the cells that OpenROAD-flow-scripts does not use were removed.
* **Timing:** a static timing analysis with the Liberty NLDM tables, rise and fall propagated
  separately through every cell according to its unateness, delay and slew from the actual load, as
  OpenSTA does (section 5: within 1 % of OpenSTA). Every net is driven directly or through the
  fastest buffer tree, as timing repair does. No wires. Only register-to-register paths are timed.
* **Cost** of an operator = minimum period of its design - minimum period of the same design with
  `y <= a` (no logic), divided by the FO4 of the library. Clock-to-Q, setup and the register load
  cancel out.
* **Shared value:** the geometric mean over the three libraries at their nominal corner.
* **Functional check.** Every synthesised sample is simulated, gate by gate with the Liberty
  functions of its cells, on 256 vectors (random, equal operands, all-ones carries, small values,
  one-hot, around the constant) over three clock cycles, and compared with a reference model of the
  operator. A sample that is not the operator (a mistake in the template, a wrong optimisation) is
  rejected instead of entering the table.

In total 2,869 synthesis runs: 37 operators at up to 18 widths, 11 two-operator chains, 14
operators on 28 corners, and 13 operators in two other contexts (section 5). **All 2,701
register-to-register samples were functionally checked: 0 failures**; the other contexts have
different ports and are not simulated.

## 3. The table, and a formula for any width

Cost in units (FO4 at the shared scale) of the path through the operator, by operand width W. The
value is the path through the slowest input: the select of a mux, the amount of a shift. *Data
input* is the cost when only a data operand of a mux or shifter is on the path.

| Operator | RTL | 4 b | 8 b | 16 b | 32 b | 64 b | any width W | data input |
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

`div` at 64 bits comes from the formula (measured up to 32 bits).

**Any width.** For widths between the columns (5-7, 9-15, 17-31, 33-63 bits, as generated RTL often
has) the cost is given by one formula of up to four terms,

```text
units(W) = a + b * log2(W) + c * W + d * W * log2(W)        (a missing term is 0)
```

with the coefficients of the column *any width W* (`formula` in the JSON file). For every operator
the terms were chosen by leave-one-out cross-validation on the 9 fit widths, preferring fewer terms:
most operators are `a + b log2W` (a tree of depth log W), the priority encoder written as a loop is
linear in W, the divider W log W. Tools (`rtlq opcost`, `opcost.cost`) interpolate the measured
widths in log2 W and use the formula outside them; the card gives both.

**Accuracy at the widths not used in the fit** (298 measurements, shared value):

| | mean error | 90 % of the values within | worst |
|---|---:|---:|---:|
| Formula | 4.1 % | 9.5 % | 34 % (`red_and`, 7 bits) |
| Interpolation of the measured widths | 3.7 % | 8.9 % | 29 % |
| Formula against one library (after its factor) | 8.6-10.7 % | 19-22 % | |

The largest errors are at 5-10 bits on operators of a few FO4, where one gate more or less is
20-30 % (`red_and` 7 bits +34 %, `mul_const` 5 bits -31 %, `lt_const` 5 bits -29 %): about 1 FO4 in
absolute value. Per operator (`accuracy.formula_mape_pct_at_test_widths` in the JSON file): adders,
multipliers, muxes and the divider are within 1-4 %, shifters 4-7 %, compares with a constant and
`prio_enc` 6-10 %, `mul_const` 12 % (the constant 37 is reduced differently at each width).

**What the table says, in ratios** (at 32 bits, relative to a 32-bit adder = 1):

| | and | mux2 | compare | add | shift | add3 | popcount | mul | 4-product sum | div |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| ratio | 0.1 | 0.5 | 0.7 | 1.0 | 1.1 | 1.4 | 2.1 | 4.1 | 5.9 | 38 |

* Most operators grow with **log W**: doubling the width of an adder adds about 2 FO4, of a
  multiplier about 9 FO4.
* Two exceptions grow much faster: a **priority encoder or leading-zero count written as a `for`
  loop** stays a chain and is **linear in W** (28 FO4 at 64 bits, as much as two adders), and a
  combinational **divider** grows as W log W (58 FO4 at 8 bits, 427 FO4 at 32 bits).
* **Several operands in one expression** cost far less than the operators in series: `a + b + c`
  is 1.4 adders (one carry-save level + one adder), `a*b + c*d + e*f + g*h` is 1.5 multipliers,
  because synthesis builds one carry-save tree.
* A **compare with a constant** and an **equality** each cost 50-70 % of a magnitude compare
  of two variables.

## 4. Libraries and corners

In FO4 units the ratios between operators hold across libraries; one factor per library remains
(`technology_scale`: NanGate45 1.05, Sky130 HD 1.18, ASAP7 0.80). After that factor, the cost of an
operator on one library differs from the shared value by 7.5 % on average, 16 % for 90 % of the
values. The ratio of a 32-bit multiplier to a 32-bit adder, for example, is 3.9, 3.9 and 4.4 on the
three libraries; of a 2:1 mux to the adder, 0.54, 0.59 and 0.47.

The same holds across process, voltage and temperature corners. 14 operators (wire, and, xor, eq,
lt, lt_const, add, add3, mux2, mux16, shl, prio_enc, popcount, mul) were measured at 8 and 32 bits
(mul at 8 and 16) on **28 corners**: NanGate45 fast (0 °C, 1.25 V), typical and slow (125 °C,
0.95 V); the 16 Sky130 HD corners from -40 to 100 °C and 1.28 to 1.95 V; ASAP7 RVT, LVT and SLVT
at FF, TT and SS. For every corner: its FO4, one factor (*ps per unit* = FO4 x factor) and its
register overhead (the nominal corner of a library, `typical`, `tt_025C_1v80` and `rvt_ff`, uses the
`technology_scale` of all operators and widths). *Residual* is the mean error of the shared costs on
that corner after its factor. The same parameters with the operator delays in ps and the highest clock
of one-operator stages at every corner: [op_costs_corners.md](op_costs_corners.md)
(`rtlq opcost --format corners`).

| Library | Corner | FO4 (ps) | ps per unit | Register overhead (units) | Residual |
|---|---|---:|---:|---:|---:|
| NanGate45 | `fast` | 13.5 | 13.8 | 5.42 | 6.1 % |
| NanGate45 | `typical` | 22.0 | 23.0 | 5.23 | 7.5 % |
| NanGate45 | `slow` | 68.3 | 79.9 | 4.94 | 10.1 % |
| Sky130 HD | `ff_100C_1v65` | 67.5 | 78.5 | 4.02 | 4.7 % |
| Sky130 HD | `ff_100C_1v95` | 56.3 | 60.5 | 4.11 | 4.9 % |
| Sky130 HD | `ff_n40C_1v56` | 77.2 | 93.9 | 4.16 | 5.2 % |
| Sky130 HD | `ff_n40C_1v65` | 69.7 | 83.2 | 4.10 | 7.1 % |
| Sky130 HD | `ff_n40C_1v76` | 62.5 | 73.5 | 4.06 | 6.5 % |
| Sky130 HD | `ff_n40C_1v95` | 54.4 | 61.1 | 4.09 | 5.5 % |
| Sky130 HD | `ss_100C_1v40` | 187.7 | 279.1 | 4.45 | 9.2 % |
| Sky130 HD | `ss_100C_1v60` | 137.5 | 200.1 | 4.10 | 9.2 % |
| Sky130 HD | `ss_n40C_1v28` | 355.9 | 635.8 | 4.84 | 14.7 % |
| Sky130 HD | `ss_n40C_1v35` | 262.6 | 454.8 | 4.71 | 11.1 % |
| Sky130 HD | `ss_n40C_1v40` | 225.7 | 377.9 | 4.58 | 10.2 % |
| Sky130 HD | `ss_n40C_1v44` | 213.6 | 328.0 | 4.50 | 12.1 % |
| Sky130 HD | `ss_n40C_1v60` | 142.7 | 221.4 | 4.15 | 8.3 % |
| Sky130 HD | `ss_n40C_1v76` | 111.0 | 163.6 | 3.94 | 8.7 % |
| Sky130 HD | `tt_025C_1v80` | 80.3 | 94.9 | 4.08 | 6.7 % |
| Sky130 HD | `tt_100C_1v80` | 81.7 | 96.5 | 3.96 | 8.9 % |
| ASAP7 | `rvt_ff` | 14.4 | 11.5 | 4.82 | 7.2 % |
| ASAP7 | `rvt_tt` | 19.6 | 15.0 | 5.36 | 8.0 % |
| ASAP7 | `rvt_ss` | 29.3 | 22.9 | 5.26 | 8.3 % |
| ASAP7 | `lvt_ff` | 12.1 | 9.3 | 4.76 | 6.7 % |
| ASAP7 | `lvt_tt` | 15.7 | 11.9 | 5.08 | 7.4 % |
| ASAP7 | `lvt_ss` | 22.3 | 17.1 | 5.17 | 8.0 % |
| ASAP7 | `slvt_ff` | 10.6 | 8.2 | 4.82 | 7.5 % |
| ASAP7 | `slvt_tt` | 13.4 | 10.4 | 4.83 | 7.2 % |
| ASAP7 | `slvt_ss` | 18.2 | 14.3 | 4.74 | 7.1 % |

* The factor of a corner stays close to its library's (NanGate45 1.02-1.17, ASAP7 0.75-0.80,
  Sky130 HD 1.08-1.22 at the typical and fast corners): FO4 follows the corner, the ratios between
  operators move little. The mean residual over the 28 corners is **8.0 %**.
* The exception is the slow corners of Sky130 HD (ss, 1.28-1.76 V): complex gates slow down more
  than the inverter, the factor rises to 1.45-1.79 and the residual to 8-15 %; at -40 °C and 1.28 V
  some operators cost up to 3 times their nominal value in FO4, others (an AND) about the same.
* `rtlq opcost --tech sky130hd --corner ss_n40C_1v40` uses the corner's *ps per unit* and overhead.
  The ASAP7 corners use merged libraries (INVBUF, AO, OA, SIMPLE, SEQ of one threshold voltage and
  one process corner).

## 5. Are the samples right? Three contexts and two other tools

A cost measured on one operator between registers is only useful if it predicts the operator inside
a real design, and the timing engine must be right. Every sample was checked four ways:

1. **Functional check** (section 2): 2,701 samples, 0 failures.
2. **Three contexts**, for 13 operators at 8 and 32 bits (8 and 16 bits for mul) on the three
   libraries:
   * *reg*: between registers, as in the table;
   * *comb*: the operator alone, input ports to output ports (ideal drive, a load of four inverters);
   * *ctx*: inside a datapath: each operand comes from a 4:1 mux of registers, the result feeds four
     registers through XOR, AND, OR with other registers.

   | Context | cost / table cost, geometric mean | range |
   |---|---:|---:|
   | comb | 1.00 | 0.34-1.93 |
   | ctx (datapath) | 0.78 | 0.27-1.66 |

   Arithmetic operators keep their cost in a datapath: add 1.10, add3 1.06, mul 0.90, popcount 0.93,
   compare 1.16-1.20 (1-2 FO4 more on 6-8). Muxes and shifters cost less in a datapath (mux2 0.39,
   mux16 0.33, shl 0.57): the buffer tree of their select, which the table charges, overlaps with the
   logic that produces the operands. The table is on the safe side for them.
3. **OpenSTA and OpenROAD** (165 samples: 11 operators at 8, 13 and 32 bits on the nominal corners,
   at 8 and 32 bits on Sky130 HD ss -40 °C 1.40 V, ASAP7 SLVT SS and NanGate45 slow; both sides
   without wires, with the same clock slew):

   | Check | Compared with | Period | Operator cost |
   |---|---|---:|---:|
   | A. timing engine: the mapped netlist as it is | OpenSTA 3.1 | 0.7 % mean, 4.6 % max | 1.0 % mean, 4.8 % max |
   | B. buffering and sizing: the measurement setting (fastest buffer trees) | OpenROAD `repair_design` + `repair_timing` on the same netlist, timed by OpenSTA | +5.3 % mean | +9.2 % mean |

   The timing engine agrees with OpenSTA. Against OpenROAD's timing repair, which also upsizes and
   clones cells, the table is pessimistic: by 0-20 % for arithmetic (add +6 %, mul +11 % in the
   median), and by 20-50 % for wide muxes and shifters, whose select OpenROAD splits by cloning its
   driver. A flow with timing repair will do better than the table, not worse.
   (An earlier version of the measurement took the worst of rise and fall at every cell; it was
   10-35 % pessimistic against OpenSTA and has been replaced.)
4. **Whole designs** (section 8): timing plans of 12 benchmark designs against their synthesised
   minimum period, on 9 corners.

## 6. Adding operators up along a path

The delay of a stage is the cost of its longest register-to-register path:

```text
stage = 0.9 x (sum of the operators in series on the path) + fan-out
```

* **Chaining factor 0.9.** Synthesis overlaps chained operators a little (the low bits of an adder
  are ready before its carry). Measured on 11 two-operator chains at 16 and 32 bits (measured /
  sum: 0.62-1.06). On the 7 chains not used to derive the data-input costs below (add -> compare,
  mul -> add, mux -> add, shift -> add, add -> add, mul -> mul, add -> and; 14 measurements) the rule
  predicts the chain within **7.5 % on average, 15 % at most**.
* **Data input of a mux or shifter.** When only a data operand passes through a mux (the select
  is ready early), the mux costs 2.2 FO4 (2:1), 2.6 FO4 (4:1) or 6.8 FO4 (16:1), not its table value;
  data through a shifter costs 0.73 x the table value. Derived, under the same 0.9 rule, from the
  chains add -> 2:1 / 4:1 / 16:1 mux data input and add -> shift. Mark them with `"via": "data"` in
  a timing plan.
* **Fan-out.** A signal driving more than 4 loads adds 2 FO4 per factor 4 (16 loads: +2 FO4,
  64 loads: +4 FO4): an enable or a select fanned out to a wide register, a broadcast operand.
* Operators **side by side** (in parallel) do not add up.

## 7. Use in an RTL-generation flow

The table works as a constraint in three steps: the agent reads a timing card, returns a timing
plan, and the plan, then the RTL, are checked.

### 7.1 The timing card (input of the agent)

```bash
rtlq opcost --format card --clock 1000 --tech asap7 --corner rvt_tt --compact > card.json
rtlq opcost --format card --clock 1000 --tech asap7 --ops add,mul,mux2,lt,shl   # only these operators
```

The card is one JSON object (schema `rtlq.timing_card/1`), built to be read by a model with as few
tokens and as little arithmetic as possible: 3.4 KB for all 37 operators.

```json
{"schema": "rtlq.timing_card/1",
 "target": {"clock_ps": 1000, "technology": "asap7", "corner": "rvt_tt", "unit_ps": 14.99,
            "register_overhead": 5.4, "stage_budget": 61.4, "balance_min": 0.6},
 "cost": {"units": "a + b*log2(W) + c*W + d*W*log2(W)", "W": "operand width in bits (4..64)",
          "columns": ["a", "b", "c", "d", "W4", "W8", "W16", "W32", "W64", "rtl"]},
 "ops": {"add":      [1.42, 2.03, 0, 0, 5.24, 7.55, 9.37, 11.3, 13.4, "a + b"],
         "mul":      [-0.592, 9.37, 0, 0, 18.0, 27.5, 36.6, 45.7, 56.1, "a * b (2W-bit result)"],
         "prio_enc": [0.874, 0, 0.438, 0, 2.77, 4.73, 7.58, 14.8, 28.5, "for loop: first set bit / ..."],
         "...": []},
 "via_data": {"mux2": 2.2, "mux4": 2.6, "mux16": 6.8, "shift_rotate_factor": 0.73},
 "rules": {"stage": "0.9 * sum(costs of the operators in series on the longest register-to-register path) + fanout; ...",
           "fanout": "a signal driving N > 4 loads adds 2.0 * log4(N/4)",
           "via_data": "...", "goal": "every stage <= stage_budget, and >= balance_min * the longest stage"},
 "plan": {"schema": "timing_plan_schema.json", "example": {"clock_ps": 1000, "stages": ["..."]}}}
```

Why this shape:

* **The budget is already in units.** The agent compares sums of costs with `stage_budget`; it never
  converts ps, FO4, corners or register overhead (the card has done it for the clock, technology and
  corner).
* **One row per operator, columns declared once.** The keys are not repeated 37 times; a row holds
  the four formula coefficients (any width) and the values at 4, 8, 16, 32 and 64 bits (common widths
  need no arithmetic), then the RTL pattern the cost applies to.
* **The rules are the only arithmetic:** a sum along the longest path, x 0.9, the data-input values,
  the fan-out term, and the goal: every stage within the budget and no stage far shorter than the
  longest one (`balance_min`), so that no single path is much longer than the others.
* **The output contract is in the card** (`plan`): the agent returns a timing plan that a tool can
  check.

The same content as a Markdown block for a prompt: `rtlq opcost --clock 1000 --tech asap7`
(`--format prompt`, 5.6 KB); the bare table: `--format table`; the whole JSON file: `--format json`.

### 7.2 The timing plan (output of the agent), checked

Before writing RTL, the agent returns the stages and the operators on the longest path of each
(`timing_plan_schema.json`, usable as a structured-output schema; `corner` is optional):

```json
{"clock_ps": 600, "technology": "asap7", "stages": [
  {"name": "acc", "ops": [{"op": "mul", "width": 32}, {"op": "add", "width": 64},
                          {"op": "mux2", "width": 64, "via": "data"}]}]}
```

```text
$ rtlq opcost --check examples/timing_plan/mac32_one_stage.json
Timing plan at 600 ps (asap7, rvt_ff): 1 unit = 11.5 ps, budget 47.2 units of logic per stage

  stage                     units     ps   use  status       operators
  acc                        55.2    637  117%  over budget  mul[32] 45.7 -> add[64] 13.4 -> mux2[64] data 2.2

  estimated minimum period 693 ps; balance (longest / shortest stage) 1.0; over budget: acc
```

The exit code is 1 when a stage is over budget: the plan goes back to the agent with the result.
With the product registered (`mac32_two_stages.json`) the plan meets 600 ps, and the check shows the
imbalance that is left:

```text
  prod_q                     45.7    527   97%  tight        mul[32] 45.7
  acc                        14.0    162   30%  under-used   add[64] 13.4 -> mux2[64] data 2.2

  estimated minimum period 583 ps; balance (longest / shortest stage) 3.26; meets the clock
```

A better balance keeps the product in carry-save form (two vectors) in the first stage and merges
the final addition into the accumulation in the second (`acc + p_sum + p_carry` is one `add3`).

Status per stage: `over budget` (> 100 %), `tight` (> 90 %), `under-used` (below 60 % of the
longest stage: a candidate to merge when latency matters), `ok`. `--corner` checks the plan on
another corner, `--json` writes the result.

### 7.3 The RTL, checked

The plan is the agent's intent; the RTL is checked with `rtlq analyze` (critical path, `file:line`
of every operator on it, slack against the clock) and, for the final choice among several
candidates, `rtlq batch`.

From Python:

```python
from rtlq import opcost

table = opcost.load()
card = opcost.timing_card(table, clock_ps=1000, tech="asap7", corner="rvt_tt")
result = opcost.check_plan(table, plan_dict)          # stages, utilisation, balance, meets
opcost.cost(table, "add", 20)                          # any width 4..64
opcost.formula(table, "add", 20)                       # the formula alone
```

## 8. Accuracy on whole designs

Timing plans written from the RTL of 12 benchmark designs (MAC, FIR, 4-term dot product, pipelined
multiplier, ALU, saturating adder, 8-input max tree, divider, multiplier, rotator, popcount,
priority encoder), as an agent would write them from the table, predict the minimum period of the
same reference flow (section 2) with a **mean error of 8.6 % on the three nominal corners**
(36 runs; 35 % at most) and **10.2 % on six extreme corners** (72 runs; 40 % at most), using each
corner's unit and register overhead.

| Design | Plan (longest path) | N45 typical | S130 tt_025C_1v80 | A7 rvt_ff | N45 slow | N45 fast | S130 ss_100C_1v40 | S130 ff_n40C_1v95 | A7 rvt_tt | A7 slvt_ss |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| mac16 | mul 16 -> add 40 -> mux2 40 data | +1 % | +2 % | -12 % | +5 % | +3 % | +7 % | +5 % | -17 % | -12 % |
| fir8 | mul_const 12 -> add4 27 -> add 27 | +2 % | +6 % | -10 % | +9 % | +4 % | +7 % | +4 % | -15 % | -12 % |
| dot4_fixed | dot4 16 -> lt_const 34 -> mux2 16 | +1 % | +2 % | -13 % | +6 % | +3 % | +9 % | +6 % | -17 % | -14 % |
| pipe_mul32 | mul 32 | +10 % | +15 % | -1 % | +14 % | +10 % | +20 % | +16 % | -8 % | -3 % |
| alu32 | shr 32 -> mux16 32 data -> red_and 32 | +1 % | +4 % | -4 % | +4 % | +2 % | +11 % | +5 % | -8 % | -5 % |
| sat_add16 | add 16 -> lt_const 17 -> mux2 16 | +35 % | +25 % | +20 % | +40 % | +31 % | +37 % | +35 % | +14 % | +21 % |
| max8x16 | min 16 x 3 | -14 % | -11 % | -15 % | -14 % | -12 % | -11 % | -11 % | -20 % | -17 % |
| div16 | div 16 | -7 % | +9 % | -9 % | -0 % | -5 % | +17 % | +9 % | -14 % | -7 % |
| mul16_reg | mul 16 | +5 % | +6 % | -11 % | +7 % | +5 % | +10 % | +4 % | -14 % | -10 % |
| barrel_rot32 | rot 32 | -1 % | -12 % | -12 % | -3 % | +1 % | -3 % | -13 % | -14 % | -17 % |
| popcount32 | popcount 32 | +0 % | +5 % | -5 % | +2 % | +0 % | +6 % | +4 % | -9 % | -8 % |
| prio_enc32 | prio_enc 32 | -5 % | +1 % | +15 % | -2 % | -3 % | +4 % | +5 % | +2 % | +4 % |

(error = plan / reference - 1). `sat_add16` tests overflow with `s > 32767`, which synthesis reduces
to the two sign bits: the plan counts a compare and is pessimistic. `pipe_mul32` multiplies
32 x 16 bits, the plan counts a 32 x 32 multiplier.

## 9. Limits

* The costs are **pre-layout**: synthesis with gate sizing and buffering, no placement or wires.
  After placement, wire delay grows with the size of the design; keep a margin, and check the RTL
  with `rtlq analyze --tech asap7`, which is calibrated after placement and global route
  ([benchmarks/asap7.md](benchmarks/asap7.md)). Timing repair (OpenROAD) recovers 5-10 % on
  arithmetic and more on wide selects (section 5).
* The table describes operators **as written**. Synthesis may simplify an expression beyond what the
  operator suggests (a compare with a constant power of two, an overflow test, constant operands);
  the plan is then pessimistic.
* One value per operator and width: the shape of the operands (signed or not, one operand narrower)
  changes the cost. `mul` is W x W; a plan that counts a W x W/2 multiplier as W x W is pessimistic.
* Widths 4-64 bits. Below 10 bits the operators cost a few FO4 and one gate more or less is 20-30 %.
* Three libraries; another library differs by its own factor (7.5 % per operator, 20 % for the whole
  library at most among the three). Measure its FO4 and pass `--fo4`.
