# Changelog

## Unreleased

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
fits one factor per class and picks the size exponent.

**`--critical-paths N`** prints the N most critical paths, one per endpoint bit, ranked by the
slack of the final (calibrated) estimate; `--paths-out` writes them as JSON / CSV / text,
`--path-details` adds the operator steps. Registers are named after their always-block variable.

**Calibration cache.** `rtlq calibrate --cache` keeps the path vectors of every design: new
designs are added incrementally, and changed truth values or weights re-fit in seconds. The truth
CSV takes optional `incdirs`, `defines` and `weight` columns.

**Front-end.** Verilog-2005 sources that use SystemVerilog keywords as names (`int`) are read
again as Verilog-2005 when the SystemVerilog parse fails.

**New companion tool `rtlphys/` (physically aware prediction for sub-10 nm nodes).** Yosys builds a
bit-level operator graph of the RTL (SOG; AIG / XAG / AIMG variants; no technology mapping), each
gate bound 1:1 to a standard cell; OpenROAD makes an automatic floorplan; DREAMPlace places it
and measures routing demand (RUDY); OpenROAD `repair_design` applies the slew/fanout targets of a
synthesised netlist; OpenSTA times it with placement parasitics and again with zero wire RC (wire
share per clock and per path). A per-view calibration fitted on full OpenROAD-flow-scripts runs
turns the measurement into a prediction (`--netlist sog,abc:timing` ensemble: 9.8 % leave-one-out
error on gcd / aes / I2C / DMA, ASAP7). Congestion hot bins and critical paths are mapped to RTL lines;
netlist + SPEF + SDF + SDC are exported for any timer. Desktop app (`rtlphys gui`) and a Claude
review agent (`rtlphys review`, optional checks by re-running the flow on a patched copy of the
RTL). See `rtlphys/README.md`.

**rtlphys: run modes, NanGate45, DMA benchmark.** `--mode congestion | rank | fmax` chooses the
netlist views and the repair level for the purpose of the run (default `rank`: SOG +
`repair_design`); `--threads`; a `nangate45` platform; the desktop app's run form has the mode.
`rtlphys/docs/benchmark_dma.md` compares rtlq and rtlphys (NanGate45, ASAP7, 8 threads) with a
Vivado implementation of the DMA controller; result summaries in `rtlphys/benchmarks/dma_top/`.
`rtlphys/docs/flow.md` describes every step of the flow, with diagrams.

**Desktop application (`rtlq gui`, standalone `rtlq.exe`).** A native window (pywebview: WebView2 /
WebKit, no web server, no network port) with a Reg2Reg graph, an operator graph per endpoint or
register pair, path tables, the slack-annotated source and the suggestions; native file / save
dialogs, the same options as `rtlq analyze`, a one-click what-if (false path) re-timing without a
new Yosys run, HTML / JSON export, light / dark theme, English / Vietnamese, keyboard shortcuts.
`packaging/build_app.py` builds a self-contained app folder (Python, engine, Yosys WebAssembly,
GUI; about 150 MB) and checks it by opening the window on an example; `rtlq-gui` is the console-less
launcher of a Python install. `rtlq gui --web` serves the same page to a browser instead (local
server, random access token, Host check). Yosys runs without a console window from the app.
See README section 6.9.

* Engine hooks used by the GUI (results of `rtlq analyze` are unchanged):
  `analyze_design(..., keep_graph=True, progress=...)` keeps the netlist, timing graph and STA behind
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
  HTML reports and shown in `rtlq gui`.
* **Rule-based suggestions without an LLM** (`rtlq/advise.py`): the critical paths are scanned for
  structures that are cheaper to fix in the RTL (bit-serial chain written as a loop, priority
  if / else-if chain, multiplier / MAC / divider filling the cycle, arithmetic in series, shift
  amount computed in the same cycle, deep control logic, input-port path). Each suggestion gives the
  RTL lines, its share of the path delay, the latency impact and a pattern of the change; they are
  in the text / HTML / JSON reports (`suggestions`) and in the GUI.
* **Answers from any LLM:** `rtlq analyze --llm-answer answer.json` (or *Paste an answer* in the GUI)
  reads the JSON answer to `rtlq context --with-prompt` and runs the same checks, without API access.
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
