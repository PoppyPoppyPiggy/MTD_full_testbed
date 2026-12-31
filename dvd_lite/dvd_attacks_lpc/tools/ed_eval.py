#!/usr/bin/env python3
"""
EVAL_CRITERIA §29 E-D: per-window CTI evaluation with MTD on (outsider A2, §25 / §25c cells), then retraining.

Data = the §25 / §25c cells (measure_levels plan "prio" = eb + eb2, results/eb25).  The per-window table is built with
the registered code path (tools/ed_windows.cell_frame = the body of `measure_levels.py windows`, plus a stack guard:
cti/build_windows.window_rows -> cti/live_cti_hier.LiveCTIHier.infer_batch -> pt_/ps_/pn_, u_*, label/stage, outcome),
one CSV per cell under OUT/cells so the pass is resumable and can be split into parts.  The §25d fullscan cells
("fs/" specs, same results dir) are not in the registered data; they are tabulated in evaluation 1 as a separate,
supplementary group only, and never enter evaluation 2.

  TIFS_STACK=k ed_eval.py windows --eb-dir results/eb25 --out OUT [--part i/n] [--model-dir results/cti_live]
                                  [--cells A,B]          (one process per recording stack: the label needs its
                                                          attacker address; cells of other stacks are skipped)
  ed_eval.py merge   --eb-dir results/eb25 --out OUT                  -> OUT/windows_cti.csv (+ manifest)
  ed_eval.py eval1   --windows OUT/windows_cti.csv --out OUT/eval1.json
  ed_eval.py folds   --windows OUT/windows_cti.csv --out OUT/retrain/folds.json
  ed_eval.py build-train --windows .. --folds .. --fold k --base-windows data/cti_windows_flows40.csv --out CSV
  ed_eval.py infer   --windows .. --folds .. --fold k --model-dir DIR --out CSV  (held-out fold, retrained model)
  ed_eval.py eval2   --windows .. --folds .. --pred OUT/retrain/pred_fold0.csv,OUT/retrain/pred_fold1.csv --out JSON

Metric definitions (registered text in brackets, the operational reading after it):
  [창별 기법 정확도와 macro-F1(정답 label, benign 포함)]  argmax over pt_* vs `label` (attributed label: attack step
      AND >= 1 attacker packet in the window, else benign) over every window; macro-F1 = sklearn f1_score(average=
      "macro") over the union of true and predicted labels (benign included).
  [stage 정확도]  tifs.taxonomy.STAGE[argmax technique] vs `stage`.
  [none 칸과 MTD 칸을 나눠, 메커니즘별로도]  spec == "none" vs the rest; per mechanism = spec before "@".
  [수동 청취 탐지]  windows with label == mavlink_fingerprint: share whose argmax is mavlink_fingerprint; per cell, the
      number of mavlink_fingerprint windows up to and including the first detected one (1 = detected at once),
      cells never detected are counted and reported, not given a number.
  [믿음 평탄성]  TV(pt_w, pt_w+1) = 0.5 * sum |pt_w+1 - pt_w| over adjacent windows (w, w+1) of a cell that are both
      attack windows (label != benign); median.  Stage change: in a cell's sequence of attack windows, every place
      where label goes from recon_scan to another technique; share where the argmax differs between the two windows.
  [지난 결과와 비교 0.336]  0.336 is the per-window 40-flow accuracy of the pooled model's OOF predictions on campaign
      runs (docs/AUTHENTICITY_AUDIT.md); the E-B cells (recon_scan > technique) are not one of the 40 flows, so that
      number has no like-for-like counterpart here.  We report it next to the technique accuracies, plus technique
      accuracy over attack windows only (the definition of the previous 0.982), and say so.
Evaluation 2: cell-level 2-fold split (seed 0) of the registered cells; model k = cti/train_live_cti.py unchanged on
  (flows40 windows + E-B windows of the other fold as kind = single); macro-F1 on the held-out folds vs the batch model
  on the same windows; paired bootstrap over cells, 5000 resamples, 95 % percentile interval.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti"), str(ROOT / "mtd_internal"), str(ROOT / "tools")]

PRIMARY = "s25_s25c"          # registered data
SUPP = "s25d_fullscan"        # same results dir, not registered for E-D
PASSIVE = "mavlink_fingerprint"
PREV = {"per_window_flow_acc_pooled_oof": 0.336, "attack_window_tech_acc_pooled_oof": 0.982}
VERDICT_YES = "MTD 조건 데이터가 CTI를 개선한다"
VERDICT_NO = "개선을 확인하지 못했다"


# ------------------------------------------------------------------------------------------------------ helpers
def stage_of():
    from tifs.taxonomy import STAGE
    return STAGE


def cell_group(cid: str) -> str:
    return SUPP if cid.startswith("fs_") else PRIMARY


def mech_of(spec: str) -> str:
    s = spec[3:] if spec.startswith("fs/") else spec
    return s.split("@")[0]


def pt_cols(df, prefix="pt_"):
    return [c for c in df.columns if c.startswith(prefix)]


def argmax_tech(df, prefix="pt_"):
    cols = pt_cols(df, prefix)
    if not cols:
        raise ValueError(f"no {prefix}* columns")
    a = df[cols].to_numpy(float).argmax(1)
    return pd.Series([cols[i][len(prefix):] for i in a], index=df.index)


def macro_f1(y, yhat):
    from sklearn.metrics import f1_score
    if len(y) == 0:
        return float("nan")
    return float(f1_score(list(y), list(yhat), average="macro", zero_division=0))


def tech_block(df, prefix="pt_"):
    """accuracy, macro-F1 (benign included), stage accuracy, attack-window accuracy, counts"""
    if len(df) == 0:
        return {"n_windows": 0, "n_cells": 0}
    st = stage_of()
    yhat = argmax_tech(df, prefix)
    y = df["label"].astype(str)
    att = y != "benign"
    return {"n_windows": int(len(df)), "n_cells": int(df["cell_id"].nunique()), "n_attack_windows": int(att.sum()),
            "tech_acc": float((yhat == y).mean()), "tech_macro_f1": macro_f1(y, yhat),
            "stage_acc": float((yhat.map(st) == df["stage"].astype(str)).mean()),
            "tech_acc_attack_windows": float((yhat[att] == y[att]).mean()) if att.any() else float("nan")}


def cluster_ci(df, reps=2000, seed=0, prefix="pt_"):
    """95 % percentile intervals of technique accuracy and macro-F1, resampling whole cells (windows are clustered
    in cells; not registered, reported because window-level intervals would be too narrow)"""
    cells = np.array(sorted(df["cell_id"].unique()))
    if len(cells) < 2 or reps <= 0:
        return {"tech_acc": [float("nan")] * 2, "tech_macro_f1": [float("nan")] * 2}
    Y, H = df["label"].astype(str).to_numpy(), argmax_tech(df, prefix).to_numpy()
    cid = df["cell_id"].to_numpy()
    idx = {c: np.flatnonzero(cid == c) for c in cells}
    rng = np.random.default_rng(seed)
    acc, f1 = np.empty(reps), np.empty(reps)
    for k in range(reps):
        ii = np.concatenate([idx[c] for c in rng.choice(cells, len(cells), replace=True)])
        acc[k], f1[k] = (Y[ii] == H[ii]).mean(), macro_f1(Y[ii], H[ii])
    q = lambda v: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]  # noqa: E731
    return {"tech_acc": q(acc), "tech_macro_f1": q(f1), "reps": reps, "unit": "cell_id"}


def passive_listen(df, prefix="pt_"):
    m = df[df["label"] == PASSIVE]
    if len(m) == 0:
        return {"n_windows": 0, "n_cells": 0}
    hit = argmax_tech(m, prefix) == PASSIVE
    first, never = [], []
    for cid, g in m.assign(_hit=hit).sort_values(["cell_id", "w"]).groupby("cell_id"):
        h = g["_hit"].to_numpy()
        (first.append(int(np.argmax(h)) + 1) if h.any() else never.append(cid))
    return {"n_windows": int(len(m)), "n_cells": int(m["cell_id"].nunique()), "detect_share": float(hit.mean()),
            "n_cells_detected": len(first), "n_cells_never_detected": len(never),
            "windows_to_first_detection_median": float(np.median(first)) if first else None,
            "windows_to_first_detection": sorted(first), "never_detected_cells": sorted(never)}


def flatness(df, prefix="pt_"):
    cols = pt_cols(df, prefix)
    tv, chg = [], []
    for _, g in df.sort_values(["cell_id", "w"]).groupby("cell_id"):
        P = g[cols].to_numpy(float)
        lab = g["label"].astype(str).to_numpy()
        w = g["w"].to_numpy()
        att = lab != "benign"
        for i in range(len(g) - 1):
            if att[i] and att[i + 1] and w[i + 1] == w[i] + 1:
                tv.append(0.5 * np.abs(P[i + 1] - P[i]).sum())
        idx = np.flatnonzero(att)
        am = P.argmax(1)
        for a, b in zip(idx[:-1], idx[1:]):
            if lab[a] == "recon_scan" and lab[b] != "recon_scan":
                chg.append(bool(am[a] != am[b]))
    return {"n_pairs": len(tv), "tv_median": float(np.median(tv)) if tv else None,
            "tv_q25_q75": [float(np.percentile(tv, 25)), float(np.percentile(tv, 75))] if tv else None,
            "n_stage_changes": len(chg), "argmax_change_share": float(np.mean(chg)) if chg else None}


def annotate(df):
    df = df.copy()
    df["group"] = df["cell_id"].map(cell_group)
    df["mech"] = df["spec"].map(mech_of)
    df["mtd"] = np.where(df["mech"] == "none", "none", "mtd")
    return df


# ------------------------------------------------------------------------------------------------- windows pass
def model_tag(model_dir):
    import hashlib
    return hashlib.sha256((Path(model_dir) / "tcn_hier.pt").read_bytes()).hexdigest()[:16]


def atomic_csv(df, path: Path):
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    df.to_csv(tmp, index=False)
    tmp.replace(path)


def cmd_windows(a):
    import torch
    import ed_windows as ml
    from live_cti_hier import LiveCTIHier
    torch.set_num_threads(1)
    out = Path(a.out)
    cdir = out / "cells"
    cdir.mkdir(parents=True, exist_ok=True)
    tag = model_tag(a.model_dir)
    tf = out / "model_tag.json"
    if tf.exists():
        old = json.loads(tf.read_text())
        if old["sha"] != tag or old["model_dir"] != str(a.model_dir):
            sys.exit(f"cells in {cdir} were made with another model ({old}); move them to _superseded_* first")
    else:
        tf.write_text(json.dumps({"model_dir": str(a.model_dir), "sha": tag}))
    from tifs.config import STACK
    rows = ml.load_rows(a.eb_dir)
    # labels need the recording stack's attacker address (TIFS_STACK): this process takes that stack's cells only
    cids = sorted(c for c in rows if int(rows[c].get("stack", 0)) == STACK)
    print(f"TIFS_STACK={STACK}: {len(cids)} of {len(rows)} cells", flush=True)
    if a.cells:
        want = set(a.cells.split(","))
        cids = [c for c in cids if c in want]
    i, n = (int(v) for v in a.part.split("/"))
    cids = cids[i::n]
    cti = LiveCTIHier(a.model_dir)
    fails = 0
    for cid in cids:
        f = cdir / f"{cid}.csv"
        if f.exists():
            continue
        t0 = time.time()
        try:
            df = ml.cell_frame(cid, rows[cid], cti)
        except Exception as e:                     # recorded; merge refuses an incomplete table
            fails += 1
            print("FAIL", cid, repr(e), flush=True)
            continue
        if df is None:
            fails += 1
            print("FAIL", cid, "no meta.json", flush=True)
            continue
        df["row_valid"] = ml.row_valid(rows[cid])
        atomic_csv(df, f)
        print("ok", cid, len(df), f"{time.time() - t0:.1f}s", flush=True)
    if fails:
        sys.exit(f"{fails} cells failed")


def cmd_merge(a):
    import ed_windows as ml
    out = Path(a.out)
    rows = ml.load_rows(a.eb_dir)
    missing = [c for c in sorted(rows) if not (out / "cells" / f"{c}.csv").exists()]
    if missing and not a.allow_partial:
        sys.exit(f"{len(missing)} of {len(rows)} cells have no window table yet, e.g. {missing[:3]}")
    frames = [pd.read_csv(out / "cells" / f"{c}.csv") for c in sorted(rows) if c not in missing]
    df = pd.concat(frames, ignore_index=True).fillna(0).copy()
    # every cell's attacker sends packets on the bridge (blocked or not), so a cell with no attributed window means a
    # labelling fault (e.g. the wrong TIFS_STACK); refuse rather than evaluate benign-only cells
    att = df.assign(_a=df["label"] != "benign").groupby("cell_id")["_a"].any()
    if (~att).any() and not a.allow_no_attack:
        sys.exit(f"{int((~att).sum())} cells have no attack window, e.g. {list(att[~att].index[:3])}")
    dest = out / ("windows_cti_partial.csv" if missing else "windows_cti.csv")
    if dest.exists():
        dest.replace(out / f"_superseded_{time.strftime('%Y%m%dT%H%M%S')}_{dest.name}")
    atomic_csv(df, dest)
    man = {"eb_dir": str(a.eb_dir), "n_cells": int(df["cell_id"].nunique()), "n_windows": int(len(df)),
           "cells_by_group": df.drop_duplicates("cell_id")["cell_id"].map(cell_group).value_counts().to_dict(),
           "missing": missing, "model": json.loads((out / "model_tag.json").read_text())}
    (out / (dest.stem + "_manifest.json")).write_text(json.dumps(man, indent=1))
    print(json.dumps({k: v for k, v in man.items() if k != "missing"} | {"n_missing": len(missing)}))


# ------------------------------------------------------------------------------------------------- evaluation 1
def eval1(df, ci_reps=2000):
    df = annotate(df)
    res = {"definitions": "see tools/ed_eval.py docstring", "previous": PREV, "groups": {}}
    for grp, d in df.groupby("group"):
        g = {"all": tech_block(d)}
        g["all"]["ci95_cells"] = cluster_ci(d, ci_reps)
        g["by_mtd"] = {k: tech_block(x) for k, x in d.groupby("mtd")}
        for k, x in d.groupby("mtd"):
            g["by_mtd"][k]["ci95_cells"] = cluster_ci(x, ci_reps)
        g["by_mech"] = {k: tech_block(x) for k, x in d.groupby("mech")}
        g["by_spec"] = {k: tech_block(x) for k, x in d.groupby("spec")}
        g["by_label_recall"] = {k: float((argmax_tech(x) == k).mean()) for k, x in d.groupby("label")}
        g["passive_listen"] = {"all": passive_listen(d), **{k: passive_listen(x) for k, x in d.groupby("mtd")},
                               "by_mech": {k: passive_listen(x) for k, x in d.groupby("mech")}}
        g["flatness"] = {"all": flatness(d), **{k: flatness(x) for k, x in d.groupby("mtd")},
                         "by_mech": {k: flatness(x) for k, x in d.groupby("mech")}}
        res["groups"][grp] = g
    p = res["groups"].get(PRIMARY)
    if p:
        ips = p["flatness"]["by_mech"].get("ip_shuffle_move")
        res["comparison_with_previous"] = {
            "per_window_tech_acc_now": p["all"]["tech_acc"],
            "previous_0.336_is": "per-window 40-flow accuracy, pooled model OOF on campaign runs: not the same "
                                 "quantity (E-B cells are not one of the 40 flows)",
            "attack_window_tech_acc_now": p["all"]["tech_acc_attack_windows"],
            "attack_window_tech_acc_previous": PREV["attack_window_tech_acc_pooled_oof"],
            "ip_shuffle_tv_median_now": ips and ips["tv_median"],
            "all_mech_tv_median_now": p["flatness"]["all"]["tv_median"],
            "passive_listen_detect_share_now": p["passive_listen"]["all"].get("detect_share")}
    return res


def cmd_eval1(a):
    df = pd.read_csv(a.windows)
    res = eval1(df, a.ci_reps)
    res["windows"] = str(a.windows)
    Path(a.out).write_text(json.dumps(res, indent=1, default=float))
    print(summary_eval1(res))


def summary_eval1(res):
    L = []
    for grp, g in res["groups"].items():
        L.append(f"== {grp}" + ("" if grp == PRIMARY else "  (supplementary, not registered for E-D)"))
        b = g["all"]
        L.append(f"all  cells {b['n_cells']} windows {b['n_windows']} (attack {b['n_attack_windows']}): tech acc "
                 f"{b['tech_acc']:.3f} {fmt_ci(b['ci95_cells']['tech_acc'])}  macro-F1 {b['tech_macro_f1']:.3f} "
                 f"{fmt_ci(b['ci95_cells']['tech_macro_f1'])}  stage acc {b['stage_acc']:.3f}  "
                 f"attack-window tech acc {b['tech_acc_attack_windows']:.3f}")
        for k, b in g["by_mtd"].items():
            L.append(f"{k:5s}cells {b['n_cells']} windows {b['n_windows']}: tech acc {b['tech_acc']:.3f}  macro-F1 "
                     f"{b['tech_macro_f1']:.3f}  stage acc {b['stage_acc']:.3f}")
        for k, b in g["by_mech"].items():
            L.append(f"  mech {k:16s} cells {b['n_cells']:3d}: acc {b['tech_acc']:.3f} F1 {b['tech_macro_f1']:.3f} "
                     f"stage {b['stage_acc']:.3f}")
        pl = g["passive_listen"]["all"]
        if pl.get("n_windows"):
            L.append(f"passive listen: {pl['n_windows']} windows / {pl['n_cells']} cells, detect share "
                     f"{pl['detect_share']:.3f}, detected cells {pl['n_cells_detected']} (median windows to first "
                     f"{pl['windows_to_first_detection_median']}), never {pl['n_cells_never_detected']}")
        fl = g["flatness"]["all"]
        L.append(f"flatness: TV median {fl['tv_median']} over {fl['n_pairs']} pairs; recon->technique argmax change "
                 f"{fl['argmax_change_share']} over {fl['n_stage_changes']}")
    return "\n".join(L)


def fmt_ci(c):
    return f"[{c[0]:.3f}, {c[1]:.3f}]" if c and c[0] == c[0] else "[n/a]"


# ------------------------------------------------------------------------------------------------- evaluation 2
def registered(df):
    return df[df["cell_id"].map(cell_group) == PRIMARY]


def make_folds(cells, seed=0):
    perm = np.random.default_rng(seed).permutation(sorted(cells))
    return {str(c): int(i % 2) for i, c in enumerate(perm)}


def cmd_folds(a):
    df = registered(pd.read_csv(a.windows, usecols=["cell_id"]))
    f = make_folds(df["cell_id"].unique(), seed=0)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    if Path(a.out).exists() and json.loads(Path(a.out).read_text())["fold"] != f:
        sys.exit(f"{a.out} exists with a different split; move it to _superseded_* first")
    Path(a.out).write_text(json.dumps({"seed": 0, "unit": "cell_id", "fold": f,
                                       "n": [sum(v == k for v in f.values()) for k in (0, 1)]}, indent=1))
    print("folds", [sum(v == k for v in f.values()) for k in (0, 1)])


def as_singles(eb: pd.DataFrame, base_cols) -> pd.DataFrame:
    """E-B windows as single-attack runs for the singles bank (train_live_cti.py recipe): kind = single, attack =
    the cell's technique (already in `attack`), only the columns of the base windows file (CTI outputs, u_*, spec /
    cell columns dropped; a counter missing in a cell = 0, as Featurizer rows are sparse)"""
    s = eb.copy()
    s["kind"] = "single"
    out = pd.DataFrame(index=s.index)
    for c in base_cols:
        out[c] = s[c] if c in s.columns else 0
    return out


def cmd_build_train(a):
    folds = json.loads(Path(a.folds).read_text())["fold"]
    eb = registered(pd.read_csv(a.windows))
    tr = eb[eb["cell_id"].map(folds) == 1 - a.fold]
    base = pd.read_csv(a.base_windows)
    if set(tr["run_id"]) & set(base["run_id"]):
        sys.exit("run_id collision between E-B and the base windows")
    df = pd.concat([base, as_singles(tr, list(base.columns))], ignore_index=True)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    atomic_csv(df, Path(a.out))
    print(f"fold {a.fold}: base {len(base)} windows + E-B {len(tr)} windows / {tr.cell_id.nunique()} cells "
          f"(kind single), held out {sum(v == a.fold for v in folds.values())} cells")


def cmd_infer(a):
    import torch
    from live_cti_hier import LiveCTIHier
    torch.set_num_threads(1)
    folds = json.loads(Path(a.folds).read_text())["fold"]
    eb = registered(pd.read_csv(a.windows))
    te = eb[eb["cell_id"].map(folds) == a.fold]
    cti = LiveCTIHier(a.model_dir)
    out = []
    for cid, g in te.groupby("cell_id", sort=True):
        g = g.sort_values("w")
        p = cti.infer_batch(g).iloc[:, :len(cti.cols_pt)]
        p.columns = ["rt_" + c[3:] for c in p.columns]
        out.append(pd.concat([g[["cell_id", "w"]].reset_index(drop=True), p], axis=1))
    df = pd.concat(out, ignore_index=True)
    df["fold"] = a.fold
    atomic_csv(df, Path(a.out))
    print("infer fold", a.fold, df["cell_id"].nunique(), "cells", len(df), "windows")


def paired_bootstrap(df, reps=5000, seed=0):
    """df: label, pt_*, rt_*, cell_id.  macro-F1(retrained) - macro-F1(batch), cells resampled with replacement"""
    yb, yr = argmax_tech(df, "pt_"), argmax_tech(df, "rt_")
    y = df["label"].astype(str)
    cells = np.array(sorted(df["cell_id"].unique()))
    idx = {c: np.flatnonzero(df["cell_id"].to_numpy() == c) for c in cells}
    Y, B, Rt = y.to_numpy(), yb.to_numpy(), yr.to_numpy()
    rng = np.random.default_rng(seed)
    d = np.empty(reps)
    for k in range(reps):
        ii = np.concatenate([idx[c] for c in rng.choice(cells, len(cells), replace=True)])
        d[k] = macro_f1(Y[ii], Rt[ii]) - macro_f1(Y[ii], B[ii])
    f_b, f_r = macro_f1(Y, B), macro_f1(Y, Rt)
    lo, hi = np.percentile(d, [2.5, 97.5])
    return {"macro_f1_batch": f_b, "macro_f1_retrained": f_r, "diff": f_r - f_b, "ci95": [float(lo), float(hi)],
            "acc_batch": float((B == Y).mean()), "acc_retrained": float((Rt == Y).mean()),
            "n_cells": int(len(cells)), "n_windows": int(len(df)), "reps": reps}


def cmd_eval2(a):
    eb = registered(pd.read_csv(a.windows))
    pr = pd.concat([pd.read_csv(p) for p in a.pred.split(",")], ignore_index=True)
    folds = json.loads(Path(a.folds).read_text())["fold"]
    if set(pr["cell_id"]) != set(folds):
        sys.exit("predictions do not cover every registered cell exactly once")
    df = eb.merge(pr, on=["cell_id", "w"], how="inner", validate="one_to_one")
    if len(df) != len(eb):
        sys.exit(f"window mismatch: {len(df)} merged vs {len(eb)} registered windows")
    res = {"pooled_heldout": paired_bootstrap(df, a.reps, 0),
           "per_fold": {int(k): paired_bootstrap(x, a.reps, 0) for k, x in df.groupby("fold")}}
    p = res["pooled_heldout"]
    res["verdict"] = VERDICT_YES if (p["diff"] > 0 and p["ci95"][0] > 0) else VERDICT_NO
    res["rule"] = "retrained macro-F1 > batch and the 95 % interval above 0 (EVAL_CRITERIA §29)"
    if a.control:
        c = pd.read_csv(a.control).rename(columns=lambda s: "ct_" + s[3:] if s.startswith("rt_") else s)
        dc = df.merge(c[["cell_id", "w"] + [x for x in c.columns if x.startswith("ct_")]], on=["cell_id", "w"])
        dc = dc.drop(columns=[x for x in dc.columns if x.startswith("rt_")]).rename(
            columns=lambda s: "rt_" + s[3:] if s.startswith("ct_") else s)
        res["supplementary_control_retrain_no_eb"] = paired_bootstrap(dc, a.reps, 0)
        res["supplementary_note"] = ("not registered: the same script retrained on the base windows only, to show "
                                     "how much of the difference is retraining noise")
    Path(a.out).write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({"pooled": p, "verdict": res["verdict"]}, indent=1, default=float))


def cmd_infer_control(a):
    """supplementary: the control model (base windows only) on every registered cell"""
    import torch
    from live_cti_hier import LiveCTIHier
    torch.set_num_threads(1)
    eb = registered(pd.read_csv(a.windows))
    cti = LiveCTIHier(a.model_dir)
    out = []
    for cid, g in eb.groupby("cell_id", sort=True):
        g = g.sort_values("w")
        p = cti.infer_batch(g).iloc[:, :len(cti.cols_pt)]
        p.columns = ["rt_" + c[3:] for c in p.columns]
        out.append(pd.concat([g[["cell_id", "w"]].reset_index(drop=True), p], axis=1))
    atomic_csv(pd.concat(out, ignore_index=True), Path(a.out))


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    w = sp.add_parser("windows")
    w.add_argument("--eb-dir", default="/home/user/tifs/results/eb25")
    w.add_argument("--out", required=True)
    w.add_argument("--model-dir", default="/home/user/tifs/results/cti_live")
    w.add_argument("--part", default="0/1")
    w.add_argument("--cells", default="")
    m = sp.add_parser("merge")
    m.add_argument("--eb-dir", default="/home/user/tifs/results/eb25")
    m.add_argument("--out", required=True)
    m.add_argument("--allow-partial", action="store_true")
    m.add_argument("--allow-no-attack", action="store_true")
    e = sp.add_parser("eval1")
    e.add_argument("--windows", required=True)
    e.add_argument("--out", required=True)
    e.add_argument("--ci-reps", type=int, default=2000)
    f = sp.add_parser("folds")
    f.add_argument("--windows", required=True)
    f.add_argument("--out", required=True)
    b = sp.add_parser("build-train")
    b.add_argument("--windows", required=True)
    b.add_argument("--folds", required=True)
    b.add_argument("--fold", type=int, required=True)
    b.add_argument("--base-windows", default="/home/user/tifs/data/cti_windows_flows40.csv")
    b.add_argument("--out", required=True)
    i = sp.add_parser("infer")
    i.add_argument("--windows", required=True)
    i.add_argument("--folds", required=True)
    i.add_argument("--fold", type=int, required=True)
    i.add_argument("--model-dir", required=True)
    i.add_argument("--out", required=True)
    ic = sp.add_parser("infer-control")
    ic.add_argument("--windows", required=True)
    ic.add_argument("--model-dir", required=True)
    ic.add_argument("--out", required=True)
    v = sp.add_parser("eval2")
    v.add_argument("--windows", required=True)
    v.add_argument("--folds", required=True)
    v.add_argument("--pred", required=True)
    v.add_argument("--control", default="")
    v.add_argument("--reps", type=int, default=5000)
    v.add_argument("--out", required=True)
    a = ap.parse_args()
    {"windows": cmd_windows, "merge": cmd_merge, "eval1": cmd_eval1, "folds": cmd_folds,
     "build-train": cmd_build_train, "infer": cmd_infer, "infer-control": cmd_infer_control,
     "eval2": cmd_eval2}[a.cmd](a)


if __name__ == "__main__":
    main()
