#!/usr/bin/env python3
"""
Structural diagnosis of the 40-flow identification (why ECE stays at ~0.13): training runs (GPU) whose outputs
cti/flow40_diag_analyze.py turns into diagnostics D1-D7 and the graph-constrained alternative.

Same protocol as cti/flow39_eval.py "real" (GroupKFold(5) over the measured runs, train = augmented flows + measured
runs of the other folds, causal TCN, early stopping on split_val), with one change that every variant shares: a
calibration set of REAL runs (25 % of the training folds' measured runs, by run) is held out of training, so a
calibrator can be fitted on the test distribution instead of the augmentation-dominated validation split.

Variants (TCN, same seed / fold / data otherwise)
  base       features as in flow39_eval
  oracle     features + one-hot of the true current technique label (D3: is technique recognition the bottleneck?)
  techonly   one-hot of the true technique label only, no traffic features (D5: sequence information alone)
  real0/1/2  at most 0 / 1 / 2 measured training runs per flow (D6: learning curve in measured runs)

Saved per (fold, seed, variant), pickle: per run of test / calibration / training-real / validation sequences:
flow and technique logits for every window, labels, steps, technique label, attacker packets, kind.

usage: flow40_diag_run.py --out ~/tifs/results/flow40_diag [--seeds 3] [--variants base,oracle,techonly,real0,real1,real2]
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
from sklearn.model_selection import GroupKFold

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import flow39_models as fm  # noqa: E402
from flow39_data import TECHS, Scaler, load, make_aug, sequences  # noqa: E402
from flow39_eval import split_val  # noqa: E402
from tifs.flow_graph import FLOW_IDS  # noqa: E402
from tifs.provenance import provenance  # noqa: E402

NF, NT = len(FLOW_IDS), len(TECHS)


@torch.no_grad()
def both_logits(m, seqs, bs=64):
    m.eval()
    out = []
    for b in fm._batches(seqs, bs):
        x = fm._pad(b, "x", 0, np.float32)
        lf, lt = m(x)
        lf, lt = lf.float().cpu().numpy(), lt.float().cpu().numpy()
        out += [(lf[i, :len(s["y"])], lt[i, :len(s["y"])]) for i, s in enumerate(b)]
    return out


def with_input(seqs, mode):
    """oracle: append one-hot of the true technique label; techonly: the one-hot alone"""
    if mode == "base" or mode.startswith("real"):
        return seqs
    out = []
    for s in seqs:
        oh = np.eye(NT, dtype=np.float32)[s["tech"]]
        s2 = dict(s)
        s2["x"] = np.concatenate([s["x"], oh], 1) if mode == "oracle" else oh
        out.append(s2)
    return out


def pack(seqs, logits, df):
    pk = df.set_index(["run_id", "w"])["attacker_pkts"] if df is not None else None
    out = []
    for s, (lf, lt) in zip(seqs, logits):
        ap = pk.reindex(pd.MultiIndex.from_arrays([[s["run_id"]] * len(s["w"]), s["w"]])).to_numpy() if pk is not None else None
        out.append({"run_id": s["run_id"], "kind": s["kind"], "flow": s["flow"], "path": s["path"], "y": s["y"],
                    "steps": s["steps"], "tech": s["tech"], "w": s["w"], "lf": lf.astype(np.float32),
                    "lt": lt.astype(np.float32), "attacker_pkts": ap})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", default="/home/user/tifs/data/cti_windows_flows40.csv")
    ap.add_argument("--out", required=True)
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--variants", default="base,oracle,techonly,real0,real1,real2")
    ap.add_argument("--cal-frac", type=float, default=0.25)
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--model", default="tcn")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "provenance.json").write_text(json.dumps(provenance(args=vars(a)), indent=1))
    log = open(out / "diag_run.log", "a")

    def say(s):
        print(s, flush=True)
        log.write(s + "\n"); log.flush()
    D = load(a.windows)
    S, R, base = D["singles"], D["real"], D["base"]
    A = make_aug(S, 40, seed=0)
    say(f"real runs {R.run_id.nunique()}, aug flows {A.run_id.nunique()} covering {A.flow.nunique()} flows")
    t_all = time.time()
    for f, (itr, ite) in enumerate(GroupKFold(5).split(R, groups=R["run_id"])):
        Rtr, Rte = R.iloc[itr], R.iloc[ite]
        rng = np.random.default_rng(100 + f)
        runs = np.array(sorted(Rtr.run_id.unique()))
        cal_ids = set(rng.permutation(runs)[:max(4, int(a.cal_frac * len(runs)))])
        Rcal, Rfit = Rtr[Rtr.run_id.isin(cal_ids)], Rtr[~Rtr.run_id.isin(cal_ids)]
        for seed in range(a.seeds):
            for var in a.variants.split(","):
                fp = out / f"f{f}_s{seed}_{var}.pkl"
                if fp.exists():
                    continue
                t0 = time.time()
                Rv = Rfit
                if var.startswith("real"):
                    cap = int(var[4:])
                    r2 = np.random.default_rng(1000 * f + seed)
                    keep = []
                    for _, g in Rfit.groupby("flow"):
                        ids = sorted(g.run_id.unique())
                        keep += list(r2.permutation(ids)[:cap])
                    Rv = Rfit[Rfit.run_id.isin(keep)]
                tr = pd.concat([A, Rv], ignore_index=True)
                sc = Scaler().fit(tr[base].to_numpy(float))
                mode = var
                tr_all = with_input(sequences(tr, base, sc), mode)
                te = with_input(sequences(Rte, base, sc), mode)
                cal = with_input(sequences(Rcal, base, sc), mode)
                tr_seq, va_seq = split_val(tr_all, frac=0.15, seed=seed)
                w = [5.0 if s["kind"] == "campaign" else 1.0 for s in tr_seq]
                m = fm.train_seq(a.model, tr_seq, va_seq, NF, NT, seed=seed, weights=w, epochs=a.epochs)
                tr_real = [s for s in tr_seq if s["kind"] == "campaign"]
                res = {"fold": f, "seed": seed, "variant": var, "model": a.model,
                       "n_train_real": len(tr_real), "n_train_aug": sum(s["kind"] != "campaign" for s in tr_seq),
                       "n_val_real": sum(s["kind"] == "campaign" for s in va_seq), "n_val": len(va_seq),
                       "test": pack(te, both_logits(m, te), Rte), "cal": pack(cal, both_logits(m, cal), Rcal),
                       "val": pack(va_seq, both_logits(m, va_seq), None),
                       "train_real": pack(tr_real, both_logits(m, tr_real), None)}
                del m
                torch.cuda.empty_cache()
                fp.write_bytes(pickle.dumps(res))
                say(f"fold {f} seed {seed} {var:9s} train real {res['n_train_real']:3d} aug {res['n_train_aug']} "
                    f"val {res['n_val']} (real {res['n_val_real']}) cal runs {len(cal)} test runs {len(te)} "
                    f"({time.time() - t0:.0f} s)")
    say(f"done {time.time() - t_all:.0f} s")


if __name__ == "__main__":
    main()
