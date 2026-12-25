#!/usr/bin/env python3
"""
§31 / §32 report of a merged mix run (registered rule only, nothing new decided here):
  verdict      tools/rate_decision.py's judge() on the selected (median-validation) seed, budget 0.5
  by_type      breach / R per attacker type for the selected PPO seed and every baseline that reports it
  intensity    tools/intensity_mass.py (per-mechanism mean intensity, >90 % flag)
  z_stats      per seed (from the seed process, or tools/zstats_from_saved.py output) and the selected seed
usage: s31_report.py MERGED_DIR [--zstats DIR_WITH_<tag>_s<k>/zstats.json --tag TAG] [--out OUT.json]
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from rate_decision import judge  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("merged")
    ap.add_argument("--zstats", default="")
    ap.add_argument("--tag", default="")
    ap.add_argument("--budget", default="0.5")
    ap.add_argument("--out", default="")
    x = ap.parse_args()
    r = json.loads((Path(x.merged) / "multi_mtd_ppo_report.json").read_text())
    P = r["ppo"][x.budget]
    sm = P["selected_median"]
    comp, verdict = judge(sm["paired_R_vs"], sm["ppo_feasible_all"])
    out = {"merged": x.merged, "seed": sm["seed"], "verdict": verdict, "comparisons": comp}
    bt = {"ppo_selected": (sm.get("heldout_eval") or {}).get("by_type")}
    for k, v in r["baselines"].items():
        if isinstance(v, dict):
            if "by_type" in v:
                bt[k] = v["by_type"]
            for kk, vv in v.items():
                if isinstance(vv, dict) and "by_type" in vv:
                    bt[f"{k}.{kk}"] = vv["by_type"]
    out["by_type"] = bt
    im = subprocess.run([sys.executable, str(HERE / "intensity_mass.py"), str(Path(x.merged) / "multi_mtd_ppo_report.json"),
                         "--budget", x.budget], capture_output=True, text=True).stdout
    out["intensity_table"] = im
    z = {}
    if x.zstats:
        for f in sorted(Path(x.zstats).glob(f"{x.tag}_s*/zstats.json")):
            d = json.loads(f.read_text())
            z[d["seed"]] = {"replay_same_R": d["same"], "z": d["z_stats"]}
    else:
        for i, ev in enumerate(P.get("seeds", [])):
            if ev.get("z_stats"):
                z[i] = {"z": ev["z_stats"]}
    if z:
        dims = list(next(iter(z.values()))["z"].keys())
        out["z_stats_selected"] = z.get(sm["seed"], {}).get("z")
        out["z_stats_seed_mean"] = {d: {k: round(float(np.mean([v["z"][d][k] for v in z.values()])), 3)
                                        for k in ("mean", "share_ge_1", "share_le_0", "std")} for d in dims}
        out["z_replay_all_same"] = all(v.get("replay_same_R", True) for v in z.values())
        out["z_n_seeds"] = len(z)
    txt = json.dumps(out, indent=1, default=str)
    if x.out:
        Path(x.out).write_text(txt)
    print(verdict, "| seed", sm["seed"])
    for nm, c in comp.items():
        print(f"  {nm:14s} R {c['ppo_R']:.4f} vs {c['baseline_R']:.4f} diff {c['R_diff']:+.4f} "
              f"ci95c [{c['R_ci95_cluster'][0]:+.4f},{c['R_ci95_cluster'][1]:+.4f}] holm {c['p_holm']} "
              f"breach {c['breach_diff']:+.4f} [{c['breach_ci95_cluster'][0]:+.4f},{c['breach_ci95_cluster'][1]:+.4f}]")
    print("by_type", json.dumps(bt, default=str)[:3000])
    print(im)
    if z:
        print("z selected", json.dumps(out["z_stats_selected"])[:1500])
        print("z seed mean", json.dumps(out["z_stats_seed_mean"])[:1500])


if __name__ == "__main__":
    main()
