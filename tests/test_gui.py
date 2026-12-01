"""Tests of the GUI back end: graph data, restricted STA runs, and the HTTP server."""

import http.client
import json
import threading
import time
from pathlib import Path

import pytest

from rtlq.analyze import analyze_design, reanalyze
from rtlq.gui import graphdata as gd
from rtlq.gui import server as gs
from rtlq.sta import Exceptions
from rtlq.tech import Tech

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "examples" / "bench"


@pytest.fixture(scope="module")
def alu():
    return analyze_design([str(BENCH / "alu32.v")], Tech.load("nangate45"), "alu32", keep_graph=True)


# ------------------------------------------------------------------ engine hooks
def test_graph_is_kept_only_on_request():
    rep = analyze_design([str(BENCH / "add8_reg.v")], Tech.load("nangate45"), "add8_reg", modes=("word",))
    assert rep.results["word"]._ctx is None
    with pytest.raises(gd.ViewError):
        gd.summary(rep)


def test_restricted_sta_matches_full_run(alu):
    ctx = alu.results["word"]._ctx
    g, sta = ctx.graph, ctx.sta
    full = {}
    for r in ctx.endpoints:                      # worst endpoint of each group (ctx.endpoints is sorted by slack)
        full.setdefault(r.ep.group, r)
    zero = full["zero"]
    res = sta.analyze(annotate=False, start_filter=[i for i, s in enumerate(g.starts) if s.group == zero.start.group],
                      end_filter=[i for i, e in enumerate(g.ends) if e.group == "zero"])
    best = res["endpoints"][0]
    assert best.ep.group == "zero" and abs(best.slack - zero.slack) < 1e-6
    # another launching group reaches the same endpoint with more slack
    other = [s for s in {s.group for s in g.starts} if s not in (zero.start.group,)]
    slacks = []
    for grp in other:
        r = sta.analyze(annotate=False, start_filter=[i for i, s in enumerate(g.starts) if s.group == grp],
                        end_filter=[i for i, e in enumerate(g.ends) if e.group == "zero"])
        slacks += [x.slack for x in r["endpoints"]]
    assert slacks and min(slacks) >= zero.slack - 1e-6


# ------------------------------------------------------------------ graph data
def test_summary_endpoint_slack_matches_headline(alu):
    s = gd.summary(alu)
    assert s["top"] == "alu32" and s["endpoints"]
    assert abs(s["endpoints"][0]["slack"] - s["estimate"]["wns_ps"]) < 0.2     # same ensemble scaling as combine()
    assert s["paths"][0]["steps"]
    json.dumps(s)


def test_overview_is_a_reg2reg_graph(alu):
    ov = gd.overview(alu)
    ids = {n["id"] for n in ov["nodes"]}
    assert {"ra", "rb", "zero"} <= ids and ov["edges"]
    kinds = {n["id"]: n["kind"] for n in ov["nodes"]}
    assert kinds["ra"] == "reg" and kinds["a"] == "input"
    e = next(e for e in ov["edges"] if e["from"] == "rb" and e["to"] == "zero")
    assert e["ops"] >= 2 and e["delay"] > 0
    # the worst edge into an endpoint carries the endpoint's own slack (a pair is timed inside the whole design)
    worst = min(x["slack"] for x in ov["edges"] if x["to"] == "zero")
    assert abs(worst - next(r["slack"] for r in gd.end_rows(alu) if r["group"] == "zero")) < 0.2
    assert all(x["from"] in ids and x["to"] in ids for x in ov["edges"])
    with pytest.raises(gd.ViewError):
        gd.overview(alu, focus="no_such_register")


def test_overview_focus_expands_fanout(alu):
    out = gd.overview(alu, focus="rb", direction="out")
    assert {e["to"] for e in out["edges"]} >= {"y", "zero"}
    assert all(e["from"] == "rb" for e in out["edges"])


