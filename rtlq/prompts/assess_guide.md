# How to read the rtlq report and the RTL

## 1. The files, in reading order

| File | What it holds | Read it for |
|---|---|---|
| `facts.json` | Numbers computed by the tool: clock target, estimated minimum period, slack, the **timing status**, the expected model error, how much shorter the critical path must get, how many endpoints are near-critical, the operators that dominate the worst path | The verdict on timing. Start here. |
| `report.txt` | The rtlq text report: headline, top paths (one per endpoint signal), rule-based suggestions | The overall picture |
| `paths.md` | The top paths as operator tables, each with its `path_id`: delay and arrival of every operator, the RTL `file:line` it comes from, the signal it drives | Which operators make each path long, and where they are in the RTL |
| `critical_paths.txt` | The most critical endpoint **bits** (one row per bit) on the final, calibrated scale | How wide the critical region is: one register or many |
| `suggestions.json` | Rule-based suggestions from the path shapes (no LLM): kind, lines, share of the path, technique | Hints to confirm, refine or reject, never to copy blindly |
| `rtl/` | The RTL source, comments removed, **line numbers unchanged** | The actual structure behind every reported operator |

`rtl/` keeps the original file names, so `mac_unit.sv:19` in the report is line 19 of
`rtl/.../mac_unit.sv`. Use the search and read tools to open the lines a path goes through, then
read enough around them (the `always` block, the declarations, the FSM) to understand the logic.

## 2. The headline (`report.txt`, `facts.json`)

* **Critical path / minimum period** (ps) and **Fmax**: the estimate of the slowest
  register-to-register path, after calibration ("calibrated ensemble" = word-level and bit-level
  models combined). It already includes clock-to-Q and setup.
* **Expected error**: the leave-one-out error of the calibration, i.e. how far the estimate typically
  is from the reference flow on a design it has not seen. A slack smaller than this error is not a
  safe pass or a sure failure.
* **Slack @ clock**: `clock period - minimum period`. Negative = violation. **WNS** is the worst
  slack, **TNS** the sum of the negative slacks over all endpoints, *violating* the number of
  endpoint bits with negative slack.
* **Timing status** (`facts.json` → `timing.status`), computed by the tool from the slack and the
  expected error `e`:
  * `meets`: the period is met even if the estimate is `e` too optimistic;
  * `meets_within_error`: met, but by less than the model error (marginal);
  * `fails_within_error`: missed, by less than the model error (might pass after synthesis);
  * `fails`: missed by more than the model error.
  `timing.required_reduction_pct` is how much shorter the worst path must get to meet the clock.
* **Representations (cross-check)**: word-level operator model versus bit-level gate (SOG) model and
  their **agreement**. `poor` agreement means the structure is unusual for the model; be more careful
  with numbers on that design.
* **Endpoints / clocks / inventory**: size of the timing problem, clock domains, number of
  flip-flop bits, multipliers, memories.
* If no clock was given (`facts.json` → `timing.clock_given: false`), the clock target is the
  technology default; judge the design on its logic depth and balance rather than on that slack.

## 3. A path (`paths.md`)

Each path goes from a **startpoint** (register output, input port, macro output) to an
**endpoint** (register input, output port, macro input). The table lists, in order:

| Column | Meaning |
|---|---|
| delay ps | delay of this operator on the path (cell delays of the operator model, wires and fan-out load) |
| arrival ps | time at which the signal leaves this operator, from the clock edge |
| operator | the RTL operator and its implementation model: `alu 41b` (41-bit add / subtract / compare, prefix adder), `macc booth16x16` (multiply-accumulate, Booth + compression tree + adder), `mux` / `pmux` / `priority-mux` (case / if chains), `shift`, `and` / `or` / `xor` trees, `eq` / `ne` (equality), `register input (enable mux)` (clock-enable or synchronous-reset logic in front of the flip-flop), `setup` |
| RTL | the `file:line` where the operator is written |
| to | the signal it drives (`~12y[40]`-style names are internal nets; look at the RTL line) |

* `~N gate levels` is the logic depth in equivalent gates. As an order of magnitude, a fast
  pipeline stage in a standard-cell flow has 15-25 gate levels; more than 40 is a deep stage.
* The top-path tables of `report.txt` / `paths.md` are on the **word-model scale**; the headline and
  `critical_paths.txt` are on the **final, calibrated scale** (the ratio is shown as
  `word model x0.95`). Compare operators by their **share of the path**, not by absolute ps.
* A path listed with a window (multicycle) or across clocks follows the user's constraints; paths
  between unrelated clocks are not timed (CDC section).

## 4. How wide is the problem (`critical_paths.txt`, `facts.json`)

* Many rows that differ only in the bit index (`acc[0]`, `acc[1]` ...) are **one register**: the bits
  of a word share their logic cone.
* Identical instances (`g_ch[0]`, `g_ch[1]`, `u_lane0`, `u_lane1`) have the same RTL timing; treat
  them as one structure and fix the module once.
* `facts.json` → `spread`: how many endpoint bits and distinct registers are within 10 % of the worst
  arrival. **One or two registers** = an outlier, a local fix gains the full margin. **A wall** of
  many registers at the same depth = the stage itself is too deep for the clock; a local fix moves
  the critical path to the next register, and the remedy is architectural (pipelining, retiming,
  a different algorithm).

