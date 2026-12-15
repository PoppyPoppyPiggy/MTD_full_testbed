#!/usr/bin/env python3
"""
MTD intensity as resource-constrained optimisation on a drone, solved with multi-constraint Lagrangian PPO.
Everything the environment uses is measured on the testbed; nothing is a hand-set weight.

Problem
  The drone has limited resources: companion-computer (CC) CPU, C2 link capacity, C2 continuity (the autopilot's
  GCS failsafe fires after FS_GCS_TIMEOUT = 5 s of silence), autopilot parameter-write load, and availability
  of the published endpoints to legitimate operator tools.  Every MTD mechanism, at every intensity, consumes
  some of each.  The defender chooses, every second, an intensity level for EVERY mechanism at once:

      max_pi   - P(objective of the running scenario is reached)
      s.t.     E[ mean_t u_k(a_t) ] <= B_k      for each resource k           (soft, Lagrangian)
               c2_gap(a_t) < FS_GCS_TIMEOUT    in flight                      (hard, action mask)

  a_t = (l_1 .. l_M), l_i in LEVELS = {0 (off), 0.5, 0.75, 1.0}; policy = product of independent categoricals,
  so any combination of mechanisms and intensities can be active together (no single choice).
  The Lagrange multiplier lambda_k of resource k is its SHADOW PRICE: how much breach probability one more unit
  of that resource would buy.  Reported per budget setting -> which resource is the binding constraint.

Measured inputs
  results/mtd_resource_costs.json   (mtd_internal/measure_mtd_resources.py)  u_k(m, level) per resource,
                                    minus the no-MTD reference; additive over mechanisms
  results/mtd_effect_matrix.json    (mtd_internal/measure_mtd_effect.py)     P(t achieves | m at level) vs no MTD
  results/cti_scenario_eval/P3_predictions.csv  out-of-fold CTI outputs on real scenario runs (the state)

Intensity -> effect
  Static mechanisms (rate_limit strictness, quarantine, decoy): stop probability measured per level
  ("rate_limit@0.5" rows) where available, else the level-1.0 value.
  Moving mechanisms (address / port / PSK / channel / stream re-randomisation): intensity sets the period
  T(l) = 220 - 200 l seconds.  An attacker that re-discovers the asset every h seconds is stopped only if a move
  happens between its discovery and its use: P = 1 - exp(-h / T(l)).  The scripted DVD attacker never
  re-discovers moved endpoints (its recon covers the published ports only), i.e. h = inf: any activation stops it
  and intensity buys nothing but cost.  --rediscover-s h evaluates attackers that do re-discover.

Budgets B_k are fractions of what every mechanism at full intensity consumes (measured), reported as a grid.

usage (system python with torch):
  multi_mtd_ppo.py --pred P3.csv --effect effect.json --resources resources.json --out DIR
                   [--budgets 0.1,0.25,0.5] [--rediscover-s 60]
"""
import argparse
import json
import math
import random
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn

MECHS = ["ip_shuffle", "mav_port_hop", "mav_decoy", "web_port_hop", "rate_limit", "src_quarantine",
         "fc_stream_div", "wifi_psk_rot", "wifi_chan_hop"]
M = len(MECHS)
LEVELS = [0.0, 0.5, 0.75, 1.0]
L = len(LEVELS)
MOVING = {"ip_shuffle", "mav_port_hop", "web_port_hop", "fc_stream_div", "wifi_psk_rot", "wifi_chan_hop"}
WIFI = {"wifi_psk_rot", "wifi_chan_hop"}
NETWORK = {"ip_shuffle", "mav_port_hop", "mav_decoy", "web_port_hop", "rate_limit", "src_quarantine"}
RESOURCES = ["cc_cpu_s", "c2_bytes_s", "legit_unavail", "fc_param_writes_per_min"]
FS_GCS_TIMEOUT = 5.0


def period(l):
    return 220.0 - 200.0 * l


# ----------------------------------------------------------------------------------------- measured model
def load_resources(path):
    rows = pd.DataFrame(json.loads(Path(path).read_text())["rows"])
    U = np.zeros((M, L, len(RESOURCES)))            # extra usage per second, over the no-MTD reference
    gap = np.zeros((M, L))                           # worst C2 heartbeat gap with the mechanism at that level
    for ctx in ("flight", "ground"):
        ref = rows[(rows.mech == "none") & (rows.context == ctx)]
        if ref.empty:
            continue
        r0 = ref[RESOURCES].astype(float).median()
        for i, m in enumerate(MECHS):
            g = rows[(rows.mech == m) & (rows.context == ctx)]
            for j, l in enumerate(LEVELS[1:], start=1):
                gl = g[np.isclose(g.level.astype(float), l)]
                if gl.empty:
                    continue
                U[i, j] = np.clip(gl[RESOURCES].astype(float).median().values - r0.values, 0, None)
                gap[i, j] = float(gl["c2_gap_s"].astype(float).max())
    return U, gap


