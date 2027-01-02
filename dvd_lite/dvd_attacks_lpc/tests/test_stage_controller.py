"""The live controller must see and decide what the simulator's environment does (mtd/stage_controller.py)."""
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "tools")]
import fit_stage_sim as F  # noqa: E402
import stage_controller as SC  # noqa: E402
from tifs import stage_agents as G  # noqa: E402
from tifs.stage_sim import MOVERS  # noqa: E402

FIT = F.load(ROOT / "docs/evidence/campaign_b_sim", range(18))


@pytest.mark.parametrize("arm", ["constant", "cti_stage", "ppo_cti", "ppo_nocti"])
def test_same_observation_as_the_simulator(arm):
    """the controller decides; the same moves go to the simulator; both observations stay equal for a whole flight"""
    env = G.TimingEnv(FIT, 1, 7, flight_s=440, cti=arm != "ppo_nocti")
    o = env.reset(np.full(1, .001))
    s, raw, n_moves = env.sim, [env.x[0].copy()], 0
    step = s.step
    s.step = lambda p, u: (lambda r: (raw.append(r[0][0].copy()), r)[1])(step(p, u))
    ctl = SC.StageController(arm, seed=3, pool=lambda: getattr(s, "decoy_n", np.zeros(1))[0])
    seen = []
    obs = ctl.obs
    ctl.obs = lambda: (seen.append(obs()), seen[-1])[1]
    for k in range(env.steps):
        before = set(ctl.used)
        for t in range(0 if k == 0 else 5 * k - 4, 5 * k + 1):
            r = ctl.step(raw[t], float(t))
        assert r["decided"]
        np.testing.assert_allclose(seen[-1], o, atol=1e-5)
        go = [m for m in ctl.used - before] + SC.StageMoves(ctl).due(0)
        p = np.array([[float(m in go) for m in MOVERS]])
        for m in go:
            ctl.record_move(m, float(5 * k))
        n_moves += len(go)
        o, _, moved = env.step(p, np.array([r["u"]["mav_decoy"] * 8]))
        assert moved.sum() == len(go)
    assert len(seen) == env.steps and n_moves > 0 and ctl.sim.n_moves[0, 0] <= G.IP_MAX


def test_a_decision_moves_once():
    ctl = SC.StageController("ip_check", seed=0, onset_s=30.0)
    x, moves = np.zeros(24), []
    for t in range(1, 200):
        before = set(ctl.used)
        ctl.step(x, float(t))
        for m in list(ctl.used - before) + SC.StageMoves(ctl).due(t):
            ctl.record_move(m, t)
            moves.append((t, m))
    assert [m for _, m in moves] == ["ip_shuffle"] * 2
    assert 100 <= moves[0][0] <= 105 and 140 <= moves[1][0] <= 145


def test_a_skipped_window_keeps_the_clock():
    ctl = SC.StageController("ppo_cti", seed=0)
    assert ctl.step(np.zeros(24), 1.0)["decided"] and not ctl.step(np.zeros(24), 3.0)["decided"]
    assert ctl.step(np.zeros(24), 9.0)["decided"] and not ctl.step(np.zeros(24), 10.0)["decided"]
