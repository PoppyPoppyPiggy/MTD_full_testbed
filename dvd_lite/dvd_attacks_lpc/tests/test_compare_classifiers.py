"""cti/compare_classifiers.py: every classifier gets the same runs, weights, outputs and tuning (needs PyTorch)"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti")]
import compare_classifiers as cc  # noqa: E402
import flow40_diag_alt as AL  # noqa: E402
from tifs.flow_graph import FLOWS  # noqa: E402


def window_table(n_real=2, seed=0):
    """synthetic windows: technique i raises feature i, so the order is learnable"""
    rng, rows = np.random.default_rng(seed), []

    def add(rid, kind, path, flow_label):
        plan = [("benign", -1)] * 8
        for i, t in enumerate(path):
            plan += [(t, i)] * 6 + [("benign", i)] * 3
        for w, (lab, last) in enumerate(plan):
            f = rng.poisson(1, 12).astype(float)
            if lab != "benign":
                f[cc.TECHS.index(lab)] += 30
            rows.append({"run_id": rid, "kind": kind, "path": ">".join(path), "context": "flight", "w": w,
                         "attack": flow_label, "label": lab, "label_time": lab, "latest_step": last,
                         "t_rel_attack": w - 8, "next_tech": "END", **{f"{'br' if j % 2 else 'wifi'}_x{j}": v for j, v in enumerate(f)}})
    for t in cc.TECHS[1:]:
        for i in range(2):
            add(f"single_{t}_{i}", "single", [t], t)
    for i in range(3):
        add(f"benign_{i}", "single", [], "benign")
    for f, p in FLOWS.items():
        for i in range(n_real):
            add(f"real_{f}_{i}", "campaign", list(p), "campaign")
    return pd.DataFrame(rows)


def test_splits_are_disjoint_and_the_test_runs_do_not_depend_on_the_seed():
    R = window_table()
    R = R[R.kind == "campaign"]
    tested = []
    for fold in range(5):
        s0, s1 = cc.split(R, fold, 0), cc.split(R, fold, 1)
        assert sum(map(len, s0)) == len(set.union(*s0)) == R.run_id.nunique()
        assert s0[3] == s1[3] and s0[2] == s1[2] and s0[1] != s1[1]
        tested += sorted(s0[3])
    assert sorted(tested) == sorted(R.run_id.unique())


def test_measured_runs_weigh_the_same_for_the_tables_as_for_the_sequences():
    base = {"y": np.array([-1, 0]), "pos": np.array([-1, 0]), "nxt": np.array([-1, 0]), "tech": np.array([0, 1])}
    w = cc.targets([{**base, "kind": "campaign"}, {**base, "kind": "aug"}])["w"]
    assert w.tolist() == [5, 5, 1, 1]            # flow40_diag_alt.train: 5 for a campaign, 1 for an augmented run


def test_same_number_of_settings_for_every_family():
    assert {len(v) for v in cc.GRID.values()} == {3}
    assert {m.rsplit("_", 1)[0] for m in cc.MODELS} == set(cc.GRID)
    assert len(cc.MODELS) == 2 * len(cc.GRID)


def test_both_outputs_give_a_probability_over_the_flows():
    n = 5
    hier = cc.log_flow("hier", {"pos": np.zeros((n, len(AL.POS))), "nxt": np.zeros((n, len(AL.NEXT)))})
    flat = cc.log_flow("flat", {"y": np.zeros((n, AL.NF))})
    assert np.allclose(np.exp(hier).sum(1), 1) and np.allclose(np.exp(flat).sum(1), 1)


def test_order_rule_uses_only_the_flows_that_fit():
    p = AL.FPATH[-1]
    lt = np.full((3 * len(p), AL.NT), -9.0)
    for i, t in enumerate(np.repeat([AL.TIDX[x] for x in p], 3)):
        lt[i, t] = 9.0
    P = np.exp(cc.prefix_rule([lt]))
    assert np.allclose(P[-1][AL.COMPAT[p]].sum(), 1, atol=1e-3)


def test_holm_and_paired_difference():
    assert np.allclose(cc.holm([0.01, 0.04, 0.03]), [0.03, 0.06, 0.06])
    a, b = {i: 0.5 + 0.01 * (i % 3) for i in range(30)}, {i: 0.4 for i in range(30)}
    d = cc.paired(a, b)
    assert d["ci"][0] > 0.09 and d["p"] < 0.01
    assert cc.paired(a, a)["p"] == 1.0
    with pytest.raises(SystemExit):
        cc.paired(a, {0: 1.0})


@pytest.mark.parametrize("fam", ["tcn", "rf", "xgb", "lgbm", "minirocket"])
def test_end_to_end_on_a_small_table(fam, tmp_path, monkeypatch):
    pytest.importorskip({"xgb": "xgboost", "lgbm": "lightgbm", "minirocket": "aeon"}.get(fam, "sklearn"))
    monkeypatch.setattr(cc, "ROUNDS", 8)
    monkeypatch.setitem(cc.GRID, fam, cc.GRID[fam][:2])
    window_table().to_csv(tmp_path / "w.csv", index=False)
    argv = ["x", "--windows", str(tmp_path / "w.csv"), "--out", str(tmp_path / "o"), "--models", f"{fam}_hier,{fam}_flat",
            "--folds", "0", "--seeds", "1", "--aug", "2", "--device", "cpu"]
    monkeypatch.setattr(sys, "argv", argv)
    cc.main()
    with pytest.raises(SystemExit, match="unfinished"):
        cc.report(str(tmp_path / "o"))                       # one cell is not a finished comparison
    cc.report(str(tmp_path / "o"), n_cells=1)
    import json
    r = json.loads((tmp_path / "o" / "report.json").read_text())
    assert f"{fam}_hier" in r["models"] and r["models"][f"{fam}_hier"]["late"] > 0.1     # chance is 0.025
