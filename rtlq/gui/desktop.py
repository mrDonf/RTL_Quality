"""rtlq desktop application: the GUI in a native window (pywebview: WebView2 on Windows, WebKit on
macOS, GTK/Qt on Linux).

There is no web server and no network port: the page is loaded from memory and calls the Python
side directly through the pywebview JS bridge (`window.pywebview.api.call`), which routes to the
same `App.dispatch` as the optional web mode (`rtlq gui --web`).  Files are picked and exports saved
with the native dialogs.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

from .. import __version__
from . import graphdata as gd
from .server import STATIC, App, Raw

TITLE = "rtlq – RTL timing"
RTL_TYPES = ("RTL sources (*.v;*.sv;*.vh;*.svh;*.f;*.vlist)", "All files (*.*)")


def _config_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "rtlq"


def _load_prefs() -> dict:
    try:
        d = json.loads((_config_dir() / "gui.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def build_html(prefs: dict | None = None) -> str:
    """The single page with its stylesheet and script inlined (loaded from memory, no server)."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    js = (STATIC / "app.js").read_text(encoding="utf-8")
    prefs_js = json.dumps(prefs or {}).replace("</", "<\\/")
    html = html.replace("__RTLQ_TOKEN__", "__desktop__")
    html = html.replace('<link rel="stylesheet" href="/static/style.css">', "<style>\n" + css + "\n</style>")
    html = html.replace('<script src="/static/app.js"></script>',
                        "<script>window.RTLQ_PREFS = " + prefs_js + ";</script>\n<script>\n" + js + "\n</script>")
    return html


class Bridge:
    """Methods callable from the page (`window.pywebview.api.<name>`).  Attributes starting with an
    underscore are not exposed to JavaScript."""

    def __init__(self, app: App):
        self._app = app
        self._window = None
        self._prefs_lock = threading.Lock()

    # ---- API (same routes as the web mode)
    def call(self, method, path, query="", body=None):
        status, out = self._app.call(str(method), str(path), str(query or ""), body)
        if isinstance(out, Raw):
            return {"status": 400, "data": {"error": "use save_export for files"}}
        return {"status": status, "data": gd.clean(out)}

    # ---- native dialogs
    def pick_files(self):
        """Native open dialog; returns the chosen paths."""
        import webview

        res = self._window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=RTL_TYPES)
        return [str(p) for p in (res or [])]

    def save_export(self, sid, fmt):
        """Native save dialog for the HTML / JSON report; returns the written path or None."""
        import webview

        s = self._app.session(str(sid))
        raw = self._app.export(s, "json" if fmt == "json" else "html")
        res = self._window.create_file_dialog(webview.FileDialog.SAVE, save_filename=raw.name,
                                              file_types=("JSON (*.json)",) if fmt == "json" else ("HTML (*.html)",))
        if not res:
            return None
        path = res if isinstance(res, str) else res[0]
        Path(path).write_bytes(raw.data)
        return str(path)

    # ---- preferences (theme, language, last form) persisted in the user's config directory
    def save_prefs(self, prefs):
        if not isinstance(prefs, dict):
            return False
        with self._prefs_lock:
            d = _config_dir()
            d.mkdir(parents=True, exist_ok=True)
            (d / "gui.json").write_text(json.dumps(prefs, indent=1), encoding="utf-8")
        return True

    def quit(self):
        self._app.stop.set()
        if self._window is not None:
            self._window.destroy()
        return True


