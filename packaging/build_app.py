"""Build the rtlq desktop application: a folder with `rtlq.exe` (Windows) / `rtlq` (Linux, macOS)
that contains Python, the engine, Yosys + yosys-slang (WebAssembly) and the GUI.  Nothing else has to
be installed on the target machine except the system web view (WebView2 on Windows 10/11, WebKit on
macOS, GTK-WebKit2 or Qt on Linux).

    pip install -e ".[gui,build]"
    python packaging/build_app.py            # -> dist/rtlq/  (+ dist/rtlq-<version>-<platform>.zip)
    python packaging/build_app.py --test     # also opens the built app on an example and checks it

The `--test` run starts the app with RTLQ_GUI_SELFTEST: the window opens, analyses
examples/bench/alu32.v, checks the Reg2Reg / operator / suggestion views and closes itself.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "packaging"


def build(clean: bool = True) -> Path:
    import PyInstaller.__main__

    sys.path.insert(0, str(ROOT))
    from rtlq import __version__

    icon = ROOT / "rtlq" / "gui" / "static" / "rtlq.ico"
    if not icon.exists():
        sys.path.insert(0, str(PKG))
        from make_icon import make_ico  # type: ignore

        make_ico(icon)
    dist, work = ROOT / "dist", ROOT / "build" / "pyinstaller"
    args = [
        str(PKG / "rtlq_app.py"), "--name", "rtlq", "--noconfirm", "--windowed",
        "--distpath", str(dist), "--workpath", str(work), "--specpath", str(work),
        "--icon", str(icon),
        "--collect-data", "rtlq",                      # technology files, prompts, GUI page
        "--collect-all", "yowasp_yosys", "--collect-all", "yowasp_runtime", "--collect-all", "wasmtime",
        "--collect-all", "webview",
        "--exclude-module", "tkinter", "--exclude-module", "pytest",
    ]
    if clean:
        args.append("--clean")
    PyInstaller.__main__.run(args)
    app_dir = dist / "rtlq"
    arch = f"{platform.system().lower()}-{platform.machine().lower()}"
    archive = shutil.make_archive(str(dist / f"rtlq-{__version__}-{arch}"), "zip", root_dir=dist, base_dir="rtlq")
    size = sum(f.stat().st_size for f in app_dir.rglob("*") if f.is_file()) / 1e6
    print(f"\nbuilt {app_dir} ({size:.0f} MB) and {archive}")
    return app_dir


def selftest(app_dir: Path, design: Path | None = None, timeout: float = 300.0) -> dict:
    """Open the built app on a design in self-test mode and return what it reported."""
    exe = app_dir / ("rtlq.exe" if sys.platform == "win32" else "rtlq")
    design = design or ROOT / "examples" / "bench" / "alu32.v"
    out = Path(tempfile.mkdtemp(prefix="rtlq_app_test_")) / "selftest.json"
    env = dict(os.environ, RTLQ_GUI_SELFTEST=str(out))
    t0 = time.time()
    proc = subprocess.run([str(exe), str(design)], env=env, timeout=timeout)
    res = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"ok": False, "error": "no result"}
    res["exit_code"], res["seconds"] = proc.returncode, round(time.time() - t0, 1)
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--test", action="store_true", help="open the built app on an example and check it")
    ap.add_argument("--test-only", action="store_true", help="only run the check on an existing build")
    ap.add_argument("--design", type=Path, help="design used by the check (default examples/bench/alu32.v)")
    ap.add_argument("--no-clean", action="store_true", help="reuse PyInstaller's cache")
    a = ap.parse_args()
    app_dir = ROOT / "dist" / "rtlq" if a.test_only else build(clean=not a.no_clean)
    if a.test or a.test_only:
        res = selftest(app_dir, a.design)
        print(json.dumps(res, indent=1))
        return 0 if res.get("ok") else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
