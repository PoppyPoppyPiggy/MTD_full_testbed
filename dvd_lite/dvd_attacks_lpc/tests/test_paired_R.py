"""paired-R analysis (EVAL_CRITERIA §20, 2026-12-23): Holm and the cluster-bootstrap p-value."""
import sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mtd"))
import multi_mtd_ppo as mm  # noqa: E402


def test_holm_two():
    adj = mm.holm({"a": 0.01, "b": 0.04})
    assert abs(adj["a"] - 0.02) < 1e-12 and abs(adj["b"] - 0.04) < 1e-12
    adj = mm.holm({"a": 0.03, "b": 0.02})
    assert abs(adj["b"] - 0.04) < 1e-12 and abs(adj["a"] - 0.04) < 1e-12      # monotone step-down


def test_paired_R_matches_paired_and_detects_shift():
    rng = np.random.default_rng(1)
    cl = np.repeat(np.arange(30), 20)
    b = rng.random(len(cl))
    a = b + 0.05 + rng.normal(0, 0.01, len(cl))
    out = mm.paired_R(a, b, clusters=cl)
    ref = mm.paired(a, b, clusters=cl)
    assert out["ci95_cluster"] == ref["ci95_cluster"] and out["mean_diff"] == ref["mean_diff"]
    assert "mcnemar_p" not in out and out["p_cluster"] < 0.001
    assert out["ci975_cluster"][0] <= out["ci95_cluster"][0] and out["ci975_cluster"][0] > 0
    null = mm.paired_R(b, b, clusters=cl)
    assert null["p_cluster"] == 1.0
