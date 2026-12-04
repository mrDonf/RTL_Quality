"""Yosys front-end driver.

Yosys is used ONLY as an RTL front-end (parse, elaborate, flatten, constant-fold,
word-level datapath extraction).  No technology mapping onto a standard-cell
library is performed - that is the expensive step this tool avoids.

Two representations are produced (cf. RTL-Timer's multi-representation ensemble):
  * ``word``: word-level operator netlist ($add/$mul/$mux/$alu/$macc_v2 ...),
    analysed with technology-parameterised operator delay models;
  * ``sog``:  bit-level "simple operator graph" (AND/OR/XOR/MUX/NOT + FFs, as in
    MasterRTL) obtained with Yosys' generic ``techmap`` (no liberty).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from .cpu import limit_cpus


class YosysError(RuntimeError):
    pass


FROZEN_YOSYS_FLAG = "--rtlq-yowasp-yosys"


def run_frozen_yosys(argv: list) -> int:
    """Entry point of the packaged app when it is started as the Yosys child process."""
    if sys.stdout is None:                           # windowed executable without a console
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    import yowasp_yosys

    return yowasp_yosys.run_yosys(list(argv))


def find_yosys() -> list[str]:
    """Return the command prefix used to launch Yosys."""
    env = os.environ.get("RTLQ_YOSYS")
    if env:
        return [env]
    if getattr(sys, "frozen", False):
        # packaged desktop app (PyInstaller): the app's own executable runs the bundled YoWASP Yosys
        return [sys.executable, FROZEN_YOSYS_FLAG]
    exe = shutil.which("yosys")
    if exe:
        return [exe]
    scripts = Path(sys.executable).parent
    for cand in ("yowasp-yosys.exe", "yowasp-yosys"):
        p = scripts / cand
        if p.exists():
            return [str(p)]
    exe = shutil.which("yowasp-yosys")
    if exe:
        return [exe]
    try:
        import yowasp_yosys  # noqa: F401
    except ImportError as exc:  # pragma: no cover
        raise YosysError(
            "Yosys not found. Install it (pip install yowasp-yosys) or set RTLQ_YOSYS."
        ) from exc
    return [sys.executable, "-c", "import sys, yowasp_yosys; sys.exit(yowasp_yosys.run_yosys(sys.argv[1:]))"]


def work_dir(prefix: str) -> str:
    """Scratch directory visible to Yosys.  The YoWASP (WebAssembly) build maps the guest `/tmp`
    onto its own private directory, so on Linux/macOS a host `/tmp/...` path is NOT reachable from
    inside Yosys - use $RTLQ_TMPDIR or ~/.cache/rtlq instead."""
    base = os.environ.get("RTLQ_TMPDIR")
    if not base and sys.platform != "win32":
        base = str(Path.home() / ".cache" / "rtlq" / "tmp")
    if base:
        Path(base).mkdir(parents=True, exist_ok=True)
    return tempfile.mkdtemp(prefix=prefix, dir=base or None)


def _is_wasm(cmd: list[str]) -> bool:
    return any("yowasp" in c for c in cmd)


def _wasi_visible(files, opts: FrontendOptions, workdir: str):
    """The YoWASP sandbox remaps the guest /tmp, so sources or include directories living in the
    host /tmp are invisible to Yosys: mirror them into the work directory (file names are kept,
    so line annotations still match)."""
    if sys.platform == "win32" or not _is_wasm(find_yosys()):
        return files, opts
    import copy as _copy

    tmp_roots = {str(Path("/tmp").resolve()), str(Path(tempfile.gettempdir()).resolve())}

    def hidden(p):
        rp = str(Path(p).resolve())
        return any(rp == t or rp.startswith(t + "/") for t in tmp_roots)

    def mirror(p):
        rp = Path(p).resolve()
        dst = Path(workdir) / "hosttmp" / str(rp).lstrip("/")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if rp.is_dir():
            shutil.copytree(rp, dst, dirs_exist_ok=True)
        elif rp.exists():
            shutil.copy2(rp, dst)
        return str(dst)

    new_files = [mirror(f) if hidden(f) else f for f in files]
    if any(hidden(d) for d in list(opts.include_dirs) + list(opts.lib_dirs)) or any(hidden(f) for f in files):
        opts = _copy.copy(opts)
        incs = [mirror(d) if hidden(d) else d for d in opts.include_dirs]
        opts.lib_dirs = [mirror(d) if hidden(d) else d for d in opts.lib_dirs]
        # `include "x.svh"` next to a mirrored source keeps working because the whole
        # directory of every mirrored source is mirrored as well
        for f in files:
            par = Path(f).resolve().parent
            if hidden(f) and str(par) not in tmp_roots:    # never copy the whole /tmp
                mirror(par)
        opts.include_dirs = incs
    return new_files, opts


def _q(path: str | Path) -> str:
    s = str(Path(path).resolve()).replace("\\", "/")
    return f'"{s}"'


@dataclass
class FrontendOptions:
    top: str | None = None
    defines: dict[str, str] = field(default_factory=dict)
    include_dirs: list[str] = field(default_factory=list)
    lib_dirs: list[str] = field(default_factory=list)    # -y: searched for modules that are not defined
    lib_exts: list[str] = field(default_factory=list)    # +libext+ (default .v / .sv)
    frontend: str = "auto"           # auto | slang | verilog  (slang = full SystemVerilog via yosys-slang)
    ignore_unknown_modules: bool = False
    datapath_merge: bool = True      # alumacc: merge add/sub/mul trees into $macc (like DC datapath extraction)
    fsm: bool = True                 # FSM extraction/optimisation/re-encoding (technology independent)
    booth: bool = True               # SOG only: Booth-encode multipliers before techmap
    timeout: float = 900.0
    keep_temp: bool = False
    # read .v files as Verilog-2005 (read_verilog without -sv): set automatically when the
    # SystemVerilog parse fails, e.g. on a Verilog-2005 name that is a SystemVerilog keyword
    verilog_2005: bool = False


@dataclass
class FrontendResult:
    netlist_json: dict
    top: str
    log: str
    warnings: list[str]
    runtime_s: float
    workdir: str | None


def use_slang(files: list[str], opts: FrontendOptions) -> bool:
    if opts.frontend == "slang":
        return True
    if opts.frontend == "verilog":
        return False
    return any(str(f).lower().endswith((".sv", ".svh")) for f in files)


def _read_slang(files: list[str], opts: FrontendOptions, extra: str = "") -> str:
    """read_slang command line.  yosys-slang is a complete IEEE 1800 SystemVerilog front-end
    (packages, structs, interfaces, functions with return, casts, `inside` ...); -j 1 keeps it
    deterministic and works in WASM builds."""
    dflags = " ".join(f"-D {k}={v}" if v != "" else f"-D {k}" for k, v in opts.defines.items())
    iflags = " ".join(f"-I {_q(d)}" for d in opts.include_dirs)
    # include directories of the given files help `include "x.svh"` resolution
    dirs = []
    for f in files:
        d = str(Path(f).resolve().parent)
        if d not in dirs:
            dirs.append(d)
    iflags += " " + " ".join(f"-I {_q(d)}" for d in dirs)
    top = f"--top {opts.top}" if opts.top else ""
    lflags = " ".join(f"-y {_q(d)}" for d in opts.lib_dirs)
    lflags += "".join(f" --libext {e}" for e in opts.lib_exts)
    return (" ".join(x for x in ["read_slang -j 1", top, extra, dflags, iflags, lflags.strip()] + [_q(f) for f in files] if x)
            .replace('"', ""))   # read_slang takes paths verbatim (no shell-style quoting)


def read_commands(files: list[str], opts: FrontendOptions) -> list[str]:
    """Yosys commands that read and elaborate the design (up to `hierarchy`)."""
    lines = []
    if use_slang(files, opts):
        # unknown modules are handled by generated black-box stubs (see auto_blackbox_stubs):
        # yosys-slang >= 0.6x no longer accepts --ignore-unknown-modules
        lines.append(_read_slang(files, opts))
    else:
        dflags = " ".join(f"-D{k}={v}" if v != "" else f"-D{k}" for k, v in opts.defines.items())
        # read_verilog does not unquote -I arguments: pass the bare (forward-slash) path
        iflags = " ".join("-I " + str(Path(d).resolve()).replace("\\", "/") for d in opts.include_dirs)
        for f in files:
            sv = "" if (opts.verilog_2005 and str(f).lower().endswith((".v", ".vh"))) else "-sv"
            lines.append(f"read_verilog {sv} {dflags} {iflags} {_q(f)}".replace("  ", " "))
    # without -check, read_verilog keeps instances of unknown modules as black-box cells
    # (rtlq infers their port directions from connectivity)
    chk = "" if opts.ignore_unknown_modules else "-check "
    if not use_slang(files, opts):
        chk += "".join("-libdir " + str(Path(d).resolve()).replace("\\", "/") + " " for d in opts.lib_dirs)
    if opts.top:
        lines.append(f"hierarchy {chk}-top {opts.top}")
    else:
        lines.append(f"hierarchy {chk}-auto-top")
    return lines


def build_script(files: list[str], modes, opts: FrontendOptions, json_outs) -> str:
    """One Yosys run: shared parse/elaborate/coarse optimisation, then one branch per
    representation (design -save / -load), each writing its own JSON netlist."""
    if isinstance(modes, str):
        modes, json_outs = [modes], {modes: json_outs}
    lines = read_commands(files, opts)
    lines += [
        "proc",
        "flatten",
        "opt_expr",
        "opt_clean",
        "check",
        "opt -nodffe -nosdff",
    ]
    if opts.fsm:
        lines += ["fsm", "opt"]
    lines += [
        "opt_expr -mux_bool -mux_undef -fine",   # S?1:A -> S|A etc. (constant-input muxes are logic)
        "wreduce",
        "peepopt",
        "opt_clean",
    ]
    if len(modes) > 1:
        lines.append("design -save rtlq_coarse")
    for k, mode in enumerate(modes):
        if k > 0:
            lines.append("design -load rtlq_coarse")
        if mode == "sog" and opts.booth:
            lines.append("booth")
        if opts.datapath_merge:
            lines.append("alumacc")
        lines += ["opt", "memory -nomap", "opt_clean"]
        if mode == "sog":
            lines += ["techmap", "opt -fast", "opt_clean"]
        lines.append(f"write_json {_q(json_outs[mode])}")
    return "\n".join(lines) + "\n"


_WARN_RE = re.compile(r"^(Warning:.*|.*: Warning: .*|.*Latch inferred for signal.*)$", re.M)


def _run_yosys(script: str, workdir: str, name: str, timeout: float) -> tuple[int, str]:
    """Run a Yosys script in `workdir`; returns (exit code, log + stdout + stderr)."""
    script_path = os.path.join(workdir, f"{name}.ys")
    log_path = os.path.join(workdir, f"{name}.log")
    Path(script_path).write_text(script, encoding="utf-8")
    fwd = lambda p: str(Path(p).resolve()).replace("\\", "/")  # noqa: E731  (WASI needs forward slashes)
    cmd = find_yosys() + ["-q", "-l", fwd(log_path), "-s", fwd(script_path)]
    try:
        # no console window flashing up when called from a windowed app (rtlq gui, packaged app)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        proc = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True, timeout=timeout, errors="replace",
                              stdin=subprocess.DEVNULL, creationflags=flags)
    except subprocess.TimeoutExpired as exc:
        raise YosysError(f"Yosys timed out after {timeout}s") from exc
    log = Path(log_path).read_text(encoding="utf-8", errors="replace") if Path(log_path).exists() else ""
    return proc.returncode, log + "\n" + proc.stdout + "\n" + proc.stderr


# ------------------------------------------------------------ unknown modules (yosys-slang)
_UNKNOWN_RE = re.compile(r"^(.+?):(\d+):\s*ERROR: unknown module '([^']+)'", re.M)
_STUB_W = 4096                      # probe width of generated stub ports
_IMPLICIT_RE = re.compile(r"implicit named port '([^']+)' of type '[^']*' connects to value of "
                          r"inequivalent type '([^']+)'")


def _blank_comments(text: str) -> str:
    """Replace // and /* */ comments by spaces (offsets and newlines preserved)."""
    def sub(m):
        return re.sub(r"[^\n]", " ", m.group(0))
    return re.sub(r"//[^\n]*|/\*.*?\*/", sub, text, flags=re.S)


