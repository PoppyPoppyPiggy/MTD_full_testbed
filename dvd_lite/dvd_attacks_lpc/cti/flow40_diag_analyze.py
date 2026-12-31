#!/usr/bin/env python3
"""
Structural diagnosis of the 40-flow identification: why the calibrated ECE stays at ~0.13 (target 0.10).
Reads the outputs of cti/flow40_diag_run.py (no training here except light CPU classifiers for D5) and writes
results/flow40_diag/diagnosis.json + figures (results/flow40_diag/fig_diag_*.png/.pdf).

Calibrators (all temperature scaling, the first is what flow39_eval does)
  T_val   fitted on the early-stopping validation split of the training sequences (mostly augmented flows)
  T_cal   fitted on held-out MEASURED training runs (same distribution as the test runs)
  T_k     one temperature per number of steps seen, on the measured calibration runs (step-conditional)

D1  ECE estimator floor: expected ECE of a perfectly calibrated predictor with the model's own confidences on the same
    test windows - independent outcomes, and outcomes shared within a (run, step) segment (windows of one segment
    are nearly copies); adaptive (equal-mass) ECE, class-wise ECE, Brier, NLL.
D2  Bayes reference: uniform over the flows compatible with the TRUE technique prefix (its accuracy is the prefix
    bound).  Model: probability on incompatible flows, errors inside vs outside the compatible set, confidence inside
    the compatible set against 1/|C|, KL to the reference inside C.
D3  oracle variant (true technique label as an extra input) vs base.
D4  reliability and ECE by steps seen; sign of confidence - accuracy; step-conditional temperature.
D5  distribution shift: (a) window classifier augmented vs measured (AUC) and measured training vs test runs (AUC),
    GroupKFold by run; (b) accuracy / ECE on training measured runs, validation (augmented / measured), calibration
    runs, test runs; (c) technique-only variant.
D6  learning curve: at most 0 / 1 / 2 / all measured training runs per flow.
D7  label definition: attack-labelled windows without attacker packets (dwell gaps), metrics on them vs active
    windows; window-weighted vs (run, step)-segment-weighted averages.
ALT graph-constrained forward filter: hidden state = (flow, step) on the attack graph (plus pre-attack); emissions
    from the TCN's technique head (scaled likelihood, temperature on calibration runs); durations from calibration
    runs; flow posterior = marginal over steps.  Puts probability only on graph-consistent flows and needs no
    flow-level training data.  Also the identifiable target: the technique prefix (position in the graph).

usage: flow40_diag_analyze.py [--dir ~/tifs/results/flow40_diag]
"""
import argparse
import json
import pickle
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import flow39_models as fm  # noqa: E402
from flow39_data import TECHS  # noqa: E402
from tifs.flow_graph import FLOW_IDS, FLOWS  # noqa: E402

NF, NT = len(FLOW_IDS), len(TECHS)
TIDX = {t: i for i, t in enumerate(TECHS)}
FPATH = [tuple(FLOWS[f]) for f in FLOW_IDS]
RNG = np.random.default_rng(0)


# ------------------------------------------------------------------------------------------------ metrics
def ece(P, y, bins=15, adaptive=False, w=None):
    conf, hit = P.max(1), (P.argmax(1) == y).astype(float)
    w = np.ones(len(y)) if w is None else np.asarray(w, float)
    if adaptive:
        q = np.quantile(conf, np.linspace(0, 1, bins + 1))
        q[0], q[-1] = -1, 2
        edges = np.unique(q)
    else:
        edges = np.linspace(0, 1, bins + 1)
        edges[0] = -1
    e = 0.0
    for lo, hi in zip(edges[:-1], edges[1:]):
        b = (conf > lo) & (conf <= hi)
        if b.any():
            wb = w[b]
            e += wb.sum() / w.sum() * abs(np.average(hit[b], weights=wb) - np.average(conf[b], weights=wb))
    return float(e)


def classwise_ece(P, y, bins=15):
    Y = np.eye(P.shape[1])[y]
    tot = 0.0
    for c in np.unique(y):
        p, o = P[:, c], Y[:, c]
        edges = np.linspace(0, 1, bins + 1)
        for lo, hi in zip(edges[:-1], edges[1:]):
            b = (p > lo) & (p <= hi) if lo > 0 else (p <= hi)
            if b.any():
                tot += b.mean() * abs(o[b].mean() - p[b].mean())
    return float(tot / len(np.unique(y)))


def debiased_ce(P, y, bins=15):
    """Kumar, Liang & Ma (NeurIPS 2019): debiased estimator of the squared top-label calibration error with equal-
    mass bins, sum_b p_b [(acc_b - conf_b)^2 - acc_b (1 - acc_b) / (n_b - 1)]; returned as its square root (clipped
    at 0) next to the plug-in L2 error of the same bins"""
    conf, hit = P.max(1), (P.argmax(1) == y).astype(float)
    order = np.argsort(conf)
    plug = deb = 0.0
    for idx in np.array_split(order, bins):
        n = len(idx)
        if n < 2:
            continue
        a, c = hit[idx].mean(), conf[idx].mean()
        plug += n / len(y) * (a - c) ** 2
        deb += n / len(y) * ((a - c) ** 2 - a * (1 - a) / (n - 1))
    return float(np.sqrt(plug)), float(np.sqrt(max(0.0, deb)))


def earliness(P, y, run, taus=(0.0, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.01)):
    """tau 0.0 = decide at the first attack window (ECTS benchmark 'ASAP' baseline), 1.01 = at the last ('ALAP')"""
    """early classification of each run (ETSC protocol): decide at the first attack window whose top probability
    reaches tau (else at the last window); accuracy of the decisions, earliness = share of the run's attack windows
    seen at the decision, harmonic mean HM = 2 acc (1 - earl) / (acc + 1 - earl)"""
    idx = defaultdict(list)
    for i, r in enumerate(run):
        idx[r].append(i)
    out = {}
    for tau in taus:
        acc, earl = [], []
        for r, ii in idx.items():
            ii = np.array(ii)
            hit = np.flatnonzero(P[ii].max(1) >= tau)
            j = hit[0] if len(hit) else len(ii) - 1
            acc.append(P[ii[j]].argmax() == y[ii[j]]); earl.append((j + 1) / len(ii))
        a, e = float(np.mean(acc)), float(np.mean(earl))
        out[str(tau)] = {"acc": a, "earliness": e, "hm": 2 * a * (1 - e) / max(a + 1 - e, 1e-9)}
    return out


