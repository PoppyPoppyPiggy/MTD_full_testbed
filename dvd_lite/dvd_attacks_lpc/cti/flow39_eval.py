#!/usr/bin/env python3
"""
40-flow scenario identification: model comparison (GPU sequence models vs the current RF and other baselines).

Protocols
  real  test = measured scenario runs, GroupKFold(5) by run (the same folds as cti/train_eval_scenario.py P3);
        train = augmented flows of all 40 flows (from the single-attack runs) + the measured runs of the other folds
  aug   test = augmented flows built from held-out single runs (source-disjoint, 3 folds, every technique in every
        fold), so all 40 flows are tested; train = augmented flows from the other single runs + all measured runs
Augmentation is built for training folds only.  Seeds: --seeds per model (RF: min(2, seeds), CPU bound).

Metrics per model (attack windows only), by steps seen k: accuracy, macro-F1, top-3, NLL, ECE before / after
temperature scaling (temperature fit on validation runs drawn from the training runs), and the prefix bound
(best accuracy from the technique prefix alone).  Final-step confusion matrix and reliability bins.

usage: flow39_eval.py --windows CSV --out DIR [--protocols real,aug] [--models gru,tcn,transformer,xgb,rf,minirocket]
                      [--seeds 5] [--aug-per-flow 40]
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from sklearn.metrics import f1_score
from sklearn.model_selection import GroupKFold

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import flow39_models as fm  # noqa: E402
from flow39_data import TECHS, Scaler, load, make_aug, sequences, source_folds  # noqa: E402
from tifs.flow_graph import FLOW_IDS, FLOWS, prefix_bound  # noqa: E402
from tifs.provenance import provenance  # noqa: E402

NF, NT = len(FLOW_IDS), len(TECHS)
THREADS = int(os.environ.get("OMP_NUM_THREADS", "4"))
EPOCHS = 40
MAX_FOLDS = 99
VAL_FRAC = 0.15
torch.set_num_threads(THREADS)


# ------------------------------------------------------------------------------------------------ metrics
def ece(P, y, bins=15):
    conf, pred = P.max(1), P.argmax(1)
    hit = (pred == y).astype(float)
    e, rel = 0.0, []
    for lo, hi in zip(np.linspace(0, 1, bins + 1)[:-1], np.linspace(0, 1, bins + 1)[1:]):
        b = (conf > lo) & (conf <= hi)
        if b.any():
            e += b.mean() * abs(hit[b].mean() - conf[b].mean())
            rel.append([float(conf[b].mean()), float(hit[b].mean()), int(b.sum())])
    return float(e), rel


def summarise(P_raw, P_cal, y, steps, prefix_b, run_ids):
    """P_* (n, NF) over attack windows; steps = steps seen (1-based)"""
    out = {"by_step": {}}
    top3 = np.argsort(-P_cal, 1)[:, :3]

    def block(m):
        yy = y[m]
        r = {"n": int(m.sum()),
             "acc": float((P_cal[m].argmax(1) == yy).mean()),
             "macro_f1": float(f1_score(yy, P_cal[m].argmax(1), average="macro", labels=np.unique(yy))),
             "top3": float(np.mean([yy[i] in top3[m][i] for i in range(len(yy))])),
             "nll": float(-np.log(np.clip(P_cal[m][np.arange(len(yy)), yy], 1e-9, 1)).mean()),
             "ece_raw": ece(P_raw[m], yy)[0], "ece_cal": ece(P_cal[m], yy)[0],
             "prefix_bound": float(prefix_b[m].mean())}
        return r
    out["all"] = block(np.ones(len(y), bool))
    for k in sorted(np.unique(steps)):
        out["by_step"][int(k)] = block(steps == k)
    out["reliability_cal"] = ece(P_cal, y)[1]
    out["reliability_raw"] = ece(P_raw, y)[1]
    # final decision of every run: last attack window
    last = pd.DataFrame({"r": run_ids, "i": np.arange(len(y))}).groupby("r")["i"].max().to_numpy()
    cm = np.zeros((NF, NF), int)
    for i in last:
        cm[y[i], P_cal[i].argmax()] += 1
    out["final_acc"] = float(np.trace(cm) / max(1, cm.sum()))
    out["confusion_final"] = cm.tolist()
    return out


def _top_label(P, iso):
    """top-label isotonic recalibration: the predicted class gets iso(confidence), the others share the rest in
    their original proportions (argmax unchanged)"""
    P = P.copy()
    i = P.argmax(1)
    c = P[np.arange(len(P)), i]
    c2 = np.clip(iso.predict(c), 1e-6, 1 - 1e-6)
    rest = np.clip(1 - c, 1e-12, None)
    P *= ((1 - c2) / rest)[:, None]
    P[np.arange(len(P)), i] = c2
    return P


def calibrators(zv, yv, rv):
    """fit on validation logits (runs of the training folds, never test runs): ts = temperature, iso = top-label
    isotonic on the raw softmax, ts_iso = isotonic after temperature.  The one applied as 'sel' is chosen BEFORE
    looking at the test fold: lowest ECE in a 2-fold cross-fit over the validation RUNS."""
    from sklearn.isotonic import IsotonicRegression

    def fit(z, y):
        T = fm.fit_temperature(z, y)
        P0, P1 = fm.softmax(z), fm.softmax(z, T)
        i0 = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(P0.max(1), (P0.argmax(1) == y).astype(float))
        i1 = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(P1.max(1), (P1.argmax(1) == y).astype(float))
        return {"raw": lambda zz: fm.softmax(zz), "ts": lambda zz: fm.softmax(zz, T),
                "iso": lambda zz: _top_label(fm.softmax(zz), i0), "ts_iso": lambda zz: _top_label(fm.softmax(zz, T), i1)}, T

    runs = np.unique(rv)
    score = {k: [] for k in ("raw", "ts", "iso", "ts_iso")}
    if len(runs) >= 4:
        rng = np.random.default_rng(0)
        half = set(rng.permutation(runs)[:len(runs) // 2])
        a = np.array([r in half for r in rv])
        for fit_m, ev_m in ((a, ~a), (~a, a)):
            if fit_m.sum() < 10 or ev_m.sum() < 10 or len(np.unique(yv[fit_m])) < 2:
                continue
            f, _ = fit(zv[fit_m], yv[fit_m])
            for k, g in f.items():
                score[k].append(ece(g(zv[ev_m]), yv[ev_m])[0])
    cv = {k: float(np.mean(v)) for k, v in score.items() if v}
    sel = min(cv, key=cv.get) if cv else "ts"
    f, T = fit(zv, yv)
    return f, T, sel, cv


def attack_rows(seqs, logits_list):
    """stack attack windows of all runs -> logits, y, steps seen, prefix bound, run id"""
    L, Y, S, B, R = [], [], [], [], []
    for s, lg in zip(seqs, logits_list):
        m = s["y"] >= 0
        if not m.any():
            continue
        L.append(lg[m]); Y.append(s["y"][m]); S.append(s["steps"][m] + 1)
        B.append([prefix_bound(s["path"][:k + 1]) for k in s["steps"][m]]); R += [s["run_id"]] * int(m.sum())
    return np.vstack(L), np.concatenate(Y), np.concatenate(S), np.concatenate(B).astype(float), np.array(R)


# ------------------------------------------------------------------------------------- feature models
def flow_feature_frame(df, base, p1):
    """the current RF's stage-2 features: window counts, EWMA 10 / 60 s, stage-1 P, EWMA 60 s and running max of P"""
    from train_eval_scenario import flow_features
    return flow_features(df, base, p1, TECHS)


