"""`rtlq opcost`: the operator cost table, stage budgets, timing-plan checks, CLI."""
import json
import math

import pytest

from rtlq import opcost as O
from rtlq.cli import main


@pytest.fixture(scope="module")
def table():
    return O.load()


def test_table_shape(table):
    ops = table["operators"]
    for name in ("add", "mul", "mux2", "lt", "shl", "div", "popcount", "prio_enc"):
        assert name in ops, name
    for name, d in ops.items():
        assert d["rtl"] and d["description"], name
        for w, (lo, hi) in d["fo4_range"].items():
            assert lo - 0.05 <= d["fo4"][w] <= hi + 0.05, (name, w)
        assert {"4", "8", "16", "32"} <= set(d["fo4"]), name
    # orders of magnitude every designer expects
    c = lambda op, w=32: O.cost(table, op, w)  # noqa: E731
    assert c("and") < c("mux2") < c("add") < c("mul") < c("div")
    assert c("add", 8) < c("add", 16) < c("add", 32) < c("add", 64)
    assert c("add3") < 2 * c("add")                     # carry-save
    assert c("prio_enc", 64) > 1.5 * c("prio_enc", 32)  # a loop chain is linear in the width


def test_width_model(table):
    a20 = O.cost(table, "add", 20)
    assert O.cost(table, "add", 16) < a20 < O.cost(table, "add", 24)
    assert O.cost(table, "div", 64) > 2 * O.cost(table, "div", 32)      # formula beyond the measured widths
    # the closed-form formula agrees with the measurements at any width
    for name in table["operators"]:
        for w in (5, 13, 27, 40, 61):
            m, f = O.cost(table, name, w), O.formula(table, name, w)
            assert abs(f - m) <= max(0.25 * m, 1.5), (name, w, m, f)
    acc = table["accuracy"]["width_formula"]["held_out_widths"]
    assert acc["mape_pct"] < 10


def test_data_input(table):
    assert O.cost(table, "mux2", 32, "data") == table["operators"]["mux2"]["data_input_fo4"]
    assert O.cost(table, "mux2", 32, "data") < O.cost(table, "mux16", 32, "data") < O.cost(table, "mux16", 32)
    assert O.cost(table, "shr", 32, "data") < O.cost(table, "shr", 32)
    assert O.cost(table, "add", 32, "data") == O.cost(table, "add", 32)      # no data_input: unchanged


def test_fanout(table):
    assert O.fanout_cost(table, 4) == 0
    assert O.fanout_cost(table, 16) == pytest.approx(2.0)
    assert O.fanout_cost(table, 64) == pytest.approx(4.0)


def test_corners(table):
    cs = table["unit"]["corners"]
    assert len(cs["sky130hd"]) >= 16 and len(cs["asap7"]) == 9 and len(cs["nangate45"]) == 3
    slow, nom = O.unit(table, "sky130hd", corner="ss_n40C_1v28"), O.unit(table, "sky130hd")
    assert slow["ps"] > 2 * nom["ps"] and slow["corner"] == "ss_n40C_1v28"
    with pytest.raises(ValueError):
        O.unit(table, "sky130hd", corner="nope")


def test_card(table):
    c = O.timing_card(table, 1000, "asap7", corner="rvt_tt")
    t = c["target"]
    assert t["stage_budget"] == pytest.approx(1000 / t["unit_ps"] - t["register_overhead"], abs=0.2)
    cols = c["cost"]["columns"]
    row = dict(zip(cols, c["ops"]["add"]))
    assert row["W32"] == pytest.approx(O.cost(table, "add", 32), rel=0.01)
    f = row["a"] + row["b"] * 5 + row["c"] * 32 + row["d"] * 160   # W = 32
    assert f == pytest.approx(row["W32"], rel=0.15)
    assert c["via_data"]["mux2"] == table["operators"]["mux2"]["data_input_fo4"]
    assert len(json.dumps(c, separators=(",", ":"))) < 6000           # compact
    assert "units" in O.timing_card(table)["target"]


def test_unit(table):
    u = O.unit(table, "asap7")
    assert u["ps"] == pytest.approx(table["unit"]["ps"]["asap7"] * table["unit"]["technology_scale"]["asap7"],
                                    abs=0.05)
    assert u == O.unit(table, "asap7", corner=table["unit"]["nominal_corner"]["asap7"])
    assert O.unit(table, fo4=20)["ps"] == 20
    assert O.unit(table, "unit")["source"].startswith("from the inverter")
    with pytest.raises(ValueError):
        O.unit(table)


