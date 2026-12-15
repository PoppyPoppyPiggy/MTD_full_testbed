#!/usr/bin/env python3
"""
CTI classifier training/evaluation on DVD 1-s windows (build_windows.py output).

What it reports, and why (each addresses a weakness of ml/train_classifier.py):
  A. leakage   : random row split (old scheme) vs run-grouped split (GroupKFold by run_id).
                 Adjacent 1-s windows of one run are near-duplicates, so a row split tests on the
                 training runs; the gap between A-row and A-group is the leakage.
  B. labels    : time-window labels (old scheme) vs attacker-attributed labels.
  C. unseen    : leave-one-attack-out (LOAO) binary detection - train without attack k, test whether
                 its windows are still flagged as malicious (generalisation to new attacks).
  D. context   : false-positive rate on benign windows in each operating context (ground / flight),
                 i.e. does legitimate flight activity (arm, mode changes, mission upload) look like attack.
  E. latency   : seconds from attack start to the first window flagged (per run).
Models: RandomForest and XGBoost (class-balanced).  Output: JSON report + confusion matrix CSV.

usage: train_eval_cti.py windows.csv out_dir
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import balanced_accuracy_score, confusion_matrix, f1_score
from sklearn.model_selection import GroupKFold, StratifiedKFold
from sklearn.utils.class_weight import compute_sample_weight

try:
    from xgboost import XGBClassifier
except Exception:  # pragma: no cover
    XGBClassifier = None

META = ["run_id", "attack", "context", "w", "t_rel_attack", "label", "label_time", "attacker_pkts"]


def features(df):
    return df[[c for c in df.columns if c not in META]].astype(float).values


def models():
    m = {"rf": lambda: RandomForestClassifier(n_estimators=300, min_samples_leaf=2, class_weight="balanced",
                                              n_jobs=-1, random_state=0)}
    if XGBClassifier is not None:
        m["xgb"] = lambda: XGBClassifier(n_estimators=300, max_depth=6, learning_rate=0.1, subsample=0.9,
                                         colsample_bytree=0.9, n_jobs=8, random_state=0, tree_method="hist")
    return m


def cv_predict(make, X, y, splits, xgb):
    pred = np.empty_like(y)
    for tr, te in splits:
        clf = make()
        if xgb:
            clf.fit(X[tr], y[tr], sample_weight=compute_sample_weight("balanced", y[tr]))
        else:
            clf.fit(X[tr], y[tr])
        pred[te] = clf.predict(X[te])
    return pred


def scores(y, p):
    return {"macro_f1": round(f1_score(y, p, average="macro"), 4),
            "balanced_acc": round(balanced_accuracy_score(y, p), 4)}


def main():
    df = pd.read_csv(sys.argv[1])
    out = Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
    X = features(df)
    classes = sorted(df["label"].unique())
    enc = {c: i for i, c in enumerate(classes)}
    y = df["label"].map(enc).values
    y_time = df["label_time"].map({c: i for i, c in enumerate(sorted(df["label_time"].unique()))}).values
    groups = df["run_id"].values
    n_runs = df["run_id"].nunique()
    k = min(5, n_runs)
    rep = {"windows": int(len(df)), "runs": int(n_runs), "features": int(X.shape[1]),
           "class_windows": df["label"].value_counts().to_dict(),
           "time_vs_attributed_label_mismatch": int((df["label"] != df["label_time"]).sum())}

    grouped = list(GroupKFold(n_splits=k).split(X, y, groups))
    rowwise = list(StratifiedKFold(n_splits=5, shuffle=True, random_state=0).split(X, y))
    benign = enc["benign"]
    for name, make in models().items():
        xgb = name == "xgb"
        r = {}
        p_row = cv_predict(make, X, y, rowwise, xgb)
        p_grp = cv_predict(make, X, y, grouped, xgb)
        r["A_row_split"] = scores(y, p_row)
        r["A_group_split"] = scores(y, p_grp)
        r["B_time_labels_group_split"] = scores(y_time, cv_predict(make, X, y_time, grouped, xgb))
        # per-class F1 (grouped)
        f1s = f1_score(y, p_grp, average=None, labels=range(len(classes)))
        r["per_class_f1_group"] = {c: round(float(f), 3) for c, f in zip(classes, f1s)}
        # binary detection metrics (grouped)
        yb, pb = (y != benign).astype(int), (p_grp != benign).astype(int)
        tp = int(((yb == 1) & (pb == 1)).sum()); fn = int(((yb == 1) & (pb == 0)).sum())
        fp = int(((yb == 0) & (pb == 1)).sum()); tn = int(((yb == 0) & (pb == 0)).sum())
        r["binary_group"] = {"recall": round(tp / max(1, tp + fn), 4), "fpr": round(fp / max(1, fp + tn), 4),
                             "precision": round(tp / max(1, tp + fp), 4)}
        # D: benign FPR by context
        r["D_benign_fpr_by_context"] = {
            ctx: round(float(pb[(yb == 0) & (df["context"].values == ctx)].mean()), 4)
            for ctx in sorted(df["context"].unique())}
        # E: detection latency per attack run (grouped predictions)
        lat = {}
        for rid, g in df.assign(pb=pb).groupby("run_id"):
            atk = g["attack"].iloc[0]
            if atk == "benign":
                continue
            hit = g[(g["t_rel_attack"] >= -1) & (g["pb"] == 1)]
            lat.setdefault(atk, []).append(float(hit["t_rel_attack"].min()) if len(hit) else np.nan)
        r["E_latency_s_median_by_attack"] = {a: (None if np.all(np.isnan(v)) else round(float(np.nanmedian(v)), 1))
                                             for a, v in lat.items()}
        r["E_runs_never_detected"] = {a: int(np.isnan(v).sum()) for a, v in lat.items()}
        # C: leave-one-attack-out binary detection
        loao = {}
        for atk in [c for c in classes if c != "benign"]:
            tr = (df["attack"] != atk).values
            te = (df["attack"] == atk).values & (y != benign)
            if te.sum() == 0:
                continue
            clf = make()
            yb_tr = (y[tr] != benign).astype(int)
            if xgb:
                clf.fit(X[tr], yb_tr, sample_weight=compute_sample_weight("balanced", yb_tr))
            else:
                clf.fit(X[tr], yb_tr)
            loao[atk] = round(float(clf.predict(X[te]).mean()), 3)     # recall on the unseen attack
        r["C_loao_recall_unseen_attack"] = loao
        cm = confusion_matrix(y, p_grp, labels=range(len(classes)))
        pd.DataFrame(cm, index=classes, columns=classes).to_csv(out / f"confusion_{name}_group.csv")
        rep[name] = r
    # feature importance (RF, all data)
    rf = models()["rf"](); rf.fit(X, y)
    cols = [c for c in df.columns if c not in META]
    rep["rf_top_features"] = [(cols[i], round(float(rf.feature_importances_[i]), 4))
                              for i in np.argsort(rf.feature_importances_)[::-1][:15]]
    (out / "cti_eval_report.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    print(json.dumps(rep, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