def stage1(train, test, base, kind, seed):
    """out-of-fold stage-1 technique probabilities on train (grouped by source run) and fitted ones on test"""
    from train_eval_scenario import source_groups
    def model():
        if kind == "rf":
            from sklearn.ensemble import RandomForestClassifier
            return RandomForestClassifier(150, min_samples_leaf=2, class_weight="balanced_subsample",
                                          max_samples=0.3, n_jobs=THREADS, random_state=seed)
        import xgboost as xgb
        return xgb.XGBClassifier(n_estimators=300, max_depth=6, learning_rate=0.1, subsample=0.8,
                                 tree_method="hist", device="cuda", random_state=seed)
    tid = {t: i for i, t in enumerate(TECHS)}
    ytr = train["label"].map(tid).to_numpy()

    def fit_proba(Xa, ya, Xb):
        cls = np.unique(ya)                        # xgboost needs labels 0..K-1: encode the classes present
        m = model().fit(Xa, np.searchsorted(cls, ya))
        P = np.zeros((len(Xb), NT))
        P[:, cls] = m.predict_proba(Xb)
        return P
    oof = np.zeros((len(train), NT))
    g = source_groups(train)
    for itr, ite in GroupKFold(min(5, g.nunique())).split(train, groups=g):
        oof[ite] = fit_proba(train.iloc[itr][base], ytr[itr], train.iloc[ite][base])
    return oof, fit_proba(train[base], ytr, test[base])


