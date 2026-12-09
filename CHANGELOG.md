# Changelog

## Unreleased

**Operator costs for RTL generation: `rtlq opcost`.** The delay of 37 RTL operators (logic,
compares, adders, multi-operand sums, multipliers, divider, muxes, shifters, encoders) in FO4,
measured register to register by timing-driven synthesis and STA on NanGate45, Sky130 HD and ASAP7
(`rtlq/prompts/op_costs.json`, schema `rtlq.op_costs/2`):

* any width from 4 to 64 bits: 9 measured widths and a four-term formula
  `a + b log2W + c W + d W log2W` chosen by cross-validation, tested on 9 other widths (4.1 % mean
  error);
* 28 corners (NanGate45 fast / typical / slow, the 16 Sky130 HD corners, ASAP7 RVT / LVT / SLVT at
  FF / TT / SS), each with its FO4, scale and register overhead (`--corner`);
* every sample simulated against a model of the operator (2,701 samples, 0 failures) and measured
  in three contexts (register to register, ports to ports, inside a datapath); the timing engine
  (rise and fall propagated separately) agrees with OpenSTA within 1 %, and the buffering model is
  5-10 % pessimistic against OpenROAD timing repair;
* timing plans of 12 benchmark designs predict the reference minimum period within 8.6 % on the
  nominal corners and 10.2 % on six extreme corners;
* rules for chained operators, data inputs of muxes and shifters, and fan-out.

`rtlq opcost --format card` writes the *timing card*, the compact JSON an RTL-generation agent reads
(budget per stage in units, one row per operator, path rules, plan format); `--format prompt` the
same as a Markdown block; `--check plan.json` costs the agent's timing plan
(`rtlq/prompts/timing_plan_schema.json`) against the budget; `--format corners` (or `corners-json`)
lists the parameters of every corner: FO4, ps per unit, register overhead, operator delays in ps and
the highest clock of one-operator stages. For RTL generation agents: `docs/op_costs.md` (instructions:
workflow, targets, techniques, RTL rules, worked example) and `docs/op_costs_json.md` (how to read
the file: fields, rules, corners and budgets, reference implementation, worked examples).

**Evaluation documented.** `docs/benchmarks/README.md` describes how rtlq was compared with full
implementation flows (reference minimum period, endpoint name matching, every metric, how to repeat
the comparison with your own flow); `asap7.md` now explains the OpenROAD reference, the stages
compared and how to read the held-out I2C / DMA-350 results; `nangate45.md` gives the per-design
results against Yosys + ABC + NLDM STA and the Vivado cross-check. The reference flows themselves
are not part of the repository.

**AI design assessment: `rtlq assess`.** After the report, an agent reads the report and the RTL and
says whether the design is good for its clock target, why the critical paths are long, and where
and how to change the RTL (rating, bottleneck analysis, improvements in priority order with a
before / after sketch, path verdicts, quality issues, next steps). rtlq writes a bundle (report,
paths with a `path_id`, the tool's own timing verdict in `facts.json`, the RTL with its include
files and without comments, the answer schema) with a guide to reading the report and the RTL
(`rtlq/prompts/assess_*.md`). Agents: Claude Code (`--agent claude`, Read / Grep / Glob only),
OpenAI Codex (`--agent codex`, read-only sandbox), the Claude API (`--agent api`), or any LLM
(`--agent prompt`, then `--answer`). Every location must exist in the design, a rating that
contradicts the timing status is flagged, optimistic gains are marked, false / multicycle verdicts
stay proposals; `--lang` for the language of the text, `--fail-below` as a quality gate.

**ASAP7 technology, calibrated on OpenROAD.** `--tech asap7` (RVT, FF corner; `rtlq techgen
--dont-use` skips the cells the synthesis flow may not use). The calibration is fitted on 86
OpenROAD-flow-scripts runs (generated designs, the ORFS designs, 11 widely used public cores:
cv32e40p, biriscv, Rocket, OpenCores / IWLS cores, SHA-256/512, an AXI crossbar), register-to-register
after CTS + global route: 10.7 % leave-one-out error for designs of 10k cells and more. Held out:
I2C (+30 %) and the DMA-350 controller (+6 %); their top-20 critical registers match ORFS at 65 % /
90 %. Full report: `docs/benchmarks/asap7.md`.