def _balanced(text: str, i: int) -> tuple[str, int]:
    """text[i] == '(' -> (content inside the parentheses, index after the closing one)."""
    depth, j = 0, i
    while j < len(text):
        ch = text[j]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
        elif ch == '"':
            k = text.find('"', j + 1)
            j = k if k > 0 else j
        j += 1
    raise ValueError("unbalanced parentheses")


def _split_args(s: str) -> list[str]:
    out, depth, cur = [], 0, []
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    last = "".join(cur).strip()
    if last or out:
        out.append(last)
    return out


def _parse_instance(text: str, line: int, mod: str) -> dict:
    """Named / positional ports and parameters of the instantiation of `mod` starting at `line`."""
    pos = 0
    for _ in range(line - 1):
        pos = text.index("\n", pos) + 1
    m = re.compile(r"\b" + re.escape(mod) + r"\b").search(text, pos)
    if not m:
        raise ValueError(f"instantiation of {mod} not found")
    i = m.end()
    ws = re.compile(r"\s*")
    i = ws.match(text, i).end()
    params, ports = [], []
    if text.startswith("#", i):
        i = ws.match(text, i + 1).end()
        if text.startswith("(", i):
            ptxt, i = _balanced(text, i)
            params = _split_args(ptxt)
        i = ws.match(text, i).end()
    m2 = re.compile(r"[A-Za-z_][\w$]*|\\\S+").match(text, i)          # instance name
    if m2:
        i = ws.match(text, m2.end()).end()
        while text.startswith("[", i):                                # instance array
            i = ws.match(text, text.index("]", i) + 1).end()
    if text.startswith("(", i):
        ctxt, _ = _balanced(text, i)
        ports = _split_args(ctxt)

    def classify(items):
        named, npos = [], 0
        for it in items:
            if it == ".*":
                raise ValueError(f"`.*` port connection of {mod}: its port names cannot be inferred")
            mm = re.match(r"\.\s*([A-Za-z_][\w$]*)", it)
            if mm:
                named.append(mm.group(1))
            else:
                npos += 1
        return named, npos

    pn, pp = classify(ports)
    qn, qp = classify(params)
    return {"ports": pn, "nports": pp, "params": qn, "nparams": qp}


