"""§42 hooks (tools/s42_hooks.py): member share 0 keeps the §40 splits; re-evaluation returns the saved network."""
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
CODE = Path("/home/user/tifs/wt_d35/dvd_lite/dvd_attacks_lpc")
PRED = Path("/home/user/tifs/runs/s31/fix1/pred_s31.csv")
sys.path[:0] = [str(REPO / "tools"), str(CODE / "mtd"), str(CODE)]
import s42_hooks as hk  # noqa: E402

need = pytest.mark.skipif(not (CODE.exists() and PRED.exists()), reason="needs wt_d35 and the s31 pred file")


def ids(runs):
    return [str(g["run_id"].iloc[0]) for g in runs]


def ns(o_split, o_mix=None):
    return types.SimpleNamespace(split_runs=o_split, build_mix=o_mix or (lambda *a: None))


@need
def test_drop_keeps_the_registered_splits():
    import multi_mtd_ppo as mm
    runs, _ = mm.complete_runs(pd.read_csv(PRED))
    out = lambda rs: [r for r in ids(rs) if r not in mem]      # noqa: E731
    mem = {str(g["run_id"].iloc[0]) for g in runs if str(g["attacker_type"].iloc[0]) == "member_active"}
    assert mem and len(mem) < len(runs)
    tr, te = mm.split_runs(runs, seed=0)                       # TraceEnv.__init__
    tr2, va = mm.split_runs(tr, test_frac=0.2, seed=1)         # main, --val-frac 0.2
    m = ns(mm.split_runs)
    hk.install_drop(m, ["member_active"])
    trf, tef = m.split_runs(runs, seed=0)
    trf2, vaf = m.split_runs(trf, test_frac=0.2, seed=1)
    assert ids(tef) == out(te) and ids(trf) == out(tr)
    assert ids(trf2) == out(tr2) and ids(vaf) == out(va)
    assert not mem & set(ids(trf + tef + vaf))
    # a pred filtered BEFORE the split would not give the §40 outsider runs (the reason for the hook)
    f_tr, f_te = mm.split_runs([g for g in runs if str(g["run_id"].iloc[0]) not in mem], seed=0)
    assert ids(f_te) != out(te) or ids(mm.split_runs(f_tr, test_frac=0.2, seed=1)[1]) != out(va)
    # a filtered list the hook did not return is refused
    with pytest.raises(SystemExit):
        m.split_runs(list(trf), test_frac=0.2, seed=1)


def test_drop_build_mix_sees_the_pred_without_the_dropped_type():
    seen = {}

    def o_mix(env, mix, tm, x, h_src, pred):
        seen["types"] = sorted(set(pred["attacker_type"]))
    m = ns(lambda r, *a, **k: (r, r), o_mix)
    hk.install_drop(m, ["member_active"])
    pred = pd.DataFrame({"attacker_type": ["outsider_active", "member_active"]})
    h = {}
    m.build_mix(None, [("outsider_active", 1.0, {})], None, None, h, pred)
    assert seen["types"] == ["outsider_active"] and h["s42_drop_types"]["types"] == ["member_active"]
    with pytest.raises(SystemExit):                            # the dropped type may not be in the mix
        m.build_mix(None, [("member_active", 1.0, {})], None, None, h, pred)


@need
def test_reeval_returns_the_saved_network(tmp_path):
    import torch
    import multi_mtd_ppo as mm
    sp = {k: float(i) for i, k in enumerate(mm.RESOURCES)}
    torch.save({"net": {"w": 1}, "ev": {"shadow_price": sp, "greedy": {"R": 0.9, "breach": 0.1}}, "seed": 3,
                "budget": 1.0}, tmp_path / "seed_f1.0_s3.pt")
    pd.DataFrame([{"it": 0, "breach": 0.5}, {"it": 1, "breach": 0.4}]).to_csv(tmp_path / "hist_f1.0_s3.csv",
                                                                              index=False)
    rp = types.SimpleNamespace(train_rate=None)
    hk.install_reeval(rp, tmp_path)
    net, hist, lam = rp.train_rate(None, np.full(len(mm.RESOURCES), 1.0), iters=300, seed=3, use_price=0.0)
    assert net == {"w": 1} and [h["it"] for h in hist] == [0, 1]
    assert np.allclose(lam, list(sp.values()))
    with pytest.raises(SystemExit):
        rp.train_rate(None, np.full(len(mm.RESOURCES), 1.0), seed=4)


def test_parse():
    assert hk.parse(["--drop-types", "member_active", "/x/phys_budget.py", "/code", "p", "b", "--", "--a"]) == (
        {"drop-types": "member_active"}, "/x/phys_budget.py", ["/code", "p", "b", "--", "--a"])
    with pytest.raises(SystemExit):
        hk.parse(["--bogus", "1", "/x/phys_budget.py", "/code"])
