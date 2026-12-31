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
