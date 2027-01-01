#!/usr/bin/env python3
"""
Fair comparison of the CTI classifiers (40 attack flows, one decision per second).  Replaces the RF / XGBoost /
MiniRocket rows of docs/CTI_EVAL_V2.md, where only the neural models had the hierarchical output and gave measured
runs five times the weight of augmented ones.  Here every model has

  the same input        the path-pooled window features of the deployed model (cti/pool_features.py)
  the same runs         fitted on the same training runs, choices made on the same held-out measured runs, calibrated
                        on the same measured runs, tested on runs none of them saw (GroupKFold(5) by run)
  the same weights      measured run 5, augmented run 1
  the same outputs      flat (40 flows) and hier (position in the attack graph x next technique)
  the same tuning       three settings, chosen per fold on seed 0 by the flow NLL of the held-out measured runs

  sequence models   tcn, gru, transformer
  feature models    rf, xgb, lgbm on window features, their running means and out-of-fold technique probabilities
  minirocket        random convolutions over the last L windows
  prefix_<model>    no learning after the technique: uniform over the flows that fit the technique order decoded from
                    that model's own technique probabilities (tcn, rf, xgb, lgbm)

Every window table and split is the same for all models, so the report compares them run by run: difference to
tcn_hier with a bootstrap over the measured runs, Holm over the comparisons.

usage: compare_classifiers.py --windows CSV --out DIR [--models a,b] [--folds 0,1] [--seeds 3]     (train, resumable)
       compare_classifiers.py --out DIR --report
"""
import argparse
import json
import os
import pickle
import sys
import time
from collections import defaultdict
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
from pool_features import pool_df  # noqa: E402
from tifs.provenance import provenance  # noqa: E402
from train_eval_scenario import flow_features, source_groups  # noqa: E402

THREADS = int(os.environ.get("OMP_NUM_THREADS", "8"))
W_REAL = 5.0
SEQ, TREE = ("tcn", "gru", "transformer"), ("rf", "xgb", "lgbm")
MODELS = [f"{m}_{h}" for m in SEQ + TREE + ("minirocket",) for h in ("hier", "flat")]
GRID = {**{m: [{"lr": v} for v in (2e-3, 1e-3, 5e-4)] for m in SEQ},
        "rf": [{"min_samples_leaf": v} for v in (2, 5, 20)],
        "xgb": [{"max_depth": v} for v in (6, 4, 8)],
        "lgbm": [{"num_leaves": v} for v in (31, 15, 63)],
        "minirocket": [{"L": 64, "wd": 1e-3}, {"L": 128, "wd": 1e-3}, {"L": 64, "wd": 1e-1}]}
HEADS = {"hier": (("pos", len(AL.POS)), ("nxt", len(AL.NEXT))), "flat": (("y", AL.NF),)}
ROUNDS, STOP = 400, 20


# ------------------------------------------------------------------------------------------------ data
def split(R, fold, seed):
    """run ids of (train, early stopping, calibration, test); test and calibration do not depend on the seed"""
    itr, ite = list(GroupKFold(5).split(R, groups=R["run_id"]))[fold]
    runs = np.array(sorted(R.iloc[itr].run_id.unique()))
    cal = set(np.random.default_rng(100 + fold).permutation(runs)[:max(4, int(0.25 * len(runs)))])
    fit = np.array([r for r in runs if r not in cal])
    es = set(np.random.default_rng(200 + 10 * fold + seed).permutation(fit)[:max(4, int(0.15 * len(fit)))])
    return set(fit) - es, es, cal, set(R.iloc[ite].run_id)


def tables(R, A, fold, seed):
    tr, es, cal, te = (R[R.run_id.isin(s)] for s in split(R, fold, seed))
    return {k: d.sort_values(["run_id", "w"]).reset_index(drop=True)
            for k, d in (("tr", pd.concat([A, tr], ignore_index=True)), ("es", es), ("cal", cal), ("te", te))}


def make_sequences(frames, base):
    sc = Scaler().fit(frames["tr"][base].to_numpy(float))
    return {k: [AL.labels(s) for s in sequences(d, base, sc)] for k, d in frames.items()}


def targets(seqs):
    """the rows of a table, in its order: labels, weight, attack window?"""
    out = {k: np.concatenate([s[k] for s in seqs]) for k in ("y", "pos", "nxt", "tech")}
    out["w"] = np.concatenate([np.full(len(s["y"]), W_REAL if s["kind"] == "campaign" else 1.0) for s in seqs])
    return out


