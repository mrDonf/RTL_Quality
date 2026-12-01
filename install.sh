#!/usr/bin/env bash
# One-command installer for rtlq (Linux / macOS).
#   ./install.sh            -> creates ./.venv and installs rtlq (+ Claude SDK for the LLM layer)
#   VENV=~/rtlq-venv ./install.sh
#   NO_LLM=1 ./install.sh   -> skip the optional anthropic package
#   GUI=1 ./install.sh      -> also install the desktop window (pywebview; needs GTK-WebKit2 or Qt)
#   DEV=1 ./install.sh      -> also install the test dependencies (pytest)
# Requirements: Python >= 3.9. Nothing else: Yosys (+ yosys-slang SystemVerilog front-end) comes
# from the `yowasp-yosys` wheel.
set -euo pipefail
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
VENV="${VENV:-.venv}"
if [ -f "$VENV/Scripts/python.exe" ]; then   # a Windows venv lives here (shared folder) -> use another one
  VENV=".venv-$(uname -s | tr A-Z a-z)"
fi
"$PY" -c 'import sys; assert sys.version_info >= (3, 9), "Python >= 3.9 required"'

EXTRAS="llm"
[ -n "${NO_LLM:-}" ] && EXTRAS=""
[ -n "${GUI:-}" ] && EXTRAS="${EXTRAS:+$EXTRAS,}gui"
[ -n "${DEV:-}" ] && EXTRAS="${EXTRAS:+$EXTRAS,}dev"
EXTRA="."
[ -n "$EXTRAS" ] && EXTRA=".[$EXTRAS]"

if "$PY" -m venv "$VENV" 2>/dev/null; then
  "$VENV/bin/python" -m pip install --upgrade pip >/dev/null
  "$VENV/bin/python" -m pip install -e "$EXTRA"
else
  # Debian/Ubuntu without the python3-venv package (no ensurepip): create the venv without pip
  # and let the system pip install into it (pip >= 22.3 supports --python).
  echo "note: ensurepip unavailable - creating the venv without pip and using the system pip"
  rm -rf "$VENV"
  "$PY" -m venv --without-pip "$VENV"
  if "$PY" -m pip --version >/dev/null 2>&1; then
    "$PY" -m pip --python "$VENV/bin/python" install -e "$EXTRA"
  else
    echo "error: neither ensurepip nor a system pip is available." >&2
    echo "       install one of them, e.g.  sudo apt install python3-venv   (or python3-pip)" >&2
    exit 1
  fi
fi
echo "Warming up Yosys (first run compiles the WebAssembly module, ~20-60 s) ..."
if command -v taskset >/dev/null 2>&1; then          # stay within the 4-CPU budget while compiling
  taskset -c 0-3 "$VENV/bin/yowasp-yosys" -V
else
  "$VENV/bin/yowasp-yosys" -V
fi
"$VENV/bin/rtlq" techs
echo
echo "rtlq installed in $VENV.  Activate with:  . $VENV/bin/activate"
echo "Try:  rtlq analyze examples/bench/alu32.v --html alu32.html"