def test_check_plan(table):
    plan = {"clock_ps": 1000, "technology": "nangate45", "stages": [
        {"name": "mul", "ops": [{"op": "mul", "width": 32}]},
        {"name": "acc", "ops": [{"op": "add", "width": 64}, {"op": "mux2", "width": 64, "via": "data"}]},
        {"name": "tiny", "ops": [{"op": "and", "width": 8}]}]}
    r = O.check_plan(table, plan)
    st = {s["name"]: s for s in r["stages"]}
    assert st["mul"]["status"] == "over budget" and not r["meets"] and r["over_budget"] == ["mul"]
    assert st["tiny"]["status"] == "under-used"
    k = table["chaining"]["factor"]
    mux_data = table["operators"]["mux2"]["data_input_fo4"]
    assert st["acc"]["fo4"] == pytest.approx(round(k * (O.cost(table, "add", 64) + mux_data), 1), abs=0.11)
    assert r["balance"] > 10
    u = O.unit(table, "nangate45")
    assert r["budget_fo4"] == pytest.approx(1000 / u["ps"] - u["overhead_fo4"], abs=0.1)
    plan["clock_ps"] = 3000
    assert O.check_plan(table, plan)["meets"]


def test_prompt(table):
    p = O.render_prompt(table, 1000, "asap7")
    assert "units of logic per register-to-register stage" in p and "| `mul` |" in p and "timing plan" in p
    assert "| `add` |" not in O.render_prompt(table, ops=["mul"])


def test_cli(tmp_path, capsys):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"clock_ps": 800, "technology": "asap7", "stages": [
        {"name": "s1", "ops": [{"op": "mul", "width": 16}, {"op": "add", "width": 32}]},
        {"name": "s2", "ops": [{"op": "add", "width": 32}]}]}))
    assert main(["opcost", "--check", str(plan), "--json", str(tmp_path / "r.json")]) == 0
    out = capsys.readouterr().out
    assert "s1" in out and "budget" in out
    assert json.loads((tmp_path / "r.json").read_text())["meets"]
    assert main(["opcost", "--check", str(plan), "--clock", "300"]) == 1
    capsys.readouterr()
    assert main(["opcost", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["schema"] == "rtlq.op_costs/2"
    assert main(["opcost", "--clock", "1000", "--tech", "sky130hd", "--ops", "add,mul"]) == 0
    assert main(["opcost", "--clock", "1000"]) == 2          # no FO4: error
    capsys.readouterr()
    assert main(["opcost", "--format", "card", "--compact", "--clock", "800", "--tech", "nangate45",
                 "--corner", "slow"]) == 0
    assert json.loads(capsys.readouterr().out)["target"]["corner"] == "slow"


def test_schema_matches_operators(table):
    schema = json.loads(O.PLAN_SCHEMA.read_text(encoding="utf-8"))
    item = schema["properties"]["stages"]["items"]["properties"]["ops"]["items"]
    assert set(item["required"]) == {"op", "width"} and "via" in item["properties"]
    assert all(math.isfinite(O.cost(table, op, 24)) for op in table["operators"])


def test_corner_params(table, capsys):
    p = O.corner_params(table, clock_ps=1000)
    assert p["schema"] == "rtlq.corner_params/1"
    assert sum(len(t["corners"]) for t in p["technologies"].values()) == 28
    for tech, T in p["technologies"].items():
        nom = T["corners"][T["nominal"]]
        u = O.unit(table, tech)                       # the default unit is the nominal corner's
        assert nom["nominal"] and abs(nom["unit_ps"] - u["ps"]) < 0.01
        assert abs(nom["register_overhead"] - u["overhead_fo4"]) < 0.01
        rows = list(T["corners"].values())
        assert [r["unit_ps"] for r in rows] == sorted(r["unit_ps"] for r in rows)
        for r in rows:
            assert abs(r["stage_budget"] - (1000 / r["unit_ps"] - r["register_overhead"])) < 0.1
            i = p["op_ps_columns"].index("add_32")
            assert abs(r["op_ps"][i] - O.cost(table, "add", 32) * r["unit_ps"]) < 0.5
    assert O.describe_corner("sky130hd", "ss_n40C_1v28") == "SS, -40 °C, 1.28 V"
    assert O.describe_corner("asap7", "slvt_tt") == "SLVT, TT"
    assert main(["opcost", "--format", "corners", "--tech", "asap7", "--ops", "add"]) == 0
    out = capsys.readouterr().out
    assert "rvt_tt" in out and "sky130" not in out.lower()
    assert main(["opcost", "--format", "corners-json", "--clock", "1000"]) == 0
    assert len(json.loads(capsys.readouterr().out)["technologies"]) == 3