def metrics(P, y, w=None):
    Y = np.eye(P.shape[1])[y]
    l2, l2d = debiased_ce(P, y) if w is None else (None, None)
    return {"n": int(len(y)), "acc": float(np.average(P.argmax(1) == y, weights=w)),
            "conf": float(np.average(P.max(1), weights=w)), "ece": ece(P, y, w=w),
            "ece_adaptive": ece(P, y, adaptive=True, w=w), "l2ce": l2, "l2ce_debiased": l2d,
            "classwise_ece": classwise_ece(P, y) if w is None else None,
            "brier": float(np.average(((P - Y) ** 2).sum(1), weights=w)),
            "nll": float(np.average(-np.log(np.clip(P[np.arange(len(y)), y], 1e-9, 1)), weights=w))}


# ------------------------------------------------------------------------------------------------ data
def att(rows, key="lf"):
    """attack windows of a list of packed runs"""
    L, Y, K, TT, AP, R, C, LT = [], [], [], [], [], [], [], []
    for r in rows:
        m = r["y"] >= 0
        if not m.any():
            continue
        L.append(r[key][m]); LT.append(r["lt"][m]); Y.append(r["y"][m]); K.append(r["steps"][m] + 1)
        TT.append(r["tech"][m])
        AP.append(r["attacker_pkts"][m] if r.get("attacker_pkts") is not None else np.full(m.sum(), np.nan))
        R += [r["run_id"]] * int(m.sum())
        C += [compat_mask(r["path"], k) for k in r["steps"][m] + 1]
    return {"z": np.vstack(L), "zt": np.vstack(LT), "y": np.concatenate(Y), "k": np.concatenate(K),
            "tech": np.concatenate(TT), "ap": np.concatenate(AP), "run": np.array(R), "C": np.array(C)}


_CM = {}


def compat_mask(path, k):
    key = (tuple(path[:k]))
    if key not in _CM:
        _CM[key] = np.array([p[:k] == key for p in FPATH])
    return _CM[key]


def seg_weights(d):
    """weight 1 / (windows of the (run, step) segment): every segment counts once"""
    keys = np.array([f"{r}|{k}" for r, k in zip(d["run"], d["k"])])
    _, inv, cnt = np.unique(keys, return_inverse=True, return_counts=True)
    return 1.0 / cnt[inv], keys


def fitT(z, y):
    return fm.fit_temperature(z, y) if len(y) else 1.0


# ------------------------------------------------------------------------------------------------ D1
def floor(P, keys, sims=200):
    conf = P.max(1)
    _, inv = np.unique(keys, return_inverse=True)
    iid, clu = [], []
    Pz = np.stack([conf, 1 - conf], 1)       # ECE of the top label only depends on conf and hit
    for _ in range(sims):
        hit = RNG.random(len(conf)) < conf
        iid.append(ece(Pz, np.where(hit, 0, 1)))
        u = RNG.random(inv.max() + 1)[inv]
        hit = u < conf
        clu.append(ece(Pz, np.where(hit, 0, 1)))
    return {"iid_mean": float(np.mean(iid)), "iid_p95": float(np.percentile(iid, 95)),
            "segment_mean": float(np.mean(clu)), "segment_p95": float(np.percentile(clu, 95))}


# ------------------------------------------------------------------------------------------------ ALT filter
class GraphFilter:
    def __init__(self):
        st = [(fi, j) for fi, p in enumerate(FPATH) for j in range(len(p))]
        self.flow = np.array([fi for fi, _ in st])
        self.tech = np.array([TIDX[FPATH[fi][j]] for fi, j in st])
        self.first = np.array([j == 0 for _, j in st])
        self.nxt = np.array([i + 1 if j + 1 < len(FPATH[fi]) else -1 for i, (fi, j) in enumerate(st)])
        self.prefix = [FPATH[fi][:j + 1] for fi, j in st]

    def fit(self, cal, val):
        """durations, gap share and pre-attack length from the measured calibration runs; technique prior from the
        validation split (the technique head's training distribution); technique temperature on calibration runs"""
        seg, pre, tech_w, gap = defaultdict(list), [], 0, 0
        for r in cal:
            pre.append(int((r["steps"] < 0).sum()))
            for k in np.unique(r["steps"][r["steps"] >= 0]):
                seg[r["path"][k]].append(int((r["steps"] == k).sum()))
            a = r["steps"] >= 0
            tech_w += int((r["tech"][a] > 0).sum()); gap += int((r["tech"][a] == 0).sum())
        dmean = {t: np.mean(v) for t, v in seg.items()}
        dall = np.mean([x for v in seg.values() for x in v])
        self.h = np.array([1.0 / max(2.0, dmean.get(TECHS[t], dall)) for t in self.tech])
        self.h0 = 1.0 / max(2.0, np.mean(pre))
        self.rho = tech_w / max(1, tech_w + gap)
        lab = np.concatenate([r["tech"] for r in val])
        self.pi = np.bincount(lab, minlength=NT) / len(lab) + 1e-4
        zt = np.vstack([r["lt"] for r in cal]); yt = np.concatenate([r["tech"] for r in cal])
        self.Tt = fitT(zt, yt)
        return self

    def run(self, r):
        Q = fm.softmax(r["lt"], self.Tt) / self.pi
        e_att = self.rho * Q[:, self.tech] + (1 - self.rho) * Q[:, [0]]
        e_pre = Q[:, 0]
        prior = np.full(NF, 1.0 / NF)
        a_pre, a = 1.0, np.zeros(len(self.tech))
        out, pref = np.zeros((len(Q), NF)), []
        for t in range(len(Q)):
            n = a * (1 - self.h)
            mv = a * self.h
            last = self.nxt < 0
            n[last] += mv[last]
            np.add.at(n, self.nxt[~last], mv[~last])
            n[self.first] += a_pre * self.h0 * prior[self.flow[self.first]]
            n_pre = a_pre * (1 - self.h0)
            n *= e_att[t]
            n_pre *= e_pre[t]
            s = n.sum() + n_pre
            a, a_pre = n / s, n_pre / s
            pf = np.bincount(self.flow, weights=a, minlength=NF)
            out[t] = pf / max(pf.sum(), 1e-300)
            pref.append(a)
        return out, np.array(pref)


