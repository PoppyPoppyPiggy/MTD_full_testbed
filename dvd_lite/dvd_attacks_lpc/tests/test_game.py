"""tifs/game.py: the defender's optimal commitment against games with a known solution."""
import numpy as np
import pytest

from tifs.game import exploitability, optimal_commitment, worst_case


def test_matching_pennies():
    P = [[[1, 0], [0, 1]]]                      # one type; defences x behaviours
    g = optimal_commitment(P, [1.0])
    assert g["value"] == pytest.approx(0.5) and g["mix"] == pytest.approx([0.5, 0.5])
    assert exploitability(P, [1.0], 0) == pytest.approx(0.5)


def test_dominant_defence_is_played_alone():
    P = [[[.9, .8], [.3, .2], [.5, .6]]]
    g = optimal_commitment(P, [1.0])
    assert g["mix"] == pytest.approx([0, 1, 0]) and g["value"] == pytest.approx(.3)
    assert exploitability(P, [1.0], 1) == pytest.approx(0)


def test_resource_limit_is_kept():
    P, cost = [[[1.0], [0.0]]], [[0.0], [1.0]]
    g = optimal_commitment(P, [1.0], cost, [0.25])
    assert g["mix"] == pytest.approx([.75, .25]) and g["value"] == pytest.approx(.75)
    assert not optimal_commitment(P, [1.0], [[2.0], [1.0]], [0.5])["feasible"]


def test_no_mix_on_a_grid_does_better():
    rng = np.random.default_rng(3)
    for _ in range(5):
        P, prior = rng.random((2, 3, 3)), np.array([.3, .7])
        v = optimal_commitment(P, prior)["value"]
        for x in rng.dirichlet(np.ones(3), 2000):
            assert prior @ np.einsum("d,kda->ka", x, P).max(axis=1) >= v - 1e-9
        assert all(worst_case(P, prior, d) >= v - 1e-9 for d in range(3))


def test_unmeasured_cell_is_refused():
    with pytest.raises(ValueError):
        optimal_commitment([[[1.0, np.nan]]], [1.0])
