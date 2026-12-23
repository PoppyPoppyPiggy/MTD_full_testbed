"""Hybrid (mode + period) action and event-triggered decisions (mtd/hybrid_ppo.py).  Synthetic traces; no testbed;
training only as a few-iteration smoke."""
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "tests")]

import hybrid_ppo as hp  # noqa: E402
import multi_mtd_ppo as mm  # noqa: E402
from test_sim_fidelity import SC2, make_env, make_pred, on, timing_for  # noqa: E402

IX = {m: i for i, m in enumerate(mm.MECHS)}
M, L = len(mm.MECHS), len(mm.LEVELS)


def base_env(path=SC2, recon=(3.0, 8.0), profile="A1", use=0.0):
    env = make_env(path, use=use)
    env.timing = timing_for(env)
    rid = str(env.all_runs[0]["run_id"].iloc[0])
    env.timing["recon"] = {rid: list(recon)}
    env.profile, env.breach_rule = profile, "last_step"
    return env


def hyb(env, **kw):
    return hp.HybridEnv.wrap(env, **kw)


def br(env, pol, reps=3):
    return mm.evaluate(env, pol, reps=reps)["breach"]


def test_wrap_needs_the_timing_model():
    with pytest.raises(SystemExit):
        hp.HybridEnv.wrap(make_env(SC2))


def test_level_vectors_give_the_registered_result():
    for lv in (on("mav_port_hop"), on("mav_port_hop", "web_port_hop"), on("rate_limit"), np.zeros(M, dtype=int)):
        e0 = base_env()
        e1 = hyb(base_env())
        assert br(e0, mm.static_policy(lv)) == br(e1, mm.static_policy(lv))


def test_static_resource_use_matches_at_measured_levels():
    e0, e1 = base_env(use=0.1), hyb(base_env(use=0.1))
    for lv in (on("mav_port_hop", level=1), on("mav_port_hop", "rate_limit", level=3)):
        a = mm.evaluate(e0, mm.static_policy(lv), reps=1)["resource_use"]
        b = mm.evaluate(e1, mm.static_policy(lv), reps=1)["resource_use"]
        # only the switch-on move adds use in the hybrid model (slope 0 with flat costs)
        assert a == pytest.approx(b)


def test_period_interpolation_in_move_rate():
    env = base_env()
    for c in mm.CONTEXTS:
        env.U[c][IX["mav_port_hop"], 1:, 0] = [1.0, 2.0, 5.0]       # at 120 s, 70 s, 20 s
    h = hyb(env)
    h.reset(h.all_runs[0])
    i = IX["mav_port_hop"]
    assert h._use_at(i, 120.0)[0] == pytest.approx(1.0)
    assert h._use_at(i, 20.0)[0] == pytest.approx(5.0)
    r = (1 / 45 - 1 / 70) / (1 / 20 - 1 / 70)
    assert h._use_at(i, 45.0)[0] == pytest.approx(2.0 + r * 3.0)


def test_move_now_after_recon_makes_the_first_attempt_stale():
    # recon sight at t=8 (a = 1); mavlink_fingerprint from window 8; hop on since t=0 with period 120 s and phase
    # u ~ U(0,1): the periodic schedule alone rarely moves in the few windows after the sight
    path = ["recon_scan", "mavlink_fingerprint", "mode_inject"]
    env = hyb(base_env(path, recon=(3.0, 7.0)), decision="tick", tick_s=1)

    def periodic(o, e, rng):
        return e.from_levels(on("mav_port_hop", level=1)) if e.t == 0 else e.hold()

    def move_after_recon(o, e, rng):
        a = periodic(o, e, rng)
        if e.t == 7:                                      # CTI saw the recon end: move now (acts on window 8)
            a["mode"][e.hyb.index(IX["mav_port_hop"])] = hp.SET
            a["P"][e.hyb.index(IX["mav_port_hop"])] = 120.0
        return a
    assert br(env, periodic, reps=20) > 0.5
    assert br(env, move_after_recon, reps=20) == 0.0


