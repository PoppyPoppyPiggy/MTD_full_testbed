#!/usr/bin/env python3
"""
Flow-aware CTI: classify each 1 s window (technique + kill-chain stage), recover the campaign's branch,
forecast the next step, and turn the forecast into a pre-emptive MTD decision. Every test set is REAL.

Inputs: windows CSV from build_windows.py over single-attack runs (kind=single) and real campaigns
(kind=campaign).  Augmented flows (augment_flows.py) are built from single runs only.

Model
  x_t      : window features (identity-free)
  c_t      : flow context = causal EWMA of every window feature, half-life 10 s and 60 s
             (remembers that a scan / parameter dump happened earlier in the same flow)
  clf      : RandomForest on [x_t] (window-only) or [x_t, c_t] (flow-aware) -> P(technique | t)
  episodes : causal smoothing (mode of last 3 argmax), a technique is "detected" after 2 consecutive
             windows; consecutive detections of the same technique merge
  forecast : 2nd-order Markov model over technique sequences with back-off, fit on TRAIN paths only
  MTD      : risk_t = P(next in MANIP/IMPACT | detected history); alarm if >= tau; the recommended
             action maximises sum_k P(next=k) * 1[action counters k]  (design doc section 5)

Protocols
  P1 aug->real      train: singles + augmented flows           test: all real campaigns
  P2 real-only CV   GroupKFold over real campaigns              (no singles, no augmentation)
  P3 aug+real CV    train: singles + aug + train-fold campaigns test: held-out campaigns
  P4 unseen branch  P3, but every campaign / augmented flow containing edge a->b is removed from train
  window-only vs flow-aware features are compared in P1 and P3.

usage: train_eval_flow.py WINDOWS.csv OUT_DIR [--aug 600] [--tau 0.5]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import f1_score
from sklearn.model_selection import GroupKFold

sys.path.insert(0, str(Path(__file__).resolve().parent))
from augment_flows import feature_cols, make_flows  # noqa: E402
from campaign_graph import STAGE, TECHNIQUES  # noqa: E402

TERMINAL = {t for t in TECHNIQUES if STAGE[t] in ("MANIP", "IMPACT")}
COUNTER = {   # technique -> MTD actions that disrupt it (docs/MTD_WHAT_WHEN_HOW_DESIGN.md section 5)
    "recon_scan": {"decoy_ip", "port_hop"},
    "mavlink_fingerprint": {"mav_endpoint_rotate"},
    "cc_bruteforce": {"blacklist", "service_swap"},
    "param_extract": {"mav_endpoint_rotate"}, "mission_extract": {"mav_endpoint_rotate"},
    "waypoint_inject": {"mav_endpoint_rotate"}, "mode_inject": {"mav_endpoint_rotate"},
    "battery_spoof": {"mav_endpoint_rotate"}, "flight_termination": {"mav_endpoint_rotate"},
    "link_flood": {"blacklist"},
}
ACTIONS = sorted(set().union(*COUNTER.values()))


# ----------------------------------------------------------------------------- features
def add_context(df: pd.DataFrame, base):
    df = df.sort_values(["run_id", "w"]).reset_index(drop=True)
    g = df.groupby("run_id", sort=False)[base]
    ctx = [g.transform(lambda s, h=h: s.ewm(halflife=h, adjust=True).mean()).add_suffix(f"_ewm{h}")
           for h in (10, 60)]
    return pd.concat([df] + ctx, axis=1)


def rf(seed=0):
    return RandomForestClassifier(n_estimators=300, min_samples_leaf=2, class_weight="balanced_subsample",
                                  n_jobs=-1, random_state=seed)


# ----------------------------------------------------------------------------- flow recovery
def episodes(labels_pred, w):
    """causal smoothing -> list of (technique, first_detect_w)"""
    out, hist, run_lab, run_len = [], [], None, 0
    for lab, ww in zip(labels_pred, w):
        hist.append(lab)
        sm = Counter(hist[-3:]).most_common(1)[0][0]
        if sm == run_lab:
            run_len += 1
        else:
            run_lab, run_len = sm, 1
        if sm != "benign" and run_len == 2 and (not out or out[-1][0] != sm):
            out.append((sm, ww))
    return out


class Forecaster:
    def __init__(self, paths, alpha=0.1):
        self.c2, self.c1, self.c0 = defaultdict(Counter), defaultdict(Counter), Counter()
        for p in paths:
            seq = ["START", "START"] + list(p) + ["END"]
            for a, b, c in zip(seq, seq[1:], seq[2:]):
                self.c2[(a, b)][c] += 1
                self.c1[b][c] += 1
                self.c0[c] += 1
        self.alpha, self.vocab = alpha, TECHNIQUES + ["END"]

    def dist(self, hist):
        h = ["START", "START"] + list(hist)
        for cnt in (self.c2.get((h[-2], h[-1])), self.c1.get(h[-1]), self.c0):
            if cnt and sum(cnt.values()) >= 3:
                tot = sum(cnt.values()) + self.alpha * len(self.vocab)
                return {k: (cnt[k] + self.alpha) / tot for k in self.vocab}
        return {k: 1 / len(self.vocab) for k in self.vocab}


def recommend(d):
    score = {a: sum(p for k, p in d.items() if a in COUNTER.get(k, ())) for a in ACTIONS}
    return max(score, key=score.get), score


def lev(a, b):
    dp = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, dp[0] = dp[0], i
        for j, y in enumerate(b, 1):
            prev, dp[j] = dp[j], min(dp[j] + 1, dp[j - 1] + 1, prev + (x != y))
    return dp[-1]


def flow_eval(test: pd.DataFrame, pred, fc: Forecaster, tau: float):
    test = test.assign(pred=pred)
    rows = []
    for rid, g in test.groupby("run_id"):
        g = g.sort_values("w")
        path = g["path"].iat[0].split(">")
        eps = episodes(g["pred"].tolist(), g["w"].tolist())
        det = [e[0] for e in eps]
        # first terminal step (MANIP/IMPACT) and the windows where it starts
        starts = g[g["step_i"] >= 0].groupby("step_i")["w"].min().to_dict()
        term_i = next((i for i, t in enumerate(path) if t in TERMINAL), None)
        r = {"run_id": rid, "path": ">".join(path), "detected": ">".join(det),
             "exact": det == path, "lev_norm": lev(det, path) / max(1, len(path))}
        # next-step forecast at each true step boundary (oracle history) and with detected history
        top1 = top2 = top1_det = n = 0
        for i in range(1, len(path)):
            d = fc.dist(path[:i])
            rk = sorted(d, key=d.get, reverse=True)
            top1 += rk[0] == path[i]
            top2 += path[i] in rk[:2]
            t_i = starts.get(i, np.inf)
            hist_det = [e[0] for e in eps if e[1] < t_i]
            dd = fc.dist(hist_det)
            top1_det += max(dd, key=dd.get) == path[i]
            n += 1
        r.update(n_bound=n, top1=top1, top2=top2, top1_det=top1_det)
        # pre-emption: alarm before the first terminal step, with the right action
        if term_i is not None and term_i > 0:
            t_term = starts.get(term_i, np.inf)
            alarm_w, act = None, None
            for k in range(len(eps)):
                if eps[k][1] >= t_term:
                    break
                d = fc.dist([e[0] for e in eps[:k + 1]])
                risk = sum(p for t, p in d.items() if t in TERMINAL)
                if risk >= tau:
                    alarm_w, act = eps[k][1], recommend(d)[0]
                    break
            r.update(term_tech=path[term_i], preempt=alarm_w is not None,
                     lead_s=(t_term - alarm_w) if alarm_w is not None else None,
                     right_action=(act in COUNTER[path[term_i]]) if act else False, action=act)
        rows.append(r)
    fr = pd.DataFrame(rows)
    s = {"n_campaigns": len(fr), "path_exact": float(fr["exact"].mean()), "path_lev_norm": float(fr["lev_norm"].mean())}
    nb = fr["n_bound"].sum()
    if nb:
        s.update(next_top1_oracle=float(fr["top1"].sum() / nb), next_top2_oracle=float(fr["top2"].sum() / nb),
                 next_top1_detected=float(fr["top1_det"].sum() / nb))
    if "preempt" in fr:
        t = fr.dropna(subset=["preempt"])
        pe, ra = t["preempt"].astype(bool), t["right_action"].astype(bool)
        s.update(preempt_rate=float(pe.mean()) if len(t) else None,
                 preempt_right_action=float((pe & ra).mean()) if len(t) else None,
                 lead_s_median=float(t["lead_s"].dropna().median()) if t["lead_s"].notna().any() else None)
    return s, fr


def window_metrics(y, p):
    st_y, st_p = [STAGE[a] for a in y], [STAGE[a] for a in p]
    ben = np.array(y) == "benign"
    return {"tech_macroF1": float(f1_score(y, p, average="macro")),
            "stage_macroF1": float(f1_score(st_y, st_p, average="macro")),
            "benign_FPR": float((np.array(p)[ben] != "benign").mean()) if ben.any() else None,
            "n": int(len(y))}


# ----------------------------------------------------------------------------- protocols
def fit_predict(tr, te, cols, seed=0):
    m = rf(seed).fit(tr[cols], tr["label"])
    return m.predict(te[cols]), m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("windows")
    ap.add_argument("out")
    ap.add_argument("--aug", type=int, default=600)
    ap.add_argument("--tau", type=float, default=0.5)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    df = pd.read_csv(a.windows)
    df["kind"] = df.get("kind", "single")
    singles, camps = df[df["kind"] == "single"].copy(), df[df["kind"] == "campaign"].copy()
    base = feature_cols(df)
    aug = make_flows(singles, a.aug, seed=0)
    allf = add_context(pd.concat([singles, camps, aug], ignore_index=True), base)
    ctx_cols = [c for c in allf.columns if "_ewm" in c]
    S, C, A = (allf[allf["kind"] == k] for k in ("single", "campaign", "aug"))
    rep = {"n_single_runs": S["run_id"].nunique(), "n_campaigns": C["run_id"].nunique(),
           "n_aug_flows": A["run_id"].nunique(), "n_features_window": len(base), "n_features_ctx": len(ctx_cols),
           "campaign_paths": C.groupby("run_id")["path"].first().value_counts().to_dict()}
    feats = {"window_only": base, "flow_aware": base + ctx_cols}
    camp_paths = C.groupby("run_id")["path"].first()

    def run(tr, te, tag, fit_paths):
        res = {}
        fc = Forecaster([p.split(">") for p in fit_paths])
        for fn, cols in feats.items():
            p, m = fit_predict(tr, te, cols)
            s, fr = flow_eval(te, p, fc, a.tau)
            res[fn] = {"window": window_metrics(te["label"].tolist(), list(p)), "flow": s}
            fr.to_csv(out / f"{tag}_{fn}_flows.csv", index=False)
            te[["run_id", "w", "label"]].assign(pred=p).to_csv(out / f"{tag}_{fn}_pred.csv", index=False)
            if fn == "flow_aware" and tag == "P1":
                imp = pd.Series(m.feature_importances_, index=cols).sort_values(ascending=False).head(20)
                res[fn]["top_features"] = imp.round(4).to_dict()
        return res

    # P1
    tr = pd.concat([S, A])
    rep["P1_aug_to_real"] = run(tr, C, "P1", A.groupby("run_id")["path"].first().tolist())
    # P2 / P3
    k = min(5, C["run_id"].nunique())
    for tag, use_aug in (("P2_real_only_cv", False), ("P3_aug_plus_real_cv", True)):
        agg = defaultdict(list)
        frs = []
        for f, (itr, ite) in enumerate(GroupKFold(k).split(C, groups=C["run_id"])):
            ctr, cte = C.iloc[itr], C.iloc[ite]
            tr = pd.concat([S, A, ctr]) if use_aug else ctr
            paths = (A.groupby("run_id")["path"].first().tolist() if use_aug else []) + \
                ctr.groupby("run_id")["path"].first().tolist()
            r = run(tr, cte, f"{tag}_f{f}", paths)
            for fn in r:
                agg[fn].append(r[fn])
        rep[tag] = {fn: _mean(v) for fn, v in agg.items()}
    # P4: unseen branch edges into terminal techniques
    edges = sorted({(p[i - 1], p[i]) for p in (x.split(">") for x in camp_paths) for i in range(1, len(p))
                    if p[i] in TERMINAL})
    rep["P4_unseen_branch"] = {}
    for e in edges:
        has = lambda s: any((x, y) == e for x, y in zip(s.split(">"), s.split(">")[1:]))  # noqa: E731
        te_ids = [r for r, p in camp_paths.items() if has(p)]
        tr_c = C[~C["run_id"].isin(te_ids)]
        tr_a = A[~A["path"].map(has)]
        paths = tr_a.groupby("run_id")["path"].first().tolist() + tr_c.groupby("run_id")["path"].first().tolist()
        fc = Forecaster([p.split(">") for p in paths])
        te = C[C["run_id"].isin(te_ids)]
        p, _ = fit_predict(pd.concat([S, tr_a, tr_c]), te, feats["flow_aware"])
        s, _ = flow_eval(te, p, fc, a.tau)
        rep["P4_unseen_branch"][f"{e[0]}->{e[1]}"] = {"n_test": len(te_ids), **s,
                                                       "window": window_metrics(te["label"].tolist(), list(p))}
    (out / "flow_eval_report.json").write_text(json.dumps(rep, indent=2, default=float))
    print(json.dumps(rep, indent=1, default=float)[:6000])


def _mean(dicts):
    out = {}
    for key in dicts[0]:
        if isinstance(dicts[0][key], dict):
            out[key] = _mean([d[key] for d in dicts])
        else:
            vals = [d[key] for d in dicts if isinstance(d.get(key), (int, float)) and d.get(key) is not None]
            out[key] = float(np.mean(vals)) if vals else None
    return out


if __name__ == "__main__":
    main()
