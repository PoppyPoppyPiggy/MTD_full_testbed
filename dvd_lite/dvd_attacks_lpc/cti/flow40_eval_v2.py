#!/usr/bin/env python3
"""
40-flow identification, revised protocol (docs/CTI_STRUCTURAL_DIAGNOSIS.md §6), all models under one protocol:

  - GroupKFold(5) by measured run; inside every training fold 25 % of the measured runs are held out for calibration
    (rng 100 + fold) and 15 % of the rest for early stopping (NLL; rng 200 + 10 fold + seed); augmented flows
    (all 40 flows, augment_flows.MIN_SEG = 1) are used for training only
  - sequence models TCN / GRU / Transformer with the hierarchical head (position in the attack graph + next technique)
    and, for reference, the flat 40-way head
  - feature baselines RF / XGBoost (two-stage, as in flow39_eval) and MiniRocket, trained on the same rows
  - technique-prefix (n-gram) baseline: uniform over the flows consistent with the prefix decoded from the TCN
    technique head
  - calibration on the held-out measured runs: temperature, then top-label isotonic; the report gives both

Writes results/flow40_eval_v2/raw/f{f}_s{seed}_{model}.pkl and, with --report, report.json + report.md.
usage: flow40_eval_v2.py [--seeds 3] [--models tcn_hier,gru_hier,transformer_hier,tcn_flat,gru_flat,transformer_flat,rf,xgb,minirocket]
       flow40_eval_v2.py --report
"""
import argparse
import hashlib
import inspect
import json
import pickle
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from sklearn.model_selection import GroupKFold

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import augment_flows  # noqa: E402
import flow39_models as fm  # noqa: E402
import flow40_diag_alt as AL  # noqa: E402
from flow39_data import Scaler, load, make_aug, sequences  # noqa: E402
from tifs.provenance import provenance  # noqa: E402

OUT = Path("/home/user/tifs/results/flow40_eval_v2")
SEQ = ("tcn", "gru", "transformer")
ALL_MODELS = [f"{e}_{h}" for h in ("hier", "flat") for e in SEQ] + ["rf", "xgb", "minirocket"]


def pack_seq(seqs, flow_logp, tech_logits=None):
    """per run: attack-window rows only, P(flow) as log-probabilities"""
    rows = []
    for s, lp, lt in zip(seqs, flow_logp, tech_logits or [None] * len(seqs)):
        m = s["y"] >= 0
        if not m.any():
            continue
        r = {"run_id": s["run_id"], "flow": s["flow"], "y": s["y"][m], "k": s["steps"][m] + 1,
             "gap": s["tech"][m] == 0, "lp": lp[m].astype(np.float32)}
        if lt is not None:
            r["dp"] = [p for p, mm in zip(AL.decode_prefix(lt), m) if mm]
        rows.append(r)
    return rows


def logp_of(o, kind):
    if kind == "hier":
        return np.log(np.clip(AL.flow_from_hier(o["pos"], o["nxt"]), 1e-12, 1))
    z = o["flow"] - o["flow"].max(1, keepdims=True)
    return z - np.log(np.exp(z).sum(1, keepdims=True))


def run_feature(kind, tr_df, cal_df, te_df, base, seed, cal_seqs, te_seqs):
    import flow39_eval as FE
    lv, fv, lt, ft = FE.run_feature_model(kind, tr_df, cal_df, te_df, base, seed)
    pv, pt = FE.per_run(fv, lv), FE.per_run(ft, lt)
    return [pv[s["run_id"]] for s in cal_seqs], [pt[s["run_id"]] for s in te_seqs]


def data_key(windows):
    """identifies what a stored result was computed from: the windows file and the code that trains on it"""
    h = hashlib.sha256(Path(windows).read_bytes())
    h.update(inspect.getsource(train_all).encode())
    for f in ("augment_flows.py", "flow39_data.py", "flow39_models.py", "flow40_diag_alt.py"):
        h.update((Path(__file__).parent / f).read_bytes())
    return h.hexdigest()[:16]


def check_key(fp, key):
    if pickle.loads(fp.read_bytes()).get("data_key") != key:
        raise SystemExit(f"{fp} comes from other data or code (or from before results recorded it); use a new --out or "
                         "move the raw folder away: reusing it would mix two experiments")


