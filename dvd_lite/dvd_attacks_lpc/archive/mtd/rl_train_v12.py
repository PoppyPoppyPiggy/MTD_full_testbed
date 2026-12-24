#!/usr/bin/env python3
"""
PPO trainer v12 = v11 trainer (same network, PPO update, curriculum, evaluation seeds) on MTDEnvironmentV12,
plus a Lagrangian option for the cmdp reward mode:

  r'_t = r_t - lam * c_t / d_step,   lam <- max(0, lam + eta * (J_c / d - 1))   after every rollout
  J_c  = mean episode cost in the rollout, d = episode cost budget
(PPO-Lagrangian as in Ray, Achiam & Amodei 2019; the multiplier replaces the hand-picked cost weight.)

usage: rl_train_v12.py --reward paper|pbrs|cmdp [--lambda-c X] [--terminal-scale X] [--no-bmtd] [--no-surv]
                       [--calibration paper|dvd0] [--budget D] --seed N --episodes E --out DIR
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rl_environment_v12 import ACTION_DIM, STATE_DIM, T_MAX, DefenseStrategy, MTDEnvironmentV12  # noqa: E402
from rl_train_v11 import (ActorCritic, ConfigV11, Rollout, entropy_coef, episode_levels, eval_seeds,  # noqa: E402
                          git_hash, ppo_update, seed_all)


@dataclass
class ConfigV12(ConfigV11):
    reward: str = "paper"
    lambda_c: float = 0.05
    terminal_scale: float = 1.0
    use_bmtd: bool = True
    use_surv: bool = True
    breach_penalty: float = 100.0
    calibration: str = "paper"
    budget: float = 0.0           # cmdp: episode cost budget d
    lag_eta: float = 0.05
    lag_init: float = 0.0


def make_env(cfg: ConfigV12, strategy=None) -> MTDEnvironmentV12:
    return MTDEnvironmentV12(strategy=strategy or DefenseStrategy.RL_CTI, seed=cfg.seed, max_steps=cfg.max_steps,
                             use_cti=(cfg.strategy != "rl_nocti"), reward_mode=cfg.reward, lambda_c=cfg.lambda_c,
                             terminal_scale=cfg.terminal_scale, use_bmtd=cfg.use_bmtd, use_surv=cfg.use_surv,
                             breach_penalty=cfg.breach_penalty, gamma=cfg.gamma, calibration=cfg.calibration)


@torch.no_grad()
def evaluate(net, cfg: ConfigV12, strategy=None) -> Dict[str, float]:
    env = make_env(cfg, strategy)
    per = {lv: [] for lv in range(5)}
    for lv, sd in eval_seeds(cfg):
        env.seeker_level = lv
        s, _ = env.reset(seed=sd)
        steps = 0
        for _ in range(cfg.max_steps):
            if net is None:
                a = np.zeros(ACTION_DIM, dtype=np.float32)
            else:
                dist, _ = net.dist_value(torch.as_tensor(s, dtype=torch.float32)[None])
                a = torch.tanh(dist.mean)[0].numpy()
            s, r, term, trunc, info = env.step(a)
            steps += 1
            if term or trunc:
                break
        m = env.episode_metrics
        per[lv].append({"breach": float(m['breach_occurred']),
                        "mttc": float(m['mttc']) if m['breach_occurred'] else float(steps),
                        "cost": float(m['total_cost']), "pdef": float(np.mean(m['defense_probability_history'] or [0]))})
    out = {}
    for lv, rows in per.items():
        for k in rows[0]:
            out[f"L{lv}_{k}"] = float(np.mean([r[k] for r in rows]))
    for k in ("breach", "mttc", "cost", "pdef"):
        out[k] = float(np.mean([out[f"L{lv}_{k}"] for lv in range(5)]))
    return out


def train(cfg: ConfigV12) -> Dict:
    torch.set_num_threads(1)
    seed_all(cfg.seed)
    out = Path(cfg.out_dir); out.mkdir(parents=True, exist_ok=True)
    meta = {"config": asdict(cfg), "git_commit": git_hash(), "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (out / "config.json").write_text(json.dumps(meta, indent=2))
    env = make_env(cfg)
    net = ActorCritic(STATE_DIM, ACTION_DIM, cfg.hidden)
    opt = torch.optim.Adam(net.parameters(), lr=cfg.learning_rate, eps=1e-5)
    lvl_rng = np.random.default_rng(cfg.seed + 12345)
    lam = cfg.lag_init
    ep_costs: List[float] = []
    ev_f = open(out / "eval.jsonl", "w")
    lag_f = open(out / "lagrange.csv", "w", newline=""); lag_w = csv.writer(lag_f)
    lag_w.writerow(["update", "episode", "lambda", "J_c", "budget", "kl"])
    buf, n_up, t0 = Rollout(), 0, time.time()
    d_step = max(cfg.budget, 1e-6) / cfg.max_steps
    for ep in range(cfg.max_episodes):
        env.seeker_level = int(lvl_rng.choice(episode_levels(cfg, ep)))
        s, _ = env.reset(seed=cfg.seed * 1_000_000 + ep)
        steps, c_ep = 0, 0.0
        while True:
            with torch.no_grad():
                dist, v = net.dist_value(torch.as_tensor(s, dtype=torch.float32)[None])
                u = dist.sample()
                lp = ActorCritic.logp(dist, u).item()
            s2, r, term, trunc, info = env.step(torch.tanh(u)[0].numpy())
            steps += 1
            c = info.get("c_t", 0.0)
            c_ep += c
            if cfg.reward == "cmdp":
                r = r - lam * c / d_step / cfg.max_steps        # = lam * c / budget per step
                scale = 1.0
            else:
                scale = cfg.reward_scale
            done = term or trunc or steps >= cfg.max_steps
            boot = 0.0
            if done and not term:
                with torch.no_grad():
                    boot = net.dist_value(torch.as_tensor(s2, dtype=torch.float32)[None])[1].item()
            buf.add(s, u[0].numpy(), lp, r * scale, v.item(), done, boot)
            s = s2
            if done:
                break
        ep_costs.append(c_ep)
        if len(buf) >= cfg.rollout_steps:
            st = ppo_update(net, opt, buf, cfg, entropy_coef(cfg, ep))
            n_up += 1
            jc = float(np.mean(ep_costs)) if ep_costs else 0.0
            if cfg.reward == "cmdp":
                lam = max(0.0, lam + cfg.lag_eta * (jc / max(cfg.budget, 1e-6) - 1.0))
            lag_w.writerow([n_up, ep, round(lam, 5), round(jc, 4), cfg.budget, round(st["kl"], 5)])
            lag_f.flush()
            buf, ep_costs = Rollout(), []
        if (ep + 1) % cfg.eval_interval == 0 or ep + 1 == cfg.max_episodes:
            ev = evaluate(net, cfg); ev["episode"] = ep + 1; ev["lambda"] = lam
            ev["elapsed_s"] = round(time.time() - t0, 1)
            ev_f.write(json.dumps(ev) + "\n"); ev_f.flush()
    torch.save(net.state_dict(), out / "final.pt")
    meta["finished"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (out / "config.json").write_text(json.dumps(meta, indent=2))
    ev_f.close(); lag_f.close()
    return meta


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--reward", default="paper", choices=["paper", "pbrs", "cmdp"])
    p.add_argument("--lambda-c", type=float, default=0.05)
    p.add_argument("--terminal-scale", type=float, default=1.0)
    p.add_argument("--no-bmtd", action="store_true")
    p.add_argument("--no-surv", action="store_true")
    p.add_argument("--breach-penalty", type=float, default=100.0)
    p.add_argument("--calibration", default="paper", choices=["paper", "dvd0"])
    p.add_argument("--budget", type=float, default=0.0)
    p.add_argument("--strategy", default="rl_cti", choices=["rl_cti", "rl_nocti"])
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--episodes", type=int, default=1500)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    cfg = ConfigV12(strategy=a.strategy, seed=a.seed, max_episodes=a.episodes, out_dir=a.out, reward=a.reward,
                    lambda_c=a.lambda_c, terminal_scale=a.terminal_scale, use_bmtd=not a.no_bmtd,
                    use_surv=not a.no_surv, breach_penalty=a.breach_penalty, calibration=a.calibration,
                    budget=a.budget)
    train(cfg)


if __name__ == "__main__":
    main()
