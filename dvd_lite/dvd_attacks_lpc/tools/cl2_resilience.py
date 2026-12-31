#!/usr/bin/env python3
"""
Resilience R on closed loop 2 (A2 attacker), EVAL_CRITERIA §19: a POST-HOC EXPLORATORY analysis whose definition
was fixed (commit 4da12ea) before anything here was computed.  Breach is reported beside it.

  Q(t)   = Q_c2(t) * G(t)            Q_c2: tifs.metrics.resilience.q_c2 on the CC radio capture; G = [goal not reached]
  Q_L(t) = Q(t) * (1 - min(1, sum_i u_i(l_i(t))))   u: measured member legit_unavail (flight), l: level in force
  R_H    = mean of Q over [t_a, t_a + H)   H = 117 s (all measured)  and  600 s (A2 budget; after the capture:
           reached -> 0, not reached -> median Q_c2 of the run's last 10 s, an assumption)
  RMST_H = E[min(T_goal, H)];  stage delay = t_end(stage k) - t_a where both arms achieved stage k
Paired by block (flow, seed), last valid run per arm; block bootstrap 10000 (seed 2026) and Wilcoxon signed-rank.

usage: cl2_resilience.py RUN_ROOT [--jobs 4]
"""
import argparse
import glob
import json
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.metrics.network import analyse_run  # noqa: E402
from tifs.metrics.resilience import q_c2  # noqa: E402

H_OBS, H_BUDGET, TAIL_S = 117, 600, 10
PREP_FAIL_BLOCKS = {307, 315, 344, 424}           # seeds (blocks) of the 4 runs with a failed preparation (§18 a)


def series_of(args):
    run_dir, cache = Path(args[0]), Path(args[1])
    f = cache / f"{run_dir.name}.csv"
    if f.exists():
        return str(f)
    try:
        s, _ = analyse_run(run_dir)
        s.to_csv(f, index=False)
        return str(f)
    except Exception as e:  # noqa: BLE001
        return f"error:{run_dir.name}:{e}"


def member_cost(root):
    rows = json.loads((root / "results/mtd_resource_costs_hop_member.json").read_text())["rows"]
    df = pd.DataFrame(rows)
    df = df[df.context == "flight"]
    return {(m, round(float(lv), 2)): float(v) for (m, lv), v in df.groupby(["mech", "level"]).legit_unavail.mean().items()}


def run_metrics(meta, s, cost, missing):
    # true attack start: in A2 runs steps[i].t_start is the LAST attempt's start; earlier attempts are in a2
    t0 = meta["t_capture_start"]
    starts = [meta["t_attack_start"]] + [st["t_start"] for st in meta["steps"]] + [
        at["t_start"] for st in meta["steps"] for at in (st.get("a2") or {}).get("attempts_before_last") or []
        if at.get("t_start")]
    ta = min(starts)
    a = int(ta - t0)
    qc = q_c2(s)
    n_obs = len(qc) - a
    path = meta["path"]
    t_goal = None
    if meta["objective_reached"]:
        last = [st for st in meta["steps"] if st["technique"] == path[-1] and st.get("achieved")]
        t_goal = (last[-1] if last else meta["steps"][-1])["t_end"] - ta
    # level in force per window w (decision logged with t_rel = w is in force for window w)
    lv = {e["t_rel"]: e.get("level_chosen") or {} for e in meta.get("mtd_log") or []}
    out = {"run_id": meta["run_id"], "flow": meta["scenario"], "arm": meta["policy"],
           "seed": int(re.search(r"_r(\d+)$", meta["run_id"]).group(1)), "reached": bool(meta["objective_reached"]),
           "t_goal_s": None if t_goal is None else round(t_goal, 1), "obs_after_attack_s": n_obs,
           "prep_ok": meta["prepare"].get("hb") is True and not any(str(v).startswith("err") for v in meta["prepare"].values())}
    tail = float(np.median(qc[max(a, len(qc) - TAIL_S):])) if len(qc) > a else 0.0
    for H in (H_OBS, H_BUDGET):
        q = np.empty(H)
        ql = np.empty(H)
        for k in range(H):
            w = a + k
            g = 0.0 if (t_goal is not None and k >= t_goal) else 1.0
            c = qc[w] if w < len(qc) else tail
            used = 0.0
            for m, l in (lv.get(w) or {}).items():
                if l:
                    key = (m, round(float(l), 2))
                    if key not in cost:
                        missing.add(key)
                    used += cost.get(key, 0.0)
            q[k] = c * g
            ql[k] = q[k] * (1 - min(1.0, used))
        out[f"R_{H}"] = round(float(q.mean()), 4)
        out[f"RL_{H}"] = round(float(ql.mean()), 4)
        out[f"rmst_{H}"] = round(min(t_goal, H) if t_goal is not None else H, 1)
        out[f"reached_by_{H}"] = t_goal is not None and t_goal < H
    out["stage_t"] = {st["i"]: round(st["t_end"] - ta, 1) for st in meta["steps"] if st.get("achieved")}
    return out


