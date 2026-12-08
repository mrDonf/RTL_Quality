"""Operator delay costs in FO4 units, for LLM RTL generation.

The table (``prompts/op_costs.json``) gives the delay of every common RTL operator, for any operand
width from 4 to 64 bits, as a multiple of the FO4 inverter delay.  It was measured with
timing-driven synthesis and STA at 18 widths on NanGate45, Sky130 HD and ASAP7 (the shared value
is the geometric mean of the three) and checked on 28 process / voltage / temperature corners.

Three uses:

* **Before generation**, :func:`timing_card` (``rtlq opcost --format card``) gives the RTL
  generation agent one compact JSON object: the logic budget of one register-to-register stage
  for its clock, technology and corner, the cost formula of every operator (any width), and the
  rules to add costs along a path.  :func:`render_prompt` is the same as Markdown for a prompt.
* **After planning**, the agent returns a *timing plan* (``prompts/timing_plan_schema.json``): the
  operators along the longest path of each stage.  :func:`check_plan` adds up their costs and
  reports the stages that exceed the budget and how unbalanced the stages are, before any RTL is
  written.
* The RTL itself is then checked with ``rtlq analyze``.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

PROMPTS = Path(__file__).resolve().parent / "prompts"
TABLE = PROMPTS / "op_costs.json"
PLAN_SCHEMA = PROMPTS / "timing_plan_schema.json"
BALANCE_LOW = 0.6     # a stage below this share of the largest stage is under-used
TERMS = {"1": lambda W: 1.0, "L": lambda W: math.log2(W), "W": lambda W: float(W),
         "WL": lambda W: W * math.log2(W)}
CARD_WIDTHS = (4, 8, 16, 32, 64)


def load(path: str | Path | None = None) -> dict:
    return json.loads(Path(path or TABLE).read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------------- units
def corners(table: dict, tech: str) -> dict:
    return table["unit"].get("corners", {}).get(tech, {})


def unit(table: dict, tech: str | None = None, fo4: float | None = None, corner: str | None = None) -> dict:
    """The time unit: ps of one table unit and the register overhead (clock-to-Q + setup) in it.

    For a measured technology the FO4 delay of the corner (default: the nominal one) is scaled by
    that corner's factor, so that budgets in ps match it; for any other rtlq technology file the
    unit is derived from its inverter delay; ``fo4`` gives it directly (in ps)."""
    u = table["unit"]
    if fo4:
        return {"ps": float(fo4), "fo4_ps": float(fo4), "scale": 1.0,
                "overhead_fo4": table["register_overhead_fo4"], "source": "given", "corner": None}
    if tech in u["ps"]:
        cs = corners(table, tech)
        nominal = u.get("nominal_corner", {}).get(tech)
        if corner or nominal in cs:
            corner = corner or nominal
            if corner not in cs:
                raise ValueError(f"unknown corner '{corner}' of {tech} (known: {', '.join(cs)})")
            c = cs[corner]
            return {"ps": float(c["ps_per_unit"]), "fo4_ps": float(c["fo4_ps"]), "scale": float(c["scale"]),
                    "overhead_fo4": float(c["overhead_units"]), "source": "measured", "corner": corner}
        k = float(u["technology_scale"].get(tech, 1.0))
        return {"ps": float(u["ps"][tech]) * k, "fo4_ps": float(u["ps"][tech]), "scale": k,
                "overhead_fo4": round(table["register_overhead_by_technology"][tech] / k, 2),
                "source": "measured", "corner": "nominal"}
    if corner:
        raise ValueError("--corner needs a measured technology (nangate45, sky130hd, asap7)")
    if tech:
        from .tech import Tech
        inv = float(Tech.load(tech).cfg.get("gates", {}).get("inv", 0) or 0)
        if inv > 0:
            ps = inv * float(u["from_rtlq_inv"])
            return {"ps": ps, "fo4_ps": ps, "scale": 1.0, "overhead_fo4": table["register_overhead_fo4"],
                    "source": "from the inverter delay of the technology file", "corner": None}
    raise ValueError("unknown FO4 delay: give a technology (--tech) or the FO4 delay in ps (--fo4)")


# ------------------------------------------------------------------------------------- costs
def formula(table: dict, op: str, width: float) -> float:
    """The closed-form width formula of an operator (units)."""
    f = table["operators"][op]["formula"]
    W = max(2.0, float(width))
    return max(0.0, sum(float(c) * TERMS[t](W) for t, c in f.items()))


def _interp(values: dict, width: float) -> float | None:
    """piecewise linear in log2(W) through the measured widths; None outside them"""
    ws = sorted(int(w) for w in values)
    if not ws or width < ws[0] or width > ws[-1]:
        return None
    if str(int(width)) in values and float(width).is_integer():
        return float(values[str(int(width))])
    lo = max(w for w in ws if w <= width)
    hi = min(w for w in ws if w >= width)
    if lo == hi:
        return float(values[str(lo)])
    t = (math.log2(width) - math.log2(lo)) / (math.log2(hi) - math.log2(lo))
    return float(values[str(lo)]) + t * (float(values[str(hi)]) - float(values[str(lo)]))


def cost(table: dict, op: str, width: int, via: str = "") -> float:
    """Delay of one operator in units (FO4): the measurements interpolated in log2(W) between the
    measured widths (4..64), the formula outside them. ``via='data'`` for a mux or shifter whose
    data input (not its select / amount) is on the path."""
    ops = table["operators"]
    if op not in ops:
        raise KeyError(f"unknown operator '{op}' (known: {', '.join(ops)})")
    d = ops[op]
    if via == "data" and "data_input_fo4" in d:
        return float(d["data_input_fo4"])
    v = _interp(d["fo4"], width)
    if v is None:
        v = formula(table, op, width)
    if via == "data" and "data_input_factor" in d:
        v *= float(d["data_input_factor"])
    return v


def fanout_cost(table: dict, n: int) -> float:
    """Extra delay of one signal driving n loads (buffer tree), in FO4."""
    fo = table["fanout"]
    if n <= fo["free_up_to"]:
        return 0.0
    return fo["fo4_per_x4"] * math.log(n / fo["free_up_to"], 4)


def stage_budget(table: dict, clock_ps: float, u: dict) -> float:
    """Units of logic one register-to-register stage may hold at this clock."""
    return clock_ps / u["ps"] - u["overhead_fo4"]


def path_cost(table: dict, ops: list, max_fanout: int = 0) -> dict:
    """Cost of a chain of operators in series (one path through a stage)."""
    items = []
    for o in ops:
        o = {"op": o[0], "width": o[1]} if isinstance(o, (list, tuple)) else o
        n = int(o.get("count", 1) or 1)
        c = cost(table, o["op"], int(o["width"]), o.get("via", "")) * n
        items.append({"op": o["op"], "width": int(o["width"]), "count": n, "via": o.get("via", ""),
                      "fo4": round(c, 1)})
    total = sum(x["fo4"] for x in items)
    k = table["chaining"]["factor"] if sum(x["count"] for x in items) > 1 else 1.0
    fan = fanout_cost(table, max_fanout) if max_fanout else 0.0
    return {"ops": items, "sum_fo4": round(total, 1), "chain_factor": k, "fanout_fo4": round(fan, 1),
            "fo4": round(total * k + fan, 1)}


def check_plan(table: dict, plan: dict, tech: str | None = None, fo4: float | None = None,
               corner: str | None = None) -> dict:
    """Cost every stage of a timing plan against the budget of its clock."""
    tech = tech or plan.get("technology")
    corner = corner or plan.get("corner")
    u = unit(table, tech, fo4, corner)
    clock = float(plan["clock_ps"])
    budget = stage_budget(table, clock, u)
    stages = []
    for st in plan["stages"]:
        pc = path_cost(table, st["ops"], int(st.get("max_fanout", 0) or 0))
        use = pc["fo4"] / budget if budget > 0 else float("inf")
        stages.append({"name": st.get("name", f"stage {len(stages) + 1}"), **pc,
                       "ps": round(pc["fo4"] * u["ps"]), "utilisation": round(use, 2),
                       "status": "over budget" if use > 1.0 else ("tight" if use > 0.9 else "ok")})
    worst = max((s["fo4"] for s in stages), default=0.0)
    for s in stages:
        if worst and s["fo4"] < BALANCE_LOW * worst and s["status"] == "ok":
            s["status"] = "under-used"
    over = [s["name"] for s in stages if s["status"] == "over budget"]
    best = min((s["fo4"] for s in stages if s["fo4"] > 0), default=0.0)
    return {"clock_ps": clock, "technology": tech, "corner": u.get("corner"), "fo4_ps": round(u["ps"], 2),
            "unit": u, "budget_fo4": round(budget, 1), "stages": stages, "over_budget": over,
            "balance": round(worst / best, 2) if best else None,
            "estimated_min_period_ps": round((worst + u["overhead_fo4"]) * u["ps"]), "meets": not over}


# ------------------------------------------------------------------------------------- the agent card
def _sig(x: float) -> float:
    """3 significant digits"""
    if x == 0:
        return 0
    return round(x, max(0, 2 - int(math.floor(math.log10(abs(x))))))


def timing_card(table: dict, clock_ps: float | None = None, tech: str | None = None,
                fo4: float | None = None, corner: str | None = None, ops: list | None = None) -> dict:
    """The compact input of an RTL generation agent (schema rtlq.timing_card/1).

    Everything is in one unit (FO4 of the target corner): the stage budget, the cost of every
    operator as a formula in the operand width W (with its values at 4..64 bits, so that no
    arithmetic is needed at the common widths) and the rules to add costs along a path."""
    card = {"schema": "rtlq.timing_card/1"}
    if clock_ps:
        u = unit(table, tech, fo4, corner)
        card["target"] = {"clock_ps": clock_ps, "technology": tech, "corner": u.get("corner"),
                          "unit_ps": round(u["ps"], 2), "register_overhead": round(u["overhead_fo4"], 1),
                          "stage_budget": round(stage_budget(table, clock_ps, u), 1),
                          "balance_min": BALANCE_LOW}
    else:
        card["target"] = {"note": "budget = clock_ps / unit_ps - register_overhead; units per corner below",
                          "units": {t: {c: [v["ps_per_unit"], v["overhead_units"]] for c, v in cs.items()}
                                    for t, cs in table["unit"].get("corners", {}).items()},
                          "units_columns": ["unit_ps", "register_overhead"]}
    cols = ["a", "b", "c", "d"] + [f"W{w}" for w in CARD_WIDTHS] + ["rtl"]
    rows = {}
    for name, d in table["operators"].items():
        if ops and name not in ops:
            continue
        f = d["formula"]
        rows[name] = [_sig(f.get(t, 0.0)) for t in ("1", "L", "W", "WL")] + \
                     [_sig(cost(table, name, w)) for w in CARD_WIDTHS] + [d["rtl"][0]]
    via = {n: d["data_input_fo4"] for n, d in table["operators"].items() if "data_input_fo4" in d}
    k = {d["data_input_factor"] for d in table["operators"].values() if "data_input_factor" in d}
    if k:
        via["shift_rotate_factor"] = k.pop()
    fo = table["fanout"]
    card.update({
        "cost": {"units": "a + b*log2(W) + c*W + d*W*log2(W)", "W": "operand width in bits (4..64)",
                 "columns": cols},
        "ops": rows,
        "via_data": via,
        "rules": {
            "stage": f"{table['chaining']['factor']} * sum(costs of the operators in series on the longest "
                     "register-to-register path) + fanout; operators side by side do not add",
            "fanout": f"a signal driving N > {fo['free_up_to']} loads adds {fo['fo4_per_x4']} * log4(N/"
                      f"{fo['free_up_to']})",
            "via_data": "only the data input of a mux / shifter on the path: use via_data (shifters: factor x cost)",
            "goal": "every stage <= stage_budget, and >= balance_min * the longest stage",
        },
        "plan": {"schema": "timing_plan_schema.json",
                 "example": {"clock_ps": clock_ps or 1000, "stages": [
                     {"name": "s1", "ops": [{"op": "mul", "width": 16}]},
                     {"name": "s2", "ops": [{"op": "add", "width": 32}, {"op": "mux2", "width": 32, "via": "data"}],
                      "max_fanout": 4}]}},
    })
    return card


# ------------------------------------------------------------------------------------- corners
TECH_LABEL = {"asap7": "ASAP7 (7 nm predictive)", "nangate45": "NanGate45 (45 nm)", "sky130hd": "Sky130 HD (130 nm)"}
CORNER_COLS = (("add", 16), ("add", 32), ("add", 64), ("add3", 32), ("mul", 8), ("mul", 16), ("mul", 32),
               ("lt", 32), ("eq", 32), ("mux2", 32), ("mux16", 32), ("shl", 32), ("popcount", 32), ("div", 16))
FMAX_STAGES = (("add", 32), ("mul", 16), ("mul", 32))


def describe_corner(tech: str, corner: str) -> str:
    """Readable process / voltage / temperature of a corner name."""
    import re
    m = re.fullmatch(r"(ff|ss|tt)_(n?)(\d+)C_(\d)v(\d+)", corner)
    if m:
        return f"{m[1].upper()}, {'-' if m[2] else ''}{int(m[3])} °C, {m[4]}.{m[5]} V"
    m = re.fullmatch(r"(rvt|lvt|slvt)_(ff|tt|ss)", corner)
    if m:
        return f"{m[1].upper()}, {m[2].upper()}"
    return {"fast": "FF", "typical": "TT", "slow": "SS"}.get(corner, corner)


def corner_params(table: dict, clock_ps: float | None = None, tech: str | None = None,
                  cols: list | None = None) -> dict:
    """The parameters of every measured technology and corner (schema rtlq.corner_params/1).

    Per corner: its FO4 delay, the ps of one table unit, the register overhead, the delay in ps of
    common operators, the highest clock of a stage holding one operator and, with ``clock_ps``, the
    logic budget of one stage.  Operator costs in units are the same at every corner; only the unit
    changes (residual_pct: how far the corner's own measurements are from that, on average)."""
    cols = list(cols or CORNER_COLS)
    nominal = table["unit"].get("nominal_corner", {})
    out = {"schema": "rtlq.corner_params/1",
           "note": "unit_ps = ps of one cost unit at the corner; stage budget (units) = clock_ps / unit_ps "
                   "- register_overhead; delay (ps) = cost (units) x unit_ps",
           "clock_ps": clock_ps,
           "op_ps_columns": [f"{o}_{w}" for o, w in cols],
           "fmax_columns": [f"{o}_{w}" for o, w in FMAX_STAGES],
           "technologies": {}}
    for t, cs in table["unit"].get("corners", {}).items():
        if tech and t != tech:
            continue
        rows = {}
        for c in sorted(cs, key=lambda c: cs[c]["ps_per_unit"]):
            u = unit(table, t, corner=c)
            ovh = u["overhead_fo4"]
            r = {"pvt": describe_corner(t, c), "nominal": c == nominal.get(t), "fo4_ps": u["fo4_ps"],
                 "scale": u["scale"], "unit_ps": round(u["ps"], 2), "register_overhead": round(ovh, 2),
                 "register_overhead_ps": round(ovh * u["ps"], 1),
                 "residual_pct": cs[c].get("residual_mape_pct"),
                 "op_ps": [round(cost(table, o, w) * u["ps"], 1) for o, w in cols],
                 "fmax_mhz": [round(1e6 / ((cost(table, o, w) + ovh) * u["ps"])) for o, w in FMAX_STAGES]}
            if clock_ps:
                r["stage_budget"] = round(stage_budget(table, clock_ps, u), 1)
            rows[c] = r
        out["technologies"][t] = {"label": TECH_LABEL.get(t, t), "nominal": nominal.get(t), "corners": rows}
    return out


def _ps(x: float) -> str:
    return f"{x:,.0f}" if x >= 100 else f"{x:.1f}"


def corners_markdown(table: dict, clock_ps: float | None = None, tech: str | None = None,
                     cols: list | None = None) -> str:
    p = corner_params(table, clock_ps, tech, cols)
    L = []
    for t in ("asap7", "nangate45", "sky130hd"):
        if t not in p["technologies"]:
            continue
        T = p["technologies"][t]
        L += [f"### {T['label']}", "",
              "| Corner | PVT | FO4 (ps) | 1 unit (ps) | Registers (units) | Registers (ps) | "
              + " | ".join(f"Fmax {o} {w} b (MHz)" for o, w in FMAX_STAGES)
              + (f" | Budget at {clock_ps:g} ps (units)" if clock_ps else "") + " | Fit error |",
              "|---|---|---:|---:|---:|---:|" + "---:|" * len(p["fmax_columns"])
              + ("---:|" if clock_ps else "") + "---:|"]
        for c, r in T["corners"].items():
            name = f"**{c}** (nominal)" if r["nominal"] else c
            bud = ""
            if clock_ps:
                bud = f" | {r['stage_budget']:.1f}" if r["stage_budget"] > 0 else " | none"
            L.append(f"| {name} | {r['pvt']} | {r['fo4_ps']:.1f} | {r['unit_ps']:.1f} | {r['register_overhead']:.1f} | "
                     f"{_ps(r['register_overhead_ps'])} | " + " | ".join(f"{x:,}" for x in r["fmax_mhz"])
                     + bud + f" | {r['residual_pct']:.1f} % |")
        L += ["", f"Operator delays (ps) at the {T['label'].split(' (')[0]} corners:", "",
              "| Corner | " + " | ".join(f"`{o}` {w} b" for o, w in (cols or CORNER_COLS)) + " |",
              "|---|" + "---:|" * len(p["op_ps_columns"])]
        for c, r in T["corners"].items():
            L.append(f"| {c} | " + " | ".join(_ps(x) for x in r["op_ps"]) + " |")
        L.append("")
    return "\n".join(L)


# ------------------------------------------------------------------------------------- prompt text
def _fmt(x: float) -> str:
    return f"{x:.0f}" if x >= 10 else f"{x:.1f}"


def _formula_text(f: dict) -> str:
    parts = []
    for t, name in (("1", ""), ("L", "log2W"), ("W", "W"), ("WL", "W log2W")):
        c = float(f.get(t, 0.0))
        if c:
            v = f"{abs(_sig(c)):g}" + (f" {name}" if name else "")
            parts.append(("- " if c < 0 else "+ ") + v)
    s = " ".join(parts) or "0"
    return s[2:] if s.startswith("+ ") else "-" + s[2:]


def table_markdown(table: dict, ops: list | None = None) -> str:
    L = ["| Operator | RTL | 4 b | 8 b | 16 b | 32 b | 64 b | any width W | data input |",
         "|---|---|---:|---:|---:|---:|---:|---|---|"]
    for name, d in table["operators"].items():
        if ops and name not in ops:
            continue
        cells = [_fmt(cost(table, name, w)) for w in CARD_WIDTHS]
        if "data_input_fo4" in d:
            di = _fmt(d["data_input_fo4"])
        elif "data_input_factor" in d:
            di = f"{d['data_input_factor']:.2f} x"
        else:
            di = ""
        L.append(f"| `{name}` | {', '.join('`' + r.replace('|', chr(92) + '|') + '`' for r in d['rtl'][:2])} | "
                 + " | ".join(cells) + f" | {_formula_text(d['formula'])} | {di} |")
    return "\n".join(L)


def render_prompt(table: dict, clock_ps: float | None = None, tech: str | None = None,
                  fo4: float | None = None, ops: list | None = None, plan: bool = True,
                  corner: str | None = None) -> str:
    """The block to put into an RTL-generation prompt."""
    L = ["## Timing budget for the RTL", ""]
    over = table["register_overhead_fo4"]
    if clock_ps:
        u = unit(table, tech, fo4, corner)
        b = stage_budget(table, clock_ps, u)
        over = u["overhead_fo4"]
        where = f" ({tech}{', ' + u['corner'] if u.get('corner') not in (None, 'nominal') else ''})" if tech else ""
        L += [f"Target clock: {clock_ps:g} ps{where}. One unit below is {u['ps']:.1f} ps, so the period is "
              f"{clock_ps / u['ps']:.0f} units; the registers take {over:g} (clock-to-Q + setup), which leaves "
              f"**{b:.0f} units of logic per register-to-register stage**.", ""]
    else:
        L += ["Delays are in FO4 (an inverter driving four copies of itself). One register-to-register "
              f"stage holds (clock period / FO4) - {over:g} FO4 of logic.", ""]
    L += ["Operator delays by operand width W (timing-driven synthesis on three standard-cell libraries "
          "and 28 corners; the ratios between operators hold within about 10 % across them). For a width "
          "not in the table use the formula (log2W = log2 of the width). The value is the path through "
          "the slowest input (the select of a mux, the amount of a shift); *data input* is the cost when "
          "only a data operand of a mux or shifter is on the path.", "",
          table_markdown(table, ops), "",
          "Rules:", "",
          "* Stage delay = sum of the operators in series on the longest register-to-register path, times "
          f"{table['chaining']['factor']:g} when two or more are chained. Operators side by side do not add up.",
          f"* A signal driving more than {table['fanout']['free_up_to']} loads (enable, select, broadcast "
          f"operand) adds {table['fanout']['fo4_per_x4']:g} units per factor 4 of fan-out "
          "(16 loads: +2, 64 loads: +4).",
          "* Write a sum of several terms or products as one expression (`add3`, `add4`, `dot2`, `dot4`): "
          "synthesis builds one carry-save tree, far cheaper than adders in series, and a constant added "
          "to it (rounding) is free. A compare with a constant (`lt_const`, `eq_const`) is cheaper than "
          "between two variables.",
          "* Every stage must stay within the budget, and the stages should be close to each other: the "
          "longest stage sets the clock for the whole design. Split a stage over budget (pipeline register, "
          "carry-save adds, precomputed or registered selects, a tree instead of a loop chain) and merge "
          "stages that are far below it when latency matters.",
          "* Expensive: multipliers (pipeline above ~16 bits at a high clock), dividers (iterate or "
          "pipeline), adders in series, variable shifts and rotates, priority encoders written as loops "
          "(linear in the width), popcount, a mux whose select is computed in the same stage.", ""]
    if plan:
        L += ["Before writing the RTL, give a timing plan: for each register-to-register stage, the "
              "operators in series on its longest path, with their width (JSON, schema "
              "`timing_plan_schema.json`: `{\"clock_ps\": ..., \"stages\": [{\"name\": ..., \"ops\": "
              "[{\"op\": \"mul\", \"width\": 16}, {\"op\": \"add\", \"width\": 32}], \"max_fanout\": ...}]}`; "
              "add `\"via\": \"data\"` to a mux or shifter reached through a data input). It is checked "
              "against the budget before the RTL is accepted.", ""]
    return "\n".join(L)


def format_check(res: dict) -> str:
    u = res["unit"]
    where = res.get("technology") or ""
    if res.get("corner") not in (None, "nominal"):
        where += f", {res['corner']}"
    L = [f"Timing plan at {res['clock_ps']:g} ps" + (f" ({where})" if where else "") +
         f": 1 unit = {u['ps']:.1f} ps, budget {res['budget_fo4']} units of logic per stage", ""]
    L.append(f"  {'stage':24s} {'units':>6s} {'ps':>6s} {'use':>5s}  {'status':12s} operators")
    for s in res["stages"]:
        ops = " -> ".join(f"{o['op']}[{o['width']}]{' data' if o['via'] == 'data' else ''}"
                          f"{' x' + str(o['count']) if o['count'] > 1 else ''} {o['fo4']}" for o in s["ops"])
        if s["fanout_fo4"]:
            ops += f" + fan-out {s['fanout_fo4']}"
        L.append(f"  {s['name'][:24]:24s} {s['fo4']:6.1f} {s['ps']:6d} {s['utilisation']:5.0%}  "
                 f"{s['status']:12s} {ops}")
    L += ["", f"  estimated minimum period {res['estimated_min_period_ps']} ps; balance (longest / shortest "
          f"stage) {res['balance']}; " + ("meets the clock" if res["meets"] else
                                          "over budget: " + ", ".join(res["over_budget"]))]
    return "\n".join(L)
