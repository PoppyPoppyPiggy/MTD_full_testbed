#!/usr/bin/env python3
"""Mean attack depth against attack time per arm, from finished runs (read only).

python tools/progress_curve.py --runs DIR -o progress_curve.json
Uses the run loader of show_experiment.py.  The time average of each curve is that arm's mean P.  Descriptive only."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import show_experiment as SE  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--runs", type=Path)
ap.add_argument("-o", type=Path, default=Path("progress_curve.json"))
ap.add_argument("--step", type=int, default=15)
a = ap.parse_args()


def depth(r, t):
    """share of the scenario's steps reached by attack time t"""
    return max([x["i"] + 1 for x in r["acts"] if x["r"] == "ok" and x["b"] <= min(t, r["T"])], default=0) / len(r["path"])


runs = SE.collect(a.runs or SE.find_runs())
order, full, table = SE.summary(runs)
T = max(r["T"] for r in runs)
res = {"blocks": len(full), "t": list(range(0, int(T) + 1, a.step)), "arms": {}}
for row in table:
    R = [r for r in runs if r["arm"] == row["arm"] and r["block"] in full]
    fine = [sum(depth(r, t + .5) for r in R) / len(R) for t in range(int(T))]
    res["arms"][row["arm"]] = {"name": row["name"], "n": len(R), "P": row["mean"], "P_from_curve": round(sum(fine) / len(fine), 3),
                               "depth": [round(sum(depth(r, t) for r in R) / len(R), 4) for t in res["t"]]}
a.o.write_text(json.dumps(res, ensure_ascii=False, indent=1))
for k, v in res["arms"].items():
    print(k, v["n"], v["P"], v["P_from_curve"], v["depth"])
