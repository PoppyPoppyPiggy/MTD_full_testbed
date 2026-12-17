#!/usr/bin/env python3
"""Pre-training checks for the v11 environment/trainer (writes results/v11_verify.json)."""
import csv, json, os, sys, tempfile
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mtd"))
from rl_environment_v11 import MTDEnvironmentV11, DefenseStrategy, ACTION_DIM  # noqa: E402
import rl_train_v11 as T  # noqa: E402


def run_verify(seed, tmp):
    out = Path(tmp) / f"s{seed}"
    cfg = T.ConfigV11(seed=seed, max_episodes=400, out_dir=str(out))
    T.train(cfg, verify_only=True)
    ups = list(csv.DictReader(open(out / "updates.csv")))
    eps = list(csv.DictReader(open(out / "episodes.csv")))
    return ups[0], eps


def const_sweep(n=30, level=2):
    env = MTDEnvironmentV11(strategy=DefenseStrategy.RL_CTI, seed=0)
    rows = {}
    for a in (-1.0, -0.5, 0.0, 0.5, 1.0):
        R, B, P, C, L = [], [], [], [], []
        for k in range(n):
            env.seeker_level = level
            env.reset(seed=50_000 + k)
            tot, steps = 0.0, 0
            while True:
                _, r, te, tr, info = env.step(np.full(ACTION_DIM, a, dtype=np.float32))
                tot += r; steps += 1
                if te or tr:
                    break
            m = env.episode_metrics
            R.append(tot); B.append(m['breach_occurred']); C.append(m['total_cost']); L.append(steps)
            P.append(np.mean(m['defense_probability_history']))
        rows[str(a)] = {"reward": round(float(np.mean(R)), 1), "breach": round(float(np.mean(B)), 3),
                        "pdef": round(float(np.mean(P)), 3), "cost": round(float(np.mean(C)), 2),
                        "len": round(float(np.mean(L)), 1)}
    return rows


def baseline_levels(n=30):
    out = {}
    for strat in (DefenseStrategy.BASELINE, DefenseStrategy.STATIC_MTD, DefenseStrategy.HEURISTIC_CTI):
        env = MTDEnvironmentV11(strategy=strat, seed=0)
        res = []
        for lv in range(5):
            b = []
            for k in range(n):
                env.seeker_level = lv
                env.reset(seed=70_000 + 100 * lv + k)
                while True:
                    _, _, te, tr, _ = env.step(np.zeros(ACTION_DIM, dtype=np.float32))
                    if te or tr:
                        break
                b.append(env.episode_metrics['breach_occurred'])
            res.append(round(float(np.mean(b)), 3))
        out[strat.value] = res
    return out


def main():
    with tempfile.TemporaryDirectory() as tmp:
        up0, eps0 = run_verify(0, tmp)
        up1, eps1 = run_verify(1, tmp)
    first0 = [int(e["first_phase_change"]) for e in eps0]
    rew0 = [float(e["reward"]) for e in eps0[:5]]
    rew1 = [float(e["reward"]) for e in eps1[:5]]
    res = {
        "ppo_first_update_seed0": {k: up0[k] for k in ("steps", "ratio_epoch0_mean", "kl", "epochs", "clipfrac",
                                                      "max_abs_step_reward")},
        "ppo_first_update_seed1": {k: up1[k] for k in ("ratio_epoch0_mean", "kl", "epochs")},
        "episode_diversity_seed0": {
            "episodes": len(eps0),
            "distinct_first_phase_change_step": len(set(first0)),
            "first_phase_change_examples": first0[:10],
            "mission_duration_values": sorted({e["mission_duration"] for e in eps0}),
            "levels": [int(e["level"]) for e in eps0[:10]],
        },
        "seed_effect_first5_rewards": {"seed0": rew0, "seed1": rew1, "differ": rew0 != rew1},
        "constant_action_sweep_L2": const_sweep(),
        "baseline_breach_by_level_L0_L4": baseline_levels(),
    }
    dst = Path(os.path.expanduser("~/tifs/results/v11_verify.json"))
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(res, indent=2, ensure_ascii=False))
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