def _stub_text(mod: str, spec: dict, dirs: dict | None = None, widths: dict | None = None,
               types: dict | None = None) -> str:
    names = [f"p{k}" for k in range(spec["nports"])] + spec["ports"]
    pars = [f"P{k}" for k in range(spec["nparams"])] + spec["params"]
    decl = []
    for n in dict.fromkeys(names):
        d = (dirs or {}).get(n, "input")
        if types and n in types:          # implicit `.name` connection: the type must match exactly
            decl.append(f"  {d} wire {types[n]} {n}")
            continue
        w = (widths or {}).get(n, _STUB_W)
        decl.append(f"  {d} wire [{w - 1}:0] {n}")
    ptxt = (" #(" + ", ".join(f"parameter {p} = 0" for p in dict.fromkeys(pars)) + ")") if pars else ""
    return f"(* blackbox *)\nmodule {mod}{ptxt} (\n" + ",\n".join(decl) + "\n);\nendmodule\n"


def _probe_ports(data: dict, mods: set) -> tuple[dict, dict]:
    """From a netlist elaborated with all-input wide stubs: per module and port, whether the
    parent drives it (-> input) and its connected width."""
    votes: dict = {m: {} for m in mods}
    widths: dict = {m: {} for m in mods}
    for mname, m in data.get("modules", {}).items():
        if mname in mods:
            continue
        driven = set()
        for p in m.get("ports", {}).values():
            if p.get("direction") in ("input", "inout"):
                driven.update(b for b in p.get("bits", []) if isinstance(b, int))
        for c in m.get("cells", {}).values():
            pd = c.get("port_directions", {})
            conns = c.get("connections", {})
            if c.get("type") in ("$buf", "$pos") and not any(isinstance(b, int) for b in conns.get("A", [])):
                continue        # slang's placeholder driver of an undriven variable
            for port, bits in conns.items():
                if pd.get(port) == "output":
                    driven.update(b for b in bits if isinstance(b, int))
        for c in m.get("cells", {}).values():
            t = c.get("type", "")
            base = t.split("\\")[-1] if t.startswith("$paramod") else t.lstrip("\\")
            if base not in mods:
                continue
            for port, bits in c.get("connections", {}).items():
                w = len(bits)
                last = bits[-1] if bits else "0"
                while w > 1 and bits[w - 1] == last:
                    w -= 1
                if isinstance(last, int) and w < len(bits):
                    w += 1                      # sign extension: keep the real MSB
                ints = [b for b in bits[:w] if isinstance(b, int)]
                v = votes[base].setdefault(port, set())
                if ints:                        # unconnected / constant connections do not vote
                    v.add("input" if any(b in driven for b in ints) else "output")
                    widths[base][port] = max(widths[base].get(port, 1), w)
    dirs = {m: {p: ("output" if v == {"output"} else "input") for p, v in pv.items()} for m, pv in votes.items()}
    return dirs, widths