def log_flow(kind, logits):
    """head logits (or log-probabilities) -> log P(flow)"""
    P = AL.flow_from_hier(logits["pos"], logits["nxt"]) if kind == "hier" else fm.softmax(logits["y"])
    return np.log(np.clip(P, 1e-12, 1))


def nll(lp, y):
    m = y >= 0
    return float(-lp[m, y[m]].mean())


def cut(rows, seqs):
    """a table's rows back to one array per run"""
    return np.split(rows, np.cumsum([len(s["y"]) for s in seqs])[:-1])


# ------------------------------------------------------------------------------------------------ models
def tree(name, cfg, seed, device):
    if name == "rf":
        from sklearn.ensemble import RandomForestClassifier
        return RandomForestClassifier(300, max_samples=0.3, n_jobs=THREADS, random_state=seed, **cfg)
    if name == "xgb":
        import xgboost as xgb
        return xgb.XGBClassifier(n_estimators=ROUNDS, learning_rate=0.1, subsample=0.8, colsample_bytree=0.6,
                                 tree_method="hist", device=device, n_jobs=THREADS, random_state=seed,
                                 early_stopping_rounds=STOP, eval_metric="mlogloss", **cfg)
    import lightgbm as lgb
    return lgb.LGBMClassifier(n_estimators=ROUNDS, learning_rate=0.1, subsample=0.8, subsample_freq=1,
                              colsample_bytree=0.3, max_bin=63,
                              min_child_weight=1.0, reg_lambda=1.0,  # XGBoost's defaults; without them the loss diverges
                              n_jobs=THREADS, random_state=seed, verbose=-1, **cfg)


def fit_tree(name, cfg, seed, X, y, w, Xe, ye, n_cls, device):
    """returns predict(X) -> log-probabilities over all n_cls classes; boosting stops on the held-out runs"""
    cls = np.unique(y)
    m, enc = tree(name, cfg, seed, device), np.searchsorted(cls, y)
    if name == "rf":
        m.fit(X, enc, sample_weight=w)
    else:
        k = np.isin(ye, cls)
        ev = [(Xe[k], np.searchsorted(cls, ye[k]))]
        if name == "xgb":
            m.fit(X, enc, sample_weight=w, eval_set=ev, verbose=False)
        else:
            import lightgbm as lgb
            m.fit(X, enc, sample_weight=w, eval_set=ev, eval_metric="multi_logloss",
                  callbacks=[lgb.early_stopping(STOP, verbose=False)])

    def predict(Z):
        P = np.full((len(Z), n_cls), 1e-6)
        P[:, cls] = np.clip(m.predict_proba(Z), 1e-6, 1)
        return np.log(P / P.sum(1, keepdims=True)).astype(np.float32)
    return predict


def stage1(name, frames, T, base, seed, device):
    """technique probabilities per window; for the training rows out of fold, grouped by the run they were copied from"""
    X = {k: d[base].to_numpy(np.float32) for k, d in frames.items()}
    fit = lambda i: fit_tree(name, GRID[name][0], seed, X["tr"][i], T["tr"]["tech"][i], None, X["es"],  # noqa: E731
                             T["es"]["tech"], AL.NT, device)
    oof, g = np.zeros((len(X["tr"]), AL.NT)), source_groups(frames["tr"])
    for a, b in GroupKFold(5).split(X["tr"], groups=g):
        oof[b] = np.exp(fit(a)(X["tr"][b]))
    p = fit(np.arange(len(X["tr"])))
    return {"tr": oof, **{k: np.exp(p(X[k])) for k in ("es", "cal", "te")}}


def run_tree(name, kind, cfg, seed, F, T, device):
    m, e = T["tr"]["y"] >= 0, T["es"]["y"] >= 0
    logits = {k: {} for k in ("es", "cal", "te")}
    for head, n in HEADS[kind]:
        p = fit_tree(name, cfg, seed, F["tr"][m], T["tr"][head][m], T["tr"]["w"][m], F["es"][e], T["es"][head][e], n, device)
        for k in logits:
            logits[k][head] = p(F[k])
    return {k: log_flow(kind, v) for k, v in logits.items()}, None


def run_seq(name, kind, cfg, seed, S):
    m, _ = AL.train(kind, S["tr"], S["es"], seed, enc=name, lr=cfg["lr"])
    lp, tech = {}, {}
    for k in ("es", "cal", "te"):
        o = AL.outputs(m, S[k])
        lp[k] = np.vstack([log_flow(kind, x if kind == "hier" else {"y": x["flow"]}) for x in o])
        tech[k] = [x["tech"] for x in o]
    return lp, tech


