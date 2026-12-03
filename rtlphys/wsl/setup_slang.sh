#!/usr/bin/env bash
# Build the yosys-slang plugin (SystemVerilog front-end) for the native Yosys.
# Without it rtlphys runs SystemVerilog designs through YoWASP Yosys (WebAssembly), which is
# several times slower on large designs.
# Usage: bash setup_slang.sh [YOSYS_CONFIG]   (default: yosys-config on PATH or ~/eda/install/yosys/bin)
set -euo pipefail
[ -f "$HOME/eda/env.sh" ] && source "$HOME/eda/env.sh"
export PATH=$(echo "$PATH" | tr ':' '\n' | grep -v '^/mnt/' | paste -sd:)
YC=${1:-$(command -v yosys-config || echo "$HOME/eda/install/yosys/bin/yosys-config")}
JOBS=${JOBS:-${RTLPHYS_THREADS:-4}}
SRC=${SLANG_SRC:-$HOME/eda/yosys-slang}
if [ ! -d "$SRC/.git" ]; then
  git clone --recursive https://github.com/povik/yosys-slang.git "$SRC"
fi
cd "$SRC"
git submodule update --init --recursive
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DYOSYS_CONFIG="$YC"
cmake --build build -j"$JOBS"
PLUG=$("$YC" --datdir)/plugins
mkdir -p "$PLUG"
cp build/slang.so "$PLUG/slang.so"
"$(dirname "$YC")/yosys" -q -p "plugin -i slang; help read_slang" >/dev/null && echo "SLANG_OK $PLUG/slang.so"
