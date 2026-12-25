#!/usr/bin/env python3
"""
§36 item 3: why is the simulator's no-MTD member breach (0.50) below the closed loop's (11/14)?  Builds the env as a
registered seed process does (trainer replaced, as tools/const_probe.py), prints the member type's no-MTD step rates
(base, base_ctx), its retry rule, and the breach of the ACL-only policy per scenario and path for member episodes.
usage: member_base_probe.py CODE_DIR OUT_JSON -- <a seed process's multi_mtd_ppo.py arguments>
"""
import collections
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
    t = env.types["member_active"]
    res = {"base": {k: round(float(v), 4) for k, v in t["base"].items()},
           "base_ctx": {f"{a}|{c}": round(float(v), 4) for (a, c), v in t["base_ctx"].items()},
           "retries": env.retries, "retry_base_failures": env.retry_base_failures, "breach_rule": env.breach_rule,
           "profile": env.profile}
    mov = [mm.MECHS[i] for i in env.mov]
    pol = rp.constant_rate_policy([0.0] * len(mov), np.zeros(len(mm.MECHS), dtype=int))
    ev = mm.evaluate(env, pol, budgets=B)
    agg = collections.defaultdict(lambda: [0.0, 0])
    paths = {}
    for r in list(env.test_runs) + list(env.runs):
        paths[str(r["run_id"].iloc[0])] = (mm.run_scenario(r), r["path"].iloc[0], str(r["context"].iloc[0]))
    te, be, re_ = ev["type_ep"], ev["breach_ep"], ev["run_ep"]
    for ty, b, rn in zip(te, be, re_):
        if ty == "member_active":
            sc, p, cx = paths.get(rn, ("?", "?", "?"))
            a = agg[(f"{sc} {cx}", p)]
            a[0] += b
            a[1] += 1
    res["acl_only_member_by_scenario_path"] = {f"{s} | {p}": {"breach": round(v[0] / v[1], 3), "n": v[1]}
                                               for (s, p), v in sorted(agg.items())}
    res["acl_only_by_type"] = ev["by_type"]
    out.write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(res, indent=1, default=str)[:6000])
    raise SystemExit(0)


rp.train_rate = probe
sys.argv = ["multi_mtd_ppo.py"] + argv
try:
    mm.main()
except SystemExit as e:
    if e.code not in (0, None):
        raise