**Interconnect, load and carry classes.** A technology can give every net a wire delay that grows
with fan-out and design size (`wire:`), keep the fan-out delay in its own class
(`load.separate_class`), and model the width-proportional (ripple) part of carry chains that logic
synthesis leaves in long chained adders (`arch.adder_ripple_frac`, class `carry`). The calibration
fits one factor per class and picks the size exponent; README section 3.6 now describes every step
of the calibration.

**`--critical-paths N`** prints the N most critical paths, one per endpoint bit, ranked by the
slack of the final (calibrated) estimate; `--paths-out` writes them as JSON / CSV / text,
`--path-details` adds the operator steps. Registers are named after their always-block variable.

**Calibration cache.** `rtlq calibrate --cache` keeps the path vectors of every design: new
designs are added incrementally, and changed truth values or weights re-fit in seconds. The truth
CSV takes optional `incdirs`, `defines` and `weight` columns.

**Front-end.** Verilog-2005 sources that use SystemVerilog keywords as names (`int`) are read
again as Verilog-2005 when the SystemVerilog parse fails.

**Engine hooks for interactive viewers and scripts** (results of `rtlq analyze` are unchanged):

* `analyze_design(..., keep_graph=True, progress=...)` keeps the netlist, timing graph and STA behind
  each result; `STA.analyze(start_filter=..., end_filter=...)` times only the paths between chosen
  startpoints and endpoints, with the same exception / multicycle / clock-domain semantics, and a
  restricted run keeps the arc delays of the full run (a tree is balanced for all its inputs, so a
  path does not get faster because other inputs are left out).

Timing-semantics fixes (results on designs without exceptions, gated clocks or black boxes are
unchanged: identical on the 31 benchmarks and on DMA-350 / I2C / DDR4).

* **Exceptions are cumulative and order-independent.** Every (startpoint, endpoint) pair is classified
  by all the rules that cover it: a false path always removes it, a multicycle rule relaxes only the
  remaining pairs (most specific rule wins, as in SDC). Previously each rule recomputed its endpoints
  from scratch, so a later rule could bring back a path that an earlier one had removed.
* **Multicycle paths count in the minimum period** as `(arrival + setup) / N` instead of being
  ignored (an all-multicycle design used to report 0 ps).
* **Gated, inverted, buffered and muxed clocks** are traced to their root clock and timed in its
  domain (`~clk` becomes a falling-edge capture); a flip-flop-divided clock is timed against its
  source clock. Endpoints reached only across asynchronous clocks are counted and flagged in the
  report header instead of disappearing silently.
* **Black-box inputs are timed:** every input bit of a macro / SRAM / IP / unknown-module instance is
  an endpoint (setup), its outputs are startpoints on the macro's clock. Per-module values under
  `blackbox:` in the technology file, or `--blackbox-setup` / `--blackbox-clk-to-out`.
* **Headline slack with several clocks:** slack, TNS and the violation count come from one source
  (the calibrated model), each endpoint against the period of its own clock; the report shows the
  minimum period, Fmax and slack of every clock. `--clock NAME=PS` sets the period of one clock.
* **Per-line slack honours exceptions and clock domains** (it is computed per exception class and
  launching clock), so a false-pathed line is no longer coloured as critical.
* **`--ignore-unknown-modules` works again** with both front-ends: yosys-slang dropped the option, so
  rtlq now generates `(* blackbox *)` stubs (port names from the instantiation, directions and widths
  from connectivity); with read_verilog the unknown instances are kept and their directions inferred.
