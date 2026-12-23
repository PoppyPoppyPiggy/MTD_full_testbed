"""Hybrid (parameterised) action space and event-triggered decision epochs for the multi-mechanism MTD policy
(2026-12-23, docs/PPO_HYBRID_ACTION.md).  Builds on mtd/multi_mtd_ppo.py (TraceEnv, PPO-Lagrangian): same CMDP,
same reward and resource constraints, same CTI observation; what changes is WHAT the policy can choose and WHEN.

Why.  The registered action is one intensity level per mechanism per 1 s window; for the endpoint-moving mechanisms
the level only sets the re-randomisation period through T = 220 - 200 l (tifs/config.move_period_s, a design value
without a source).  The policy can choose how often a mechanism moves, never when it moves.  In the real closed loop
(A2, 130 blocks) PPO and the best fixed vector both kept both hops on all the time and moved the attacker's endpoint
0.63 times per run alike, so their tie is structural (docs/SIM_REAL_GAP_A2.md).

Action (H-PPO, Fan, Su, Zhang & Yu, "Hybrid Actor-Critic Reinforcement Learning in Parameterized Action Space",
IJCAI 2019, arXiv:1903.01344): for each endpoint-moving mechanism i that the timing model covers (ip_shuffle,
mav_port_hop, web_port_hop) a discrete mode
    off   - mechanism off
    keep  - leave it as it is (on with its period in force, or off)
    set   - apply period P_i and re-randomise NOW (one move; members are told the new epoch like the period today)
with a continuous parameter P_i in [p_min, p_max] that only "set" uses; every other mechanism keeps its categorical
intensity level.  The discrete and the continuous policy share the trunk and one state-value critic; each has its
own clipped surrogate with the shared (Lagrangian) advantage, as in H-PPO.  P replaces the unsourced 220 - 200 l.
Resource use at period P is interpolated in the move rate 1/P between the measured levels (0.5, 0.75, 1.0 ->
120, 70, 20 s); one explicit move costs the marginal use per move of the same line (or --move-cost).

When (semi-Markov decision process: the time between decisions varies; MTD timing as an SMDP: Li & Zheng, "Optimal
Timing of Moving Target Defense: A Stackelberg Game Model", arXiv:1905.13293): with decision "event" the policy acts
when the CTI output changes in a way that is reliable enough to act on - the most probable next technique or stage
differs from the one at the last decision and has held for `confirm` windows at probability >= `p_conf` - or when
`tick_s` windows have passed (fallback); between decisions every mechanism keeps its state.  The confirmation guards
against the per-window CTI accuracy (flow 0.336 per window vs 0.919 at the final attack window): a raw argmax change
fires on noise.  GAE discounts by gamma^tau over the tau windows a decision lasted.  decision "tick" with tick_s = 1
decides every window (the registered cadence).

Actuation latency.  The measured decision-to-effect latency (>= 1.4 s, closed loop) exceeds the attacker's retry
latency after a re-scan (0.16 s median): no policy can move between a re-scan and its retry.  A move can only make
the knowledge of the LAST scan stale before the next use; actuation_extra_s adds latency on top of the one-window
delay of the replay.

Baseline: random-phase periodic play at the best period (FlipIt, van Dijk, Juels, Oprea & Rivest, J. Cryptology 26,
2013, Thm. 4: at a fixed rate it strongly dominates every non-arithmetic renewal strategy against a non-adaptive
opponent) - the strongest fixed timing strategy, chosen on the training runs (best_flipit).
"""
from __future__ import annotations

import numpy as np
import torch
import torch.nn as nn

import multi_mtd_ppo as mm
from multi_mtd_ppo import LEVELS, MECHS, RESOURCES, M, L, TraceEnv, period

MODES = ("off", "keep", "set")
OFF, KEEP, SET = 0, 1, 2
HYBRID_CANDIDATES = ("ip_shuffle", "mav_port_hop", "web_port_hop")


