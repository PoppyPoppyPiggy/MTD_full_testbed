#!/usr/bin/env python3
"""
Pipeline step 09 - network performance and resilience of every recorded run (offline, no testbed access).

Inputs : run folders of steps 01 (single attacks), 02 (fixed scenarios), 08 (closed loop)
Outputs: ~/tifs/results/analysis/
           series/<set>/<run_id>.csv     1 s series: throughput, heartbeat age, PDV, jitter, FC loss, Q(t)
           network_metrics.csv           one row per run x phase (pre / attack / post / all), p50/p95/p99
           resilience_metrics.csv        one row per run (loss area, R_norm, R_hrm, detect / respond / recover)
Cached per run: a run is re-analysed only if its series/<set>/<run_id>.json is missing (--force to redo all).
Runs without FC traffic on the C2 capture are skipped and listed, not scored.

usage: analyze_runs.py [--sets single,scenario,closed_loop] [--jobs 4] [--force]
"""
import argparse
import json
import sys
import traceback
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.config import CLOSED_LOOP_DIR, RESULTS, SCENARIO_DIR, SINGLE_DIR  # noqa: E402
from tifs.metrics.network import analyse_run  # noqa: E402
from tifs.metrics.resilience import performance_curve, resilience  # noqa: E402
from tifs.scenario_runner import objective_reached  # noqa: E402

SETS = {"single": SINGLE_DIR, "scenario": SCENARIO_DIR, "closed_loop": CLOSED_LOOP_DIR}
OUT = RESULTS / "analysis"
ID_KEYS = ["run_id", "kind", "attack", "scenario", "context", "policy"]


def one(args):
    set_name, run_dir, force = args
    run_dir = Path(run_dir)
    sfile = OUT / "series" / set_name / f"{run_dir.name}.csv"
    jfile = sfile.with_suffix(".json")
    if not force and jfile.exists():
        return json.loads(jfile.read_text())
    try:
        meta = json.loads((run_dir / "meta.json").read_text())
        if meta.get("steps") and meta.get("objective_reached") is None:
            meta["objective_reached"] = objective_reached(meta["steps"])
        series, net_rows = analyse_run(run_dir)
        curve = performance_curve(series, meta)
        series = series.merge(curve, on="t_rel")
        ident = {k: meta.get(k) for k in ID_KEYS}
        ident.update(set=set_name, kind=meta.get("kind", "single"))
        res = dict(ident, **resilience(curve, meta))
        out = {"network": [dict(ident, **r) for r in net_rows], "resilience": res}
        sfile.parent.mkdir(parents=True, exist_ok=True)
        series.to_csv(sfile, index=False)
        tmp = jfile.with_suffix(".tmp")                 # a half-written file would be taken for a finished run
        tmp.write_text(json.dumps(out, default=float))
        tmp.replace(jfile)
        return out
    except Exception:
        return {"error": f"{run_dir.name}: {traceback.format_exc(limit=2)}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", default=",".join(SETS))
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    jobs = [(s, str(d), a.force) for s in a.sets.split(",") if SETS[s].exists()
            for d in sorted(SETS[s].iterdir()) if (d / "meta.json").exists()]
    net, res = [], []
    with ProcessPoolExecutor(a.jobs) as ex:
        for i, r in enumerate(ex.map(one, jobs)):
            if "error" in r:
                print("skip", r["error"].splitlines()[0], flush=True)
                continue
            net += r["network"]
            res.append(r["resilience"])
            if (i + 1) % 20 == 0:
                print(f"{i+1}/{len(jobs)}", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(net).to_csv(OUT / "network_metrics.csv", index=False)
    pd.DataFrame(res).to_csv(OUT / "resilience_metrics.csv", index=False)
    print(f"runs={len(res)} -> {OUT}")


if __name__ == "__main__":
    main()
