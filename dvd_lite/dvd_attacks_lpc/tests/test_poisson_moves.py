"""PoissonMoves (mtd/live_parts.py): moves at rate rho also when rho changes every window (2026-12-28 fix, F1)."""
import random
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mtd"))
from live_parts import PoissonMoves  # noqa: E402


def count_moves(rhos, seed, dt=1.0):
    """the runner's per-window order: update() then due()"""
    pm = PoissonMoves(random.Random(seed))
    n = 0
    for i, r in enumerate(rhos):
        t = i * dt
        pm.update("m", r, t)
        n += len(pm.due(t))
    return n


def test_constant_rho_rate():
    T, rho = 600, 0.05
    c = [count_moves([rho] * T, s) for s in range(400)]
    assert abs(np.mean(c) - rho * T) < 0.05 * rho * T


def test_rho_changing_every_window_still_moves_at_rate():
    """the PPO case: rho jitters every window; the old redraw rule gave 0 moves"""
    T = 600
    rng = np.random.default_rng(0)
    c = []
    for s in range(400):
        rhos = list(0.04 + 0.01 * rng.random(T))          # 0.04..0.05, different every window
        c.append(count_moves(rhos, s))
    expected = 0.045 * T
    assert abs(np.mean(c) - expected) < 0.06 * expected
    assert np.var(c) > 0.5 * expected                      # Poisson-like spread, not a fixed schedule


def test_alternating_rates_integrate():
    T = 600
    rhos = [0.02 if i % 2 else 0.08 for i in range(T)]
    c = [count_moves(rhos, s) for s in range(400)]
    expected = 0.05 * T
    assert abs(np.mean(c) - expected) < 0.06 * expected


def test_off_forgets_schedule_and_on_redraws():
    pm = PoissonMoves(random.Random(1))
    pm.update("m", 0.1, 0.0)
    assert "m" in pm.next
    pm.update("m", 0.0, 1.0)
    assert "m" not in pm.next and "m" not in pm.rho
    pm.update("m", 0.1, 2.0)
    assert pm.next["m"] > 2.0


def test_rescale_keeps_remaining_wait_proportional():
    pm = PoissonMoves(random.Random(2))
    pm.update("m", 0.1, 0.0)
    wait = pm.next["m"]
    pm.update("m", 0.2, 0.0)
    assert abs(pm.next["m"] - wait / 2) < 1e-12


def test_move_times_do_not_depend_on_the_other_mechanisms():
    import stage_run

    def times(defence, mech):
        clock = stage_run.move_clocks(stage_run.DEFENCES[defence], 7011)[mech]
        return [t for t in range(600) if clock.due(float(t))]

    for mech, alone in (("ip_shuffle", "address"), ("mav_port_hop", "ports"), ("web_port_hop", "ports_decoys")):
        assert times(alone, mech) == times("all", mech) and times(alone, mech)


def test_defence_clock_stops_with_the_attackers():
    """Pauses of 2 s after every 10 s of attack: as many moves as in the same attack time without pauses"""
    from tifs.metrics.progress import attack_clock
    rate, attack_s, counts = 1 / 20, 40_000, []
    for with_pauses in (False, True):
        clock, pauses, wall, n = PoissonMoves(random.Random(3)), [], 0.0, 0
        clock.update("m", rate, 0.0)
        while attack_clock(wall, pauses) < attack_s:
            wall += 1.0
            n += len(clock.due(attack_clock(wall, pauses)))
            if with_pauses and wall % 12 == 0:
                pauses[:] = [[wall, 2.0 * (wall // 12)]]
        counts.append(n)
    assert abs(counts[0] - counts[1]) <= 2
