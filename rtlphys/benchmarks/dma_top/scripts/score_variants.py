import runpy, sys, io, contextlib
from pathlib import Path
with contextlib.redirect_stdout(io.StringIO()):
    g = runpy.run_path(str(Path(__file__).with_name("score.py")))
for f in sorted(Path(__file__).with_name("repair_variants").glob("*.tsv")):
    est = g["tsv_groups"](f)
    v = g["score"](g["viv"], est, g["m_viv"]); a = g["score"](g["refs"]["asap7"], est, g["margins"]["asap7"])
    print(f"{f.stem:<10} vivado rho {v['rank_corr']} top10 {v['top10_overlap']} worst#{v['ref_worst_rank']} near {v['near_hit']} mod {v['module_rank_corr']} | orfs rho {a['rank_corr']} top10 {a['top10_overlap']} worst#{a['ref_worst_rank']} near {a['near_hit']}")