def test_a_move_cannot_stop_the_retry_after_a_rescan():
    # A2: the step fails at first contact (stale), the re-scan relearns the port and retries at once
    path = ["recon_scan", "mavlink_fingerprint", "mode_inject"]
    env = hyb(base_env(path, recon=(3.0, 7.0), profile="A2"))
    env.retries = 2

    def move_after_recon(o, e, rng):
        a = e.from_levels(on("mav_port_hop", level=1)) if e.t == 0 else e.hold()
        if e.t == 7:
            a["mode"][0 if e.hyb[0] == IX["mav_port_hop"] else 1] = hp.SET
            a["P"][:] = 120.0
        return a
    assert br(env, move_after_recon, reps=10) == 1.0     # retry gap (1 - a) * recon = 0: it always wins the race


def test_mask_blocks_moving_mechanisms_in_flight():
    env = base_env()
    for i in range(M):
        env.gap["flight"][IX["mav_port_hop"], 1:] = 6.0          # C2 gap >= FS_GCS_TIMEOUT
    env._masks = {"flight": env.mask(True), "ground": env.mask(False)}
    h = hyb(env)
    h.reset(h.all_runs[0])
    assert not h.allowed_on(IX["mav_port_hop"])
    _, mmk = hp._masks(h)
    assert not bool(mmk[h.hyb.index(IX["mav_port_hop"]), hp.SET])
    h.step({"lv": np.zeros(M, dtype=int), "mode": np.full(len(h.hyb), hp.SET), "P": np.full(len(h.hyb), 30.0)})
    assert h.P[IX["mav_port_hop"]] is None


def test_event_decisions_need_a_confirmed_change():
    env = base_env()
    pred = make_pred(SC2)
    h = hyb(env, decision="event", tick_s=100, confirm=2, p_conf=0.5)
    h.reset(h.all_runs[0])
    due = []
    o = h._obs()
    while True:
        due.append(h.decision_due(o))
        o, *_, done, _ = h.step(h.hold())
        if done:
            break
    # synthetic CTI has only pt_ columns (no stage / next technique): the only decision is the first window
    assert due[0] and not any(due[1:])
    assert len(pred)                                    # fixture sanity


def test_event_decision_fires_on_a_held_next_technique_change():
    env = base_env()
    h = hyb(env, decision="event", tick_s=100, confirm=2, p_conf=0.5)
    h.n_pt, h.n_ps, h.n_pn = 1, 0, 2                    # layout: [pt, pn_a, pn_b]
    h.reset(h.all_runs[0])
    seq = [[0.9, 0.9, 0.1], [0.9, 0.2, 0.8], [0.9, 0.9, 0.1], [0.9, 0.2, 0.8], [0.9, 0.2, 0.8], [0.9, 0.2, 0.8]]
    out = []
    for v in seq:
        out.append(h.decision_due(np.array(v)))
        h.t += 1
    # first window decides; single-window flips (noise) do not; a change held for 2 windows does
    assert out == [True, False, False, False, True, False]


def test_obs_dim_and_layout():
    h = hyb(base_env())
    o = h.reset(h.all_runs[0])
    assert o.shape == (h.obs_dim,)


def test_flipit_and_hybrid_policy_run_and_train_smoke():
    h = hyb(base_env(), decision="event", tick_s=5)
    B = np.full(len(mm.RESOURCES), 1.0)
    P, ev = hp.best_flipit(h, B, np.zeros(M, dtype=int), reps=1, grid=[20.0, 60.0], passes=1)
    assert len(P) == len(h.hyb) and "breach" in ev
    net, hist, lam = hp.train_hybrid(h, B, iters=2, eps_per_iter=2)
    assert len(hist) == 2 and np.isfinite(hist[-1]["breach"])
    for greedy in (True, False):
        r = mm.evaluate(h, hp.hybrid_policy(net, greedy), reps=1)
        assert 0.0 <= r["breach"] <= 1.0


def test_gae_smdp_discounts_by_epoch_length():
    adv, ret = hp.gae_smdp(np.array([0.0, -1.0]), np.array([0.0, 0.0, 0.0]), np.array([False, True]),
                           np.array([10, 1]), gamma=0.9, lam=1.0)
    assert ret[0] == pytest.approx(0.9 ** 10 * -1.0)