class HybridEnv(TraceEnv):
    """TraceEnv whose endpoint-moving mechanisms take (mode, period) actions.  step() also accepts a plain level
    vector (static / threshold / URS baselines): level j > 0 of a moving mechanism means period(LEVELS[j]); switching
    on is a move, and a period change is a move too if period_change_moves (tifs/hop.py derives the port from
    HMAC(key, mech|P|slot), so a new P gives a new port at once)."""

    @classmethod
    def wrap(cls, env, p_min=20.0, p_max=120.0, move_cost=None, decision="event", tick_s=10, confirm=2,
             p_conf=0.5, actuation_extra_s=0.0, period_change_moves=True):
        if env.timing is None:
            raise SystemExit("the hybrid action needs the timing model (--timing-model): moves are timing events")
        h = cls.__new__(cls)
        h.__dict__.update(env.__dict__)
        h.p_min, h.p_max, h.decision, h.tick_s = float(p_min), float(p_max), decision, int(tick_s)
        h.confirm, h.p_conf, h.actuation_extra_s = int(confirm), float(p_conf), float(actuation_extra_s)
        h.period_change_moves = bool(period_change_moves)
        moving = env.timing.get("moving", TraceEnv.ENDPOINT_MOVING)
        h.hyb = [i for i, m in enumerate(MECHS) if m in HYBRID_CANDIDATES and m in moving]
        h.stat = [i for i in range(M) if i not in h.hyb]
        h.obs_dim = env.obs_dim + len(h.hyb)
        # cost line in the move rate r = 1/P through the measured levels
        h._rate = np.array([1.0 / period(LEVELS[j]) for j in range(1, L)])
        h._Uh = {c: env.U[c][:, 1:, :] for c in mm.CONTEXTS}
        slope = {c: np.zeros((M, len(RESOURCES))) for c in mm.CONTEXTS}
        for c in mm.CONTEXTS:
            for i in h.hyb:
                slope[c][i] = np.maximum(0.0, (h._Uh[c][i, -1] - h._Uh[c][i, 0]) / (h._rate[-1] - h._rate[0]))
        if move_cost is not None:                  # {resource: use of one move} (settable until measured)
            for c in mm.CONTEXTS:
                for i in h.hyb:
                    slope[c][i] = np.array([float(move_cost.get(k, 0.0)) for k in RESOURCES])
        h._move_cost = slope
        h.n_pt, h.n_ps, h.n_pn = len(env.pt), len(env.ps), len(env.pn)
        return h

    # ---------------------------------------------------------------- state
    def reset(self, run=None):
        self.P = {i: None for i in self.hyb}
        self.moves = {i: [] for i in self.hyb}
        self._pending, self._t_dec, self._ref, self._cand = [], None, None, (None, 0)
        self.n_decisions, self.n_moves = 0, 0
        return super().reset(run)

    def _obs(self):
        o = super()._obs()
        off = self.n_pt + self.n_ps + self.n_pn + 1
        now = self._w[self.t]
        age = []
        for i in self.hyb:
            o[off + i] = 0.0 if self.P.get(i) is None else self.p_min / self.P[i]
            lm = self._last_move(i)
            age.append(1.0 if lm is None else min(1.0, (now - lm) / self.p_max))
        return np.concatenate([o, np.array(age, dtype=np.float32)]).astype(np.float32)

    # ---------------------------------------------------------------- TraceEnv hooks
    def _T(self, i):
        if i in self.P and self.P[i] is not None:
            return self.P[i]
        return super()._T(i)

    def _use_at(self, i, P):
        """measured use of moving mechanism i at period P: linear in the move rate between the measured levels,
        linear extrapolation outside them (P below 20 s rests on the fast-hop measurement; see --p-min)"""
        r, U = 1.0 / P, self._Uh[self.ctx][i]
        j = int(np.clip(np.searchsorted(self._rate, r) - 1, 0, len(self._rate) - 2))
        w = (r - self._rate[j]) / (self._rate[j + 1] - self._rate[j])
        return np.maximum(0.0, U[j] + w * (U[j + 1] - U[j]))

    def _use(self, lv):
        u = sum((self.U[self.ctx][i, lv[i]] for i in self.stat), np.zeros(len(RESOURCES)))
        for i in self.hyb:
            if lv[i] > 0 and self.P[i] is not None:
                u = u + self._use_at(i, self.P[i])
        for i in self._pending:
            u = u + self._move_cost[self.ctx][i]
        return u / self.scale

    def _on_window(self, lv):
        for i in self._pending:
            self.moves[i].append(self._w[self.t] + self.actuation_extra_s)
        self.n_moves += len(self._pending)
        self._pending = []

    def _moved_since(self, i, s):
        now = self._w[self.t]
        return any(s < w <= now for w in self.moves.get(i, ()))

    def _last_move(self, i):
        now = self._w[self.t]
        past = [w for w in self.moves.get(i, ()) if w <= now]
        return max(past) if past else None

    # ---------------------------------------------------------------- actions
    def allowed_on(self, i):
        return bool(self._mk[i, 1:].any())

    def hold(self):
        lv = np.array(self.lv)
        return {"lv": lv, "mode": np.full(len(self.hyb), KEEP), "P": np.full(len(self.hyb), np.nan)}

    def from_levels(self, lv):
        """level vector -> hybrid action (baselines)"""
        lv = np.asarray(lv)
        mode, P = np.full(len(self.hyb), KEEP), np.full(len(self.hyb), np.nan)
        for h, i in enumerate(self.hyb):
            if lv[i] == 0:
                mode[h] = OFF
                continue
            Pn = period(LEVELS[lv[i]])
            if self.P[i] is None:
                mode[h], P[h] = SET, Pn
            elif abs(Pn - self.P[i]) > 1e-9:
                if self.period_change_moves:
                    mode[h], P[h] = SET, Pn
                else:
                    self.P[i] = Pn
        return {"lv": lv, "mode": mode, "P": P}

    def step(self, a):
        if not isinstance(a, dict):
            a = self.from_levels(a)
        lv = np.array(a["lv"], dtype=int).copy()
        self._pending = []
        for h, i in enumerate(self.hyb):
            md = int(a["mode"][h])
            if not self.allowed_on(i):
                md = OFF
            if md == OFF:
                self.P[i] = None
            elif md == SET:
                self.P[i] = float(np.clip(a["P"][h], self.p_min, self.p_max))
                self._pending.append(i)
            lv[i] = int(np.flatnonzero(self._mk[i])[-1]) if self.P[i] is not None else 0
        return super().step(lv)

    # ---------------------------------------------------------------- decision epochs (SMDP)
    def _cti_key(self, o):
        ps = o[self.n_pt:self.n_pt + self.n_ps]
        pn = o[self.n_pt + self.n_ps:self.n_pt + self.n_ps + self.n_pn]
        key, conf = [], []
        for v in (ps, pn):
            if len(v):
                j = int(np.argmax(v))
                key.append(j)
                conf.append(float(v[j]))
        return tuple(key), (min(conf) if conf else 0.0)

    def decision_due(self, o):
        """True if the policy decides at this window; called once per window, in order"""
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
            self._t_dec = self.t
            self._ref = self._cti_key(o)[0]
            self.n_decisions += 1
        return due


