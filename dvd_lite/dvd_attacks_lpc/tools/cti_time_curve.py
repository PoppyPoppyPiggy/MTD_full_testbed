#!/usr/bin/env python3
"""CTI accuracy against attack time, from the saved predictions of cti/compare_classifiers.py (nothing is trained).

python tools/cti_time_curve.py DIR --code CHECKOUT/dvd_lite/dvd_attacks_lpc -o curve.json

Same rows, calibration and averaging as the registered report: one accuracy per run (mean over the seeds), then the mean over
the runs.  bins: attack windows of a run split into ten equal parts of its duration.  seconds: windows up to t s, runs that are
still going only, so the set of runs changes with t (n is given).  Descriptive, not a registered comparison."""
import argparse
import json
import pickle
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("out", type=Path)
ap.add_argument("--code", type=Path, default=Path(__file__).resolve().parents[1])
ap.add_argument("-o", type=Path, default=Path("curve.json"))
ap.add_argument("--models", default="tcn_hier,gru_hier,transformer_hier,rf_hier,xgb_hier,lgbm_hier,minirocket_hier")
ap.add_argument("--bins", type=int, default=10)
ap.add_argument("--step", type=int, default=20, help="width of a time bin in seconds")
a = ap.parse_args()
sys.path[:0] = [str(a.code / "cti"), str(a.code)]
from compare_classifiers import calibrated  # noqa: E402

res = {"source": str(a.out), "models": {}}
for m in a.models.split(","):
    files = sorted((a.out / "raw").glob(f"f*_s*_{m}.pkl"))
    prog, secs, whole, length = defaultdict(list), defaultdict(list), defaultdict(list), {}
    for f in files:
        for rid, P, _, y in calibrated(pickle.loads(f.read_bytes())):
            hit, n = (P.argmax(1) == y).astype(float), len(y)
            b = np.minimum(np.arange(n) * a.bins // n, a.bins - 1)
            prog[rid].append([hit[b == i].mean() if (b == i).any() else np.nan for i in range(a.bins)])
            s = np.arange(n) // a.step
            secs[rid].append([hit[s == i].mean() for i in range(s[-1] + 1)])
            whole[rid].append(hit.mean())
            length[rid] = n
    runs = sorted(prog)
    X = np.array([np.mean(prog[r], 0) for r in runs])
    pick = np.random.default_rng(2026).integers(0, len(runs), (5000, len(runs)))
    boot = np.nanmean(X[pick], 1)
    T = {r: np.mean(secs[r], 0) for r in runs}
    by_t = [[T[r][i] for r in runs if len(T[r]) > i] for i in range(max(map(len, T.values())))]
    res["models"][m] = {
        "cells": len(files), "runs": len(runs), "all": float(np.mean([np.mean(whole[r]) for r in runs])),
        "bins": np.nanmean(X, 0).round(4).tolist(), "bins_n": np.isfinite(X).sum(0).tolist(),
        "bins_ci95": np.nanpercentile(boot, [2.5, 97.5], axis=0).round(4).T.tolist(),
        "seconds": [{"from": i * a.step, "acc": round(float(np.mean(v)), 4), "n": len(v)} for i, v in enumerate(by_t)]}
    res["windows_per_run"] = {k: float(v) for k, v in zip(("min", "median", "max"), np.percentile(list(length.values()), [0, 50, 100]))}
a.o.write_text(json.dumps(res, indent=1))
for m, r in res["models"].items():
    print(m, r["cells"], r["runs"], round(r["all"], 3), [round(x, 3) for x in r["bins"]])
