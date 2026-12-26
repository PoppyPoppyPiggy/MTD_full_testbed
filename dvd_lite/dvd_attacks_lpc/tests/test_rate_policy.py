"""Move-rate action (mtd/rate_policy.py): schedule, exposure, cost line, decision epochs, closed-form myopic rates.
Synthetic traces; no testbed; training only as a few-iteration smoke."""
import math
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "tests")]

import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402
from test_sim_fidelity import SC2, make_env, on, timing_for  # noqa: E402

IX = {m: i for i, m in enumerate(mm.MECHS)}
M = len(mm.MECHS)


def base_env(path=SC2, recon=(3.0, 8.0), profile="A1", use=0.0):
    env = make_env(path, use=use)
    env.timing = timing_for(env)
    env.timing["recon"] = {str(env.all_runs[0]["run_id"].iloc[0]): list(recon)}
    env.profile, env.breach_rule = profile, "last_step"
    return env


def rate_env(**kw):
    return rp.RateEnv.wrap(base_env(**{k: kw.pop(k) for k in ("path", "recon", "profile", "use") if k in kw}), **kw)


def br(env, pol, reps=3):
    return mm.evaluate(env, pol, reps=reps)["breach"]


def const(env, rho_mav=0.0, rho_web=0.0):
    r = {IX["mav_port_hop"]: rho_mav, IX["web_port_hop"]: rho_web}
    return rp.constant_rate_policy([r.get(i, 0.0) for i in env.mov], np.zeros(M, dtype=int))


def test_wrap_needs_the_timing_model():
    with pytest.raises(SystemExit):
        rp.RateEnv.wrap(make_env(SC2))


def test_periodic_schedule_with_level_vectors_reproduces_the_registered_model():
    for lv in (on("mav_port_hop"), on("mav_port_hop", level=1), on("rate_limit"), np.zeros(M, dtype=int)):
        assert br(base_env(), mm.static_policy(lv)) == br(rate_env(schedule="periodic"), mm.static_policy(lv))


def test_poisson_moves_have_the_right_rate():
    env = rate_env(path=["recon_scan"] * 1, recon=(3.0, 4.0), rho_max=1.0)
    rho, n, T = 0.2, 0, 0
    for rep in range(200):
        env.rng.seed(rep)
        o = env.reset(env.all_runs[0])
        pol = const(env, rho_mav=rho)
        done = False
        while not done:
            o, *_, done, _ = env.step(pol(o, env, None))
        n += len(env.moves[IX["mav_port_hop"]])
        T += env.horizon
    assert n / T == pytest.approx(rho, rel=0.1)


def test_cost_line_is_linear_in_the_move_rate_through_the_measured_levels():
    env = base_env()
    for c in mm.CONTEXTS:
        env.U[c][IX["mav_port_hop"], 1:, 0] = [1.0, 2.0, 5.0]       # at 1/120, 1/70, 1/20 per s
    h = rp.RateEnv.wrap(env)
    h.reset(h.all_runs[0])
    i = IX["mav_port_hop"]
    assert h._use_at(i, 1 / 120)[0] == pytest.approx(1.0)
    assert h._use_at(i, 1 / 20)[0] == pytest.approx(5.0)
    w = (1 / 45 - 1 / 70) / (1 / 20 - 1 / 70)
    assert h._use_at(i, 1 / 45)[0] == pytest.approx(2.0 + 3.0 * w)


def test_session_retry_cannot_be_blocked_by_any_rate():
    # A2, a = 1: the re-scan sees the port in force and retries after 0 s; no rate stops a session technique
    env = rate_env(profile="A2", rho_max=10.0)
    env.retries = 2
    assert br(env, const(env, rho_mav=10.0), reps=10) == 1.0


def test_exposure_lets_a_sustained_rate_stop_a_connection_heavy_technique():
    path = ["cc_bruteforce", "mission_extract"]
    env = rate_env(path=path, recon=(0.0, 0.0), profile="A2", rho_max=1.0)
    env.retries, env.breach_rule = 2, "all_steps"           # the web step itself decides
    env.timing["moving"] = {"web_port_hop": ("web",)}
    env.mov = [IX["web_port_hop"]]
    env.stat = [i for i in range(M) if i not in env.mov]
    # cc_bruteforce runs 5 windows: P(no move during a retry) = exp(-rho * 5)
    low = br(env, rp.constant_rate_policy([0.01], np.zeros(M, dtype=int)), reps=30)
    high = br(env, rp.constant_rate_policy([1.0], np.zeros(M, dtype=int)), reps=30)
    assert high < low and high <= 0.1
    env.exposure_techs = set()                                     # without exposure the retry always wins
    assert br(env, rp.constant_rate_policy([1.0], np.zeros(M, dtype=int)), reps=10) == 1.0


def test_myopic_rates_match_the_closed_form():
    env = rate_env(rho_max=1.0)
    env.reset(env.all_runs[0])
    i = IX["mav_port_hop"]
    for c in mm.CONTEXTS:                                          # cost only on mav_port_hop, slope 1 per unit rate
        env._Um[c][:, :, :] = 0.0
        env._Um[c][i, :, 0] = env._rate
    env.scale[:] = 1.0
    b, g, S, d, mu = 0.6, 12.5, 36.8, 0.16, 2.0
    rho = rp.myopic_rates(env, {"mode_inject": b}, mu, g=g, S=S, d=d)
    expect = min(1.0, max(0.0, math.log(b * g * (S + d) / mu) / g))
    assert rho[env.mov.index(i)] == pytest.approx(expect, rel=1e-4)
    assert rp.myopic_rates(env, {"mode_inject": 1e-6}, mu)[env.mov.index(i)] == 0.0     # below the threshold: off
    hi = rp.myopic_rates(env, {"mode_inject": 0.9}, mu)[env.mov.index(i)]
    assert hi >= rho[env.mov.index(i)]                                                   # monotone in the belief


