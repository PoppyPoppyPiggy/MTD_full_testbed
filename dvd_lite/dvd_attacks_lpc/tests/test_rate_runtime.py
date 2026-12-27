"""Testbed controller (mtd/rate_runtime.py) against the simulator: same observation, same decision epochs, same
rates and intensities for the same state."""
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "tests")]

import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402
import rate_runtime as rr  # noqa: E402
from test_rate_policy import rate_env  # noqa: E402


@pytest.mark.parametrize("static", ["continuous", "levels"])
def test_controller_matches_the_simulator(tmp_path, static):
    env = rate_env(static=static, decision="event", tick_s=5)
    B = np.full(len(mm.RESOURCES), 1.0)
    net, _, _ = rp.train_rate(env, B, iters=2, eps_per_iter=2)
    rr.export_rate_policy(env, net, tmp_path / "pol")
    c = rr.RateController.load(tmp_path / "pol")
    pol = rp.rate_policy(net, True)
    o = env.reset(env.all_runs[0])
    c.reset(env.ctx)
    done = False
    while not done:
        c.now = float(env._w[env.t])
        assert np.allclose(c.obs(env._X[env.t]), o, atol=1e-6)
        d0, c0 = env.n_decisions, c.n_decisions
        a_env = pol(o, env, None)
        a_c = rp.rate_policy(c.net, True)(c.obs(env._X[env.t]), c, None)
        assert (env.n_decisions - d0) == (c.n_decisions - c0)
        assert np.allclose(a_env["rho"], a_c["rho"]) and np.allclose(a_env.get("u", []), a_c.get("u", []))
        o, _, _, done, _ = env.step(a_env)
        c.t += 1
        c.lv, c.rho, c.us = env.lv.copy(), env.rho.copy(), env.us.copy()   # the time-sharing draw differs by design
        c.moves = {i: list(v) for i, v in env.moves.items()}


def test_controller_runs_the_baselines(tmp_path):
    env = rate_env(static="continuous", decision="event", tick_s=5)
    net, _, _ = rp.train_rate(env, np.full(len(mm.RESOURCES), 1.0), iters=1, eps_per_iter=1)
    rr.export_rate_policy(env, net, tmp_path / "pol")
    c = rr.RateController.load(tmp_path / "pol")
    c.reset("ground")
    u = np.zeros(mm.M); u[mm.MECHS.index("rate_limit")] = 0.6
    for pol in (rp.constant_rate_policy([0.02] * len(c.mov), u), rp.myopic_rate_policy(1.0, u)):
        c.reset("ground")
        for t in range(6):
            s = c.step(env._X[min(t, len(env._X) - 1)], float(t), pol)
        assert set(s["rho"]) == {mm.MECHS[i] for i in c.mov} and "rate_limit" in s["u"]
