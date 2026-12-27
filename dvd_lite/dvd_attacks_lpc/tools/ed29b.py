#!/usr/bin/env python3
"""
EVAL_CRITERIA §29b (post hoc, registered after the E-D results and the E-D audit): multi-seed paired comparison of
CTI retraining with E-B (MTD-condition) windows against a seed-matched control trained on the base windows only.

Design (fixed in §29b):
  seeds 0..4.  Per seed s:
    retrained_s  = cti/train_live_cti.py --seed s on (data/cti_windows_flows40.csv + E-B windows of the other fold,
                   kind = single), the E-D 2-fold cell split (runs/ed/retrain/folds.json, seed 0) unchanged; model k
                   predicts the held-out cells of fold k                     (tools/ed_eval.py build-train / infer)
    control_s    = cti/train_live_cti.py --seed s on the base windows only; predicts every registered cell
                                                                             (tools/ed_eval.py infer-control)
  Evaluation set: the 351 registered E-B cells (§25 / §25c; fs_ cells excluded), every window, pooled over the two
  held-out folds.  Labels: E-D attributed window label.

Primary statistic:
  F1_8(model) = mean over the 8 non-recon attack techniques (TECH8; benign, recon_scan and link_flood are not in the
  average, but windows of every class are predicted and count as false negatives / false positives) of the per-class
  F1 = 2 TP / (2 TP + FP + FN), computed on the pooled held-out windows.  A TECH8 class with no true window in a
  (resampled) set is left out of that set's average.
  d_s = F1_8(retrained_s) - F1_8(control_s);  primary = mean_s d_s.
  95 % CI: two-level percentile bootstrap, B = 10000, rng numpy default_rng(29):  per replicate, (1) draw 351 cells
  with replacement from the 351 held-out cells (the same multiset for both arms and every seed: paired), (2) draw 5
  seeds with replacement from {0..4}; replicate value = mean over the drawn seeds of d_s on the drawn cells.
  Also: the 5 d_s values and the seed-only t interval mean +- t(0.975, 4) * sd / sqrt(5).
Claim rule: "MTD 조건 데이터가 공격 기법 식별을 개선한다" only if mean d > 0, CI lower bound > 0 and d_s > 0 in at least
  4 of the 5 seeds; otherwise "개선을 확인하지 못했다" with the CI (non-significance is not equivalence, R1-6).
Secondary (no claim): all-class macro-F1 (E-D definition: classes with a true or predicted window), accuracy,
  attack-window accuracy, per-class F1, passive-listen detection share (recall of mavlink_fingerprint), and F1_8 on
  the unseen-condition cells (held-out cells of fold k whose (spec, attack) group has no cell in fold 1-k).

  ed29b.py cells --windows W --folds F --out cells.json
  ed29b.py eval  --windows W --folds F --root DIR [--seeds 0,1,2,3,4] [--folds-used 0,1] [--reps 10000] --out JSON
       DIR/s{s}/pred_rt_f{k}.csv (ed_eval.py infer output), DIR/s{s}/pred_ctl.csv (ed_eval.py infer-control output)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

TECH8 = ("battery_spoof", "cc_bruteforce", "flight_termination", "mavlink_fingerprint", "mission_extract",
         "mode_inject", "param_extract", "waypoint_inject")
PASSIVE = "mavlink_fingerprint"
SEEDS = (0, 1, 2, 3, 4)
MIN_POSITIVE_SEEDS = 4
CLAIM_YES = "MTD 조건 데이터가 공격 기법 식별을 개선한다"
CLAIM_NO = "개선을 확인하지 못했다"
BOOT_SEED = 29


# ------------------------------------------------------------------------------------------------------ data
def registered(df):
    return df[~df["cell_id"].astype(str).str.startswith("fs_")]


def load_windows(path):
    df = pd.read_csv(path, usecols=lambda c: c in ("cell_id", "w", "label", "spec", "attack"), low_memory=False)
    return registered(df).reset_index(drop=True)


def cell_table(win):
    return win.drop_duplicates("cell_id")[["cell_id", "spec", "attack"]].set_index("cell_id")


def unseen_cells(cells: pd.DataFrame, folds: dict) -> dict:
    """held-out cells of fold k whose (spec, attack) group has no cell in fold 1 - k (the training fold)"""
    c = cells.copy()
    c["fold"] = [folds[i] for i in c.index]
    grp = list(zip(c["spec"], c["attack"]))
    c["grp"] = grp
    out = {}
    for k in (0, 1):
        train_groups = set(c.loc[c["fold"] == 1 - k, "grp"])
        out[k] = sorted(i for i, r in c[c["fold"] == k].iterrows() if r["grp"] not in train_groups)
    return out


def argmax_label(df, prefix="rt_"):
    cols = [x for x in df.columns if x.startswith(prefix)]
    a = df[cols].to_numpy(float).argmax(1)
    return np.array([cols[i][len(prefix):] for i in a])


def read_pred(path, keys):
    p = pd.read_csv(path)
    d = keys.merge(p, on=["cell_id", "w"], how="left", validate="one_to_one")
    cols = [x for x in d.columns if x.startswith("rt_")]
    if not cols or d[cols[0]].isna().any():
        raise SystemExit(f"{path}: does not cover every window of its cells")
    return argmax_label(d)


# ------------------------------------------------------------------------------------------- confusion counts
class Space:
    def __init__(self, labels):
        self.L = list(labels)
        self.I = {v: i for i, v in enumerate(self.L)}
        self.K = len(self.L)
        self.t8 = np.array([self.I[t] for t in TECH8 if t in self.I], int)
        self.benign = self.I.get("benign", -1)
        self.passive = self.I.get(PASSIVE, -1)

    def cells_cm(self, cell_idx, n_cells, y, h):
        """per-cell confusion counts M[c, true, pred]"""
        M = np.zeros((n_cells, self.K, self.K))
        np.add.at(M, (cell_idx, np.array([self.I[v] for v in y]), np.array([self.I[v] for v in h])), 1)
        return M


def per_class_f1(cm):
    tp = np.diag(cm)
    t, p = cm.sum(1), cm.sum(0)
    return np.where(t + p > 0, 2 * tp / np.maximum(t + p, 1e-12), 0.0), t, p


def f1_8(cm, sp: Space):
    f, t, _ = per_class_f1(cm)
    sel = sp.t8[t[sp.t8] > 0]
    return float(f[sel].mean()) if len(sel) else float("nan")


def f1_all(cm, sp: Space):
    f, t, p = per_class_f1(cm)
    m = (t + p) > 0
    return float(f[m].mean()) if m.any() else float("nan")


def acc(cm, sp: Space):
    n = cm.sum()
    return float(np.trace(cm) / n) if n else float("nan")


def acc_attack(cm, sp: Space):
    att = [i for i in range(sp.K) if i != sp.benign]
    n = cm[att].sum()
    return float(np.diag(cm)[att].sum() / n) if n else float("nan")


def passive_share(cm, sp: Space):
    if sp.passive < 0:
        return float("nan")
    n = cm[sp.passive].sum()
    return float(cm[sp.passive, sp.passive] / n) if n else float("nan")


METRICS = {"f1_8tech": f1_8, "macro_f1_all": f1_all, "acc": acc, "acc_attack_windows": acc_attack,
           "passive_listen_detect_share": passive_share}


# ------------------------------------------------------------------------------------------------ statistics
def two_level_boot(Mr, Mc, fn, sp, reps=10000, seed=BOOT_SEED):
    """Mr, Mc: (S, C, K, K) per-seed per-cell confusion counts of the retrained and control arms (same cells).
    Per replicate: cells drawn with replacement (one multiset shared by both arms and all seeds), then S seeds drawn
    with replacement; value = mean over drawn seeds of fn(retrained) - fn(control) on the drawn cells."""
    S, C = Mr.shape[:2]
    rng = np.random.default_rng(seed)
    out = np.empty(reps)
    for b in range(reps):
        w = np.bincount(rng.integers(0, C, C), minlength=C).astype(float)
        ss = rng.integers(0, S, S)
        d = {}
        for s in set(ss.tolist()):
            d[s] = fn(np.tensordot(w, Mr[s], 1), sp) - fn(np.tensordot(w, Mc[s], 1), sp)
        out[b] = np.mean([d[s] for s in ss])
    lo, hi = np.nanpercentile(out, [2.5, 97.5])
    return [float(lo), float(hi)]


def seed_t_interval(d):
    d = np.asarray(d, float)
    if len(d) < 2:
        return [float("nan"), float("nan")]
    from scipy.stats import t
    h = t.ppf(0.975, len(d) - 1) * d.std(ddof=1) / np.sqrt(len(d))
    return [float(d.mean() - h), float(d.mean() + h)]


def claim(mean_d, ci, ds, n_seeds_required=len(SEEDS)):
    """registered rule; None if the design is incomplete (smoke)"""
    if len(ds) != n_seeds_required:
        return None
    ok = mean_d > 0 and ci[0] > 0 and sum(x > 0 for x in ds) >= MIN_POSITIVE_SEEDS
    return CLAIM_YES if ok else CLAIM_NO


def compare(Mr, Mc, sp, seeds, reps, cells_sel=None):
    if cells_sel is not None:
        Mr, Mc = Mr[:, cells_sel], Mc[:, cells_sel]
    res = {"n_cells": int(Mr.shape[1]), "n_windows": int(Mr[0].sum())}
    for name, fn in METRICS.items():
        r = [fn(Mr[i].sum(0), sp) for i in range(len(seeds))]
        c = [fn(Mc[i].sum(0), sp) for i in range(len(seeds))]
        d = [a - b for a, b in zip(r, c)]
        res[name] = {"retrained": dict(zip(map(str, seeds), r)), "control": dict(zip(map(str, seeds), c)),
                     "d": dict(zip(map(str, seeds), d)), "mean_d": float(np.mean(d)),
                     "ci95_two_level": two_level_boot(Mr, Mc, fn, sp, reps),
                     "ci95_seed_t": seed_t_interval(d), "n_seeds_d_pos": int(sum(x > 0 for x in d))}
    return res


# ------------------------------------------------------------------------------------------------- commands
def cmd_cells(a):
    win = load_windows(a.windows)
    folds = json.loads(Path(a.folds).read_text())["fold"]
    cells = cell_table(win)
    if set(cells.index) != set(folds):
        sys.exit("folds.json does not match the registered cells")
    u = unseen_cells(cells, folds)
    n_groups = cells.groupby(["spec", "attack"]).ngroups
    straddle = int(sum(len(set(folds[c] for c in g.index)) == 2 for _, g in cells.groupby(["spec", "attack"])))
    res = {"unseen": {str(k): v for k, v in u.items()}, "n_unseen": {str(k): len(v) for k, v in u.items()},
           "n_unseen_total": sum(map(len, u.values())), "n_cells": len(cells), "n_groups": n_groups,
           "n_groups_straddling_folds": straddle,
           "definition": "held-out cell of fold k whose (spec, attack) group has no cell in fold 1-k"}
    Path(a.out).write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "unseen"}))


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def cmd_eval(a):
    seeds = [int(s) for s in a.seeds.split(",")]
    fused = [int(k) for k in a.folds_used.split(",")]
    win = load_windows(a.windows)
    folds = json.loads(Path(a.folds).read_text())["fold"]
    win["fold"] = win["cell_id"].map(folds)
    if win["fold"].isna().any():
        sys.exit("a registered cell has no fold")
    win = win[win["fold"].isin(fused)].reset_index(drop=True)
    keys = win[["cell_id", "w"]]
    root = Path(a.root)
    preds_r, preds_c, labels = [], [], set(win["label"].astype(str))
    for s in seeds:
        hr = np.empty(len(win), dtype=object)
        for k in fused:
            m = (win["fold"] == k).to_numpy()
            hr[m] = read_pred(root / f"s{s}" / f"pred_rt_f{k}.csv", keys[m].reset_index(drop=True))
        hc = read_pred(root / f"s{s}" / "pred_ctl.csv", keys)
        preds_r.append(hr)
        preds_c.append(hc)
        labels |= set(hr) | set(hc)
    sp = Space(sorted(labels))
    cells = np.array(sorted(win["cell_id"].unique()))
    ci = np.searchsorted(cells, win["cell_id"].to_numpy())
    y = win["label"].astype(str).to_numpy()
    Mr = np.stack([sp.cells_cm(ci, len(cells), y, h) for h in preds_r])
    Mc = np.stack([sp.cells_cm(ci, len(cells), y, h) for h in preds_c])
    res = {"section": "EVAL_CRITERIA §29b (post hoc)", "seeds": seeds, "folds_used": fused, "labels": sp.L,
           "tech8": list(TECH8), "reps": a.reps, "boot_rng": BOOT_SEED, "windows": str(a.windows),
           "folds": str(a.folds), "root": str(root)}
    res["primary_all_heldout"] = compare(Mr, Mc, sp, seeds, a.reps)
    p = res["primary_all_heldout"]["f1_8tech"]
    v = claim(p["mean_d"], p["ci95_two_level"], list(p["d"].values())) if (
        seeds == list(SEEDS) and fused == [0, 1]) else None
    res["claim"] = v if v is not None else "n/a: incomplete design (smoke), no claim"
    res["rule"] = ("claim only if mean d > 0 and two-level CI lower bound > 0 and d_s > 0 in >= 4 of 5 seeds "
                   "(EVAL_CRITERIA §29b); otherwise no improvement confirmed, reported with the CI")
    # secondary
    cells_all = cell_table(load_windows(a.windows))
    u = unseen_cells(cells_all, folds)
    uns = sorted(set(c for k in fused for c in u[k]))
    sel = np.searchsorted(cells, uns)
    res["secondary_unseen_condition_cells"] = compare(Mr, Mc, sp, seeds, a.reps, sel) if len(sel) else None
    res["secondary_per_class_f1"] = {
        arm: {str(s): dict(zip(sp.L, per_class_f1(M[i].sum(0))[0].round(4).tolist())) for i, s in enumerate(seeds)}
        for arm, M in (("retrained", Mr), ("control", Mc))}
    res["support"] = dict(zip(sp.L, Mr[0].sum(0).sum(1).astype(int).tolist()))
    # informational: seed-0 GPU determinism against E-D / deployed models
    if a.deployed or a.ed_retrain:
        chk = {}
        for s in seeds:
            if s != 0:
                continue
            if a.deployed and (root / "s0/ctl/model/tcn_hier.pt").exists():
                chk["ctl_s0_equals_deployed"] = sha(root / "s0/ctl/model/tcn_hier.pt") == sha(
                    Path(a.deployed) / "tcn_hier.pt")
            for k in fused:
                f = root / f"s0/rt_f{k}/model/tcn_hier.pt"
                if a.ed_retrain and f.exists():
                    chk[f"rt_f{k}_s0_equals_ed_fold{k}"] = sha(f) == sha(Path(a.ed_retrain) / f"fold{k}/model/tcn_hier.pt")
        res["informational_seed0_identity"] = chk
    Path(a.out).write_text(json.dumps(res, indent=1, ensure_ascii=False, default=float))
    print(summary(res))


def fmt(c):
    return f"[{c[0]:+.4f}, {c[1]:+.4f}]"


def summary(res):
    L = [f"§29b seeds {res['seeds']} folds {res['folds_used']} reps {res['reps']}"]
    for blk in ("primary_all_heldout", "secondary_unseen_condition_cells"):
        b = res.get(blk)
        if not b:
            continue
        L.append(f"== {blk}: cells {b['n_cells']} windows {b['n_windows']}")
        for m in METRICS:
            x = b[m]
            ds = " ".join(f"{float(v):+.4f}" for v in x["d"].values())
            L.append(f"  {m:28s} mean d {x['mean_d']:+.4f} CI2 {fmt(x['ci95_two_level'])} t {fmt(x['ci95_seed_t'])} "
                     f"d_s {ds} (pos {x['n_seeds_d_pos']})")
    L.append(f"claim: {res['claim']}")
    if "informational_seed0_identity" in res:
        L.append(f"seed-0 identity: {res['informational_seed0_identity']}")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("cells")
    c.add_argument("--windows", required=True)
    c.add_argument("--folds", required=True)
    c.add_argument("--out", required=True)
    e = sp.add_parser("eval")
    e.add_argument("--windows", required=True)
    e.add_argument("--folds", required=True)
    e.add_argument("--root", required=True)
    e.add_argument("--seeds", default="0,1,2,3,4")
    e.add_argument("--folds-used", default="0,1")
    e.add_argument("--reps", type=int, default=10000)
    e.add_argument("--deployed", default="")
    e.add_argument("--ed-retrain", default="")
    e.add_argument("--out", required=True)
    a = ap.parse_args()
    {"cells": cmd_cells, "eval": cmd_eval}[a.cmd](a)


if __name__ == "__main__":
    main()
