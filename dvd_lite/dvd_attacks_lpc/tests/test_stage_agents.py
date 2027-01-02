"""tifs/stage_agents.py: the environment's limits and the likelihood of moves"""
import sys
from pathlib import Path

import numpy as np
import pytest

torch = pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import fit_stage_sim as F  # noqa: E402
from tifs import stage_agents as G  # noqa: E402

fit = F.load(ROOT / "docs/evidence/campaign_b_sim", list(range(6)))


def test_ip_moves_are_limited_and_reward_is_the_score():
    env = G.TimingEnv(fit, 24, 1, flight_s=420)
    env.reset(G.prices(24))
    total = 0
    for _ in range(env.steps):
        _, r, _ = env.step(np.full((24, 3), .3), np.full(24, 8))
        total = total + r / G.SCALE
    res = env.result()
    assert res["ip"].max() == G.IP_MAX
    # the reward sums the loss in whole seconds: depth and change count from the end of their second
    assert np.abs(total - (res["U"] - 1)).max() < .01


def test_no_cti_arm_sees_no_cti():
    env = G.TimingEnv(fit, 8, 1, cti=False)
    assert not env.obs()[:, :23 + 33].any()


@pytest.mark.parametrize("kind", ["ppo_cti", "ppo_discrete"])
def test_forbidden_ip_move_never_happens(kind):
    torch.manual_seed(0)
    env = G.TimingEnv(fit, 64, 1)
    net = G.Net(kind, env.dim, env.hidden()[1].shape[1])
    c, _ = net.ctx(torch.as_tensor(env.obs())[None])
    no = torch.zeros(64)
    for _ in range(50):
        a, m, _ = net.sample(c[0], no)
        assert not m[:, 0].any() and torch.isfinite(net.logp(c[0], no, a)[0]).all()


def test_move_likelihood_is_that_of_the_moves_that_happened():
    net = G.Net("ppo_cti", 65, 12, memory=False)
    c = torch.zeros(1, 65)
    p, k = net.dist(c, torch.ones(1))
    a = torch.tensor([[1., 0., 0., 3.]])
    want = p[0, 0].log() + (1 - p[0, 1]).log() + (1 - p[0, 2]).log() + k.log_prob(torch.tensor([3]))[0]
    assert torch.isclose(net.logp(c, torch.ones(1), a)[0][0], want)
    assert torch.isclose(p[0, 0], torch.tensor(1 - np.exp(-5 / 300)).float(), atol=2e-3)


def test_training_runs():
    for f in (lambda: G.train("ppo_cti", fit, 0, 1, 8), lambda: G.train("a2c", fit, 0, 1, 8), lambda: G.train_dqn(fit, 0, 1, 8)):
        net, hist = f()
        assert len(hist) == 1 and np.isfinite(hist[0]).all()


def test_linked_policy_follows_the_stage_and_pairs_the_session_cut():
    net = G.Net("ppo_cti", 10, 4, m=7, link=True)
    c, ok = torch.zeros(4000, net.dim_ctx), torch.ones(4000)
    with torch.no_grad():
        for k, want in ((0, 1 / 300), (4, 1 / 300 * 10 ** float(net.gain[4, 3]))):      # benign, reading: session cut
            net.phase[-1].weight.zero_(), net.phase[-1].bias.fill_(-50.), net.phase[-1].bias.data[k:k + 1].fill_(50.)
            p = net.dist(c, ok)[0]
            assert np.isclose(float(-torch.log(1 - p[0, 3]) / G.DT), want, rtol=.05)
        net.pi[-1].bias[-1], net.pi[-1].bias[1] = 50., 0.
        a, m, _ = net.sample(c, ok)
        assert bool((m[m[:, 1] > .5][:, 3] > .5).all()) and .9 < float(m[:, 1].mean()) <= 1
        lp, _ = net.logp(c, ok, a)
        wrong = a.clone()
        wrong[:, 3] = 0.
        assert bool((lp - net.logp(c, ok, wrong)[0])[m[:, 1] > .5].min() > 10)
