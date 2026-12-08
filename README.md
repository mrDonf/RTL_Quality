<h1 align="center">rtlq</h1>

<p align="center">
  <b>Critical-path estimation for RTL in seconds, without synthesis</b><br>
  Early timing-quality check for LLM-generated RTL, built on ASIC standard-cell models, STA and an LLM reasoning layer
</p>

<p align="center">
  <a href="https://github.com/mrDonf/RTL_Quality/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/mrDonf/RTL_Quality/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/python-3.9%2B-blue">
  <img alt="Platform" src="https://img.shields.io/badge/platform-Linux%20%7C%20macOS%20%7C%20Windows-lightgrey">
  <img alt="Target" src="https://img.shields.io/badge/target-ASIC%20standard%20cells-success">
</p>

---

## Contents

1. [Overview](#1-overview)
2. [Features](#2-features)
3. [How it works](#3-how-it-works)
4. [Installation](#4-installation)
5. [Quick start](#5-quick-start)
6. [Usage](#6-usage)
7. [Measured accuracy](#7-measured-accuracy)
8. [Limitations](#8-limitations)
9. [Source layout](#9-source-layout)
10. [Development and testing](#10-development-and-testing)
11. [References](#11-references)

A step-by-step description of the flow, with diagrams, is in **[docs/flow.md](docs/flow.md)**.

---

## 1. Overview

LLMs write RTL quickly. Finding out **what clock frequency that RTL can reach** usually means
synthesising it against a cell library and running STA. That step takes minutes to hours per
candidate, which is too slow when you want to compare dozens of LLM-generated alternatives.

`rtlq` answers the question **before synthesis**:

* **which timing path is the longest** (startpoint → endpoint, operator by operator, with
  `file:line` locations in the RTL);
* **how long it is**: minimum clock period, Fmax, slack, and WNS/TNS against a clock constraint;
* **which RTL lines sit on the critical path**: slack is annotated on every source line.

A small design takes under a second. A DDR4 controller of more than 460 thousand cells takes
about 30 seconds.

The tool combines two parts:

| Part | Role |
|---|---|
| **Deterministic engine** (software and scripts) | A Yosys front-end that only parses and elaborates the RTL, with **no** mapping onto a cell library. A bit-accurate timing graph. Operator delay models built from the **ASIC standard-cell delays** of a technology you supply. A complete STA. The engine computes every number. |
| **LLM reasoning layer** (Claude, Codex or any LLM) | Reads the RTL and the critical paths and adds what structural analysis cannot know: functional false and multicycle paths, places where the model is likely to be wrong, optimisation ideas, and RTL quality issues. The LLM's claims are **checked, quantified and kept advisory**: vague ones are rejected, the others are measured by a what-if STA run, and none of them changes the estimate until a human accepts it. It also **suggests RTL changes** (where, which technique, the expected effect, a before / after sketch of the lines to change) but never edits the design: the designer decides ("the LLM proposes, the tool checks"). |

> **ASIC models only.** The engine and the LLM prompts reason exclusively with standard cells (INV,
> NAND/NOR, AOI/OAI, XOR, MUX, full adder, DFF) and with arithmetic architectures built from them
> (parallel-prefix adders, Booth/Wallace multipliers). LUTs, carry chains, DSP blocks and other FPGA
> structures are never used as a reference for timing, for reasoning or for logic synthesis.

## 2. Features

* **Input:** Verilog-2005 and full SystemVerilog (packages, structs, interfaces, `unique case`, ...)
  through yosys-slang; simulator-style file lists (`-f`/`-F`, `-v`, `-y`, `+incdir+`, `+define+`,
  `$VAR`); multi-file, multi-module designs; undefined modules as black boxes.
* **Timing:** minimum period and Fmax, top-K paths (one per endpoint; `--critical-paths N` lists the N
  most critical endpoint bits), WNS/TNS, multiple clocks
  with their own periods (gated / inverted / divided clocks traced to their root clock) and a CDC
  path report, black-box (macro / SRAM / IP) boundaries, combinational-loop detection, input/output
  delay constraints.
* **Timing exceptions:** false paths, multicycle paths, and disabling timing through cells or through
  a `file:line`, given on the command line or in a YAML file; bit-accurate signal patterns
  (`acc[3]`, `acc[15:8]`, `{a,b}`), all rules applied together as in SDC.
* **Technologies:** NanGate45, Sky130 HD and ASAP7 built in (extracted from Liberty; ASAP7
  calibrated on OpenROAD place and route), plus `unit`
  (FO4-normalised). `rtlq techgen` builds a technology file from any `.lib`, and every cell delay can
  be overridden.
* **Calibration:** `rtlq calibrate` fits one delay factor per delay class (9 classes) to the timing
  of your own synthesis or place-and-route runs and reports the leave-one-out error (section 3.6).
* **Reports:** text, JSON (for scripts and pipelines), and HTML with the source coloured by slack.
* **Batch ranking:** `rtlq batch` analyses many RTL candidates in parallel and ranks them (timing pass@k).
* **LLM:** a review whose exception claims are checked and kept advisory, with suggested RTL changes
  to shorten the critical path (`analyze --llm`); prompt/context export for any LLM or agent
  (`context --with-prompt`) whose answer is read back with `--llm-answer`; a design assessment by
  Claude Code or Codex that reads the report and the RTL and says whether the design is good and
  where to improve it (`rtlq assess`); an operator cost table in FO4 (any width 4-64 bits, 3
  libraries, 28 corners) and a stage budget for an RTL generator, as a compact timing card or a
  prompt block, with a check of its timing plan (`rtlq opcost`).
* **Resources:** uses **at most 4 CPUs** by default (affinity mask, inherited by Yosys and the workers).
* **Easy to install:** only Python is needed. Yosys and the SystemVerilog front-end ship as a
  WebAssembly wheel that behaves the same on Linux, macOS and Windows.

## 3. How it works

### 3.1 Pipeline

<p align="center"><img src="docs/img/overview.svg" alt="rtlq flow: RTL sources, Yosys front-end, WORD and SOG netlists, timing graph, STA, calibration and ensemble, reports, quality gate and LLM layer" width="760"></p>

One Yosys run reads and elaborates the RTL (no mapping onto a cell library) and produces two
netlists: **WORD** (word-level operators) and **SOG** (bit-level gates). Each one becomes a
bit-accurate timing graph with ASIC delay models and goes through a full STA; a calibrated ensemble
combines the two into the minimum period, Fmax and slack of every clock. The optional LLM layer
works on top of that result. [docs/flow.md](docs/flow.md) describes every step with its own
diagram (front-end, STA, estimate, LLM review).

### 3.2 Step 1: Front-end (Yosys, no cell library)

Yosys is used only to **understand the RTL**. It parses the code, elaborates parameters, flattens
the hierarchy, folds constants, extracts FSMs, reduces bit widths, and merges add/multiply trees into
`$macc` cells (like the datapath-extraction step of commercial synthesis tools). There is no
technology mapping, so the front-end takes about a second on a small design. `.sv` files go
through `read_slang` automatically (yosys-slang, full IEEE 1800 support). Both representations come
out of **a single Yosys run** (`design -save` / `-load`).

### 3.3 Step 2: Two complementary representations

* **WORD:** every RTL operator keeps its meaning (a 32-bit adder is one node), so the engine can apply
  the architecture a timing-driven synthesis run would choose (prefix adder, Booth multiplier, ...).
* **SOG:** the same design broken down into bit-level logic gates, following MasterRTL. It captures
  logic structure that the operator level cannot see.

The two results are cross-checked (`agreement: good / fair / poor`), and the report warns when they
disagree strongly.

### 3.4 Step 3: Timing graph and ASIC delay models

Dependencies are tracked **per bit** (bit *i* of an adder depends only on bits ≤ *i*). This handles
word-level "false loops" that are common in LLM code, such as `assign c[7:1] = g | p & c[6:0]`.
Every delay is a combination of the **cell delays** in the technology file:

| RTL construct | Model (emulating timing-driven synthesis) |
|---|---|
| `+`, `-`, comparisons | Parallel-prefix adder: `t(i) = PG + ⌈log2(i+1)⌉·t_AOI/OAI + XOR`. With a constant operand, constants are propagated through each run of bits (`x+1` becomes a prefix AND, `63-x` reduces to an inverter). |
| `*`, MAC (`a*b + c + ...`) | Radix-4 Booth encoding, a Wallace/Dadda CSA compression tree, then a prefix CPA. Constant multiplication uses CSD shift-and-add. |
| `/`, `%` | Restoring array divider (n add/subtract stages). |
| AND/OR/XOR trees, reductions | Trees balanced on **arrival time** (Huffman), so late-arriving signals are placed near the root. |
| if/else-if, `case`, `for` loops | Priority mux chains are restructured into AND-OR form. Muxes with constant data inputs collapse to per-bit AND/OR gates. Degenerate muxes (A==B, A/~A) become a wire or an XOR. |
| General logic | AIG view: inverters are absorbed (De Morgan), the absorption law `p \| (q & ~p) = p \| q` is applied in both polarities, AND-OR pairs merge into AOI/OAI complex gates, and low-fan-out prefix logic is duplicated. |
| Shifts | Barrel shifter with log2(n) mux levels. Shifting constant data (`1 << addr`) is modelled as a decoder. |
| Fan-out | Linear load delay, plus a buffer tree for large fan-out (inspired by logical effort). The load includes pins inside word-level operators (the select of a 32-bit mux drives 32 gates). |
| Flip-flops | clk→Q and setup, plus the enable mux and the synchronous-reset gate when present. |
| Memories | Flip-flop array, or an SRAM macro above a size threshold (`memory.sram_min_bits`). |
| Black boxes | Instances of modules without a body (SRAM / IP macros, `--ignore-unknown-modules`): every input bit is an endpoint (setup) and every output bit a startpoint (clock-to-output), on the clock of the macro's clock pin. Values per module under `blackbox:` in the technology file. |

### 3.5 Step 4: Static timing analysis

* Topological ordering (Kahn). Combinational loops are found with Tarjan's SCC algorithm, broken,
  and reported.
* Arrival and required times are propagated and slack is computed for every node. Each endpoint
  (grouped by signal name, or per bit with `--all-bits`) keeps one path, and the top K are reported.
* Multiple clocks: every FF belongs to the domain of its **root clock**. A clock that goes through
  gating, inverting, buffering or muxing cells (`gclk = clk & en`, latch-based clock gates, `~clk`)
  stays in the domain of `clk` (an inversion becomes a falling-edge capture), and a clock divided by
  a flip-flop is timed against its source clock over one source cycle (conservative). Paths between
  truly different clocks are reported separately (CDC) and are not timed; endpoints reached only
  that way are counted in the report header. Each clock can have its own period.
* Exceptions are applied together: every (startpoint, endpoint) pair is classified by all the rules
  that cover it. A false path always removes the pair; a multicycle-N path gets N periods (the most
  specific rule wins, as in SDC). The minimum period accounts for it: an N-cycle path needs
  `(arrival + setup) / N`.
* Each RTL line gets the worst slack of the cells generated from it, following RTL-Timer's idea of
  annotating slack on the source. The annotation is computed per exception class and per launching
  clock, so a false, multicycle or cross-domain path never colours a line with a slack it does not have.

### 3.6 Step 5: Calibration and ensemble

The raw model adds up **cell delays from the Liberty file**. A real flow does more than that:
logic synthesis restructures and resizes, placement adds wires, repair adds buffers. The
calibration measures, per kind of logic, how far the raw model is from a real flow, and corrects it
with a few multipliers. It is fitted **once per technology and flow**; `rtlq analyze` then only
applies it.

**Delay classes.** Every delay in the timing graph belongs to one class, and the calibration has one
factor per class and per representation (WORD, SOG):

| Class | Delays it covers |
|---|---|
| `logic` | AND / OR / NAND / NOR / AOI / OAI gates, inverters, reductions, comparisons for equality |
| `xor` | XOR / XNOR gates and trees (parity, CRC, bitwise XOR) |
| `arith` | adders, subtractors, magnitude comparators (parallel-prefix carry logic) |
| `mult` | multipliers, MACs, dividers (Booth, compression tree, final adder) |
| `mux` | multiplexers, `case` / `if` chains, shifters, memory read ports |
| `seq` | clock-to-Q and setup of flip-flops, enable and synchronous-reset gates |
| `wire` | interconnect: per net, grows with fan-out and design size (technologies with a `wire:` model) |
| `load` | fan-out load delay and buffer trees (with `load.separate_class: true`) |
| `carry` | the part of a long carry chain that synthesis leaves as a ripple (`arch.adder_ripple_frac`) |

**What `rtlq calibrate` does, step by step:**

1. **Reference timing.** You give a CSV of designs and the minimum period your flow measured for each
   (register to register, after synthesis or after place and route).
2. **One rtlq run per design.** Front-end, WORD and SOG graphs and STA, with the raw cell delays
   (all factors 1.0).
3. **Path vectors.** For the worst path of each of the 12 most critical endpoint groups, the delay is
   split by class: `period = (start + setup + Σ_k f_k · d_k) / N`, where `d_k` is the delay of class
   `k` on the path, `f_k` its factor and `N` the multicycle window. Because other factors can make
   another path critical, the STA is repeated with each factor doubled in turn and those paths are
   collected too (dominated ones are dropped). With the vectors, the period of a design for any set
   of factors is a maximum over a few dozen dot products: no new STA is needed while fitting.
   `--cache` keeps them, so adding designs or changing reference values re-fits in seconds.
4. **Fit.** For each representation, the factors minimise the mean squared **log error**
   `ln(predicted / reference)` over the designs (each with its CSV `weight`), plus a small ridge
   term `0.01 · Σ (ln f_k)²` that keeps every factor near 1.0 unless the data asks otherwise
   (Nelder–Mead in log space; factors stay between 0.08 and 12). A log error treats +10 % and −10 %
   alike and gives small and large designs the same say.
5. **Interconnect exponent.** With a `wire:` model the fit is repeated for the design-size exponent
   of the wire delay (0, 0.25, 0.5, 0.75, 1) and the best one is kept.
6. **Leave-one-out.** Each design is predicted by a calibration fitted on all the *other* designs.
   This is the error to expect on a design the calibration has never seen, and it is the
   "expected error" printed by `rtlq analyze`.
7. **Ensemble.** The two representations are combined with a weighted geometric mean, and `w` is
   picked (0, 0.1, …, 1) for the lowest leave-one-out error:

```
T = exp( w·ln T_word + (1 − w)·ln T_sog )
```

8. **Result.** A JSON with the factors, the exponent, `w`, the errors before calibration, after
   calibration and leave-one-out, and the per-design predictions. `--embed` writes it into the
   technology file.

**When `rtlq analyze` uses it,** the delays of each class are multiplied by their factor before the
STA, both representations are timed, and their minimum periods are combined with `w`. The critical
paths are re-scaled the same way, so the worst path's slack equals the headline WNS.

With a dozen parameters instead of a black-box regressor (as in MasterRTL / RTL-Timer), 20–30
reference designs are enough, and every factor can be read physically (`mux 0.70`: synthesis builds
muxes 30 % faster than the raw cell sum). The built-in NanGate45 calibration was fitted on the 31
designs of `examples/bench` (14 % leave-one-out error); the ASAP7 one on 86 OpenROAD runs
(10.7 % from 10k cells up, [report](docs/benchmarks/asap7.md)).

### 3.7 Step 6: LLM reasoning layer

| Command | Flow |
|---|---|
| `rtlq analyze --llm` | The engine builds a context: a summary, the top-K paths as operator tables with `file:line`, and the line-numbered RTL with **comments removed** (a comment is not evidence, and a generated candidate could otherwise argue its own case); the system prompt marks the source as untrusted data. Claude answers against a JSON schema (structured output) with a verdict per path (real / false / multicycle), model caveats, **suggested RTL changes** (location, technique, expected gain, latency impact, before / after sketch; the tool never applies them) and quality issues. A false / multicycle verdict is only a **proposal**: it is rejected when its confidence is below 0.8, when it uses a wildcard, or when its signals are not that path's own start and end. The remaining ones are **quantified** by a what-if STA run on the same netlists, with the same calibration and on top of your own exceptions, and flagged when they cut the minimum period by more than 25%. They never change the estimate, the slack check (`--fail-on-violation`) or a ranking: the STA can measure what a false path would remove, not prove that it is false, so a human reviews them (`--llm-exceptions-out` writes them as an exceptions YAML) and passes the accepted ones with `--exceptions`. Any numeric adjustment from the caveats is capped at ±30% and also advisory. |
| `rtlq assess` | Writes the report, the paths, the tool's own timing verdict and the RTL into a bundle with a guide to reading them, and has an agent (Claude Code or Codex, read-only; or the API) assess the design: a rating, why the critical paths are long, and the RTL changes in priority order. Locations, path ids and the rating are checked against the tool's results; see section 6.8. |
| `rtlq context` | Exports the context as Markdown (`--with-prompt` adds the instructions and the answer schema) for use with any LLM or agent, without an API key; `rtlq analyze --llm-answer answer.json` reads the answer back through the same checks. |

All prompts live in [`rtlq/prompts/`](rtlq/prompts/) (system prompts, user prompts, JSON schemas)
and can be replaced through `RTLQ_PROMPTS_DIR`. See [`rtlq/prompts/README.md`](rtlq/prompts/README.md).
A diagram of the [review](docs/flow.md#7-llm-review-analyze---llm) is in the flow guide.

## 4. Installation

**Requirement:** Python ≥ 3.9. You do not need to install Yosys: the `yowasp-yosys` wheel (Yosys and
yosys-slang compiled to WebAssembly) is installed automatically. It is pinned to the tested release
line (0.71.x) because yosys-slang changes behaviour between releases; a weekly CI job runs the tests
against the newest release.

### Linux / macOS

```bash
git clone https://github.com/mrDonf/RTL_Quality.git
cd RTL_Quality
./install.sh                    # creates .venv, installs rtlq + the Claude SDK, warms up Yosys
source .venv/bin/activate
rtlq techs                      # check: lists the built-in technologies
```

Options of `install.sh` (the same apply to `install.ps1`): `NO_LLM=1` skips the Claude SDK, `DEV=1`
also installs pytest, `VENV=~/rtlq-venv` changes the venv directory, and `PYTHON=python3.11` picks the
interpreter. If the `python3-venv` package is missing (Debian/Ubuntu), the script creates the venv
without pip and uses the system pip. The first Yosys run needs 20–60 seconds to compile the
WebAssembly module; later runs use the cached build.

### Windows (PowerShell)

```powershell
git clone https://github.com/mrDonf/RTL_Quality.git
cd RTL_Quality
powershell -ExecutionPolicy Bypass -File install.ps1
.venv\Scripts\Activate.ps1
rtlq techs
```

### Manual install (any platform)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[llm]"         # drop [llm] if you do not need the LLM layer; add dev for the tests
```

### Optional components

| Component | Needed for | How to get it |
|---|---|---|
| `anthropic` SDK | `analyze --llm` | `pip install -e ".[llm]"` (the install scripts already do this) |
| Claude API key | `analyze --llm` | `export ANTHROPIC_API_KEY=...` |
| Claude Code CLI (`claude`) | `rtlq assess --agent claude` | [Claude Code](https://claude.com/claude-code), signed in |
| Codex CLI (`codex`) | `rtlq assess --agent codex` | OpenAI Codex CLI, signed in |
| Native Yosys | faster than the WASM build on very large designs | `export RTLQ_YOSYS=/usr/local/bin/yosys` (needs the slang plugin for `.sv`) |

### Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `RTLQ_CPUS` | `4` | Maximum number of CPUs (same as `--cpus`) |
| `RTLQ_YOSYS` | `yowasp-yosys` wheel | Path to a native Yosys |
| `RTLQ_TMPDIR` | `~/.cache/rtlq/tmp` (Linux/macOS) | Scratch directory. The WASM build cannot see the host `/tmp`, so sources located in `/tmp` are copied here automatically. |
| `RTLQ_PROMPTS_DIR` | packaged prompts | Directory with replacement prompts |
| `RTLQ_LLM_MODEL` | `claude-opus-5-5` | Claude model used by the LLM layer |
| `ANTHROPIC_API_KEY` | | Claude API key |
| `RTLQ_DEBUG` | | Print the full traceback on errors |

## 5. Quick start

These commands use the examples shipped with the repository:

```bash
# 1. A single Verilog file, 1 ns (1000 ps) clock, NanGate45, plus an HTML report
rtlq analyze examples/bench/alu32.v --clock 1000 --html alu32.html

# 2. A multi-file SystemVerilog design (package, struct, include) through a file list
rtlq analyze -f examples/sv_mac/mac.f --top mac_top --clock 1500

# 3. The same design on Sky130, with timing exceptions and a JSON report
rtlq analyze -f examples/sv_mac/mac.f --top mac_top --tech sky130hd \
     --exceptions examples/sv_mac/exceptions.yaml --json mac.json

# 4. Rank many RTL candidates (for example k versions generated by an LLM)
rtlq batch examples/bench --jobs 4 --csv ranking.csv

# 5. LLM review + suggested RTL changes (needs ANTHROPIC_API_KEY)
rtlq analyze examples/bench/ripple_add32.v --llm

# 6. AI assessment: is the design good, where to improve the RTL (Claude Code; --agent codex for Codex)
rtlq assess -f examples/sv_mac/mac.f --top mac_top --tech asap7 --clock 600 --lang en

# 7. ASAP7 (calibrated on OpenROAD), the 20 most critical endpoint bits written to a CSV
rtlq analyze -f examples/sv_mac/mac.f --top mac_top --tech asap7 --critical-paths 20 --paths-out top20.csv
```

## 6. Usage

### 6.1 Commands

| Command | Purpose |
|---|---|
| `rtlq analyze` | Estimate the critical path of one design (main command) |
| `rtlq batch` | Analyse and rank many designs in parallel (one file per design) |
| `rtlq assess` | Analyse, then have an AI agent (Claude Code, Codex, Claude API or any LLM) assess the design from the report and the RTL and say where to improve it |
| `rtlq opcost` | Operator delay costs in FO4 for RTL generation: the timing card (JSON) or prompt block with the logic budget per stage for a clock, technology and corner, and the check of an LLM's timing plan |
| `rtlq context` | Export Markdown context / prompt for an LLM |
| `rtlq techgen` | Build a technology file (cell delays) from a Liberty `.lib` |
| `rtlq calibrate` | Calibrate the model against your synthesis results |
| `rtlq techs` | List the built-in technologies |

`rtlq <command> -h` shows every option.

### 6.2 `rtlq analyze`

```bash
rtlq analyze [files...] [-f list.f] [--top TOP] [--tech nangate45|sky130hd|asap7|unit|file.yaml]
             [--clock PS] [--html out.html] [--json out.json] [--llm] ...
```

| Group | Option | Meaning |
|---|---|---|
| Sources | `files...`, `-f/--filelist` | RTL files or simulator file lists (see [file lists](#file-lists)) |
| | `--top` | Top module (auto-detected by default) |
| | `-D NAME[=VAL]`, `-I DIR` | Defines and include directories |
| | `-y DIR`, `--libext .v` | Library directories searched for modules that are not defined |
| | `--frontend auto\|slang\|verilog` | `auto` selects slang when `.sv` files are present |
| | `--ignore-unknown-modules` | Treat modules without source (IP, macros) as black boxes: rtlq generates the stubs (port directions and widths inferred from connectivity) |
| | `--blackbox-setup PS`, `--blackbox-clk-to-out PS` | Timing of black-box inputs / outputs (default: flip-flop setup / clk→Q) |
| Technology | `--tech` | Built-in technology name or path to a YAML file |
| | `--gate nand2=18` | Override one cell delay (ps) |
| | `--arch adder=ripple` | Override an architecture assumption (`adder=prefix\|ripple`, `multiplier=booth\|array`, ...) |
| | `--calib calib.json` | Use a calibration other than the one embedded in the technology file |
| Constraints | `--clock PS`, `--clock NAME=PS` | Clock period (ps); `NAME=PS` sets one clock (repeatable: `--clock 1000 --clock clk_fast=400`) |
| | `--input-delay`, `--output-delay` | External delay at input/output ports (ps) |
| | `--ignore-io` | Time register-to-register paths only |
| Exceptions | `--false-path FROM:TO` | False path (signal patterns, see [6.4](#64-constraints-and-timing-exceptions)) |
| | `--multicycle FROM:TO:N` | N-cycle multicycle path |
| | `--disable PATTERN\|file.v:42` | Disable timing through cells or through one RTL line |
| | `--exceptions file.yaml` | The exceptions above, declared in YAML |
| Reports | `--top-k N` | Number of paths to print (default 5) |
| | `--critical-paths N` | Print the N most critical paths, **one per endpoint bit** (as `report_checks -group_path_count N -endpoint_path_count 1`), ranked by the slack of the final (calibrated) estimate |
| | `--paths-out FILE` | Write those paths to `.json`, `.csv` or text (default N = 20) |
| | `--path-details` | Add the operator steps (delay, arrival, `file:line`) of each path to the table |
| | `--all-bits` | One endpoint per bit instead of per signal |
| | `--modes word,sog` | Representations to use (both by default) |
| | `--show-sog` | Also print the SOG-model paths |
| | `--json`, `--html`, `--quiet` | Write JSON / HTML; suppress the text report |
| | `--fail-on-violation` | Exit code 1 when the worst slack over all clocks is < 0 (for CI) |
| LLM | `--llm` | Add a Claude review |
| | `--llm-model`, `--llm-effort low..max` | Model and reasoning effort |
| | `--no-llm-exceptions` | Do not run the what-if STA with the exceptions proposed by the LLM |
| | `--llm-exceptions-out f.yaml` | Write the proposed exceptions as an exceptions YAML for human review |
| | `--llm-max-impact PCT` | Flag proposals that cut the minimum period by more than PCT % (default 25) |
| | `--llm-keep-comments` | Send RTL comments to the LLM (removed by default) |
| Resources | `--cpus N` | Maximum number of CPUs (default 4) |

#### File lists

`-f list.f` reads the usual simulator syntax (VCS, Xcelium, Questa, Verilator):

```text
/* block comments, // and # comments at the start of a token */
-f common.f  -F ip/ip.f  -fx.f   # nested lists (separate or attached argument)
-I include   -Iinclude  +incdir+inc1+inc2
-D WIDTH=8   -DDEPTH=4  +define+FAST+MODE=2
-v lib/cells.v                   # library file
-y lib/ +libext+.v+.sv           # library directory
-top core                        # used when --top is not given
"rtl/my file.v"                  # quotes for paths with spaces
$PROJ/rtl/core.v  ${PROJ}/x.v  $(PROJ)/y.v   # environment variables
```

Relative paths are resolved against the file list's directory, then the current directory. Simulator
options that do not matter for timing (`-timescale`, `-sv`, `-l log`, ...) are skipped with a note.

### 6.3 Reading the report

```text
rtlq 0.1.0 - synthesis-free RTL timing estimate
=====================================================================================
 Design      : alu32   (alu32.v)
 Technology  : nangate45   clock period 1,000 ps
-------------------------------------------------------------------------------------
 Critical path (min clock period) : 726 ps   ->  Fmax ~ 1,378 MHz   [calibrated ensemble]
 Expected error (leave-one-out)   : +/-14% (MAPE on the calibration set)
 Slack @ 1,000 ps                 : +274 ps
 Representations (cross-check)    : word-level 773 ps | bit-level SOG 696 ps   (agreement: good)
 Critical endpoint                : rb[0] -> zero   data path 538 ps, 15 gate levels
 Endpoints                        : 134 (0 violating, TNS 0 ps)   clocks: clk
 Inventory                        : 101 FF bits
-------------------------------------------------------------------------------------
 Top 1 critical paths (word-level operator model, one per endpoint signal)
 #1  rb[0] (reg) -> zero (reg)   arrival 735 ps  required 962 ps  slack +227 ps   [15 gate levels, 4 operators]
       delay  arrival  operator / arc                     RTL                to
         197      197  launch: reg rb
         271      468  sshr 32b by 5b (5 mux levels)      alu32.v:15         ~sshr@alu32.v:15[1]
          96      564  pmux 10-way x32b (AND-OR)          alu32.v:14         res[1]
         171      735  logic_not x32                      alu32.v:19         ~zero.next
          38      773  setup / output delay
```

* **Critical path (min clock period):** the smallest period the design meets. This is the main
  result, after calibration and the ensemble.
* **Expected error:** leave-one-out error of the calibration; use it as a practical confidence band.
* **Representations:** the value of each representation on its own. If `agreement` is `poor`,
  review the design.
* **Inventory:** flip-flop bits, and latches, memories, multipliers and dividers when there are any.
* **Path table:** each row is one operator on the critical path, with its delay, the cumulative
  arrival, the `file:line` location and the driven signal. A `~` marks an internal net created by
  the front-end. The table is on the scale of the word-level model (773 ps here); the headline is
  the calibrated ensemble (726 ps), so the two differ by the calibration.
* **JSON (`--json`):** `estimate` (minimum period, Fmax, worst slack / TNS / violating endpoints,
  `clocks` with the period, minimum period, Fmax and slack of each clock, `untimed_endpoints`,
  critical start/endpoint, expected error) and `results.<word|sog>` (`paths[]` with `steps[]`,
  `endpoint_groups`, `clocks`, `line_slack` as `file → line → [slack, arrival]`, `cdc_paths`, `loops`,
  `warnings`, run times). Slack, TNS and the violation count of `estimate` all come from the same
  (calibrated) model, each endpoint against the period of its own clock.
* **Warnings to read first:** endpoints that are not timed because they are only reached across
  clock domains (also flagged in the report header), gated / divided clocks, black boxes, and
  unknown modules.
* **HTML (`--html`):** the RTL source coloured by per-line slack, with the path tables; open it in a
  browser.

### 6.4 Constraints and timing exceptions

```yaml
# exceptions.yaml  (rtlq analyze ... --exceptions exceptions.yaml)
false_paths:
  - {from: "cfg_*", to: "*"}              # quasi-static configuration registers
  - {from: "{mode_q,test_q}", to: "acc[31:16]"}
multicycle:
  - {from: "div_a*", to: "div_q*", cycles: 4}
disable:
  - "dbg_unit.v:120"                       # ignore timing through logic generated by this line
```

**Signal patterns** match the register / port name (`acc`) or one bit (`acc[3]`):

| Pattern | Matches |
|---|---|
| `acc`, `u_core.acc` | every bit of the signal |
| `acc[3]` | bit 3 only (square brackets are bit selects, not character classes) |
| `acc[15:8]` | bits 8 to 15 |
| `*`, `?` | any string, one character (`u_*.acc[*]`) |
| `{a,b}`, `a\|b` | alternatives; YAML also accepts a list: `from: [a, b]` |

All rules apply together, whatever their order: a false path removes the pair it names even when
another rule covers the same endpoint, and a multicycle rule only relaxes the pairs that are not
false paths (`-from` and `-to` beats `-from` beats `-to`, as in SDC).

**Multiple clocks:** give each clock its period with `--clock NAME=PS` or in the technology file
(`constraints.clocks: {clk_a: 800, clk_b: 2000}`); the clock name is the root clock net (after
gating). The report then shows the minimum period, Fmax and slack of every clock, and the headline
slack is the worst over all clocks, each against its own period. Paths between two asynchronous
clocks are listed in the CDC section and are not timed.

### 6.5 Technologies and cell delays

| Technology | Source | Calibration |
|---|---|---|
| `nangate45` (default) | NanGate FreePDK45 Open Cell Library, typical | fitted on 31 designs |
| `sky130hd` | SkyWater SKY130 `sky130_fd_sc_hd`, tt_025C_1v80 | factors reused from NanGate45 |
| `asap7` | ASAP7 7.5-track RVT, FF corner (the OpenROAD-flow-scripts default corner), cells the flow may not use excluded | fitted on 86 OpenROAD-flow-scripts runs after CTS + global route: 10.7 % leave-one-out error from 10k cells up ([report](docs/benchmarks/asap7.md)) |
| `unit` | Logical-effort-normalised delays (1.0 = FO4 inverter) | none |

**Using your own library:**

```bash
rtlq techgen --liberty my_stdcells_tt.lib --name mylib -o mylib.yaml   # cell delays at an FO3 load
# skip the cells your synthesis flow may not use (its DONT_USE list), e.g. the weak ASAP7 cells:
rtlq techgen --liberty asap7_merged.lib --name asap7 --dont-use "*x1p*_ASAP7* *xp*_ASAP7* SDF* ICG*" -o asap7.yaml
rtlq analyze design.v --tech mylib.yaml
```

Or write the YAML by hand. Missing keys fall back to the defaults, and `time_unit` can be `ps` or `ns`:

```yaml
name: mylib_tt
time_unit: ps
gates:            # inv buf nand2 nor2 and2 or2 xor2 xnor2 aoi21 oai21 mux2 mux2_sel fa_sum fa_carry
  inv: 15
  nand2: 20
  nor2: 26
  xor2: 45
  aoi21: 30
  oai21: 28
  mux2: 50
  fa_sum: 95
  fa_carry: 60
load:       {fanout_delay: 4.0, max_fanout: 8, buffer_branching: 4, separate_class: false}
wire:       {unit_ps: 0, fanout_model: sqrt, fanout_cap: 64, size_ref: 10000, size_exp: 0.5}   # interconnect, off at 0
sequential: {clk_to_q: 85, setup: 35, enable_mux: true, sync_reset_gate: true}
memory:     {style: auto, sram_min_bits: 4096, sram_access: 400, sram_setup: 100}   # auto | flops | sram
arch:       {adder: prefix, multiplier: booth, booth_min_width: 8, mux_chain: restructure}
constraints:
  clock_period: 1000
  input_delay: 0
  output_delay: 0
  io_paths: true
  clocks: {}      # per-clock periods, e.g. {clk_core: 800}
blackbox:         # instances of modules without a body (SRAM / IP macros, unknown modules)
  default: {setup: 40, clk_to_out: 90}         # default: sequential setup / clk_to_q
  sram_*:  {setup: 120, clk_to_out: 450}       # per module name (glob)
```

### 6.6 Calibrating to your flow

Section 3.6 explains what the calibration computes. To make your own:

1. **Pick 20–30 designs** that look like the ones you will analyse (sizes, kinds of logic). More
   designs, and more varied ones, give a more reliable leave-one-out error.
2. **Run your flow once on each** (synthesis, or synthesis + place and route) and record the
   register-to-register minimum period: `period − worst setup slack` over the register data pins.
   Use a clock target tight enough that the tools optimise for speed.
3. **Write the CSV and fit:**

```bash
# truth.csv: name,files,top,period_ps   (separate several files with ';'; paths relative to the CSV)
rtlq calibrate --truth truth.csv --tech mylib.yaml --cache cache.json -o calib.json --embed mylib.yaml
```

Optional CSV columns: `incdirs` and `defines` (`;`-separated, `NAME=VALUE`) for multi-file designs, and
`weight` (default 1) to emphasise the designs closest to the ones you will analyse.

4. **Read the output:** per representation, the error before calibration, after calibration and
   leave-one-out, the factor of every class and the chosen size exponent; then the ensemble weight
   and its leave-one-out error. A factor far from 1 points at a model the flow does differently;
   a design with a large leave-one-out error is unlike the others (look at its family).
5. **Use it:** `--embed` writes the calibration into the technology file, so every later
   `rtlq analyze --tech mylib.yaml` uses it and prints its leave-one-out error as the expected
   error. Without `--embed`, pass the JSON with `rtlq analyze --calib calib.json`.

* **Interconnect:** with `wire.unit_ps > 0` every net gets a wire delay
  `unit_ps * h(fanout) * (cells / size_ref) ^ size_exp`, `h` = sqrt or 1 + log2 of the fan-out
  (capped), `cells` = number of cells of the SOG netlist. Larger designs (longer average wires,
  more backend effects) get a larger share of interconnect delay. `load.separate_class: true`
  keeps the fan-out / buffer-tree delay in its own class (`load`).
* **Carry chains:** `arch.adder_ripple_frac` adds, to every variable adder, comparator and divider
  stage, a delay proportional to its width (class `carry`), because timing-driven synthesis does not
  build a full prefix tree for long chained arithmetic. The calibration fits its factor.
* **Cache:** `--cache cache.json` stores the path vectors of every design. Later runs only analyse
  the designs that are not in it yet, and re-fit in seconds when the truth values or the weights
  change (`--rebuild` starts over, `--no-loo` skips the leave-one-out evaluation).

### 6.7 LLM layer

```bash
export ANTHROPIC_API_KEY=sk-ant-...

# review: path verdicts, caveats, optimisations, quality issues; proposed exceptions are checked,
# measured by a what-if STA run and written for human review (they never change the estimate)
rtlq analyze design.v --exceptions mine.yaml --llm --llm-exceptions-out proposed.yaml --json review.json

# no API access: export a complete prompt for any LLM or agent, then read its JSON answer back
rtlq context design.v --with-prompt -o prompt.md
rtlq analyze design.v --llm-answer answer.json --html review.html
```

The review's **suggested RTL changes** are printed in the text and HTML reports and stored in the
JSON (`llm.review.optimizations`): the `file:line`, the technique, why it shortens the path, the
expected improvement, whether the latency changes, and a before / after sketch of the lines to
change. rtlq never edits the design; apply the suggestions you accept and run the analysis again to
measure them (or compare the two versions with `rtlq batch`).

### 6.8 AI assessment of a design (`rtlq assess`)

`rtlq assess` runs the analysis, then has an AI agent read the report **and** the RTL and answer three
questions: is this design good for its clock target, why are its critical paths long, and where and
how should the RTL change. The agent reads files and suggests changes; it does not edit anything.

```bash
rtlq assess -f rtl.f --top core --clock 1000 --tech asap7                 # Claude Code (default)
rtlq assess -f rtl.f --top core --clock 1000 --tech asap7 --agent codex   # OpenAI Codex
rtlq assess design.sv --clock 800 --agent api --lang vi                   # Claude API, answer in Vietnamese
rtlq assess design.sv --clock 800 --agent prompt                          # any other LLM: writes PROMPT.md ...
rtlq assess design.sv --clock 800 --answer answer.json                    # ... and reads its JSON answer back
rtlq assess -f rtl.f --top core --clock 1000 --quiet --fail-below acceptable   # quality gate in CI
```

**1. The bundle.** rtlq writes everything the assessor needs into one directory (`-o`, default
`rtlq_assess_<top>/`):

| File | Content |
|---|---|
| `TASK.md` | The role, a **guide to reading the rtlq report and the RTL**, and the task (from `rtlq/prompts/assess_*.md`) |
| `facts.json` | The tool's own verdict: timing status against the model error (`meets`, `meets_within_error`, `fails_within_error`, `fails`), how much shorter the critical path must get, the operators that dominate the worst path, how wide the critical region is (outlier or wall of registers), inventory, defines |
| `report.txt`, `paths.md` | The text report; the top paths as operator tables with a `path_id` and `file:line` |
| `critical_paths.txt` | The most critical endpoint bits (`--critical-paths`, default 100) |
| `suggestions.json` | The rule-based suggestions, for the agent to confirm, refine or reject |
| `rtl/` | The sources and their `` `include `` files, comments removed, line numbers unchanged (`--keep-comments` keeps them) |
| `answer_schema.json` | The JSON schema of the answer |

The guide tells the agent in what order to read the files, what every number of the report means
(word-model versus calibrated scale, gate levels, slack, expected error), how to follow a path into
the RTL and what to ask about each operator on it, which RTL structures make paths long and their
standard-cell remedies, how to estimate the gain of a change, what the model cannot see, and the
rubric of the rating.

**2. The agent.**

| `--agent` | Runs | Access |
|---|---|---|
| `claude` (default) | Claude Code: `claude -p` in the bundle, structured output | only the Read, Grep and Glob tools; no shell, no edits, no MCP servers |
| `codex` | OpenAI Codex: `codex exec` in the bundle, `--output-schema` | read-only sandbox |
| `api` | The Claude API (`ANTHROPIC_API_KEY`), the bundle inlined in the prompt | no file access |
| `prompt` | No call: `PROMPT.md` (the task and every file inlined) for any LLM or agent; `--answer` reads its JSON back | |

`--model`, `--effort` and `--timeout` (default 1800 s) are passed to the agent; `--lang` sets the
language of the text (`en`, `vi`, ... or a language name); identifiers and code stay as they are.
`RTLQ_CLAUDE_CMD` / `RTLQ_CODEX_CMD` point to another executable.

**3. The answer and its checks.** The agent answers with a rating (`good`, `acceptable`,
`needs_improvement`, `poor`) and its reason, a summary, strengths, the bottleneck analysis, the RTL
improvements in priority order (location, problem, technique, change, expected gain in percent of
the path, latency impact, risk, before / after sketch), path verdicts, model caveats, quality issues
and next steps. rtlq then checks it like every LLM output:

* every `file:line` must exist in the design, otherwise the finding is discarded (and listed);
* a gain above 60 % of a path without a new register is marked optimistic;
* a rating that contradicts the timing status (`good` while failing) is flagged;
* false / multicycle verdicts go through the checks and the what-if STA of the review
  (section 3.7): they stay proposals and never change the estimate.

The result is `assessment.md` (the report for the designer), `assessment.json`, the raw answer, a
summary on the console, and `assessment` in `--json`. `--fail-below RATING` returns exit code 1
when the rating is worse, for a quality gate.

### 6.9 Using rtlq in an LLM RTL-generation pipeline

**Before generation: an operator budget.** `rtlq opcost` gives the LLM the delay of 37 RTL operators
in FO4 at any width from 4 to 64 bits (measured at 18 widths, plus a four-term formula), measured by
synthesis on NanGate45, Sky130 HD and ASAP7 and scaled to 28 corners, and the logic budget of one
register-to-register stage at the target clock, so that it plans balanced stages instead of one long
critical path. The LLM answers with a *timing plan* (the operators on the longest path of every
stage), which is checked before the RTL is written:

```bash
rtlq opcost --format card --clock 1000 --tech asap7 --corner rvt_tt --compact > card.json  # agent input (3.4 KB JSON)
rtlq opcost --clock 1000 --tech asap7 > budget.md     # the same as a Markdown prompt block
rtlq opcost --check plan.json --corner rvt_tt         # stage costs against the budget; exit 1 if over
rtlq opcost --format corners                          # unit, register overhead, operator delays (ps), Fmax per corner
```

`--clock` is the target clock period in ps (1000 = 1 GHz); it turns into the logic budget of one stage
in units of the chosen technology and corner.

The table, the measurement method, the rules for adding operators up and the accuracy (timing plans
predict the reference minimum period within 8.6 % on average on the nominal corners and 10.2 % on
six extreme corners; the timing engine agrees with OpenSTA within 1 %) are in
**[docs/op_costs.md](docs/op_costs.md)**; the parameters of all 28 corners in
**[docs/op_costs_corners.md](docs/op_costs_corners.md)**; a self-contained specification of
`op_costs.json` for other RTL-generation flows (every field, the rules, a reference implementation
in standard-library Python, test vectors) in **[docs/op_costs_json.md](docs/op_costs_json.md)**.

**After generation: check and rank the RTL.**

```bash
# quality gate in CI: fail unless the design reaches 500 MHz
rtlq analyze -f rtl.f --top core --clock 2000 --quiet --json timing.json --fail-on-violation

# pick the best of k LLM-generated candidates
rtlq batch candidates/ --clock 2000 --csv rank.csv
```

From Python:

```python
from rtlq.analyze import analyze_design
from rtlq.tech import Tech

rep = analyze_design(["design.v"], Tech.load("nangate45"), top="my_top")
print(rep.estimate["nominal_min_period_ps"], rep.estimate["critical_endpoint"])
```

## 7. Measured accuracy

rtlq was measured against real synthesis. The measurement flows (reference synthesis scripts, Vivado
runs and their raw results) were run separately and are **not part of this repository**, which only
contains the engine and the AI prompts. This section summarises what was run and what was measured;
**[docs/benchmarks/](docs/benchmarks/README.md)** describes the method step by step (how the
reference minimum period is defined, how endpoints are matched, every metric) and gives the
complete results: [NanGate45 / Sky130 / Vivado](docs/benchmarks/nangate45.md) (per-design table)
and [ASAP7 / OpenROAD](docs/benchmarks/asap7.md).

### 7.1 What was run

| Measurement | Reference ("ground truth") | Designs |
|---|---|---|
| **A. ASIC benchmarks** | Yosys `synth -booth` (Kogge-Stone carry logic), delay-oriented ABC mapping onto the cell library (`strash; balance; dch -f; map -D; topo; buffer -p; upsize; dnsize`), followed by an NLDM STA (delay/slew from the actual load, worst of rise/fall, DRV fixing with buffer trees when `max_capacitance` is exceeded). Libraries: NanGate45 typical and Sky130 HD tt_025C_1v80. | The 31 designs of `examples/bench`: adders, multipliers, MAC, divider, ALU, FSM, shifters, muxes, CRC, popcount, sort, and typical LLM coding styles (`for` loops, if/else-if chains, hand-written ripple adders, ...) |
| **B. Real designs, held out** (not used for calibration) | Same ASIC flow as A, NanGate45 | DMA-350 ([mrDonf/DMA-Controller](https://github.com/mrDonf/DMA-Controller)), APB I2C ([mrDonf/I2C-Controller](https://github.com/mrDonf/I2C-Controller)), DDR4 controller ([mrDonf/DDR4-Memory-Controller](https://github.com/mrDonf/DDR4-Memory-Controller)), all written in SystemVerilog |
| **C. Independent cross-check** | Vivado 2022.2 on Virtex-7 `xc7vx485tffg1761-2`: out-of-context `synth_design`, 2 ns clock; minimum period = requirement − slack of the worst path | The 31 benchmarks + the 3 real designs (register-to-register paths only) |
| **D. Full ASIC flow** | OpenROAD-flow-scripts on ASAP7 (RVT, FF corner): synthesis, placement, CTS, global and detailed route; minimum period after CTS + global route, per-pin setup slack for the critical-path comparison | 86 designs (generated families, ORFS designs, public cores, the 31 benchmarks) for the ASAP7 calibration; I2C and DMA-350 held out |

Metrics: Pearson R and Spearman ρ between predicted and reference periods; MAPE; per-endpoint
arrival correlation (as in RTL-Timer); the rank of the reference critical endpoint in rtlq's
ordering; run time. Calibration is evaluated with **leave-one-out** (fit on N−1 designs, predict the
remaining one).

### 7.2 A. ASIC benchmarks (31 designs)

| Setting | Pearson R | Spearman ρ | MAPE |
|---|---:|---:|---:|
| NanGate45, raw model (uncalibrated), WORD | 0.968 | 0.898 | 21.8% |
| NanGate45, calibrated, **leave-one-out**, ensemble | **0.987** | – | **14.1%** |
| Sky130 HD, NanGate45 factors reused unchanged (technology transfer) | 0.860 | 0.748 | 21.3% |

At endpoint level, the mean arrival correlation is R ≈ 0.99. The reference critical endpoint is
rtlq's top-ranked endpoint in 97% of the designs and is within rtlq's top 2 in 100% of them.

### 7.3 B. Real designs, held out (ASIC reference, NanGate45)

| Design | Size after synthesis | Reference | rtlq | Error | Endpoint correlation | Rank of the reference critical endpoint in rtlq | rtlq time | Synthesis + STA | Speed-up |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| DMA-350 | 102k cells | 3.62 ns | 3.94 ns | +8.7% | 0.90 | 3 | 26.5 s | 177 s | 6.7× |
| I2C | 10.6k cells | 1.06 ns | 1.15 ns | +8.4% | 0.89 | 3 | 2.6 s | 18 s | 6.9× |
| DDR4 | 462k cells | 5.98 ns | 6.62 ns | +10.7% | 0.997 | 6 | 34.1 s | 660 s | 19.4× |

On all three designs rtlq estimates 8–11% above the reference, so it errs on the pessimistic side.

### 7.4 C. Cross-check against Vivado / Virtex-7 (34 designs)

The engine still runs its **ASIC models** (NanGate45). Vivado serves only as an independent, real
synthesis run, to check whether rtlq ranks designs correctly and finds the right critical region.
Because the technologies differ, only relative quantities are compared:

| Metric | Result |
|---|---|
| Correlation of minimum periods across designs | Pearson R = 0.966, Spearman ρ = 0.86 |
| Mean per-endpoint arrival correlation | 0.94 |
| Vivado's critical endpoint within rtlq's top 1 / top 5 | 84% / 97% of the designs |
| One linear ASIC→Virtex-7 map fitted on the benchmarks, applied to the 3 real designs | MAPE 13.5% |
| Run time for all 34 designs | rtlq 139 s, Vivado synthesis 3,778 s |

On the 3 real designs: DMA-350 matches Vivado's top-1 critical endpoint, I2C finds it in the top 5,
and DDR4 has an endpoint correlation of 0.98 but a different critical endpoint (rtlq's
`u_sched.act_block_s_q` versus Vivado's `act_timer_q`). The linear map exists only in the
measurement scripts and is not part of the engine.

### 7.5 D. ASAP7 against OpenROAD (86 designs, 2 held out)

Reference: OpenROAD-flow-scripts on ASAP7 (RVT, FF corner), register-to-register minimum period
after CTS + global route. The calibration (section 3.6) was fitted on 86 designs: generated
families at several sizes, the 6 ORFS designs, 11 widely used public cores (cv32e40p, biriscv,
Rocket, OpenCores cores, SHA-256/512, an AXI crossbar) and the 31 benchmarks.

| Leave-one-out | Designs | MAPE | Bias |
|---|---:|---:|---:|
| Designs of 10k cells and more | 52 | **10.7%** | +1.7% |
| Real-world cores (ORFS + public) | 17 | 13.6% | +5.9% |
| All designs | 86 | 14.6% | +4.5% |
| Without calibration (word / SOG model) | 86 | 26.9% / 27.1% | |

| Held out | rtlq | ORFS after synthesis | after CTS + global route | after detailed route | rtlq time / ORFS time |
|---|---:|---:|---:|---:|---:|
| APB I2C (13k cells) | 637 ps | 559 ps (+14%) | 490 ps (+30%) | 483 ps (+32%) | 3 s / 14 min |
| DMA-350 (108k cells) | 2376 ps | 2720 ps (−13%) | 2240 ps (+6%) | 2209 ps (+8%) | 29 s / 1.9 h |

Top-20 critical registers shared with ORFS after detailed route: 65% (I2C) and 90% (DMA-350); the
ORFS worst register is rtlq's #1 (I2C) and #2 (DMA-350, #1 when the identical channel instances are
grouped). Errors by size and design family, the fitted factors, the critical-path comparison with
Vivado and the known weak spots (parallel CRC, ChaCha rounds) are in
**[docs/benchmarks/asap7.md](docs/benchmarks/asap7.md)**.

### 7.6 Improvements driven by the measurements

Analysing the discrepancies on the 3 real designs led to model improvements, all at the ASIC
standard-cell level: inverter absorption through De Morgan (including the absorption law in the
inverted domain), per-bit reduction of muxes with constant inputs (the `found`-flag loop pattern),
modelling constant-data shifts as decoders, dropping redundant `case` default branches, FSM
optimisation, `$bwmux` support, and naming registers after their declarations. Together these
reduced the error on DMA-350 / I2C / DDR4 from **+16% / +31% / +31%** to **+9% / +8% / +11%**.

### 7.7 Installation testing

A clean install with `install.sh` on Ubuntu 24.04 / Python 3.12 takes about 25 seconds. All tests
pass there and the results match
Windows. The repository CI runs the tests on Ubuntu (Python 3.9 and 3.12) and on Windows (Python 3.12).

## 8. Limitations

* This is a **pre-synthesis estimate**. There is no general Boolean optimisation (for example, the
  signed comparison `s > 32767` is split by the front-end into a subtraction and a sign check,
  while synthesis reduces it to 2 bits), and there is no real placement or routing, so wire delay is
  modelled only through fan-out.
* The tool does not know the real system constraints (input/output delays, functional false paths).
  Declare exceptions or use `--llm`.
* Clocks are ideal: gated clocks are timed in the domain of their root clock, but clock-gating
  enable checks and clock-tree insertion delay are not analysed; a flip-flop-divided clock is timed
  over one source-clock cycle (conservative). Latches are treated as flip-flops (with a warning).
* Black boxes are timed at their boundary only (setup at the inputs, clock-to-output at the
  outputs); combinational paths through a macro are not modelled. With `--ignore-unknown-modules`
  the port directions of an unknown module are inferred from connectivity (a port the parent drives
  is an input); `.*` connections to unknown modules cannot be inferred and need a stub.
* The bundled calibration was fitted on the public benchmark set against an open-source reference
  flow. With a commercial flow or library, run `rtlq calibrate` on about 20 of your own designs.
* Suggested RTL changes come from the LLM and are not checked for functional equivalence: rtlq does
  not apply them. Verify a change with your usual simulation or equivalence flow before keeping it.
* LLM-proposed false / multicycle paths cannot be proven by the tool (functional false paths need
  sequential reasoning about the whole design); they stay advisory. They apply to the pair of
  signals of the reported path, not to that single path through the logic.

## 9. Source layout

```
RTL_Quality/
├── rtlq/                    # engine + LLM layer (Python package)
│   ├── cli.py               # command-line interface, file-list reader
│   ├── yosys.py             # Yosys front-end (WASM or native), shared word/SOG script
│   ├── netlist.py           # JSON netlist reader, signal names, file:line locations
│   ├── builder.py           # ASIC operator delay models, timing-graph construction
│   ├── graph.py             # timing-graph data structures, delay classes
│   ├── sta.py               # STA, Huffman trees, exceptions, loop detection
│   ├── analyze.py           # orchestration, top-K paths, per-line slack, ensemble
│   ├── calibrate.py         # per-class calibration, leave-one-out
│   ├── tech.py              # technology description and defaults
│   ├── liberty.py           # Liberty reader, NLDM tables, techgen
│   ├── report.py            # text / HTML reports
│   ├── advise.py            # rule-based RTL change suggestions from the critical paths (no LLM)
│   ├── llm.py               # review, suggested RTL changes, context export (Claude or any LLM)
│   ├── assess.py            # `rtlq assess`: bundle, tool facts, Claude Code / Codex / API agents, checks
│   ├── opcost.py            # `rtlq opcost`: operator costs in FO4, stage budget, timing-plan check
│   ├── cpu.py               # CPU budget (affinity + thread limits)
│   ├── prompts/             # AI prompts: system/user prompts, JSON schemas
│   └── tech/                # nangate45.yaml, sky130hd.yaml, asap7.yaml, unit.yaml
├── docs/
│   ├── flow.md              # how the tool works, step by step, with diagrams
│   ├── op_costs.md          # operator delay costs in FO4 for RTL generation: method, table, accuracy
│   ├── op_costs_corners.md  # their parameters (unit, registers, delays in ps, Fmax) at the 28 corners
│   ├── op_costs_json.md     # specification of op_costs.json for any flow: fields, rules, reference code, test vectors
│   ├── benchmarks/          # how rtlq was evaluated: method (README.md), results against
│   │                        #   OpenROAD / ASAP7 (asap7.md), NanGate45 / Sky130 / Vivado (nangate45.md)
│   ├── img/                 # black-and-white flow diagrams (SVG)
│   └── make_diagrams.py     # regenerates the diagrams
├── examples/
│   ├── bench/               # 31 benchmark designs (generated by make_bench.py)
│   ├── sv_mac/              # multi-file SystemVerilog example + file list + exceptions
│   └── timing_plan/         # timing plans of a 32-bit MAC for `rtlq opcost --check`
├── tests/                   # pytest (engine, front-end, calibration, offline LLM with canned responses)
├── install.sh / install.ps1 # one-command installers (Linux/macOS, Windows)
└── pyproject.toml
```

## 10. Development and testing

```bash
DEV=1 ./install.sh                 # or: pip install -e ".[dev,llm]"
pytest -q                          # engine, front-end, SystemVerilog, exceptions, offline LLM tests
python examples/make_bench.py      # regenerate the benchmark set
```

The LLM-layer tests replace the Claude call with canned responses, so they run without network
access or an API key. Release notes: [CHANGELOG.md](CHANGELOG.md).

## 11. References

1. W. Fang et al., **MasterRTL: A Pre-Synthesis PPA Estimation Framework for Any RTL Design**, ICCAD 2023 /
   IEEE TCAD 2025: SOG representation, explicit critical-path modelling. [arXiv:2311.08441](https://arxiv.org/abs/2311.08441)
2. W. Fang et al., **Annotating Slack Directly on Your Verilog: Fine-Grained RTL Timing Evaluation for Early
   Optimization (RTL-Timer)**, DAC 2024: per-endpoint arrival, multi-representation ensemble, slack
   annotation on RTL. [arXiv:2403.18453](https://arxiv.org/abs/2403.18453)
3. Z. Guo, W. Fang et al., **RTL-Sequencer: Towards Scalable RTL Timing Prediction with the Sequence-based
   Paradigm**, DAC 2026. [arXiv:2607.15830](https://arxiv.org/abs/2607.15830)
4. C. Xu, C. Kjellqvist, L. W. Wills, **SNS's not a Synthesizer: A Deep-Learning-Based Synthesis Predictor**,
   ISCA 2022: path-based modelling. [PDF](https://users.cs.duke.edu/~lkw34/papers/xu-sns-isca2022.pdf)
5. A. Abdollahi et al., **TimingLLM: A Two-Stage Retrieval-Augmented Framework for Pre-Synthesis Timing Prediction
   from Verilog**, 2026: path-level LLM reasoning. [arXiv:2604.23602](https://arxiv.org/abs/2604.23602)
6. **VeriLoC: Line-of-Code Level Prediction of Hardware Design Quality from Verilog Code**, 2025.
   [arXiv:2506.07239](https://arxiv.org/abs/2506.07239)
7. **The Graph's Apprentice: Teaching an LLM Low-Level Knowledge for Circuit Quality Estimation**, IJCAI 2025.
   [PDF](https://www.ijcai.org/proceedings/2025/1033.pdf)
8. X. Yao et al., **RTLRewriter: Methodologies for Large Models aided RTL Code Optimization**, ICCAD 2024:
   LLM-driven RTL optimisation. [arXiv:2409.11414](https://arxiv.org/abs/2409.11414)
9. K. Thorat et al., **VeriPPA / LLM-VeriPPA: PPA-aware Verilog generation with LLMs**.
   [arXiv:2312.01022](https://arxiv.org/abs/2312.01022), [arXiv:2510.15899](https://arxiv.org/abs/2510.15899)
10. **Rethinking LLM-Based RTL Code Optimization Via Timing Logic Metamorphosis**, 2025.
    [arXiv:2507.16808](https://arxiv.org/abs/2507.16808)
11. I. Sutherland, R. Sproull, D. Harris, *Logical Effort: Designing Fast CMOS Circuits*, 1999: load/fan-out model.
12. P. Kogge, H. Stone, 1973; R. Brent, H. T. Kung, *A Regular Layout for Parallel Adders*, 1982: prefix adders.
13. C. Wallace, 1964; L. Dadda, *Some Schemes for Parallel Multipliers*, 1965: CSA compression trees.
14. C. Wolf, *Yosys Open SYnthesis Suite*; M. Povišer et al., *yosys-slang*; YoWASP.

---

The cell delays of `nangate45` and `sky130hd` were extracted from the NanGate FreePDK45 Open Cell
Library and the SkyWater SKY130 PDK (`sky130_fd_sc_hd`); those libraries remain the property of
their respective owners.
© 2026 the rtlq authors. All rights reserved.
