#!/usr/bin/env python3
"""Which defence action works in which attack stage?  One action, made once at a random moment of one stage, in the stage
simulator (docs/STAGE_SIM.md), compared with the same flight without it.

  attack_mtd_matrix.py OUT.json [FLIGHTS]
Value = added seconds until the attacker reaches its goal (300 s when it does not), mean over the flights in which the stage
came up, 95 % interval from resampled flights.  The attack is the whole flight; the action knows the real stage (no CTI),
so the table shows what timing is worth at best.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import fit_stage_sim as F  # noqa: E402
from tifs.stage_sim import PATHS, StageSim  # noqa: E402

READ, ACT = {"mavlink_fingerprint", "param_extract", "mission_extract", "cc_bruteforce"}, \
    {"waypoint_inject", "mode_inject", "flight_termination", "battery_spoof"}
STAGES = ("scan", "gap_scan", "read", "gap_read", "act")
ACTIONS = {"ip": ((1, 0, 0), 0), "mav_port": ((0, 1, 0), 0), "web_port": ((0, 0, 1), 0), "all": ((1, 1, 1), 0),
           "mav_port_decoys": ((0, 1, 0), 8), "all_decoys": ((1, 1, 1), 8)}


def stage(ph):
    if ph == "full":
        return "scan"
    if ph.startswith("dwell"):
        return "gap_scan" if ph.endswith("full") else "gap_read"
    return "read" if ph in READ else "act" if ph in ACT else None


def goal_time(s):
    return np.array([next((t - a for t, k in r["depth"] if k == len(PATHS[p])), 300.0) for r, a, p in zip(s.rec, s.start, s.path_id)]).clip(0, 300)


def cell(job):
    st, act, n = job
    s = StageSim(F.load(ROOT / "docs/evidence/campaign_b_sim"), n, 77)
    s.reset()
    who, dec = ACTIONS[act] if act else ((0, 0, 0), 0)
    if act is None and st:
        dec = 8
    rng, done, wait = np.random.default_rng(5), np.zeros(n, bool), rng_wait(n)
    since = np.full(n, -1)
    while not s.done:
        here = np.array([stage(p) == st for p in s.phase]) if act else np.zeros(n, bool)
        since = np.where(here, since + 1, -1)
        go = here & ~done & (since >= wait)           # some seconds into the stage
        done |= go
        s.step(go[:, None] * np.array(who, float), np.full(n, dec / 8))
    return goal_time(s), done


def rng_wait(n):
    return np.random.default_rng(6).integers(0, 4, n)


if __name__ == "__main__":
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 1200
    jobs = [(None, None, n), ("decoys", None, n)] + [(st, a, n) for a in ACTIONS for st in STAGES]
    with ProcessPoolExecutor(4) as ex:
        r = dict(zip([j[:2] for j in jobs], ex.map(cell, jobs)))
    base = {0: r[None, None][0], 8: r["decoys", None][0]}
    out = {"flights": n, "goal_time_none": float(base[0].mean()), "goal_time_decoys_only": float(base[8].mean()), "cells": {}}
    rng = np.random.default_rng(1)
    for a, (_, dec) in ACTIONS.items():
        for st in STAGES:
            t, d = r[st, a]
            x = (t - base[dec])[d]
            bs = x[rng.integers(0, len(x), (2000, len(x)))].mean(1)
            out["cells"][f"{a}|{st}"] = {"added_s": float(x.mean()), "ci95": [float(v) for v in np.percentile(bs, (2.5, 97.5))], "n": int(d.sum())}
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1))
    print("none", round(base[0].mean(), 1), "decoys only", round(base[8].mean(), 1))
    for a in ACTIONS:
        print(f"{a:16s}", "  ".join(f"{st} {out['cells'][f'{a}|{st}']['added_s']:+6.1f} (n{out['cells'][f'{a}|{st}']['n']})" for st in STAGES))
