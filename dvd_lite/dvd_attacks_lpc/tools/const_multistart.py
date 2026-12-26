#!/usr/bin/env python3
"""
EVAL_CRITERIA §39e: multi-start constant baseline.  The registered search (rate_policy.best_constant_rate, coordinate
ascent with bisection and golden sections) is run from several starting points and the best feasible result (the
policy's own objective on the training runs) is taken; each start's result is reported, and the winner is evaluated on
the held-out runs (evaluate(), as the baselines).  Starts (static levels as LEVELS indices; a mover's start rate is
1 / period(level) as in the registered search):
  registered   the registered search's start: the best feasible static vector (REPORT best_feasible_static_f<b>)
  ip_max_only  every static off (the forced ACL stays, applied by the env), ip_shuffle at level 1.0 (rho 0.05)
  ip_075_only  the same with ip_shuffle at 0.75
  all_off      nothing but the forced ACL
  <mover>_max  each moving mechanism alone at level 1.0
usage: const_multistart.py CODE_DIR PATCH_JSON REPORT_JSON OUT_JSON -- <a seed process's arguments>
"""
import json
import os
import sys
from pathlib import Path

import numpy as np

code, patch_p, rep_p, out = map(Path, sys.argv[1:5])
argv = sys.argv[sys.argv.index("--") + 1:]
sys.path[:0] = [str(code / "mtd"), str(code), str(Path(__file__).resolve().parent)]
import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402
import plearn_patch  # noqa: E402

plearn_patch.install(rp, mm, json.loads(patch_p.read_text()))
if os.environ.get("PHYS_BUDGET"):                # §40: per-resource physical budgets (tools/phys_budget.py)
    import phys_budget  # noqa: E402
    phys_budget.check_budgets_arg(argv)
    phys_budget.install(mm, json.loads(Path(os.environ["PHYS_BUDGET"]).read_text()))


def lvidx(x):
    return int(np.argmin([abs(x - L) for L in mm.LEVELS]))


def probe(env, B, **kw):
    B = np.atleast_1d(np.asarray(B, dtype=float))
    frac = argv[argv.index("--budgets") + 1]
    bl = json.loads(rep_p.read_text())["baselines"]
    c = bl[f"constant_rate_f{frac}"]
    M = len(mm.MECHS)
    # the registered search's own start: the best feasible static vector (multi_mtd_ppo.py, lv_s)
    reg = np.array([lvidx(float(bl[f"best_feasible_static_f{frac}"]["levels"].get(m, 0.0))) for m in mm.MECHS])
    starts = {"registered": reg}
    for name, lv in (("ip_max_only", 1.0), ("ip_075_only", 0.75)):
        s = np.zeros(M, dtype=int); s[mm.MECHS.index("ip_shuffle")] = lvidx(lv); starts[name] = s
    starts["all_off"] = np.zeros(M, dtype=int)
    for i in env.mov:
        s = np.zeros(M, dtype=int); s[i] = lvidx(1.0); starts[f"{mm.MECHS[i]}_max"] = s
    f = rp.objective(env)
    res = {"budgets": dict(zip(mm.RESOURCES, map(float, B))), "starts": {}}
    best = None
    mov = [mm.MECHS[i] for i in env.mov]
    # parallel use (the same search, split): MS_ONLY=a,b runs only those starts and stops before the winner;
    # MS_MERGE=f1,f2,... takes the starts' results from those files (no search) and picks the winner
    only = [s for s in os.environ.get("MS_ONLY", "").split(",") if s]
    merged = {}
    for p in [p for p in os.environ.get("MS_MERGE", "").split(",") if p]:
        merged.update(json.loads(Path(p).read_text())["starts"])
    for name, s in starts.items():
        if only and name not in only:
            continue
        if merged:
            if name not in merged:
                raise SystemExit(f"MS_MERGE: start {name} missing")
            res["starts"][name] = d = merged[name]
            val = d["train_objective"]
            rho = [d["rho"][m] for m in mov]
            lv = np.array([d["static"].get(m, 0.0) for m in mm.MECHS], dtype=float)
            lv = lv if env.cont else np.array([lvidx(v) for v in lv], dtype=int)
        else:
            rho, ev_tr, lv = rp.best_constant_rate(env, B, s)
            val = f(ev_tr) if ev_tr["feasible_all"] else float("inf")
            res["starts"][name] = {"start": {mm.MECHS[i]: float(mm.LEVELS[j]) for i, j in enumerate(s) if j},
                                   "rho": dict(zip(mov, map(float, rho))),
                                   "static": {mm.MECHS[i]: (float(v) if env.cont else float(mm.LEVELS[int(v)]))
                                              for i, v in enumerate(np.asarray(lv)) if v and i in env.stat},
                                   "train_objective": val, "train_feasible": bool(ev_tr["feasible_all"]),
                                   "train_by_type": ev_tr.get("by_type")}
        print(name, json.dumps(res["starts"][name], default=float)[:700], flush=True)
        if best is None or val < best[0]:
            best = (val, name, list(rho), lv)
    if only:
        out.write_text(json.dumps(res, indent=1, default=float))
        raise SystemExit(0)
    ev = mm.evaluate(env, rp.constant_rate_policy(best[2], best[3]), budgets=B)
    keep = ("breach", "R", "by_type", "resource_use", "feasible", "feasible_all", "mean_intensity")
    res["winner"] = {"start": best[1], "rho": dict(zip(mov, map(float, best[2]))),
                     "static": {mm.MECHS[i]: float(v) for i, v in enumerate(np.asarray(best[3], float)) if v},
                     "heldout": {k: ev[k] for k in keep if k in ev}}
    reg_ev = mm.evaluate(env, rp.constant_rate_policy([float(c["rho"].get(m, 0.0)) for m in mov],
                                                      np.array([float(c["static_levels"].get(m, 0.0))
                                                                for m in mm.MECHS])), budgets=B)
    res["registered_constant_heldout"] = {k: reg_ev[k] for k in keep if k in reg_ev}
    print("winner", json.dumps(res["winner"], default=float)[:1200], flush=True)
    print("registered", json.dumps(res["registered_constant_heldout"], default=float)[:800], flush=True)
    out.write_text(json.dumps(res, indent=1, default=float))
    raise SystemExit(0)


rp.train_rate = probe
sys.argv = ["multi_mtd_ppo.py"] + argv
try:
    mm.main()
except SystemExit as e:
    if e.code not in (0, None):
        raise
