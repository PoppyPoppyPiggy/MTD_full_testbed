#!/usr/bin/env python3
"""
Pipeline step 02 - fixed-scenario runs on the DVD-lite testbed (WSL host, root).

The attacker runs one fixed scenario (tifs/scenarios.py) step by step; nothing adapts.  Step execution and the
attacker-log / ground-truth records are in tifs/scenario_runner.py (shared with the closed loop, step 08).
The defender view is built later from the captures only (build_windows.py).

usage: collect_campaigns.py --out ~/tifs/data/cti_campaigns [--flight-reps 3 --ground-reps 1] [--seed 1]
"""
import argparse
import itertools
import json
import random
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from tifs.config import ATTACKER_IP, SCENARIO_DIR  # noqa: E402
from tifs.scenario_runner import run_steps  # noqa: E402
from tifs.scenarios import SCENARIOS  # noqa: E402
from tifs.testbed import fc_state, post, prepare, sh, start_captures, stop  # noqa: E402

PRE_S, POST_S = 20, 15


def run_scenario(out: Path, rid: str, scen: str, context: str, rng: random.Random) -> dict:
    steps = SCENARIOS[scen]["steps"]
    rdir = out / rid
    rdir.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": rid, "attack": "campaign", "kind": "campaign", "scenario": scen,
            "objective": SCENARIOS[scen]["objective"], "context": context, "attacker_ip": ATTACKER_IP,
            "path": steps, "path_str": ">".join(steps), "steps": []}
    meta["prepare"] = prepare(context)
    meta["fc_initial"] = fc_state()
    procs, meta["bridge"] = start_captures(rdir)
    meta["t_capture_start"] = time.time()
    time.sleep(PRE_S)
    logs = []
    run_steps(scen, rng, meta["steps"], logs)
    meta["t_attack_start"], meta["t_attack_end"] = meta["steps"][0]["t_start"], meta["steps"][-1]["t_end"]
    time.sleep(POST_S)
    stop(procs)
    meta["t_capture_end"] = time.time()
    (rdir / "attack.jsonl").write_text("".join(logs))
    (rdir / "meta.json").write_text(json.dumps(meta, indent=2, default=str))
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(SCENARIO_DIR))
    ap.add_argument("--flight-reps", type=int, default=3)
    ap.add_argument("--ground-reps", type=int, default=1)
    ap.add_argument("--scenarios", default=",".join(SCENARIOS))
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    sh(f"docker cp {HERE / 'attack_lib.py'} attacker:/tmp/attack_lib.py")
    plan = [(s, "flight", r) for s, r in itertools.product(a.scenarios.split(","), range(a.flight_reps))]
    plan += [(s, "ground", r) for s, r in itertools.product(a.scenarios.split(","), range(a.ground_reps))]
    random.Random(a.seed).shuffle(plan)
    (out / "plan.json").write_text(json.dumps(plan))
    t0 = time.time()
    for i, (scen, ctx, r) in enumerate(plan):
        tag = f"{scen}_{ctx}_r{r}"
        if any(out.glob(f"*_{tag}/meta.json")):
            continue
        rid = f"{time.strftime('%Y%m%dT%H%M%S')}_{tag}"
        m = run_scenario(out, rid, scen, ctx, random.Random(a.seed * 10_000 + i))
        changed = [s["ground_truth"].get("vehicle_changed") for s in m["steps"] if "ground_truth" in s]
        print(f"[{i+1}/{len(plan)}] {rid} rcs={[s['rc'] for s in m['steps']]} changed={changed} "
              f"elapsed={time.time()-t0:.0f}s", flush=True)
    post("reset", 60)


if __name__ == "__main__":
    main()