def train_all(a):
    raw = OUT / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    (OUT / "provenance.json").write_text(json.dumps(provenance(args=vars(a)), indent=1))
    log = open(OUT / "run.log", "a")
    key = data_key(a.windows)
    for fp in sorted(raw.glob("f*_s*_*.pkl")):
        check_key(fp, key)
    D = load(a.windows)
    S, R, base = D["singles"], D["real"], D["base"]
    augment_flows.MIN_SEG = 1
    A = make_aug(S, 40, seed=0)
    models = a.models.split(",")
    for f, (itr, ite) in enumerate(GroupKFold(5).split(R, groups=R["run_id"])):
        Rtr, Rte = R.iloc[itr], R.iloc[ite]
        runs = np.array(sorted(Rtr.run_id.unique()))
        cal_ids = set(np.random.default_rng(100 + f).permutation(runs)[:max(4, int(0.25 * len(runs)))])
        Rcal, Rfit = Rtr[Rtr.run_id.isin(cal_ids)], Rtr[~Rtr.run_id.isin(cal_ids)]
        for seed in range(a.seeds):
            fr = np.array(sorted(Rfit.run_id.unique()))
            es_ids = set(np.random.default_rng(200 + 10 * f + seed).permutation(fr)[:max(4, int(0.15 * len(fr)))])
            Res, Rtrain = Rfit[Rfit.run_id.isin(es_ids)], Rfit[~Rfit.run_id.isin(es_ids)]
            tr_df = pd.concat([A, Rtrain], ignore_index=True)
            sc = Scaler().fit(tr_df[base].to_numpy(float))
            tr, es, cal, te = ([AL.labels(s) for s in sequences(d, base, sc)] for d in (tr_df, Res, Rcal, Rte))
            for name in models:
                fp = raw / f"f{f}_s{seed}_{name}.pkl"
                if fp.exists():
                    continue
                t0 = time.time()
                torch.manual_seed(seed)
                extra = {}
                if name in ("rf", "xgb"):
                    # the feature models have no early stopping: their training rows include the early-stopping runs
                    zc, zt = run_feature(name, pd.concat([A, Rfit], ignore_index=True), Rcal, Rte, base, seed, cal, te)
                    res_c, res_t = pack_seq(cal, zc), pack_seq(te, zt)
                elif name == "minirocket":
                    import flow39_eval as FE
                    zc, zt = FE.run_minirocket(tr + es, cal, te, seed)
                    res_c, res_t = pack_seq(cal, [logp_of({"flow": z}, "flat") for z in zc]), \
                        pack_seq(te, [logp_of({"flow": z}, "flat") for z in zt])
                else:
                    enc, kind = name.split("_")
                    m, ep = AL.train(kind, tr, es, seed, enc=enc)
                    oc, ot = AL.outputs(m, cal), AL.outputs(m, te)
                    res_c = pack_seq(cal, [logp_of(o, kind) for o in oc], [o["tech"] for o in oc])
                    res_t = pack_seq(te, [logp_of(o, kind) for o in ot], [o["tech"] for o in ot])
                    extra = {"epochs": ep}
                    if kind == "hier":
                        extra["pos_acc"] = float(np.mean(np.concatenate(
                            [o["pos"][s["pos"] >= 0].argmax(1) == s["pos"][s["pos"] >= 0] for o, s in zip(ot, te)])))
                    del m
                    torch.cuda.empty_cache()
                fp.write_bytes(pickle.dumps({"data_key": key, "fold": f, "seed": seed, "model": name, "cal": res_c, "test": res_t,
                                             "n_train_measured": Rtrain.run_id.nunique(), "n_es": len(es),
                                             "n_cal": len(cal), **extra}))
                msg = f"fold {f} seed {seed} {name:16s} {extra} ({time.time() - t0:.0f} s)"
                print(msg, flush=True)
                log.write(msg + "\n"); log.flush()
    print("done", flush=True)
    log.write("done\n")


# ------------------------------------------------------------------------------------------------ report
def stackrows(rows, key="lp"):
    return {"z": np.vstack([r[key] for r in rows]), "y": np.concatenate([r["y"] for r in rows]),
            "k": np.concatenate([r["k"] for r in rows]), "gap": np.concatenate([r["gap"] for r in rows]),
            "run": np.concatenate([[r["run_id"]] * len(r["y"]) for r in rows])}


def evaluate(te, ca):
    import flow40_diag_analyze as DA
    T = DA.fitT(ca["z"], ca["y"])
    Pc, P = fm.softmax(ca["z"], T), fm.softmax(te["z"], T)
    Pi = DA.recal_top(Pc, ca["y"], P, "isotonic")
    keys = np.array([f"{r}|{k}" for r, k in zip(te["run"], te["k"])])
    _, inv, cnt = np.unique(keys, return_inverse=True, return_counts=True)
    last = {}
    for i, r in enumerate(te["run"]):
        last[r] = i
    li = np.array(list(last.values()))
    ec = DA.earliness(Pc, ca["y"], ca["run"])
    tau = max((t for t in ec if 0 < float(t) <= 1), key=lambda t: ec[t]["hm"])
    out = {"T": float(T)}
    for name, Q in (("temp", P), ("iso", Pi)):
        out[name] = DA.metrics(Q, te["y"]) | {
            "acc_segment": float(np.average(Q.argmax(1) == te["y"], weights=1.0 / cnt[inv])),
            "ece_segment": DA.ece(Q, te["y"], w=1.0 / cnt[inv]),
            "ece_gap": DA.ece(Q[te["gap"]], te["y"][te["gap"]]),
            "ece_active": DA.ece(Q[~te["gap"]], te["y"][~te["gap"]]),
            "final_acc": float((Q[li].argmax(1) == te["y"][li]).mean()),
            "top3": float(np.mean([y in np.argsort(-q)[:3] for q, y in zip(Q, te["y"])]))}
        out[name]["by_step"] = {int(k): DA.metrics(Q[te["k"] == k], te["y"][te["k"] == k])
                                for k in np.unique(te["k"])}
    e = DA.earliness(P, te["y"], te["run"])
    out["early"] = e[tau] | {"tau": float(tau)}
    return out


