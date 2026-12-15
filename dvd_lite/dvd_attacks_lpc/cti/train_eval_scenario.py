#!/usr/bin/env python3
"""
CTI classifier inference for "which scenario is running and what comes next" - everything is learned from
labelled measurements, nothing is a hand-built probability model.

Two stages (per 1 s window, causal: only the past of the same run is used)
  stage 1  window classifier          x_t -> P(technique_t)                      (RandomForest)
  stage 2  flow classifier            [x_t, EWMA(x)_10/60 s, EWMA(P1)_60 s, running max P1]
                                      -> P(scenario | run so far),  P(next technique | run so far)
           stage-2 training features use OUT-OF-FOLD stage-1 probabilities (grouped by run), so the flow
           classifier learns from the same kind of noisy evidence it will see at test time.
The probabilities that the MTD policy consumes are these classifier outputs (predict_proba).

Protocols (test sets are always real scenario runs)
  P1  train: single-attack runs + scenario flows stitched from them (augmentation)  test: all real runs
  P3  GroupKFold over real runs; train: singles + augmentation + other real runs   test: held-out runs
Reported: technique macro-F1, scenario accuracy by how many steps have been seen (branch resolution),
next-technique top-1/top-2 accuracy (overall and at branch points), time until the scenario is identified.
Per-window probabilities are written for the console / HTML viewers.

usage: train_eval_scenario.py WINDOWS_ALL.csv OUT_DIR [--aug 700]
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import f1_score
from sklearn.model_selection import GroupKFold

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from augment_flows import feature_cols, make_flows  # noqa: E402
from tifs.scenarios import SCENARIOS  # noqa: E402

BRANCH = {("recon_scan",), ("recon_scan", "mavlink_fingerprint"),
          ("recon_scan", "mavlink_fingerprint", "param_extract")}


def rf(seed=0, n=300):
    return RandomForestClassifier(n_estimators=n, min_samples_leaf=2, class_weight="balanced_subsample",
                                  n_jobs=-1, random_state=seed)


def ewm(df, cols, h, prefix):
    g = df.groupby("run_id", sort=False)[cols]
    return g.transform(lambda s: s.ewm(halflife=h, adjust=True).mean()).add_prefix(prefix)


def stage1_oof(train, base, k=5):
    oof = np.zeros((len(train), 0))
    classes = sorted(train["label"].unique())
    oof = np.zeros((len(train), len(classes)))
    for itr, ite in GroupKFold(min(k, train["run_id"].nunique())).split(train, groups=train["run_id"]):
        m = rf(1, 150).fit(train.iloc[itr][base], train.iloc[itr]["label"])
        p = m.predict_proba(train.iloc[ite][base])
        for j, c in enumerate(m.classes_):
            oof[ite, classes.index(c)] = p[:, j]
    return classes, oof


def flow_features(df, base, p1, classes):
    df = df.reset_index(drop=True)
    P = pd.DataFrame(p1, columns=[f"p1_{c}" for c in classes])
    P["run_id"] = df["run_id"].values
    pe = ewm(P, [f"p1_{c}" for c in classes], 60, "e60_")
    pm = P.groupby("run_id", sort=False)[[f"p1_{c}" for c in classes]].cummax().add_prefix("max_")
    x10 = ewm(df, base, 10, "x10_")
    x60 = ewm(df, base, 60, "x60_")
    return pd.concat([df[base], x10, x60, P.drop(columns="run_id"), pe, pm], axis=1)


def fit(train, base):
    train = train.sort_values(["run_id", "w"]).reset_index(drop=True)
    classes, oof = stage1_oof(train, base)
    m1 = rf(0).fit(train[base], train["label"])
    X = flow_features(train, base, oof, classes)
    m_s = rf(2).fit(X, train["scenario"])
    m_n = rf(3).fit(X, train["next_tech"])
    return {"m1": m1, "classes": classes, "m_s": m_s, "m_n": m_n, "cols": list(X.columns)}


def predict(model, test, base):
    test = test.sort_values(["run_id", "w"]).reset_index(drop=True)
    p1 = model["m1"].predict_proba(test[base])
    full = np.zeros((len(test), len(model["classes"])))
    for j, c in enumerate(model["m1"].classes_):
        full[:, model["classes"].index(c)] = p1[:, j]
    X = flow_features(test, base, full, model["classes"])[model["cols"]]
    ps, pn = model["m_s"].predict_proba(X), model["m_n"].predict_proba(X)
    out = test[["run_id", "w", "label", "scenario", "next_tech", "latest_step", "path", "context"]].copy()
    out["pred_tech"] = np.array(model["classes"])[full.argmax(1)]
    out["pred_scenario"] = model["m_s"].classes_[ps.argmax(1)]
    out["p_scenario"] = ps.max(1)
    out["pred_next"] = model["m_n"].classes_[pn.argmax(1)]
    top2 = np.argsort(-pn, 1)[:, :2]
    out["next_top2"] = [",".join(model["m_n"].classes_[i]) for i in top2]
    for j, c in enumerate(model["classes"]):
        out[f"pt_{c}"] = full[:, j].round(4)
    for j, c in enumerate(model["m_s"].classes_):
        out[f"ps_{c}"] = ps[:, j].round(4)
    for j, c in enumerate(model["m_n"].classes_):
        out[f"pn_{c}"] = pn[:, j].round(4)
    return out


def metrics(pr):
    att = pr[pr["latest_step"] >= 0]
    r = {"n_windows": int(len(pr)), "tech_macroF1": float(f1_score(pr["label"], pr["pred_tech"], average="macro")),
         "scenario_acc_after_attack_start": float((att["pred_scenario"] == att["scenario"]).mean()),
         "scenario_acc_by_steps_seen": {int(k): float((g["pred_scenario"] == g["scenario"]).mean())
                                        for k, g in att.groupby("latest_step")},
         "next_top1": float((att["pred_next"] == att["next_tech"]).mean()),
         "next_top2": float(np.mean([t in s.split(",") for t, s in zip(att["next_tech"], att["next_top2"])]))}
    # branch points: the steps seen so far are shared by several scenarios
    seen = att.apply(lambda x: tuple(x["path"].split(">")[:int(x["latest_step"]) + 1]), axis=1)
    bp = att[seen.isin(BRANCH)]
    r["next_top1_at_branch_points"] = float((bp["pred_next"] == bp["next_tech"]).mean()) if len(bp) else None
    # time to identification: first window after which the scenario argmax stays correct
    tti = []
    for rid, g in att.groupby("run_id"):
        ok = (g["pred_scenario"] == g["scenario"]).values
        idx = next((i for i in range(len(ok)) if ok[i:].all()), None)
        tti.append(np.nan if idx is None else idx)
    r["time_to_identify_s_median"] = float(np.nanmedian(tti)) if tti else None
    r["never_identified_runs"] = int(np.isnan(tti).sum()) if tti else 0
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("windows")
    ap.add_argument("out")
    ap.add_argument("--aug", type=int, default=700)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(a.windows)
    for c, d in (("scenario", "none"), ("next_tech", "none"), ("latest_step", -1)):
        if c not in df:
            df[c] = d
    S = df[df["kind"] == "single"].copy()
    S["scenario"], S["next_tech"] = "none", "none"          # single runs carry no scenario information
    C = df[df["kind"] == "campaign"].copy()
    base = feature_cols(df)
    A = make_flows(S, a.aug, seed=0)
    rep = {"n_single_runs": int(S["run_id"].nunique()), "n_real_scenario_runs": int(C["run_id"].nunique()),
           "n_aug_flows": int(A["run_id"].nunique()),
           "real_runs_per_scenario": C.groupby("run_id")["scenario"].first().value_counts().to_dict(),
           "scenarios": {k: v["steps"] for k, v in SCENARIOS.items()}}
    m = fit(pd.concat([S, A]), base)
    p1 = predict(m, C, base)
    rep["P1_aug_to_real"] = metrics(p1)
    p1.to_csv(out / "P1_predictions.csv", index=False)
    preds = []
    for f, (itr, ite) in enumerate(GroupKFold(min(5, C["run_id"].nunique())).split(C, groups=C["run_id"])):
        m = fit(pd.concat([S, A, C.iloc[itr]]), base)
        preds.append(predict(m, C.iloc[ite], base))
    p3 = pd.concat(preds)
    rep["P3_aug_plus_real_cv"] = metrics(p3)
    p3.to_csv(out / "P3_predictions.csv", index=False)
    # deployable model for the closed loop: trained on everything measured
    import pickle
    final = fit(pd.concat([S, A, C]), base)
    final["base"] = base
    with open(out / "cti_model.pkl", "wb") as f:
        pickle.dump(final, f)
    (out / "scenario_eval_report.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    print(json.dumps(rep, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
