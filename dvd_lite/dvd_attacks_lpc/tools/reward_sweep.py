#!/usr/bin/env python3
"""
Reward-constant sensitivity and redesign sweep (simulation, CPU).

S0  baselines (No MTD, Static-8, Heuristic-0.7) per calibration -> reference costs; the CMDP budget is set
    relative to the Static policy's cost (an MTD load operators already accept), until measured C2-outage
    budgets replace it.
S1  manuscript reward: lambda_C x terminal scale x B_mtd on/off x r_surv on/off      (3 seeds)
S2  PBRS reward: lambda_c x breach penalty                                          (3 seeds)
S3  CMDP (Lagrangian PPO): budget = {0.5, 1, 2} x Static cost                      (5 seeds)
every factor crossed with calibration {paper (p_base .25), dvd0 (p_base 0)}.
Output: ~/tifs/runs/v12sweep/<cfg>/seed_<n>/  and  ~/tifs/results/reward_sweep.json

usage: reward_sweep.py [--episodes 1500] [--workers 28] [--summary-only]
"""
import argparse
import itertools
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
MTD = HERE.parent / "mtd"
sys.path.insert(0, str(MTD))
RUNS = Path(os.path.expanduser("~user/tifs/runs/v12sweep"))
RES = Path(os.path.expanduser("~user/tifs/results"))
PY = "/usr/bin/python3"


def baselines():
    from rl_environment_v12 import DefenseStrategy
    from rl_train_v12 import ConfigV12, evaluate
    out = {}
    for cal in ("paper", "dvd0"):
        for name, st in (("no_mtd", DefenseStrategy.BASELINE), ("static", DefenseStrategy.STATIC_MTD),
                         ("heuristic", DefenseStrategy.HEURISTIC_CTI)):
            cfg = ConfigV12(calibration=cal, eval_per_level=30)
            out[f"{cal}/{name}"] = evaluate(None, cfg, st)
    return out


def configs(base):
    cfgs = []
    for cal in ("paper", "dvd0"):
        for lc, ts, bm, sv in itertools.product((0.05, 0.5, 2.0), (1.0, 0.1), (True, False), (True, False)):
            args = ["--reward", "paper", "--lambda-c", lc, "--terminal-scale", ts, "--calibration", cal]
            args += [] if bm else ["--no-bmtd"]
            args += [] if sv else ["--no-surv"]
            cfgs.append((f"S1_{cal}_lc{lc}_ts{ts}_b{int(bm)}_s{int(sv)}", args, 3))
        for lc, bp in itertools.product((0.05, 0.5, 2.0), (100.0, 800.0)):
            cfgs.append((f"S2_{cal}_lc{lc}_bp{bp:.0f}",
                         ["--reward", "pbrs", "--lambda-c", lc, "--breach-penalty", bp, "--calibration", cal], 3))
        sc = base[f"{cal}/static"]["cost"]
        for f in (0.5, 1.0, 2.0):
            cfgs.append((f"S3_{cal}_budget{f}xstatic",
                         ["--reward", "cmdp", "--budget", round(f * sc, 4), "--calibration", cal], 5))
    return cfgs


def run(job):
    name, args, seed, eps = job
    out = RUNS / name / f"seed_{seed}"
    if (out / "final.pt").exists():
        return name, seed, 0
    out.mkdir(parents=True, exist_ok=True)
    cmd = [PY, str(MTD / "rl_train_v12.py"), *map(str, args), "--seed", str(seed), "--episodes", str(eps),
           "--out", str(out)]
    with open(out / "train.log", "w") as lf:
        r = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, env={**os.environ, "OMP_NUM_THREADS": "1"})
    return name, seed, r.returncode


def summarize(base):
    rows = {}
    for d in sorted(RUNS.iterdir()):
        evs = []
        for s in sorted(d.glob("seed_*/eval.jsonl")):
            lines = s.read_text().strip().splitlines()
            if lines:
                evs.append(json.loads(lines[-1]))
        if not evs:
            continue
        agg = {}
        for k in evs[0]:
            if isinstance(evs[0][k], (int, float)):
                v = np.array([e[k] for e in evs], dtype=float)
                agg[k] = [round(float(v.mean()), 4), round(float(1.96 * v.std(ddof=1) / np.sqrt(len(v))), 4)
                          if len(v) > 1 else 0.0]
        agg["n_seeds"] = len(evs)
        rows[d.name] = agg
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=1500)
    ap.add_argument("--workers", type=int, default=28)
    ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args()
    RES.mkdir(parents=True, exist_ok=True)
    bfile = RES / "reward_sweep_baselines.json"
    base = json.loads(bfile.read_text()) if bfile.exists() else baselines()
    bfile.write_text(json.dumps(base, indent=1))
    if not a.summary_only:
        jobs = [(n, args, s, a.episodes) for n, args, ns in configs(base) for s in range(ns)]
        print(len(jobs), "runs", flush=True)
        with ThreadPoolExecutor(a.workers) as ex:
            for i, (n, s, rc) in enumerate(ex.map(run, jobs)):
                print(i + 1, n, s, rc, flush=True)
    (RES / "reward_sweep.json").write_text(json.dumps({"baselines": base, "runs": summarize(base)}, indent=1))
    print("summary written")


if __name__ == "__main__":
    main()
