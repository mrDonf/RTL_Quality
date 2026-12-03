# Background and related work

Notes behind the design of `rtlphys`. The question is the same as in `rtlq` (how fast can this
RTL run?), but at nodes below 10 nm the wire is no longer a small correction on top of
gate delay, so `rtlphys` places a netlist and measures the wires instead of modelling them.

## 1. Why wires must be measured below 10 nm

* Wire resistance per micron grows quickly as pitch shrinks (narrower, thinner wires, barrier
  layers, surface scattering), while gate delay keeps improving slowly. At 7 nm the lower metal
  layers have resistance in the tens of ohms per micron (ASAP7 M2: about 30 Ω/µm in the ORFS RC
  set), so a 50 µm net costs as much as several gates.
* Wire load models (a fanout -> capacitance table) predict the *average* net but not the long net
  on the critical path, and timing is decided by the long one ([Srinivas & Najm, SLIP 2000](https://www.eecg.utoronto.ca/~najm/papers/slip00-srinivas.pdf);
  [Kahng et al., UCSD](https://vlsicad.ucsd.edu/Publications/Conferences/124/c124.pdf)).
* Pre-placement net-length prediction remains an open problem: without placement there is no
  individual net length ([Net2 / pre-placement prediction, NSF PAR](https://par.nsf.gov/servlets/purl/10441764)).
  A real (fast) placement removes the guess.

## 2. Commercial references

### Synopsys RTL Architect
From the two Synopsys white papers ([Simply Better RTL, 2020](https://www.synopsys.com/content/dam/synopsys/implementation&signoff/technical-papers/rtl-architect-wp.pdf);
[Parallel RTL Exploration, 2021](https://www.synopsys.com/content/dam/synopsys/implementation&signoff/technical-papers/rtl-architect-shift-left-wp.pdf)):

| RTL Architect feature | What it does | `rtlphys` counterpart |
|---|---|---|
| Predictive Engine on the Fusion data model | "predictive gate models" from the synthesis engine; 3-5x faster than synthesis + implementation | pseudo netlist: Yosys elaboration + 1:1 binding to real cells, no logic optimisation |
| Automatic floorplan | die from cell area, default aspect ratio 1:1 and utilisation 60 %; IOs, cells and macros placed timing- and congestion-driven | `initialize_floorplan` with util 0.6 / AR 1, IO pins re-placed after a first global placement |
| Placement + global route | congestion from the global router (GRC overflow) | DREAMPlace placement + RUDY maps; optional FastRoute (`--grt`) |
| Signoff engines (PrimeTime, StarRC) | timing with extracted parasitics | OpenSTA with placement (or global-route) parasitics |
| Cross-probing | congestion hotspot cells and timing paths traced to RTL lines | every cell keeps its RTL `file:line`; paths and hotspot cells are reported per line |
| Logic- vs floorplan-induced congestion | tells the designer whether to change RTL or floorplan | `kind` in the congestion report (global demand vs local hotspots) |
| Parallel RTL Exploration | sweeps of utilisation, aspect ratio, Vth, frequency, RTL versions; QoR comparison table | `rtlphys sweep --utils ... --ars ...` |
| Module timing view | WNS per module, timing path flows through hierarchy | RTL-line table on critical paths (hierarchy is flattened) |

### Cadence RTL Design Studio (formerly Joules RTL Design Studio)
Same idea on Genus/Innovus/Joules engines: early PPA and congestion with a hotspot viewer and
HDL cross-probing, timing path debug; vendor claims 5x faster than a production physical
synthesis flow ([datasheet](https://www.cadence.com/en_US/home/resources/datasheets/cadence-rtl-design-studio-ds.html)).

Both tools share the recipe `rtlphys` follows: a fast but *real* gate netlist, a real
placement, real STA with wire parasitics, and everything mapped back to RTL lines.

## 3. Academic work

### RTL-stage PPA prediction (no placement)
* **MasterRTL** (Fang et al., ICCAD 2023, [arXiv 2311.08441](https://arxiv.org/abs/2311.08441)):
  bit-level "simple operator graph" (SOG) + ML models for timing, power, area; an extension
  predicts post-placement PPA. `rtlq` (the parent project) builds the same SOG/word graphs.
* **RTL-Timer** (Fang et al., DAC 2024, [arXiv 2403.18453](https://arxiv.org/abs/2403.18453)):
  per-bit endpoint arrival time from several RTL representations, slack annotated on Verilog.
* **SNS** (Xu et al., ISCA 2022): transformer over RTL paths to predict synthesis PPA.
* **VeriLoC** ([arXiv 2506.07239](https://arxiv.org/abs/2506.07239)): LLM embeddings of RTL
  predict timing and congestion per line of code.
* **TimingLLM** ([arXiv 2604.23602](https://arxiv.org/abs/2604.23602)): retrieval-augmented
  pre-synthesis timing; notes that MasterRTL / RTL-Timer need re-training per library.

These models are fast but learn the library and the flow; changing node or floorplan means new
training data. `rtlphys` instead runs the physics (cell library + placement + RC) directly, so a
new node is a new platform file, not a new model.

### Netlist / placement-stage timing and congestion
* **PreRoutGNN** (AAAI 2024, [arXiv 2403.00012](https://arxiv.org/abs/2403.00012)),
  **TimingPredict** (DAC 2022), **E2ESlack** ([arXiv 2501.07564](https://arxiv.org/abs/2501.07564)):
  GNN prediction of pre-routing slack.
* **RUDY** (Spindler & Johannes, DATE 2007): rectangular uniform wire density, the standard
  fast routing-demand estimate from net bounding boxes; also the base of DREAMPlace's
  routability mode ([DREAMPlace congestion, DATE 2021](https://webarchive.lib.cuhk.edu.hk/20221209070306mp_/http:/www.cse.cuhk.edu.hk/~byu/papers/C112-DATE2021-DREAMPlace-Cong.pdf);
  RUDY/PinRUDY as congestion features, [DAC 2023](https://www.cse.cuhk.edu.hk/~byu/papers/C165-DAC2023-CongPred.pdf)).
* **CongestionNet**, **CongViG**, **Lay-Net**, **VeriHGN** ([arXiv 2603.11075](https://arxiv.org/abs/2603.11075)):
  learned congestion from netlists or placements.
* Survey: [Shift-Left Techniques in EDA, arXiv 2509.14551](https://arxiv.org/abs/2509.14551).

### Placement engines
* **DREAMPlace** (Lin et al., DAC 2019 best paper; TCAD 2020): analytical placement written
  as a deep-learning training problem on PyTorch (ePlace electrostatics, Nesterov), with CPU and
  GPU kernels for wirelength, density, legalisation, detailed placement and RUDY.
* **DREAMPlace 4.0** ([TCAD 2023](https://www.cse.cuhk.edu.hk/~byu/papers/J92-TCAD2023-DREAMPlace4.pdf)):
  timing-driven placement with momentum net weighting (uses OpenTimer / HeteroSTA, not OpenSTA).
* **Efficient critical-path extraction for timing-driven placement** ([arXiv 2503.11674](https://arxiv.org/abs/2503.11674)).
* **OpenROAD**: RePlAce (`gpl`), OpenDP, RSZ (`repair_design`), FastRoute (`grt`), OpenSTA.

## 4. Design decisions in rtlphys

1. **Pseudo netlist instead of synthesis.** Yosys runs only its technology-independent passes
   (FSM extraction, datapath extraction `alumacc`, resource sharing, Booth multipliers, constant
   folding, width reduction) and lowers to 2-input gates that are bound 1:1 to real library
   cells. No ABC, no restructuring, no sizing. The netlist has more logic levels than a
   synthesised one (no AOI/OAI merging) but the right *structure* and size, and it places.
   `--map abc` runs a fast ABC mapping when a closer netlist is worth a few more seconds.
2. **Light electrical repair.** OpenROAD `repair_design` (buffering and sizing for slew, cap,
   fanout) after placement removes the unrealistic high-fanout delays that any synthesis +
   placement flow would fix, at low cost. No timing-driven optimisation (`repair_timing`).
3. **DREAMPlace for placement and congestion.** Global placement, legalisation and detailed
   placement on CPU (4 threads); RUDY horizontal/vertical utilisation maps computed with
   DREAMPlace's own kernel from the final cell positions, with routing capacity taken from the
   technology LEF tracks between the platform's min and max routing layers.
4. **OpenSTA for timing.** Placement parasitics (`estimate_parasitics -placement`, Steiner
   trees with per-layer RC) or global-route parasitics (`--wire grt`). The same placement is
   re-timed with zero wire RC, which separates the cell delay from the wire contribution per
   path and per clock.
5. **Cross-probing.** Each cell keeps the RTL `file:line` it came from; critical paths, wire
   impact and congestion hotspots are reported per RTL line.
6. **Budget.** At most 4 CPUs for every tool (shared rule of RTL_Quality).
