#!/usr/bin/env python3
"""
Final hierarchical 40-flow CTI classifier (TCN encoder) for live use in the closed loop (cti/live_cti_hier.py).

Same recipe as one fold of cti/export_ppo_pred.py, but with no test fold: every measured run is used.
  calibration runs     25 % of the measured runs (rng 100), never trained on: temperatures T_flow / T_tech / T_next
                       and the top-label isotonic recalibration data (Pc = softmax(flow logits / T_flow), yc)
  early stopping       15 % of the remaining measured runs (rng 200 + seed)
  training             the rest of the measured runs + augmented flows (augment_flows.MIN_SEG = 1, 40 per flow, seed 0)
Writes <out>/tcn_hier.pt (state_dict, CPU tensors), tcn_hier_meta.pkl, tcn_hier_provenance.json.
usage: train_live_cti.py [--out ~/tifs/results/cti_live] [--seed 0]   (GPU venv: ~/tifs/.venv_gpu)
"""
import argparse
import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import augment_flows  # noqa: E402
import flow39_models as fm  # noqa: E402
import flow40_diag_alt as AL  # noqa: E402
import flow40_diag_analyze as DA  # noqa: E402
from flow39_data import TECHS, Scaler, load, make_aug, sequences  # noqa: E402
from tifs.flow_graph import FLOW_IDS  # noqa: E402
from tifs.provenance import provenance  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", default="/home/user/tifs/data/cti_windows_flows40.csv")
    ap.add_argument("--out", default="/home/user/tifs/results/cti_live")
    ap.add_argument("--encoder", default="tcn")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    t0 = time.time()
    D = load(a.windows)
    S, R, base = D["singles"], D["real"], D["base"]
    augment_flows.MIN_SEG = 1
    A = make_aug(S, 40, seed=0)
    runs = np.array(sorted(R.run_id.unique()))
    cal_ids = set(np.random.default_rng(100).permutation(runs)[:max(4, int(0.25 * len(runs)))])
    Rcal, Rfit = R[R.run_id.isin(cal_ids)], R[~R.run_id.isin(cal_ids)]
    fr = np.array(sorted(Rfit.run_id.unique()))
    es_ids = set(np.random.default_rng(200 + a.seed).permutation(fr)[:max(4, int(0.15 * len(fr)))])
    Res, Rtrain = Rfit[Rfit.run_id.isin(es_ids)], Rfit[~Rfit.run_id.isin(es_ids)]
    tr_df = pd.concat([A, Rtrain], ignore_index=True)
    X = tr_df[base].to_numpy(float)
    if np.isnan(X).any():
        raise ValueError("NaN in the training features")
    sc = Scaler().fit(X)
    tr, es, cal = ([AL.labels(s) for s in sequences(d, base, sc)] for d in (tr_df, Res, Rcal))
    m, ep = AL.train("hier", tr, es, a.seed, enc=a.encoder)
    oc = AL.outputs(m, cal)
    zc = np.vstack([np.log(np.clip(AL.flow_from_hier(o["pos"], o["nxt"]), 1e-12, 1))[s["y"] >= 0] for o, s in zip(oc, cal)])
    yc = np.concatenate([s["y"][s["y"] >= 0] for s in cal])
    Tf = DA.fitT(zc, yc)
    Pc = fm.softmax(zc, Tf)
    tc = np.vstack([o["tech"] for o in oc]); ytc = np.concatenate([s["tech"] for s in cal])
    Tt = DA.fitT(tc, ytc)
    nx = np.vstack([o["nxt"][s["nxt"] >= 0] for o, s in zip(oc, cal)]); ynx = np.concatenate([s["nxt"][s["nxt"] >= 0] for s in cal])
    Tn = DA.fitT(nx, ynx)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    torch.save({k: v.detach().cpu() for k, v in m.state_dict().items()}, out / "tcn_hier.pt")
    meta = {"base": list(base), "scaler_mu": np.asarray(sc.mu), "scaler_sd": np.asarray(sc.sd),
            "T_flow": float(Tf), "T_tech": float(Tt), "T_next": float(Tn), "Pc": np.asarray(Pc), "yc": np.asarray(yc),
            "TECHS": list(TECHS), "FLOW_IDS": list(FLOW_IDS), "NEXT": list(AL.NEXT), "POS": [list(p) for p in AL.POS],
            "model_kwargs": {"d_in": len(base), "kind": "hier", "enc": a.encoder}, "epochs": ep, "seed": a.seed,
            "pool": any(c.startswith("pool_") for c in base)}
    (out / "tcn_hier_meta.pkl").write_bytes(pickle.dumps(meta))
    stats = {"epochs": ep, "T_flow": Tf, "T_tech": Tt, "T_next": Tn, "n_measured_runs": len(runs),
             "n_cal_runs": len(cal_ids), "n_es_runs": len(es_ids), "n_train_measured_runs": Rtrain.run_id.nunique(),
             "n_aug_flows": A.run_id.nunique(), "n_cal_windows_flow": int(len(yc)),
             "cal_runs": sorted(cal_ids), "es_runs": sorted(es_ids), "seconds": round(time.time() - t0, 1)}
    (out / "tcn_hier_provenance.json").write_text(json.dumps(provenance(args=vars(a)) | stats, indent=1, default=float))
    print(json.dumps({k: v for k, v in stats.items() if not k.endswith("_runs") or k.startswith("n_")}, default=float))


if __name__ == "__main__":
    main()