def test_ops_view_critical_path_and_consistent_slack(alu):
    d = gd.ops_view(alu, end="zero")
    kinds = {n["kind"] for n in d["nodes"]}
    assert kinds == {"src", "op", "snk"}
    crit = [n for n in d["nodes"] if n["crit"]]
    assert any(n["kind"] == "op" for n in crit) and crit[-1]["kind"] == "snk"
    assert abs(d["slack"] - gd.end_rows(alu)[0]["slack"]) < 0.2
    assert all(n["slack"] >= d["slack"] - 0.2 for n in d["nodes"] if n["kind"] == "op")     # critical = minimum slack
    ids = {n["id"] for n in d["nodes"]}
    assert all(e["from"] in ids and e["to"] in ids for e in d["edges"])
    # every operator is reachable from a source and leads to the sink
    fwd = {e["from"] for e in d["edges"]}
    assert all(n["id"] in fwd for n in d["nodes"] if n["kind"] != "snk")
    assert d["path"]["endpoint_group"] == "zero"


def test_ops_view_pair_and_truncation(alu):
    pair = gd.ops_view(alu, end="zero", start="rb")
    assert {n["label"] for n in pair["nodes"] if n["kind"] == "src"} == {"rb"}
    small = gd.ops_view(alu, end="zero", max_ops=4)
    assert small["truncated"] and small["shown_ops"] == 4 and small["total_ops"] > 4
    assert any(n["crit"] for n in small["nodes"] if n["kind"] == "op")     # the critical path always stays
    with pytest.raises(gd.ViewError):
        gd.ops_view(alu, end="nope")


def test_views_honour_exceptions():
    tech = Tech.load("nangate45")
    rep = analyze_design([str(BENCH / "alu32.v")], tech, "alu32", keep_graph=True,
                         exceptions=Exceptions(false_paths=[{"from": "rb", "to": "zero"}]))
    ov = gd.overview(rep, focus="zero")
    assert "rb" not in {e["from"] for e in ov["edges"] if e["to"] == "zero"}
    gone = gd.ops_view(rep, end="zero", start="rb")
    assert gone["nodes"] == [] and gone["message"]
    # what-if re-analysis keeps the graph and applies the new rule
    base = analyze_design([str(BENCH / "alu32.v")], tech, "alu32", keep_graph=True)
    what = reanalyze(base, Exceptions(false_paths=[{"from": "rb", "to": "zero"}]))
    assert what.results["word"]._ctx is not None
    assert what.estimate["nominal_min_period_ps"] <= base.estimate["nominal_min_period_ps"]


def test_source_view_has_line_slack(alu):
    src = gd.source_view(alu)
    f = src["files"][0]
    assert f["name"] == "alu32.v" and f["lines"] and f["slack"]


# ------------------------------------------------------------------ request parsing
def test_exception_text_parser():
    d = gs.parse_exception_text("false_path a:b  # c\n\nmulticycle x*:y*:3\ndisable f.v:12\n")
    assert d == {"false_path": ["a:b"], "multicycle": ["x*:y*:3"], "disable": ["f.v:12"]}
    with pytest.raises(gs.BadRequest):
        gs.parse_exception_text("multicycle a:b")
    with pytest.raises(gs.BadRequest):
        gs.parse_exception_text("maybe a:b")


def test_build_args_reuses_cli_semantics():
    ns = gs.build_args({"files": "a.v\nb.v", "clock": "1000, clk2=400", "defines": ["W=8"], "tech": "sky130hd",
                        "exceptions": "false_path a:b"})
    assert ns.files == ["a.v", "b.v"] and ns.clock == ["1000", "clk2=400"] and ns.false_path == ["a:b"]
    from rtlq.cli import _exceptions, _fe, _tech

    tech = _tech(ns)
    assert tech.name == "sky130hd" and tech.period_for("clk2") == 400
    assert _fe(ns).defines == {"W": "8"} and _exceptions(ns).false_paths == [{"from": "a", "to": "b"}]
    with pytest.raises(gs.BadRequest):
        gs.build_args({"input_delay": "fast"})