def prefix_eval(states_post, d_rows, gf):
    """identifiable target: technique prefix (position in the graph); probability of a prefix = sum over states"""
    pk = sorted(set(gf.prefix))
    pid = {p: i for i, p in enumerate(pk)}
    M = np.zeros((len(gf.prefix), len(pk)))
    for i, p in enumerate(gf.prefix):
        M[i, pid[p]] = 1
    P, Y = [], []
    for r, A in zip(d_rows, states_post):
        m = r["y"] >= 0
        if not m.any():
            continue
        Pp = A[m] @ M
        Pp /= np.clip(Pp.sum(1, keepdims=True), 1e-300, None)
        P.append(Pp)
        Y += [pid.get(tuple(r["path"][:k + 1]), -1) for k in r["steps"][m]]
    P, Y = np.vstack(P), np.array(Y)
    ok = Y >= 0
    return metrics(P[ok], Y[ok])


# ------------------------------------------------------------------------------------------------ D5a
def domain_auc():
    import pandas as pd
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.metrics import roc_auc_score
    from sklearn.model_selection import GroupKFold
    from flow39_data import load, make_aug
    D = load("/home/user/tifs/data/cti_windows_flows40.csv")
    S, R, base = D["singles"], D["real"], D["base"]
    A = make_aug(S, 10, seed=0)
    out = {}
    X = pd.concat([A[base], R[base]]).to_numpy(float)
    X = np.log1p(np.clip(X, 0, None))
    y = np.r_[np.zeros(len(A)), np.ones(len(R))]
    g = np.r_[A["run_id"].to_numpy(), R["run_id"].to_numpy()]
    att = np.r_[(A["latest_step"] >= 0).to_numpy(), (R["latest_step"] >= 0).to_numpy()]
    p = np.zeros(len(y))
    for tr, te in GroupKFold(5).split(X, y, g):
        p[te] = HistGradientBoostingClassifier(max_iter=200, random_state=0).fit(X[tr], y[tr]).predict_proba(X[te])[:, 1]
    out["aug_vs_measured_auc_all"] = float(roc_auc_score(y, p))
    out["aug_vs_measured_auc_attack_windows"] = float(roc_auc_score(y[att], p[att]))
    # measured runs of the training folds vs the test fold (adversarial validation), per eval fold
    au = []
    XR = np.log1p(np.clip(R[base].to_numpy(float), 0, None))
    # inner folds: runs assigned at random (an inner GroupKFold on the same groups reproduces the outer folds, so the
    # positives would never be in the inner training part)
    rid = R["run_id"].to_numpy()
    runs = np.unique(rid)
    inner = dict(zip(runs, np.random.default_rng(7).permutation(len(runs)) % 5))
    ifold = np.array([inner[r] for r in rid])
    for itr, ite in GroupKFold(5).split(R, groups=R["run_id"]):
        yy = np.zeros(len(R)); yy[ite] = 1
        pp = np.zeros(len(R))
        for k in range(5):
            tr, te = ifold != k, ifold == k
            pp[te] = HistGradientBoostingClassifier(max_iter=100, random_state=0).fit(XR[tr], yy[tr]).predict_proba(XR[te])[:, 1]
        au.append(float(roc_auc_score(yy, pp)))
    out["measured_train_vs_test_auc_per_fold"] = au
    return out


# ------------------------------------------------------------------------------------------------ driver
def mean_sd(v):
    v = [x for x in v if x is not None and np.isfinite(x)]
    return {"mean": float(np.mean(v)), "sd": float(np.std(v)), "n": len(v)} if v else None


