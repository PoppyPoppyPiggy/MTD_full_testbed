#!/usr/bin/env python3
"""
PPO trainer v11 for the MTD environment v11.  rl_train_v10.py is left untouched.

Fixes against rl_train_v10.py (see docs/TRAINING_EFFICIENCY_ANALYSIS.md, docs/V11_CHANGES.md):
  1. Action squashing: v10 applied tanh to the mean (:197) and again to the sample (:213), stored the
     squashed action, then re-evaluated log-prob treating it as pre-squash (:301/:340) -> ratio 2.28 at
     epoch 0.  v11: Gaussian on pre-squash u (mean unbounded), env action = tanh(u), buffer stores u,
     log-prob(u) with the tanh Jacobian.  Ratio at epoch 0 is exactly 1.
  2. KL estimate (:380): mean(old - new) can be negative.  v11 uses k3 = mean((r - 1) - log r) >= 0 and
     stops the epoch loop when it exceeds target_kl.
  3. Truncation (:1079/:1099): time-limit ends were treated as terminal with V = 0.  v11 bootstraps
     truncated transitions with V(s_T).  (In v11 the mission end is a real terminal: the attacker is
     DEFENDED when the 200 s DVD mission ends, so truncation only occurs if --steps < mission length.)
  4. Update batch (:994): updated every 64 transitions.  v11 collects >= 2048 steps per update,
     minibatch 64, 10 epochs (Appendix C).
  5. Seeding (:976, :1228): --seed was never applied.  v11 seeds python/numpy/torch and gives every
     episode its own environment seed.
  6. Evaluation (:1118): levels drawn with the (reseeded) global random -> [3,3,4,0,0,...].  v11 uses a
     fixed, level-stratified evaluation set (eval_per_level episodes for each of L0-L4, fixed seeds).
  7. Network / schedule to Appendix C: shared trunk 2x256 + LayerNorm + ReLU, actor 256->128->7,
     critic head; entropy coefficient 0.05 -> 0.02 over the curriculum; 5-phase curriculum
     {0},{0,1},{1,2},{2,3},{1,2,3,4} x 100 episodes, then L1-L4.
  8. Value targets are scaled by reward_scale (default 0.01) for the learner only; logged rewards are raw.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.distributions import Normal

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rl_environment_v11 import ACTION_DIM, STATE_DIM, T_MAX, DefenseStrategy, MTDEnvironmentV11  # noqa: E402

LOG2 = float(np.log(2.0))


@dataclass
class ConfigV11:
    strategy: str = "rl_cti"            # rl_cti | rl_nocti
    seed: int = 0
    max_episodes: int = 2000
    max_steps: int = T_MAX
    learning_rate: float = 3e-4
    gamma: float = 0.99
    gae_lambda: float = 0.95
    clip_ratio: float = 0.2
    value_coeff: float = 0.5
    entropy_start: float = 0.05
    entropy_end: float = 0.02
    max_grad_norm: float = 0.5
    update_epochs: int = 10
    minibatch_size: int = 64
    rollout_steps: int = 2048
    target_kl: float = 0.02
    reward_scale: float = 0.01
    hidden: int = 256
    curriculum: List[List[int]] = field(default_factory=lambda: [[0], [0, 1], [1, 2], [2, 3], [1, 2, 3, 4]])
    curriculum_episodes: int = 100
    full_levels: List[int] = field(default_factory=lambda: [1, 2, 3, 4])
    eval_interval: int = 100
    eval_per_level: int = 10
    out_dir: str = "runs/v10fix/rl_cti/seed_0"


# ----------------------------------------------------------------------------- network
class ActorCritic(nn.Module):
    def __init__(self, sdim: int, adim: int, h: int = 256):
        super().__init__()
        self.trunk = nn.Sequential(nn.Linear(sdim, h), nn.LayerNorm(h), nn.ReLU(),
                                   nn.Linear(h, h), nn.LayerNorm(h), nn.ReLU())
        self.actor = nn.Sequential(nn.Linear(h, 128), nn.ReLU(), nn.Linear(128, adim))
        self.critic = nn.Sequential(nn.Linear(h, 128), nn.ReLU(), nn.Linear(128, 1))
        self.log_std = nn.Parameter(torch.full((adim,), -0.5))
        nn.init.orthogonal_(self.actor[-1].weight, 0.01)
        nn.init.zeros_(self.actor[-1].bias)

    def dist_value(self, s: torch.Tensor):
        z = self.trunk(s)
        std = self.log_std.clamp(-5.0, 1.0).exp().expand(s.shape[0], -1)
        return Normal(self.actor(z), std), self.critic(z).squeeze(-1)

    @staticmethod
    def logp(dist: Normal, u: torch.Tensor) -> torch.Tensor:
        # log pi(tanh(u)) = log N(u) - sum log(1 - tanh(u)^2), stable form
        return dist.log_prob(u).sum(-1) - (2.0 * (LOG2 - u - F.softplus(-2.0 * u))).sum(-1)


# ----------------------------------------------------------------------------- buffer
class Rollout:
    def __init__(self):
        self.s, self.u, self.logp, self.r, self.v, self.done, self.boot = [], [], [], [], [], [], []

    def add(self, s, u, logp, r, v, done, boot_v):
        self.s.append(s); self.u.append(u); self.logp.append(logp); self.r.append(r)
        self.v.append(v); self.done.append(done); self.boot.append(boot_v)

    def __len__(self):
        return len(self.r)

    def gae(self, gamma: float, lam: float):
        """done[t]: episode ended after t (terminal or truncated); boot[t]: V(s_{t+1}) to use when the
        episode was truncated (0 for a true terminal); for a non-final step the next value is v[t+1]."""
        n = len(self.r)
        adv = np.zeros(n, dtype=np.float32)
        last = 0.0
        for t in reversed(range(n)):
            if self.done[t]:
                next_v, nonterm = self.boot[t], 0.0
            else:
                next_v, nonterm = self.v[t + 1], 1.0
            delta = self.r[t] + gamma * next_v - self.v[t]
            last = delta + gamma * lam * nonterm * last
            adv[t] = last
        ret = adv + np.asarray(self.v, dtype=np.float32)
        return adv, ret


# ----------------------------------------------------------------------------- helpers
def git_hash() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=Path(__file__).parent,
                                       stderr=subprocess.DEVNULL).decode().strip()
    except Exception:
        return "unknown"


def seed_all(seed: int):
    random.seed(seed); np.random.seed(seed); torch.manual_seed(seed)


def make_env(cfg: ConfigV11, strategy: Optional[DefenseStrategy] = None) -> MTDEnvironmentV11:
    return MTDEnvironmentV11(strategy=strategy or DefenseStrategy.RL_CTI, seed=cfg.seed,
                             max_steps=cfg.max_steps, use_cti=(cfg.strategy != "rl_nocti"))


def episode_levels(cfg: ConfigV11, ep: int) -> List[int]:
    ph = ep // cfg.curriculum_episodes
    return cfg.curriculum[ph] if ph < len(cfg.curriculum) else cfg.full_levels


def entropy_coef(cfg: ConfigV11, ep: int) -> float:
    span = cfg.curriculum_episodes * len(cfg.curriculum)
    f = min(1.0, ep / max(1, span))
    return cfg.entropy_start + f * (cfg.entropy_end - cfg.entropy_start)


def eval_seeds(cfg: ConfigV11):
    # fixed held-out seeds, disjoint from training seeds (training uses seed*1e6 + episode)
    return [(lv, 900_000_000 + 1000 * lv + k) for lv in range(5) for k in range(cfg.eval_per_level)]


# ----------------------------------------------------------------------------- PPO update
def ppo_update(net, opt, buf: Rollout, cfg: ConfigV11, ent_coef: float) -> Dict[str, float]:
    adv, ret = buf.gae(cfg.gamma, cfg.gae_lambda)
    s = torch.as_tensor(np.asarray(buf.s), dtype=torch.float32)
    u = torch.as_tensor(np.asarray(buf.u), dtype=torch.float32)
    old = torch.as_tensor(np.asarray(buf.logp), dtype=torch.float32)
    adv_t = torch.as_tensor(adv)
    adv_t = (adv_t - adv_t.mean()) / (adv_t.std() + 1e-8)
    ret_t = torch.as_tensor(ret)
    n = len(buf)
    stats = {"ratio_epoch0_mean": None, "kl": 0.0, "epochs": 0, "clipfrac": 0.0, "pl": 0.0, "vl": 0.0, "ent": 0.0}
    for epoch in range(cfg.update_epochs):
        perm = torch.randperm(n)
        kls, ratios, clips = [], [], []
        for i in range(0, n, cfg.minibatch_size):
            idx = perm[i:i + cfg.minibatch_size]
            dist, v = net.dist_value(s[idx])
            lp = ActorCritic.logp(dist, u[idx])
            logr = lp - old[idx]
            r = logr.exp()
            pl = -torch.min(r * adv_t[idx], r.clamp(1 - cfg.clip_ratio, 1 + cfg.clip_ratio) * adv_t[idx]).mean()
            vl = F.mse_loss(v, ret_t[idx])
            ent = dist.entropy().sum(-1).mean()
            loss = pl + cfg.value_coeff * vl - ent_coef * ent
            opt.zero_grad(); loss.backward()
            nn.utils.clip_grad_norm_(net.parameters(), cfg.max_grad_norm)
            opt.step()
            with torch.no_grad():
                kls.append(((r - 1) - logr).mean().item())
                ratios.append(r.mean().item())
                clips.append(((r - 1).abs() > cfg.clip_ratio).float().mean().item())
            stats.update(pl=pl.item(), vl=vl.item(), ent=ent.item())
        if epoch == 0:
            stats["ratio_epoch0_mean"] = float(np.mean(ratios))
        stats["kl"], stats["clipfrac"], stats["epochs"] = float(np.mean(kls)), float(np.mean(clips)), epoch + 1
        if stats["kl"] > cfg.target_kl:
            break
    return stats


# ----------------------------------------------------------------------------- evaluation
@torch.no_grad()
def evaluate(net, cfg: ConfigV11) -> Dict[str, float]:
    env = make_env(cfg)
    per_level: Dict[int, List[Dict]] = {lv: [] for lv in range(5)}
    for lv, sd in eval_seeds(cfg):
        env.seeker_level = lv
        s, _ = env.reset(seed=sd)
        ep_r, info, steps = 0.0, {}, 0
        for _ in range(cfg.max_steps):
            dist, _ = net.dist_value(torch.as_tensor(s, dtype=torch.float32)[None])
            a = torch.tanh(dist.mean)[0].numpy()
            s, r, term, trunc, info = env.step(a)
            ep_r += r; steps += 1
            if term or trunc:
                break
        m = env.episode_metrics
        per_level[lv].append({"R": ep_r, "breach": float(m['breach_occurred']),
                              "mttc": float(m['mttc']) if m['breach_occurred'] else float(steps),
                              "cost": float(m['total_cost']), "des": float(m['des']), "cdi": float(m['cdi']),
                              "pdef": float(np.mean(m['defense_probability_history'] or [0.0]))})
    out = {}
    for lv, rows in per_level.items():
        for k in rows[0]:
            out[f"L{lv}_{k}"] = float(np.mean([r[k] for r in rows]))
    for k in ("R", "breach", "mttc", "cost", "des", "cdi", "pdef"):
        out[k] = float(np.mean([out[f"L{lv}_{k}"] for lv in range(5)]))
    return out


# ----------------------------------------------------------------------------- training loop
def train(cfg: ConfigV11, verify_only: bool = False) -> Dict:
    torch.set_num_threads(1)
    seed_all(cfg.seed)
    out = Path(cfg.out_dir); out.mkdir(parents=True, exist_ok=True)
    meta = {"config": asdict(cfg), "git_commit": git_hash(), "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "state_dim": STATE_DIM, "action_dim": ACTION_DIM, "python": sys.version.split()[0],
            "torch": torch.__version__}
    (out / "config.json").write_text(json.dumps(meta, indent=2))

    env = make_env(cfg)
    net = ActorCritic(STATE_DIM, ACTION_DIM, cfg.hidden)
    opt = torch.optim.Adam(net.parameters(), lr=cfg.learning_rate, eps=1e-5)
    lvl_rng = np.random.default_rng(cfg.seed + 12345)

    ep_f = open(out / "episodes.csv", "w", newline=""); ep_w = csv.writer(ep_f)
    ep_w.writerow(["episode", "level", "steps", "reward", "breach", "cost", "des", "cdi", "pdef_mean",
                   "mission_duration", "first_phase_change"])
    up_f = open(out / "updates.csv", "w", newline=""); up_w = csv.writer(up_f)
    up_w.writerow(["update", "episode", "steps", "ratio_epoch0_mean", "kl", "epochs", "clipfrac",
                   "policy_loss", "value_loss", "entropy", "ent_coef", "max_abs_step_reward"])
    ev_f = open(out / "eval.jsonl", "w")

    buf, n_updates, best, max_abs_r = Rollout(), 0, -1e18, 0.0
    total_steps, t0 = 0, time.time()
    for ep in range(cfg.max_episodes):
        levels = episode_levels(cfg, ep)
        env.seeker_level = int(lvl_rng.choice(levels))
        s, info0 = env.reset(seed=cfg.seed * 1_000_000 + ep)
        ep_r, steps, info, first_change = 0.0, 0, {}, -1
        pdefs = []
        while True:
            st = torch.as_tensor(s, dtype=torch.float32)[None]
            with torch.no_grad():
                dist, v = net.dist_value(st)
                u = dist.sample()
                lp = ActorCritic.logp(dist, u).item()
            a = torch.tanh(u)[0].numpy()
            s2, r, term, trunc, info = env.step(a)
            steps += 1; total_steps += 1; ep_r += r
            max_abs_r = max(max_abs_r, abs(r))
            pdefs.append(info.get('p_def', 0.0))
            if first_change < 0 and env.seeker.phase.name not in ("INITIAL", "RECONNAISSANCE"):
                first_change = steps
            done = term or trunc or steps >= cfg.max_steps
            boot = 0.0
            if done and not term:
                with torch.no_grad():
                    boot = net.dist_value(torch.as_tensor(s2, dtype=torch.float32)[None])[1].item()
            buf.add(s, u[0].numpy(), lp, r * cfg.reward_scale, v.item(), done, boot)
            s = s2
            if done:
                break
        m = env.episode_metrics
        ep_w.writerow([ep, env.seeker_level, steps, round(ep_r, 3), int(m['breach_occurred']),
                       round(m['total_cost'], 4), round(m['des'], 4), round(m['cdi'], 4),
                       round(float(np.mean(pdefs)), 4), info0.get('mission_duration'), first_change])

        if len(buf) >= cfg.rollout_steps:
            ec = entropy_coef(cfg, ep)
            st_ = ppo_update(net, opt, buf, cfg, ec)
            n_updates += 1
            up_w.writerow([n_updates, ep, len(buf), st_["ratio_epoch0_mean"], st_["kl"], st_["epochs"],
                           st_["clipfrac"], st_["pl"], st_["vl"], st_["ent"], ec, max_abs_r])
            up_f.flush(); ep_f.flush()
            buf, max_abs_r = Rollout(), 0.0
            if verify_only:
                break

        if (ep + 1) % cfg.eval_interval == 0 or ep + 1 == cfg.max_episodes:
            ev = evaluate(net, cfg); ev["episode"] = ep + 1; ev["elapsed_s"] = round(time.time() - t0, 1)
            ev_f.write(json.dumps(ev) + "\n"); ev_f.flush()
            score = -ev["breach"] - 0.001 * ev["cost"]       # selection by breach rate, then cost
            if score > best:
                best = score; torch.save(net.state_dict(), out / "best.pt")
            print(f"[{cfg.strategy} s{cfg.seed}] ep {ep+1} BR {ev['breach']:.3f} MTTC {ev['mttc']:.1f} "
                  f"cost {ev['cost']:.2f} pdef {ev['pdef']:.3f} ({ev['elapsed_s']}s)", flush=True)

    torch.save(net.state_dict(), out / "final.pt")
    meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S"); meta["total_steps"] = total_steps
    meta["updates"] = n_updates
    (out / "config.json").write_text(json.dumps(meta, indent=2))
    for f in (ep_f, up_f, ev_f):
        f.close()
    return meta


def main():
    p = argparse.ArgumentParser(description="MTD PPO trainer v11")
    p.add_argument("--strategy", default="rl_cti", choices=["rl_cti", "rl_nocti"])
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--episodes", type=int, default=2000)
    p.add_argument("--steps", type=int, default=T_MAX)
    p.add_argument("--out", default=None)
    p.add_argument("--verify", action="store_true", help="stop after the first PPO update")
    a = p.parse_args()
    out = a.out or os.path.expanduser(f"~/tifs/runs/v10fix/{a.strategy}/seed_{a.seed}")
    cfg = ConfigV11(strategy=a.strategy, seed=a.seed, max_episodes=a.episodes, max_steps=a.steps, out_dir=out)
    train(cfg, verify_only=a.verify)


if __name__ == "__main__":
    main()
