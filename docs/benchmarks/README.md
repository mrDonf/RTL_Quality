# How rtlq was evaluated

rtlq estimates timing **before synthesis**. To know how far that estimate can be trusted, it was
compared with real implementation flows run on the same RTL. This folder describes those
comparisons and their results.

The reference flows (synthesis scripts, OpenROAD-flow-scripts configurations, Vivado projects), the
RTL of the third-party designs and the raw timing reports are **not part of this repository**: the
package contains only rtlq. The pages below say exactly how the references were produced and how
each number was computed, so that the results can be judged and the comparison repeated with your
own flow.

| Page | Reference flow | Designs | Main result |
|---|---|---|---|
| [asap7.md](asap7.md) | OpenROAD-flow-scripts on ASAP7: synthesis, placement, CTS, global and detailed route | 86 for the calibration + 2 held out | Leave-one-out MAPE 10.7 % on designs of 10k cells and more; held-out DMA-350 +6 %, I2C +30 % |
| [nangate45.md](nangate45.md) | Yosys + ABC timing-driven mapping and a Liberty (NLDM) STA, NanGate45 and Sky130 HD; Vivado as a cross-check | 31 benchmarks + 3 held out | Leave-one-out MAPE 14.1 %; held-out DMA-350, I2C, DDR4 +8 to +11 % |
| [asap7_designs.csv](asap7_designs.csv) | | Every ASAP7 design with its reference, rtlq estimate and run times | |
| [asap7_public_designs.md](asap7_public_designs.md) | | Sources and commits of the public cores | |

## 1. The comparison in four steps

**1. Reference run.** The design goes through the full flow at a clock tight enough that synthesis
and repair work on timing. From the timing reports the comparison keeps:

* the **minimum period**: clock period − worst setup slack over the register data pins
  (register-to-register paths; I/O is not constrained);
* the setup slack of **every register data pin** (endpoint), and the worst paths with their
  startpoints.

**2. rtlq run** on the same RTL, top module, defines and include directories. rtlq never sees the
reference:

```bash
rtlq analyze -f design.f --top <top> --tech asap7 --ignore-io --critical-paths 200 --json rtlq.json
```

`estimate.nominal_min_period_ps` in the JSON is the estimate of the minimum period (the value
printed as *Critical path (min clock period)*); `endpoint_bits` holds every register bit with its
slack, arrival and startpoint, from which the required period of each endpoint follows.

**3. Name matching.** Both sides name an endpoint after the RTL register bit (`u_ctrl.r_cnt[3]`).
Reference pin names (`u_ctrl.r_cnt[3]$_DFFE_PN0P_/D`, Vivado's `r_cnt_reg[3]/D`) are reduced to that
form. Endpoints are compared per **bit**, per **register** (all bits of a signal) and per
**structure** (a register with the index of generate blocks and instance arrays replaced by `*`,
because identical instances have identical RTL timing).

**4. Metrics.**

| Metric | Meaning |
|---|---|
| Error | `rtlq / reference − 1` of the minimum period; positive = rtlq is pessimistic |
| MAPE / bias | Mean absolute error / mean signed error over a set of designs |
| Leave-one-out (LOO) | Each design predicted with a calibration fitted on all the *other* designs: the error to expect on a design rtlq was not calibrated on |
| Held out | Designs never used by any calibration, run with rtlq as installed |
| Pearson R, Spearman ρ | Correlation of values / of rankings between rtlq and the reference |
| Top-20 overlap | Share of the reference's 20 most critical registers (or bits, or structures) that are also in rtlq's 20 |
| Rank of the reference worst | Position of the reference's slowest endpoint in rtlq's ordering (1 = same) |
| Top-20 arrival MAPE | For the reference's 20 worst bits, rtlq's required period of those bits against the reference's |

## 2. What the results mean for a user

* **Minimum period.** On a design of 10k cells or more, with the shipped ASAP7 calibration, expect
  the estimate within about ±11 % of the post-placement minimum period of an OpenROAD flow. Small
  designs (a few thousand cells) are less precise (about ±20 %, usually pessimistic), because a few
  gates make a large share of a short period. rtlq prints its expected error in the report.
* **Where the critical paths are.** The worst register of the reference was rtlq's first or second
  on every held-out design, and most of the 20 most critical registers are shared. Use rtlq to find
  and fix the slow logic; use the full flow to sign off.
* **Another flow or library.** The factors were fitted to the flows above. With a different
  library or tool, the uncalibrated models are 20-27 % off; `rtlq calibrate` on 20-30 of your own
  designs brings them to the level shown here (README section 6.6).

## 3. Repeating the comparison with your own flow

1. Run your flow on a set of designs and record, for each, the minimum period (period − worst
   register-to-register setup slack). Write them to a CSV with the columns `name,files,top,period_ps`
   (optional `incdirs`, `defines`, `weight`; README section 6.6).
2. Run `rtlq analyze ... --ignore-io --json` on each design and compare
   `estimate.nominal_min_period_ps` with your period; compare `endpoint_bits` with your per-pin
   slacks for the ranking metrics.
3. `rtlq calibrate --truth truth.csv --tech <tech> --ignore-io` fits rtlq to your flow and prints
   the leave-one-out error of every design: the same numbers as in these pages, for your flow.