def run_minirocket(kind, cfg, seed, S, per_run=15, n_kernels=4000):
    import torch
    from aeon.transformations.collection.convolution_based import MiniRocket
    rng, L = np.random.default_rng(seed), cfg["L"]

    def windows(seqs, sample):
        X, ref = [], []
        for i, s in enumerate(seqs):
            at = np.flatnonzero(s["y"] >= 0)
            for t in (np.sort(rng.choice(at, min(per_run, len(at)), replace=False)) if sample else at):
                w = s["x"][max(0, t - L + 1):t + 1]
                X.append(np.pad(w, ((L - len(w), 0), (0, 0))).T)
                ref.append((i, t))
        return np.stack(X).astype(np.float32), ref
    lab = lambda seqs, ref, k: torch.as_tensor([seqs[i][k][t] for i, t in ref], device=fm.DEV)  # noqa: E731
    Xt, rt = windows(S["tr"], True)
    tf = MiniRocket(n_kernels=n_kernels, random_state=seed, n_jobs=THREADS).fit(Xt)
    Ft = tf.transform(Xt)
    mu, sd = Ft.mean(0), Ft.std(0) + 1e-6
    prep = lambda X: torch.as_tensor(((tf.transform(X) - mu) / sd).astype(np.float32), device=fm.DEV)  # noqa: E731
    Zt, (Xe, re) = prep(Xt), windows(S["es"], False)
    Ze = prep(Xe)
    w = torch.as_tensor([W_REAL if S["tr"][i]["kind"] == "campaign" else 1.0 for i, _ in rt], device=fm.DEV)
    ce, lin = torch.nn.functional.cross_entropy, {}
    for head, n in HEADS[kind]:
        torch.manual_seed(seed)
        W = torch.nn.Linear(Zt.shape[1], n).to(fm.DEV)
        opt, yt, ye = torch.optim.AdamW(W.parameters(), 1e-3, weight_decay=cfg["wd"]), lab(S["tr"], rt, head), lab(S["es"], re, head)
        best, state, bad = np.inf, None, 0
        for _ in range(1000):
            opt.zero_grad()
            ((ce(W(Zt), yt, reduction="none") * w).sum() / w.sum()).backward()
            opt.step()
            with torch.no_grad():
                v = float(ce(W(Ze), ye))
            if v < best - 1e-4:
                best, state, bad = v, {k: x.clone() for k, x in W.state_dict().items()}, 0
            elif (bad := bad + 1) >= 30:
                break
        W.load_state_dict(state)
        lin[head] = W
    lp = {}
    for k in ("es", "cal", "te"):
        X, ref = windows(S[k], False)
        with torch.no_grad():
            Z = prep(X)
            v = log_flow(kind, {h: W(Z).cpu().numpy() for h, W in lin.items()})
        out = [np.full((len(s["y"]), AL.NF), -np.log(AL.NF), np.float32) for s in S[k]]
        for (i, t), x in zip(ref, v):
            out[i][t] = x
        lp[k] = np.vstack(out)
    return lp, None


def prefix_rule(tech_logits):
    """per run (T, techniques) -> log P(flow), uniform over the flows that fit the decoded technique order"""
    out = []
    for lt in tech_logits:
        C = np.array([AL.COMPAT[p] if p else np.ones(AL.NF, bool) for p in AL.decode_prefix(lt)], float) + 1e-6
        out.append(np.log(C / C.sum(1, keepdims=True)))
    return np.vstack(out).astype(np.float32)


# ------------------------------------------------------------------------------------------------ train
def packed(lp, seqs):
    return [{"run_id": s["run_id"], "y": s["y"][m], "k": s["steps"][m] + 1, "lp": x[m].astype(np.float32)}
            for s, x in zip(seqs, cut(lp, seqs)) if (m := s["y"] >= 0).any()]