def run_feature_model(kind, tr_df, va_df, te_df, base, seed):
    fid = {f: i for i, f in enumerate(FLOW_IDS)}
    frames = {}
    for name, d in (("tr", tr_df), ("va", va_df), ("te", te_df)):
        frames[name] = d.sort_values(["run_id", "w"]).reset_index(drop=True)
    oof, pv = stage1(frames["tr"], frames["va"], base, kind, seed)
    _, pt = stage1(frames["tr"], frames["te"], base, kind, seed)
    Xtr = flow_feature_frame(frames["tr"], base, oof)
    Xva = flow_feature_frame(frames["va"], base, pv)
    Xte = flow_feature_frame(frames["te"], base, pt)
    mtr = (frames["tr"]["latest_step"] >= 0).to_numpy()
    ytr = frames["tr"]["flow"].map(fid).to_numpy()
    cls = np.unique(ytr[mtr])
    yenc = np.searchsorted(cls, ytr[mtr])
    if kind == "rf":
        from sklearn.ensemble import RandomForestClassifier
        m = RandomForestClassifier(300, min_samples_leaf=2, class_weight="balanced_subsample", max_samples=0.3,
                                   n_jobs=THREADS, random_state=seed).fit(Xtr[mtr], yenc)
    else:
        import xgboost as xgb
        m = xgb.XGBClassifier(n_estimators=600, max_depth=6, learning_rate=0.08, subsample=0.8, colsample_bytree=0.6,
                              tree_method="hist", device="cuda", random_state=seed).fit(Xtr[mtr], yenc)

    def logits(X):
        P = np.full((len(X), NF), 1e-6)
        P[:, cls] = np.clip(m.predict_proba(X), 1e-6, 1)
        return np.log(P / P.sum(1, keepdims=True))
    return logits(Xva), frames["va"], logits(Xte), frames["te"]


def per_run(frame, lg):
    """split a window-row frame + logits back into per-run arrays aligned with sequences()"""
    out = {}
    for rid, idx in frame.groupby("run_id", sort=False).indices.items():
        out[rid] = lg[idx]
    return out


