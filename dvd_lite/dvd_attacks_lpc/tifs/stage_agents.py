"""Policies for tifs/stage_sim.py: when to move what (EVAL_CRITERIA §45).

  TimingEnv     n flights, one decision every 5 s, observation = classifier output now and averaged over 5/20/60 s,
                own recent moves, decoys, IP moves left, and the price of a move
  rules         constant, periodic, cti_threshold: functions (env) -> (p_move[n, movers], decoys[n])
  Net + train   on-policy learners: "a2c", "ppo_discrete" (one mechanism or hold, 0/4/8 decoys), "ppo_rate" (the earlier
                Gaussian move rate, at most one move per 20 s), "ppo_cti" (this work); and train_dqn
This work ("ppo_cti"): the policy sets a move intensity per mechanism and learns from the likelihood of the moves that
really happened (point process, p = 1 - exp(-rate x 5 s)); a recurrent state remembers the course of the classifier's
output; an auxiliary output learns the attacker's phase; the critic sees the true phase in training only (asymmetric
actor-critic, Pinto et al. 2018).
Net score (§48, TimingEnv(cost_s=...)): everything in seconds of the mission.  reward = -(seconds off the own mission) -
(seconds of link outage the move costs, measured), no weights and no prices.  Net(ref=rates): intensity = ref x exp(z), and
training subtracts tau x KL(intensity | ref) (relative entropy of two Poisson processes per decision).  The best intensity of
that problem is ref x exp((gain - cost) / tau) with gain = the seconds a move saves from here on: the first-order condition of
min over rate of  rate (cost - gain) + tau (rate log(rate/ref) - rate + ref).
"""
import json
import math
import os
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from torch.distributions import Categorical, Normal

from .hop import HOP_OVERLAP_S
from .stage_sim import MOVERS, PATHS, StageSim

KEY_MAX = 2                                           # Wi-Fi key changes per flight, provisional until the link gap is measured (§47)
DT, IP_MAX = int(os.environ.get("TIFS_STAGE_DT", 5)), 2   # s per decision (§48: 1, the classifier's own rate); IP moves per flight (outage budget, §45)
PRICES = (.001, .003, .01, .03)
WORLD = json.loads(os.environ.get("TIFS_STAGE_WORLD", "{}"))   # StageSim options for every environment: attacker, cut, operator_s
SCALE = 10.0                                          # reward units; the score itself lies in [0, 1]
PHASES = ("benign", "scan", "dwell_scan", "dwell", "read", "act", "retry")


def phase_id(p):
    if p == "benign":
        return 0
    if p in ("full", "ports", "address"):
        return 1
    if p == "dwell|full":
        return 2
    if p.startswith("dwell"):
        return 3
    if p in ("mavlink_fingerprint", "param_extract", "mission_extract"):
        return 4
    return 6 if p in ("wait", "probe", "done") else 5