## 5. Reading the RTL behind a path

For each of the worst paths, open every `file:line` of its operators, in order, and answer:

1. **What does this logic compute in one cycle?** Follow the data from the launching register,
   through each operator, to the capturing register. Note which operators are in series.
2. **Why is it in series?** A result consumed in the same cycle it is produced (compute-then-compare,
   multiply-then-add-then-saturate, add-then-select, decode-then-mux); a loop that the tool unrolled
   into a chain (`for` loops accumulating into a variable); a priority `if / else if` chain; a
   variable shift amount computed in the same cycle; a counter compared against a computed value.
3. **What is the control?** Select signals of wide muxes and enables: they often come from an FSM
   or a comparison and have high fan-out (the select of a 64-bit mux drives 64 gates).
4. **What could move?** An operand known one cycle earlier (precompute it), a comparison that can be
   done on the next-state value, a register that could be placed in the middle of the chain (does
   the protocol / the surrounding logic tolerate one more cycle of latency?).

## 6. Structures that make paths long, and the ASIC remedy

| Structure in the RTL | What synthesis builds | Remedy (suggest, do not apply) |
|---|---|---|
| Multiplier or MAC filling most of the cycle | Booth encoder + compression tree + final adder | Pipeline the multiplier (register the partial products or the compressor output), or keep sum and carry vectors (carry-save) and add once later |
| Several adders / comparators in series | One carry-propagate adder per operator | Carry-save addition (3:2 / 4:2 compressors) with one final adder; compare against a precomputed constant or the next-state value |
| Long `for` loop accumulating into one variable | A chain as long as the loop | Rewrite as a balanced tree (pairwise reduction), or split over cycles |
| Priority `if / else if` chain, `casez` with overlapping items | A chain of 2:1 muxes / priority logic | `unique case` / parallel one-hot select (AND-OR) when the conditions are exclusive; register the decoded select |
| Wide mux whose select is computed in the same cycle | Select logic in series with a mux tree, high fan-out select | Register the select (one cycle earlier), one-hot encoding, duplicate the select register for fan-out |
| Arithmetic on every input of a mux (compute-then-select) | All the operators plus the mux | Select the operands first, then compute once (operator sharing in the other direction) only if it shortens the path; or precompute the candidates in the previous cycle |
| Variable shift by an amount computed in the same cycle | Amount logic in series with a log2(n)-level barrel shifter | Register the amount, or use a one-hot / decoded shift |
| Counter or address compared with `==` / `<` against a computed value | Adder + comparator in series | Compare against the registered next value, use a down-counter reaching zero, or a terminal-count flag set one cycle early |
| Deep FSM next-state / output decode | Wide AND-OR decode trees | One-hot state encoding, registered outputs, splitting the FSM |
| Very high fan-out net (reset, enable, valid, select) | Buffer trees in series with the logic | Register duplication, pipelined enable, moving the gating to fewer bits |
| Long XOR chains (CRC, parity, scrambler) | XOR trees; depth grows with the data width | Process fewer bits per cycle, or pipeline the XOR matrix |
| Read of a large memory / register file followed by logic | Address decode + read mux + logic | Register the read data before using it, or bypass logic in parallel |

Pipelining and retiming change the **latency** (the cycle in which a result appears): say so in
`changes_latency`, and in `risk` what else must change (valid / handshake signals, hazards, FSM
timing). Prefer changes that keep the cycle behaviour when they give enough margin.

## 7. Estimating the gain of a change

Work from the operator table of the path: removing an operator removes its share of the path;
splitting a chain into two cycles leaves the larger half; turning N adders in series into carry-save
leaves roughly one adder plus N-1 compressor levels (a full adder is about two gate levels). Give
`expected_improvement_pct` as a percentage of that path's delay and stay conservative: synthesis
already balances what it can. A gain above 50 % normally needs a register added on the path.

## 8. What the model does not see (keep in mind, do not overcorrect)

* No Boolean re-synthesis beyond its operator models: logic that synthesis simplifies heavily
  (constant propagation through hierarchy, redundant comparisons) may be over-estimated.
* Interconnect only as a statistical wire model (fan-out and design size), no real placement.
* Ideal clocks: no skew, no clock-gating checks; asynchronous resets are not timed.
* Input / output delays are those given on the command line, or not timed with `--ignore-io`.
* It cannot know functional false or multicycle paths: that is your call, as a proposal.

## 9. Rating the design

Give one rating for the design **as RTL for its clock target**:

| Rating | When |
|---|---|
| `good` | Timing status `meets`; the stages are balanced; no structure in the critical region that a reviewer would ask to change; no significant quality issue |
| `acceptable` | Meets or nearly meets (`meets_within_error`, or `fails_within_error` with a clear, local fix); some long structures or minor issues worth fixing |
| `needs_improvement` | `fails`, or `fails_within_error` with a wall of near-critical registers; or clear RTL structures (serial arithmetic, priority chains, unregistered high-fan-out selects) that make the critical path much longer than necessary |
| `poor` | Misses the target by a large factor (the critical path must get more than ~40 % shorter) and needs an architectural change, or has serious quality issues (latches, combinational loops, width bugs) |

A design that meets timing only because the clock target is loose can still have poor structure:
say so in `rating_reason`.
