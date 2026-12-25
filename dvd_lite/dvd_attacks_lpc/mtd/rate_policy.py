"""Move-rate control of the endpoint-moving MTD mechanisms (2026-12-23, docs/PPO_RATE_POLICY.md).

Builds on mtd/multi_mtd_ppo.py (TraceEnv, PPO-Lagrangian): same CMDP, same resource budgets, same CTI observation.
What changes is the action.  Instead of an intensity level whose only effect is the period T = 220 - 200 l (an
unsourced design value), the policy sets a CONTINUOUS MOVE RATE rho_i in [0, rho_max] (moves per second) for every
endpoint-moving mechanism the timing model covers, jointly with the categorical levels of the static mechanisms.

Schedule.  "poisson" (default): mechanism i moves at the event times of a Poisson process of intensity rho_i(t),
simulated exactly by time-changing unit-rate exponential thresholds (common random numbers per (mechanism, move
number)), so P(a move within a gap g) = 1 - exp(-rho g).  Against an attacker that observes the defender's last move
(our re-scanning A2) an exponential defender leaves it no phase to exploit (FlipIt, van Dijk, Juels, Oprea & Rivest,
J. Cryptology 26, 2013).  "periodic": the registered random-phase periodic schedule with T = 1 / rho,
P = min(1, rho g).  On the testbed the Poisson schedule is a keyed move-time sequence with port = HMAC(key, mech | n)
for move n, so a rate change by itself does not move the port (tifs/hop.py change, not done yet).

Exposure.  A technique that keeps opening new connections (cc_bruteforce: one curl per guess,
cti/attack_lib.py) is exposed for its whole duration tau_k (its step length in the trace); a session technique
(MAVLink over one TCP session, which a hop keeps: established connections survive, mtd_internal/multi_mtd.py) is
exposed only between the sight and the connection.

Why rate and not a choice (docs/PPO_RATE_POLICY.md §3): with the breach rate as the objective, P(step blocked) =
p_1 p_r^K is convex in rho, cost is linear in rho (measured), so the optimum is bang-bang (off or rho_max) - which is
what both PPO and the fixed policy did.  With a time objective (attacker delay, resilience R) the gain
(S + d)(1 - exp(-g rho)) is concave and interior rates are optimal; given the CTI next-technique probabilities b the
myopic optimum has the closed form rho* = clip((1/g) ln(b g (S + d) / (mu c)), 0, rho_max) (myopic_rate_policy).

Baselines: best constant rate per mechanism (FlipIt-style, best_constant_rate) and the myopic closed form with its
price mu tuned to the budget on the training runs (best_myopic).  PPO is a contribution only where it beats both.
"""
from __future__ import annotations

import math

import numpy as np
import torch
import torch.nn as nn

import multi_mtd_ppo as mm
from multi_mtd_ppo import LEVELS, MECHS, RESOURCES, M, L, TraceEnv, period

MOVING_CANDIDATES = ("ip_shuffle", "mav_port_hop", "web_port_hop")
RHO_MAX = 1.0 / period(1.0)            # fastest measured level (20 s); raise with --rho-max once fast hops are measured
EXPOSURE_TECHS = ("cc_bruteforce",)
# attacker re-scan and retry times of the testbed attacker (docs/RECON_AS_IMPLEMENTED.md, closed loop 2, 281 runs)
RESCAN_S, RETRY_S = 36.8, 0.16
STAGE_WAIT_S = 12.5                    # median of the inter-stage wait U(5, 20) s (tifs/scenario_runner.py)