def auto_blackbox_stubs(files: list[str], opts: FrontendOptions, workdir: str) -> tuple[str | None, list]:
    """Black-box definitions for modules that are instantiated but not defined.

    yosys-slang needs a definition of every module (`--ignore-unknown-modules` was removed), so
    rtlq generates `(* blackbox *)` stubs: (1) elaborate once to list the unknown modules, (2)
    read port / parameter names from the instantiations, (3) elaborate with all-input wide stubs
    to see which ports the parent drives (inputs) and how wide each connection is, (4) write the
    final stubs with these directions and widths."""
    rc, out = _run_yosys(_read_slang(files, opts, "--error-limit 0") + "\n", workdir, "probe_unknown", opts.timeout)
    found: dict = {}
    for m in _UNKNOWN_RE.finditer(out):
        found.setdefault(m.group(3), []).append((m.group(1).strip(), int(m.group(2))))
    if not found:
        return None, []
    texts: dict = {}
    specs: dict = {}
    for mod, locs in found.items():
        spec = {"ports": [], "nports": 0, "params": [], "nparams": 0}
        for f, ln in dict.fromkeys(locs):
            path = f if Path(f).exists() else next((x for x in files if Path(x).name == Path(f).name), f)
            if path not in texts:
                texts[path] = _blank_comments(Path(path).read_text(encoding="utf-8", errors="replace"))
            try:
                s = _parse_instance(texts[path], ln, mod)
            except (ValueError, OSError) as exc:
                raise YosysError(f"--ignore-unknown-modules: cannot read the instantiation of {mod} at "
                                 f"{Path(f).name}:{ln} ({exc}); provide a (* blackbox *) stub for it") from exc
            spec["ports"] += [p for p in s["ports"] if p not in spec["ports"]]
            spec["params"] += [p for p in s["params"] if p not in spec["params"]]
            spec["nports"] = max(spec["nports"], s["nports"])
            spec["nparams"] = max(spec["nparams"], s["nparams"])
        specs[mod] = spec
    stub = os.path.join(workdir, "rtlq_blackbox_stubs.sv")
    probe_json = os.path.join(workdir, "probe_ports.json")
    top = f"-top {opts.top}" if opts.top else "-auto-top"
    script = (_read_slang([stub] + list(files), opts) + f"\nhierarchy {top}\nproc\n"
              f"write_json {_q(probe_json)}\n")
    types: dict = {}            # port -> SV type, for implicit `.name` connections (reported by slang)
    for _ in range(8):
        Path(stub).write_text("".join(_stub_text(m, s, types=types) for m, s in specs.items()), encoding="utf-8")
        rc, out = _run_yosys(script, workdir, "probe_ports", opts.timeout)
        if rc == 0 and Path(probe_json).exists():
            break
        new = {m.group(1): m.group(2) for m in _IMPLICIT_RE.finditer(out)}
        if not new or all(types.get(k) == v for k, v in new.items()):
            errs = list(dict.fromkeys(l for l in out.splitlines() if "ERROR" in l))
            raise YosysError("--ignore-unknown-modules: elaboration with generated black-box stubs failed:\n" +
                             "\n".join(errs[-5:]))
        types.update(new)
    dirs, widths = _probe_ports(json.loads(Path(probe_json).read_text(encoding="utf-8")), set(specs))
    Path(stub).write_text("".join(_stub_text(m, s, dirs[m], widths[m], types) for m, s in specs.items()),
                          encoding="utf-8")
    info = []
    for m in specs:
        ins = [f"{p}[{widths[m].get(p, 1)}]" for p, d in dirs[m].items() if d == "input"]
        outs = [f"{p}[{widths[m].get(p, 1)}]" for p, d in dirs[m].items() if d == "output"]
        info.append(f"unknown module {m}: black-box stub generated (inputs {', '.join(ins) or '-'}; "
                    f"outputs {', '.join(outs) or '-'}; directions inferred from connectivity)")
    return stub, info


