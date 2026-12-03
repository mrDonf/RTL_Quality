"""Entry point.  On Windows the whole flow is re-launched inside WSL, where Yosys, OpenROAD
and DREAMPlace live; Windows paths in the arguments are translated to /mnt/<drive>/..."""
import os
import re
import subprocess
import sys
from pathlib import Path


def _to_wsl(arg: str, _depth: int = 0) -> str:
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", arg)
    if m:
        return f"/mnt/{m.group(1).lower()}/" + m.group(2).replace("\\", "/")
    # \\wsl.localhost\<distro>\path or \\wsl$\<distro>\path -> /path
    m = re.match(r"^[\\/]{2}wsl(?:\.localhost|\$)[\\/][^\\/]+[\\/](.*)$", arg, re.I)
    if m:
        return "/" + m.group(1).replace("\\", "/")
    # relative path that exists on the Windows side
    if _depth == 0 and not arg.startswith("-") and Path(arg).exists():
        return _to_wsl(str(Path(arg).resolve()), 1)
    return arg


def _windows_bridge(argv):
    pkg_parent = _to_wsl(str(Path(__file__).resolve().parent.parent))
    cwd = _to_wsl(os.getcwd())
    distro = os.environ.get("RTLPHYS_WSL_DISTRO", "Ubuntu")
    args = []
    for a in argv:
        if "=" in a and a.startswith("--"):
            k, _, v = a.partition("=")
            args.append(f"{k}={_to_wsl(v)}")
        else:
            args.append(_to_wsl(a))
    q = " ".join("'" + x.replace("'", "'\\''") + "'" for x in args)
    env = "[ -f ~/eda/env.sh ] && . ~/eda/env.sh >/dev/null 2>&1; "
    cmd = f"{env}cd '{cwd}' && PYTHONPATH='{pkg_parent}' python3 -m rtlphys {q}"
    return subprocess.call(["wsl.exe", "-d", distro, "--", "bash", "-lc", cmd])


# commands that need no EDA tool run natively (the desktop window and the Claude API calls
# belong on the Windows side); everything else goes to WSL
LOCAL_COMMANDS = {"gui", "review", "context", "calibrate"}

if __name__ == "__main__":
    argv = sys.argv[1:]
    if os.name == "nt" and not os.environ.get("RTLPHYS_NO_WSL") and not (argv and argv[0] in LOCAL_COMMANDS):
        sys.exit(_windows_bridge(argv))
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from rtlphys.cli import main
    main()
