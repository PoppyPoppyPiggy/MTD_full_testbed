#!/usr/bin/env python3
"""Best constant, periodic and CTI threshold rule for every price of a move (EVAL_CRITERIA §45), on the training blocks.

    python3 tools/tune_stage_rules.py OUT.json [IP_MAX]     about 3 min on 4 cores
Stage 1: every setting on 192 flights; stage 2: the best 8 of every kind and price again on 1,536 new flights.
A move count does not depend on the price for these rules, so one run of a setting serves all prices.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import fit_stage_sim as F  # noqa: E402
from tifs import stage_agents as G  # noqa: E402

DATA, TRAIN = ROOT / "docs/evidence/campaign_b_sim", list(range(18))
MECHS = [(1,), (2,), (1, 2), (0, 1), (0, 1, 2)]
RATES = [1 / 1200, 1 / 600, 1 / 300, 1 / 180, 1 / 120, 1 / 90, 1 / 60, 1 / 40, 1 / 30, 1 / 20, 1 / 10]
WIDE = bool(G.WORLD.get("wide"))                       # seven mechanisms (stage_sim.WIDE, §47)
if WIDE:
    MECHS = [(1,), (1, 3), (1, 6), (1, 3, 5), (1, 3, 6), (1, 3, 5, 6), (0, 1, 2, 3, 4, 5, 6)]
REACT = [(1,), (1, 3), (1, 3, 6), (1, 3, 5, 6)] if WIDE else [(1,), (1, 2)]
SCAN, ATTACK = ((1,), (1, 3), (1, 6)), ((0,), (3,), (6,), (1, 3), (1, 3, 5), (1, 3, 6), (1, 3, 5, 6))
PERIODS = [900, 600, 300, 180, 120, 90, 60, 45, 30, 20, 10]


def grid(columns):
    b, r = columns.index("pt_benign"), columns.index("pt_recon_scan")
    yield from (("constant", (x, m, d)) for x, m, d in product(RATES, MECHS, (0, 2, 4, 6, 8)))
    yield from (("periodic", (x, m, d)) for x, m, d in product(PERIODS, MECHS, (4, 8)))
    for (col, above, ths), avg, prob, gap, m in product(
            ((b, False, (.05, .1, .2, .3, .5)), (r, True, (.2, .3, .4, .5, .7))), (None, 0, 1, 2), (.1, .3, 1.0), (5, 30, 60, 120), REACT):
        yield from (("cti_threshold", (col, avg, th, above, prob, gap, m, 8)) for th in ths)


    rng = np.random.default_rng(3)                    # the two-threshold rule: 600 settings at random
    pick = lambda v: v[int(rng.integers(len(v)))]     # noqa: E731
    for _ in range(600):
        scan = pick([(r, True, pick((.2, .3, .4, .5, .7))), (b, False, pick((.1, .2, .3, .5)))])
        attack = pick([(b, False, pick((.03, .05, .1, .2, .3))), (r, False, pick((.02, .05, .1)))])
        yield "cti_stage", tuple((c, pick((None, 0, 1, 2)), th, up, pick(g)) for (c, up, th), g in
                                 ((scan, (30, 60, 120, 300)), (attack, (5, 30, 60, 120)))) + (pick((4, 8)),) + ((pick(SCAN), pick(ATTACK)) if WIDE else ())


def score(job):
    kind, arg, n, seed = job
    res = G.run(G.TimingEnv(fit, n, seed, ip_max=IP), getattr(G, kind)(*arg), price=.01)
    return kind, arg, float(res["J"].mean()), float(res["moves"].mean()), float(res["P"].mean()), float(res["R"].mean())


def best(rows, k):
    """{(kind, price): rows by U, best first}"""
    return {(kind, p): sorted((r for r in rows if r[0] == kind), key=lambda r: r[2] - p * r[3], reverse=True)[:k]
            for kind in ("constant", "periodic", "cti_threshold", "cti_stage") for p in G.PRICES}


fit, IP = F.load(DATA, TRAIN), int(sys.argv[2]) if len(sys.argv) > 2 else G.IP_MAX
if __name__ == "__main__":
    with ProcessPoolExecutor(4) as ex:
        one = list(ex.map(score, [(k, a, 192, 11) for k, a in grid(fit.columns)], chunksize=8))
        again = sorted({(r[0], r[1]) for v in best(one, 8).values() for r in v}, key=str)
        two = list(ex.map(score, [(k, a, 1536, 12) for k, a in again], chunksize=2))
    out = {}
    for (kind, p), (r, *_) in best(two, 1).items():
        out.setdefault(kind, {})[str(p)] = dict(arg=r[1], U=r[2] - p * r[3], J=r[2], moves=r[3], P=r[4], R=r[5])
        print(kind, p, r[1], "U %.3f J %.3f moves %.1f P %.3f R %.3f" % (r[2] - p * r[3], *r[2:]))
    # the constant policy as a function of its rate, for the comparison at equal move counts
    out["constant_rows"] = [r[1:] for r in one if r[0] == "constant"]
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1))
