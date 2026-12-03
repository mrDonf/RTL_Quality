#!/usr/bin/env bash
# Build DREAMPlace (CPU-only) into a self-contained venv in WSL.
# Usage: bash setup_dreamplace.sh [PREFIX]   (default PREFIX=$HOME/eda/dreamplace)
# Needs: python3.12 + headers, cmake >= 3.21, gcc, bison, flex, boost (~/eda/deps).
set -euo pipefail
PREFIX=${1:-$HOME/eda/dreamplace}
JOBS=${JOBS:-4}
[ -f "$HOME/eda/env.sh" ] && source "$HOME/eda/env.sh"
# WSL appends the Windows PATH (/mnt/c/...); CMake's find_* calls crawl it over 9p and
# stall for many minutes.  Keep Linux directories only.
export PATH=$(echo "$PATH" | tr ':' '\n' | grep -v '^/mnt/' | paste -sd:)
mkdir -p "$PREFIX"
cd "$PREFIX"

if [ ! -x venv/bin/pip ]; then
  rm -rf venv
  # python3-venv (ensurepip) may be missing and sudo unavailable: bootstrap pip by hand
  /usr/bin/python3 -m venv --without-pip venv
  curl -sSL https://bootstrap.pypa.io/get-pip.py -o get-pip.py
  venv/bin/python get-pip.py -q
fi
source venv/bin/activate
python -m pip install -q --upgrade pip wheel "setuptools<70"
# DREAMPlace is C++17; recent torch headers need C++20, so pin a C++17-compatible release
TORCH_VERSION=${TORCH_VERSION:-2.5.1}
python -m pip install -q "torch==${TORCH_VERSION}" --index-url https://download.pytorch.org/whl/cpu
python -m pip install -q "numpy<2" "scipy<1.14" "matplotlib<3.10" "contourpy<1.3" shapely pyunpack patool pkgconfig cairocffi
python -m pip install -q --no-deps torch_optimizer==0.3.0 pytorch_ranger ncg_optimizer==0.2.2 || true
# SystemVerilog front-end for rtlphys when the native Yosys has no slang plugin
python -m pip install -q yowasp-yosys

if [ ! -d src/.git ]; then
  git clone --recursive --depth 1 https://github.com/limbo018/DREAMPlace.git src
fi
cd src
git submodule update --init --recursive
# Boost.Graph is only linked by Limbo's unit tests; the toolchain in ~/eda/deps ships without it.
sed -i 's/COMPONENTS graph regex)/COMPONENTS regex)/' thirdparty/Limbo/CMakeLists.txt
mkdir -p build && cd build
BOOST_ROOT=$HOME/eda/deps cmake .. \
  -DCMAKE_INSTALL_PREFIX="$PREFIX/install" \
  -DPython_EXECUTABLE="$(which python)" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_FLAGS=-DDISABLE_CUDA \
  -DBOOST_ROOT=$HOME/eda/deps -DCMAKE_PREFIX_PATH=$HOME/eda/deps \
  -DENABLE_CUDA=0
make -j"$JOBS"
make install
echo "DREAMPLACE_OK $PREFIX/install"