def load_effect(path):
    rows = json.loads(Path(path).read_text())["rows"]
    df = pd.DataFrame([{"mech": r["mech"], "tech": r["tech"], "ach": float(r["achieved"])} for r in rows])
    base = df[df.mech == "none"].groupby("tech")["ach"].mean()
    S = {}
    for spec, g in df[df.mech != "none"].groupby("mech"):
        name, _, lvl = spec.partition("@")
        lvl = float(lvl) if lvl else 1.0
        for t, gt in g.groupby("tech"):
            b = base.get(t, np.nan)
            S[(name, lvl, t)] = float(np.clip(1 - gt["ach"].mean() / b, 0, 1)) if b and b > 0 else 0.0
    return S, base.to_dict()


class TraceEnv:
    def __init__(self, pred, S, base, U, gap, rediscover_s=None, seed=0):
        self.rng = random.Random(seed)
        self.S, self.base, self.U, self.gap, self.h = S, base, U, gap, rediscover_s
        self.pt = sorted(c for c in pred if c.startswith("pt_"))
        self.ps = sorted(c for c in pred if c.startswith("ps_"))
        self.pn = sorted(c for c in pred if c.startswith("pn_"))
        self.runs = [g.sort_values("w").reset_index(drop=True) for _, g in pred.groupby("run_id")]
        self.obs_dim = len(self.pt) + len(self.ps) + len(self.pn) + 1 + M
        self.scale = np.maximum(U[:, -1].sum(0), 1e-9)   # all mechanisms at full intensity, per resource

    def stop_p(self, m, l, t):
        if (m, l, t) in self.S:
            p = self.S[(m, l, t)]
        else:
            p = self.S.get((m, 1.0, t), 0.0)
        if m in MOVING and self.h is not None:
            p *= 1 - math.exp(-self.h / period(l))
        return p

    def mask(self, flight):
        """allowed levels per mechanism: in flight, no level whose measured C2 gap reaches the failsafe timeout"""
        mk = np.ones((M, L), dtype=bool)
        if flight:
            for i, m in enumerate(MECHS):
                for j in range(1, L):
                    if m in WIFI or self.gap[i, j] >= FS_GCS_TIMEOUT:
                        mk[i, j] = False
        return mk

    def reset(self, run=None):
        self.g = self.runs[self.rng.randrange(len(self.runs))] if run is None else run
        self.t, self.lv = 0, np.zeros(M, dtype=int)
        self.path = self.g["path"].iloc[0].split(">")
        self.flight = float(self.g["context"].iloc[0] == "flight")
        self.alive, self.seen = {}, {}
        return self._obs()

    def _obs(self):
        r = self.g.iloc[self.t]
        return np.concatenate([r[self.pt].values, r[self.ps].values, r[self.pn].values, [self.flight],
                               np.array(LEVELS)[self.lv]]).astype(np.float32)

    def step(self, lv):
        lv = np.where(self.mask(self.flight)[np.arange(M), lv], lv, 0)
        self.lv = lv
        r = self.g.iloc[self.t]
        tech, k = r["label"], int(r["latest_step"])
        if tech != "benign" and k >= 0:
            if k not in self.alive:
                self.alive[k] = self.rng.random() < self.base.get(tech, 1.0)
                self.seen[k] = set()
            for i in np.flatnonzero(lv > 0):
                key = (MECHS[i], LEVELS[lv[i]])
                if key not in self.seen[k]:
                    self.seen[k].add(key)
                    if self.rng.random() < self.stop_p(MECHS[i], LEVELS[lv[i]], tech):
                        self.alive[k] = False
        use = self.U[np.arange(M), lv].sum(0) / self.scale            # resource use, fraction of the maximum
        self.t += 1
        done = self.t >= len(self.g)
        breach = float(self.alive.get(len(self.path) - 1, False)) if done else 0.0
        return (None if done else self._obs()), -breach, use, done, {"breach": breach}


