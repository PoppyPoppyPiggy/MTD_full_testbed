#!/usr/bin/env python3
"""
EVAL_CRITERIA §39 item 3: monotone (in the move rate) resource use of the keyed movers.

A mover's level sets its period, a higher level moves more often, and every move costs a non-negative amount of
each resource, so its extra use cannot fall with the level.  The session-matched table (§38a) has ip_shuffle C2
0 / 2,396 / 1,370 B/s at levels 0.5 / 0.75 / 1.0 (s23_m1, own reference 2 rows): the fall from 0.75 to 1.0 is
session drift (the s23_m1 C2 fell from 30.4 to 24.5 kB/s over the session), and the rate line built from it falls
between rho 0.02 and 0.05, which the constant policy exploited in §38a.  This pools adjacent levels that violate
monotonicity (PAVA, weights = row counts) on the per-level extra use over the context's pooled reference, per
resource, for the movers given, and writes a table whose rows of a pooled block all carry the pooled value
(reference + pooled extra), so load_resources (unchanged) charges it.
usage: resources_monotone.py IN_JSON OUT_JSON [MECH ...]   (default: ip_shuffle_move mav_port_hop web_port_hop)
"""
import json
import statistics as st
import sys
from pathlib import Path

RES = ["cc_cpu_s", "c2_bytes_s", "legit_unavail"]
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
mechs = sys.argv[3:] or ["ip_shuffle_move", "mav_port_hop", "web_port_hop"]
d = json.loads(src.read_text())
rows = d["rows"]


def pava(v, w):
    """non-decreasing least-squares fit; returns the fitted values and the blocks (index lists)"""
    blocks = [[i] for i in range(len(v))]
    val, wt = list(v), list(w)
    i = 0
    while i < len(val) - 1:
        if val[i] > val[i + 1] + 1e-12:
            nw = wt[i] + wt[i + 1]
            val[i] = (val[i] * wt[i] + val[i + 1] * wt[i + 1]) / nw
            wt[i] = nw
            blocks[i] += blocks[i + 1]
            del val[i + 1], wt[i + 1], blocks[i + 1]
            i = max(i - 1, 0)
        else:
            i += 1
    out = [0.0] * len(v)
    for b, x in zip(blocks, val):
        for j in b:
            out[j] = x
    return out, blocks


log = []
for ctx in sorted({r["context"] for r in rows}):
    ref = {k: st.median(float(r[k]) for r in rows if r["context"] == ctx and r["mech"] == "none") for k in RES}
    for m in mechs:
        g = [r for r in rows if r["context"] == ctx and r["mech"] == m]
        levels = sorted({float(r["level"]) for r in g})
        if len(levels) < 2:
            continue
        for k in RES:
            ext = [max(0.0, st.median(float(r[k]) for r in g if float(r["level"]) == l) - ref[k]) for l in levels]
            n = [sum(1 for r in g if float(r["level"]) == l) for l in levels]
            fit, blocks = pava(ext, n)
            if any(len(b) > 1 for b in blocks):
                for l, f in zip(levels, fit):
                    for r in g:
                        if float(r["level"]) == l:
                            r[k] = ref[k] + f
                log.append({"context": ctx, "mech": m, "resource": k, "levels": levels, "n": n,
                            "extra_before": [round(x, 4) for x in ext], "extra_after": [round(x, 4) for x in fit]})
d["monotone"] = {"rule": "PAVA over levels (weights = rows) of the per-level median extra use over the pooled "
                         "no-MTD reference; pooled rows carry reference + pooled extra", "from": str(src), "pooled": log}
dst.write_text(json.dumps(d, indent=1))
print(json.dumps(log, indent=1))
