#!/usr/bin/env python3
"""
§33 E-F mixed closed loop (EVAL_CRITERIA §33): R_600 (§19, via cl2_resilience.run_metrics) and breach inside the
600 s window (goal step achieved before attack start + 600 s), per run; paired block differences with block-bootstrap
95 % CIs (10000, seed 2026), overall and per attacker type; executor checks; agreement with the simulator's
per-type R / breach of the registered §31-rerun merge.  CIs only, no tests.

usage: s33_analysis.py BASE (runs/s33/main) [--sim MERGED_REPORT] [--runs-glob GLOB] [--jobs 8] [--out JSON]
  --runs-glob: analyse these run dirs instead of the block logs (the smoke check), no pairing
"""
import argparse
import glob
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cl2_resilience import run_metrics, series_of  # noqa: E402

ARMS = ["none", "constant", "ppo"]
PAIRS = [("ppo", "constant"), ("ppo", "none"), ("constant", "none")]
SIM_KEY = {"ppo": "ppo_selected", "constant": "constant_rate_f0.5.constant_rate", "none": "no_mtd"}


def boot(d, rng, n=10000):
    d = np.asarray(d, dtype=float)
    if not len(d):
        return None
    bs = np.array([d[rng.integers(0, len(d), len(d))].mean() for _ in range(n)])
    return [round(float(np.percentile(bs, 2.5)), 4), round(float(np.percentile(bs, 97.5)), 4)]


