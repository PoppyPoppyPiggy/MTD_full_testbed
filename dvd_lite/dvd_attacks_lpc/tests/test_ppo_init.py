"""--ppo-init constant (training diagnostic): the start point reproduces the constant baseline exactly, and the
report carries the representability check (z_stats) of the trained policy."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "tests" / "fixtures" / "cli_smoke"


def _find(d, key):
    if isinstance(d, dict):
        if key in d:
            return d
        for v in d.values():
            r = _find(v, key)
            if r is not None:
                return r
    if isinstance(d, list):
        for v in d:
            r = _find(v, key)
            if r is not None:
                return r
    return None


def test_init_point_equals_constant_baseline(tmp_path):
    cmd = [sys.executable, str(ROOT / "mtd" / "multi_mtd_ppo.py"), "--pred", str(FX / "pred.csv"),
           "--effect", str(FX / "eff.json"), "--resources", str(FX / "res.json"), "--timing-model", str(FX / "tm2.json"),
           "--stop-rule", "first_contact", "--budgets", "0.5", "--seeds", "1", "--iters", "1", "--eval-reps", "2",
           "--action-space", "rate", "--exclude", "fc_stream_div", "--ppo-init", "constant", "--out", str(tmp_path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    rep = json.loads((tmp_path / "multi_mtd_ppo_report.json").read_text())
    const = rep["baselines"]["constant_rate_f0.5"]["constant_rate"]["R"]
    ev = _find(rep["ppo"], "init_greedy")
    assert ev is not None and abs(ev["init_greedy"]["R"] - const) < 1e-9
    assert set(ev["z_stats"]) and all(0 <= s["share_ge_1"] <= 1 for s in ev["z_stats"].values())


def test_clipped_logprob_is_a_distribution():
    import numpy as np
    import torch
    sys.path.insert(0, str(ROOT / "mtd"))
    import rate_policy as rp
    d = torch.distributions.Normal(torch.tensor([0.7]), torch.tensor([0.5]))
    p0 = rp._lp_z(d, torch.tensor([0.0]), "clipped").exp().item()
    p1 = rp._lp_z(d, torch.tensor([1.0]), "clipped").exp().item()
    zs = torch.linspace(1e-4, 1 - 1e-4, 4001)
    inner = float(np.trapezoid(rp._lp_z(d, zs.unsqueeze(-1), "clipped").exp().squeeze(-1).numpy(), zs.numpy()))
    assert abs(p0 + p1 + inner - 1.0) < 1e-3 and p1 > 0.25        # the upper bound holds real mass
