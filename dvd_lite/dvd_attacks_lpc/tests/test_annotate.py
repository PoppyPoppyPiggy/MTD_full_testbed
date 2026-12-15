import numpy as np

from tifs.plotting import annotate as A


def test_inflection_of_logistic_curve():
    x = np.linspace(-6, 6, 61)
    y = 1 / (1 + np.exp(-x))
    idx = A.inflections(x, y, smooth=1)
    assert len(idx) == 1 and abs(x[idx[0]]) <= 0.4


def test_no_inflection_in_noise_free_line():
    x = np.arange(20.0)
    assert A.inflections(x, 2 * x + 1) == []


def test_knee_of_saturating_curve():
    x = np.arange(1, 6.0)
    y = np.array([0.1, 0.6, 0.85, 0.9, 0.92])
    # normalised distances to the chord: 0.36, 0.415, 0.226 -> the knee is the third point
    assert A.knee(x, y) == 2


def test_p_stars_and_ci():
    assert [A.p_stars(p) for p in (0.0005, 0.005, 0.03, 0.2)] == ["***", "**", "*", "n.s."]
    mu, hw = A.ci95([1.0, 2.0, 3.0])
    assert mu == 2.0 and 2.4 < hw < 2.5