class RateEnv(TraceEnv):
    """TraceEnv whose endpoint-moving mechanisms take a move rate.  step() takes {"lv": levels, "rho": rates} or a
    plain level vector (baselines: level j > 0 -> rate 1 / period(LEVELS[j]))."""

    @classmethod
    def wrap(cls, env, rho_max=RHO_MAX, schedule="poisson", decision="tick", tick_s=1, confirm=2, p_conf=0.5,
             exposure_techs=EXPOSURE_TECHS, static="levels"):
        if env.timing is None:
            raise SystemExit("the rate action needs the timing model (--timing-model): moves are timing events")
        if schedule not in ("poisson", "periodic"):
            raise SystemExit(f"unknown schedule {schedule}")
        h = cls.__new__(cls)
        h.__dict__.update(env.__dict__)
        h.rho_max, h.schedule = float(rho_max), schedule
        h.decision, h.tick_s, h.confirm, h.p_conf = decision, int(tick_s), int(confirm), float(p_conf)
        h.exposure_techs = set(exposure_techs)
        moving = env.timing.get("moving", TraceEnv.ENDPOINT_MOVING)
        h.mov = [i for i, m in enumerate(MECHS) if m in MOVING_CANDIDATES and m in moving]
        h.stat = [i for i in range(M) if i not in h.mov]
        # static mechanisms: categorical levels (registered) or a continuous intensity u in [0, 1] realised by
        # time-sharing between the two measured levels around u (MTD_MECHANISM_REDESIGN §7): in each window the
        # higher level is used with probability (u - a) / (b - a), a common-random-number draw, so the effect and
        # the cost are mixtures of MEASURED settings, never an interpolation of unmeasured physics
        if static not in ("levels", "continuous"):
            raise SystemExit(f"unknown static intensity mode {static}")
        h.static_mode = static
        h.cat = list(h.stat) if static == "levels" else []
        h.cont = [] if static == "levels" else list(h.stat)
        h.obs_dim = env.obs_dim + len(h.mov)
        h._rate = np.array([1.0 / period(LEVELS[j]) for j in range(1, L)])      # measured rates, ascending
        h._Um = {c: env.U[c][:, 1:, :] for c in mm.CONTEXTS}
        h.n_pt, h.n_ps, h.n_pn = len(env.pt), len(env.ps), len(env.pn)
        return h

    # ---------------------------------------------------------------- state
    def reset(self, run=None):
        self.rho = np.zeros(M)
        self.us = np.zeros(len(self.cont))
        self.moves = {i: [] for i in self.mov}
        self._cum = {i: 0.0 for i in self.mov}
        self._thr, self._n_mv = {}, {i: 0 for i in self.mov}
        self._t_dec, self._ref, self._cand = None, None, (None, 0)
        self.n_decisions = 0
        o = super().reset(run)
        for i in self.mov:
            self._thr[i] = self._exp1(i, 0)
        self._step_len = {}
        ks = self._ks[self._lab != "benign"]
        for k in np.unique(ks[ks >= 0]):
            self._step_len[int(k)] = float((ks == k).sum())                     # windows of 1 s
        return self._obs() if o is not None else o

    def _exp1(self, i, n):
        return -math.log(1.0 - self._u(self.U_MOVE, i, n))

    @property
    def n_moves(self):
        return int(sum(len(v) for v in self.moves.values()))

    def _obs(self):
        o = super()._obs()
        if not hasattr(self, "rho"):                  # TraceEnv.reset builds the first obs before our state exists
            return np.concatenate([o, np.ones(len(getattr(self, "mov", [])), dtype=np.float32)])
        off = self.n_pt + self.n_ps + self.n_pn + 1
        age = []
        for i in self.mov:
            o[off + i] = self.rho[i] / self.rho_max
            lm = self._last_move(i)
            age.append(1.0 if lm is None else min(1.0, (self._w[self.t] - lm) / period(0.5)))
        return np.concatenate([o, np.array(age, dtype=np.float32)]).astype(np.float32)

    # ---------------------------------------------------------------- schedule hooks (TraceEnv)
    def _T(self, i):
        if i in getattr(self, "mov", ()) and self.rho[i] > 0:
            return math.inf if self.schedule == "poisson" else 1.0 / self.rho[i]
        return super()._T(i)

    def _p_move_within(self, i, gap):
        if i not in self.mov:
            return super()._p_move_within(i, gap)
        r = self.rho[i]
        return 1.0 - math.exp(-r * gap) if self.schedule == "poisson" else min(1.0, r * gap)

    def _schedule_moved(self, i, sight):
        if i in self.mov and self.schedule == "poisson":
            return False                              # every Poisson move is an explicit event (_moved_since)
        return super()._schedule_moved(i, sight)

    def _time_since_move(self, i):
        if i in self.mov and self.schedule == "poisson":
            lm = self._last_move(i)
            ref = self.on_since[i] if lm is None else max(lm, self.on_since[i])
            return self._w[self.t] - ref
        return super()._time_since_move(i)

    def _moved_since(self, i, s):
        now = self._w[self.t]
        return any(s < w <= now for w in self.moves.get(i, ()))

    def _last_move(self, i):
        now = self._w[self.t]
        past = [w for w in self.moves.get(i, ()) if w <= now]
        return max(past) if past else None

    def _on_window(self, lv):
        """Poisson moves of the window that just started: time-changed unit exponentials"""
        if self.schedule != "poisson":
            return
        w1 = self._w[self.t]
        w0 = self._w[self.t - 1] if self.t > 0 else w1 - 1.0
        for i in self.mov:
            r = self.rho[i] if lv[i] > 0 else 0.0
            if r <= 0:
                continue
            c0, c1 = self._cum[i], self._cum[i] + r * (w1 - w0)
            while self._thr[i] <= c1:
                self.moves[i].append(w0 + (self._thr[i] - c0) / r)
                self._n_mv[i] += 1
                self._thr[i] += self._exp1(i, self._n_mv[i])
            self._cum[i] = c1

    def _tau(self, tech, k):
        return self._step_len.get(int(k), 0.0) if tech in self.exposure_techs else 0.0

    def timing_stale(self, i, k, tech):
        if super().timing_stale(i, k, tech):
            return True
        tau = self._tau(tech, k)
        if i in self.mov and tau > 0 and self.on_since[i] is not None and self.endpoint(tech) in self.ENDPOINT_MOVING[MECHS[i]]:
            # a technique that keeps opening connections meets every move during its exposure
            return self._u(self.U_EXPO, k, i) < self._p_move_within(i, tau)
        return False

    def _retry_gap(self, i):
        gap = super()._retry_gap(i)
        return gap + self._tau(getattr(self, "_tech_now", ""), getattr(self, "_k_now", -1))

    # ---------------------------------------------------------------- resource use (measured, linear in the rate)
    def _use_at(self, i, r):
        """measured use of moving mechanism i at move rate r: piecewise linear through the measured levels, linear
        extrapolation outside (rates above 1/20 s rest on the fast-hop measurement; see --rho-max)"""
        U = self._Um[self.ctx][i]
        j = int(np.clip(np.searchsorted(self._rate, r) - 1, 0, len(self._rate) - 2))
        w = (r - self._rate[j]) / (self._rate[j + 1] - self._rate[j])
        return np.maximum(0.0, U[j] + w * (U[j + 1] - U[j]))

    def _use(self, lv):
        u = sum((self.U[self.ctx][i, lv[i]] for i in self.stat), np.zeros(len(RESOURCES)))
        for i in self.mov:
            if lv[i] > 0 and self.rho[i] > 0:
                u = u + self._use_at(i, self.rho[i])
        return u / self.scale

    def slope(self, i):
        """marginal normalised use per unit move rate (per resource), from the measured line"""
        U = self._Um[self.ctx][i]
        return np.maximum(0.0, (U[-1] - U[0]) / (self._rate[-1] - self._rate[0])) / self.scale

    # ---------------------------------------------------------------- actions
    def allowed_on(self, i):
        return bool(self._mk[i, 1:].any())

    def hold(self):
        a = {"lv": np.array(self.lv), "rho": self.rho[self.mov].copy()}
        if self.cont:
            a["u"] = self.us.copy()                   # time-sharing goes on: the levels are re-drawn every window
        return a

    def from_levels(self, lv):
        lv = np.asarray(lv)
        a = {"lv": lv, "rho": np.array([1.0 / period(LEVELS[lv[i]]) if lv[i] > 0 else 0.0 for i in self.mov])}
        if self.cont:
            a["u"] = np.array([LEVELS[int(lv[i])] for i in self.cont], dtype=float)
        return a

    def u_max(self, i):
        """highest intensity mechanism i may take in this context (its highest allowed measured level)"""
        return max([LEVELS[j] for j in range(1, L) if self._mk[i, j]] or [0.0])

    def _dither(self, i, u):
        vals = [0] + [j for j in range(1, L) if self._mk[i, j]]
        u = float(np.clip(u, 0.0, LEVELS[vals[-1]]))
        for a, b in zip(vals, vals[1:]):
            if LEVELS[a] <= u <= LEVELS[b]:
                p = (u - LEVELS[a]) / (LEVELS[b] - LEVELS[a])
                return b if self._u(self.U_DITHER, i, self.t) < p else a
        return vals[0]

    def step(self, a):
        if not isinstance(a, dict):
            a = self.from_levels(a)
        lv = np.array(a["lv"], dtype=int).copy()
        if self.cont:
            if "u" not in a:                          # a level vector (baselines): u = the level's value
                a = {**a, "u": np.array([LEVELS[int(lv[i])] for i in self.cont], dtype=float)}
            for h, i in enumerate(self.cont):
                self.us[h] = float(np.clip(a["u"][h], 0.0, 1.0))
                lv[i] = self._dither(i, self.us[h])
        for h, i in enumerate(self.mov):
            r = float(np.clip(a["rho"][h], 0.0, self.rho_max)) if self.allowed_on(i) else 0.0
            self.rho[i] = r
            lv[i] = int(np.flatnonzero(self._mk[i])[-1]) if r > 0 else 0
        return super().step(lv)

    # ---------------------------------------------------------------- decision epochs (SMDP)
    def _cti_key(self, o):
        key, conf = [], []
        for lo, n in ((self.n_pt, self.n_ps), (self.n_pt + self.n_ps, self.n_pn)):
            if n:
                v = o[lo:lo + n]
                j = int(np.argmax(v))
                key.append(j)
                conf.append(float(v[j]))
        return tuple(key), (min(conf) if conf else 0.0)

    def decision_due(self, o):
        """decide now?  tick: every tick_s windows.  event: also when the most probable stage / next technique has
        changed since the last decision and held for `confirm` windows at probability >= p_conf (per-window CTI flow
        accuracy is 0.336: a raw argmax change fires on noise).  Call once per window, in order."""
        if self.decision == "tick":
            due = self._t_dec is None or self.t - self._t_dec >= self.tick_s
        else:
            key, conf = self._cti_key(o)
            c, n = self._cand
            n = n + 1 if (key == c and conf >= self.p_conf) else (1 if conf >= self.p_conf else 0)
            self._cand = (key, n)
            changed = self._ref is not None and key != self._ref and n >= self.confirm
            due = self._t_dec is None or changed or self.t - self._t_dec >= self.tick_s
        if due:
            self._t_dec, self._ref = self.t, self._cti_key(o)[0]
            self.n_decisions += 1
        return due

    # ---------------------------------------------------------------- CTI belief over the next technique
    def next_belief(self, o):
        """{technique: P(next technique)} from the CTI next-technique output (pn_<tech>); falls back to the current
        technique output (pt_<tech>) when the predictions have no pn_ columns"""
        if self.n_pn:
            v, names = o[self.n_pt + self.n_ps:self.n_pt + self.n_ps + self.n_pn], self.pn
        else:
            v, names = o[:self.n_pt], self.pt
        return {nm[3:]: float(x) for nm, x in zip(names, v) if nm[3:] not in ("none", "benign")}


