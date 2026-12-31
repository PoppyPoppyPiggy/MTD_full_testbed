#!/usr/bin/env python3
"""
Consistency check of cti/live_cti_hier.LiveCTIHier on measured runs of cti_windows_flows40.csv:
  1. causality: rows fed incrementally (as the closed loop does, infer(rows[:t+1]) for every t) vs one batch pass
     over the full run: max abs difference per column
  2. export equivalence: the batch pass vs the cti/export_ppo_pred.py transformation done with its own code path
     (flow40_diag_alt.outputs on the default device, flow40_diag_analyze.recal_top, export no_attack_prob)
  3. pre-attack behaviour on all measured runs (held-out calibration runs vs training runs): mean ps_none before the
     attack, rate of windows whose argmax pt != benign before the attack (false alarms) and during the attack
  4. time per infer() call for a 120-window run
usage: check_live_cti_hier.py [--model-dir ~/tifs/results/cti_live] [--runs 5]   (GPU venv)
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import export_ppo_pred as EX  # noqa: E402
import flow39_models as fm  # noqa: E402
import flow40_diag_alt as AL  # noqa: E402
import flow40_diag_analyze as DA  # noqa: E402
from live_cti_hier import DEFAULT_DIR, LiveCTIHier  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", default="/home/user/tifs/data/cti_windows_flows40.csv")
    ap.add_argument("--model-dir", default=DEFAULT_DIR)
    ap.add_argument("--runs", type=int, default=5)
    a = ap.parse_args()
    L = LiveCTIHier(a.model_dir)
    prov = json.loads((Path(a.model_dir) / "tcn_hier_provenance.json").read_text())
    cal_runs, es_runs = set(prov["cal_runs"]), set(prov["es_runs"])
    df = pd.read_csv(a.windows)
    R = df[df.kind == "campaign"]
    groups = {rid: g.sort_values("w").reset_index(drop=True) for rid, g in R.groupby("run_id", sort=False)}
    gaps = [rid for rid, g in groups.items() if not (g.w.to_numpy() == np.arange(len(g))).all()]
    print(f"{len(groups)} measured runs; runs whose w is not 0..T-1: {len(gaps)}")
    # 1 + 2 on runs picked over the calibration (held-out) and training runs
    rng = np.random.default_rng(0)
    pick = list(rng.permutation(sorted(cal_runs & set(groups)))[:3]) + \
        list(rng.permutation(sorted(set(groups) - cal_runs - es_runs))[:a.runs - 3])
    import torch
    k = L.meta["model_kwargs"]                             # export path: separate copy on the default (GPU) device
    Mx = AL.Model(k["d_in"], k["kind"], k["enc"])
    Mx.load_state_dict(torch.load(Path(a.model_dir) / "tcn_hier.pt", map_location="cpu"))
    Mx.to(fm.DEV).eval()
    worst_inc, worst_exp = {}, {}
    for rid in pick:
        g = groups[rid]
        rows = g[L.base].to_dict("records")
        B = L.infer_batch(rows)
        inc = []
        for t in range(len(rows)):
            pt, ps, pn = L.infer(rows[:t + 1])
            inc.append(pt | ps | pn)
        I = pd.DataFrame(inc)[L.columns]
        d_inc = (I - B).abs().max()
        # export code path
        s = {"x": L.features(rows), "y": np.zeros(len(rows), np.int64)}
        d_exp = {}
        for tf32 in (True, False):                          # GPU default: cuDNN convolutions may use TF32
            torch.backends.cudnn.allow_tf32 = tf32
            o = AL.outputs(Mx, [s])[0]
            zf = np.log(np.clip(AL.flow_from_hier(o["pos"], o["nxt"]), 1e-12, 1))
            Pf = DA.recal_top(L.meta["Pc"], L.meta["yc"], fm.softmax(zf, L.Tf), "isotonic")
            Pt, Pn = fm.softmax(o["tech"], L.Tt), fm.softmax(o["nxt"], L.Tn)
            none = EX.no_attack_prob(Pt[:, 0])
            E = np.round(np.column_stack([Pt, Pf * (1 - none)[:, None], none, Pn * (1 - none)[:, None], none]), 5)
            d_exp[tf32] = float(np.abs(E - B.to_numpy()).max())
        torch.backends.cudnn.allow_tf32 = True
        worst_inc[rid] = float(d_inc.max()); worst_exp[rid] = d_exp[False]
        print(f"{rid} ({'cal' if rid in cal_runs else 'train'}, {len(rows)} windows): incremental vs batch max |d| "
              f"{d_inc.max():.2e} (column {d_inc.idxmax()}); export path (GPU) vs batch max |d| "
              f"{d_exp[True]:.2e} with TF32, {d_exp[False]:.2e} without")
    # 3 pre-attack behaviour on all measured runs
    stat = {"cal": [], "train": []}
    for rid, g in groups.items():
        B = L.infer_batch(g[L.base])
        pre = g.latest_step.astype(int).to_numpy() < 0
        alarm = B[L.cols_pt].to_numpy().argmax(1) != 0
        active = (~pre) & (g.label.to_numpy() != "benign")      # attacker packets in the window
        stat["cal" if rid in cal_runs else "train"].append((B.ps_none.to_numpy()[pre], alarm[pre], alarm[~pre],
                                                             int(alarm[pre].any()), alarm[active],
                                                             B.pt_benign.to_numpy()[pre]))
    res = {}
    for k, v in stat.items():
        if not v:
            continue
        res[k] = {"runs": len(v), "pre_windows": int(sum(len(x[0]) for x in v)),
                  "mean_ps_none_pre": float(np.concatenate([x[0] for x in v]).mean()),
                  "false_alarm_rate_pre": float(np.concatenate([x[1] for x in v]).mean()),
                  "runs_with_any_pre_alarm": int(sum(x[3] for x in v)),
                  "min_pt_benign_pre": float(np.concatenate([x[5] for x in v]).min()),
                  "non_benign_rate_during": float(np.concatenate([x[2] for x in v]).mean()),
                  "non_benign_rate_active_windows": float(np.concatenate([x[4] for x in v]).mean())}
    print(json.dumps(res, indent=1))
    # 4 timing for a 120-window run
    g = max(groups.values(), key=len)
    rows = g[L.base].to_dict("records")
    rows = (rows * (120 // len(rows) + 1))[:120]
    L.infer(rows)
    n, t0 = 50, time.perf_counter()
    for _ in range(n):
        L.infer(rows)
    cpu_ms = (time.perf_counter() - t0) / n * 1e3
    print(f"infer() on a 120-window run: {cpu_ms:.2f} ms per call (CPU, 1 thread)")
    print(json.dumps({"max_incremental_vs_batch": max(worst_inc.values()), "max_export_vs_batch": max(worst_exp.values()),
                      "ms_per_call_120": cpu_ms}))


if __name__ == "__main__":
    main()