* **File lists follow simulator syntax:** `-f file` / `-F file` with a separate argument, `-I dir`,
  `-D A=1`, `-v`, `-y` + `+libext+`, `-top`, quoted paths, `$VAR` / `${VAR}` / `$(VAR)`, block
  comments; `//` and `#` start a comment only at the beginning of a token. `-y` library directories
  are also available on the command line.
* **Signal patterns:** `[` `]` are bit selects (`q[3]`, `q[7:0]`), no longer fnmatch character
  classes; `{a,b}`, `a|b` and YAML lists give alternatives.
* read_verilog front-end: include and library directories were passed quoted, which Yosys does not
  accept (`-I` had no effect with plain Verilog).
* `yowasp-yosys` pinned to the tested release line (`>=0.71,<0.72`); a weekly CI job tests the newest
  release.

LLM layer: claims are checked, RTL changes are only suggested.

* **Removed: `rtlq optimize`** (the LLM rewrite loop) together with its equivalence checker
  (`rtlq/equiv.py`), its prompts and the Icarus Verilog dependency. The LLM no longer edits the
  design: the review suggests RTL changes (`file:line`, technique, why it shortens the path,
  expected gain, latency impact, a before / after sketch of the lines to change) and the designer
  applies the ones they accept. The suggestions, with their sketch, are printed in the text and
  HTML reports.
* **Rule-based suggestions without an LLM** (`rtlq/advise.py`): the critical paths are scanned for
  structures that are cheaper to fix in the RTL (bit-serial chain written as a loop, priority
  if / else-if chain, multiplier / MAC / divider filling the cycle, arithmetic in series, shift
  amount computed in the same cycle, deep control logic, input-port path). Each suggestion gives the
  RTL lines, its share of the path delay, the latency impact and a pattern of the change; they are
  in the text / HTML / JSON reports (`suggestions`).
* **Answers from any LLM:** `rtlq analyze --llm-answer answer.json` reads the JSON answer to `rtlq context --with-prompt` and runs the same checks, without API access.
* **`analyze --llm` keeps your exceptions and calibration**: the what-if run reuses the netlists
  (no new Yosys run) and adds the LLM proposals on top of the user exceptions.
* **LLM verdicts are proposals, not facts:** rejected when below the confidence threshold, when they
  use wildcards or when their signals are not the reported path's start and end; the rest are
  quantified (flagged above `--llm-max-impact`, 25%) and never change the estimate,
  `--fail-on-violation` or rankings. `--llm-exceptions-out` writes them as a YAML for human review.
* RTL comments are removed from the review context (`--llm-keep-comments` keeps them) and the
  prompts treat the RTL as untrusted data.

Documentation.

* **[docs/flow.md](docs/flow.md):** how rtlq works, step by step (front-end, timing graph, STA,
  estimate, outputs, LLM review and suggestions), with five black-and-white flow diagrams (`docs/img/`, regenerated by `docs/make_diagrams.py`). The README pipeline is now the
  overview diagram.

## 0.1.0

First public release.

* Synthesis-free critical-path estimation: Yosys front-end (Verilog / SystemVerilog via yosys-slang),
  bit-accurate timing graph, ASIC standard-cell operator delay models, STA with top-K paths,
  per-line slack annotation, false / multicycle / disable exceptions, multi-clock domains.
* Two representations (word-level operators and bit-level SOG) combined by a calibrated ensemble.
* Built-in technologies: NanGate45, Sky130 HD (extracted from Liberty), unit FO4; `rtlq techgen`
  for any Liberty library and `rtlq calibrate` for user ground truth.
* LLM layer (Claude): `analyze --llm` review with tool-verified exceptions, `optimize` rewrite loop
  with simulation equivalence check, `context [--with-prompt]` export for any LLM. Prompts live in
  `rtlq/prompts/` and can be overridden with `RTLQ_PROMPTS_DIR`.
* Text, JSON and HTML (slack-coloured source) reports; batch ranking of LLM candidates.
* At most 4 CPUs by default (`--cpus`, `RTLQ_CPUS`); Linux, macOS and Windows installers.
