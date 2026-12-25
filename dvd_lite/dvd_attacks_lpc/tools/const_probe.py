#!/usr/bin/env python3
"""
Exploratory probe of the tuned constant rate policy on the mixed population (why is it so strong?).  Runs the
trainer's own seed process to build the environment exactly as the registered runs did, replaces training by
this probe, evaluates on the held-out runs with evaluate() (the baselines' own evaluation), then stops.
Variants (each a dict of overrides; nothing is written back to the inputs):
  - registered: must reproduce the stored constant_rate_f<b> (R, by_type)
  - p_learn sensitivity for the member type: a mechanism's p_learn (first recon and re-scan) set to its Wilson 95 %
    upper bound, or to a move-rate-consistent value exp(-rho * d) (Poisson schedule, d = median member recon)
  - ablation: one mechanism removed / one mechanism alone (the forced ACL kept in every variant)
  - ACL legitimate cost: a GCS false-drop f added to legit_unavail of src_quarantine at every level > 0
  - ACL off (forced level removed)
usage: const_probe.py CODE_DIR OUT_JSON -- <a seed process's multi_mtd_ppo.py arguments>
"""
import copy
import json
import math
import sys
from pathlib import Path

import numpy as np

code, out = Path(sys.argv[1]), Path(sys.argv[2])
argv = sys.argv[sys.argv.index("--") + 1:]
sys.path[:0] = [str(code / "mtd"), str(code)]
import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402

frac = argv[argv.index("--budgets") + 1]
REP = json.loads(Path("/home/user/tifs/runs/s31/fix1/mix0.5/merged/multi_mtd_ppo_report.json").read_text())
C = REP["baselines"][f"constant_rate_f{frac}"]
TM = json.loads(Path(argv[argv.index("--timing-model") + 1]).read_text())


def wilson_hi(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    return (p + z * z / (2 * n)) / d + z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d


def summ(ev):
    return {"R": round(ev["R"], 4), "breach": round(ev["breach"], 4),
            "by_type": {t: {"breach": round(v["breach"], 4), "R": round(v["R"], 4)} for t, v in ev["by_type"].items()},
            "use": {k: round(v, 4) for k, v in ev["resource_use"].items()},
            "feasible_all": ev.get("feasible_all")}


def probe(env, B, **kw):
    mov = [mm.MECHS[i] for i in env.mov]
    rho0 = {m: C["rho"].get(m, 0.0) for m in mov}
    st0 = dict(C["static_levels"])

    def pol(rho, st):
        stat = np.array([st.get(m, 0.0) for m in mm.MECHS]) if True else None
        return rp.constant_rate_policy([rho[m] for m in mov], stat)

    def run(rho=None, st=None, member_pl=None, acl_cost=0.0, acl_off=False):
        saved_t = copy.deepcopy(env.types["member_active"]["timing"])
        saved_U = {c: env.U[c].copy() for c in env.U}
        saved_f = env.forced
        try:
            if member_pl:
                for m, p in member_pl.items():
                    env.types["member_active"]["timing"]["p_learn_used"][m] = p
                    env.types["member_active"]["timing"]["p_learn_retry"][m] = p
            if acl_cost:
                i, li = mm.MECHS.index("src_quarantine"), mm.RESOURCES.index("legit_unavail")
                for c in env.U:
                    env.U[c][i, 1:, li] += acl_cost
            if acl_off:
                env.forced = None
            return summ(mm.evaluate(env, pol(rho or rho0, st or st0), budgets=B))
        finally:
            env.types["member_active"]["timing"] = saved_t
            env.U = saved_U
            env.forced = saved_f

    res = {"constant": {"rho": rho0, "static": st0}, "budgets": dict(zip(mm.RESOURCES, map(float, np.atleast_1d(B)))),
           "stored": {"R": C["constant_rate"]["R"], "by_type": C["constant_rate"]["by_type"]},
           "member_p_learn_used": env.types["member_active"]["timing"]["p_learn_used"],
           "member_p_learn_retry": env.types["member_active"]["timing"]["p_learn_retry"]}
    res["registered"] = run()
    grid = __import__("os").environ.get("CP_GRID")          # ip_shuffle rate grid (the rest of the constant kept)
    if grid:
        res["ips_grid"] = {r: run(rho={**rho0, "ip_shuffle": float(r)}) for r in grid.split(",")}
        out.write_text(json.dumps(res, indent=1, default=str))
        raise SystemExit(0)
    pl = TM["p_learn"]["fullscan_wifi"]
    d = float(np.median(TM["recon_s_wifi_member"]["samples"]))
    res["recon_median_member_s"] = d
    res["p_learn_cells"] = {m: {"k": v["learned"], "n": v["n_runs"], "p": v["p"],
                                "wilson_hi": round(wilson_hi(v["learned"], v["n_runs"]), 4)} for m, v in pl.items()}
    var = {}
    for m in ("ip_shuffle", "web_port_hop"):
        var[f"p_learn_{m}_wilson_hi"] = run(member_pl={m: res["p_learn_cells"][m]["wilson_hi"]})
    both = {m: res["p_learn_cells"][m]["wilson_hi"] for m in ("ip_shuffle", "web_port_hop")}
    var["p_learn_both_wilson_hi"] = run(member_pl=both)
    rc = {m: round(math.exp(-rho0[m] * d), 4) for m in ("ip_shuffle", "web_port_hop")}
    res["rate_consistent_p_learn"] = {"formula": "exp(-rho * d), d = median member recon", "values": rc,
                                      "at_rho_0.05": round(math.exp(-0.05 * d), 4)}
    var["p_learn_rate_consistent"] = run(member_pl=rc)
    for m in mov:
        if rho0[m]:
            var[f"minus_{m}"] = run(rho={**rho0, m: 0.0})
    for m, v in st0.items():
        if v:
            var[f"minus_{m}"] = run(st={**st0, m: 0.0})
    for m in [m for m in mov if rho0[m]] + [m for m, v in st0.items() if v]:
        var[f"only_{m}"] = run(rho={k: (rho0[k] if k == m else 0.0) for k in mov},
                               st={k: (v if k == m else 0.0) for k, v in st0.items()})
    var["only_forced_acl"] = run(rho={k: 0.0 for k in mov}, st={k: 0.0 for k in st0})
    for f in (0.01, 0.05):
        var[f"acl_legit_cost_{f}"] = run(acl_cost=f)
        var[f"only_forced_acl_legit_cost_{f}"] = run(rho={k: 0.0 for k in mov}, st={k: 0.0 for k in st0}, acl_cost=f)
    var["acl_off"] = run(acl_off=True)
    res["variants"] = var
    out.write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(res, default=str)[:4000])
    raise SystemExit(0)


rp.train_rate = probe
if __import__("os").environ.get("PLEARN_PATCH"):            # §36: the rate-dependent member p_learn (plearn_patch)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import plearn_patch  # noqa: E402
    plearn_patch.install(rp, mm, json.loads(Path(__import__("os").environ["PLEARN_PATCH"]).read_text()))
sys.argv = ["multi_mtd_ppo.py"] + argv
try:
    mm.main()
except SystemExit as e:
    if e.code not in (0, None):
        raise
