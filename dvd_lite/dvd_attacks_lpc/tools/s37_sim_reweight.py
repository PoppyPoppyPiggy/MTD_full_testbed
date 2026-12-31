#!/usr/bin/env python3
"""
EVAL_CRITERIA §37 / §36 item 3: the simulator's member breach and R of each closed-loop arm per scenario, so that the
simulator's prediction can be weighted by the closed loop's block scenario mix.  The env is built by a seed process of
the trainer (training replaced, as tools/const_probe.py), with the §36 p_learn patch; every trajectory of the trace
set (train + validation + held-out) is evaluated with the trainer's evaluate() (common random numbers), episodes of
the member type are grouped by scenario.
  arms: none (all off, the forced ACL stays), constant (merged baselines constant_rate_f<b>), ppo (the merge's
  selected_median seed network, greedy, rp.rate_policy)
usage: s37_sim_reweight.py CODE_DIR PATCH_JSON MERGED_DIR BLOCKS_JSON OUT_JSON -- <a seed process's arguments>
"""
import collections
import json
import os
import sys
from pathlib import Path

import numpy as np

code, patch, merged, blocks, out = (Path(p) for p in sys.argv[1:6])
argv = sys.argv[sys.argv.index("--") + 1:]
sys.path[:0] = [str(code / "mtd"), str(code), str(Path(__file__).resolve().parent)]
import torch  # noqa: E402
import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402
import plearn_patch  # noqa: E402

frac = argv[argv.index("--budgets") + 1]
REP = json.loads((merged / "multi_mtd_ppo_report.json").read_text())
C = REP["baselines"][f"constant_rate_f{frac}"]
SEL = REP["ppo"][frac]["selected_median"]["seed"]
seed_dirs = REP.get("runs", {}).get("seed_dirs") if isinstance(REP.get("runs"), dict) else None


def find_seed_pt():
    for d in [merged.parent / f"seed{SEL}"] + [Path(p) for p in (seed_dirs or [])]:
        f = d / f"seed_f{frac}_s{SEL}.pt"
        if f.exists():
            return f
    raise SystemExit(f"no saved network for seed {SEL}")


def probe(env, B, **kw):
    mov = [mm.MECHS[i] for i in env.mov]
    st0 = np.array([C["static_levels"].get(m, 0.0) for m in mm.MECHS])
    net = torch.load(find_seed_pt(), weights_only=False)["net"]
    pols = {"none": rp.constant_rate_policy([0.0] * len(mov), np.zeros(len(mm.MECHS), dtype=int)),
            "constant": rp.constant_rate_policy([C["rho"].get(m, 0.0) for m in mov], st0),
            "ppo": rp.rate_policy(net, True)}
    runs = list(env.all_runs)
    scen = {str(r["run_id"].iloc[0]): mm.run_scenario(r) for r in runs}
    res = {"ppo_seed": SEL, "constant": {"rho": C["rho"], "static": C["static_levels"]}, "n_runs": len(runs), "arms": {}}
    for arm, pol in pols.items():
        ev = mm.evaluate(env, pol, runs=runs, budgets=B)
        agg = collections.defaultdict(lambda: [0.0, 0.0, 0])
        for ty, b, r, rn in zip(ev["type_ep"], ev["breach_ep"], ev["R_ep"], ev["run_ep"]):
            if ty == "member_active":
                a = agg[scen.get(rn, "?")]
                a[0] += b; a[1] += r; a[2] += 1
        res["arms"][arm] = {"by_scenario": {s: {"breach": round(v[0] / v[2], 4), "R": round(v[1] / v[2], 4), "n": v[2]}
                                            for s, v in sorted(agg.items())},
                            "by_type_all_runs": ev["by_type"]}
    bl = json.loads(blocks.read_text())
    # S37_ALL_BLOCKS=1: weight by every registered block (the prediction registered before results)
    done = set() if os.environ.get("S37_ALL_BLOCKS") else {int(p.name[6:]) for p in blocks.parent.glob("done_b*")}
    mb = [b["scenario"] for b in bl if b["type"] == "member" and (not done or b["block"] in done)]
    freq = collections.Counter(mb)
    res["block_scenarios_member"] = dict(freq)
    res["reweighted_member"] = {}
    for arm, v in res["arms"].items():
        bs = v["by_scenario"]
        cov = [s for s in freq if s in bs]
        w = sum(freq[s] for s in cov)
        res["reweighted_member"][arm] = {
            "breach": round(sum(freq[s] * bs[s]["breach"] for s in cov) / w, 4) if w else None,
            "R": round(sum(freq[s] * bs[s]["R"] for s in cov) / w, 4) if w else None,
            "blocks_covered": w, "blocks": sum(freq.values()), "missing": [s for s in freq if s not in bs]}
    out.write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(res["reweighted_member"], indent=1))
    raise SystemExit(0)


plearn_patch.install(rp, mm, json.loads(patch.read_text()))
rp.train_rate = probe
sys.argv = ["multi_mtd_ppo.py"] + argv
try:
    mm.main()
except SystemExit as e:
    if e.code not in (0, None):
        raise