# ------------------------------------------------------------------------------------------- policy
class HybridNet(nn.Module):
    def __init__(self, d, K, n_stat, n_hyb, h=128):
        super().__init__()
        self.n_stat, self.n_hyb = n_stat, n_hyb
        self.body = nn.Sequential(nn.Linear(d, h), nn.Tanh(), nn.Linear(h, h), nn.Tanh())
        self.pi = nn.Linear(h, n_stat * L)                 # static mechanisms: intensity level
        self.mode = nn.Linear(h, n_hyb * len(MODES))       # moving mechanisms: off / keep / set
        self.mu = nn.Linear(h, n_hyb)                      # period parameter (pre-squash)
        self.log_std = nn.Parameter(torch.full((n_hyb,), -0.5))
        self.v, self.vc = nn.Linear(h, 1), nn.Linear(h, K)
        with torch.no_grad():                              # start biased to keep: a new policy does not churn
            self.mode.bias.view(n_hyb, len(MODES))[:, KEEP] = 1.0

    def forward(self, x):
        z = self.body(x)
        return (self.pi(z).view(*x.shape[:-1], self.n_stat, L), self.mode(z).view(*x.shape[:-1], self.n_hyb, len(MODES)),
                self.mu(z), self.log_std.expand(*x.shape[:-1], self.n_hyb), self.v(z).squeeze(-1), self.vc(z))


def _squash(env, z):
    return env.p_min + (env.p_max - env.p_min) / (1.0 + np.exp(-np.asarray(z, dtype=float)))


def _masks(env):
    ms = torch.as_tensor(env._mk[env.stat])
    mm_ = torch.ones(len(env.hyb), len(MODES), dtype=torch.bool)
    for h, i in enumerate(env.hyb):
        if not env.allowed_on(i):
            mm_[h, SET] = False
    return ms, mm_


def _dists(net, o, ms, mmk):
    lg, lm, mu, ls, v, vc = net(o)
    ds = torch.distributions.Categorical(logits=lg.masked_fill(~ms, -1e9))
    dm = torch.distributions.Categorical(logits=lm.masked_fill(~mmk, -1e9))
    dc = torch.distributions.Normal(mu, ls.exp())
    return ds, dm, dc, v, vc