def analyze(d, with_domain=True):
    files = sorted(Path(d).glob("f*_s*_*.pkl"))
    runs = defaultdict(dict)
    for fp in files:
        f, s, var = fp.stem.split("_", 2)
        runs[(int(f[1:]), int(s[1:]))][var] = fp
    acc = defaultdict(list)          # name -> list of per-(fold, seed) dicts
    rel = defaultdict(lambda: defaultdict(list))
    bystep = defaultdict(lambda: defaultdict(list))
    for (f, s), V in sorted(runs.items()):
        if "base" not in V:
            continue
        B = pickle.loads(V["base"].read_bytes())
        te, ca, va, trr = att(B["test"]), att(B["cal"]), att(B["val"]), att(B["train_real"])
        Tv, Tc = fitT(va["z"], va["y"]), fitT(ca["z"], ca["y"])
        Pv, Pc, Praw = fm.softmax(te["z"], Tv), fm.softmax(te["z"], Tc), fm.softmax(te["z"])
        w_seg, keys = seg_weights(te)
        # step-conditional temperature (fit on calibration runs, global fallback for small steps)
        Pk = Pc.copy()
        Tk = {}
        for k in np.unique(te["k"]):
            mk = ca["k"] == k
            Tk[int(k)] = fitT(ca["z"][mk], ca["y"][mk]) if mk.sum() >= 50 else Tc
            Pk[te["k"] == k] = fm.softmax(te["z"][te["k"] == k], Tk[int(k)])
        row = {"fold": f, "seed": s, "T_val": Tv, "T_cal": Tc, "T_k": Tk,
               "raw": metrics(Praw, te["y"]), "T_val_m": metrics(Pv, te["y"]), "T_cal_m": metrics(Pc, te["y"]),
               "T_k_m": metrics(Pk, te["y"]), "classwise_ece_Tval": classwise_ece(Pv, te["y"]),
               "seg_weighted_Tval": metrics(Pv, te["y"], w=w_seg),
               "floor_Tval": floor(Pv, keys), "floor_Tcal": floor(Pc, keys),
               "val_share_measured": B["n_val_real"] / max(1, B["n_val"]), "n_train_real": B["n_train_real"]}
        # D2 Bayes reference with the true prefix
        C = te["C"]
        Pb = C / C.sum(1, keepdims=True)
        row["bayes_ref"] = metrics(Pb, te["y"])
        pred = Pc.argmax(1)
        wrong = pred != te["y"]
        row["incompat_mass"] = float((Pc * ~C).sum(1).mean())
        row["err_inside_C"] = float(C[np.arange(len(pred)), pred][wrong].mean()) if wrong.any() else None
        PC = Pc * C
        PC /= np.clip(PC.sum(1, keepdims=True), 1e-12, None)
        row["conf_inside_C"] = float(PC.max(1).mean())
        row["bayes_conf_inside_C"] = float((1 / C.sum(1)).mean())
        row["kl_inside_C"] = float(np.mean(np.sum(np.where(C, PC * (np.log(np.clip(PC, 1e-12, 1)) -
                                                                    np.log(np.clip(Pb, 1e-12, 1))), 0), 1)))
        # D4 by step
        for k in np.unique(te["k"]):
            mk = te["k"] == k
            for name, P in (("T_val", Pv), ("T_cal", Pc), ("T_k", Pk), ("bayes", Pb)):
                bystep[name][int(k)].append(metrics(P[mk], te["y"][mk]) | {"incompat": float((P[mk] * ~C[mk]).sum(1).mean()),
                                                                          "err_in_C": float(C[mk][np.arange(mk.sum()), P[mk].argmax(1)][P[mk].argmax(1) != te["y"][mk]].mean()) if (P[mk].argmax(1) != te["y"][mk]).any() else None})
        for name, P in (("T_val", Pv), ("T_cal", Pc)):
            conf, hit = P.max(1), (P.argmax(1) == te["y"])
            for lo, hi in zip(np.linspace(0, 1, 11)[:-1], np.linspace(0, 1, 11)[1:]):
                b = (conf > lo) & (conf <= hi)
                rel[name][round(lo, 1)].append((int(b.sum()), float(hit[b].mean()) if b.any() else None,
                                                float(conf[b].mean()) if b.any() else None))
        # D5b sets
        for name, dd, T in (("train_measured", trr, Tv), ("val_all", va, Tv), ("cal_measured", ca, Tv), ("test", te, Tv)):
            row[f"set_{name}"] = metrics(fm.softmax(dd["z"], T), dd["y"]) if len(dd["y"]) else None
        vm = np.array([r["kind"] == "campaign" for r in B["val"] for _ in range(int((r["y"] >= 0).sum()))])
        if vm.any() and (~vm).any():
            row["set_val_aug"] = metrics(fm.softmax(va["z"][~vm], Tv), va["y"][~vm])
            row["set_val_measured"] = metrics(fm.softmax(va["z"][vm], Tv), va["y"][vm])
        # D7 gap windows
        gapw = te["tech"] == 0
        row["gap_share"] = float(gapw.mean())
        row["gap"] = metrics(Pc[gapw], te["y"][gapw]) if gapw.any() else None
        row["active"] = metrics(Pc[~gapw], te["y"][~gapw]) if (~gapw).any() else None
        row["step0_share"] = float((te["k"] == 1).mean())
        # ALT graph filter
        gf = GraphFilter().fit(B["cal"], B["val"])
        post_c = [gf.run(r) for r in B["cal"]]
        zc = np.vstack([np.log(np.clip(p[r["y"] >= 0], 1e-12, 1)) for (p, _), r in zip(post_c, B["cal"]) if (r["y"] >= 0).any()])
        Tf = fitT(zc, ca["y"])
        post_t = [gf.run(r) for r in B["test"]]
        zf = np.vstack([np.log(np.clip(p[r["y"] >= 0], 1e-12, 1)) for (p, _), r in zip(post_t, B["test"]) if (r["y"] >= 0).any()])
        Pf_raw, Pf = fm.softmax(zf), fm.softmax(zf, Tf)
        row["filter_raw"] = metrics(Pf_raw, te["y"])
        row["filter"] = metrics(Pf, te["y"])
        row["filter_T"] = Tf
        row["filter_params"] = {"h0": gf.h0, "rho": gf.rho, "T_tech": gf.Tt}
        row["filter_incompat"] = float((Pf * ~C).sum(1).mean())
        row["filter_prefix"] = prefix_eval([A for _, A in post_t], B["test"], gf)
        row["tech_head_acc"] = float((te["zt"].argmax(1) == te["tech"]).mean())
        for k in np.unique(te["k"]):
            mk = te["k"] == k
            bystep["filter"][int(k)].append(metrics(Pf[mk], te["y"][mk]) | {"incompat": float((Pf[mk] * ~C[mk]).sum(1).mean())})
        conf, hit = Pf.max(1), (Pf.argmax(1) == te["y"])
        for lo, hi in zip(np.linspace(0, 1, 11)[:-1], np.linspace(0, 1, 11)[1:]):
            b = (conf > lo) & (conf <= hi)
            rel["filter"][round(lo, 1)].append((int(b.sum()), float(hit[b].mean()) if b.any() else None,
                                                float(conf[b].mean()) if b.any() else None))
        # final decision per run
        last = {}
        for i, r in enumerate(te["run"]):
            last[r] = i
        li = np.array(list(last.values()))
        row["final_acc_base"] = float((Pc[li].argmax(1) == te["y"][li]).mean())
        row["final_acc_filter"] = float((Pf[li].argmax(1) == te["y"][li]).mean())
        acc["base"].append(row)
        # variants
        for var in ("oracle", "techonly", "real0", "real1", "real2"):
            if var not in V:
                continue
            X = pickle.loads(V[var].read_bytes())
            t2, c2, v2 = att(X["test"]), att(X["cal"]), att(X["val"])
            T2v, T2c = fitT(v2["z"], v2["y"]), fitT(c2["z"], c2["y"])
            acc[var].append({"fold": f, "seed": s, "n_train_real": X["n_train_real"],
                             "T_val_m": metrics(fm.softmax(t2["z"], T2v), t2["y"]),
                             "T_cal_m": metrics(fm.softmax(t2["z"], T2c), t2["y"]),
                             "incompat_mass": float((fm.softmax(t2["z"], T2c) * ~t2["C"]).sum(1).mean())})
        print(f"fold {f} seed {s}: ECE T_val {row['T_val_m']['ece']:.3f} T_cal {row['T_cal_m']['ece']:.3f} "
              f"T_k {row['T_k_m']['ece']:.3f} floor(seg) {row['floor_Tval']['segment_mean']:.3f} "
              f"filter {row['filter']['ece']:.3f} acc base {row['T_cal_m']['acc']:.3f} filter {row['filter']['acc']:.3f}",
              flush=True)
    return summarize(acc, bystep, rel, domain_auc() if with_domain else None)


