#!/usr/bin/env python3
"""
z_stats (PR 4 990ca9f5 representability check) for rate policies trained before it existed: run the trainer's own
seed process (--seed-list s --skip-baselines) with the same arguments, but replace training by the saved network of
that seed (seed_f{frac}_s{s}.pt).  The held-out evaluation is the trainer's own; its greedy R is compared with the
one the original seed process stored (check that the replay is the same policy on the same episodes).

usage: zstats_from_saved.py CODE_DIR SAVED_SEED_DIR OUT_DIR -- <the seed process's multi_mtd_ppo.py arguments>
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

code, saved, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
argv = sys.argv[sys.argv.index("--") + 1:]
sys.path[:0] = [str(code / "mtd"), str(code)]
import torch  # noqa: E402
import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402

frac = argv[argv.index("--budgets") + 1]
seed = int(argv[argv.index("--seed-list") + 1])
sv = torch.load(saved / f"seed_f{frac}_s{seed}.pt", weights_only=False)


def load_trained(env, B, iters=0, seed=0, use_price=None, gamma=None, init=None):
    hist = pd.read_csv(saved / f"hist_f{frac}_s{seed}.csv").to_dict("records")
    sp = sv["ev"].get("shadow_price", {})
    return sv["net"], hist, np.array([sp.get(k, 0.0) for k in mm.RESOURCES], dtype=float)


rp.train_rate = load_trained
argv[argv.index("--out") + 1] = str(out)
sys.argv = ["multi_mtd_ppo.py"] + argv
mm.main()
new = torch.load(out / f"seed_f{frac}_s{seed}.pt", weights_only=False)["ev"]
old = sv["ev"]
res = {"seed": seed, "greedy_R_original": old["greedy"]["R"], "greedy_R_replay": new["greedy"]["R"],
       "same": abs(old["greedy"]["R"] - new["greedy"]["R"]) < 1e-9, "z_stats": new.get("z_stats")}
(out / "zstats.json").write_text(json.dumps(res, indent=1))
print(json.dumps(res))