# ----------------------------------------------------------------------------------------- policy
class Net(nn.Module):
    def __init__(self, d, K, h=128):
        super().__init__()
        self.body = nn.Sequential(nn.Linear(d, h), nn.Tanh(), nn.Linear(h, h), nn.Tanh())
        self.pi, self.v, self.vc = nn.Linear(h, M * L), nn.Linear(h, 1), nn.Linear(h, K)

    def forward(self, x):
        z = self.body(x)
        return self.pi(z).view(*x.shape[:-1], M, L), self.v(z).squeeze(-1), self.vc(z)


def gae(rew, val, done, gamma=0.995, lam=0.95):
    adv, last = np.zeros_like(rew), np.zeros_like(rew[0])
    for t in reversed(range(len(rew))):
        nv = 0.0 if done[t] else val[t + 1]
        delta = rew[t] + gamma * nv - val[t]
        last = delta + gamma * lam * (0.0 if done[t] else last)
        adv[t] = last
    return adv, adv + val[:len(rew)]


def train(env, budgets, iters=300, eps_per_iter=16, seed=0, lr=3e-4, eta=0.5):
    torch.manual_seed(seed)
    K = len(RESOURCES)
    net = Net(env.obs_dim, K)
    opt = torch.optim.Adam(net.parameters(), lr=lr)
    lam, hist = np.zeros(K), []
    for it in range(iters):
        O, A, LP, R, C, D, MK = [], [], [], [], [], [], []
        br, use_ep = [], []
        for _ in range(eps_per_iter):
            o, done, u_sum, n = env.reset(), False, np.zeros(K), 0
            mk = torch.as_tensor(env.mask(env.flight))
            while not done:
                with torch.no_grad():
                    logit, _, _ = net(torch.as_tensor(o))
                    dist = torch.distributions.Categorical(logits=logit.masked_fill(~mk, -1e9))
                    a = dist.sample()
                o2, r, u, done, info = env.step(a.numpy())
                O.append(o); A.append(a.numpy()); LP.append(float(dist.log_prob(a).sum())); MK.append(mk.numpy())
                R.append(r); C.append(u); D.append(done)
                u_sum += u; n += 1
                o = o2
            br.append(info["breach"]); use_ep.append(u_sum / n)
        O, A, LP, MKt = (torch.as_tensor(np.array(O)), torch.as_tensor(np.array(A)), torch.as_tensor(LP),
                         torch.as_tensor(np.array(MK)))
        R, C, D = np.array(R, dtype=np.float32), np.array(C, dtype=np.float32), np.array(D)
        with torch.no_grad():
            _, V, VC = net(O)
        V = np.append(V.numpy(), 0)
        VC = np.vstack([VC.numpy(), np.zeros(K)])
        adv_r, ret_r = gae(R, V, D)
        adv_c, ret_c = gae(C, VC, D)
        use = np.mean(use_ep, 0)
        lam = np.maximum(0.0, lam + eta * (use - budgets) / np.maximum(budgets, 1e-6))
        adv = adv_r - (adv_c * lam).sum(1)
        adv = torch.as_tensor((adv - adv.mean()) / (adv.std() + 1e-8))
        ret_r, ret_c = torch.as_tensor(ret_r), torch.as_tensor(ret_c)
        for _ in range(4):
            for idx in torch.randperm(len(O)).split(512):
                logit, v, vc = net(O[idx])
                dist = torch.distributions.Categorical(logits=logit.masked_fill(~MKt[idx], -1e9))
                lp = dist.log_prob(A[idx]).sum(-1)
                ratio = torch.exp(lp - LP[idx])
                l_pi = -torch.min(ratio * adv[idx], ratio.clamp(0.8, 1.2) * adv[idx]).mean()
                l_v = ((v - ret_r[idx]) ** 2).mean() + ((vc - ret_c[idx]) ** 2).mean()
                opt.zero_grad()
                (l_pi + 0.5 * l_v - 0.01 * dist.entropy().sum(-1).mean()).backward()
                nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                opt.step()
        hist.append({"it": it, "breach": float(np.mean(br)), **{f"use_{k}": float(x) for k, x in zip(RESOURCES, use)},
                     **{f"lambda_{k}": float(x) for k, x in zip(RESOURCES, lam)}})
    return net, hist, lam


def evaluate(env, policy, reps=20, seed=123):
    rng = np.random.default_rng(seed)
    out, lvl = [], []
    for run in env.runs:
        for _ in range(reps):
            o, done, u, n, lv_sum = env.reset(run), False, np.zeros(len(RESOURCES)), 0, np.zeros(M)
            while not done:
                o2, r, uu, done, info = env.step(policy(o, env, rng))
                u += uu; n += 1; lv_sum += np.array(LEVELS)[env.lv]
                o = o2
            out.append({"scenario": run["scenario"].iloc[0], "breach": info["breach"], **dict(zip(RESOURCES, u / n))})
            lvl.append(lv_sum / n)
    df = pd.DataFrame(out)
    return {"breach": float(df.breach.mean()), "resource_use": {k: float(df[k].mean()) for k in RESOURCES},
            "breach_by_scenario": df.groupby("scenario").breach.mean().round(3).to_dict(),
            "mean_intensity": dict(zip(MECHS, np.mean(lvl, 0).round(3).tolist()))}


