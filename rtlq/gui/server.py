"""Local web server of the rtlq GUI (standard library only).

The server runs on the user's machine, binds to 127.0.0.1 and is protected against other web pages
(and DNS rebinding): every API call needs a random per-run token, and the Host header must be the
local address.  It lists directories so that the page can pick RTL files on this machine - that is
why the token matters.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import secrets
import socket
import sys
import threading
import time
import traceback
import webbrowser
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .. import __version__
from . import graphdata as gd

STATIC = Path(__file__).parent / "static"
MAX_SESSIONS = 4
SRC_EXT = {".v", ".sv", ".vh", ".svh", ".f", ".vlist", ".vf"}


class Busy(Exception):
    pass


class Raw:
    """A non-JSON API answer (export file): bytes, media type, suggested file name."""

    def __init__(self, data: bytes, ctype: str, name: str):
        self.data, self.ctype, self.name = data, ctype, name


class NotFound(Exception):
    pass


class BadRequest(Exception):
    pass


# --------------------------------------------------------------------------- jobs and sessions
class Job:
    def __init__(self, jid: str, kind: str):
        self.id, self.kind = jid, kind
        self.state = "running"              # running | done | error
        self.stage = "queued"
        self.t0 = time.time()
        self.t1 = None
        self.error = None
        self.session = None

    def info(self) -> dict:
        end = self.t1 or time.time()
        return {"id": self.id, "kind": self.kind, "state": self.state, "stage": self.stage,
                "elapsed_s": round(end - self.t0, 1), "error": self.error, "session": self.session}


class Session:
    def __init__(self, sid: str, rep, req: dict, parent: str | None = None, label: str = ""):
        self.id, self.rep, self.req, self.parent, self.label = sid, rep, req, parent, label
        self.lock = threading.RLock()       # the STA of a session is not thread-safe
        self.created = time.time()

    def info(self) -> dict:
        e = self.rep.estimate
        return {"id": self.id, "top": self.rep.top, "parent": self.parent, "label": self.label,
                "min_period_ps": e.get("nominal_min_period_ps"), "wns_ps": e.get("wns_ps"),
                "created": self.created}


def _short_error(exc: BaseException) -> str:
    txt = str(exc).strip() or exc.__class__.__name__
    lines = [ln for ln in txt.splitlines() if ln.strip()]
    return "\n".join(lines[-14:])[:2500]


def _split(v) -> list:
    if v is None:
        return []
    if isinstance(v, str):
        return [x.strip() for x in re.split(r"[\n,;]+", v) if x.strip()]
    return [str(x).strip() for x in v if str(x).strip()]


def parse_exception_text(text: str) -> dict:
    """GUI exception box -> {'false_path': [...], 'multicycle': [...], 'disable': [...]} in CLI syntax.

        false_path  from:to            multicycle  from:to:N            disable  pattern-or-file:line
    """
    out = {"false_path": [], "multicycle": [], "disable": []}
    for n, raw in enumerate((text or "").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        kw, _, rest = line.partition(" ")
        rest = rest.strip()
        k = kw.lower().replace("-", "_")
        if k in ("false_path", "false", "fp"):
            out["false_path"].append(rest)
        elif k in ("multicycle", "mc", "multicycle_path"):
            if rest.count(":") < 2:
                raise BadRequest(f"exceptions line {n}: multicycle needs from:to:N")
            out["multicycle"].append(rest)
        elif k in ("disable", "disable_cell"):
            out["disable"].append(rest)
        else:
            raise BadRequest(f"exceptions line {n}: unknown keyword '{kw}' (false_path, multicycle, disable)")
    return out


def build_args(req: dict) -> argparse.Namespace:
    """JSON request of the GUI -> the namespace the command-line front end would have produced."""
    exc = parse_exception_text(req.get("exceptions", ""))
    clocks = _split(req.get("clock"))
    return argparse.Namespace(
        cmd="analyze", files=_split(req.get("files")), filelist=_split(req.get("filelist")),
        top=(req.get("top") or "").strip() or None, tech=(req.get("tech") or "nangate45").strip(),
        clock=clocks or None,
        input_delay=_float(req.get("input_delay")), output_delay=_float(req.get("output_delay")),
        ignore_io=bool(req.get("ignore_io")), define=_split(req.get("defines")), include=_split(req.get("includes")),
        libdir=_split(req.get("libdirs")), libext=[], arch=[], gate=[], no_datapath_merge=False,
        frontend=req.get("frontend") or "auto", ignore_unknown_modules=bool(req.get("ignore_unknown_modules")),
        blackbox_setup=None, blackbox_clk_to_out=None, calib=None,
        false_path=exc["false_path"], multicycle=exc["multicycle"], disable=exc["disable"], exceptions=None)


def _float(v):
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        raise BadRequest(f"not a number: {v!r}") from None


class App:
    def __init__(self, token: str, initial: dict | None = None):
        self.token = token
        self.initial = initial or {}
        self.sessions: OrderedDict[str, Session] = OrderedDict()
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.running: Job | None = None
        self.auto_job: str | None = None
        self.stop = threading.Event()

    # ------------------------------------------------------------------ jobs
    def _start(self, kind: str, fn, *a) -> Job:
        with self.lock:
            if self.running and self.running.state == "running":
                raise Busy("an analysis is already running")
            job = Job(secrets.token_hex(4), kind)
            self.jobs[job.id] = job
            self.running = job
        threading.Thread(target=self._run, args=(job, fn) + a, daemon=True).start()
        return job

    def _run(self, job: Job, fn, *a):
        try:
            res = fn(job, *a)
            if isinstance(res, str):                 # the job updated an existing session in place
                job.session = res
                job.state = "done"
                return
            rep, req, parent, label = res
            sid = secrets.token_hex(4)
            with self.lock:
                self.sessions[sid] = Session(sid, rep, req, parent, label)
                while len(self.sessions) > MAX_SESSIONS:
                    old = next(iter(self.sessions))
                    if old == parent and len(self.sessions) > 1:
                        self.sessions.move_to_end(old)
                        old = next(iter(self.sessions))
                    self.sessions.pop(old)
            job.session = sid
            job.state = "done"
        except (Exception, SystemExit) as exc:  # noqa: BLE001  (CLI helpers raise SystemExit with a message)
            job.state = "error"
            job.error = _short_error(exc)
            if os.environ.get("RTLQ_DEBUG"):
                traceback.print_exc()
        finally:
            job.t1 = time.time()
            job.stage = "done" if job.state == "done" else "failed"

    def start_analysis(self, req: dict) -> Job:
        return self._start("analyze", self._analyze, req)

    def _analyze(self, job: Job, req: dict):
        from ..analyze import analyze_design
        from ..cli import _exceptions, _expand_inputs, _fe, _tech

        ns = build_args(req)
        _expand_inputs(ns)
        for f in ns.files:
            if not Path(f).is_file():
                raise BadRequest(f"file not found: {f}")
        tech, fe, exc = _tech(ns), _fe(ns), _exceptions(ns)
        modes = ("word",) if req.get("fast") else ("word", "sog")
        rep = analyze_design(ns.files, tech, ns.top, modes=modes, top_k=8, exceptions=exc, fe_opts=fe,
                             group_paths=True, keep_graph=True, progress=lambda s: setattr(job, "stage", s))
        used = dict(req)
        used["files"] = ns.files
        return rep, used, None, ""

    def start_whatif(self, sid: str, body: dict) -> Job:
        from ..sta import Exceptions

        s = self.session(sid)
        extra = Exceptions()
        try:
            for r in body.get("false_paths", []):
                extra.false_paths.append({"from": r.get("from") or "*", "to": r.get("to") or "*"})
            for r in body.get("multicycle", []):
                extra.multicycle.append({"from": r.get("from") or "*", "to": r.get("to") or "*",
                                         "cycles": max(2, int(r.get("cycles", 2)))})
        except (AttributeError, TypeError, ValueError):
            raise BadRequest("malformed exception list") from None
        extra.disable_cells += [str(x) for x in body.get("disable", [])]
        if extra.empty() and not body.get("replace"):
            raise BadRequest("no exception given")
        return self._start("whatif", self._whatif, s, extra, bool(body.get("replace")))

    def _whatif(self, job: Job, s: Session, extra, replace: bool):
        from ..analyze import reanalyze

        job.stage = "timing"
        with s.lock:
            rep = reanalyze(s.rep, extra, replace=replace)
        label = ", ".join([f"false {r['from']}→{r['to']}" for r in extra.false_paths] +
                          [f"mc{r['cycles']} {r['from']}→{r['to']}" for r in extra.multicycle] +
                          [f"disable {p}" for p in extra.disable_cells]) or "reset"
        return rep, s.req, s.id, label

    def start_review(self, sid: str, body: dict) -> Job:
        """LLM review of a session: through the Claude API, or from the pasted `answer` of any LLM."""
        s = self.session(sid)
        answer = body.get("answer")
        if answer is not None:
            from ..llm import parse_answer

            try:
                parse_answer(answer)                 # reject a malformed paste at once
            except ValueError as exc:
                raise BadRequest(str(exc)) from None
        elif not body.get("consent"):
            raise BadRequest("sending the design to the Claude API needs the user's consent")
        return self._start("review", self._review, s, answer)

    def _review(self, job: Job, s: Session, answer):
        from ..llm import review

        job.stage = "llm" if answer is None else "timing"
        with s.lock:
            out = review(s.rep, answer=answer)
            if out.get("error"):
                raise RuntimeError(out["error"])
            s.rep.llm = out
        return s.id

    # --------------------------------------------------------------- API (transport-independent)
    def call(self, method: str, path: str, query: str = "", body: dict | None = None) -> tuple[int, object]:
        """One API call with errors mapped to HTTP-like status codes: what the desktop app's JS bridge
        uses (no network involved); the web mode goes through `dispatch` too."""
        try:
            if body is not None and not isinstance(body, dict):
                raise BadRequest("JSON object expected")
            return self.dispatch(method, path, parse_qs(query or ""), body)
        except NotFound as e:
            return 404, {"error": str(e)}
        except Busy as e:
            return 409, {"error": str(e)}
        except (BadRequest, gd.ViewError) as e:
            return 400, {"error": str(e)}
        except Exception as e:  # noqa: BLE001
            if os.environ.get("RTLQ_DEBUG"):
                traceback.print_exc()
            return 500, {"error": f"{e.__class__.__name__}: {e}"}

    def dispatch(self, method: str, path: str, q: dict, body: dict | None = None) -> tuple[int, object]:
        """Route one API request: (status, JSON-able object or Raw)."""
        one = lambda k, d=None: (q.get(k) or [d])[0]  # noqa: E731
        body = body or {}
        parts = path.strip("/").split("/")
        if method == "GET" and parts == ["info"]:
            return 200, self.info()
        if method == "GET" and parts == ["fs"]:
            return 200, list_dir(one("path"), one("all") == "1")
        if method == "POST" and parts == ["analyze"]:
            return 202, {"job": self.start_analysis(body).id}
        if method == "GET" and len(parts) == 2 and parts[0] == "job":
            job = self.jobs.get(parts[1])
            if job is None:
                raise NotFound("unknown job")
            return 200, job.info()
        if method == "POST" and parts == ["quit"]:
            self.stop.set()
            return 200, {"ok": True}
        if len(parts) == 3 and parts[0] == "s":
            return self._session_api(method, self.session(parts[1]), parts[2], one, body)
        raise NotFound(f"no such API: {path}")

    def export(self, s: "Session", fmt: str) -> "Raw":
        from ..report import format_html

        rep = s.rep
        with s.lock:
            if fmt == "json":
                return Raw(json.dumps(rep.to_dict(), indent=1, default=str).encode("utf-8"), "application/json",
                           f"rtlq_{rep.top}.json")
            return Raw(format_html(rep).encode("utf-8"), "text/html; charset=utf-8", f"rtlq_{rep.top}.html")

    def _session_api(self, method, s: "Session", what: str, one, body: dict):
        rep = s.rep
        mode = one("mode")
        if method == "POST" and what == "whatif":
            return 202, {"job": self.start_whatif(s.id, body).id}
        if method == "POST" and what == "review":
            return 202, {"job": self.start_review(s.id, body).id}
        if method != "GET":
            raise NotFound(what)
        if what == "export":
            return 200, self.export(s, one("fmt", "html"))
        with s.lock:
            if what == "summary":
                d = gd.summary(rep, mode)
                d["session"] = s.info()
                d["request"] = s.req
                d["parent"] = None
                if s.parent and s.parent in self.sessions:
                    d["parent"] = self.sessions[s.parent].info()
                return 200, d
            if what == "overview":
                return 200, gd.overview(rep, mode, n_end=int(one("n", 16)), n_src=int(one("src", 3)),
                                        focus=one("focus") or None, direction=one("dir", "in"))
            if what == "ops":
                return 200, gd.ops_view(rep, mode, end=one("end"), start=one("start") or None,
                                        max_ops=max(20, min(2000, int(one("max", 220)))))
            if what == "source":
                return 200, gd.source_view(rep, mode)
            if what == "suggest":
                return 200, {"hints": rep.suggestions, "llm": rep.llm}
            if what == "prompt":
                from ..llm import build_review_prompt

                return 200, {"prompt": build_review_prompt(rep, 5)}
        raise NotFound(what)

    # --------------------------------------------------------------- sessions
    def session(self, sid: str) -> Session:
        s = self.sessions.get(sid)
        if s is None:
            raise NotFound(f"unknown session {sid} (it may have been evicted: only the last "
                           f"{MAX_SESSIONS} analyses are kept)")
        return s

    def info(self) -> dict:
        from ..tech import Tech, available_techs

        techs = []
        for n in available_techs():
            try:
                t = Tech.load(n)
                techs.append({"name": n, "description": str(t.cfg.get("description", ""))[:90],
                              "calibrated": bool(t.cfg.get("calibration")), "period_ps": t.period})
            except Exception:  # noqa: BLE001
                continue
        root = Path(__file__).resolve().parents[2]
        examples = []
        for d in sorted((root / "examples" / "bench").glob("*.v")) if (root / "examples" / "bench").is_dir() else []:
            examples.append({"name": d.stem, "files": [str(d)], "top": d.stem})
        mac = root / "examples" / "sv_mac" / "mac.f"
        if mac.is_file():
            examples.insert(0, {"name": "sv_mac (SystemVerilog)", "filelist": str(mac), "top": "mac_top"})
        from ..cpu import cpu_budget

        import importlib.util

        llm = {"sdk": importlib.util.find_spec("anthropic") is not None,
               "key": bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))}
        return {"version": __version__, "techs": techs, "examples": examples, "cwd": os.getcwd(), "llm": llm,
                "initial": self.initial, "auto_job": self.auto_job, "cpus": cpu_budget(),
                "sessions": [s.info() for s in self.sessions.values()], "platform": sys.platform}


# --------------------------------------------------------------------------- file browser
def list_dir(path: str | None, show_all: bool = False) -> dict:
    if path == "@drives":
        drives = [f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")]
        return {"path": "@drives", "parent": None, "entries": [{"name": d, "dir": True, "path": d} for d in drives],
                "drives": drives}
    p = Path(path).expanduser() if path else Path.cwd()
    try:
        p = p.resolve()
        if p.is_file():
            p = p.parent
        if not p.is_dir():
            raise NotFound(f"not a directory: {path}")
        entries = []
        with os.scandir(p) as it:
            for e in it:
                try:
                    is_dir = e.is_dir()
                except OSError:
                    continue
                ext = os.path.splitext(e.name)[1].lower()
                if is_dir:
                    if e.name.startswith(".") and not show_all:
                        continue
                elif not show_all and ext not in SRC_EXT:
                    continue
                entries.append({"name": e.name, "dir": is_dir, "path": str(Path(e.path)),
                                "size": None if is_dir else e.stat().st_size})
        entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    except PermissionError:
        raise BadRequest(f"permission denied: {p}") from None
    drives = [f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if os.path.exists(f"{c}:\\")] if sys.platform == "win32" else []
    parent = str(p.parent) if p.parent != p else ("@drives" if sys.platform == "win32" else None)
    return {"path": str(p), "parent": parent, "entries": entries[:3000], "truncated": len(entries) > 3000,
            "drives": drives}


# --------------------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "rtlq-gui"
    protocol_version = "HTTP/1.1"
    app: App = None            # set by serve()
    allowed_hosts: set = set()

    def log_message(self, fmt, *args):  # noqa: D401 - silence the default access log
        if os.environ.get("RTLQ_DEBUG"):
            sys.stderr.write("gui: " + (fmt % args) + "\n")

    # ---- helpers
    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(gd.clean(obj), default=str).encode("utf-8"))

    def _err(self, code: int, msg: str):
        self._json({"error": msg}, code)

    def _host_ok(self) -> bool:
        return not self.allowed_hosts or (self.headers.get("Host") or "").lower() in self.allowed_hosts

    def _token_ok(self, q) -> bool:
        tok = self.headers.get("X-RTLQ-Token") or (q.get("t") or [""])[0]
        return bool(tok) and secrets.compare_digest(tok, self.app.token)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            raise BadRequest("request too large")
        if n == 0:
            return {}
        if "json" not in (self.headers.get("Content-Type") or ""):
            raise BadRequest("JSON body expected")
        try:
            d = json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            raise BadRequest("invalid JSON") from None
        if not isinstance(d, dict):
            raise BadRequest("JSON object expected")
        return d

    # ---- dispatch
    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _handle(self, method: str):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if not self._host_ok():
                return self._err(403, "bad Host header")
            if u.path in ("/", "/index.html"):
                if not self._token_ok(q):
                    return self._send(403, b"Open the address printed by `rtlq gui` (it contains the access token).",
                                      "text/plain; charset=utf-8")
                html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__RTLQ_TOKEN__", self.app.token)
                return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            if u.path.startswith("/static/"):
                name = u.path[len("/static/"):]
                f = (STATIC / name).resolve()
                if STATIC.resolve() not in f.parents or not f.is_file():
                    return self._err(404, "not found")
                ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype.endswith(("javascript", "json")):
                    ctype += "; charset=utf-8"
                return self._send(200, f.read_bytes(), ctype)
            if u.path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            if not u.path.startswith("/api/"):
                return self._err(404, "not found")
            if not self._token_ok(q):
                return self._err(401, "missing or wrong access token")
            self._api(method, u.path[5:], q)
        except NotFound as e:
            self._err(404, str(e))
        except Busy as e:
            self._err(409, str(e))
        except (BadRequest, gd.ViewError) as e:
            self._err(400, str(e))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            if os.environ.get("RTLQ_DEBUG"):
                traceback.print_exc()
            self._err(500, f"{e.__class__.__name__}: {e}")

    def _api(self, method: str, path: str, q: dict):
        body = self._body() if method == "POST" else None
        status, out = self.app.dispatch(method, path, q, body)
        if isinstance(out, Raw):
            return self._send(status, out.data, out.ctype, {"Content-Disposition": f'attachment; filename="{out.name}"'})
        return self._json(out, status)


# --------------------------------------------------------------------------- entry point
def _free_port(host: str, start: int) -> int:
    if start == 0:
        return 0
    for p in range(start, start + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, p))
                return p
            except OSError:
                continue
    return 0


def make_server(host: str = "127.0.0.1", port: int = 8765, initial: dict | None = None, token: str | None = None):
    """(server, app).  `initial` pre-fills the form; with `initial['autorun']` the analysis starts at once."""
    app = App(token or secrets.token_urlsafe(18), initial)
    handler = type("BoundHandler", (Handler,), {"app": app, "allowed_hosts": set()})
    srv = ThreadingHTTPServer((host, _free_port(host, port)), handler)
    srv.daemon_threads = True
    p = srv.server_address[1]
    if host in ("127.0.0.1", "localhost", "::1"):
        handler.allowed_hosts = {f"127.0.0.1:{p}", f"localhost:{p}", f"[::1]:{p}", "127.0.0.1", "localhost"}
    if initial and initial.get("autorun") and (initial.get("files") or initial.get("filelist")):
        try:
            app.auto_job = app.start_analysis(initial).id
        except Exception as exc:  # noqa: BLE001
            app.initial = dict(initial, error=_short_error(exc))
    return srv, app


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True, initial: dict | None = None) -> int:
    srv, app = make_server(host, port, initial)
    p = srv.server_address[1]
    url = f"http://{'127.0.0.1' if host in ('', '0.0.0.0') else host}:{p}/?t={app.token}"
    print(f"rtlq gui {__version__}: {url}", flush=True)
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("rtlq gui: WARNING - listening beyond this machine; anyone with the link can read files "
              "and run analyses.", file=sys.stderr)
    print("  (Ctrl+C or the Quit button stops the server)", flush=True)
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        while t.is_alive() and not app.stop.wait(0.3):
            pass
    except KeyboardInterrupt:
        print()
    srv.shutdown()
    srv.server_close()
    return 0