def _selftest(window, app: App, out_path: str):
    """RTLQ_GUI_SELFTEST=<file.json>: drive the real window, record what it shows, then close it."""
    res = {"ok": False, "checks": {}}

    def js(expr):
        return window.evaluate_js(expr)

    try:
        t0 = time.time()
        while time.time() - t0 < 180:
            try:
                if js("document.querySelectorAll('#svgReg .node').length") or js("!document.querySelector('#formError').hidden"):
                    break
            except Exception:  # noqa: BLE001 - page still loading
                pass
            time.sleep(0.5)
        c = res["checks"]
        c["reg_nodes"] = js("document.querySelectorAll('#svgReg .node').length")
        c["reg_edges"] = js("document.querySelectorAll('#svgReg path.edge.hit').length")
        c["desktop_mode"] = js("document.documentElement.classList.contains('desktop')")
        js("document.querySelector('.tab[data-tab=ops]').click()")
        time.sleep(1.5)
        c["ops_nodes"] = js("document.querySelectorAll('#svgOps .node').length")
        c["ops_crit"] = js("document.querySelectorAll('#svgOps .node.crit').length")
        js("document.querySelector('.tab[data-tab=sug]').click()")
        time.sleep(1.0)
        c["suggestion_cards"] = js("document.querySelectorAll('#v-sug .hcard').length")
        js("document.querySelector('.tab[data-tab=reg]').click()")
        time.sleep(0.5)
        c["title"] = js("document.querySelector('#designChip').textContent")
        c["errors"] = js("window.__rtlqErrors || []")
        res["ok"] = bool(c["reg_nodes"]) and not c["errors"]
        if os.environ.get("RTLQ_GUI_SELFTEST_HOLD"):
            Path(out_path + ".ready").write_text("1", encoding="utf-8")     # e.g. for a screenshot
            time.sleep(float(os.environ["RTLQ_GUI_SELFTEST_HOLD"]))
    except Exception as exc:  # noqa: BLE001
        res["error"] = repr(exc)
    Path(out_path).write_text(json.dumps(res, indent=1), encoding="utf-8")
    window.destroy()


def _set_window_icon():
    """Windows: give the window the rtlq icon (a Python install would otherwise show python.exe's)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        ico = STATIC / "rtlq.ico"
        user32 = ctypes.windll.user32
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
        hwnd = user32.FindWindowW(None, TITLE)
        if not hwnd or not ico.exists():
            return
        for which, size in ((0, 16), (1, 32)):                       # ICON_SMALL, ICON_BIG
            h = user32.LoadImageW(None, str(ico), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            if h:
                user32.SendMessageW(hwnd, 0x0080, which, h)              # WM_SETICON
    except Exception:  # noqa: BLE001 - cosmetic only
        pass


def _fatal(msg: str):
    """Report a start-up error even when there is no console (packaged, windowed app)."""
    if sys.stderr is not None:
        print(f"rtlq gui: {msg}", file=sys.stderr)
    if sys.platform == "win32" and (sys.stderr is None or getattr(sys, "frozen", False)):
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, msg, TITLE, 0x10)
        except Exception:  # noqa: BLE001
            pass


def run(initial: dict | None = None, debug: bool = False) -> int:
    """Open the desktop window (blocks until it is closed)."""
    try:
        import webview
    except ImportError:
        _fatal("the desktop app needs pywebview: pip install pywebview  (or run `rtlq gui --web` to use the browser)")
        return 2
    app = App("desktop", initial)
    if initial and initial.get("autorun") and (initial.get("files") or initial.get("filelist")):
        try:
            app.auto_job = app.start_analysis(initial).id
        except Exception as exc:  # noqa: BLE001
            app.initial = dict(initial, error=str(exc))
    bridge = Bridge(app)
    width, height = 1480, 920
    try:                                             # fit the window to the screen (high-DPI laptops)
        scr = webview.screens[0]
        width, height = min(width, int(scr.width * 0.94)), min(height, int(scr.height * 0.9))
    except Exception:  # noqa: BLE001
        pass
    window = webview.create_window(TITLE, html=build_html(_load_prefs()), js_api=bridge, width=width, height=height,
                                   min_size=(900, 600), text_select=True, background_color="#14171c")
    bridge._window = window
    window.events.shown += _set_window_icon
    test_out = os.environ.get("RTLQ_GUI_SELFTEST")
    try:
        if test_out:
            webview.start(_selftest, (window, app, test_out), debug=debug)
        else:
            webview.start(debug=debug)
    except Exception as exc:  # noqa: BLE001
        _fatal(f"could not open the window: {exc}\n(on Windows the Microsoft Edge WebView2 runtime is required)")
        return 2
    return 0


def main(argv=None) -> int:
    """`rtlq-gui` launcher (and the packaged app): same options as `rtlq gui`."""
    from ..yosys import FROZEN_YOSYS_FLAG, run_frozen_yosys

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == [FROZEN_YOSYS_FLAG]:                  # packaged app started as the Yosys child process
        return run_frozen_yosys(argv[1:])
    from ..cli import main as cli_main

    return cli_main(["gui", *argv])


if __name__ == "__main__":
    sys.exit(main())


__all__ = ["run", "main", "build_html", "Bridge", "__version__"]