# ------------------------------------------------------------------------------------------- policy
class RateNet(nn.Module):
    """shared trunk; categorical levels for the static mechanisms; Gaussian on z for the moving ones,
    rho = rho_max * clip(z, 0, 1) (z <= 0: off).  One joint policy, one PPO ratio; state value and cost critics."""

    def __init__(self, d, K, n_stat, n_mov, h=128):
        super().__init__()
        self.n_stat, self.n_mov = n_stat, n_mov
        self.body = nn.Sequential(nn.Linear(d, h), nn.Tanh(), nn.Linear(h, h), nn.Tanh())
        self.pi = nn.Linear(h, n_stat * L)
        self.mu = nn.Linear(h, n_mov)
        self.log_std = nn.Parameter(torch.full((n_mov,), -1.0))
        self.v, self.vc = nn.Linear(h, 1), nn.Linear(h, K)
        with torch.no_grad():
            self.mu.bias.fill_(0.5)

    def forward(self, x):
        z = self.body(x)
        return (self.pi(z).view(*x.shape[:-1], self.n_stat, L), self.mu(z),
                self.log_std.expand(*x.shape[:-1], self.n_mov), self.v(z).squeeze(-1), self.vc(z))


class _NoCategorical:
    """the categorical part when every static mechanism takes a continuous intensity (no categorical heads)"""
    def __init__(self, batch):
        self.batch = tuple(batch)
        self.probs = torch.zeros(*self.batch, 0, L)

    def sample(self):
        return torch.zeros(*self.batch, 0, dtype=torch.long)

    def log_prob(self, a):
        return torch.zeros(*self.batch, 0)

    def entropy(self):
        return torch.zeros(*self.batch, 0)