def run_frontend(files: list[str], mode: str = "word", opts: FrontendOptions | None = None) -> FrontendResult:
    return run_frontends(files, [mode], opts)[mode]


def run_frontends(files: list[str], modes, opts: FrontendOptions | None = None) -> dict:
    """Run the Yosys front-end once and return {mode: FrontendResult}."""
    modes = list(modes)
    for m in modes:
        if m not in ("word", "sog"):
            raise ValueError(f"unknown mode {m}")
    opts = opts or FrontendOptions()
    limit_cpus()
    for f in files:
        if not Path(f).exists():
            raise YosysError(f"RTL file not found: {f}")
    workdir = work_dir("rtlq_fe_")
    files, opts = _wasi_visible(files, opts, workdir)
    json_outs = {m: os.path.join(workdir, f"netlist_{m}.json") for m in modes}
    t0 = time.time()
    stub_info: list = []
    try:
        if opts.ignore_unknown_modules and use_slang(files, opts):
            stub, stub_info = auto_blackbox_stubs(files, opts, workdir)
            if stub:
                files = [stub] + list(files)
        rc, log = _run_yosys(build_script(files, modes, opts, json_outs), workdir, "run", opts.timeout)
    except Exception:
        if not opts.keep_temp:
            shutil.rmtree(workdir, ignore_errors=True)
        raise
    runtime = time.time() - t0
    if rc != 0 or not all(Path(j).exists() for j in json_outs.values()):
        errs = list(dict.fromkeys(l for l in log.splitlines() if "ERROR" in l))
        msg = "\n".join(errs[-5:]) or (log.strip()[-2000:] or "unknown error")
        if not opts.ignore_unknown_modules and re.search(r"unknown module|is not part of the design", msg):
            msg += "\n(hint: --ignore-unknown-modules treats modules without a definition as black boxes)"
        if not opts.keep_temp:
            shutil.rmtree(workdir, ignore_errors=True)
        if ("syntax error" in msg and not opts.verilog_2005 and not use_slang(files, opts)
                and any(str(f).lower().endswith(".v") for f in files)):
            # Verilog-2005 sources may use SystemVerilog keywords as names (`int`, `logic`, `bit`)
            return run_frontends(files, modes, replace(opts, verilog_2005=True))
        raise YosysError(f"Yosys front-end failed:\n{msg}")
    warnings = list(stub_info)
    seen = set()
    for m in _WARN_RE.finditer(log):
        w = m.group(1).strip()
        if w not in seen:
            seen.add(w)
            warnings.append(w)
    out = {}
    for m in modes:
        data = json.loads(Path(json_outs[m]).read_text(encoding="utf-8"))
        top = _detect_top(data, opts.top)
        out[m] = FrontendResult(data, top, log, warnings, runtime / len(modes), workdir if opts.keep_temp else None)
    if not opts.keep_temp:
        shutil.rmtree(workdir, ignore_errors=True)
    return out


def _detect_top(data: dict, top: str | None) -> str:
    mods = data.get("modules", {})
    if top and top in mods:
        return top
    for name, m in mods.items():
        if str(m.get("attributes", {}).get("top", "0")).strip("0 ") != "":
            return name
    # fall back: the module that is not instantiated by others
    if len(mods) == 1:
        return next(iter(mods))
    raise YosysError("could not determine top module; pass --top")
