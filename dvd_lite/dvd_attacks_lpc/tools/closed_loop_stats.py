#!/usr/bin/env python3
"""
Significance tests of the closed-loop runs (mtd/closed_loop.py) once every policy has >= 5 repetitions.

Block = (scenario, repetition): the same scenario and attack seed under every policy, so the policies are compared
paired within blocks.  Runs of different conditions (attacker profile, context, Wi-Fi or wired attacker) are never
mixed: if the folder holds more than one, --condition picks one.
  objective reached   per policy: rate with Wilson 95 % CI; all policies: Cochran's Q; pairs: exact McNemar
  R_norm, q_min,      per policy: mean with t 95 % CI; all policies: Friedman; pairs: Wilcoxon signed-rank
  loss_area
Pairwise p-values are Holm-adjusted within each metric.  Only valid runs (meta.json valid_run) and complete blocks
(every policy present) enter the tests; the excluded runs are listed.

usage: closed_loop_stats.py [--runs ~/tifs/data/mtd_closed_loop] [--metrics ~/tifs/results/analysis/resilience_metrics.csv]
                            [--out ~/tifs/results/closed_loop_stats.json]
"""
import argparse
import itertools
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.ci import wilson  # noqa: E402
from tifs.config import CLOSED_LOOP_DIR, RESULTS  # noqa: E402
from tifs.run_record import invalid_reasons  # noqa: E402

METRICS = ("R_norm", "q_min", "loss_area")


def tci(v):
    v = np.asarray(v, float)
    if v.size < 2:
        return {"mean": float(v.mean()) if v.size else None, "ci95": None, "n": int(v.size)}
    return {"mean": float(v.mean()), "ci95": float(stats.t.ppf(0.975, v.size - 1) * v.std(ddof=1) / math.sqrt(v.size)),
            "n": int(v.size)}


def holm(p):
    keys = sorted(p, key=p.get)
    out, run = {}, 0.0
    for i, k in enumerate(keys):
        run = max(run, min(1.0, (len(keys) - i) * p[k]))
        out[k] = run
    return out


def cochran_q(X):
    """X: blocks x treatments, 0/1"""
    X = np.asarray(X, float)
    k = X.shape[1]
    C, R, N = X.sum(0), X.sum(1), X.sum()
    den = k * N - (R ** 2).sum()
    if den == 0:
        return 0.0, 1.0
    q = (k - 1) * (k * (C ** 2).sum() - N ** 2) / den
    return float(q), float(stats.chi2.sf(q, k - 1))


def mcnemar(a, b):
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    n01, n10 = int(np.sum(~a & b)), int(np.sum(a & ~b))
    return 1.0 if n01 + n10 == 0 else float(stats.binomtest(n01, n01 + n10, 0.5).pvalue)