def checks(meta):
    L = meta.get("mtd_log") or []
    us = [v for x in L for v in (x.get("u") or {}).values()]
    rho = [v for x in L for v in (x.get("rho") or {}).values()]
    q = {(x.get("level") or {}).get("src_quarantine") for x in L}
    return {"windows": len(L), "skipped": int(sum(x.get("skipped_windows", 0) for x in L)),
            "quarantine_always_1": q == {1.0}, "u_mean": float(np.mean(us)) if us else 0.0,
            "u_min": float(min(us)) if us else 0.0, "u_max": float(max(us)) if us else 0.0,
            "rho_max": float(max(rho)) if rho else 0.0, "moves": len(meta.get("moves") or []),
            "wifi_assoc": ((meta.get("wifi_attacker") or {}).get("join") or {}).get("associated")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--sim", default="/home/user/tifs/runs/s31/fix1/mix0.5/merged/multi_mtd_ppo_report.json")
    ap.add_argument("--runs-glob", default="")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    B = Path(a.base)
    if a.runs_glob:
        sel = [{"block": None, "arm": None, "dir": Path(p)} for p in sorted(glob.glob(a.runs_glob))]
    else:
        recs = [json.loads(l) for f in sorted(B.glob("runs_s*.jsonl")) for l in open(f) if l.strip()]
        done = {int(p.name[6:]) for p in B.glob("done_b*")}
        dropped = sorted(int(p.name[9:]) for p in B.glob("dropped_b*"))
        sel = []
        for (b, arm), g in pd.DataFrame(recs).groupby(["block", "arm"]):
            if b not in done:
                continue
            ok = [r for r in g.to_dict("records") if r["result"] and r["result"].get("valid")]
            sel.append({"block": int(b), "arm": arm, "dir": B / "runs" / ok[-1]["result"]["run"]})
    cache = B / "series_cache"
    cache.mkdir(exist_ok=True)
    with ProcessPoolExecutor(a.jobs) as ex:
        ser = list(ex.map(series_of, [(str(s["dir"]), str(cache)) for s in sel]))
    rows, errs = [], []
    for s, f in zip(sel, ser):
        meta = json.loads((s["dir"] / "meta.json").read_text())
        if f.startswith("error:"):
            errs.append(f); continue
        meta["policy"] = meta["arm"]
        m = run_metrics(meta, pd.read_csv(f), {}, set())
        rows.append({"block": meta.get("block"), "type": meta.get("attacker_type"), "scenario": meta["scenario"],
                     "arm": meta["arm"], "R_600": m["R_600"], "breach_600": bool(m["reached_by_600"]),
                     "objective_reached_meta": bool(meta["objective_reached"]), "t_goal_s": m["t_goal_s"],
                     **checks(meta)})
    df = pd.DataFrame(rows)
    res = {"n_runs": len(df), "series_errors": errs}
    if not a.runs_glob:
        res.update({"blocks_complete": int(df.block.nunique()), "blocks_dropped": dropped,
                    "blocks_by_type": df.drop_duplicates("block").type.value_counts().to_dict()})
    res["by_arm"] = {f"{t}|{arm}": {"n": int(len(g)), "R_600": round(float(g.R_600.mean()), 4),
                                    "breach_600": round(float(g.breach_600.mean()), 4),
                                    "objective_reached_meta": round(float(g.objective_reached_meta.mean()), 4)}
                     for (t, arm), g in df.groupby(["type", "arm"])} if len(df) else {}
    res["checks"] = {arm: {"quarantine_always_1": bool(g.quarantine_always_1.all()), "skipped": int(g.skipped.sum()),
                           "u_mean": round(float(g.u_mean.mean()), 3), "u_min": round(float(g.u_min.min()), 3),
                           "u_max": round(float(g.u_max.max()), 3), "rho_max": round(float(g.rho_max.max()), 4),
                           "moves_mean": round(float(g.moves.mean()), 1),
                           "wifi_assoc_member_runs": f"{int((g[g.type == 'member'].wifi_assoc == True).sum())}/"  # noqa: E712
                                                     f"{int((g.type == 'member').sum())}"}
                       for arm, g in df.groupby("arm")} if len(df) else {}
    if not a.runs_glob and len(df):
        rng = np.random.default_rng(2026)
        res["paired"] = {}
        for scope in ("all", "member", "outsider"):
            d0 = df if scope == "all" else df[df.type == scope]
            for col in ("R_600", "breach_600"):
                x = d0.pivot_table(index="block", columns="arm", values=col, aggfunc="first").astype(float)
                for p, q in PAIRS:
                    if p not in x or q not in x:
                        continue
                    d = (x[p] - x[q]).dropna().astype(float).to_numpy()
                    res["paired"][f"{scope}|{col}|{p}-{q}"] = {"blocks": int(len(d)), "mean_diff": round(float(d.mean()), 4)
                                                               if len(d) else None, "ci95": boot(d, rng)}
            for arm in ARMS:
                g = d0[d0.arm == arm]
                for col in ("R_600", "breach_600"):
                    res.setdefault("arm_ci", {})[f"{scope}|{arm}|{col}"] = {
                        "mean": round(float(g[col].astype(float).mean()), 4) if len(g) else None,
                        "ci95": boot(g[col].astype(float).to_numpy(), rng)}
        sim = json.loads(Path(a.sim).read_text())
        # per-type held-out results as tools/s31_report.py reads them: the selected PPO seed and every baseline
        bt = {"ppo_selected": (sim["ppo"]["0.5"]["selected_median"].get("heldout_eval") or {}).get("by_type")}
        for k, v in sim["baselines"].items():
            if isinstance(v, dict):
                if "by_type" in v:
                    bt[k] = v["by_type"]
                for kk, vv in v.items():
                    if isinstance(vv, dict) and "by_type" in vv:
                        bt[f"{k}.{kk}"] = vv["by_type"]
        res["simulator_agreement"] = {}
        for arm in ARMS:
            for scope, key in (("member", "member_active"), ("outsider", "outsider_active")):
                sv = (bt.get(SIM_KEY[arm]) or {}).get(key)
                if not sv:
                    continue
                for col, sk in (("R_600", "R"), ("breach_600", "breach")):
                    ci = res["arm_ci"].get(f"{scope}|{arm}|{col}", {}).get("ci95")
                    res["simulator_agreement"][f"{scope}|{arm}|{col}"] = {
                        "simulator": round(float(sv[sk]), 4), "closed_loop_ci95": ci,
                        "inside": None if ci is None else bool(ci[0] <= sv[sk] <= ci[1])}
    print(json.dumps(res, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1))
        df.to_csv(Path(a.out).with_suffix(".csv"), index=False)


if __name__ == "__main__":
    main()