def summarize(acc, bystep, rel, dom):
    B = acc["base"]
    g = lambda key, sub=None: mean_sd([(r[key][sub] if sub else r[key]) if r.get(key) is not None else None for r in B])  # noqa: E731
    out = {"n_fold_seed": len(B), "domain": dom, "n_train_real_base": g("n_train_real"),
           "base": {k: {m: g(k, m) for m in ("acc", "conf", "ece", "ece_adaptive", "brier", "nll")}
                    for k in ("raw", "T_val_m", "T_cal_m", "T_k_m", "seg_weighted_Tval", "bayes_ref", "filter_raw",
                              "filter", "filter_prefix", "set_train_measured", "set_val_all", "set_val_aug",
                              "set_val_measured", "set_cal_measured", "set_test", "gap", "active")},
           "scalars": {k: g(k) for k in ("T_val", "T_cal", "filter_T", "classwise_ece_Tval", "val_share_measured",
                                         "incompat_mass", "err_inside_C", "conf_inside_C", "bayes_conf_inside_C",
                                         "kl_inside_C", "gap_share", "step0_share", "filter_incompat",
                                         "tech_head_acc", "final_acc_base", "final_acc_filter")},
           "floor": {k: {m: mean_sd([r[k][m] for r in B]) for m in ("iid_mean", "segment_mean", "segment_p95")}
                     for k in ("floor_Tval", "floor_Tcal")},
           "variants": {v: {"T_val": {m: mean_sd([r["T_val_m"][m] for r in R]) for m in ("acc", "ece", "conf")},
                            "T_cal": {m: mean_sd([r["T_cal_m"][m] for r in R]) for m in ("acc", "ece", "conf")},
                            "incompat_mass": mean_sd([r["incompat_mass"] for r in R]),
                            "n_train_real": mean_sd([r["n_train_real"] for r in R])} for v, R in acc.items() if v != "base"},
           "by_step": {n: {k: {m: mean_sd([x.get(m) for x in v]) for m in ("n", "acc", "conf", "ece", "incompat", "err_in_C")}
                           for k, v in sorted(d.items())} for n, d in bystep.items()},
           "reliability": {name: {str(b): {"n": int(sum(x[0] for x in v)),
                                           "acc": float(np.average([x[1] for x in v if x[1] is not None],
                                                                   weights=[x[0] for x in v if x[1] is not None]))
                                           if any(x[1] is not None for x in v) else None,
                                           "conf": float(np.average([x[2] for x in v if x[2] is not None],
                                                                    weights=[x[0] for x in v if x[2] is not None]))
                                           if any(x[2] is not None for x in v) else None}
                                   for b, v in sorted(d.items())} for name, d in rel.items()},
           "per_fold_seed": [{k: r[k] for k in ("fold", "seed", "T_val", "T_cal", "val_share_measured")} |
                             {"ece_T_val": r["T_val_m"]["ece"], "ece_T_cal": r["T_cal_m"]["ece"],
                              "ece_filter": r["filter"]["ece"]} for r in B]}
    return out


# ------------------------------------------------------------------------------------------------ alternatives
def recal_top(Pc, yc, Pt, method):
    """top-label recalibration fitted on calibration runs: isotonic or Platt (sigmoid on logit confidence); the
    predicted class gets g(conf), the other classes share the rest in proportion"""
    from sklearn.isotonic import IsotonicRegression
    from sklearn.linear_model import LogisticRegression
    cc, hc = Pc.max(1), (Pc.argmax(1) == yc).astype(float)
    ct = Pt.max(1)
    if method == "isotonic":
        g = IsotonicRegression(out_of_bounds="clip", y_min=1e-4, y_max=1 - 1e-4).fit(cc, hc).predict(ct)
    else:
        lg = lambda c: np.log(np.clip(c, 1e-6, 1 - 1e-6) / np.clip(1 - c, 1e-6, None)).reshape(-1, 1)  # noqa: E731
        g = LogisticRegression(C=1e4).fit(lg(cc), hc).predict_proba(lg(ct))[:, 1]
    g = np.maximum(g, 1.0 / Pt.shape[1])
    out = Pt * ((1 - g) / np.clip(1 - ct, 1e-9, None))[:, None]
    out[np.arange(len(Pt)), Pt.argmax(1)] = g
    return out