def train(a):
    raw = Path(a.out) / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "provenance.json").write_text(json.dumps(provenance(args=vars(a)), indent=1))
    df = pd.read_csv(a.windows)
    if any(c.startswith(("br_", "wifi_")) for c in df.columns):
        df = pool_df(df)
    pooled = Path(a.out) / "windows_pooled.csv"
    tmp = pooled.with_suffix(f".{os.getpid()}")       # several processes may share DIR: never a half-written table
    df.to_csv(tmp, index=False)
    os.replace(tmp, pooled)
    D = load(pooled)
    R, base = D["real"], D["base"]
    augment_flows.MIN_SEG = 1
    A = make_aug(D["singles"], a.aug, seed=0)
    want = a.models.split(",")
    for fold in map(int, a.folds.split(",")):
        chosen = {}
        for seed in range(a.seeds):
            path = lambda n: raw / f"f{fold}_s{seed}_{n}.pkl"  # noqa: E731
            if all(path(n).exists() for n in want):
                continue
            frames = tables(R, A, fold, seed)
            S = make_sequences(frames, base)
            T = {k: targets(v) for k, v in S.items()}
            done = lambda n, lp, **x: path(n).write_bytes(pickle.dumps(  # noqa: E731
                {"model": n, "fold": fold, "seed": seed, "cal": packed(lp["cal"], S["cal"]),
                 "test": packed(lp["te"], S["te"]), **x}))
            for fam in dict.fromkeys(n.rsplit("_", 1)[0] for n in want):
                kinds = [k for k in ("hier", "flat") if f"{fam}_{k}" in want and not path(f"{fam}_{k}").exists()]
                if not kinds:
                    continue
                F = None
                if fam in TREE:
                    t0 = time.time()
                    P = stage1(fam, frames, T, base, seed, a.device)
                    F = {k: flow_features(frames[k], base, P[k], TECHS).to_numpy(np.float32) for k in frames}
                    done(f"prefix_{fam}", {k: prefix_rule(cut(np.log(np.clip(P[k], 1e-6, 1)), S[k])) for k in ("cal", "te")})
                    print(f"fold {fold} seed {seed} {fam} technique stage ({time.time() - t0:.0f} s)", flush=True)
                for kind in kinds:
                    name, t0 = f"{fam}_{kind}", time.time()
                    if name not in chosen and seed and path(name).with_name(f"f{fold}_s0_{name}.pkl").exists():
                        chosen[name] = pickle.loads((raw / f"f{fold}_s0_{name}.pkl").read_bytes())["config"]
                    best = None
                    for cfg in [chosen[name]] if name in chosen else GRID[fam]:
                        lp, tech = (run_seq(fam, kind, cfg, seed, S) if fam in SEQ else
                                    run_tree(fam, kind, cfg, seed, F, T, a.device) if fam in TREE else
                                    run_minirocket(kind, cfg, seed, S))
                        v = nll(lp["es"], T["es"]["y"])
                        if best is None or v < best[0]:
                            best = v, cfg, lp, tech
                    chosen[name] = best[1]
                    done(name, best[2], config=best[1], es_nll=best[0])
                    if name == "tcn_hier":
                        done("prefix_tcn", {k: prefix_rule(best[3][k]) for k in ("cal", "te")})
                    print(f"fold {fold} seed {seed} {name} {best[1]} NLL {best[0]:.3f} ({time.time() - t0:.0f} s)", flush=True)


# ------------------------------------------------------------------------------------------------ report
def calibrated(X):
    """temperature, then top-label isotonic, both fitted on the calibration runs -> per test run (id, P, P before the
    isotonic step, y).  Lowering the top probability can put another flow first, so the accuracy can differ."""
    zc, yc = np.vstack([r["lp"] for r in X["cal"]]), np.concatenate([r["y"] for r in X["cal"]])
    t = DA.fitT(zc, yc)
    Pc = fm.softmax(zc, t)
    raw = [fm.softmax(r["lp"], t) for r in X["test"]]
    return [(r["run_id"], DA.recal_top(Pc, yc, P, "isotonic"), P, r["y"]) for r, P in zip(X["test"], raw)]


