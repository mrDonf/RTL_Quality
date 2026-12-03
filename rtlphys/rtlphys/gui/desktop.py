"""rtlphys desktop app: native window (pywebview: WebView2 on Windows, GTK/Qt/WebKit elsewhere).

No web server and no network port: the page is built in memory and calls Python through the
pywebview JS bridge (`window.pywebview.api.<method>`).  The flow itself runs through the same
entry point as the command line (inside WSL on Windows).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

STATIC = Path(__file__).resolve().parent / "static"
PKG = Path(__file__).resolve().parent.parent
TITLE = "rtlphys - physical-aware RTL quality"


def _config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "rtlphys"


def build_html() -> str:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    html = html.replace('<link rel="stylesheet" href="style.css">', "<style>\n" + css + "\n</style>")
    html = html.replace('<script src="app.js"></script>', "<script>\n" + js + "\n</script>")
    return html


def _local(p: str) -> str:
    from ..agent import local_path
    return local_path(p)


class Job:
    def __init__(self, kind: str):
        self.id = uuid.uuid4().hex[:8]
        self.kind = kind
        self.log: list[str] = []
        self.status = "running"
        self.result = None
        self.error = None
        self.t0 = time.time()

    def view(self, since: int = 0) -> dict:
        return {"id": self.id, "kind": self.kind, "status": self.status, "log": self.log[since:],
                "n": len(self.log), "result": self.result, "error": self.error,
                "seconds": round(time.time() - self.t0, 1)}


class Bridge:
    """Methods callable from JavaScript.  Underscore attributes are not exposed."""

    def __init__(self, initial: str | None = None):
        self._window = None
        self._jobs: dict[str, Job] = {}
        self._initial = initial

    # ------------------------------------------------------------------ results
    def initial(self):
        return self._initial

    def load_result(self, path):
        p = Path(_local(str(path)))
        if p.is_dir():
            p = p / "result.json"
        r = json.loads(p.read_text(encoding="utf-8"))
        r["_path"] = str(p)
        rev = p.parent / "review.json"
        if rev.exists():
            try:
                r["_review"] = json.loads(rev.read_text(encoding="utf-8"))
            except ValueError:
                pass
        self._remember(str(p))
        return r

    def pick_result(self):
        import webview
        res = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=False,
                                              file_types=("rtlphys result (result.json)", "All files (*.*)"))
        return str(res[0]) if res else None

    def pick_files(self, kind="rtl"):
        import webview
        types = ("RTL sources (*.v;*.sv;*.vh;*.svh)", "All files (*.*)") if kind == "rtl" else \
            ("File lists (*.f;*.vlist)", "All files (*.*)") if kind == "f" else ("SDC (*.sdc)", "All files (*.*)")
        res = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=(kind == "rtl"), file_types=types)
        return [str(x) for x in (res or [])]

    def pick_folder(self):
        import webview
        res = self._window.create_file_dialog(webview.FileDialog.FOLDER)
        return str(res[0]) if res else None

    def read_source(self, path):
        p = Path(_local(str(path)))
        try:
            return {"path": str(p), "text": p.read_text(encoding="utf-8", errors="replace")}
        except OSError as e:
            return {"path": str(p), "error": str(e)}

    def open_in_editor(self, path, line=1):
        p = _local(str(path))
        code = shutil.which("code")
        try:
            if code:
                subprocess.Popen([code, "-g", f"{p}:{int(line)}"], shell=(sys.platform == "win32"))
            elif sys.platform == "win32":
                os.startfile(p)  # noqa: S606 - opens the user's own file
            else:
                subprocess.Popen(["xdg-open", p])
            return True
        except OSError:
            return False

    def recent(self):
        try:
            return json.loads((_config_dir() / "recent.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _remember(self, path: str):
        d = _config_dir()
        d.mkdir(parents=True, exist_ok=True)
        cur = [x for x in self.recent() if x != path]
        (d / "recent.json").write_text(json.dumps([path] + cur[:9]), encoding="utf-8")

    # ------------------------------------------------------------------ jobs
    def job(self, jid, since=0):
        j = self._jobs.get(str(jid))
        return j.view(int(since)) if j else {"status": "unknown"}

    def start_run(self, form):
        """form: files[], filelist, top, period, sdc, mode, netlist, util, ar, grt, out"""
        j = Job("run")
        self._jobs[j.id] = j
        args = ["run"]
        args += list(form.get("files") or [])
        if form.get("filelist"):
            args += ["-f", form["filelist"]]
        for k, flag in (("top", "--top"), ("period", "--period"), ("sdc", "--sdc"), ("mode", "--mode"), ("netlist", "--netlist"),
                        ("util", "--util"), ("ar", "--ar"), ("platform", "--platform")):
            if form.get(k) not in (None, ""):
                args += [flag, str(form[k])]
        if form.get("grt"):
            args.append("--grt")
        out = form.get("out") or str(Path.cwd() / "runs" / (form.get("top") or "design"))
        args += ["-o", out, "--json"]

        def work():
            try:
                cmd = [sys.executable, str(PKG / "__main__.py"), *args]
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                     encoding="utf-8", errors="replace", cwd=str(PKG.parent),
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                out_lines = []
                t = threading.Thread(target=lambda: out_lines.extend(p.stdout.read().splitlines()), daemon=True)
                t.start()
                for line in p.stderr:
                    j.log.append(line.rstrip())
                p.wait()
                t.join()
                if p.returncode != 0:
                    j.status, j.error = "failed", "\n".join(j.log[-20:])
                    return
                j.result = str(Path(_local(out)) / "result.json")
                j.status = "done"
            except Exception as e:  # noqa: BLE001
                j.status, j.error = "failed", repr(e)

        threading.Thread(target=work, daemon=True).start()
        return j.id

    def start_review(self, result_path, allow_runs=False, effort="high", max_runs=3):
        j = Job("review")
        self._jobs[j.id] = j

        def work():
            try:
                from .. import agent
                res = agent.review(Path(_local(str(result_path))), effort=str(effort),
                                   allow_runs=bool(allow_runs), max_runs=int(max_runs),
                                   log=lambda s: j.log.append(s))
                out = Path(_local(str(result_path))).parent / "review.json"
                out.write_text(json.dumps(res, indent=1), encoding="utf-8")
                j.result = res
                j.status = "done"
            except Exception as e:  # noqa: BLE001
                j.status, j.error = "failed", str(e)

        threading.Thread(target=work, daemon=True).start()
        return j.id

    def export_prompt(self, result_path):
        from .. import agent
        return agent.export_prompt(Path(_local(str(result_path))))

    def quit(self):
        if self._window is not None:
            self._window.destroy()
        return True


def _selftest(window, out_path: str):
    """RTLPHYS_GUI_SELFTEST=<file.json>: drive the window with the given result, record what it
    shows, then close."""
    res = {"ok": False, "checks": {}}

    def js(expr):
        return window.evaluate_js(expr)

    try:
        t0 = time.time()
        while time.time() - t0 < 60:
            try:
                if js("!!(window.RP && window.RP.result)"):
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.4)
        c = res["checks"]
        c["design"] = js("document.querySelector('#designChip').textContent")
        c["prediction_cards"] = js("document.querySelectorAll('#v-overview .card').length")
        js("RP.tab('layout')")
        time.sleep(0.8)
        c["heat_drawn"] = js("RP.heatDrawn === true")
        c["hot_bins"] = js("Object.keys(RP.result.congestion_bins||{}).length")
        c["bin_click_lines"] = js("RP.selectHottestBin()")
        js("RP.tab('paths')")
        time.sleep(0.4)
        c["path_rows"] = js("document.querySelectorAll('#pathTable tbody tr').length")
        c["open_src"] = js("RP.openFirstLine()")
        time.sleep(1.5)
        js("RP.tab('rtl')")
        time.sleep(0.5)
        c["src_lines"] = js("document.querySelectorAll('#code .ln').length")
        c["marked_lines"] = js("document.querySelectorAll('#code .ln.crit, #code .ln.cong').length")
        c["errors"] = js("window.__rpErrors || []")
        res["ok"] = bool(c["heat_drawn"]) and c["src_lines"] > 0 and not c["errors"]
        tab = os.environ.get("RTLPHYS_GUI_TAB")
        if tab:                                   # leave the window on a given tab (screenshots)
            js(f"RP.tab({json.dumps(tab)})")
            if tab == "layout":
                js("RP.selectHottestBin()")
            time.sleep(0.8)
        if os.environ.get("RTLPHYS_GUI_SELFTEST_HOLD"):
            Path(out_path + ".ready").write_text("1", encoding="utf-8")
            time.sleep(float(os.environ["RTLPHYS_GUI_SELFTEST_HOLD"]))
    except Exception as exc:  # noqa: BLE001
        res["error"] = repr(exc)
    Path(out_path).write_text(json.dumps(res, indent=1), encoding="utf-8")
    window.destroy()


def main(result: str | None = None) -> int:
    try:
        import webview
    except ImportError:
        print("the desktop app needs pywebview: pip install pywebview", file=sys.stderr)
        return 2
    bridge = Bridge(result)
    window = webview.create_window(TITLE, html=build_html(), js_api=bridge, width=1440, height=900,
                                   min_size=(980, 640), text_select=True)
    bridge._window = window
    st = os.environ.get("RTLPHYS_GUI_SELFTEST")
    if st:
        webview.start(_selftest, (window, st))
    else:
        webview.start()
    return 0