def _dists(net, o, ms):
    lg, mu, ls, v, vc = net(o)
    if net.n_stat == 0:
        return _NoCategorical(o.shape[:-1]), torch.distributions.Normal(mu, ls.exp()), v, vc
    return (torch.distributions.Categorical(logits=lg.masked_fill(~ms, -1e9)),
            torch.distributions.Normal(mu, ls.exp()), v, vc)


def _lp_z(dc, z, mode):
    """log-probability of the rate / intensity action.  gaussian (registered): density of the pre-clip sample.
    clipped: the clipped action policy gradient of Fujita & Maeda (ICML 2018, "Clipped Action Policy Gradient"):
    an action at a bound has the probability mass of the Gaussian tail beyond it (log Phi), inside the density;
    the same law, lower variance, and it gives the bounds (off, maximum rate, full intensity) a direct gradient."""
    if mode == "gaussian":
        return dc.log_prob(z)
    lo = torch.special.log_ndtr((0.0 - dc.loc) / dc.scale)
    hi = torch.special.log_ndtr((dc.loc - 1.0) / dc.scale)
    return torch.where(z <= 0.0, lo, torch.where(z >= 1.0, hi, dc.log_prob(z)))


def init_at(net, env, rho, stat_lv, margin=2.0):
    """diagnostic start (--ppo-init constant): the policy starts AT the constant baseline, whatever the observation.
    Mean head weights 0, bias = the baseline's z (rho / rho_max for the movers, u for continuous statics); a z at a
    bound (0 or 1) is set `margin` standard deviations beyond it, so the stochastic training policy also realises
    the bound (with z = 1 exactly, half the samples would fall below 1 and the realised intensity would be ~0.85).
    Categorical statics: logits 0 weight, +5 on the baseline level.  If PPO from here loses R, the loss is the
    training procedure's, not the policy class's."""
    sd = float(net.log_std.detach().exp().mean())
    z = [0.0 if r is None else float(r) / env.rho_max for r in rho] + [float(stat_lv[i]) for i in env.cont]
    z = np.array([1.0 + margin * sd if v >= 1 - 1e-9 else (-margin * sd if v <= 1e-9 else v) for v in z])
    with torch.no_grad():
        net.mu.weight.zero_()
        net.mu.bias.copy_(torch.as_tensor(z, dtype=torch.float32))
        if net.n_stat:
            net.pi.weight.zero_()
            b = torch.zeros(net.n_stat, L)
            for j, i in enumerate(env.cat):
                b[j, int(stat_lv[i])] = 5.0
            net.pi.bias.copy_(b.view(-1))


