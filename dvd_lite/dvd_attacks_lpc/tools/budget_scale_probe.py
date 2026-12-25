#!/usr/bin/env python3
"""
docs/BUDGET_BASIS.md: the simulator's resource scale in physical units.  Builds the env as a seed process does
(training replaced) and writes U[context][mechanism, level, resource] (the use the simulator charges, in the units of
resources_e.json: cc_cpu_s = CPU-seconds per second on the CC, c2_bytes_s = bytes per second on the C2 link,
legit_unavail = fraction, fc_param_writes_per_min) and env.scale (the normaliser: budget b means b x scale), plus the
rate-env per-rate use of the moving mechanisms (RateEnv._use_at) at a few rates.
usage: budget_scale_probe.py CODE_DIR OUT_JSON -- <a seed process's arguments>
"""
import json
import sys
from pathlib import Path

import numpy as np

code, out = Path(sys.argv[1]), Path(sys.argv[2])
argv = sys.argv[sys.argv.index("--") + 1:]
sys.path[:0] = [str(code / "mtd"), str(code)]
import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402


def probe(env, B, **kw):
    res = {"resources": mm.RESOURCES, "levels": list(mm.LEVELS), "scale": dict(zip(mm.RESOURCES, map(float, env.scale))),
           "budgets": dict(zip(mm.RESOURCES, map(float, np.atleast_1d(B)))), "U": {}}
    for c in env.U:
        res["U"][c] = {m: {str(mm.LEVELS[j]): dict(zip(mm.RESOURCES, map(float, env.U[c][i, j])))
                           for j in range(len(mm.LEVELS))} for i, m in enumerate(mm.MECHS)}
    env.ctx = "flight"
    res["rate_use_flight"] = {mm.MECHS[i]: {str(r): dict(zip(mm.RESOURCES, map(float, env._use_at(i, r))))
                                            for r in (0.001, 0.005, 0.01, 0.02, 0.05)} for i in env.mov}
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps({"scale": res["scale"], "budgets": res["budgets"]}, indent=1))
    raise SystemExit(0)


rp.train_rate = probe
sys.argv = ["multi_mtd_ppo.py"] + argv
try:
    mm.main()
except SystemExit as e:
    if e.code not in (0, None):
        raise
