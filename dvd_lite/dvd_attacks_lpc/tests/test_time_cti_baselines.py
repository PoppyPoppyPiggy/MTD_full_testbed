"""tools/time_cti_baselines.py: runs end to end with a tiny n, output schema, same-input pipeline equivalence.
Run with the GPU venv: /home/user/tifs/.venv_gpu/bin/python -m pytest tests/test_time_cti_baselines.py"""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT), str(ROOT / "cti")]
import time_cti_baselines as TB  # noqa: E402

if not (Path(TB.MODEL_DIR) / "tcn_hier.pt").exists():
    pytest.skip("deployed model dir not present", allow_module_level=True)


@pytest.fixture(scope="module")
def T():
    return TB.Timed(TB.MODEL_DIR, threads=1)


@pytest.fixture(scope="module")
def stream(T):
    return TB.load_stream(base=T.tcn.base, synthetic=True, n_rows=40)[0]


def test_gru_pipeline_matches_architecture(T, stream):
    assert T.params()["gru_hier"] != T.params()["tcn_hier"]
    assert T.gru.m.enc.__class__.__name__ == "GRUEnc" and T.tcn.m.enc.__class__.__name__ == "TCN"
    pt, ps, pn = T.gru_hier(stream[:10])
    assert abs(sum(ps.values()) - 1) < 1e-3 and set(ps) == set(T.tcn.cols_ps)


def test_gru_step_equals_full_reencode(T, stream):
    with torch.no_grad():
        full = T.gru.m(torch.as_tensor(T.gru.features(stream[:12])[None]))["pos"][0, -1]
    T.h = None
    for L in (1, 2, 3, 7, 12):                            # gaps are advanced off the clock by gru_prepare
        T.gru_prepare(stream[:L])
        o = T.gru_step(stream[:L])
        T.h, T.h_len = T.h_next, L
    assert np.allclose(o["pos"][0, -1].numpy(), full.numpy(), atol=1e-5)


def test_prefix_lengths_even():
    L = TB.prefix_lengths(2000, 619)
    assert len(L) == 2000 and min(L) == 1 and max(L) == 619
    c = np.bincount(L)[1:]
    assert c.min() >= 3 and c.max() <= 4
    assert TB.prefix_lengths(100, 619)[:2] == [1, 7] and len(TB.prefix_lengths(100, 619)) == 100


def test_ngram_uniform_over_consistent(T, stream):
    p = T.ngram_prefix(stream[:20])
    assert abs(p.sum() - 1) < 1e-6 and T.decode_ms >= 0
    nz = p[p > 1e-6]
    assert np.allclose(nz, nz[0])


def test_cli_tiny(tmp_path):
    out = tmp_path / "t.json"
    TB.main(["--out", str(out), "--n", "6", "--warmup", "2", "--max-len", "5", "--synthetic", "--s41-runs", ""])
    d = json.loads(out.read_text())
    for m in TB.MODELS + ("ngram_decode_only",):
        s = d["ms"][m]
        assert s["n"] == 6 and s["median"] > 0 and s["p99"] <= s["max"]
    assert d["device"] == "cpu" and d["threads"] == 1 and d["prefix_len"]["max"] == 5
    assert d["torch_threads_used"] == 1 and d["inputs"]["source"] == "synthetic"
    assert d["tcn_vs_closed_loop"]["closed_loop_tcn_ms"] == TB.S41_REF
    assert len(d["loadavg_start"]) == 3 and d["params"]["ngram_prefix"] == 0