# -------------------------------------------------------------------------------------------- minirocket
def run_minirocket(train, val, test, seed, L=64, per_run=15, n_kernels=4000):
    from aeon.transformations.collection.convolution_based import MiniRocket
    rng = np.random.default_rng(seed)

    def windows(seqs, sample):
        X, Y, where = [], [], []
        for si, s in enumerate(seqs):
            att = np.flatnonzero(s["y"] >= 0)
            ts = att if not sample else rng.choice(att, min(per_run, len(att)), replace=False) if len(att) else att
            for t in ts:
                w = s["x"][max(0, t - L + 1):t + 1]
                pad = np.zeros((L, w.shape[1]), np.float32)
                pad[L - len(w):] = w
                X.append(pad.T); Y.append(s["y"][t]); where.append((si, t))
        return np.stack(X), np.array(Y), where
    Xtr, ytr, _ = windows(train, True)
    tr = MiniRocket(n_kernels=n_kernels, random_state=seed, n_jobs=THREADS).fit(Xtr)
    Ftr = tr.transform(Xtr)
    mu, sd = Ftr.mean(0), Ftr.std(0) + 1e-6
    W = torch.nn.Linear(Ftr.shape[1], NF).to(fm.DEV)
    opt = torch.optim.AdamW(W.parameters(), 1e-3, weight_decay=1e-3)
    Xt = torch.as_tensor((Ftr - mu) / sd, dtype=torch.float32, device=fm.DEV)
    yt = torch.as_tensor(ytr, device=fm.DEV)
    for _ in range(400):
        opt.zero_grad()
        loss = torch.nn.functional.cross_entropy(W(Xt), yt)
        loss.backward()
        opt.step()

    def logits(seqs):
        X, _, where = windows(seqs, False)
        with torch.no_grad():
            z = W(torch.as_tensor((tr.transform(X) - mu) / sd, dtype=torch.float32, device=fm.DEV)).cpu().numpy()
        out = [np.zeros((len(s["y"]), NF), np.float32) for s in seqs]
        for (si, t), zz in zip(where, z):
            out[si][t] = zz
        return out
    return logits(val), logits(test)


# ------------------------------------------------------------------------------------------------ driver
def split_val(train_seqs, frac=0.15, seed=0):
    rng = np.random.default_rng(seed)
    idx = rng.permutation(len(train_seqs))
    n = max(4, int(frac * len(train_seqs)))
    return [train_seqs[i] for i in idx[n:]], [train_seqs[i] for i in idx[:n]]


def evaluate_fold(models, tr_df, te_df, base, seeds, log):
    """one fold: returns {model: [summary per seed]} and per-run test probabilities of seed 0"""
    sc = Scaler().fit(tr_df[base].to_numpy(float))
    tr_seq_all, te_seq = sequences(tr_df, base, sc), sequences(te_df, base, sc)
    res, preds = {}, {}
    for model in models:
        res[model] = []
        n_seeds = min(2, seeds) if model == "rf" else seeds
        for seed in range(n_seeds):
            t0 = time.time()
            tr_seq, va_seq = split_val(tr_seq_all, frac=VAL_FRAC, seed=seed)
            if model in fm.ENCODERS:
                w = [5.0 if s["kind"] == "campaign" else 1.0 for s in tr_seq]
                m = fm.train_seq(model, tr_seq, va_seq, NF, NT, seed=seed, weights=w, epochs=EPOCHS)
                lv, lt = fm.seq_logits(m, va_seq), fm.seq_logits(m, te_seq)
                del m
                torch.cuda.empty_cache()
            elif model == "minirocket":
                lv, lt = run_minirocket(tr_seq, va_seq, te_seq, seed)
            else:
                va_ids = {s["run_id"] for s in va_seq}
                tr_rows = tr_df[~tr_df.run_id.isin(va_ids)]
                va_rows = tr_df[tr_df.run_id.isin(va_ids)]
                zv, fv, zt, ft = run_feature_model(model, tr_rows, va_rows, te_df, base, seed)
                dv, dt = per_run(fv, zv), per_run(ft, zt)
                lv, lt = [dv[s["run_id"]] for s in va_seq], [dt[s["run_id"]] for s in te_seq]
            zv, yv, _, _, rv = attack_rows(va_seq, lv)
            cal, T, sel, cv = calibrators(zv, yv, rv)
            zt, yt, st, bt, rt = attack_rows(te_seq, lt)
            summ = summarise(fm.softmax(zt), fm.softmax(zt, T), yt, st, bt, rt)
            for k, g in cal.items():
                if k != "raw":
                    summ["all"][f"ece_{k}"] = ece(g(zt), yt)[0]
            summ["all"]["ece_sel"] = ece(cal[sel](zt), yt)[0]
            summ.update(temperature=T, calibrator_sel=sel, calibrator_cv_ece=cv, seed=seed,
                        train_s=round(time.time() - t0, 1))
            res[model].append(summ)
            if seed == 0:
                preds[model] = (rt, st, yt, fm.softmax(zt, T))
            log(f"   {model:12s} seed {seed}: acc {summ['all']['acc']:.3f} final {summ['final_acc']:.3f} "
                f"ece {summ['all']['ece_raw']:.3f}->ts {summ['all']['ece_cal']:.3f} iso {summ['all']['ece_iso']:.3f} "
                f"ts+iso {summ['all']['ece_ts_iso']:.3f} sel[{sel}] {summ['all']['ece_sel']:.3f} T={T:.2f} "
                f"({summ['train_s']} s)")
    return res, preds


