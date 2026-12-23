#!/usr/bin/env python3
"""
CTI classifier inference for "which scenario is running and what comes next" - everything is learned from
labelled measurements, nothing is a hand-built probability model.

Two stages (per 1 s window, causal: only the past of the same run is used)
  stage 1  window classifier          x_t -> P(technique_t)                      (RandomForest)
  stage 2  flow classifier            [x_t, EWMA(x)_10/60 s, EWMA(P1)_60 s, running max P1]
                                      -> P(scenario | run so far),  P(next technique | run so far)
           stage-2 training features use OUT-OF-FOLD stage-1 probabilities, grouped by SOURCE run (an augmented
           window is grouped with the single run it was copied from), so the flow classifier learns from the
           same kind of noisy evidence it will see at test time.  Stage 2 is fit on scenario flows only.
           Pre-attack windows have scenario "none" (nothing is identifiable before the first step).
The probabilities that the MTD policy consumes are these classifier outputs (predict_proba).

Protocols (test sets are always real scenario runs)
  P1  train: single-attack runs + scenario flows stitched from them (augmentation)  test: all real runs
  P3  GroupKFold over real runs; train: singles + augmentation + other real runs   test: held-out runs
Reported: technique macro-F1, scenario accuracy by how many steps have been seen (branch resolution),
next-technique top-1/top-2 accuracy (overall and at branch points), the prefix-oracle bound (1 / number of
scenarios consistent with the steps seen) and the probability mass on that consistent set, calibration (Brier,
ECE, NLL, reliability bins) of the technique and scenario probabilities, and time to identify the scenario
counted from when the prefix makes it identifiable (never-identified runs reported as censored).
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
from tifs.scenarios import SCENARIOS, branch_prefixes  # noqa: E402

BRANCH = set(branch_prefixes())


def consistent(prefix):
    """scenarios whose step list starts with the steps seen so far"""
    return [s for s, v in SCENARIOS.items() if tuple(v["steps"][:len(prefix)]) == tuple(prefix)]


def calibration(y_true, P, classes, bins=10):
    """Brier score (multi-class, mean over windows), expected calibration error of the top class, NLL"""
    Y = (np.asarray(y_true)[:, None] == np.asarray(classes)[None, :]).astype(float)
    conf, pred = P.max(1), P.argmax(1)
    hit = (np.asarray(classes)[pred] == np.asarray(y_true)).astype(float)
    edges = np.linspace(0, 1, bins + 1)
    ece, rel = 0.0, []
    for lo, hi in zip(edges[:-1], edges[1:]):
        b = (conf > lo) & (conf <= hi)
        if b.any():
            ece += b.mean() * abs(hit[b].mean() - conf[b].mean())
            rel.append([round(float(conf[b].mean()), 3), round(float(hit[b].mean()), 3), int(b.sum())])
    p_true = (P * Y).sum(1)
    return {"brier": float(((P - Y) ** 2).sum(1).mean()), "ece": float(ece),
            "nll": float(-np.log(np.clip(p_true, 1e-6, 1)).mean()), "reliability": rel}


def rf(seed=0, n=300):
    return RandomForestClassifier(n_estimators=n, min_samples_leaf=2, class_weight="balanced_subsample",
                                  n_jobs=-1, random_state=seed)


def ewm(df, cols, h, prefix):
    g = df.groupby("run_id", sort=False)[cols]
    return g.transform(lambda s: s.ewm(halflife=h, adjust=True).mean()).add_prefix(prefix)


def source_groups(df):
    """Fold groups for out-of-fold stage-1 probabilities: an augmented window belongs to the single run it was
    copied from, so no copy of a test window (or of its source segment) is in the training fold."""
    if "source_run" in df:
        return df["source_run"].where(df["source_run"].notna() & (df["source_run"] != ""), df["run_id"]).astype(str)
    return df["run_id"].astype(str)


def stage1_oof(train, base, k=5):
    classes = sorted(train["label"].unique())
    oof = np.zeros((len(train), len(classes)))
    groups = source_groups(train)
    for itr, ite in GroupKFold(min(k, groups.nunique())).split(train, groups=groups):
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
    # stage 2 learns from scenario flows only: a single-attack run has no scenario, and its windows would carry
    # labels ("none") that contradict near-identical windows of the augmented flows
    flow = (train["kind"] != "single").to_numpy()
    m_s = rf(2).fit(X[flow], train["scenario"][flow])
    m_n = rf(3).fit(X[flow], train["next_tech"][flow])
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
    # what any classifier can achieve from the steps seen: 1 / |scenarios consistent with the prefix|; and how
    # much probability the model puts on the consistent set (set-valued accuracy)
    cons = seen.map(consistent)
    ps_cols = [c for c in att.columns if c.startswith("ps_")]
    mass = [sum(row.get(f"ps_{s}", 0.0) for s in cs) for (_, row), cs in zip(att[ps_cols].iterrows(), cons)]
    att = att.assign(oracle=cons.map(lambda cs: 1.0 / max(1, len(cs))), set_mass=mass)
    r["scenario_prefix_oracle_by_steps_seen"] = {int(k): float(g["oracle"].mean()) for k, g in att.groupby("latest_step")}
    r["scenario_consistent_mass_by_steps_seen"] = {int(k): float(g["set_mass"].mean()) for k, g in att.groupby("latest_step")}
    # calibration of the probabilities that the MTD policy consumes as its state
    pt_cols = [c for c in pr.columns if c.startswith("pt_")]
    r["calibration_technique"] = calibration(pr["label"], pr[pt_cols].to_numpy(), [c[3:] for c in pt_cols])
    r["calibration_scenario"] = calibration(att["scenario"], att[ps_cols].to_numpy(), [c[3:] for c in ps_cols])
    # time to identification, counted from the window at which the scenario BECOMES identifiable from the
    # prefix (only one consistent scenario); runs never identified are censored, not dropped
    tti, censored = [], 0
    for rid, g in att.assign(n_cons=cons.map(len)).groupby("run_id"):
        g = g.sort_values("w")
        ident = np.flatnonzero(g["n_cons"].to_numpy() == 1)
        if not ident.size:
            continue
        ok = (g["pred_scenario"] == g["scenario"]).to_numpy()
        start = ident[0]
        idx = next((i for i in range(start, len(ok)) if ok[i:].all()), None)
        if idx is None:
            censored += 1
        else:
            tti.append(int(idx - start))
    r["time_to_identify_s"] = {"from": "first window at which the prefix is unique", "values": tti,
                               "median": float(np.median(tti)) if tti else None, "censored_runs": censored}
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
    C.loc[C["latest_step"] < 0, "scenario"] = "none"         # pre-attack lead-in: no scenario to identify yet
    base = feature_cols(df)
    A = make_flows(S, a.aug, seed=0)
    rep = {"n_single_runs": int(S["run_id"].nunique()), "n_real_scenario_runs": int(C["run_id"].nunique()),
           "n_aug_flows": int(A["run_id"].nunique()),
           "real_runs_per_scenario": C.groupby("run_id")["scenario"].last().value_counts().to_dict(),
           "scenarios_without_augmented_flow": sorted(set(SCENARIOS) - set(A["scenario"])),    # augment_flows.MIN_SEG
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
    prob = [c for c in p3 if c.startswith(("pt_", "ps_", "pn_"))]
    p3[prob] = p3[prob].fillna(0.0)                 # class absent from a fold's training data: probability 0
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
