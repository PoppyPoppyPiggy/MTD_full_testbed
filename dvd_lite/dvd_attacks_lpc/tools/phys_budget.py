#!/usr/bin/env python3
"""
EVAL_CRITERIA §40: per-resource physical budgets in the simulator (PR 4 code is not edited).

The registered simulator compares the episode-mean use of each resource, divided by env.scale (the sum over the
mechanisms of their largest measured use), with one normalised budget b.  Here env.scale is replaced by the physical
budget vector B_phys (cores, B/s, fraction, writes/min) and the run is given --budgets 1.0, so the constraint is
mean MTD use_k <= B_phys_k for every resource k separately, with PPO-Lagrangian's own per-resource multiplier
lambda_k (rate_policy.train_rate: lam = max(0, lam + eta (use - b)), one entry per resource).  Nothing is divided by
a sum of maxima.  The legit term of R multiplies the use back by env.scale, so R keeps the raw fraction.  The
feasibility tolerance of evaluate() (0.02) becomes 2 % of each budget.

  s40_run: phys_budget.py CODE_DIR PLEARN_PATCH_JSON PHYS_JSON -- <multi_mtd_ppo.py arguments>  (--budgets must be 1.0)
PHYS_JSON: {"budgets": {"cc_cpu_s": .., "c2_bytes_s": .., "legit_unavail": .., "fc_param_writes_per_min": ..},
            "factor": 1.0, "sources": {...}}   (factor scales every budget: the §42 x0.5 / x1 / x2 sweep)
"""
import json
import sys
from pathlib import Path

import numpy as np


def vector(resources, phys):
    b = phys["budgets"]
    missing = [k for k in resources if k not in b]
    if missing:
        raise SystemExit(f"phys_budget: no budget for {missing}")
    f = float(phys.get("factor", 1.0))
    return np.maximum(np.array([float(b[k]) * f for k in resources], dtype=float), 1e-9)


def install(mm, phys):
    vec = vector(mm.RESOURCES, phys)
    T = mm.TraceEnv
    if getattr(T, "_phys_installed", False):
        T._phys_vec = vec
        return vec
    o_init = T.__init__

    def __init__(self, *a, **k):
        o_init(self, *a, **k)
        self.scale_registered = self.scale.copy()
        self.scale = T._phys_vec.copy()

    T.__init__, T._phys_vec, T._phys_installed = __init__, vec, True
    return vec


def check_budgets_arg(argv):
    if "--budgets" not in argv or argv[argv.index("--budgets") + 1] != "1.0":
        raise SystemExit("phys_budget: pass --budgets 1.0 (the physical budget is in PHYS_JSON)")


def main():
    code, pj, bj = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    argv = sys.argv[sys.argv.index("--") + 1:]
    check_budgets_arg(argv)
    sys.path[:0] = [str(code / "mtd"), str(code), str(Path(__file__).resolve().parent)]
    import multi_mtd_ppo as mm
    import rate_policy as rp
    import plearn_patch
    plearn_patch.install(rp, mm, json.loads(pj.read_text()))
    vec = install(mm, json.loads(bj.read_text()))
    print(f"phys_budget: {dict(zip(mm.RESOURCES, vec.tolist()))} from {bj}; plearn patch {pj}", flush=True)
    sys.argv = ["multi_mtd_ppo.py"] + argv
    mm.main()


if __name__ == "__main__":
    main()
