"""LiveCTIHier (cti/live_cti_hier.py): causality (incremental == batch), export column names and transformation.
Run with the GPU venv: /home/user/tifs/.venv_gpu/bin/python -m pytest tests/test_live_cti_hier.py
Uses the trained model in ~/tifs/results/cti_live if present, otherwise a randomly initialised model."""
import pickle
import sys
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti")]
import flow40_diag_alt as AL  # noqa: E402
import live_cti_hier as LH  # noqa: E402
from flow39_data import TECHS  # noqa: E402
from tifs.flow_graph import FLOW_IDS  # noqa: E402

REAL = Path(LH.DEFAULT_DIR)


def _random_model_dir(tmp):
    base = [f"f{i}" for i in range(6)]
    torch.manual_seed(0)
    m = AL.Model(len(base), "hier", "tcn")
    torch.save(m.state_dict(), tmp / "tcn_hier.pt")
    rng = np.random.default_rng(0)
    Pc = rng.dirichlet(np.ones(len(FLOW_IDS)), 200)
    meta = {"base": base, "scaler_mu": np.zeros(len(base)), "scaler_sd": np.ones(len(base)), "T_flow": 1.2,
            "T_tech": 0.8, "T_next": 1.1, "Pc": Pc, "yc": rng.integers(0, len(FLOW_IDS), 200), "TECHS": list(TECHS),
            "FLOW_IDS": list(FLOW_IDS), "NEXT": list(AL.NEXT), "POS": [list(p) for p in AL.POS],
            "model_kwargs": {"d_in": len(base), "kind": "hier", "enc": "tcn"}}
    (tmp / "tcn_hier_meta.pkl").write_bytes(pickle.dumps(meta))
    return tmp


@pytest.fixture(scope="module", params=["random", "trained"])
def live(request, tmp_path_factory):
    if request.param == "trained":
        if not (REAL / "tcn_hier.pt").exists():
            pytest.skip("no trained model")
        return LH.LiveCTIHier(str(REAL))
    return LH.LiveCTIHier(str(_random_model_dir(tmp_path_factory.mktemp("m"))))


def _rows(live, T=40, seed=1):
    rng = np.random.default_rng(seed)
    rows = [{c: float(rng.poisson(5)) for c in live.base} for _ in range(T)]
    for r in rows[T // 2:]:                     # a burst in the second half
        r[live.base[0]] *= 20
    rows[min(3, T - 1)].pop(live.base[1])       # a missing key is filled with 0, as in the old LiveCTI
    rows[min(4, T - 1)]["extra_col"] = 7.0      # unknown Featurizer keys are ignored
    return rows


def test_columns(live):
    pt, ps, pn = live.infer(_rows(live, 5))
    assert list(pt) == ["pt_" + t for t in TECHS]
    assert list(ps) == ["ps_" + f for f in FLOW_IDS] + ["ps_none"]
    assert list(pn) == ["pn_" + t for t in TECHS[1:]] + ["pn_END", "pn_none"]
    assert len(pt) == 11 and len(ps) == 41 and len(pn) == 12
    assert abs(sum(pt.values()) - 1) < 1e-3
    assert abs(sum(ps.values()) - 1) < 1e-3 and abs(sum(pn.values()) - 1) < 1e-3
    assert ps["ps_none"] == pn["pn_none"]


def test_incremental_equals_batch(live):
    rows = _rows(live)
    B = live.infer_batch(rows)
    for t in range(len(rows)):
        pt, ps, pn = live.infer(rows[:t + 1])
        got = np.array([(pt | ps | pn)[c] for c in live.columns])
        assert np.abs(got - B.iloc[t].to_numpy()).max() < 2e-5, t


def test_future_does_not_leak(live):
    rows = _rows(live)
    a = live.infer_batch(rows[:25]).to_numpy()
    changed = [dict(r) for r in rows]
    for r in changed[25:]:
        for c in live.base:
            r[c] = 1e4
    b = live.infer_batch(changed).to_numpy()[:25]
    assert np.abs(a - b).max() < 2e-5


def test_no_attack_prob_matches_export():
    import export_ppo_pred as EX
    pb = np.random.default_rng(3).uniform(0.3, 1.0, 50)
    assert np.array_equal(LH.no_attack_prob(pb), EX.no_attack_prob(pb))


def test_recal_matches_recal_top(live):
    import flow39_models as fm
    import flow40_diag_analyze as DA
    P = fm.softmax(np.random.default_rng(4).normal(size=(30, len(FLOW_IDS))) * 3)
    assert np.allclose(live._recal(P), DA.recal_top(live.meta["Pc"], live.meta["yc"], P, "isotonic"))
