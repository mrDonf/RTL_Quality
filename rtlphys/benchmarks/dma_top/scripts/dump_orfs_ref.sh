#!/bin/bash
# Per-endpoint setup slack of the ORFS ASAP7 reference of dma_top (CTS + global route, 800 ps).
cd <repo>/rtlphys
source ~/eda/env.sh >/dev/null 2>&1
export RTLPHYS_THREADS=1
python3 - <<'PY'
from pathlib import Path
import shutil
from rtlphys import refcompare
from rtlphys.config import Tools, load_platform
R = Path.home() / "pd_runs/rtlphys_ref/rp_dma"
out = Path.home() / "rp_tmp/dma_ref_dump"; out.mkdir(parents=True, exist_ok=True)
tsv, _ = refcompare.dump_reference(Tools.discover(), load_platform("asap7"),
                                   R / "work/results/asap7/rp_dma/base/5_1_grt.odb", R / "constraint.sdc", out)
shutil.copy(tsv, "<repo>/validation/dma_bench/orfs_asap7_endpoints.tsv")
print("ok", sum(1 for _ in open(tsv)))
PY
