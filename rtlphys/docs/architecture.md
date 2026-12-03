# How rtlphys judges RTL quality without a synthesis run

Goal: tell an RTL designer, in minutes, how fast a block will run and whether it will route at a
sub-10 nm node, which RTL lines are responsible, and what to change, without running logic
synthesis and technology mapping for that node.

The answer is split into layers that each do what they are good at. Numbers only ever come
from the deterministic layers; the LLM explains, proposes and asks the tools to check.

```
                ┌──────────────────────────── 5. LLM agent (Claude) ─────────────────────────────┐
                │ reads result.json, reads RTL through tools, proposes RTL changes (before/after) │
                │ checks ideas: evaluate_rtl_change (patched copy → full rtlphys run),            │
                │ whatif_floorplan; answers in a JSON schema; never edits the user's files        │
                └───────────────▲───────────────────────────────────────────┬────────────────────┘
                                │ result.json, RTL excerpts                  │ tool calls
┌──────────── 4. Prediction ────┴──────────┐                     ┌─────────▼─────────┐
│ calibrated P = a·P_cell + b·P_wire per   │                     │ re-run the flow   │
│ netlist view, fitted on full-flow refs,  │◀────────────────────│ on variants       │
│ leave-one-out error reported             │                     └───────────────────┘
└──────────────▲───────────────────────────┘
               │ P_cell (zero wire RC), P_wire, paths, RUDY maps
┌──────────────┴─────────── 1-3. Deterministic physical estimate (minutes) ─────────────────────┐
│ 1 Yosys: RTL → bit-level operator graph (SOG/AIG/XAG/AIMG), no technology mapping;             │
│   each gate bound 1:1 to a standard cell (footprint, pin caps, NLDM tables); RTL file:line kept│
│ 2 OpenROAD floorplan (util/AR like RTL Architect's auto floorplan) → DREAMPlace global, legal, │
│   detailed placement → RUDY H/V demand with the LEF track capacity → hotspots per RTL line     │
│ 3 OpenROAD repair_design (slew/fanout targets of a synthesised netlist) → OpenSTA with         │
│   placement parasitics (Steiner, per-layer RC) and again with zero wire RC; SPEF + SDF export   │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
               ▲
┌──────────────┴──── 6. Scripts / automation ─────────────────────────────────────────────────────┐
│ rtlphys sweep (util × AR, like Parallel RTL Exploration) · rtlphys calibrate (add a reference   │
│ whenever a block does go through a full flow) · STA bundle for any timer · desktop app          │
└────────────────────────────────────────────────────────────────────────────────────────────────┘
```

## 1. Why a placed bit-level netlist and not a model of the RTL

Below 10 nm the wire is a large part of every path and depends on where the cells land: a
register on the far side of the block costs more than several gate levels. A table of
"fanout → capacitance" cannot see that; a placement can. The bit-level operator graph is the
cheapest netlist that can be placed: it has the right cells count and connectivity (every RTL
operator is already decomposed into bits), but none of the expensive synthesis steps
(restructuring, cut mapping, timing-driven sizing). Binding each gate to a real cell gives the
placer real footprints and the timer real delay tables.

Four views are available because they err differently (the RTL-Timer observation): SOG keeps
XOR and MUX as single gates and is the closest to a mapped netlist; AIG decomposes everything
into AND/INV and is the most pessimistic; XAG and AIMG lie between. Each view gets its own
calibration.

## 2. What the physical step measures

* per clock: minimum period with placement parasitics, and with zero wire RC on the same
  placement → the wire share of the period;
* per path: clock-to-Q + gate delays, RC delay of the nets, total wire impact (RC plus the
  extra gate delay caused by the wire load), logic levels, Manhattan span on the die;
* congestion: RUDY demand / track capacity per bin (H, V), pin density; overflow statistics;
  whether it is a global (utilisation/floorplan) or local (logic) problem; the RTL lines with
  the most cells in hot bins, and per hot bin the RTL lines inside it;
* optional FastRoute global routing (`--grt`) for real overflow numbers.

## 3. From measurement to prediction

The placed BOG netlist differs from the final netlist in systematic ways, so the prediction is
`P = a·P_cell + b·P_wire` with `a`, `b` per view and technology, fitted on blocks that went
through the complete flow (OpenROAD-flow-scripts here; any sign-off flow works). The fit
reports its leave-one-out error, which is the honest accuracy figure. Adding a reference is one
command (`rtlphys calibrate result.json=<period> --save`), so accuracy improves as a team uses it.
The same idea extends to a learned model on path features (levels, wire share, span, operator
mix) once there are enough references.

## 4. The LLM agent

The agent never produces a number. It receives the report, reads RTL through `read_rtl` /
`find_in_rtl`, inspects paths and hot bins, and answers in a fixed JSON schema: findings
(category, severity, RTL locations, evidence from the report) and suggestions (technique,
before/after sketch, expected effect, cost). With `--allow-runs` it can check an idea: the tool
copies the RTL, applies the change, re-runs the full rtlphys flow and returns the deltas
(predicted period, WNS/TNS, cells, congestion). Suggestions are marked checked or unchecked.
The same prompt and context can be exported for any other LLM or coding agent
(`rtlphys context`).

## 5. What it cannot know

False and multicycle paths (unless given in the SDC), clock tree skew (ideal clocks), macros
without LEF, and the gains of aggressive timing-driven optimisation beyond what the calibration
captures. The STA bundle (netlist + SPEF + SDF + SDC) lets a sign-off timer re-check the same
placement.
