#!/usr/bin/env python3
"""
CTI input for the next PPO training, from the hierarchical 40-flow classifier under the revised protocol
(docs/CTI_STRUCTURAL_DIAGNOSIS.md): out-of-fold predictions for every measured run, in the column layout that
mtd/multi_mtd_ppo.py reads (TraceEnv takes every pt_* / ps_* / pn_* column as observation).

  pt_<technique>   technique head, temperature fitted on the held-out calibration runs of the fold
  ps_<flow>        P(flow) from the hierarchical head (position × next technique), temperature then top-label
                   isotonic fitted on the calibration runs, multiplied by 1 - ps_none
  ps_none          P(no attack yet): running mean of the technique head's benign probability over the windows seen,
                   reset by any window whose benign probability falls below 0.5 (the attack has started)
  pn_<next>        next-technique head (techniques, END), multiplied by 1 - ps_none; pn_none = ps_none

The observation has 11 + 41 + 12 columns instead of 11 + 8 + 11 in P3_predictions.csv, so a PPO policy has to be
retrained on it (multi_mtd_ppo.py --pred <this file>). Does not touch results/cti_scenario_eval/P3_predictions.csv.
usage: export_ppo_pred.py [--out ~/tifs/results/flow40_eval_v2/ppo_pred_hier.csv] [--encoder tcn] [--seed 0]
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import augment_flows  # noqa: E402
import flow39_models as fm  # noqa: E402
import flow40_diag_alt as AL  # noqa: E402
import flow40_diag_analyze as DA  # noqa: E402
from flow39_data import TECHS, Scaler, load, make_aug, sequences  # noqa: E402
from tifs.flow_graph import FLOW_IDS  # noqa: E402
from tifs.provenance import provenance  # noqa: E402


def no_attack_prob(pb):
    """causal P(no attack yet) from the benign probability of each window"""
    out, acc, n, started = np.zeros(len(pb)), 0.0, 0, False
    for t, p in enumerate(pb):
        if p < 0.5:
            started = True
        if started:
            out[t] = 0.0
            continue
        acc, n = acc + p, n + 1
        out[t] = acc / n
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", default="/home/user/tifs/data/cti_windows_flows40.csv")
    ap.add_argument("--out", default="/home/user/tifs/results/flow40_eval_v2/ppo_pred_hier.csv")
    ap.add_argument("--encoder", default="tcn")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    D = load(a.windows)
    S, R, base = D["singles"], D["real"], D["base"]
    augment_flows.MIN_SEG = 1
    A = make_aug(S, 40, seed=0)
    parts, info = [], []
    for f, (itr, ite) in enumerate(GroupKFold(5).split(R, groups=R["run_id"])):
        Rtr, Rte = R.iloc[itr], R.iloc[ite]
        runs = np.array(sorted(Rtr.run_id.unique()))
        cal_ids = set(np.random.default_rng(100 + f).permutation(runs)[:max(4, int(0.25 * len(runs)))])
        Rcal, Rfit = Rtr[Rtr.run_id.isin(cal_ids)], Rtr[~Rtr.run_id.isin(cal_ids)]
        fr = np.array(sorted(Rfit.run_id.unique()))
        es_ids = set(np.random.default_rng(200 + 10 * f + a.seed).permutation(fr)[:max(4, int(0.15 * len(fr)))])
        Res, Rtrain = Rfit[Rfit.run_id.isin(es_ids)], Rfit[~Rfit.run_id.isin(es_ids)]
        tr_df = pd.concat([A, Rtrain], ignore_index=True)
        sc = Scaler().fit(tr_df[base].to_numpy(float))
        tr, es, cal, te = ([AL.labels(s) for s in sequences(d, base, sc)] for d in (tr_df, Res, Rcal, Rte))
        m, ep = AL.train("hier", tr, es, a.seed, enc=a.encoder)
        oc, ot = AL.outputs(m, cal), AL.outputs(m, te)
        # calibration on the measured calibration runs
        zc = np.vstack([np.log(np.clip(AL.flow_from_hier(o["pos"], o["nxt"]), 1e-12, 1))[s["y"] >= 0] for o, s in zip(oc, cal)])
        yc = np.concatenate([s["y"][s["y"] >= 0] for s in cal])
        Tf = DA.fitT(zc, yc)
        Pc = fm.softmax(zc, Tf)
        tc = np.vstack([o["tech"] for o in oc]); ytc = np.concatenate([s["tech"] for s in cal])
        Tt = DA.fitT(tc, ytc)
        nx = np.vstack([o["nxt"][s["nxt"] >= 0] for o, s in zip(oc, cal)]); ynx = np.concatenate([s["nxt"][s["nxt"] >= 0] for s in cal])
        Tn = DA.fitT(nx, ynx)
        info.append({"fold": f, "epochs": ep, "T_flow": Tf, "T_tech": Tt, "T_next": Tn, "n_cal": len(cal), "n_test": len(te)})
        g_te = {rid: g.sort_values("w") for rid, g in Rte.groupby("run_id", sort=False)}
        for o, s in zip(ot, te):
            g = g_te[s["run_id"]].reset_index(drop=True)
            zf = np.log(np.clip(AL.flow_from_hier(o["pos"], o["nxt"]), 1e-12, 1))
            Pf = DA.recal_top(Pc, yc, fm.softmax(zf, Tf), "isotonic")
            Pt, Pn = fm.softmax(o["tech"], Tt), fm.softmax(o["nxt"], Tn)
            none = no_attack_prob(Pt[:, 0])
            df = g[["run_id", "w", "label", "next_tech", "latest_step", "path", "context"]].copy()
            df["scenario"] = g["flow"]
            df.loc[g["latest_step"].astype(int) < 0, "scenario"] = "none"
            for i, t in enumerate(TECHS):
                df["pt_" + t] = Pt[:, i].round(5)
            for i, fl in enumerate(FLOW_IDS):
                df["ps_" + fl] = (Pf[:, i] * (1 - none)).round(5)
            df["ps_none"] = none.round(5)
            for i, t in enumerate(AL.NEXT):
                df["pn_" + t] = (Pn[:, i] * (1 - none)).round(5)
            df["pn_none"] = none.round(5)
            df["pred_tech"] = [TECHS[i] for i in Pt.argmax(1)]
            ps = df[[c for c in df if c.startswith("ps_")]].to_numpy()
            names = [c[3:] for c in df if c.startswith("ps_")]
            df["pred_scenario"] = [names[i] for i in ps.argmax(1)]
            df["p_scenario"] = ps.max(1).round(5)
            pn = df[[c for c in df if c.startswith("pn_")]].to_numpy()
            nn = [c[3:] for c in df if c.startswith("pn_")]
            df["pred_next"] = [nn[i] for i in pn.argmax(1)]
            df["next_top2"] = [",".join(nn[j] for j in np.argsort(-r)[:2]) for r in pn]
            parts.append(df)
        print(json.dumps(info[-1]), flush=True)
    out = pd.concat(parts, ignore_index=True)
    lead = ["run_id", "w", "label", "scenario", "next_tech", "latest_step", "path", "context", "pred_tech",
            "pred_scenario", "p_scenario", "pred_next", "next_top2"]
    out = out[lead + [c for c in out if c not in lead]]
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(a.out, index=False)
    Path(a.out).with_suffix(".json").write_text(json.dumps(provenance(args=vars(a)) | {"folds": info,
                                                                                       "rows": len(out), "runs": out.run_id.nunique()}, indent=1, default=float))
    print(f"wrote {a.out}: {len(out)} rows, {out.run_id.nunique()} runs, {out.shape[1]} columns")


if __name__ == "__main__":
    main()