def z_stats(net, env, runs, n_max=4000):
    """representability check of the trained policy: per action dimension, the mean head's value over held-out
    observations (mean, share at or above the upper bound 1, share at or below 0) and the Gaussian's std.  A
    dimension whose greedy z sits inside (0, 1) is used at an intermediate intensity by choice, not by saturation."""
    obs, pol, rng = [], rate_policy(net, True), np.random.default_rng(0)
    for g in runs:                                     # observations along the greedy policy's own trajectories
        o = env.reset(g)
        done = False
        while not done and len(obs) < n_max:
            if env.decision_due(o):
                obs.append(o)
            o, _, _, done, _ = env.step(pol(o, env, rng))
    with torch.no_grad():
        _, mu, ls, _, _ = net(torch.as_tensor(np.array(obs)))
    names = [MECHS[i] for i in env.mov] + [MECHS[i] for i in env.cont]
    mu, sd = mu.numpy(), ls[0].exp().detach().numpy()
    return {n: {"mean": float(mu[:, j].mean()), "share_ge_1": float((mu[:, j] >= 1).mean()),
                "share_le_0": float((mu[:, j] <= 0).mean()), "std": float(sd[j])} for j, n in enumerate(names)}


def _act(env, a_s, z):
    z = np.clip(np.asarray(z, dtype=float), 0.0, 1.0)
    lv = np.zeros(M, dtype=int)
    lv[env.cat] = a_s
    a = {"lv": lv, "rho": env.rho_max * z[:len(env.mov)]}
    if env.cont:
        a["u"] = z[len(env.mov):]                     # continuous intensity of every static mechanism
    return a


def rate_policy(net, greedy):
    """deployed policy: acts at the decision epochs, holds in between.  greedy: most probable level, rate at the mean"""
    def pol(o, env, rng):
        if not env.decision_due(o):
            return env.hold()
        ms = torch.as_tensor(env._mk[env.cat])
        with torch.no_grad():
            ds, dc, _, _ = _dists(net, torch.as_tensor(o), ms)
        if greedy:
            a_s = (mm.decode_levels(ds.probs.numpy(), mm.DECODE.replace("_proj", "")) if env.cat
                   else np.zeros(0, dtype=int))
            return _act(env, a_s, dc.mean.numpy())
        g = getattr(env, "_tg", None)
        if g is not None:
            a_s = (torch.multinomial(ds.probs, 1, generator=g).squeeze(-1).numpy() if env.cat
                   else np.zeros(0, dtype=int))
            z = (dc.mean + dc.stddev * torch.randn(dc.mean.shape, generator=g)).numpy()
        else:
            a_s, z = ds.sample().numpy(), dc.sample().numpy()
        return _act(env, a_s, z)
    return pol


def gae_smdp(rew, val, done, tau, gamma=0.995, lam=0.95):
    """GAE over decision epochs lasting tau windows: delta = r + gamma^tau V' - V (r already discounted within)"""
    adv, last = np.zeros_like(rew), np.zeros_like(rew[0])
    for t in reversed(range(len(rew))):
        g = gamma ** tau[t]
        nv = 0.0 if done[t] else val[t + 1]
        delta = rew[t] + g * nv - val[t]
        last = delta + g * lam * (0.0 if done[t] else last)
        adv[t] = last
    return adv, adv + val[:len(rew)]