def analyze_alt(d):
    """cti/flow40_diag_alt.py outputs: flat / masked / hierarchical classifiers, measured-run early stopping and
    calibration; window- and segment-weighted metrics, dwell-gap vs active windows, by step"""
    files = sorted(Path(d).glob("f*_s*_*.pkl"))
    if not files:
        return None
    per = defaultdict(list)
    bystep = defaultdict(lambda: defaultdict(list))

    def stack(rows, key):
        m = [r["y"] >= 0 for r in rows]
        g = lambda k: np.concatenate([r[k][mm] for r, mm in zip(rows, m) if mm.any()])  # noqa: E731
        out = {"y": g("y"), "k": g("steps") + 1, "gap": g("attacker_gap"),
               "run": np.concatenate([[r["run_id"]] * int(mm.sum()) for r, mm in zip(rows, m) if mm.any()])}
        out["z"] = np.vstack([r[key][mm] for r, mm in zip(rows, m) if mm.any()])
        return out, m
    for fp in files:
        X = pickle.loads(fp.read_bytes())
        var = X["variant"]
        kind = var.replace("_aug31", "").replace("_bal", "")
        outs = {}
        if kind == "hier":
            for r in X["test"] + X["cal"]:
                r["lpf"] = np.log(np.clip(r["pflow"], 1e-12, 1))
            te, _ = stack(X["test"], "lpf"); ca, _ = stack(X["cal"], "lpf")
            outs[var] = (te, ca)
            # identifiable target: position in the graph
            tp, mt = stack(X["test"], "lpos"); cp, _ = stack(X["cal"], "lpos")
            ypos = np.concatenate([r["pos"][mm] for r, mm in zip(X["test"], mt) if mm.any()])
            ycp = np.concatenate([r["pos"][r["y"] >= 0] for r in X["cal"] if (r["y"] >= 0).any()])
            Tp = fitT(cp["z"], ycp)
            per[var + "_position"].append(metrics(fm.softmax(tp["z"], Tp), ypos))
        elif kind == "masked":
            for key, mk in (("masked_pred", "mask_pred"), ("masked_true", "mask_true")):
                for r in X["test"] + X["cal"]:
                    r["lm_" + key] = np.where(r[mk], r["lf"], -1e4).astype(np.float32)
                te, mt = stack(X["test"], "lm_" + key); ca, _ = stack(X["cal"], "lm_" + key)
                outs[key] = (te, ca)
            # sequence (n-gram / Markov-chain) baseline: the decoded technique prefix alone, P(flow) uniform over the
            # flows consistent with it (no traffic model beyond the technique head)
            for r in X["test"] + X["cal"]:
                r["lm_prefix_only"] = np.where(r["mask_pred"], 0.0, -1e4).astype(np.float32)
            outs["prefix_only"] = (stack(X["test"], "lm_prefix_only")[0], stack(X["cal"], "lm_prefix_only")[0])
            ok = np.concatenate([r["prefix_pred_ok"][r["y"] >= 0] for r in X["test"] if (r["y"] >= 0).any()])
            per["prefix_decode_acc"].append({"acc": float(ok.mean())})
        else:
            te, _ = stack(X["test"], "lf"); ca, _ = stack(X["cal"], "lf")
            outs[var] = (te, ca)
        for name, (te, ca) in outs.items():
            T = fitT(ca["z"], ca["y"])
            P = fm.softmax(te["z"], T)
            # early decision: threshold chosen on the calibration runs (best HM), applied to the test runs
            ec = earliness(fm.softmax(ca["z"], T), ca["y"], ca["run"])
            tau = max((t for t in ec if 0 < float(t) <= 1), key=lambda t: ec[t]["hm"])
            et = earliness(P, te["y"], te["run"])
            keys = np.array([f"{r}|{k}" for r, k in zip(te["run"], te["k"])])
            _, inv, cnt = np.unique(keys, return_inverse=True, return_counts=True)
            res = {"window": metrics(P, te["y"]), "segment": metrics(P, te["y"], w=1.0 / cnt[inv]),
                   "gap": metrics(P[te["gap"]], te["y"][te["gap"]]) if te["gap"].any() else None,
                   "active": metrics(P[~te["gap"]], te["y"][~te["gap"]]) if (~te["gap"]).any() else None,
                   "raw": metrics(fm.softmax(te["z"]), te["y"]), "T": T, "epochs": X["epochs"],
                   "early": et[tau] | {"tau": float(tau)}, "early_curve": et}
            Pc = fm.softmax(ca["z"], T)
            for meth in ("isotonic", "platt"):
                res["cal_" + meth] = metrics(recal_top(Pc, ca["y"], P, meth), te["y"])
            last = {}
            for i, r in enumerate(te["run"]):
                last[r] = i
            li = np.array(list(last.values()))
            res["final_acc"] = float((P[li].argmax(1) == te["y"][li]).mean())
            per[name].append(res)
            for k in np.unique(te["k"]):
                mk = te["k"] == k
                bystep[name][int(k)].append(metrics(P[mk], te["y"][mk]))
    out = {}
    for name, L in per.items():
        if name in ("prefix_decode_acc",):
            out[name] = mean_sd([x["acc"] for x in L])
            continue
        if name.endswith("_position"):
            out[name] = {m: mean_sd([x[m] for x in L]) for m in ("acc", "conf", "ece", "l2ce_debiased", "nll")}
            continue
        out[name] = {w: {m: mean_sd([x[w][m] for x in L if x.get(w)])
                         for m in ("acc", "conf", "ece", "ece_adaptive", "l2ce", "l2ce_debiased", "classwise_ece",
                                   "brier", "nll")}
                     for w in ("window", "segment", "gap", "active", "raw", "cal_isotonic", "cal_platt")}
        out[name]["early"] = {m: mean_sd([x["early"][m] for x in L]) for m in ("acc", "earliness", "hm", "tau")}
        out[name]["early_curve"] = {t: {m: mean_sd([x["early_curve"][t][m] for x in L]) for m in ("acc", "earliness", "hm")}
                                    for t in L[0]["early_curve"]}
        out[name]["final_acc"] = mean_sd([x["final_acc"] for x in L])
        out[name]["T"] = mean_sd([x["T"] for x in L])
        out[name]["n"] = len(L)
    out["by_step"] = {n: {k: {m: mean_sd([x[m] for x in v]) for m in ("n", "acc", "conf", "ece")} for k, v in sorted(dd.items())}
                      for n, dd in bystep.items()}
    return out