def const(level_idx):
    return lambda o, env, rng: np.where(env.mask(env.flight)[np.arange(M), level_idx], level_idx, 0)


def export_numpy(net, path):
    Path(path).write_text(json.dumps({k: v.detach().numpy().tolist() for k, v in net.state_dict().items()}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", required=True)
    ap.add_argument("--effect", required=True)
    ap.add_argument("--resources", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--budgets", default="0.1,0.25,0.5", help="fractions of the all-mechanisms-at-max use")
    ap.add_argument("--rediscover-s", type=float, default=None)
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--seeds", type=int, default=3)
    x = ap.parse_args()
    out = Path(x.out)
    out.mkdir(parents=True, exist_ok=True)
    pred = pd.read_csv(x.pred)
    S, base = load_effect(x.effect)
    U, gap = load_resources(x.resources)
    env = TraceEnv(pred, S, base, U, gap, rediscover_s=x.rediscover_s)
    rep = {"measured": {"resource_use_per_level": {m: {str(l): dict(zip(RESOURCES, U[i, j].round(5).tolist()))
                                                      for j, l in enumerate(LEVELS)} for i, m in enumerate(MECHS)},
                        "c2_gap_s": {m: dict(zip(map(str, LEVELS), gap[i].round(2).tolist())) for i, m in enumerate(MECHS)},
                        "max_use_all_mechanisms": dict(zip(RESOURCES, env.scale.tolist())),
                        "stop_prob": {f"{m}@{l}|{t}": v for (m, l, t), v in S.items()}, "achieve_no_mtd": base},
           "rediscover_s": x.rediscover_s, "levels": LEVELS, "resources": RESOURCES}
    net_i = np.array([L - 1 if m in NETWORK else 0 for m in MECHS])
    pt_b = env.pt.index("pt_benign")
    rep["baselines"] = {
        "no_mtd": evaluate(env, const(np.zeros(M, dtype=int))),
        "static_all_0.5": evaluate(env, const(np.full(M, 1))),
        "static_all_1.0": evaluate(env, const(np.full(M, L - 1))),
        "static_network_1.0": evaluate(env, const(net_i)),
        "threshold_rule_1.0": evaluate(env, lambda o, env, rng: const(np.full(M, (L - 1) * int(o[pt_b] < 0.5)))(o, env, rng))}
    rep["ppo"] = {}
    for frac in [float(v) for v in x.budgets.split(",")]:
        res = []
        for s in range(x.seeds):
            env.rng.seed(s)
            net, hist, lam = train(env, np.full(len(RESOURCES), frac), iters=x.iters, seed=s)

            def pol(o, env, rng, net=net):
                logit = net(torch.as_tensor(o))[0].detach()
                logit = logit.masked_fill(~torch.as_tensor(env.mask(env.flight)), -1e9)
                return logit.argmax(-1).numpy()
            ev = evaluate(env, pol)
            ev["shadow_price"] = dict(zip(RESOURCES, lam.round(4).tolist()))
            res.append(ev)
            pd.DataFrame(hist).to_csv(out / f"hist_f{frac}_s{s}.csv", index=False)
            export_numpy(net, out / f"policy_f{frac}_s{s}.json")
        rep["ppo"][str(frac)] = {"seeds": res, "breach_mean": float(np.mean([r["breach"] for r in res])),
                                 "resource_use_mean": {k: float(np.mean([r["resource_use"][k] for r in res])) for k in RESOURCES},
                                 "shadow_price_mean": {k: float(np.mean([r["shadow_price"][k] for r in res])) for k in RESOURCES}}
        print(frac, json.dumps(rep["ppo"][str(frac)]["breach_mean"]), flush=True)
    rep["obs_layout"] = {"pt": env.pt, "ps": env.ps, "pn": env.pn,
                         "then": ["flight"] + [f"level_{m}" for m in MECHS], "levels": LEVELS}
    (out / "multi_mtd_ppo_report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: rep[k] for k in ("baselines", "ppo")}, indent=1)[:5000])


if __name__ == "__main__":
    main()
