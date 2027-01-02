#!/usr/bin/env python3
"""Which defence action works in which attack stage?  One action, made once at a random moment of one stage, in the stage
simulator (docs/STAGE_SIM.md), compared with the same flight without it.

  attack_mtd_matrix.py OUT.json [FLIGHTS]
Values, mean over the flights in which the stage came up, 95 % interval from resampled flights:
  delay_s    added seconds until the attacker reaches its goal (300 s when it does not)
  mission_s  added seconds in which the vehicle flies its own mission (of 300 s of attack)
for four cases: the attacker and the moves of the testbed today; an attacker that keeps its connection and takes the vehicle
again after the operator got it back (30 s), against the same moves; against moves that end
open connections; and against the wider set of mechanisms (new session, password, mission; stage_sim.WIDE).
The attack is the whole flight; the action knows the real stage (no CTI), so the table shows what timing is worth at best.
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
WORLDS = {"today": {}, "persist": dict(attacker="persist", operator_s=30.0), "persist_cut": dict(attacker="persist", operator_s=30.0, cut=True),
          "persist_wide": dict(attacker="persist", operator_s=30.0, wide=True)}
STAGES = ("scan", "gap_scan", "read", "gap_read", "act", "held")
# action -> (mechanisms of stage_sim.WIDE that act once, decoys during the whole flight)
ACTIONS = {"ip": ((0,), 0), "mav_port": ((1,), 0), "web_port": ((2,), 0), "all": ((0, 1, 2), 0), "mav_port_decoys": ((1,), 8),
           "all_decoys": ((0, 1, 2), 8), "web_cred": ((4,), 0), "session": ((3,), 0), "refresh": ((5,), 0),
           "session_port_decoys": ((1, 3), 8), "session_port_decoys_refresh": ((1, 3, 5), 8), "key": ((6,), 0)}


def stage(ph, taken):
    tech = ph.split("|")[-1]
    if ph == "done" or (ph.startswith("dwell") and tech in ACT):
        return "held" if taken else None              # the vehicle has been changed and the attacker is not acting
    if ph == "full":
        return "scan"
    if ph.startswith("dwell"):
        return "gap_scan" if tech == "full" else "gap_read"
    return "read" if ph in READ else "act" if ph in ACT else None


def goal_time(s):
    return np.array([next((t - a for t, k in r["depth"] if k == len(PATHS[p])), 300.0) for r, a, p in zip(s.rec, s.start, s.path_id)]).clip(0, 300)


def acts(world):
    return [a for a, (m, _) in ACTIONS.items() if WORLDS[world].get("wide") or max(m) < 3]


def cell(job):
    """world, stage, action (None = never; stage "decoys" = decoys only) -> delay and mission seconds, flights with the stage"""
    world, st, act, n = job
    s = StageSim(F.load(ROOT / "docs/evidence/campaign_b_sim"), n, 77, **WORLDS[world])
    s.reset()
    who, dec = ACTIONS[act] if act else ((), 8 if st == "decoys" else 0)
    done, since = np.zeros(n, bool), np.full(n, -1)
    wait = np.random.default_rng(6).integers(0, 4, n)  # seconds into the stage
    while not s.done:
        here = np.array([stage(p, bool(r["lost"])) == st for p, r in zip(s.phase, s.rec)]) if act else done & False
        since = np.where(here, since + 1, -1)
        go = here & ~done & (since >= wait)
        done |= go
        p = np.zeros((n, len(s.movers)))
        p[np.ix_(go, list(who))] = 1.0
        s.step(p, np.full(n, dec / 8))
    return goal_time(s), 300 * s.mission_kept(), done


if __name__ == "__main__":
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 1200
    jobs = [(w, st, a, n) for w in WORLDS for st, a in [(None, None), ("decoys", None)] + [(st, a) for a in acts(w) for st in STAGES]]
    with ProcessPoolExecutor(4) as ex:
        r = dict(zip([j[:3] for j in jobs], ex.map(cell, jobs)))
    out, rng = {"flights": n, "worlds": {}}, np.random.default_rng(1)
    for w in WORLDS:
        base = {0: r[w, None, None], 8: r[w, "decoys", None]}
        o = out["worlds"][w] = {k: {"none": float(base[0][j].mean()), "decoys_only": float(base[8][j].mean()), "cells": {}}
                                for j, k in enumerate(("delay_s", "mission_s"))}
        for a in acts(w):
            dec = ACTIONS[a][1]
            for st in STAGES:
                *v, d = r[w, st, a]
                for j, k in enumerate(("delay_s", "mission_s")):
                    x = (v[j] - base[dec][j])[d]
                    bs = x[rng.integers(0, len(x), (2000, len(x)))].mean(1)
                    o[k]["cells"][f"{a}|{st}"] = {"added_s": float(x.mean()), "ci95": [float(q) for q in np.percentile(bs, (2.5, 97.5))], "n": int(d.sum())}
        for k in o:
            print(w, k, "none", round(o[k]["none"], 1), "decoys only", round(o[k]["decoys_only"], 1))
            for a in acts(w):
                print(f"  {a:27s}", "  ".join(f"{st} {o[k]['cells'][f'{a}|{st}']['added_s']:+6.1f}" for st in STAGES))
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1))