def test_list_dir(tmp_path):
    (tmp_path / "a.v").write_text("module a; endmodule\n")
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "sub").mkdir()
    d = gs.list_dir(str(tmp_path))
    names = [e["name"] for e in d["entries"]]
    assert names == ["sub", "a.v"]                               # directories first, only RTL files
    assert "notes.txt" in [e["name"] for e in gs.list_dir(str(tmp_path), show_all=True)["entries"]]
    assert gs.list_dir(str(tmp_path / "a.v"))["path"] == str(tmp_path.resolve())


# ------------------------------------------------------------------ HTTP server
@pytest.fixture(scope="module")
def web():
    srv, app = gs.make_server("127.0.0.1", 0, token="testtoken")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    port = srv.server_address[1]

    def call(method, path, body=None, token="testtoken", headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        h = dict(headers or {})
        if token:
            h["X-RTLQ-Token"] = token
        data = None
        if body is not None:
            data = json.dumps(body)
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, data, h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, raw

    yield call, app, port
    srv.shutdown()
    srv.server_close()


def _json(resp):
    return json.loads(resp[1])


def test_server_access_control(web):
    call, app, port = web
    assert call("GET", "/api/info", token=None)[0] == 401
    assert call("GET", "/api/info", token="wrong")[0] == 401
    assert call("GET", "/api/info", headers={"Host": "evil.example.com"})[0] == 403      # DNS rebinding
    assert call("GET", "/", token=None)[0] == 403                                          # page needs the token
    st, html = call("GET", "/?t=testtoken", token=None)
    assert st == 200 and b'content="testtoken"' in html and b"__RTLQ_TOKEN__" not in html
    assert call("GET", "/static/app.js", token=None)[0] == 200
    assert call("GET", "/static/../server.py", token=None)[0] == 404
    assert call("POST", "/api/analyze", body={"files": []}, headers={"Content-Type": "text/plain"})[0] == 400
    assert _json(call("GET", "/api/info"))["version"]


def test_server_analysis_flow(web):
    call, app, port = web
    st, raw = call("POST", "/api/analyze", {"files": [str(BENCH / "alu32.v")], "fast": True})
    assert st == 202
    job = json.loads(raw)["job"]
    for _ in range(300):
        j = _json(call("GET", f"/api/job/{job}"))
        if j["state"] != "running":
            break
        time.sleep(0.2)
    assert j["state"] == "done", j
    sid = j["session"]
    s = _json(call("GET", f"/api/s/{sid}/summary"))
    assert s["top"] == "alu32" and s["endpoints"][0]["group"] == "zero"
    ov = _json(call("GET", f"/api/s/{sid}/overview"))
    assert ov["nodes"] and ov["edges"]
    ops = _json(call("GET", f"/api/s/{sid}/ops?end=zero"))
    assert any(n["crit"] for n in ops["nodes"])
    assert call("GET", f"/api/s/{sid}/ops?end=nope")[0] == 400
    assert call("GET", "/api/s/missing/summary")[0] == 404
    src = _json(call("GET", f"/api/s/{sid}/source"))
    assert src["files"][0]["name"] == "alu32.v"
    st, html = call("GET", f"/api/s/{sid}/export?fmt=html")
    assert st == 200 and b"RTL timing estimate" in html
    assert call("GET", f"/api/s/{sid}/export?fmt=json")[0] == 200

    # what-if: validated up front, then a new session that remembers its parent
    assert call("POST", f"/api/s/{sid}/whatif", {})[0] == 400
    st, raw = call("POST", f"/api/s/{sid}/whatif", {"false_paths": [{"from": "rb", "to": "zero"}]})
    assert st == 202
    wjob = json.loads(raw)["job"]
    for _ in range(300):
        w = _json(call("GET", f"/api/job/{wjob}"))
        if w["state"] != "running":
            break
        time.sleep(0.2)
    assert w["state"] == "done", w
    ws = _json(call("GET", f"/api/s/{w['session']}/summary"))
    assert ws["session"]["parent"] == sid and "false rb" in ws["session"]["label"]
    assert ws["estimate"]["nominal_min_period_ps"] <= s["estimate"]["nominal_min_period_ps"]


def _wait(call, job):
    for _ in range(300):
        j = _json(call("GET", f"/api/job/{job}"))
        if j["state"] != "running":
            return j
        time.sleep(0.2)
    raise AssertionError("job did not finish")


def test_server_suggestions_and_review(web, monkeypatch):
    call, app, port = web
    import rtlq.llm as llm

    job = json.loads(call("POST", "/api/analyze", {"files": [str(BENCH / "ripple_add32.v")], "fast": True})[1])["job"]
    sid = _wait(call, job)["session"]
    s = _json(call("GET", f"/api/s/{sid}/summary"))
    assert s["n_suggestions"] == 1 and s["suggestions"][0]["kind"] == "serial_chain"
    ops = _json(call("GET", f"/api/s/{sid}/ops?end=s"))
    assert [h["kind"] for h in ops["hints"]] == ["serial_chain"]
    sug = _json(call("GET", f"/api/s/{sid}/suggest"))
    assert sug["hints"] and sug["llm"] is None
    prompt = _json(call("GET", f"/api/s/{sid}/prompt"))["prompt"]
    assert prompt.startswith("# Instructions") and "rtl_sketch" in prompt

    # the Claude API is never called without the user's consent
    called = []
    monkeypatch.setattr(llm, "_call", lambda *a, **k: called.append(1) or ({}, {}))
    assert call("POST", f"/api/s/{sid}/review", {})[0] == 400 and not called
    # a pasted answer from another LLM: validated at once, then processed like an API answer
    assert call("POST", f"/api/s/{sid}/review", {"answer": "not json"})[0] == 400
    answer = {"summary": "ripple adder", "paths": [], "model_caveats": [], "quality_issues": [],
              "optimizations": [{"path_id": 1, "location": "ripple_add32.v:8", "technique": "use +",
                                 "description": "prefix adder", "expected_improvement_pct": 60,
                                 "changes_latency": False, "rtl_sketch": "assign s = a + b;"}]}
    st, raw = call("POST", f"/api/s/{sid}/review", {"answer": "```json\n" + json.dumps(answer) + "\n```"})
    assert st == 202
    j = _wait(call, json.loads(raw)["job"])
    assert j["state"] == "done" and j["session"] == sid and not called
    sug = _json(call("GET", f"/api/s/{sid}/suggest"))
    assert sug["llm"]["model"] == "external answer"
    assert sug["llm"]["review"]["optimizations"][0]["rtl_sketch"] == "assign s = a + b;"
    # with consent, the API path is used (stubbed here)
    monkeypatch.setattr(llm, "_call", lambda *a, **k: (dict(answer, summary="from api"), {"input_tokens": 1,
                                                                                         "output_tokens": 2}))
    j = _wait(call, json.loads(call("POST", f"/api/s/{sid}/review", {"consent": True})[1])["job"])
    assert j["state"] == "done"
    assert _json(call("GET", f"/api/s/{sid}/suggest"))["llm"]["review"]["summary"] == "from api"
    assert "llm" in _json(call("GET", "/api/info"))


def test_server_reports_errors_and_files(web, tmp_path):
    call, app, port = web
    bad = tmp_path / "bad.v"
    bad.write_text("module bad(input a; endmodule\n")
    job = json.loads(call("POST", "/api/analyze", {"files": [str(bad)]})[1])["job"]
    for _ in range(300):
        j = _json(call("GET", f"/api/job/{job}"))
        if j["state"] != "running":
            break
        time.sleep(0.2)
    assert j["state"] == "error" and j["error"]
    miss = json.loads(call("POST", "/api/analyze", {"files": [str(tmp_path / "nope.v")]})[1])["job"]
    for _ in range(100):
        j = _json(call("GET", f"/api/job/{miss}"))
        if j["state"] != "running":
            break
        time.sleep(0.1)
    assert j["state"] == "error" and "not found" in j["error"]
    fs = _json(call("GET", "/api/fs?path=" + str(tmp_path).replace("\\", "/")))
    assert [e["name"] for e in fs["entries"]] == ["bad.v"]