def ngram_rows(rows):
    """technique-prefix baseline from the decoded prefix: uniform over consistent flows"""
    for r in rows:
        r["lp_ng"] = np.array([np.where(AL.COMPAT[p] if p else np.ones(AL.NF, bool), 0.0, -1e4) for p in r["dp"]],
                              np.float32)
    return rows


def report(a):
    import flow40_diag_analyze as DA
    per = defaultdict(list)
    for fp in sorted((OUT / "raw").glob("f*_s*_*.pkl")):
        X = pickle.loads(fp.read_bytes())
        name = X["model"]
        per[name].append(evaluate(stackrows(X["test"]), stackrows(X["cal"])) | {
            k: X[k] for k in ("epochs", "pos_acc") if k in X})
        if name == "tcn_hier":
            per["ngram_prefix"].append(evaluate(stackrows(ngram_rows(X["test"]), "lp_ng"),
                                                stackrows(ngram_rows(X["cal"]), "lp_ng")))
    ms = DA.mean_sd
    keys = ("acc", "acc_segment", "top3", "final_acc", "ece", "ece_segment", "ece_adaptive", "l2ce_debiased",
            "classwise_ece", "nll", "brier", "ece_gap", "ece_active")
    rep = {}
    for name, L in per.items():
        rep[name] = {"n": len(L), "T": ms([x["T"] for x in L])}
        for c in ("temp", "iso"):
            rep[name][c] = {k: ms([x[c][k] for x in L]) for k in keys}
            ks = sorted({k for x in L for k in x[c]["by_step"]})
            rep[name][c]["by_step"] = {k: {m: ms([x[c]["by_step"][k][m] for x in L if k in x[c]["by_step"]])
                                           for m in ("n", "acc", "ece")} for k in ks}
        rep[name]["early"] = {k: ms([x["early"][k] for x in L]) for k in ("acc", "earliness", "hm", "tau")}
        for k in ("epochs", "pos_acc"):
            if any(k in x for x in L):
                rep[name][k] = ms([x[k] for x in L if k in x])
    (OUT / "report.json").write_text(json.dumps(rep, indent=1, default=float))
    order = [m for m in ALL_MODELS + ["ngram_prefix"] if m in rep]
    f = lambda d: f"{d['mean']:.3f} ± {d['sd']:.3f}" if d else "–"  # noqa: E731
    lines = ["# 40-flow identification, revised protocol", "",
             "GroupKFold(5) by run × seeds; early stopping and calibration on held-out measured runs; augmentation "
             "for all 40 flows. Attack windows of the test runs. Calibrated = temperature then top-label isotonic "
             "(both fitted on the calibration runs); `temp` = temperature only.", "",
             "| Model | n | Acc (window) | Acc (segment) | Top-3 | Final-window acc | ECE iso | ECE temp | ECE segment (iso) | "
             "Debiased L2 CE (iso) | Classwise ECE | NLL (temp) | Brier (temp) | Early acc | Earliness | HM |",
             "|---" * 16 + "|"]
    for m in order:
        r = rep[m]
        lines.append(f"| {m} | {r['n']} | {f(r['iso']['acc'])} | {f(r['iso']['acc_segment'])} | {f(r['iso']['top3'])} | "
                     f"{f(r['iso']['final_acc'])} | {f(r['iso']['ece'])} | {f(r['temp']['ece'])} | "
                     f"{f(r['iso']['ece_segment'])} | {f(r['iso']['l2ce_debiased'])} | {f(r['iso']['classwise_ece'])} | "
                     f"{f(r['temp']['nll'])} | {f(r['temp']['brier'])} | {f(r['early']['acc'])} | "
                     f"{f(r['early']['earliness'])} | {f(r['early']['hm'])} |")
    lines += ["", "Dwell-gap vs active windows (ECE, isotonic):", ""]
    lines += [f"- {m}: gap {f(rep[m]['iso']['ece_gap'])}, active {f(rep[m]['iso']['ece_active'])}" for m in order]
    (OUT / "report.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", default="/home/user/tifs/data/cti_windows_flows40.csv")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--models", default=",".join(ALL_MODELS))
    ap.add_argument("--out", default="/home/user/tifs/results/flow40_eval_v2")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    globals()["OUT"] = Path(a.out)
    if a.report:
        report(a)
    else:
        train_all(a)


if __name__ == "__main__":
    main()
