#!/usr/bin/env python3
"""
EVAL_CRITERIA §31 check: the two attacker types' sim CTI comes from different predictors (outsiders: 5-fold OOF
ensemble of the pooled recipe; members: the deployed cti_live_pooled).  How different are the two predictors on the
SAME windows?  For a sample of outsider runs, predict them with the deployed model (in-sample for that model) and
compare per window with their OOF rows: mean |difference| of each probability block, argmax agreement, alarm-rule
agreement (argmax not benign and pt_benign < 0.5), and the alarm rate of each.  A large gap means the predictor itself
can carry type information in the mix (listed as a limitation).

usage: compare_pred_s31.py OUT.json [--n 12]
"""
import argparse
import glob
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT), str(ROOT / "cti")]
from build_pred_s30 import BASE, MODEL, predict_run  # noqa: E402
from live_cti_hier import LiveCTIHier  # noqa: E402

ROOTS = ["/home/user/tifs/data", "/home/user/tifs/e2e/e2e_20261217"]


def alarm(df):
    pt = [c for c in df if c.startswith("pt_")]
    arg = df[pt].idxmax(axis=1)
    return (arg != "pt_benign") & (df["pt_benign"] < 0.5)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--n", type=int, default=12)
    x = ap.parse_args()
    base = pd.read_csv(BASE)
    metas = {}
    for r in ROOTS:
        for m in glob.glob(f"{r}/**/meta.json", recursive=True):
            metas.setdefault(os.path.basename(os.path.dirname(m)), os.path.dirname(m))
    runs = [r for r in sorted(base.run_id.unique()) if r in metas]
    rng = np.random.default_rng(0)
    pick = sorted(rng.choice(runs, size=min(x.n, len(runs)), replace=False))
    cti = LiveCTIHier(str(MODEL))
    res, per = [], []
    for rid in pick:
        try:
            d = predict_run(cti, Path(metas[rid]), rid, "outsider_active", "check")
        except Exception as e:  # noqa: BLE001
            per.append({"run": rid, "error": repr(e)})
            continue
        o = base[base.run_id == rid]
        m = o.merge(d, on=["run_id", "w"], suffixes=("_oof", "_dep"))
        if not len(m):
            per.append({"run": rid, "error": "no common windows"})
            continue
        row = {"run": rid, "windows": int(len(m))}
        for blk in ("pt_", "ps_", "pn_"):
            cs = [c[:-4] for c in m if c.startswith(blk) and c.endswith("_oof")]
            A = m[[c + "_oof" for c in cs]].to_numpy(float)
            B = m[[c + "_dep" for c in cs]].to_numpy(float)
            row[blk + "mean_abs_diff"] = float(np.abs(A - B).mean())
            row[blk + "argmax_agree"] = float((A.argmax(1) == B.argmax(1)).mean())
        ao = alarm(m.rename(columns=lambda c: c[:-4] if c.endswith("_oof") else c))
        ad = alarm(m.rename(columns=lambda c: c[:-4] if c.endswith("_dep") else c))
        row["alarm_rate_oof"], row["alarm_rate_dep"] = float(ao.mean()), float(ad.mean())
        row["alarm_agree"] = float((ao == ad).mean())
        per.append(row)
        res.append(row)
    R = pd.DataFrame(res)
    summ = {k: round(float(R[k].mean()), 4) for k in R if k not in ("run", "windows")} if len(R) else {}
    out = {"runs_compared": len(R), "windows": int(R.windows.sum()) if len(R) else 0, "mean_over_runs": summ,
           "per_run": per, "note": "deployed model is in-sample on these runs (they trained / calibrated it)"}
    Path(x.out).write_text(json.dumps(out, indent=1))
    print(json.dumps({"runs": len(R), **summ}))


if __name__ == "__main__":
    main()
