#!/usr/bin/env python3
"""Decision rule of docs/RATE_RETRAIN_PLAN.md §5 / EVAL_CRITERIA §20, applied to the merged rate-PPO reports.
Written and committed before any outcome was viewed (2026-12-23).

Per variant and budget, for the selected (median-validation) PPO seed:
  PPO beats a primary baseline (constant_rate, myopic_rate) on R when
    p_holm < 0.05 and the 97.5 % trajectory-cluster lower bound of (PPO - baseline) R > 0,
    the point difference >= 0.01,
    PPO is budget-feasible on the test runs,
    the upper 95 % cluster bound of (PPO - baseline) breach <= +0.02 (non-inferiority).
  "PPO beats both" needs both.  Budget 0.5 is primary; 0.25 secondary; other variants are appendix checks.
Usage: rate_decision.py RUNS_DIR [--out FILE]"""
import argparse
import json
from pathlib import Path

MIN_DIFF, NI_MARGIN = 0.01, 0.02
PRIMARY = ("constant_rate", "myopic_rate")


def fmt_p(p, n_boot=5000):
    """a bootstrap p of 0 means no resample crossed 0: report it as p < 1/n_boot"""
    if p is None:
        return "-"
    return f"<{1 / n_boot:.4f}" if p == 0 else f"{p:.4f}"


def judge(pr, feasible):
    out = {}
    for nm, c in pr.items():
        lo = c["ci975_cluster"][0]
        bd = c["breach_diff"]
        row = {"ppo_R": c["ppo_R"], "baseline_R": c["baseline_R"], "R_diff": c["mean_diff"],
               "R_ci95_cluster": c["ci95_cluster"], "R_ci975_cluster": c["ci975_cluster"],
               "p_cluster": c["p_cluster"], "p_holm": c.get("p_holm"),
               "breach_diff": bd["mean_diff"], "breach_ci95_cluster": bd["ci95_cluster"], "primary": nm in PRIMARY}
        if nm in PRIMARY:
            row["checks"] = {"holm_and_lower_bound": c["p_holm"] < 0.05 and lo > 0,
                             "min_diff": c["mean_diff"] >= MIN_DIFF, "feasible": bool(feasible),
                             "breach_non_inferior": bd["ci95_cluster"][1] <= NI_MARGIN}
            row["ppo_better"] = all(row["checks"].values())
        out[nm] = row
    prim = [out[n]["ppo_better"] for n in PRIMARY if n in out]
    verdict = ("PPO beats both" if len(prim) == 2 and all(prim) else
               "PPO beats only " + ",".join(n for n in PRIMARY if n in out and out[n]["ppo_better"]) if any(prim) else
               "PPO beats neither: the closed-form / constant rate is sufficient")
    return out, verdict


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    res = {}
    for v in ("main", "periodic", "event", "member"):
        f = Path(a.runs) / v / "multi_mtd_ppo_report.json"
        if not f.exists():
            res[v] = {"missing": str(f)}
            continue
        rep = json.loads(f.read_text())
        res[v] = {}
        for b, P in rep["ppo"].items():
            sm = P.get("selected_median")
            if not sm:
                res[v][b] = {"no_feasible_seed": True, "selection": P.get("selection")}
                continue
            comp, verdict = judge(sm["paired_R_vs"], sm["ppo_feasible_all"])
            res[v][b] = {"role": "primary" if (v == "main" and b == "0.5") else "secondary" if v == "main" else "appendix",
                         "seed": sm["seed"], "selection": P["selection"], "ppo_feasible_all": sm["ppo_feasible_all"],
                         "comparisons": comp, "verdict": verdict}
    txt = json.dumps(res, indent=1)
    if a.out:
        Path(a.out).write_text(txt)
    for v, r in res.items():
        for b, x in r.items():
            if isinstance(x, dict) and "comparisons" in x:
                print(v, b, x["role"], "seed", x["seed"], "|", x["verdict"])
                for nm, c in x["comparisons"].items():
                    print(f"   {nm:14s} R {c['ppo_R']:.4f} vs {c['baseline_R']:.4f} diff {c['R_diff']:+.4f} "
                          f"ci95c [{c['R_ci95_cluster'][0]:+.4f},{c['R_ci95_cluster'][1]:+.4f}] p {fmt_p(c['p_cluster'])} "
                          f"holm {fmt_p(c['p_holm'])} "
                          f"breach {c['breach_diff']:+.4f} ci95c [{c['breach_ci95_cluster'][0]:+.4f},{c['breach_ci95_cluster'][1]:+.4f}]"
                          + (f" checks {c['checks']}" if c.get("checks") else ""))
            else:
                print(v, b, x)


if __name__ == "__main__":
    main()