def per_run(P, y):
    """accuracy of one run: mean over its attack windows, over the first and the last third, and in the last window"""
    hit, n = (P.argmax(1) == y).astype(float), max(1, len(y) // 3)
    return {"all": hit.mean(), "early": hit[:n].mean(), "late": hit[-n:].mean(), "final": hit[-1]}


def holm(p):
    out, worst = [0.0] * len(p), 0.0
    for i, j in enumerate(np.argsort(p)):
        worst = max(worst, min(1.0, (len(p) - i) * p[j]))
        out[j] = worst
    return out


def paired(a, b, n_boot=10000, seed=2026):
    """a, b: {run: value, mean over the seeds}; difference a - b over the same runs, bootstrap over runs"""
    if set(a) != set(b):
        raise SystemExit("the models were not tested on the same runs")
    d = np.array([a[r] - b[r] for r in sorted(a)])
    m = d[np.random.default_rng(seed).integers(0, len(d), (n_boot, len(d)))].mean(1)
    tail = min((m <= 0).sum(), (m >= 0).sum())
    return {"runs": len(d), "diff": float(d.mean()), "ci": [float(x) for x in np.percentile(m, [2.5, 97.5])],
            "p": float(min(1.0, 2 * (tail + 1) / (n_boot + 1)))}


def report(out, n_cells=15):
    acc, cal = defaultdict(lambda: defaultdict(lambda: defaultdict(list))), defaultdict(lambda: defaultdict(list))
    cells = defaultdict(set)
    for f in sorted((Path(out) / "raw").glob("*.pkl")):
        X = pickle.loads(f.read_bytes())
        cells[X["model"]].add((X["fold"], X["seed"]))
        rows, part = calibrated(X), defaultdict(list)
        for rid, P, P0, y in rows:
            acc[X["model"]]["raw"][rid].append(float((P0.argmax(1) == y).mean()))
            for q, v in per_run(P, y).items():
                acc[X["model"]][q][rid].append(v)
            n = max(1, len(y) // 3)
            for q, sl in (("all", slice(None)), ("early", slice(0, n)), ("late", slice(-n, None))):
                part[q].append((P[sl], y[sl]))
        for q, v in part.items():
            cal[X["model"]][q].append(DA.ece(np.vstack([p for p, _ in v]), np.concatenate([y for _, y in v])))
    if len({frozenset(c) for c in cells.values()}) != 1 or {len(c) for c in cells.values()} != {n_cells}:
        raise SystemExit(f"unfinished: {({m: len(c) for m, c in cells.items()})} of {n_cells} fold x seed cells")
    mean = {m: {q: {r: float(np.mean(v)) for r, v in d.items()} for q, d in qs.items()} for m, qs in acc.items()}
    res = {"cells": len(next(iter(cells.values()))), "models": {
        m: {**{q: float(np.mean(list(d.values()))) for q, d in qs.items()},
            **{f"ece_{q}": float(np.mean(v)) for q, v in cal[m].items()}} for m, qs in mean.items()}}
    # primary: tcn_hier against every other family with the same output; then hier against flat within each family
    fams = [m for m in SEQ + TREE + ("minirocket",) if f"{m}_hier" in mean]
    sets = {"tcn_hier - other (hier)": [("tcn_hier", f"{m}_hier") for m in fams if m != "tcn"],
            "tcn_hier - order rule": [("tcn_hier", m) for m in mean if m.startswith("prefix_")],
            "hier - flat": [(f"{m}_hier", f"{m}_flat") for m in fams if f"{m}_flat" in mean]}
    res["contrasts"] = {}
    for title, pairs in sets.items():
        c = [{"pair": f"{x} - {y}", **paired(mean[x]["all"], mean[y]["all"])} for x, y in pairs if x in mean]
        for r, p in zip(c, holm([r["p"] for r in c])):
            r["p_holm"] = p
        res["contrasts"][title] = c
    (Path(out) / "report.json").write_text(json.dumps(res, indent=1))
    L = ["# CTI classifiers under equal conditions", "", f"{res['cells']} fold x seed cells per model; accuracy = mean over "
         "the measured runs, each run counted once; first / last third = of a run's attack windows.", "",
         "| Model | Accuracy | first third | last third | last window | ECE | ECE first third | ECE last third | Accuracy before isotonic |", "|---" * 9 + "|"]
    for m, r in sorted(res["models"].items(), key=lambda x: -x[1]["all"]):
        L.append(f"| {m} | " + " | ".join(f"{r[k]:.3f}" for k in ("all", "early", "late", "final", "ece_all", "ece_early", "ece_late", "raw")) + " |")
    for title, c in res["contrasts"].items():
        L += ["", f"## {title}", "", "| Pair | runs | difference | 95 % interval | p (Holm) |", "|---" * 5 + "|"]
        L += [f"| {r['pair']} | {r['runs']} | {r['diff']:+.3f} | [{r['ci'][0]:+.3f}, {r['ci'][1]:+.3f}] | {r['p_holm']:.4f} |" for r in c]
    (Path(out) / "report.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--windows", default="/home/user/tifs/data/cti_windows_flows40.csv")
    ap.add_argument("--out", required=True)
    ap.add_argument("--models", default=",".join(MODELS))
    ap.add_argument("--folds", default="0,1,2,3,4")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--aug", type=int, default=40, help="augmented runs per flow")
    ap.add_argument("--device", default=fm.DEV, help="for xgboost")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--cells", type=int, default=15, help="fold x seed cells the report needs from every model")
    a = ap.parse_args()
    report(a.out, a.cells) if a.report else train(a)


if __name__ == "__main__":
    main()