def test_event_decision_fires_only_on_a_held_change():
    env = rate_env(decision="event", tick_s=100, confirm=2, p_conf=0.5)
    env.n_pt, env.n_ps, env.n_pn = 1, 0, 2
    env.reset(env.all_runs[0])
    seq = [[0.9, 0.9, 0.1], [0.9, 0.2, 0.8], [0.9, 0.9, 0.1], [0.9, 0.2, 0.8], [0.9, 0.2, 0.8], [0.9, 0.2, 0.8]]
    out = []
    for v in seq:
        out.append(env.decision_due(np.array(v)))
        env.t += 1
    assert out == [True, False, False, False, True, False]


def test_gae_smdp_discounts_by_epoch_length():
    adv, ret = rp.gae_smdp(np.array([0.0, -1.0]), np.array([0.0, 0.0, 0.0]), np.array([False, True]),
                           np.array([10, 1]), gamma=0.9, lam=1.0)
    assert ret[0] == pytest.approx(0.9 ** 10 * -1.0)


def test_baselines_and_training_smoke():
    env = rate_env(decision="event", tick_s=5)
    B = np.full(len(mm.RESOURCES), 1.0)
    rho, ev, lv = rp.best_constant_rate(env, B, np.zeros(M, dtype=int), reps=1, grid=[0.0, 0.05], passes=1)
    assert len(rho) == len(env.mov) and "breach" in ev and len(lv) == M
    mu, _ = rp.best_myopic(env, B, np.zeros(M, dtype=int), reps=1, mus=[0.1, 10.0])
    assert mu in (0.1, 10.0)
    net, hist, lam = rp.train_rate(env, B, iters=2, eps_per_iter=2)
    assert len(hist) == 2 and np.isfinite(hist[-1]["breach"])
    for greedy in (True, False):
        assert 0.0 <= br(env, rp.rate_policy(net, greedy), reps=1) <= 1.0


def test_constant_rate_search_meets_a_binding_budget_exactly():
    """§22 C2: a coarse grid jumps over the feasible boundary; the fine search finds a feasible interior rate"""
    env = rate_env(rho_max=1.0)
    for c in env.U:                                               # use grows with the level, so with the rate
        for j in range(len(mm.LEVELS)):
            env.U[c][:, j, :] = 0.05 * j
    env.scale[:] = 1.0                                            # use in absolute units
    B = np.full(len(mm.RESOURCES), 0.8)                           # rate 1.0 uses 1.64: infeasible; 0.4 uses 0.71
    h = env.mov.index(IX["mav_port_hop"])
    kw = dict(reps=3, grid=[0.0, 1.0], passes=1, tune_static=False)
    r_grid, _, _ = rp.best_constant_rate(env, B, np.zeros(M, dtype=int), fine=False, **kw)
    r_fine, ev, _ = rp.best_constant_rate(env, B, np.zeros(M, dtype=int), **kw)
    assert r_grid[h] == 0.0                                       # grid: 1.0 infeasible, so off (breach 1)
    assert 0.0 < r_fine[h] < 1.0 and ev["feasible_all"] and ev["breach"] < 1.0


def test_myopic_price_search_meets_a_binding_budget():
    """§22 C4: the 13-point mu grid jumped to a mu that turns every mechanism off; the fine search finds the
    smallest feasible mu, so the rates use the budget"""
    env = rate_env(rho_max=1.0)
    for c in env.U:
        for j in range(len(mm.LEVELS)):
            env.U[c][:, j, :] = 0.05 * j
    env.scale[:] = 1.0
    B = np.full(len(mm.RESOURCES), 0.8)
    mu_g, ev_g = rp.best_myopic(env, B, np.zeros(M, dtype=int), reps=3, mus=[1e-3, 1e3], fine=False)
    mu_f, ev_f = rp.best_myopic(env, B, np.zeros(M, dtype=int), reps=3, mus=[1e-3, 1e3])
    assert mu_g == 1e3 and ev_g["breach"] == 1.0                  # grid: 1e-3 infeasible, 1e3 = everything off
    assert ev_f["feasible_all"] and ev_f["breach"] < 1.0 and mu_f < mu_g


def test_continuous_static_intensity_time_shares_between_measured_levels():
    env = rate_env(static="continuous")
    i = IX["rate_limit"]
    h = env.cont.index(i)
    env.reset(env.all_runs[0])
    u = np.zeros(len(env.cont)); u[h] = 0.25                       # between levels 0 (0.0) and 1 (0.5): p = 0.5
    seen = []
    for t in range(200):
        env.t = t
        seen.append(env._dither(i, 0.25))
    assert set(seen) <= {0, 1} and 0.35 < np.mean(seen) < 0.65
    assert env._dither(i, 1.0) == len(mm.LEVELS) - 1 and env._dither(i, 0.0) == 0


def test_continuous_mode_trains_and_constant_baseline_tunes_intensities():
    env = rate_env(static="continuous", decision="event", tick_s=5)
    B = np.full(len(mm.RESOURCES), 1.0)
    rho, ev, u = rp.best_constant_rate(env, B, np.zeros(M, dtype=int), reps=1, grid=[0.0, 0.05], passes=1)
    assert u.dtype.kind == "f" and "breach" in ev
    mu, _ = rp.best_myopic(env, B, u, reps=1, mus=[0.1, 10.0], fine=False)
    net, hist, lam = rp.train_rate(env, B, iters=2, eps_per_iter=2)
    assert net.n_stat == 0 and net.n_mov == len(env.mov) + len(env.cont)
    pol = rp.rate_policy(net, True)
    mm.evaluate(env, pol, reps=1)
