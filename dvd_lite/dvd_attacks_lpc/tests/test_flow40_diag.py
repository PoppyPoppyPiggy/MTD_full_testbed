import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "cti"), str(ROOT)]
torch = pytest.importorskip("torch")
DA = pytest.importorskip("flow40_diag_analyze")
AL = pytest.importorskip("flow40_diag_alt")


def test_debiased_ce_near_zero_for_calibrated():
    rng = np.random.default_rng(0)
    n, k = 20000, 5
    P = rng.dirichlet(np.ones(k) * 0.7, n)
    y = np.array([rng.choice(k, p=p) for p in P])
    plug, deb = DA.debiased_ce(P, y)
    assert deb <= plug
    assert deb < 0.02


def test_earliness_extremes():
    P = np.array([[0.9, 0.1], [0.2, 0.8], [0.6, 0.4], [0.3, 0.7]])
    y = np.array([1, 1, 0, 0])
    run = np.array(["a", "a", "b", "b"])
    e = DA.earliness(P, y, run)
    assert e["0.0"]["earliness"] == pytest.approx(0.5)      # first window of each run
    assert e["1.01"]["earliness"] == pytest.approx(1.0)     # last window
    assert e["1.01"]["acc"] == pytest.approx(0.5)


def test_flow_from_hier_sums_to_one_and_follows_position():
    nf = len(AL.FPATH)
    lp = np.full((1, len(AL.POS)), -20.0)
    ln = np.full((1, len(AL.NEXT)), -20.0)
    path = AL.FPATH[0]
    lp[0, AL.PID[path]] = 20.0          # the full path of flow 0 has been seen
    ln[0, AL.NID["END"]] = 20.0
    P = AL.flow_from_hier(lp, ln)
    assert P.shape == (1, nf)
    assert P.sum() == pytest.approx(1.0, abs=1e-5)
    same = [i for i, q in enumerate(AL.FPATH) if q == path]
    assert P[0, same].sum() > 0.99


def test_min_seg_keeps_short_segments():
    import augment_flows
    assert augment_flows.MIN_SEG == 3      # default unchanged for the existing pipelines
