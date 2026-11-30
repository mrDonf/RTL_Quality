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
from dataclasses import dataclass, field
from pathlib import Path

from .cpu import limit_cpus


class YosysError(RuntimeError):
    pass


def find_yosys() -> list[str]:
    """Return the command prefix used to launch Yosys."""
    env = os.environ.get("RTLQ_YOSYS")
    if env:
        return [env]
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
    if any(hidden(d) for d in opts.include_dirs) or any(hidden(f) for f in files):
        opts = _copy.copy(opts)
        incs = [mirror(d) if hidden(d) else d for d in opts.include_dirs]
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
    frontend: str = "auto"           # auto | slang | verilog  (slang = full SystemVerilog via yosys-slang)
    ignore_unknown_modules: bool = False
    datapath_merge: bool = True      # alumacc: merge add/sub/mul trees into $macc (like DC datapath extraction)
    fsm: bool = True                 # FSM extraction/optimisation/re-encoding (technology independent)
    booth: bool = True               # SOG only: Booth-encode multipliers before techmap
    timeout: float = 900.0
    keep_temp: bool = False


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


def build_script(files: list[str], modes, opts: FrontendOptions, json_outs) -> str:
    """One Yosys run: shared parse/elaborate/coarse optimisation, then one branch per
    representation (design -save / -load), each writing its own JSON netlist."""
    if isinstance(modes, str):
        modes, json_outs = [modes], {modes: json_outs}
    lines = []
    if use_slang(files, opts):
        # yosys-slang: complete IEEE 1800 SystemVerilog front-end (packages, structs, interfaces,
        # functions with return, casts, `inside` ...).  -j 1: deterministic, works in WASM builds.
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
        unk = "--ignore-unknown-modules" if opts.ignore_unknown_modules else ""
        lines.append(" ".join(x for x in ["read_slang -j 1", top, unk, dflags, iflags] + [_q(f) for f in files] if x)
                     .replace('"', ""))   # read_slang takes paths verbatim (no shell-style quoting)
    else:
        dflags = " ".join(f"-D{k}={v}" if v != "" else f"-D{k}" for k, v in opts.defines.items())
        iflags = " ".join(f"-I{_q(d)}" for d in opts.include_dirs)
        for f in files:
            lines.append(f"read_verilog -sv {dflags} {iflags} {_q(f)}".replace("  ", " "))
    if opts.top:
        lines.append(f"hierarchy -check -top {opts.top}")
    else:
        lines.append("hierarchy -check -auto-top")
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
    script_path = os.path.join(workdir, "run.ys")
    log_path = os.path.join(workdir, "yosys.log")
    Path(script_path).write_text(build_script(files, modes, opts, json_outs), encoding="utf-8")
    fwd = lambda p: str(Path(p).resolve()).replace("\\", "/")  # noqa: E731  (WASI needs forward slashes)
    cmd = find_yosys() + ["-q", "-l", fwd(log_path), "-s", fwd(script_path)]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=workdir, capture_output=True, text=True,
                              timeout=opts.timeout, errors="replace")
    except subprocess.TimeoutExpired as exc:
        shutil.rmtree(workdir, ignore_errors=True)
        raise YosysError(f"Yosys timed out after {opts.timeout}s") from exc
    runtime = time.time() - t0
    log = Path(log_path).read_text(encoding="utf-8", errors="replace") if Path(log_path).exists() else ""
    if proc.returncode != 0 or not all(Path(j).exists() for j in json_outs.values()):
        errs = [l for l in (log + "\n" + proc.stdout + "\n" + proc.stderr).splitlines() if "ERROR" in l]
        msg = "\n".join(errs[-5:]) or (proc.stderr[-2000:] if proc.stderr else "unknown error")
        if not opts.keep_temp:
            shutil.rmtree(workdir, ignore_errors=True)
        raise YosysError(f"Yosys front-end failed:\n{msg}")
    warnings = []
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