def train_rate(env, budgets, iters=300, eps_per_iter=16, seed=0, lr=3e-4, eta=2.0, avg_last=50, use_price=0.0,
               gamma=0.995, lam_gae=0.95, clip=0.2, ent=0.01, init=None, logprob="gaussian", init_std=None):
    """PPO-Lagrangian on SMDP decision epochs with the joint (levels x rates) policy.  Returns net, history and the
    shadow prices averaged over the last `avg_last` iterations (as multi_mtd_ppo.train)."""
    torch.manual_seed(seed)
    K = len(RESOURCES)
    net = RateNet(env.obs_dim, K, len(env.cat), len(env.mov) + len(env.cont))
    if init_std is not None:                     # initial exploration width of the rate / intensity head
        with torch.no_grad():
            net.log_std.fill_(float(np.log(init_std)))
    if init is not None:
        init_at(net, env, *init)
    if logprob not in ("gaussian", "clipped"):
        raise SystemExit(f"unknown rate log-prob {logprob}")
    opt = torch.optim.Adam(net.parameters(), lr=lr)
    lam, hist, lam_hist = np.zeros(K), [], []
    for it in range(iters):
        O, AS, Z, MS, LP = [], [], [], [], []
        R, C, D, TAU, br, use_ep, n_dec, n_mov, rho_ep = [], [], [], [], [], [], [], [], []
        for _ in range(eps_per_iter):
            o, done, u_sum, n, rs = env.reset(), False, np.zeros(K), 0, np.zeros(M)
            while not done:
                if env.decision_due(o):
                    ms = torch.as_tensor(env._mk[env.cat])
                    with torch.no_grad():
                        ds, dc, _, _ = _dists(net, torch.as_tensor(o), ms)
                        a_s, z = ds.sample(), dc.sample()
                        if logprob == "clipped":
                            z = z.clamp(0.0, 1.0)        # the action actually taken; its bounds carry mass
                        lp = float(ds.log_prob(a_s).sum() + _lp_z(dc, z, logprob).sum())
                    O.append(o); AS.append(a_s.numpy()); Z.append(z.numpy()); MS.append(ms.numpy()); LP.append(lp)
                    R.append(0.0); C.append(np.zeros(K)); D.append(False); TAU.append(0)
                    act = _act(env, a_s.numpy(), z.numpy())
                else:
                    act = env.hold()
                o2, r, u, done, info = env.step(act)
                g = gamma ** TAU[-1]
                R[-1] += g * r
                C[-1] = C[-1] + g * u / env.horizon
                TAU[-1] += 1
                D[-1] = done
                u_sum += u; n += 1; rs += env.rho
                o = o2
            br.append(info["breach"]); use_ep.append(u_sum / n)
            n_dec.append(env.n_decisions); n_mov.append(env.n_moves); rho_ep.append(rs / n)
        O, AS, Z = torch.as_tensor(np.array(O)), torch.as_tensor(np.array(AS)), torch.as_tensor(np.array(Z))
        MS, LP = torch.as_tensor(np.array(MS)), torch.as_tensor(LP)
        R, C, D, TAU = np.array(R, dtype=np.float32), np.array(C, dtype=np.float32), np.array(D), np.array(TAU)
        with torch.no_grad():
            *_, V, VC = net(O)
        V = np.append(V.numpy(), 0)
        VC = np.vstack([VC.numpy(), np.zeros(K)])
        adv_r, ret_r = gae_smdp(R, V, D, TAU, gamma, lam_gae)
        adv_c, ret_c = gae_smdp(C, VC, D, TAU, gamma, lam_gae)
        use = np.mean(use_ep, 0)
        lam = np.maximum(0.0, lam + eta * (use - budgets))
        lam_hist.append(lam.copy())
        lam_eff = lam + use_price
        adv = (adv_r - (adv_c * lam_eff).sum(1)) / (1.0 + lam_eff.sum())
        adv = torch.as_tensor((adv - adv.mean()) / (adv.std() + 1e-8), dtype=torch.float32)
        ret_r, ret_c = torch.as_tensor(ret_r), torch.as_tensor(ret_c)
        for _ in range(4):
            for idx in torch.randperm(len(O)).split(512):
                ds, dc, v, vc = _dists(net, O[idx], MS[idx])
                lp = ds.log_prob(AS[idx]).sum(-1) + _lp_z(dc, Z[idx], logprob).sum(-1)
                ratio = torch.exp(lp - LP[idx])
                l_pi = -torch.min(ratio * adv[idx], ratio.clamp(1 - clip, 1 + clip) * adv[idx]).mean()
                l_v = ((v - ret_r[idx]) ** 2).mean() + ((vc - ret_c[idx]) ** 2).mean()
                h_ = ds.entropy().sum(-1).mean() + 0.1 * dc.entropy().sum(-1).mean()
                opt.zero_grad()
                (l_pi + 0.5 * l_v - ent * h_).backward()
                nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                opt.step()
        mr = np.mean(rho_ep, 0)
        hist.append({"it": it, "breach": float(np.mean(br)), "decisions_per_ep": float(np.mean(n_dec)),
                     "moves_per_ep": float(np.mean(n_mov)),
                     **{f"rho_{MECHS[i]}": float(mr[i]) for i in env.mov},
                     **{f"use_{k}": float(x) for k, x in zip(RESOURCES, use)},
                     **{f"lambda_{k}": float(x) for k, x in zip(RESOURCES, lam)}})
    return net, hist, np.mean(lam_hist[-avg_last:], 0)


# ------------------------------------------------------------------------------------------- baselines
def objective(env):
    """the baselines are tuned on the policy's own objective, so the comparison is fair: training breach, or
    1 - R when R is the reward (R primary, 2026-12-23)"""
    return (lambda ev: 1.0 - ev["R"]) if getattr(env, "reward_kind", "breach") == "R" else (lambda ev: ev["breach"])


def static_action(env, stat):
    """the static part of an action from a length-M vector: integer level indices, or (float dtype) continuous
    intensities in [0, 1] for an env with continuous static intensity"""
    stat = np.asarray(stat)
    lv = np.zeros(M, dtype=int)
    a = {"lv": lv}
    if stat.dtype.kind == "f":
        if not env.cont:
            raise ValueError("continuous static intensities need RateEnv.wrap(static='continuous')")
        a["u"] = stat[env.cont].astype(float)
    else:
        lv[env.stat] = stat[env.stat]
    return a


def constant_rate_policy(rho, stat_lv):
    """fixed move rate per moving mechanism (None / 0 = off) and fixed static levels or intensities (static_action):
    FlipIt-style play, no CTI"""
    def pol(o, env, rng):
        if env.t > 0:
            return env.hold()
        return {**static_action(env, stat_lv), "rho": np.array([0.0 if r is None else r for r in rho], dtype=float)}
    return pol


