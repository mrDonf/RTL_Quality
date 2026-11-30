# Changelog

## Unreleased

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

LLM layer: claims are checked, rewrites must be proven.

* **`optimize` is fail-closed.** A rewrite is accepted only when it keeps the port list, follows the
  latency policy (a declared latency change is no longer a way around the check), elaborates, still
  has timed paths, improves the best estimate by `--min-gain` (5%) and passes the equivalence check
  at the `--verify` level. Previously a declared latency change or a missing `iverilog` skipped the
  check and the candidate was accepted (an all-zero rewrite was reported as "1132 → 0 ps").
* **Formal equivalence with Yosys** (new `rtlq/equiv.py`, no extra install): structural induction
  with a bounded base case over every paired signal, a SAT bounded model check of the outputs from
  reset with counterexamples, and temporal induction; latency changes are checked against the
  original delayed by the declared cycles. Random simulation (4 seeds x 2000 cycles with corner
  values) adds coverage and is the explicit `--verify sim` fallback; it now passes the defines /
  include directories, checks the simulator exit code and trace length, and handles time-outs.
* Rejection reasons (counterexample, elaboration error, policy) are fed back to the LLM in the next
  round; `optimize` honours `--exceptions` / `--calib`.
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
  estimate, outputs, LLM review, rewrite loop, equivalence check), with seven black-and-white flow
  diagrams (`docs/img/`, regenerated by `docs/make_diagrams.py`). The README pipeline is now the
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