def fig_alt(res, S, plt, A):
    al = res.get("alt")
    if not al:
        return None
    g = lambda n, w: (al.get(n) or {}).get(w)  # noqa: E731
    rows = [("Current (T on val. split)", res["base"]["T_val_m"], res["base"].get("seg_weighted_Tval")),
            ("Flat, measured ES + cal.", g("flat_aug31", "window"), g("flat_aug31", "segment")),
            ("  + augmentation fix (40 flows)", g("flat", "window"), g("flat", "segment")),
            ("Masked (decoded prefix)", g("masked_pred", "window"), g("masked_pred", "segment")),
            ("Masked (true prefix, bound)", g("masked_true", "window"), g("masked_true", "segment")),
            ("Hierarchical", g("hier", "window"), g("hier", "segment")),
            ("Hierarchical + isotonic", g("hier", "cal_isotonic"), None)]
    fig, axs = S.figure("double", 0.46, 1, 3)
    for ax, met, xl, L in ((axs[0], "ece", "ECE (15 bins)", "a"), (axs[1], "acc", "Accuracy", "b")):
        ax.set_axisbelow(True)
        y = np.arange(len(rows))[::-1]
        for yi, (lab, w, s) in zip(y, rows):
            for j, (d, off) in enumerate(((w, 0.17), (s, -0.17))):
                if not d or not d.get(met):
                    continue
                m, sd = _ms(d[met])
                ax.barh(yi + off, m, 0.32, xerr=sd, color=S.OKABE_ITO[j], hatch=S.hatch_for(j), edgecolor="black",
                        lw=0.4, error_kw=dict(lw=0.5), label=("Window-weighted", "Step-segment-weighted")[j])
                ax.text(m + sd + 0.004, yi + off, f"{m:.3f}", va="center", fontsize=4.8)
        ax.set_xlim(0, (0.24 if met == "ece" else 0.47))
        if met == "ece":
            ax.axvline(0.10, color="#555555", ls=":", lw=0.7, marker="")
        ax.set_yticks(y, [r[0] for r in rows] if met == "ece" else [""] * len(rows), fontsize=5.5)
        ax.tick_params(right=False)
        S.label(ax, xl, "")
        S.panel(ax, L)
    h, lab = axs[0].get_legend_handles_labels()
    seen = {}
    for hh, ll in zip(h, lab):
        seen.setdefault(ll, hh)
    ax = axs[2]
    ax.set_axisbelow(True)
    for i, (name, lab) in enumerate((("flat", "Flat (fixed protocol)"), ("masked_pred", "Masked (decoded prefix)"),
                                     ("hier", "Hierarchical"))):
        d = al["by_step"].get(name)
        if not d:
            continue
        ks = sorted(d, key=int)
        ax.errorbar([int(k) for k in ks], [d[k]["ece"]["mean"] for k in ks], yerr=[d[k]["ece"]["sd"] for k in ks],
                    **S.series(i + 1), label=lab, capsize=1.5, elinewidth=0.5)
    ax.axhline(0.10, color="#555555", ls=":", lw=0.7, marker="")
    ax.set_xticks(range(1, 6))
    S.label(ax, "Attack steps seen", "ECE (15 bins)")
    S.panel(ax, "c")
    h2, l2 = ax.get_legend_handles_labels()
    fig.legend(list(seen.values()) + h2, list(seen) + l2, loc="outside lower center", ncol=5, fontsize=5.5)
    return fig


# ------------------------------------------------------------------------------------------------ figures
CFG = [("T_val", "TCN, temperature on validation split (current)"), ("T_cal", "TCN, temperature on measured runs"),
       ("T_k", "TCN, temperature per step (measured runs)"), ("filter", "Graph filter (technique head + attack graph)"),
       ("bayes", "Reference: uniform over flows consistent with true prefix")]


def _ms(x):
    return (x["mean"], x["sd"]) if x else (np.nan, 0.0)


def fig_reliability(res, S, plt, A):
    fig, axs = S.figure("double", 0.40, 1, 3)
    for a_ in axs:
        a_.set_axisbelow(True)
    ax = axs[0]
    ax.plot([0, 1], [0, 1], color="black", ls=":", lw=0.6, marker="")
    for name in ("T_val", "T_cal", "filter"):
        r = res["reliability"].get(name, {})
        pts = [(v["conf"], v["acc"], v["n"]) for v in r.values() if v["conf"] is not None and v["n"] >= 30]
        if pts:
            ax.plot([p[0] for p in pts], [p[1] for p in pts], **S.series({"T_val": 0, "T_cal": 1, "filter": 3}[name]))
    ax.set_xlim(0, 1); ax.set_ylim(0, 1)
    S.label(ax, "Confidence (top flow probability)", "Accuracy")
    S.panel(ax, "a")
    for ax, met, yl, L in ((axs[1], "ece", "ECE (15 bins)", "b"), (axs[2], "gap", "Confidence − accuracy", "c")):
        for i, (name, lab) in enumerate(CFG):
            d = res["by_step"].get(name)
            if not d:
                continue
            ks = sorted(d, key=int)
            if met == "gap":
                y = [d[k]["conf"]["mean"] - d[k]["acc"]["mean"] for k in ks]
                e = None
            else:
                y = [d[k]["ece"]["mean"] for k in ks]
                e = [d[k]["ece"]["sd"] for k in ks]
            ax.errorbar([int(k) for k in ks], y, yerr=e, **S.series(i), label=lab, capsize=1.5, elinewidth=0.5)
        if met == "ece":
            ax.axhline(0.10, color="#555555", lw=0.6, ls="--", marker="")
            ax.text(4.9, 0.103, "target 0.10", ha="right", va="bottom", fontsize=5.5, color="#555555")
        else:
            ax.axhline(0, color="black", lw=0.5, marker="")
            ax.text(0.98, 0.97, "over-confident ↑", transform=ax.transAxes, ha="right", va="top", fontsize=5.5)
            ax.text(0.98, 0.03, "under-confident ↓", transform=ax.transAxes, ha="right", va="bottom", fontsize=5.5)
        ax.set_xticks(range(1, 6))
        S.label(ax, "Attack steps seen", yl)
        S.panel(ax, L)
    h, lab = axs[1].get_legend_handles_labels()
    fig.legend(h, lab, loc="outside lower center", ncol=3, fontsize=6)
    return fig


def fig_factors(res, S, plt, A):
    b, v, fl = res["base"], res["variants"], res["floor"]
    rows = [("Current (T on validation split)", b["T_val_m"]), ("T on measured runs", b["T_cal_m"]),
            ("T per step, measured runs", b["T_k_m"]), ("Oracle technique input", v.get("oracle", {}).get("T_cal")),
            ("Technique sequence only (oracle)", v.get("techonly", {}).get("T_cal")),
            ("Graph filter", b["filter"]), ("Uniform over consistent flows (true prefix)", b["bayes_ref"])]
    fig, axs = S.figure("double", 0.36, 1, 2)
    for ax, met, xl, L in ((axs[0], "ece", "ECE (15 bins)", "a"), (axs[1], "acc", "Accuracy (attack windows)", "b")):
        ax.set_axisbelow(True)
        y = np.arange(len(rows))[::-1]
        for yi, (lab, d) in zip(y, rows):
            if not d or not d.get(met):
                continue
            m, s = _ms(d[met])
            ax.barh(yi, m, 0.6, xerr=s, color="#BBBBBB" if "Current" not in lab else S.OKABE_ITO[1],
                    edgecolor="black", lw=0.4, error_kw=dict(lw=0.6))
            ax.text(m + s + 0.005, yi, f"{m:.3f}", va="center", fontsize=5.5)
        if met == "ece":
            seg = fl["floor_Tval"]["segment_mean"]["mean"]
            ax.axvline(seg, color=S.OKABE_ITO[0], ls="--", lw=0.7, marker="")
            ax.text(seg, len(rows) - 0.4, f" estimator floor {seg:.3f}", fontsize=5.5, color=S.OKABE_ITO[0], va="bottom")
            ax.axvline(0.10, color="#555555", ls=":", lw=0.7, marker="")
        ax.set_yticks(y, [r[0] for r in rows] if met == "ece" else [""] * len(rows), fontsize=6)
        ax.tick_params(right=False)
        S.label(ax, xl, "")
        S.panel(ax, L)
    return fig