def rate_grid(env, n=5):
    return [0.0] + list(np.geomspace(env.rho_max / 12.0, env.rho_max, n))


def best_constant_rate(env, budgets, stat_lv, reps=4, grid=None, passes=3, fine=True, tune_static=True):
    """best budget-feasible constant policy on the training runs, by coordinate ascent on the policy's objective:
    for each moving mechanism, the coarse rate grid, then (fine) the largest feasible rate given the others
    (bisection, so a binding budget is met exactly) and a golden-section search on [0, that rate]; (tune_static)
    each static mechanism's level is searched jointly in the same passes, starting from the best static vector.
    Returns (rates, evaluation, static levels).  Before 2026-12-24 the search used only a 6-point grid with the
    static levels fixed, which made the baseline too weak whenever the budget binds (EVAL_CRITERIA §22 C2)."""
    grid = grid or rate_grid(env)
    f = objective(env)
    lv0 = np.asarray(stat_lv, dtype=int)
    rho = [1.0 / period(LEVELS[lv0[i]]) if lv0[i] > 0 else 0.0 for i in env.mov]
    # continuous static intensity: tune intensities (floats) in the same coordinate passes, from the best static
    cont = bool(getattr(env, "cont", None))
    lv = np.array([LEVELS[j] for j in lv0], dtype=float) if cont else lv0.copy()
    memo = {}

    def J(r, l):
        key = (tuple(round(v, 12) for v in r), tuple(round(float(v), 6) for v in l))
        if key not in memo:
            ev = mm.evaluate(env, constant_rate_policy(list(r), l), runs=env.train_runs, reps=reps, budgets=budgets)
            memo[key] = (f(ev) if ev["feasible_all"] else np.inf, ev)
        return memo[key]

    best = (J(rho, lv)[0], list(rho), lv.copy())

    def offer(r, l):
        nonlocal best
        v = J(r, l)[0]
        if v < best[0] - 1e-9:
            best = (v, list(r), np.array(l).copy())

    for _ in range(passes):
        start = best[0]
        for h, i in enumerate(env.mov):
            if not any(mk[i, 1:].any() for mk in env._masks.values()):    # never movable in any context
                continue
            for r in grid:
                c = list(best[1]); c[h] = r; offer(c, best[2])
            if not fine:
                continue
            def with_r(r):
                c = list(best[1]); c[h] = float(r); return c
            lo, hi = 0.0, env.rho_max                     # largest feasible rate for this mechanism, others fixed
            if not np.isfinite(J(with_r(hi), best[2])[0]):
                for _b in range(12):
                    mid = 0.5 * (lo + hi)
                    lo, hi = (mid, hi) if np.isfinite(J(with_r(mid), best[2])[0]) else (lo, mid)
                hi = lo
            offer(with_r(hi), best[2])
            a, b = 0.0, hi                                # golden section on the objective in [0, hi]
            gr = (math.sqrt(5) - 1) / 2
            x1, x2 = b - gr * (b - a), a + gr * (b - a)
            for _g in range(14):
                if b - a < env.rho_max * 1e-3:
                    break
                if J(with_r(x1), best[2])[0] <= J(with_r(x2), best[2])[0]:
                    b, x2 = x2, x1; x1 = b - gr * (b - a)
                else:
                    a, x1 = x1, x2; x2 = a + gr * (b - a)
            for r in (x1, x2):
                offer(with_r(r), best[2])
        if tune_static and not cont:
            for i in env.stat:
                for j in range(L):
                    l = best[2].copy(); l[i] = j; offer(best[1], l)
        if tune_static and cont:
            gr = (math.sqrt(5) - 1) / 2
            for i in env.stat:
                def with_u(u):
                    l = best[2].copy(); l[i] = float(u); return l
                for u in LEVELS:                       # the measured levels, then a golden section between
                    offer(best[1], with_u(u))
                a, b = 0.0, 1.0
                x1, x2 = b - gr * (b - a), a + gr * (b - a)
                for _g in range(12):
                    if J(best[1], with_u(x1))[0] <= J(best[1], with_u(x2))[0]:
                        b, x2 = x2, x1; x1 = b - gr * (b - a)
                    else:
                        a, x1 = x1, x2; x2 = a + gr * (b - a)
                for u in (x1, x2):
                    offer(best[1], with_u(u))
        if best[0] >= start - 1e-9:
            break
    return best[1], J(best[1], best[2])[1], best[2]


