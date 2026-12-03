"""Tool discovery, platform descriptions and the Liberty cache.

Everything here runs on Linux (native or WSL). Paths in platform files may use
${VAR} placeholders that are expanded from the environment (ORFS_ROOT, ...).
"""
from __future__ import annotations

import fnmatch
import gzip
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
PLATFORM_DIR = PKG_DIR / "platforms"
TCL_DIR = PKG_DIR / "tcl"

# Resource cap shared with the rest of RTL_Quality: never more than 4 CPUs.
# CPU budget of every tool (Yosys, DREAMPlace, OpenROAD): 4 by default, --threads / RTLPHYS_THREADS
MAX_THREADS = max(1, min(os.cpu_count() or 4, int(os.environ.get("RTLPHYS_THREADS", "4"))))


def set_threads(n: int) -> int:
    """Change the CPU budget for this process and the tools it starts."""
    global MAX_THREADS
    MAX_THREADS = max(1, min(os.cpu_count() or n, int(n)))
    os.environ["RTLPHYS_THREADS"] = str(MAX_THREADS)
    return MAX_THREADS


def _expand(s: str) -> str:
    return os.path.expandvars(os.path.expanduser(s))


def cache_dir() -> Path:
    d = Path(os.environ.get("RTLPHYS_CACHE", "~/.cache/rtlphys")).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    return d


@dataclass
class Tools:
    yosys: str
    openroad: str
    dreamplace_python: str | None
    dreamplace_root: str | None

    @staticmethod
    def discover() -> "Tools":
        eda = Path(os.environ.get("EDA_HOME", "~/eda")).expanduser()

        def find(env, name, *cands):
            v = os.environ.get(env)
            if v and Path(v).exists():
                return v
            w = shutil.which(name)
            if w:
                return w
            for c in cands:
                if Path(c).exists():
                    return str(c)
            return None

        yosys = find("YOSYS_EXE", "yosys", eda / "install/yosys/bin/yosys")
        openroad = find("OPENROAD_EXE", "openroad", eda / "install/OpenROAD/bin/openroad")
        dp_root = os.environ.get("DREAMPLACE_ROOT") or str(eda / "dreamplace/install")
        dp_py = os.environ.get("DREAMPLACE_PYTHON") or str(eda / "dreamplace/venv/bin/python")
        if not (Path(dp_root) / "dreamplace").is_dir() or not Path(dp_py).exists():
            dp_root = dp_py = None
        return Tools(yosys or "", openroad or "", dp_py, dp_root)

    def missing(self) -> list[str]:
        out = []
        if not self.yosys:
            out.append("yosys")
        if not self.openroad:
            out.append("openroad")
        return out


def tool_env() -> dict:
    """Environment for child processes: ORFS/OpenROAD libs on the path, CPU cap applied."""
    env = dict(os.environ)
    eda = Path(env.get("EDA_HOME", "~/eda")).expanduser()
    env.setdefault("EDA_HOME", str(eda))
    env.setdefault("ORFS_ROOT", str(eda / "ORFS"))
    ld = [str(eda / "env/lib"), str(eda / "deps/lib"), str(eda / "deps/or-tools/lib")]
    if env.get("LD_LIBRARY_PATH"):
        ld.append(env["LD_LIBRARY_PATH"])
    env["LD_LIBRARY_PATH"] = ":".join(ld)
    # WSL appends the Windows PATH (/mnt/c/...): lookups through it are slow (9p)
    env["PATH"] = ":".join(p for p in env.get("PATH", "").split(":") if not p.startswith("/mnt/"))
    for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        env[k] = str(MAX_THREADS)
    return env


@dataclass
class Platform:
    name: str
    raw: dict
    corner: str
    root: Path = field(init=False)

    def __post_init__(self):
        os.environ.setdefault("ORFS_ROOT", str(Path("~/eda/ORFS").expanduser()))
        self.root = Path(_expand(self.raw["platform_dir"]))

    # ---- files -------------------------------------------------------------
    def p(self, rel: str) -> Path:
        q = Path(_expand(rel))
        return q if q.is_absolute() else self.root / q

    @property
    def tech_lef(self) -> Path:
        return self.p(self.raw["tech_lef"])

    @property
    def sc_lefs(self) -> list[Path]:
        return [self.p(x) for x in self.raw["sc_lef"]]

    @property
    def lefs(self) -> list[Path]:
        return [self.tech_lef, *self.sc_lefs]

    def libs(self) -> list[Path]:
        """Uncompressed Liberty files for the selected corner (cached)."""
        out = []
        for rel in self.raw["libs"][self.corner]:
            src = self.p(rel)
            if src.suffix == ".gz":
                dst = cache_dir() / "lib" / self.name / src.stem
                if not dst.exists() or dst.stat().st_mtime < src.stat().st_mtime:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    tmp = dst.with_suffix(".tmp")
                    with gzip.open(src, "rb") as fi, open(tmp, "wb") as fo:
                        shutil.copyfileobj(fi, fo)
                    tmp.replace(dst)
                out.append(dst)
            else:
                out.append(src)
        return out

    def seq_libs(self) -> list[Path]:
        return [p for p in self.libs() if re.search(r"SEQ|DFF|ff|seq", p.name)] or self.libs()

    @property
    def rc_tcl(self) -> Path:
        return self.p(self.raw["rc_tcl"])

    @property
    def tracks_tcl(self) -> Path | None:
        t = self.raw.get("tracks_tcl")
        return self.p(t) if t else None

    @property
    def site(self) -> str:
        return self.raw["site"]

    @property
    def time_unit(self) -> str:
        return self.raw.get("time_unit", "ns")

    def dont_use(self, cell: str) -> bool:
        return any(fnmatch.fnmatch(cell, pat) for pat in self.raw.get("dont_use", []))

    def check(self) -> list[str]:
        miss = [str(f) for f in [self.tech_lef, *self.sc_lefs, self.rc_tcl] if not f.exists()]
        miss += [str(self.p(r)) for r in self.raw["libs"][self.corner] if not self.p(r).exists()]
        return miss


def list_platforms() -> list[str]:
    return sorted(p.stem for p in PLATFORM_DIR.glob("*.json") if not p.name.endswith(".calib.json"))


def load_platform(name: str, corner: str | None = None) -> Platform:
    f = Path(name)
    if not f.exists():
        f = PLATFORM_DIR / f"{name}.json"
    if not f.exists():
        raise SystemExit(f"unknown platform '{name}' (available: {', '.join(list_platforms())})")
    raw = json.loads(f.read_text(encoding="utf-8"))
    corner = (corner or raw.get("default_corner") or next(iter(raw["libs"]))).upper()
    if corner not in raw["libs"]:
        raise SystemExit(f"platform {raw['name']} has no corner {corner} ({', '.join(raw['libs'])})")
    return Platform(raw["name"], raw, corner)
