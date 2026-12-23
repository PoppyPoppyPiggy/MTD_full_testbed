#!/usr/bin/env python3
"""EVAL_CRITERIA §22 (exploratory): the §20 decision rule (tools/rate_decision.judge) on each §22 condition, plus the
constant rate, myopic price and PPO intensity that the §22 predictions refer to.  Usage: s22_decision.py S22_DIR"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rate_decision import judge, fmt_p  # noqa: E402

root = Path(sys.argv[1])
res = {}
for d in sorted(p for p in root.iterdir() if p.is_dir() and (p / "multi_mtd_ppo_report.json").exists()):
    rep = json.loads((d / "multi_mtd_ppo_report.json").read_text())
    for b, P in rep["ppo"].items():
        sm = P.get("selected_median")
        B = rep["baselines"]
        row = {"budget": b, "constant_rho": B[f"constant_rate_f{b}"]["rho"], "myopic_mu": B[f"myopic_rate_f{b}"]["mu"],
               "constant_use": B[f"constant_rate_f{b}"]["constant_rate"]["resource_use"],
               "no_mtd_R": B["no_mtd"]["R"]}
        if not sm:
            row["no_feasible_seed"] = True
        else:
            comp, verdict = judge(sm["paired_R_vs"], sm["ppo_feasible_all"])
            row.update(seed=sm["seed"], verdict=verdict, ppo_intensity=sm["mean_intensity"],
                       ppo_use=sm["heldout_eval"]["resource_use"], comparisons=comp)
        res[d.name] = row
        print(d.name, "budget", b, "|", row.get("verdict", "no feasible PPO seed"))
        print("   constant rho", row["constant_rho"], "myopic mu", row["myopic_mu"])
        for nm, c in row.get("comparisons", {}).items():
            print(f"   {nm:14s} R {c['ppo_R']:.4f} vs {c['baseline_R']:.4f} diff {c['R_diff']:+.4f} "
                  f"ci95c [{c['R_ci95_cluster'][0]:+.4f},{c['R_ci95_cluster'][1]:+.4f}] p {fmt_p(c['p_cluster'])} "
                  f"holm {fmt_p(c['p_holm'])} breach {c['breach_diff']:+.4f}")
(root / "s22_decision.json").write_text(json.dumps(res, indent=1))