def aggregate(per_fold):
    """mean +- sd over folds x seeds of the headline numbers, and by step"""
    out = {}
    for model in per_fold[0]:
        runs = [s for f in per_fold for s in f[model]]
        agg = {k: [r["all"][k] for r in runs] for k in ("acc", "macro_f1", "top3", "nll", "ece_raw", "ece_cal",
                                                        "prefix_bound")}
        for k in ("ece_ts", "ece_iso", "ece_ts_iso", "ece_sel"):
            if all(k in r["all"] for r in runs):
                agg[k] = [r["all"][k] for r in runs]
        agg["final_acc"] = [r["final_acc"] for r in runs]
        o = {k: {"mean": float(np.mean(v)), "sd": float(np.std(v))} for k, v in agg.items()}
        steps = sorted({k for r in runs for k in r["by_step"]})
        o["by_step"] = {int(k): {m: {"mean": float(np.mean([r["by_step"][k][m] for r in runs if k in r["by_step"]])),
                                     "sd": float(np.std([r["by_step"][k][m] for r in runs if k in r["by_step"]]))}
                                 for m in ("acc", "macro_f1", "top3", "ece_cal", "prefix_bound")} for k in steps}
        cm = np.sum([np.array(r["confusion_final"]) for r in runs if r["seed"] == 0], 0)
        o["confusion_final_seed0"] = cm.tolist()
        o["reliability_cal_seed0"] = [x for r in runs if r["seed"] == 0 for x in r["reliability_cal"]]
        o["reliability_raw_seed0"] = [x for r in runs if r["seed"] == 0 for x in r["reliability_raw"]]
        o["calibrator_selected"] = dict(pd.Series([r.get("calibrator_sel", "ts") for r in runs]).value_counts())
        o["calibrator_selected"] = {k: int(v) for k, v in o["calibrator_selected"].items()}
        o["train_s_mean"] = float(np.mean([r["train_s"] for r in runs]))
        o["n_evals"] = len(runs)
        out[model] = o
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", default="/home/user/tifs/data/cti_windows_all.csv")
    ap.add_argument("--out", required=True)
    ap.add_argument("--protocols", default="real,aug")
    ap.add_argument("--models", default="gru,tcn,transformer,xgb,rf,minirocket")
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--aug-per-flow", type=int, default=40)
    ap.add_argument("--aug-test-per-flow", type=int, default=8)
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--max-folds", type=int, default=99, help="smoke tests only")
    ap.add_argument("--val-frac", type=float, default=0.15,
                    help="share of the training RUNS held out for early stopping and calibration")
    a = ap.parse_args()
    global EPOCHS, MAX_FOLDS, VAL_FRAC
    EPOCHS, MAX_FOLDS, VAL_FRAC = a.epochs, a.max_folds, a.val_frac
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    logf = open(out / "flow40_eval.log", "a")
    fm.HISTORY = out / "train_history.jsonl"

    def log(s):
        print(s, flush=True)
        logf.write(s + "\n"); logf.flush()
    D = load(a.windows)
    S, R, base = D["singles"], D["real"], D["base"]
    models = a.models.split(",")
    rep = {"provenance": provenance(args=vars(a)), "flows": {k: list(v) for k, v in FLOWS.items()},
           "data": {"single_runs": int(S.run_id.nunique()), "real_runs": int(R.run_id.nunique()),
                    "real_runs_per_flow": R.groupby("run_id")["flow"].first().value_counts().to_dict(),
                    "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None},
           "protocols": {}}
    t_all = time.time()
    if "real" in a.protocols.split(","):
        log(f"== real: {R.run_id.nunique()} measured runs, GroupKFold(5)")
        A = make_aug(S, a.aug_per_flow, seed=0)
        folds, preds = [], []
        for f, (itr, ite) in enumerate(GroupKFold(min(5, R.run_id.nunique())).split(R, groups=R["run_id"])):
            if f >= MAX_FOLDS:
                break
            log(f" fold {f}")
            fm.FOLD = f"real{f}"
            tr = pd.concat([A, R.iloc[itr]], ignore_index=True)
            res, pr = evaluate_fold(models, tr, R.iloc[ite], base, a.seeds, log)
            folds.append(res); preds.append(pr)
        rep["protocols"]["real"] = {"per_model": aggregate(folds), "folds": len(folds), "aug_flows": int(A.run_id.nunique())}
        save_preds(out / "predictions_real.csv", preds)
    if "aug" in a.protocols.split(","):
        sf = source_folds(S, 3)
        log(f"== aug: source-disjoint, 3 folds of single runs, all {len(FLOW_IDS)} flows")
        folds, preds = [], []
        for f, test_src in enumerate(sf):
            if f >= MAX_FOLDS:
                break
            log(f" fold {f}")
            fm.FOLD = f"aug{f}"
            S_tr, S_te = S[~S.run_id.isin(test_src)], S[S.run_id.isin(test_src)]
            A_tr = make_aug(S_tr, a.aug_per_flow, seed=10 + f, tag="augtr")
            A_te = make_aug(S_te, a.aug_test_per_flow, seed=100 + f, tag="augte")
            tr = pd.concat([A_tr, R], ignore_index=True)
            res, pr = evaluate_fold(models, tr, A_te, base, a.seeds, log)
            folds.append(res); preds.append(pr)
        rep["protocols"]["aug"] = {"per_model": aggregate(folds), "folds": len(folds)}
        save_preds(out / "predictions_aug.csv", preds)
    rep["runtime_s"] = round(time.time() - t_all, 1)
    (out / "flow40_report.json").write_text(json.dumps(rep, indent=1))
    for p, v in rep["protocols"].items():
        log(f"== {p}")
        for m, o in v["per_model"].items():
            log(f"  {m:12s} acc {o['acc']['mean']:.3f}짹{o['acc']['sd']:.3f}  final {o['final_acc']['mean']:.3f}  "
                f"F1 {o['macro_f1']['mean']:.3f}  top3 {o['top3']['mean']:.3f}  ECE {o['ece_raw']['mean']:.3f}->"
                f"{o['ece_cal']['mean']:.3f}  bound {o['prefix_bound']['mean']:.3f}")
    log(f"runtime {rep['runtime_s']} s")


def save_preds(path, preds):
    rows = []
    for fold, pr in enumerate(preds):
        for model, (rt, st, yt, P) in pr.items():
            rows.append(pd.DataFrame({"fold": fold, "model": model, "run_id": rt, "steps_seen": st,
                                      "flow_true": np.array(FLOW_IDS)[yt], "flow_pred": np.array(FLOW_IDS)[P.argmax(1)],
                                      "p_pred": P.max(1).round(4)}))
    pd.concat(rows).to_csv(path, index=False)


if __name__ == "__main__":
    main()