def _act(env, a_s, a_m, z):
    lv = np.zeros(M, dtype=int)
    lv[env.stat] = a_s
    return {"lv": lv, "mode": np.asarray(a_m), "P": _squash(env, z)}


def hybrid_policy(net, greedy):
    """deployed policy: decides at the decision epochs only, holds in between.  greedy: most probable level / mode,
    period at the Gaussian mean."""
    def pol(o, env, rng):
        if not env.decision_due(o):
            return env.hold()
        ms, mmk = _masks(env)
        with torch.no_grad():
            ds, dm, dc, _, _ = _dists(net, torch.as_tensor(o), ms, mmk)
        if greedy:
            a_s = mm.decode_levels(ds.probs.numpy(), mm.DECODE.replace("_proj", ""))
            return _act(env, a_s, dm.probs.numpy().argmax(-1), dc.mean.numpy())
        g = getattr(env, "_tg", None)
        if g is not None:
            a_s = torch.multinomial(ds.probs, 1, generator=g).squeeze(-1).numpy()
            a_m = torch.multinomial(dm.probs, 1, generator=g).squeeze(-1).numpy()
            z = (dc.mean + dc.stddev * torch.randn(dc.mean.shape, generator=g)).numpy()
        else:
            a_s, a_m, z = ds.sample().numpy(), dm.sample().numpy(), dc.sample().numpy()
        return _act(env, a_s, a_m, z)
    return pol


def gae_smdp(rew, val, done, tau, gamma=0.995, lam=0.95):
    """GAE over decision epochs of tau windows each: delta = r + gamma^tau V' - V (r already discounted within)"""
    adv, last = np.zeros_like(rew), np.zeros_like(rew[0])
    for t in reversed(range(len(rew))):
        g = gamma ** tau[t]
        nv = 0.0 if done[t] else val[t + 1]
        delta = rew[t] + g * nv - val[t]
        last = delta + g * lam * (0.0 if done[t] else last)
        adv[t] = last
    return adv, adv + val[:len(rew)]


