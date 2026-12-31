"""§40: the physical-budget wrapper replaces the normalisation by the sum of maxima with per-resource budgets."""
import sys
import types
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import phys_budget as pb  # noqa: E402

RES = ["cc_cpu_s", "c2_bytes_s", "legit_unavail", "fc_param_writes_per_min"]
PHYS = {"budgets": {"cc_cpu_s": 0.333, "c2_bytes_s": 43000.0, "legit_unavail": 0.002, "fc_param_writes_per_min": 0.0}}


def fake_mm():
    class TraceEnv:
        def __init__(self, U):
            self.scale = np.maximum(U.max(1).sum(0), 1e-9)        # the registered rule (sum of maxima)

        def use(self, u_raw):
            return u_raw / self.scale
    return types.SimpleNamespace(RESOURCES=RES, TraceEnv=TraceEnv)


def test_scale_is_the_physical_budget():
    mm = fake_mm()
    pb.install(mm, PHYS)
    U = np.array([[[0.03, 150.0, 0.035, 0.0]], [[0.02, 200.0, 0.0, 0.0]]])
    env = mm.TraceEnv(U)
    assert np.allclose(env.scale, [0.333, 43000.0, 0.002, 1e-9])
    assert np.allclose(env.scale_registered, [0.05, 350.0, 0.035, 1e-9])
    # mean use <= budget  <=>  normalised use <= 1.0, per resource and independently
    u = env.use(np.array([0.30, 40000.0, 0.0019, 0.0]))
    assert (u <= 1.0).all()
    assert env.use(np.array([0.0, 0.0, 0.0021, 0.0]))[2] > 1.0


def test_factor_scales_every_budget():
    v = pb.vector(RES, dict(PHYS, factor=0.5))
    assert np.allclose(v[:3], [0.1665, 21500.0, 0.001])


def test_missing_budget_and_budget_arg_refused():
    with pytest.raises(SystemExit):
        pb.vector(RES, {"budgets": {"cc_cpu_s": 1.0}})
    with pytest.raises(SystemExit):
        pb.check_budgets_arg(["--budgets", "0.5"])
    pb.check_budgets_arg(["--budgets", "1.0"])