def paired(df, a, b, col, rng):
    x = df.pivot_table(index=["flow", "seed"], columns="arm", values=col, aggfunc="first").dropna(subset=[a, b])
    d = (x[a] - x[b]).to_numpy(dtype=float)
    if len(d) == 0:
        return None
    bs = np.array([d[rng.integers(0, len(d), len(d))].mean() for _ in range(10000)])
    nz = d[d != 0]
    p = float(wilcoxon(nz).pvalue) if len(nz) >= 1 and np.any(nz) else 1.0
    return {"blocks": len(d), f"mean_{a}": round(float(x[a].mean()), 4), f"mean_{b}": round(float(x[b].mean()), 4),
            "mean_diff": round(float(d.mean()), 4), "ci95": [round(float(np.percentile(bs, 2.5)), 4),
                                                             round(float(np.percentile(bs, 97.5)), 4)],
            "median_diff": round(float(np.median(d)), 4), "wilcoxon_p": round(p, 4), "zero_diffs": int((d == 0).sum()),
            f"{a}_better": int((d > 0).sum()), f"{b}_better": int((d < 0).sum())}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--jobs", type=int, default=4)
    x = ap.parse_args()
    root = Path(x.root)
    out_dir = root / "results/closed_loop_a2"
    cache = out_dir / "resilience_series"
    cache.mkdir(parents=True, exist_ok=True)
    metas = {}
    for p in sorted(glob.glob(str(root / "data/mtd_closed_loop/*_wifi_A2_r[34][0-9][0-9]/meta.json"))):
        m = json.loads(Path(p).read_text())
        if m.get("valid_run"):
            rep = int(re.search(r"_r(\d+)$", m["run_id"]).group(1))
            k = (m["scenario"], rep, m["policy"])
            if k not in metas or m["run_id"] > metas[k][0]["run_id"]:
                metas[k] = (m, Path(p).parent)
    with ProcessPoolExecutor(x.jobs) as ex:
        files = list(ex.map(series_of, [(str(d), str(cache)) for m, d in metas.values()]))
    cost, missing, rows, errs = member_cost(root), set(), [], [f for f in files if f.startswith("error")]
    for (m, d), f in zip(metas.values(), files):
        if f.startswith("error"):
            continue
        rows.append(run_metrics(m, pd.read_csv(f), cost, missing))
    df = pd.DataFrame(rows)
    rng = np.random.default_rng(2026)
    res = {"registered": "EVAL_CRITERIA §19 (4da12ea): post-hoc exploratory, not primary, not a registered secondary",
           "runs": len(df), "unanalysable": errs, "cost_levels_missing_in_table": sorted(map(list, missing)),
           "per_arm": df.groupby("arm").agg(runs=("run_id", "size"), breach=("reached", "mean"),
                                           R_117=("R_117", "mean"), R_600=("R_600", "mean"), RL_117=("RL_117", "mean"),
                                           RL_600=("RL_600", "mean"), rmst_117=("rmst_117", "mean"),
                                           rmst_600=("rmst_600", "mean")).round(4).to_dict("index")}
    for name, sub in (("all_blocks", df), ("without_prep_fail_blocks", df[~df.seed.isin(PREP_FAIL_BLOCKS)])):
        r = {}
        for b in ("static_all", "threshold"):
            for col in ("R_117", "R_600", "RL_117", "RL_600", "rmst_117", "rmst_600"):
                r[f"ppo_vs_{b}:{col}"] = paired(sub, "ppo", b, col, rng)
            br = sub.pivot_table(index=["flow", "seed"], columns="arm", values="reached", aggfunc="first").dropna(
                subset=["ppo", b])
            r[f"ppo_vs_{b}:breach"] = {"blocks": len(br), "ppo": int(br.ppo.sum()), b: int(br[b].sum())}
        # stage delay: blocks where both arms achieved stage k
        st = {}
        for b in ("static_all",):
            for k in range(5):
                dd = []
                for (f, s), g in sub.groupby(["flow", "seed"]):
                    pa = g[g.arm == "ppo"]
                    pb = g[g.arm == b]
                    if len(pa) and len(pb):
                        ta, tb = pa.stage_t.iloc[0].get(k), pb.stage_t.iloc[0].get(k)
                        if ta is not None and tb is not None:
                            dd.append(ta - tb)
                if dd:
                    dd = np.array(dd)
                    bs = np.array([dd[rng.integers(0, len(dd), len(dd))].mean() for _ in range(10000)])
                    st[f"stage{k}"] = {"blocks": len(dd), "mean_ppo_minus_static_s": round(float(dd.mean()), 1),
                                       "ci95": [round(float(np.percentile(bs, 2.5)), 1),
                                                round(float(np.percentile(bs, 97.5)), 1)],
                                       "median_s": round(float(np.median(dd)), 1)}
        r["stage_delay_ppo_vs_static"] = st
        res[name] = r
    (out_dir / "resilience_posthoc.json").write_text(json.dumps(res, indent=1, default=str))
    df.drop(columns=["stage_t"]).to_csv(out_dir / "resilience_posthoc_runs.csv", index=False)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