def load(runs_dir, metrics_csv, since=None):
    rows = []
    for mf in sorted(Path(runs_dir).glob("*/meta.json")):
        m = json.loads(mf.read_text())
        if m.get("kind") != "closed_loop":
            continue
        if since and mf.parent.name[:15] < since:
            continue
        rep = int(re.search(r"_r(\d+)$", mf.parent.name).group(1)) if re.search(r"_r(\d+)$", mf.parent.name) else 0
        rows.append({"run_id": m["run_id"], "scenario": m["scenario"], "policy": m["policy"], "rep": rep,
                     "valid": bool(m.get("valid_run")) and not invalid_reasons(m),
                     "condition": "/".join([m.get("attacker_profile") or "A1", str(m.get("context")),
                                            "wifi" if m.get("wifi_attacker") else "wired"]), "reached": bool(m.get("objective_reached")),
                     "n_actions": len(m.get("mtd_actions") or [])})
    df = pd.DataFrame(rows)
    if Path(metrics_csv).exists() and not df.empty:
        met = pd.read_csv(metrics_csv)[["run_id", *METRICS]]
        df = df.merge(met, on="run_id", how="left")
    return df


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=str(CLOSED_LOOP_DIR))
    ap.add_argument("--metrics", default=str(RESULTS / "analysis" / "resilience_metrics.csv"))
    ap.add_argument("--since", default="20261216", help="run-id prefix: only runs of this campaign or later")
    ap.add_argument("--condition", default="", help="attacker profile/context/link, e.g. A1/flight/wired")
    ap.add_argument("--out", default=str(RESULTS / "closed_loop_stats.json"))
    x = ap.parse_args()
    df = load(x.runs, x.metrics, x.since)
    if df.empty:
        print("no closed-loop runs"); return
    conds = sorted(df.condition.unique())
    if x.condition:
        df = df[df.condition == x.condition]
    if df.empty or df.condition.nunique() > 1:
        raise SystemExit(f"choose one condition with --condition: {', '.join(conds)}")
    excluded = df[~df.valid].run_id.tolist()
    # one run per (scenario, policy, rep): the latest VALID one (an invalid repeat does not replace a valid run)
    v = df[df.valid].sort_values("run_id").drop_duplicates(["scenario", "policy", "rep"], keep="last")
    pols = sorted(v.policy.unique())
    blocks = v.pivot_table(index=["scenario", "rep"], columns="policy", values="reached", aggfunc="first")
    complete = blocks.dropna().index
    res = {"condition": df.condition.iloc[0], "policies": pols, "n_blocks_complete": int(len(complete)), "excluded_invalid": excluded,
           "reps_per_policy": v.groupby("policy").size().to_dict(), "per_policy": {}, "omnibus": {}, "pairwise": {}}
    for p in pols:
        g = v[v.policy == p]
        res["per_policy"][p] = {"reached": wilson(int(g.reached.sum()), len(g)),
                                "n_actions": tci(g.n_actions),
                                **{m: tci(g[m].dropna()) for m in METRICS if m in g}}
    key = lambda d: d.set_index(["scenario", "rep"]).loc[complete]  # noqa: E731
    W = {p: key(v[v.policy == p]) for p in pols}
    if len(complete) >= 2 and len(pols) >= 2:
        X = np.column_stack([W[p]["reached"].astype(int).to_numpy() for p in pols])
        q, pq = cochran_q(X)
        res["omnibus"]["reached"] = {"test": "Cochran Q", "Q": q, "p": pq}
        for m in METRICS:
            if m not in v:
                continue
            Y = np.column_stack([W[p][m].to_numpy(float) for p in pols])
            ok = ~np.isnan(Y).any(1)
            if ok.sum() >= 2 and len(pols) >= 3:
                s, pf = stats.friedmanchisquare(*Y[ok].T)
                res["omnibus"][m] = {"test": "Friedman", "chi2": float(s), "p": float(pf), "n_blocks": int(ok.sum())}
        for metric in ("reached", *[m for m in METRICS if m in v]):
            pv, det = {}, {}
            for a, b in itertools.combinations(pols, 2):
                ya, yb = W[a][metric].to_numpy(float), W[b][metric].to_numpy(float)
                ok = ~(np.isnan(ya) | np.isnan(yb))
                if metric == "reached":
                    p_ = mcnemar(ya[ok] > 0, yb[ok] > 0); t = "exact McNemar"
                else:
                    p_ = 1.0 if np.allclose(ya[ok], yb[ok]) else float(stats.wilcoxon(ya[ok], yb[ok]).pvalue)
                    t = "Wilcoxon signed-rank"
                pv[f"{a}|{b}"] = p_
                det[f"{a}|{b}"] = {"diff_mean": float(np.mean(ya[ok] - yb[ok])), "p": p_, "test": t, "n": int(ok.sum())}
            for k, ph in holm(pv).items():
                det[k]["p_holm"] = ph
            res["pairwise"][metric] = det
    Path(x.out).write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({"n_blocks": res["n_blocks_complete"], "reps": res["reps_per_policy"],
                      "reached": {p: res["per_policy"][p]["reached"]["p"] for p in pols},
                      "omnibus": res["omnibus"]}, indent=1, default=float))


if __name__ == "__main__":
    main()
