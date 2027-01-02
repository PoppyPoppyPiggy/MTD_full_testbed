#!/usr/bin/env python3
"""What each mechanism adds in each attack stage, for the linked policy (stage_agents.Net, link=True; EVAL_CRITERIA 47c).

  stage_gain.py OUT.json [FLIGHTS]      training blocks 0-17 only
Seconds of own mission (of 300) gained by one action, on top of what it is used with: a port move on top of the decoys, a
session cut on top of the port move, the mission restore on top of both.  Stages are stage_agents.PHASES."""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import fit_stage_sim as F  # noqa: E402
from tifs.stage_agents import PHASES, phase_id  # noqa: E402
from tifs.stage_sim import WIDE, StageSim  # noqa: E402

# mechanism -> (what is done, what it is compared with)
ADDS = {0: ((0,), ()), 1: ((1,), ()), 2: ((2,), ()), 3: ((1, 3), (1,)), 4: ((4,), ()), 5: ((1, 3, 5), (1, 3)), 6: ((6,), ())}


def cell(job):
    who, ph, n = job
    s = StageSim(F.load(ROOT / "docs/evidence/campaign_b_sim", list(range(18))), n, 78, attacker="persist", operator_s=30.0, wide=True)
    s.reset()
    done, since, wait = np.zeros(n, bool), np.full(n, -1), np.random.default_rng(6).integers(0, 4, n)
    while not s.done:
        since = np.where(np.array([phase_id(p) == ph for p in s.phase]), since + 1, -1)
        go = ~done & (since >= wait)
        done |= go
        p = np.zeros((n, len(WIDE)))
        p[np.ix_(go, list(who))] = 1.0
        s.step(p, np.ones(n))
    return 300 * s.mission_kept(), done


if __name__ == "__main__":
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 288
    jobs = sorted({(w, k, n) for pair in ADDS.values() for w in pair for k in range(1, len(PHASES))})
    with ProcessPoolExecutor(4) as ex:
        r = dict(zip(jobs, ex.map(cell, jobs)))
    g = [[0.0] * len(WIDE)] + [[float((r[a, k, n][0] - r[b, k, n][0])[r[a, k, n][1]].mean()) for a, b in ADDS.values()] for k in range(1, len(PHASES))]
    Path(sys.argv[1]).write_text(json.dumps({"flights": n, "blocks": "0-17", "stages": PHASES, "mechanisms": WIDE, "gain_s": g}, indent=1))
    for ph, row in zip(PHASES, g):
        print(f"{ph:11s}", "  ".join(f"{m[:8]} {x:+5.1f}" for m, x in zip(WIDE, row)))