def myopic_rates(env, b, mu, g=STAGE_WAIT_S, S=RESCAN_S, d=RETRY_S, sweeps=20, iters=40):
    """argmax_rho sum_t b_t (S + d)(1 - exp(-g_t sum_{i in M_t} rho_i)) - mu sum_i c_i rho_i on [0, rho_max]^n:
    concave (negative exponentials of linear forms minus a linear cost), solved by coordinate ascent with bisection on
    the monotone first-order condition.  c_i = marginal normalised use per unit rate summed over resources; M_t =
    moving mechanisms that move the endpoint technique t uses; g_t = g (+ tau for exposure techniques, the defender
    does not know the step length: tau = g)."""
    techs = [(t, p) for t, p in b.items() if p > 0 and env.endpoint(t) is not None]
    groups = [([h for h, i in enumerate(env.mov) if env.endpoint(t) in env.ENDPOINT_MOVING[MECHS[i]]],
               p, g * (2.0 if t in env.exposure_techs else 1.0)) for t, p in techs]
    c = np.array([float(env.slope(i).sum()) for i in env.mov])
    rho = np.zeros(len(env.mov))
    allowed = np.array([env.allowed_on(i) for i in env.mov])

    def grad(h, x):
        r = rho.copy(); r[h] = x
        return sum(p * (S + d) * gt * math.exp(-gt * r[mem].sum()) for mem, p, gt in groups if h in mem) - mu * c[h]
    for _ in range(sweeps):
        old = rho.copy()
        for h in range(len(env.mov)):
            if not allowed[h]:
                rho[h] = 0.0
                continue
            if grad(h, 0.0) <= 0:
                rho[h] = 0.0
            elif grad(h, env.rho_max) >= 0:
                rho[h] = env.rho_max
            else:
                lo, hi = 0.0, env.rho_max
                for _ in range(iters):
                    mid = 0.5 * (lo + hi)
                    lo, hi = (mid, hi) if grad(h, mid) > 0 else (lo, mid)
                rho[h] = 0.5 * (lo + hi)
        if np.abs(rho - old).max() < 1e-9:
            break
    return rho


def myopic_rate_policy(mu, stat_lv, **kw):
    """closed-form myopic CTI policy: at each decision epoch the rates that maximise the expected attacker delay
    under the current CTI next-technique belief minus the priced resource use (docs/PPO_RATE_POLICY.md §3.4)"""
    def pol(o, env, rng):
        if not env.decision_due(o):
            return env.hold()
        return {**static_action(env, stat_lv), "rho": myopic_rates(env, env.next_belief(o), mu, **kw)}
    return pol


def best_myopic(env, budgets, stat_lv, reps=4, mus=None, fine=True):
    """price mu of the myopic policy: the budget-feasible one with the best training objective (ties: higher mu).
    fine (default since 2026-12-24): the coarse grid, then the smallest feasible mu by bisection in log mu (higher mu
    -> lower rates -> less use, so feasibility is monotone and a binding budget is met exactly), then a
    golden-section search in log mu above it.  The 13-point grid alone could jump from an infeasible mu to one that
    turns everything off (EVAL_CRITERIA §22 C4: mu = 1000, R 0.751)."""
    mus = mus if mus is not None else list(np.geomspace(1e-3, 1e3, 13))
    f = objective(env)
    memo = {}

    def J(mu):
        if mu not in memo:
            ev = mm.evaluate(env, myopic_rate_policy(mu, stat_lv), runs=env.train_runs, reps=reps, budgets=budgets)
            memo[mu] = (f(ev) if ev["feasible_all"] else np.inf, ev)
        return memo[mu]

    best = (np.inf, None, None)

    def offer(mu):
        nonlocal best
        v, ev = J(mu)
        if np.isfinite(v) and (v < best[0] - 1e-9 or (abs(v - best[0]) <= 1e-9 and mu > best[1])):
            best = (v, mu, ev)

    for mu in sorted(mus, reverse=True):
        offer(mu)
    if fine:
        lo, hi = math.log(1e-6), math.log(1e6)
        if not np.isfinite(J(math.exp(lo))[0]):          # smallest feasible mu, unless mu -> 0 is already feasible
            if np.isfinite(J(math.exp(hi))[0]):
                for _b in range(30):
                    mid = 0.5 * (lo + hi)
                    lo, hi = (lo, mid) if np.isfinite(J(math.exp(mid))[0]) else (mid, hi)
                lo = hi
            else:
                lo = None
        if lo is not None:
            offer(math.exp(lo))
            a, b = lo, math.log(1e6)                      # golden section in log mu on [mu_min_feasible, 1e6]
            gr = (math.sqrt(5) - 1) / 2
            x1, x2 = b - gr * (b - a), a + gr * (b - a)
            for _g in range(20):
                if b - a < 1e-2:
                    break
                if J(math.exp(x1))[0] <= J(math.exp(x2))[0]:
                    b, x2 = x2, x1; x1 = b - gr * (b - a)
                else:
                    a, x1 = x1, x2; x2 = a + gr * (b - a)
            for x_ in (x1, x2):
                offer(math.exp(x_))
    # every price tried, for diagnosis (report: baselines.myopic_rate_f*.mu_trace)
    env._myopic_trace = [{"mu": float(mu), "feasible": bool(ev["feasible_all"]), "R": float(ev["R"]),
                          "breach": float(ev["breach"]), "resource_use": ev["resource_use"],
                          "mean_intensity": ev.get("mean_intensity")}
                         for mu, (_, ev) in sorted(memo.items())]
    return best[1], best[2]
