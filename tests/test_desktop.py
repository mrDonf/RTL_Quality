"""Desktop app (rtlq gui): the page is self-contained, the JS bridge routes to the same API as the
web mode, preferences persist, and the packaged executable can run Yosys as its own child process.
No window is opened (CI has no display); the real window is checked by packaging/build_app.py --test."""

import json
import sys
import time
from pathlib import Path

from rtlq.gui import desktop
from rtlq.gui.server import App

BENCH = Path(__file__).resolve().parents[1] / "examples" / "bench"


def test_page_is_self_contained():
    html = desktop.build_html({"lang": "vi"})
    assert "/static/" not in html and "__RTLQ_TOKEN__" not in html
    assert 'content="__desktop__"' in html                 # front end switches to the JS bridge
    assert 'window.RTLQ_PREFS = {"lang": "vi"}' in html
    assert "<style>" in html and "const DESKTOP" in html


def test_bridge_routes_to_the_api():
    app = App("desktop")
    b = desktop.Bridge(app)
    info = b.call("GET", "info")
    assert info["status"] == 200 and info["data"]["version"]
    assert b.call("GET", "s/nope/summary")["status"] == 404
    assert b.call("POST", "analyze", "", "not a dict")["status"] == 400
    r = b.call("POST", "analyze", "", {"files": [str(BENCH / "alu32.v")], "fast": True})
    assert r["status"] == 202
    job = r["data"]["job"]
    for _ in range(300):
        j = b.call("GET", f"job/{job}")["data"]
        if j["state"] != "running":
            break
        time.sleep(0.2)
    assert j["state"] == "done", j
    sid = j["session"]
    ops = b.call("GET", f"s/{sid}/ops", "end=zero&max=60")
    assert ops["status"] == 200 and any(n["crit"] for n in ops["data"]["nodes"])
    json.dumps(ops)                                          # what pywebview sends back to the page
    assert b.call("GET", f"s/{sid}/export", "fmt=html")["status"] == 400   # files go through save_export
    raw = app.export(app.session(sid), "json")
    assert raw.name == "rtlq_alu32.json" and json.loads(raw.data)["top"] == "alu32"


def test_preferences_are_saved_in_the_config_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "_config_dir", lambda: tmp_path / "rtlq")
    b = desktop.Bridge(App("desktop"))
    assert b.save_prefs({"lang": "vi", "theme": "dark"})
    assert desktop._load_prefs() == {"lang": "vi", "theme": "dark"}
    assert not b.save_prefs("nope")


def test_packaged_app_runs_yosys_as_its_own_child(monkeypatch):
    from rtlq import yosys

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("RTLQ_YOSYS", raising=False)
    assert yosys.find_yosys() == [sys.executable, yosys.FROZEN_YOSYS_FLAG]
    seen = []
    monkeypatch.setattr(yosys, "run_frozen_yosys", lambda argv: seen.append(argv) or 0)
    assert desktop.main([yosys.FROZEN_YOSYS_FLAG, "-V"]) == 0 and seen == [["-V"]]


def test_gui_command_defaults_to_the_desktop_window(monkeypatch):
    from rtlq import cli

    called = {}
    monkeypatch.setattr(desktop, "run", lambda initial, debug=False: called.setdefault("desktop", initial) and 0)
    import rtlq.gui.server as srv

    monkeypatch.setattr(srv, "serve", lambda *a, **k: called.setdefault("web", True) and 0)
    cli.main(["gui", str(BENCH / "alu32.v")])
    assert called["desktop"]["autorun"] and "web" not in called
    cli.main(["gui", "--web", "--no-browser"])
    assert called["web"]