def fig_shift(res, S, plt, A):
    b, v = res["base"], res["variants"]
    fig, axs = S.figure("double", 0.34, 1, 2)
    for a_ in axs:
        a_.set_axisbelow(True)
    ax = axs[0]
    sets = [("set_train_measured", "Measured runs\n(training)"), ("set_val_aug", "Augmented\n(validation)"),
            ("set_val_measured", "Measured\n(validation)"), ("set_cal_measured", "Measured runs\n(held out)"),
            ("set_test", "Measured runs\n(test)")]
    x = np.arange(len(sets))
    for j, (met, lab, off) in enumerate((("acc", "Accuracy", -0.18), ("conf", "Mean confidence", 0.18))):
        ms = [_ms(b[k][met]) if b.get(k) and b[k].get(met) else (np.nan, 0) for k, _ in sets]
        ax.bar(x + off, [m for m, _ in ms], 0.34, yerr=[s for _, s in ms], color=S.OKABE_ITO[j], hatch=S.hatch_for(j),
               edgecolor="black", lw=0.4, label=lab, error_kw=dict(lw=0.6))
    ax.set_xticks(x, [s[1] for s in sets], fontsize=5.5)
    ax.tick_params(top=False)
    ax.set_ylim(0, 1.05)
    ax.legend(fontsize=6, loc="upper right")
    d = res.get("domain") or {}
    if d:
        ax.text(0.02, 0.97, f"Window classifier AUC\naugmented vs measured: {d['aug_vs_measured_auc_attack_windows']:.2f}\n"
                f"measured train vs test: {np.mean(d['measured_train_vs_test_auc_per_fold']):.2f}",
                transform=ax.transAxes, va="top", ha="left", fontsize=5.5)
    S.label(ax, "Evaluated on (temperature from the validation split)", "Rate")
    S.panel(ax, "a")
    ax = axs[1]
    names = [("real0", 0), ("real1", 1), ("real2", 2)]
    xs, acc_, eT, eC = [], [], [], []
    for n, cap in names:
        if n in v:
            xs.append(v[n]["n_train_real"]["mean"]); acc_.append(_ms(v[n]["T_cal"]["acc"]))
            eT.append(_ms(v[n]["T_val"]["ece"])); eC.append(_ms(v[n]["T_cal"]["ece"]))
    xs.append(_n_all(res))
    acc_.append(_ms(b["T_cal_m"]["acc"])); eT.append(_ms(b["T_val_m"]["ece"])); eC.append(_ms(b["T_cal_m"]["ece"]))
    for i, (ys, lab) in enumerate(((acc_, "Accuracy"), (eT, "ECE, T on validation split"), (eC, "ECE, T on measured runs"))):
        ax.errorbar(xs, [m for m, _ in ys], yerr=[s for _, s in ys], **S.series(i), label=lab, capsize=1.5, elinewidth=0.5)
    ax.axhline(0.10, color="#555555", ls=":", lw=0.6, marker="")
    ax.set_ylim(0, max(0.5, max(m for m, _ in acc_) + 0.1))
    ax.legend(fontsize=5.5, loc="upper left")
    S.label(ax, "Measured training runs (0 / ≤1 / ≤2 per flow / all)", "Value")
    S.panel(ax, "b")
    return fig


def _n_all(res):
    return res.get("n_train_real_base", {}).get("mean", np.nan)


FIGS = (("diag_reliability", fig_reliability), ("diag_factors", fig_factors), ("diag_shift", fig_shift),
        ("diag_alt", fig_alt))


def render(res, out: Path, screen=False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tifs.plotting import annotate as A
    from tifs.plotting import style as S
    S.use(screen=screen)
    import matplotlib.pyplot as plt
    for name, fn in FIGS:
        try:
            fig = fn(res, S, plt, A)
        except Exception as e:  # noqa: BLE001
            print("figure failed", name, repr(e))
            continue
        if fig is None:
            continue
        S.save(fig, out / ("screen/fig_" + name if screen else "fig_" + name),
               formats=("png",) if screen else ("png", "pdf"), dpi=150 if screen else 600)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="/home/user/tifs/results/flow40_diag")
    ap.add_argument("--no-domain", action="store_true")
    ap.add_argument("--figures-only", action="store_true")
    ap.add_argument("--alt-only", action="store_true", help="re-read only the alternatives into diagnosis.json")
    a = ap.parse_args()
    if a.figures_only or a.alt_only:
        res = json.loads(Path(a.dir, "diagnosis.json").read_text())
        if a.alt_only:
            res["alt"] = analyze_alt(Path(a.dir) / "alt")
            Path(a.dir, "diagnosis.json").write_text(json.dumps(res, indent=1, default=float))
        render(res, Path(a.dir)); render(res, Path(a.dir), screen=True)
        return
    res = analyze(a.dir, with_domain=not a.no_domain)
    res["alt"] = analyze_alt(Path(a.dir) / "alt")
    Path(a.dir, "diagnosis.json").write_text(json.dumps(res, indent=1, default=float))
    render(res, Path(a.dir)); render(res, Path(a.dir), screen=True)
    b = res["base"]
    print(json.dumps({k: (v["ece"], v["acc"]) for k, v in b.items() if v.get("ece")}, default=str))


if __name__ == "__main__":
    main()
