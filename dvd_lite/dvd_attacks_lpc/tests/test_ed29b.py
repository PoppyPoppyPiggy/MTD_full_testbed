"""§29b (tools/ed29b.py): primary statistic, two-level bootstrap, claim rule, unseen-cell selection, on tiny tables."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import ed29b as E  # noqa: E402

LAB = ["benign", "recon_scan", "param_extract", "mode_inject", "link_flood"]


def cm_of(pairs, sp):
    M = np.zeros((sp.K, sp.K))
    for y, h, n in pairs:
        M[sp.I[y], sp.I[h]] += n
    return M


def test_f1_8_excludes_benign_recon_and_absent_classes():
    sp = E.Space(LAB)
    # param: 2 TP, 1 FN (predicted benign), 1 FP (a recon window predicted param) -> F1 = 4 / (4 + 1 + 1) = 2/3
    # mode : 1 TP, 1 FN (predicted link_flood)                                   -> F1 = 2 / 3
    # benign / recon errors do not enter the average; link_flood has no true window and is not a TECH8 class
    M = cm_of([("param_extract", "param_extract", 2), ("param_extract", "benign", 1), ("recon_scan", "param_extract", 1),
               ("mode_inject", "mode_inject", 1), ("mode_inject", "link_flood", 1), ("benign", "recon_scan", 5),
               ("recon_scan", "recon_scan", 3)], sp)
    assert E.f1_8(M, sp) == pytest.approx((2 / 3 + 2 / 3) / 2)
    # a TECH8 class with predictions but no true window is left out of the average (here: mode_inject)
    M2 = cm_of([("param_extract", "param_extract", 1), ("benign", "mode_inject", 1)], sp)
    assert E.f1_8(M2, sp) == pytest.approx(1.0)
    # all-class macro (E-D definition): classes with a true or predicted window
    f_all = E.f1_all(M, sp)
    f, t, p = E.per_class_f1(M)
    assert f_all == pytest.approx(f[(t + p) > 0].mean())
    assert E.acc_attack(M, sp) == pytest.approx((2 + 1 + 3) / (3 + 2 + 4))


def test_claim_rule():
    ci_pos, ci_zero = [0.001, 0.05], [-0.001, 0.05]
    assert E.claim(0.02, ci_pos, [0.01, 0.02, 0.03, 0.04, -0.01]) == E.CLAIM_YES
    assert E.claim(0.02, ci_pos, [0.01, 0.02, 0.07, -0.01, -0.01]) == E.CLAIM_NO        # 3 of 5 positive
    assert E.claim(0.02, ci_zero, [0.01, 0.02, 0.03, 0.04, 0.0]) == E.CLAIM_NO          # CI touches 0
    assert E.claim(-0.001, ci_pos, [0.01, 0.02, 0.03, 0.04, -0.2]) == E.CLAIM_NO        # mean <= 0
    assert E.claim(0.02, ci_pos, [0.01, 0.02, 0.03, 0.04, 0.0]) == E.CLAIM_YES          # d = 0 is not > 0; 4 left
    assert E.claim(0.02, ci_pos, [0.01, 0.02, 0.03, 0.04]) is None                       # incomplete design


def _arms(n_cells, seeds_good):
    """per-seed per-cell CMs: every cell has 2 param and 2 mode windows; 'good' seeds identify them, else the
    retrained arm calls everything benign; the control arm is always half right"""
    sp = E.Space(LAB)
    S = len(seeds_good)
    Mr = np.zeros((S, n_cells, sp.K, sp.K))
    Mc = np.zeros_like(Mr)
    for s, g in enumerate(seeds_good):
        for c in range(n_cells):
            for t in ("param_extract", "mode_inject"):
                Mr[s, c, sp.I[t], sp.I[t] if g else sp.I["benign"]] += 2
                Mc[s, c, sp.I[t], sp.I[t]] += 1
                Mc[s, c, sp.I[t], sp.I["benign"]] += 1
    return sp, Mr, Mc


def test_two_level_boot_identical_arms_and_seed_level():
    sp, Mr, Mc = _arms(6, [True] * 5)
    assert E.two_level_boot(Mc, Mc, E.f1_8, sp, reps=200) == [0.0, 0.0]
    lo, hi = E.two_level_boot(Mr, Mc, E.f1_8, sp, reps=200)
    assert lo > 0 and hi == pytest.approx(lo)              # every seed and cell identical -> degenerate positive CI
    # seeds disagree (3 good, 2 bad): seed resampling must widen the interval across 0
    sp, Mr, Mc = _arms(6, [True, True, True, False, False])
    lo, hi = E.two_level_boot(Mr, Mc, E.f1_8, sp, reps=2000)
    assert lo < 0 < hi


def test_seed_t_interval():
    d = [0.01, 0.02, 0.03, 0.0, -0.01]
    lo, hi = E.seed_t_interval(d)
    h = 2.7764451051977987 * np.std(d, ddof=1) / np.sqrt(5)
    assert lo == pytest.approx(np.mean(d) - h) and hi == pytest.approx(np.mean(d) + h)
    assert all(np.isnan(E.seed_t_interval([0.1])))


def test_unseen_cells():
    cells = pd.DataFrame({"spec": ["a", "a", "b", "b", "c"], "attack": ["x", "x", "x", "y", "x"]},
                         index=["a__x__r0", "a__x__r1", "b__x__r0", "b__y__r0", "c__x__r0"])
    folds = {"a__x__r0": 0, "a__x__r1": 1, "b__x__r0": 0, "b__y__r0": 1, "c__x__r0": 1}
    u = E.unseen_cells(cells, folds)
    # (a, x) straddles -> seen in both; (b, x) only in fold 0, (b, y) and (c, x) only in fold 1
    assert u == {0: ["b__x__r0"], 1: ["b__y__r0", "c__x__r0"]}


def _write_case(tmp_path, seeds, ctl_right=lambda lab, w: w != 3):
    rows = []
    cells = {"none__param_extract__r0": ("none", "param_extract", 0), "none__param_extract__r1": ("none", "param_extract", 1),
             "hop@1__mode_inject__r0": ("hop@1", "mode_inject", 0), "hop@1__mode_inject__r1": ("hop@1", "mode_inject", 1),
             "fs_x__param_extract__r0": ("fs/none", "param_extract", 0)}
    for cid, (spec, att, _) in cells.items():
        for w, lab in enumerate(["benign", "recon_scan", att, att]):
            rows.append({"cell_id": cid, "w": w, "label": lab, "spec": spec, "attack": att, "pt_benign": 1.0})
    win = pd.DataFrame(rows)
    win.to_csv(tmp_path / "w.csv", index=False)
    folds = {c: f for c, (_, _, f) in cells.items() if not c.startswith("fs_")}
    (tmp_path / "f.json").write_text(json.dumps({"fold": folds}))
    reg = win[~win.cell_id.str.startswith("fs_")]

    def pred(df, right):
        out = df[["cell_id", "w"]].copy()
        for t in LAB:
            out["rt_" + t] = 0.0
        for i, (lab, w) in enumerate(zip(df["label"], df["w"])):
            out.iloc[i, out.columns.get_loc("rt_" + (lab if right(lab, w) else "benign"))] = 1.0
        return out

    for s in seeds:
        d = tmp_path / "root" / f"s{s}"
        d.mkdir(parents=True)
        for k in (0, 1):
            pred(reg[reg.cell_id.map(folds) == k], lambda lab, w: True).assign(fold=k).to_csv(
                d / f"pred_rt_f{k}.csv", index=False)
        # control misses the last technique window of every cell (w = 3, called benign)
        pred(reg, ctl_right).to_csv(d / "pred_ctl.csv", index=False)
    return tmp_path


def _args(tmp, seeds, fused="0,1"):
    return SimpleNamespace(windows=tmp / "w.csv", folds=tmp / "f.json", root=tmp / "root", seeds=seeds,
                           folds_used=fused, reps=100, deployed="", ed_retrain="", out=tmp / "o.json")


def test_eval_end_to_end(tmp_path):
    t = _write_case(tmp_path, [0, 1, 2, 3, 4])
    E.cmd_eval(_args(t, "0,1,2,3,4"))
    r = json.loads((t / "o.json").read_text())
    p = r["primary_all_heldout"]
    assert p["n_cells"] == 4 and p["n_windows"] == 16              # fs_ cell excluded
    # retrained perfect: F1_8 = 1.  control: each technique TP = half its windows, no FP -> F1 = 2/3 per class, and
    # 2/3 in every cell resample, so the two-level interval is degenerate at 1/3 > 0
    assert p["f1_8tech"]["mean_d"] == pytest.approx(1 / 3)
    assert p["f1_8tech"]["ci95_two_level"] == pytest.approx([1 / 3, 1 / 3])
    assert p["f1_8tech"]["n_seeds_d_pos"] == 5
    assert r["claim"] == E.CLAIM_YES
    # unseen: every (spec, attack) group straddles folds here -> none
    assert r["secondary_unseen_condition_cells"] is None
    assert r["secondary_per_class_f1"]["control"]["0"]["mode_inject"] == pytest.approx(2 / 3, abs=1e-4)


def test_claim_needs_ci_above_zero_when_a_class_can_drop_out(tmp_path):
    """resamples without any mode_inject cell give d = 0, so the lower bound is 0 and the rule says no"""
    # control: every window right except all mode_inject windows (called benign): F1_8 = (1 + 0) / 2
    t = _write_case(tmp_path, [0, 1, 2, 3, 4], ctl_right=lambda lab, w: lab != "mode_inject")
    E.cmd_eval(_args(t, "0,1,2,3,4"))
    p = json.loads((t / "o.json").read_text())["primary_all_heldout"]["f1_8tech"]
    assert p["mean_d"] == pytest.approx(0.5) and p["ci95_two_level"][0] == pytest.approx(0.0)
    assert json.loads((t / "o.json").read_text())["claim"] == E.CLAIM_NO


def test_eval_smoke_has_no_claim(tmp_path):
    t = _write_case(tmp_path, [0])
    E.cmd_eval(_args(t, "0", "0"))
    r = json.loads((t / "o.json").read_text())
    assert r["primary_all_heldout"]["n_cells"] == 2
    assert r["claim"].startswith("n/a")
