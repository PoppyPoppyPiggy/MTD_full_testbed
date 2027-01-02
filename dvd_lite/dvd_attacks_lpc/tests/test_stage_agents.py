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



def test_trained_rate_follows_gain_minus_cost():
    """the one-decision problem: a move that saves `gain` s and costs `cost` s; best rate = ref x exp((gain - cost) / tau)"""
    G0, tau, ref = G.DT, 2.0, .02
    for gain, cost in ((3.0, 1.0), (1.0, 3.0)):
        z = torch.zeros(1, requires_grad=True)
        opt = torch.optim.Adam([z], .02)
        for _ in range(1500):
            k = ref * torch.exp(z)
            loss = (k * (cost - gain) + tau * (k * torch.log(k / ref) - k + ref)).sum() * G0 / ref
            opt.zero_grad(), loss.backward(), opt.step()
        assert np.isclose(z.item(), (gain - cost) / tau, atol=.02)


def test_net_score_is_in_seconds_and_kl_is_zero_at_the_reference():
    ref = [.01] * 7
    net = G.Net("ppo_cti", 10, 4, m=7, ref=ref)
    with torch.no_grad():
        net.pi[-1].weight.zero_()
        assert float(net.kl(torch.zeros(3, net.dim_ctx)).abs().max()) < 1e-6
    fit = F.load(ROOT / "docs/evidence/campaign_b_sim", list(range(18)))
    cost = [.7, 0, 0, 1, 0, 0, 2]
    env = G.TimingEnv(fit, 24, 3, cost_s=cost, attacker="persist", operator_s=30.0, wide=True)
    r = G.run(env, G.constant(1 / 60, (0, 1, 3, 6), 8))
    assert np.allclose(r["net_s"], 300 * r["R"] - env.sim.n_moves @ np.array(cost)) and r["outage_s"].max() > 0
