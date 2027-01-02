"""tifs/stage_sim.py: the places of the services, the attacker's knowledge and the clock, on made-up durations."""
import numpy as np
import pytest

from tifs.stage_sim import PATHS, StageSim, World, Fit
from tifs.taxonomy import TECHNIQUES


def fit(works=1.0):
    dur = {"full": [40.0], "ports": [8.0], "address": [6.0], "probe": [3.0], "probe_all": [6.0], "wait": [1.0], "lag": [0.0]}
    for t in TECHNIQUES:
        dur.update({(t, "real"): [15.0], (t, "decoy"): [15.0], (t, "gone"): [3.0], (t, "failed"): [15.0]})
    phases = ["benign", "full", "ports", "address", "probe", "wait", "dwell", "done", *TECHNIQUES]
    return Fit({k: np.array(v) for k, v in dur.items()}, {t: works for t in TECHNIQUES}, np.arange(len(phases))[:, None].astype(float),
               {p: [(i, 1)] for i, p in enumerate(phases)}, ["phase"])


def play(p, u, n=60, seed=1, **kw):
    s = StageSim(fit(), n, seed, **kw)
    s.reset()
    while not s.done:
        s.step(np.tile(np.asarray(p, float), (n, 1)), np.full(n, u))
    return s


def test_places_after_moves():
    w = World(np.random.default_rng(0))
    assert w.finds("mav", (0, 0)) == "real"
    w.set_decoys(0.5)
    assert w.n == 4 and all(w.finds("mav", (0, d)) == "decoy" for d in w.decoys)
    w.now = 10.0
    w.move("mav_port_hop", 0.5)
    first = w.port["mav"]
    assert w.finds("mav", (0, 0)) == "real"                       # the old place stays open for the overlap
    w.now = 20.0
    assert w.finds("mav", (0, 0)) == "decoy" and w.finds("mav", (0, first)) == "real"
    w.move("mav_port_hop", 0.5)
    w.now = 30.0
    assert w.finds("mav", (0, first)) == "decoy"                  # one move ago: now a decoy
    w.move("ip_shuffle")
    w.now = 40.0
    assert w.finds("mav", (0, w.port["mav"])) == "gone" and w.finds("mav", (w.ip, w.port["mav"])) == "real"


def test_no_mtd_reaches_every_goal():
    s = play([0, 0, 0], 0.0)
    assert all(s.rec[i]["depth"][-1][1] == len(PATHS[s.path_id[i]]) for i in range(s.n))


def test_moves_with_decoys_delay_more_than_either():
    P = {k: play(p, u, n=240).progress().mean() for k, (p, u) in
         {"none": ([0, 0, 0], 0), "ports": ([0, 1 / 30, 0], 0), "decoys": ([0, 0, 0], .5), "both": ([0, 1 / 30, 0], .5)}.items()}
    assert P["decoys"] == pytest.approx(P["none"], abs=0.03)      # the published port is still the real one
    assert P["both"] < P["ports"] - 0.02 and P["both"] < P["decoys"] - 0.05


def test_moves_keep_their_spacing_and_same_seed_same_result():
    s = play([1, 1, 1], 0.0, min_gap_s=5.0)
    assert s.n_moves.max() <= 320 / 5
    assert np.array_equal(play([0, .05, .02], .5).progress(), play([0, .05, .02], .5).progress())


def test_connection_survives_moves_unless_they_cut():
    for cut, up in ((False, True), (True, False)):
        w = World(np.random.default_rng(0), cut)
        w.now = 10.0
        w.move("mav_port_hop", 0.5)
        w.now = 12.0
        assert w.connected(5.0)                                   # both places are open during the overlap
        w.now = 20.0
        assert w.connected(5.0) is up and w.connected(15.0)       # opened after the move: not affected
    w = World(np.random.default_rng(0))
    for t in (10.0, 20.0):
        w.now = t
        assert w.connected(5.0)
        w.move("ip_shuffle")
    assert not w.connected(5.0)                                   # as built, the second address move removes the first address


def test_persistent_attacker_and_operator():
    kw = dict(attacker="persist", operator_s=30.0, attack_s=300)
    for cut in (False, True):                                     # no moves: taken again every time, and never for ever
        s = play((0, 0, 0), 0, cut=cut, **kw)
        for r, p in zip(s.rec, s.path_id):
            if PATHS[p][-1] in ("waypoint_inject", "mode_inject"):
                assert len(r["lost"]) >= 3
            if PATHS[p][-1] == "flight_termination" and r["lost"]:
                assert len(r["lost"]) == 1 and np.isinf(r["lost"][0][1])
    keep = {c: play((0, .05, 0), 0, cut=c, **kw).mission_kept().mean() for c in (False, True)}
    assert keep[True] > keep[False] + .05                         # port moves alone help only when they end connections


def test_once_taken_moves_change_nothing_for_the_old_attacker():
    s = play((0, 0, 0), 0)
    assert all(len(r["lost"]) <= 1 for r in s.rec)
    assert np.allclose(s.mission_kept(), [1 - max(0, 300 - (r["changed"] - a)) / 300 if r["changed"] is not None else 1
                                           for r, a in zip(s.rec, s.start)])


def test_wide_set_ends_connections_and_gives_the_vehicle_back():
    w = World(np.random.default_rng(0), wide=True)
    w.now = 10.0
    w.move("mav_session_reset")
    assert not w.connected(5.0) and w.connected(11.0) and w.finds("mav", (0, 0)) == "real"
    w.now = 30.0
    w.move("mav_port_hop", 0.5)
    w.move("mav_session_reset")
    w.now = 32.0
    assert w.connected(11.0)                                      # the old port is open until 33.2 s ...
    w.now = 34.0
    assert not w.connected(11.0) and not w.connected(32.5)        # ... and what came in through it goes too
    kw = dict(attacker="persist", operator_s=np.inf, wide=True)
    none = play([0] * 7, 0, **kw)
    fresh = play([0, 0, 0, 0, 0, .05, 0], 0, **kw)                   # the stored mission is written again about every 20 s
    both = play([0, .05, 0, .05, 0, .05, 0], 0.5, **kw)
    # alone it helps little: the open connection takes the vehicle again at once
    assert none.mission_kept().mean() < fresh.mission_kept().mean() < both.mission_kept().mean() - .1
    dead = [i for i, p in enumerate(fresh.path_id) if PATHS[p][-1] == "flight_termination"]
    assert all(np.isinf(fresh.rec[i]["lost"][0][1]) for i in dead)
    rot = play([0, 0, 0, 0, .2, 0, 0], 0, **kw)
    web = [i for i, p in enumerate(rot.path_id) if "cc_bruteforce" in PATHS[p]]
    assert all(not rot.rec[i]["lost"] for i in web)


def test_wide_set_unused_changes_nothing():
    a, b = (play(p, 0.5, wide=w) for p, w in (((.02, .02, .02), False), ([0] * 7, True)))
    c = play((0, 0, 0), 0.5)
    assert np.array_equal(b.progress(), c.progress()) and not np.array_equal(a.progress(), c.progress())


def test_new_wifi_key_stops_a_stolen_key_only():
    s = play([0] * 6 + [1], 0, n=96, attacker="persist", operator_s=30.0, wide=True)
    r = play([0] * 7, 0, n=96, attacker="persist", operator_s=30.0, wide=True)
    key = np.array([e == "key" for e in s.entry])
    assert key.mean() == .5 and (s.progress()[key] == 0).all() and np.array_equal(s.progress()[~key], r.progress()[~key])
