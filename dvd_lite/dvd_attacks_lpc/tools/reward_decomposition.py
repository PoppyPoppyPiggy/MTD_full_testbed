#!/usr/bin/env python3
"""How much does each reward term actually contribute?  Roll out trained v11 policies (and baselines) on the
held-out evaluation seeds and sum info['reward_parts'] per term.  Output: ~/tifs/results/reward_decomposition.json"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mtd"))
from rl_environment_v11 import ACTION_DIM, STATE_DIM, DefenseStrategy, MTDEnvironmentV11  # noqa: E402
from rl_train_v11 import ActorCritic  # noqa: E402

RUNS = Path(os.path.expanduser("~user/tifs/runs/v10fix"))


def rollout(policy, strategy, n_per_level=20):
    env = MTDEnvironmentV11(strategy=strategy, seed=0)
    tot = {}
    per_ep = []
    for lv in range(5):
        for k in range(n_per_level):
            env.seeker_level = lv
            s, _ = env.reset(seed=900_000_000 + 1000 * lv + k)
            ep = {}
            while True:
                a = policy(s)
                s, r, term, trunc, info = env.step(a)
                for key, v in info["reward_parts"].items():
                    ep[key] = ep.get(key, 0.0) + v
                if term or trunc:
                    break
            per_ep.append(ep)
    keys = per_ep[0].keys()
    mean = {k: float(np.mean([e[k] for e in per_ep])) for k in keys}
    absshare = {k: float(np.mean([abs(e[k]) for e in per_ep])) for k in keys}
    z = sum(absshare.values())
    return {"mean": mean, "abs_share": {k: round(v / z, 5) for k, v in absshare.items()}}


def main():
    out = {}
    for strat in ("rl_cti", "rl_nocti"):
        net = ActorCritic(STATE_DIM, ACTION_DIM)
        net.load_state_dict(torch.load(RUNS / strat / "seed_0" / "final.pt"))
        net.eval()
        pol = lambda s, net=net: torch.tanh(net.dist_value(torch.as_tensor(s, dtype=torch.float32)[None])[0].mean)[0].detach().numpy()  # noqa: E731
        out[strat] = rollout(pol, DefenseStrategy.RL_CTI)
    zero = lambda s: np.zeros(ACTION_DIM, dtype=np.float32)  # noqa: E731
    out["static"] = rollout(zero, DefenseStrategy.STATIC_MTD)
    out["no_mtd"] = rollout(zero, DefenseStrategy.BASELINE)
    p = Path(os.path.expanduser("~user/tifs/results/reward_decomposition.json"))
    p.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
