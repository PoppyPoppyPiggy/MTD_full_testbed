#!/usr/bin/env python3
"""
Why does no tuned policy use ip_shuffle at budget 0.5 on the §39 simulator?  (exploratory, not a registered result)
Builds the env as a seed process does (training replaced), installs the §39 p_learn patch, then on the held-out runs
(evaluate(), the baselines' own evaluation) reports breach by type, normalised use and per-resource feasibility of:
  C0  the merged tuned constant (REPORT baselines constant_rate_f<b>)
  C1  C0 + ip_shuffle at rho 0.05 (20 s)      C2  C0 + ip_shuffle at rho 0.02 (50 s)
  C3  ip_shuffle 0.05 + the forced ACL only
and re-tunes the constant (best_constant_rate, the registered search) with the C2 budget relaxed (C2 not binding:
docs/BUDGET_BASIS.md, the Wi-Fi C2 link carries >= 19 normalised units).
usage: ip_shuffle_probe.py CODE_DIR PATCH_JSON REPORT_JSON OUT_JSON -- <a seed process's arguments>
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


def slim(ev):
    keep = ("breach", "R", "by_type", "use", "resource_use", "feasible", "feasible_all", "mean_intensity", "mean_rho")
    return {k: v for k, v in ev.items() if k in keep}


def probe(env, B, **kw):
    B = np.atleast_1d(np.asarray(B, dtype=float))
    frac = argv[argv.index("--budgets") + 1]
    c = json.loads(rep_p.read_text())["baselines"][f"constant_rate_f{frac}"]
    mov = [mm.MECHS[i] for i in env.mov]
    rho0 = [float(c["rho"].get(m, 0.0)) for m in mov]
    stat0 = np.array([float(c["static_levels"].get(m, 0.0)) for m in mm.MECHS], dtype=float)
    ips = mov.index("ip_shuffle")
    acl = np.zeros(len(mm.MECHS)); acl[mm.MECHS.index("src_quarantine")] = 1.0
    V = {"C0_tuned_constant": (rho0, stat0)}
    for name, r in (("C1_plus_ip_0.05", 0.05), ("C2_plus_ip_0.02", 0.02)):
        rr = list(rho0); rr[ips] = r
        V[name] = (rr, stat0)
    r3 = [0.0] * len(mov); r3[ips] = 0.05
    V["C3_ip_0.05_acl_only"] = (r3, acl)
    res = {"budgets": dict(zip(mm.RESOURCES, map(float, B))), "scale": dict(zip(mm.RESOURCES, map(float, env.scale))),
           "variants": {}}
    for name, (r, s) in V.items():
        ev = mm.evaluate(env, rp.constant_rate_policy(r, s), budgets=B)
        res["variants"][name] = {"rho": dict(zip(mov, r)), "static": dict(zip(mm.MECHS, map(float, s))), **slim(ev)}
        print(name, json.dumps(res["variants"][name])[:900], flush=True)
    # registered search with C2 relaxed
    Br = B.copy()
    if os.environ.get("IPP_RETUNE") != "registered":         # §39c decision rule: IPP_RETUNE=registered
        Br[mm.RESOURCES.index("c2_bytes_s")] = 100.0
    lv0 = np.array([int(np.argmin([abs(x - L) for L in mm.LEVELS])) for x in stat0], dtype=int)
    rho_c, _, lv_c = rp.best_constant_rate(env, Br, lv0)
    ev = mm.evaluate(env, rp.constant_rate_policy(list(rho_c), lv_c), budgets=Br)
    res["retuned_c2_relaxed"] = {"rho": dict(zip(mov, map(float, rho_c))),
                                 "static": dict(zip(mm.MECHS, map(float, np.asarray(lv_c, dtype=float)))), **slim(ev)}
    ev2 = mm.evaluate(env, rp.constant_rate_policy(list(rho_c), lv_c), budgets=B)
    res["retuned_c2_relaxed"]["feasible_at_registered_budget"] = ev2.get("feasible")
    print("retuned_c2_relaxed", json.dumps(res["retuned_c2_relaxed"])[:1200], flush=True)
    out.write_text(json.dumps(res, indent=1, default=float))
    raise SystemExit(0)


rp.train_rate = probe
sys.argv = ["multi_mtd_ppo.py"] + argv
try:
    mm.main()
except SystemExit as e:
    if e.code not in (0, None):
        raise
