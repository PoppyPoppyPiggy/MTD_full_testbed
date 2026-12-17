#!/usr/bin/env python3
"""Closed-loop arms from one PPO report (pre-registered: the selected-median seed of fold 0).
Prints 'PPO_POLICY|STATIC_VEC|THRESHOLD_VEC' (vectors as mech=level,...; 'none' if empty).
usage: pick_policies.py REPORT_DIR"""
import json
import sys
from pathlib import Path

d = Path(sys.argv[1])
r = json.loads((d / "multi_mtd_ppo_report.json").read_text())
frac = list(r["ppo"].keys())[0]
p = r["ppo"][frac].get("selected_median")
pol = str(d / p["policy"]) if p else ""


def vec(levels):
    return ",".join(f"{k}={v}" for k, v in levels.items() if v > 0) or "none"


s = r["baselines"][f"best_feasible_static_f{frac}"]["levels"]
t = r["baselines"][f"best_feasible_threshold_f{frac}"]["levels"]
print(f"{pol}|{vec(s)}|{vec(t)}")