class TimingEnv:
    m = len(MOVERS)                                   # number of moving mechanisms; 7 with wide=True

    def __init__(self, fit, n, seed, flight_s=900, cti=True, ip_max=IP_MAX, key_max=KEY_MAX, off=(), cost_s=None, **world):
        self.cost_s = None if cost_s is None else np.asarray(cost_s, float)
        self.ip_max, self.key_max = ip_max, key_max
        self.sim = StageSim(fit, n, seed, flight_s=flight_s,
                            min_gap_s=max(DT, math.ceil(HOP_OVERLAP_S)),      # clients must have left the old place first
                            **{**WORLD, **world})
        self.n, self.cti_on, self.flight_s, self.m = n, cti, flight_s, len(self.sim.movers)
        self.off = [k for k in off if k < self.m]     # mechanisms that may not act
        self.steps = self.sim.flight_s // DT
        self.dim = self.reset(np.full(n, .01)).shape[1]

    def reset(self, price):
        self.price = np.asarray(price, np.float32)
        self.x = self.sim.reset(np.arange(self.n) // len(PRICES) % len(PATHS))
        x = self.x[:, :11]
        self.avg = [x.copy() for _ in range(3)]
        self.last = np.full((self.n, self.m), -1e3)
        return self.obs()

    def ip_left(self):
        return self.ip_max - self.sim.n_moves[:, 0]

    def key_left(self):
        return self.key_max - self.sim.n_moves[:, 6]

    def obs(self):
        s = self.sim
        cti = np.concatenate([self.x[:, :23], *self.avg], 1) * (1.0 if self.cti_on else 0.0)
        own = np.stack([*np.exp(-(s.t - self.last.T) / 30.0), *np.exp(-(s.t - self.last.T) / 120.0),
                        getattr(s, "decoy_n", np.zeros(self.n)) / 8.0, np.minimum(self.ip_left() / IP_MAX, 1),
                        (np.log10(self.price) + 2.25) / .75, *([np.minimum(self.key_left() / KEY_MAX, 1)] if self.m > 3 else [])], 1)
        return np.concatenate([cti, own], 1).astype(np.float32)

    def hidden(self):
        """what only the simulator knows: phase, share of the path done, vehicle changed, attack still ahead"""
        s = self.sim
        ph = np.array([phase_id(p) for p in s.phase])
        return ph, np.concatenate([np.eye(len(PHASES), dtype=np.float32)[ph], s.depth[:, None], s.changed[:, None],
                                   (s.t < s.start)[:, None], np.clip((s.start + s.attack_s - s.t) / s.attack_s, 0, 1)[:, None],
                                   np.full((self.n, 1), s.t / s.flight_s)], 1).astype(np.float32)

    def step(self, p_move, decoys):
        s, loss = self.sim, np.zeros(self.n)
        p = p_move.copy()
        p[self.ip_left() <= 0, 0] = 0.0
        if self.m > 3:
            p[self.key_left() <= 0, 6] = 0.0
        p[:, self.off] = 0.0
        u, zero = np.asarray(decoys) / 8.0, np.zeros_like(p)
        for k in range(DT):
            self.x, go = s.step(p if k == 0 else zero, u)
            if k == 0:
                moved = go
                self.last[go] = s.t
            for a, tau in zip(self.avg, (5.0, 20.0, 60.0)):
                a += (self.x[:, :11] - a) / tau
            loss += (.5 * (s.depth + s.changed) if self.cost_s is None else s.changed) * s.under_attack / s.attack_s
        r = -(loss + (self.price * moved.sum(1) if self.cost_s is None else moved @ self.cost_s / s.attack_s))
        return self.obs(), r.astype(np.float32) * SCALE, moved

    def result(self):
        P, R, m = self.sim.progress(), self.sim.mission_kept(), self.sim.n_moves
        J = .5 * (1 - P) + .5 * R
        net = {} if self.cost_s is None else {"net_s": self.sim.attack_s * R - m @ self.cost_s, "outage_s": m @ self.cost_s}
        return {**net, "P": P, "R": R, "J": J, "moves": m.sum(1), "ip": m[:, 0], "U": J - self.price * m.sum(1),
                "decoys": self.sim.decoy_s / self.sim.t}


def prices(n):
    return np.tile(PRICES, n // len(PRICES) + 1)[:n]


def run(env, act, price=None):
    o = env.reset(prices(env.n) if price is None else np.full(env.n, price))
    act.start(env) if hasattr(act, "start") else None
    for _ in range(env.steps):
        o, _, _ = env.step(*act(env, o))
    return env.result()


# ---- rules

def constant(rate, mech, decoys):
    """a move of `mech` with a constant Poisson rate (one for all, or one each)"""
    def act(env, o):
        p = np.zeros((env.n, env.m))
        p[:, list(mech)] = 1 - np.exp(-np.asarray(rate) * DT)
        return p, np.full(env.n, decoys)
    return act


def periodic(period, mech, decoys):
    """a move of `mech` every `period` s, first one at a random time"""
    class Act:
        def start(self, env):
            self.at = np.random.default_rng(5).integers(0, max(1, period // DT), env.n)

        def __call__(self, env, o):
            p = np.zeros((env.n, env.m))
            p[np.ix_((env.sim.t // DT - self.at) % (period // DT) == 0, list(mech))] = 1.0
            return p, np.full(env.n, decoys)
    return Act()


def cti_threshold(col, avg, th, above, prob, gap, mech, decoys):
    """moves with probability `prob` while a CTI value is beyond a threshold and the last move is `gap` s ago"""
    def act(env, o):
        v = env.x[:, col] if avg is None else env.avg[avg][:, col]
        hit = ((v > th) if above else (v < th)) & (env.sim.t - env.last[:, list(mech)].max(1) >= gap)
        p = np.zeros((env.n, env.m))
        p[np.ix_(hit, list(mech))] = prob
        return p, np.full(env.n, decoys)
    return act


def cti_stage(scan, attack, decoys, scan_mech=(1,), attack_mech=(0,)):
    """two CTI thresholds: the MAVLink port moves when a scan shows, the address when an attack step shows;
    each is (column, average, threshold, above, gap)"""
    def act(env, o):
        p = np.zeros((env.n, env.m))
        for mechs, (col, avg, th, above, gap) in ((scan_mech, scan), (attack_mech, attack)):
            v = env.x[:, col] if avg is None else env.avg[avg][:, col]
            for mech in mechs:
                p[:, mech] = np.maximum(p[:, mech], ((v > th) if above else (v < th)) & (env.sim.t - env.last[:, mech] >= gap))
        return p, np.full(env.n, decoys)
    return act


# ---- networks

def mlp(i, h, o, last=1.0):
    net = nn.Sequential(nn.Linear(i, h), nn.Tanh(), nn.Linear(h, h), nn.Tanh(), nn.Linear(h, o))
    for m in net:
        if isinstance(m, nn.Linear):
            nn.init.orthogonal_(m.weight, 2 ** .5)
            nn.init.zeros_(m.bias)
    with torch.no_grad():
        net[-1].weight *= last / 2 ** .5
    return net


RATE_CAP = 1 / 20                                     # the earlier policy: at most one move per 20 s
DISCRETE = [(m, d) for m in (None, 0, 1, 2) for d in (0, 4, 8)]


class Net(nn.Module):
    """obs [T, N, D] -> action distribution; kind as in the module docstring"""

    def __init__(self, kind, dim, hid_dim, h=64, memory=None, asym=None, aux=None, m=3, ref=None):
        super().__init__()
        ours = kind == "ppo_cti"
        self.m, self.ref = m, ref
        self.kind, self.memory = kind, ours if memory is None else memory
        self.asym, self.aux = ours if asym is None else asym, ours if aux is None else aux
        self.args = dict(kind=kind, dim=dim, hid_dim=hid_dim, h=h, memory=self.memory, asym=self.asym, aux=self.aux, m=m, ref=ref)
        self.dim_ctx = dim
        if self.memory:
            self.inp, self.gru = nn.Linear(dim, h), nn.GRU(h, h)
            self.dim_ctx = dim + h
        out = {"ppo_cti": m + 9, "ppo_rate": 4}.get(kind, len(DISCRETE))
        self.pi = mlp(self.dim_ctx, h, out, .01)
        with torch.no_grad():                         # everyone starts near one move per 300 s of each kind
            if ours:
                self.pi[-1].bias[:m] = torch.log(torch.tensor(ref).clamp(min=1e-4)) if ref else math.log(1 / 300)
            elif kind == "ppo_rate":
                self.pi[-1].bias[:3] = math.log(1 / 14)
            else:
                self.pi[-1].bias[:3] = math.log(60 / 3)
        self.v = mlp(self.dim_ctx + (hid_dim if self.asym else 0), h, 1)
        self.phase = mlp(self.dim_ctx, h, len(PHASES)) if self.aux else None
        self.logstd = nn.Parameter(torch.full((4,), math.log(.5)))

    def ctx(self, o, state=None):
        if not self.memory:
            return o, None
        y, state = self.gru(torch.tanh(self.inp(o)), state)
        return torch.cat([o, y], -1), state

    def value(self, c, hid):
        return self.v(torch.cat([c, hid], -1) if self.asym else c)[..., 0]

    def rate(self, z):
        return torch.exp(z[..., :self.m].clamp(-9, math.log(1.0)))

    def kl(self, c):
        """relative entropy to the reference rates over one decision, summed over the mechanisms"""
        ref = torch.tensor(self.ref)
        on = ref > 0                                  # 0 = this mechanism is not used
        k, ref = self.rate(self.pi(c))[..., on], ref[on]
        return ((k * torch.log(k / ref) - k + ref) * DT).sum(-1)

    def dist(self, c, ip_ok):
        z = self.pi(c)
        if self.kind == "ppo_cti":
            rate = self.rate(z)
            p = (1 - torch.exp(-rate * DT)).clamp(1e-6, 1 - 1e-6)
            if self.ref:
                p = p * (torch.tensor(self.ref) > 0)
            return p * torch.stack([ip_ok] + [torch.ones_like(ip_ok)] * (self.m - 1), -1), Categorical(logits=z[..., self.m:])
        if self.kind == "ppo_rate":
            return Normal(z, self.logstd.exp())
        ban = torch.tensor([m == 0 for m, _ in DISCRETE])
        return Categorical(logits=z.masked_fill(ban & (ip_ok[..., None] < .5), -1e9))

    def sample(self, c, ip_ok, greedy=False):
        """action tensor (float) [.., A] and what the environment needs"""
        d = self.dist(c, ip_ok)
        if self.kind == "ppo_cti":
            p, k = d
            m = (torch.rand_like(p) < p).float()      # the move intensity is itself random at use, greedy or not
            n = k.probs.argmax(-1) if greedy else k.sample()
            return torch.cat([m, n[..., None].float()], -1), m, n
        if self.kind == "ppo_rate":
            a = d.mean if greedy else d.sample()
            s = torch.sigmoid(a)
            return a, 1 - torch.exp(-RATE_CAP * s[..., :3] * DT), torch.round(s[..., 3] * 8)
        a = d.probs.argmax(-1) if greedy else d.sample()
        return a[..., None].float(), *discrete_env(a)

    def logp(self, c, ip_ok, a):
        d = self.dist(c, ip_ok)
        if self.kind == "ppo_cti":
            p, k = d
            q = p.clamp(1e-6, 1 - 1e-6)
            m = a[..., :self.m]
            live = (p > 0).float()
            lp = ((m * q.log() + (1 - m) * (1 - q).log()) * live).sum(-1) + k.log_prob(a[..., self.m])
            ent = -((q * q.log() + (1 - q) * (1 - q).log()) * live).sum(-1) + k.entropy()
            return lp, ent
        if self.kind == "ppo_rate":
            return d.log_prob(a).sum(-1), d.entropy().sum(-1)
        return d.log_prob(a[..., 0]), d.entropy()


def discrete_env(a):
    m = torch.zeros(*a.shape, 3)
    for k, (mech, _) in enumerate(DISCRETE):
        if mech is not None:
            m[a == k, mech] = 1.0
    return m, torch.tensor([d for _, d in DISCRETE])[a]


class Policy:
    """a trained network as a policy for run()"""

    def __init__(self, net, greedy=False):
        self.net, self.greedy, self.state = net, greedy, None

    def start(self, env):
        self.state = None

    @torch.no_grad()
    def __call__(self, env, o):
        ok = torch.as_tensor(env.ip_left() > 0).float()
        if isinstance(self.net, nn.Sequential):       # DQN
            m, n = discrete_env(dqn_q(self.net, torch.as_tensor(o), ok).argmax(-1))
        else:
            c, self.state = self.net.ctx(torch.as_tensor(o)[None], self.state)
            _, m, n = self.net.sample(c[0], ok, self.greedy)
        return m.numpy().astype(float), n.numpy()


def gae(r, v, gamma, lam):
    adv, last = torch.zeros_like(r), torch.zeros(r.shape[1])
    for t in reversed(range(len(r))):
        nxt = v[t + 1] if t + 1 < len(r) else torch.zeros(r.shape[1])
        last = r[t] + gamma * nxt - v[t] + gamma * lam * last
        adv[t] = last
    return adv


def train(kind, fit, seed, iters=150, n=256, cti=True, ip_max=IP_MAX, lr=3e-4, gamma=.995, lam=.95, epochs=4, ent=.003, log=None, tau_s=0.0, env_args=None, **net_args):
    torch.manual_seed(seed)
    env = TimingEnv(fit, n, 1000 + seed, cti=cti, ip_max=ip_max, **(env_args or {}))
    tau = tau_s * SCALE / env.sim.attack_s              # seconds -> reward units
    net = Net(kind, env.dim, env.hidden()[1].shape[1], **{"m": env.m, **net_args})
    opt = torch.optim.Adam(net.parameters(), lr=lr, eps=1e-5)
    T, hist = env.steps, []
    for it in range(iters):
        for g in opt.param_groups:
            g["lr"] = (lr) * (1 - it / iters)
        O, H, F, A, L, V, K, Rw = [], [], [], [], [], [], [], []
        o, state = env.reset(prices(n)), None
        for t in range(T):
            f, h = env.hidden()
            ok = torch.as_tensor(env.ip_left() > 0).float()
            ot, ht = torch.as_tensor(o), torch.as_tensor(h)
            with torch.no_grad():
                c, state = net.ctx(ot[None], state)
                a, m, k = net.sample(c[0], ok)
                L.append(net.logp(c[0], ok, a)[0])
                V.append(net.value(c[0], ht))
            o, r, moved = env.step(m.numpy().astype(float), k.numpy())
            if tau:
                with torch.no_grad():
                    r = r - tau * net.kl(c[0]).numpy()
            O.append(ot), H.append(ht), F.append(torch.as_tensor(f)), A.append(a), K.append(ok), Rw.append(torch.as_tensor(r))
        O, H, F, A, L, V, K, Rw = map(torch.stack, (O, H, F, A, L, V, K, Rw))
        adv = gae(Rw, V, gamma, lam)
        ret = adv + V
        adv_scale = adv.std()
        adv = (adv - adv.mean()) / (adv_scale + 1e-8)
        for _ in range(1 if kind == "a2c" else epochs):
            if net.memory:
                parts = [(slice(None), i) for i in torch.randperm(n).chunk(4)]
            elif kind == "a2c":
                parts = [(slice(t, t + 5), slice(None)) for t in torch.randperm(T // 5) * 5]
            else:
                flat = torch.randperm(T * n).chunk(12)
                parts = [(i // n, i % n) for i in flat]
            for i in parts:
                c, _ = net.ctx(O[i])
                lp, e = net.logp(c, K[i], A[i])
                if kind == "a2c":
                    pg = -(lp * adv[i]).mean()
                else:
                    ratio = (lp - L[i]).exp()
                    pg = -torch.min(ratio * adv[i], ratio.clamp(.8, 1.2) * adv[i]).mean()
                loss = pg + .5 * (net.value(c, H[i]) - ret[i]).pow(2).mean() - ent * e.mean() + (tau * (net.kl(c) / (adv_scale + 1e-8)).mean() if tau else 0.0)
                if net.aux:
                    loss = loss + .1 * nn.functional.cross_entropy(net.phase(c).flatten(0, -2), F[i].flatten())
                opt.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(net.parameters(), .5)
                opt.step()
        res = env.result()
        hist.append([float(res[k].mean()) for k in ("U", "J", "P", "R", "moves", "decoys")])
        if log and it % 10 == 9:
            log(it + 1, np.round(np.mean(hist[-10:], 0), 3))
    return net, hist


def dqn_q(net, o, ok):
    ban = torch.tensor([m == 0 for m, _ in DISCRETE])
    return net(o).masked_fill(ban & (ok[..., None] < .5), -1e9)


def train_dqn(fit, seed, iters=150, n=256, cti=True, ip_max=IP_MAX, lr=5e-4, gamma=.99, batch=1024, updates=1, log=None):
    """double DQN; learning rate, discount and exploration (to .02 over the first fifth) of Eghtesad et al. 2020"""
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    env = TimingEnv(fit, n, 1000 + seed, cti=cti, ip_max=ip_max)
    q, tgt = mlp(env.dim, 64, len(DISCRETE)), mlp(env.dim, 64, len(DISCRETE))
    tgt.load_state_dict(q.state_dict())
    opt, T, hist, cap = torch.optim.Adam(q.parameters(), lr=lr), env.steps, [], 400_000
    M = [torch.zeros(cap, env.dim), torch.zeros(cap, env.dim), torch.zeros(cap, dtype=torch.long), torch.zeros(cap),
         torch.zeros(cap), torch.zeros(cap)]
    size = pos = k = 0
    for it in range(iters):
        o, ok = env.reset(prices(n)), np.ones(n)
        for t in range(T):
            eps = max(.02, 1 - .98 * (it * T + t) / (.2 * iters * T))
            with torch.no_grad():
                a = dqn_q(q, torch.as_tensor(o), torch.as_tensor(ok).float()).argmax(-1)
            rnd = torch.as_tensor(rng.random(n) < eps)
            a = torch.where(rnd, torch.as_tensor(rng.integers(0, len(DISCRETE), n)), a)
            m, d = discrete_env(a)
            o2, r, _ = env.step(m.numpy().astype(float), d.numpy())
            ok = (env.ip_left() > 0).astype(float)
            idx = (pos + torch.arange(n)) % cap
            for buf, v in zip(M, (o, o2, a, r, np.full(n, float(t == T - 1)), ok)):
                buf[idx] = torch.as_tensor(v).to(buf.dtype)
            pos, size, o = (pos + n) % cap, min(cap, size + n), o2
            for _ in range(updates if size > 10_000 else 0):
                i = torch.as_tensor(rng.integers(0, size, batch))
                O, O2, A, Rw, D, K = (b[i] for b in M)
                with torch.no_grad():
                    y = Rw + gamma * (1 - D) * tgt(O2).gather(1, dqn_q(q, O2, K).argmax(-1, True))[:, 0]
                loss = nn.functional.smooth_l1_loss(q(O).gather(1, A[:, None])[:, 0], y)
                opt.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(q.parameters(), 10.0)
                opt.step()
                k += 1
                if k % 500 == 0:
                    tgt.load_state_dict(q.state_dict())
        res = env.result()
        hist.append([float(res[x].mean()) for x in ("U", "J", "P", "R", "moves", "decoys")])
        if log and it % 10 == 9:
            log(it + 1, np.round(np.mean(hist[-10:], 0), 3))
    return q, hist
