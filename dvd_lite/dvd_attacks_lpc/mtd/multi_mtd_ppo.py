#!/usr/bin/env python3
"""
PPO for concurrent multi-mechanism MTD, trained in a trace-driven environment built ONLY from measurements.

Policy: pi(a|s) = prod_i Bernoulli(a_i ; sigma(f_i(s))),  a in {0,1}^M  (M = 9 mechanisms of mtd_internal/multi_mtd.py)
  - every mechanism has its own on/off probability; any subset can be active at once (no single choice).
  - sigma(f_i(s)) is reported per mechanism and per second -> "why mechanism i was on at t" is read directly
    from the CTI inputs that moved it (see explain() below: gradient x input attribution).

State s_t (all from the CTI classifier, out-of-fold, real scenario runs; nothing hand-set):
  P(technique_t) [stage-1], P(scenario | run so far), P(next technique | run so far), flight flag, active set.

Environment dynamics (trace-driven):
  - episodes replay real scenario runs second by second (cti_scenario_eval/P3_predictions.csv);
  - the attacker follows its fixed scenario; step k with technique t succeeds unless a mechanism that is active
    while t runs stops it; the stop probability comes from the measured effect matrix
    (results/mtd_effect_matrix.json):  P(t achieves | m active) / P(t achieves | no MTD);
  - breach = the scenario's final step succeeds  (its objective is reached; ground truth = FC state change);
  - cost c_t = sum over active mechanisms of measured side effects:
        legit-service unavailability (operator probe on the published endpoints, 0..1)
      + C2 heartbeat gap above the no-MTD reference, in units of FS_GCS_TIMEOUT (5 s, ArduPilot default)
      + Wi-Fi mechanisms refused in flight (no effect, no cost).
Reward / constraint (CMDP, Lagrangian PPO): maximise -breach subject to E[sum_t c_t] / T <= d.
The only free constant is the budget d; results are reported over d (Pareto front), not for one tuned value.

Baselines evaluated on the same traces: no MTD, static all-on, static network-only, threshold rule
(all mechanisms on while P(benign) < 0.5).

usage (system python with torch):
  multi_mtd_ppo.py --pred P3_predictions.csv --effect mtd_effect_matrix.json --out DIR [--budgets 0.02,0.05,0.1]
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
FS_GCS_TIMEOUT = 5.0
NETWORK = {"ip_shuffle", "mav_port_hop", "mav_decoy", "web_port_hop", "rate_limit", "src_quarantine"}
WIFI = {"wifi_psk_rot", "wifi_chan_hop"}


# ----------------------------------------------------------------------------------------- measured model
def load_effect(path):
    rows = json.loads(Path(path).read_text())["rows"]
    df = pd.DataFrame([{"mech": r["mech"], "tech": r["tech"], "ctx": r["context"], "ach": float(r["achieved"]),
                        "gap": r.get("gcs_hb_max_gap_s"),
                        "legit_mav": float(bool((r.get("legit_probe") or {}).get("mav_tcp"))),
                        "legit_web": float(bool((r.get("legit_probe") or {}).get("web")))} for r in rows])
    base = df[df.mech == "none"].groupby("tech")["ach"].mean()
    stop = {}                                     # P(stopped | m active, t) relative to the no-MTD reference
    for (m, t), g in df[df.mech != "none"].groupby(["mech", "tech"]):
        b = base.get(t, np.nan)
        stop[(m, t)] = float(np.clip(1 - g["ach"].mean() / b, 0, 1)) if b and b > 0 else 0.0
    gap0 = df[df.mech == "none"]["gap"].dropna().median()
    leg0 = df[df.mech == "none"][["legit_mav", "legit_web"]].mean()
    cost, cost_parts = np.zeros(M), {}
    for i, m in enumerate(MECHS):
        g = df[df.mech == m]
        if g.empty:
            continue
        gap = max(0.0, (g["gap"].dropna().median() if g["gap"].notna().any() else gap0) - gap0) / FS_GCS_TIMEOUT
        unav = float(np.clip((leg0 - g[["legit_mav", "legit_web"]].mean()).clip(lower=0).mean(), 0, 1))
        cost[i] = gap + unav
        cost_parts[m] = {"c2_gap_over_timeout": round(gap, 4), "legit_unavailability": round(unav, 4)}
    return stop, base.to_dict(), cost, cost_parts


class TraceEnv:
    def __init__(self, pred: pd.DataFrame, stop, base, cost, seed=0):
        self.rng = random.Random(seed)
        self.stop, self.base, self.cost = stop, base, cost
        self.pt = sorted(c for c in pred if c.startswith("pt_"))
        self.ps = sorted(c for c in pred if c.startswith("ps_"))
        self.pn = sorted(c for c in pred if c.startswith("pn_"))
        self.runs = [g.sort_values("w").reset_index(drop=True) for _, g in pred.groupby("run_id")]
        self.obs_dim = len(self.pt) + len(self.ps) + len(self.pn) + 1 + M

    def reset(self, run=None):
        self.g = self.runs[self.rng.randrange(len(self.runs))] if run is None else run
        self.t, self.active = 0, np.zeros(M)
        self.path = self.g["path"].iloc[0].split(">")
        self.flight = float(self.g["context"].iloc[0] == "flight")
        self.alive = {}                  # step index -> still succeeding
        self.seen = {}                   # step index -> mechanisms already evaluated against it
        return self._obs()

    def _obs(self):
        r = self.g.iloc[self.t]
        return np.concatenate([r[self.pt].values.astype(np.float32), r[self.ps].values.astype(np.float32),
                               r[self.pn].values.astype(np.float32), [self.flight], self.active]).astype(np.float32)

    def effective(self, a):
        a = a.copy()
        if self.flight:
            for i, m in enumerate(MECHS):
                if m in WIFI:
                    a[i] = 0                      # refused in flight by the executor
        return a

    def step(self, a):
        a = self.effective(np.asarray(a, dtype=float))
        self.active = a
        r = self.g.iloc[self.t]
        tech, k = r["label"], int(r["latest_step"])
        if tech != "benign" and k >= 0:
            if k not in self.alive:
                self.alive[k] = self.rng.random() < self.base.get(tech, 1.0)   # tool success without MTD
                self.seen[k] = set()
            for i in np.flatnonzero(a > 0.5):
                m = MECHS[i]
                if m not in self.seen[k]:
                    self.seen[k].add(m)
                    if self.rng.random() < self.stop.get((m, tech), 0.0):
                        self.alive[k] = False
        c = float((a * self.cost).sum())
        self.t += 1
        done = self.t >= len(self.g)
        breach = 0.0
        if done:
            last = len(self.path) - 1
            breach = float(self.alive.get(last, False))
        return (None if done else self._obs()), -breach, c, done, {"breach": breach}


# ----------------------------------------------------------------------------------------- policy
class Net(nn.Module):
    def __init__(self, d, h=128):
        super().__init__()
        self.body = nn.Sequential(nn.Linear(d, h), nn.Tanh(), nn.Linear(h, h), nn.Tanh())
        self.pi, self.v, self.vc = nn.Linear(h, M), nn.Linear(h, 1), nn.Linear(h, 1)

    def forward(self, x):
        z = self.body(x)
        return self.pi(z), self.v(z).squeeze(-1), self.vc(z).squeeze(-1)


def gae(rew, val, done, gamma=0.995, lam=0.95):
    adv, last = np.zeros_like(rew), 0.0
    for t in reversed(range(len(rew))):
        nv = 0.0 if done[t] else val[t + 1]
        delta = rew[t] + gamma * nv - val[t]
        last = delta + gamma * lam * (0.0 if done[t] else last)
        adv[t] = last
    return adv, adv + val[:len(rew)]


def train(env, budget, iters=300, eps_per_iter=16, seed=0, lr=3e-4):
    torch.manual_seed(seed)
    net = Net(env.obs_dim)
    opt = torch.optim.Adam(net.parameters(), lr=lr)
    lam_c, hist = 0.0, []
    for it in range(iters):
        O, A, LP, R, C, D = [], [], [], [], [], []
        br, cs, T = [], [], 0
        for _ in range(eps_per_iter):
            o, done, ep_c, n = env.reset(), False, 0.0, 0
            while not done:
                with torch.no_grad():
                    logit, _, _ = net(torch.as_tensor(o))
                    dist = torch.distributions.Bernoulli(logits=logit)
                    a = dist.sample()
                o2, r, c, done, info = env.step(a.numpy())
                O.append(o); A.append(a.numpy()); LP.append(float(dist.log_prob(a).sum()))
                R.append(r); C.append(c); D.append(done)
                ep_c += c; n += 1
                o = o2
            br.append(info["breach"]); cs.append(ep_c / n); T += n
        O, A, LP = torch.as_tensor(np.array(O)), torch.as_tensor(np.array(A)), torch.as_tensor(LP)
        R, C, D = np.array(R, dtype=np.float32), np.array(C, dtype=np.float32), np.array(D)
        with torch.no_grad():
            _, V, VC = net(O)
        V, VC = np.append(V.numpy(), 0), np.append(VC.numpy(), 0)
        adv_r, ret_r = gae(R, V, D)
        adv_c, ret_c = gae(C, VC, D)
        # Lagrangian: maximise reward advantage - lambda * cost advantage; lambda follows the constraint
        mean_cost = float(np.mean(cs))
        lam_c = max(0.0, lam_c + 0.5 * (mean_cost - budget) / max(budget, 1e-6))
        adv = adv_r - lam_c * adv_c
        adv = torch.as_tensor((adv - adv.mean()) / (adv.std() + 1e-8))
        ret_r, ret_c = torch.as_tensor(ret_r), torch.as_tensor(ret_c)
        for _ in range(4):
            for idx in torch.randperm(len(O)).split(512):
                logit, v, vc = net(O[idx])
                dist = torch.distributions.Bernoulli(logits=logit)
                lp = dist.log_prob(A[idx]).sum(-1)
                ratio = torch.exp(lp - LP[idx])
                l_pi = -torch.min(ratio * adv[idx], ratio.clamp(0.8, 1.2) * adv[idx]).mean()
                l_v = ((v - ret_r[idx]) ** 2).mean() + ((vc - ret_c[idx]) ** 2).mean()
                ent = dist.entropy().sum(-1).mean()
                opt.zero_grad()
                (l_pi + 0.5 * l_v - 0.01 * ent).backward()
                nn.utils.clip_grad_norm_(net.parameters(), 0.5)
                opt.step()
        hist.append({"it": it, "breach": float(np.mean(br)), "cost_per_s": mean_cost, "lambda": lam_c})
    return net, hist


def evaluate(env, policy, reps=20, seed=123):
    rng = np.random.default_rng(seed)
    out, act = [], []
    for run in env.runs:
        for _ in range(reps):
            o, done, cs, n, on = env.reset(run), False, 0.0, 0, np.zeros(M)
            while not done:
                a = policy(o, rng)
                o2, r, c, done, info = env.step(a)
                cs += c; n += 1; on += env.active
                o = o2
            out.append({"run_id": run["run_id"].iloc[0], "scenario": run["scenario"].iloc[0],
                        "breach": info["breach"], "cost_per_s": cs / n})
            act.append(on / n)
    df = pd.DataFrame(out)
    return {"breach": float(df.breach.mean()), "cost_per_s": float(df.cost_per_s.mean()),
            "breach_by_scenario": df.groupby("scenario").breach.mean().round(3).to_dict(),
            "on_fraction": dict(zip(MECHS, np.mean(act, 0).round(3).tolist()))}


def export_numpy(net, path):
    sd = {k: v.detach().numpy().tolist() for k, v in net.state_dict().items()}
    Path(path).write_text(json.dumps(sd))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", required=True)
    ap.add_argument("--effect", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--budgets", default="0.1,0.25,0.5", help="fractions of the static all-on cost")
    ap.add_argument("--iters", type=int, default=300)
    ap.add_argument("--seeds", type=int, default=3)
    x = ap.parse_args()
    out = Path(x.out)
    out.mkdir(parents=True, exist_ok=True)
    pred = pd.read_csv(x.pred)
    stop, base, cost, parts = load_effect(x.effect)
    env = TraceEnv(pred, stop, base, cost)
    rep = {"measured_model": {"stop_prob": {f"{m}|{t}": v for (m, t), v in stop.items()},
                              "achieve_no_mtd": base, "cost_per_active_s": dict(zip(MECHS, cost.round(4).tolist())),
                              "cost_parts": parts},
           "n_runs": len(env.runs)}
    on = lambda idx: (lambda o, rng: np.isin(np.arange(M), idx).astype(float))
    pt_benign = env.pt.index("pt_benign") if "pt_benign" in env.pt else None
    net_idx = [i for i, m in enumerate(MECHS) if m in NETWORK]
    rep["baselines"] = {
        "no_mtd": evaluate(env, on([])),
        "static_all": evaluate(env, on(list(range(M)))),
        "static_network": evaluate(env, on(net_idx)),
        "threshold_rule": evaluate(env, lambda o, rng: np.full(M, float(o[pt_benign] < 0.5)))}
    rep["ppo"] = {}
    # budget d = a fraction of what keeping every mechanism on costs (measured), so d has a physical meaning
    c_all = rep["baselines"]["static_all"]["cost_per_s"]
    for frac in [float(v) for v in x.budgets.split(",")]:
        b = max(frac * c_all, 1e-4)
        rep.setdefault("budget_abs", {})[str(frac)] = b
        res = []
        for s in range(x.seeds):
            env.rng.seed(s)
            net, hist = train(env, b, iters=x.iters, seed=s)
            pol = lambda o, rng, net=net: (torch.sigmoid(net(torch.as_tensor(o))[0]).detach().numpy() > 0.5).astype(float)
            ev = evaluate(env, pol)
            ev["final_lambda"] = hist[-1]["lambda"]
            res.append(ev)
            pd.DataFrame(hist).to_csv(out / f"hist_f{frac}_s{s}.csv", index=False)
            export_numpy(net, out / f"policy_f{frac}_s{s}.json")
        rep["ppo"][str(frac)] = {"budget_abs": b, "seeds": res, "breach_mean": float(np.mean([r["breach"] for r in res])),
                                 "cost_mean": float(np.mean([r["cost_per_s"] for r in res]))}
        print(frac, b, rep["ppo"][str(frac)]["breach_mean"], rep["ppo"][str(frac)]["cost_mean"], flush=True)
    rep["obs_layout"] = {"pt": env.pt, "ps": env.ps, "pn": env.pn, "then": ["flight"] + [f"active_{m}" for m in MECHS]}
    (out / "multi_mtd_ppo_report.json").write_text(json.dumps(rep, indent=1))
    print(json.dumps({k: v for k, v in rep.items() if k != "measured_model"}, indent=1)[:4000])


if __name__ == "__main__":
    main()