def train_hybrid(env, budgets, iters=300, eps_per_iter=16, seed=0, lr=3e-4, eta=2.0, avg_last=50, use_price=0.0,
                 gamma=0.995, lam_gae=0.95, clip=0.2, ent=0.01):
    """PPO-Lagrangian with the hybrid action (H-PPO update) on SMDP decision epochs.  Returns net, history, shadow
    prices averaged over the last `avg_last` iterations (as multi_mtd_ppo.train)."""
    torch.manual_seed(seed)
    K = len(RESOURCES)
    net = HybridNet(env.obs_dim, K, len(env.stat), len(env.hyb))
    opt = torch.optim.Adam(net.parameters(), lr=lr)
    lam, hist, lam_hist = np.zeros(K), [], []
    for it in range(iters):
        B = {k: [] for k in ("o", "as", "am", "z", "ms", "mm", "lpd", "lpc", "set")}
        R, C, D, TAU, br, use_ep, n_dec, n_mov = [], [], [], [], [], [], [], []
        for _ in range(eps_per_iter):
            o, done, u_sum, n = env.reset(), False, np.zeros(K), 0
            while not done:
                if env.decision_due(o):
                    ms, mmk = _masks(env)
                    with torch.no_grad():
                        ds, dm, dc, _, _ = _dists(net, torch.as_tensor(o), ms, mmk)
                        a_s, a_m, z = ds.sample(), dm.sample(), dc.sample()
                        is_set = (a_m == SET).float()
                        lpd = float(ds.log_prob(a_s).sum() + dm.log_prob(a_m).sum())
                        lpc = float((dc.log_prob(z) * is_set).sum())
                    for k_, v_ in (("o", o), ("as", a_s.numpy()), ("am", a_m.numpy()), ("z", z.numpy()),
                                   ("ms", ms.numpy()), ("mm", mmk.numpy()), ("lpd", lpd), ("lpc", lpc),
                                   ("set", is_set.numpy())):
                        B[k_].append(v_)
                    R.append(0.0); C.append(np.zeros(K)); D.append(False); TAU.append(0)
                    act = _act(env, a_s.numpy(), a_m.numpy(), z.numpy())
                else:
                    act = env.hold()
                o2, r, u, done, info = env.step(act)
                g = gamma ** TAU[-1]
                R[-1] += g * r
                C[-1] = C[-1] + g * u / env.horizon
                TAU[-1] += 1
                D[-1] = done
                u_sum += u; n += 1
                o = o2
            br.append(info["breach"]); use_ep.append(u_sum / n)
            n_dec.append(env.n_decisions); n_mov.append(env.n_moves)
        O = torch.as_tensor(np.array(B["o"]))
        AS, AM, Z = (torch.as_tensor(np.array(B[k])) for k in ("as", "am", "z"))
        MS, MMK = torch.as_tensor(np.array(B["ms"])), torch.as_tensor(np.array(B["mm"]))
        LPD, LPC, SETm = torch.as_tensor(B["lpd"]), torch.as_tensor(B["lpc"]), torch.as_tensor(np.array(B["set"]))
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
                lg, lm, mu, ls, v, vc = net(O[idx])
                ds = torch.distributions.Categorical(logits=lg.masked_fill(~MS[idx], -1e9))
                dm = torch.distributions.Categorical(logits=lm.masked_fill(~MMK[idx], -1e9))
                dc = torch.distributions.Normal(mu, ls.exp())
                lpd = ds.log_prob(AS[idx]).sum(-1) + dm.log_prob(AM[idx]).sum(-1)
                lpc = (dc.log_prob(Z[idx]) * SETm[idx]).sum(-1)
                a_ = adv[idx]
                rd, rc = torch.exp(lpd - LPD[idx]), torch.exp(lpc - LPC[idx])
                # H-PPO: one clipped surrogate per policy, shared advantage
                l_d = -torch.min(rd * a_, rd.clamp(1 - clip, 1 + clip) * a_).mean()
                l_c = -torch.min(rc * a_, rc.clamp(1 - clip, 1 + clip) * a_).mean()
                l_v = ((v - ret_r[idx]) ** 2).mean() + ((vc - ret_c[idx]) ** 2).mean()
                h_ = ds.entropy().sum(-1).mean() + dm.entropy().sum(-1).mean() + dc.entropy().sum(-1).mean() * 0.1
                opt.zero_grad()
                (l_d + l_c + 0.5 * l_v - ent * h_).backward()
                nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                opt.step()
        hist.append({"it": it, "breach": float(np.mean(br)), "decisions_per_ep": float(np.mean(n_dec)),
                     "moves_per_ep": float(np.mean(n_mov)),
                     **{f"use_{k}": float(x) for k, x in zip(RESOURCES, use)},
                     **{f"lambda_{k}": float(x) for k, x in zip(RESOURCES, lam)}})
    return net, hist, np.mean(lam_hist[-avg_last:], 0)


# ------------------------------------------------------------------------------------------- FlipIt baseline
def flipit_policy(P, stat_lv):
    """random-phase periodic play: at the start set each moving mechanism to its period P[h] (None = off; the phase
    is the episode's uniform phase draw) and the static mechanisms to stat_lv; never react afterwards"""
    def pol(o, env, rng):
        if env.t > 0:
            return env.hold()
        lv = np.zeros(M, dtype=int)
        lv[env.stat] = np.asarray(stat_lv)[env.stat]
        mode = np.array([OFF if p is None else SET for p in P])
        return {"lv": lv, "mode": mode, "P": np.array([np.nan if p is None else p for p in P], dtype=float)}
    return pol


def period_grid(env, n=6):
    return list(np.geomspace(env.p_min, env.p_max, n))


def best_flipit(env, budgets, stat_lv, reps=4, grid=None, passes=2):
    """best budget-feasible random-phase periodic strategy on the training runs: coordinate search over each moving
    mechanism's period (or off), static mechanisms fixed at stat_lv (the best static vector)"""
    grid = grid or period_grid(env)
    P = [period(LEVELS[stat_lv[i]]) if stat_lv[i] > 0 else None for i in env.hyb]
    ev = mm.evaluate(env, flipit_policy(P, stat_lv), runs=env.train_runs, reps=reps, budgets=budgets)
    best = (ev["breach"] if ev["feasible_all"] else np.inf, P, ev)
    for _ in range(passes):
        for h in range(len(env.hyb)):
            for p in [None] + grid:
                cand = list(best[1]); cand[h] = p
                ev = mm.evaluate(env, flipit_policy(cand, stat_lv), runs=env.train_runs, reps=reps, budgets=budgets)
                if ev["feasible_all"] and ev["breach"] < best[0] - 1e-9:
                    best = (ev["breach"], cand, ev)
    return best[1], best[2]
