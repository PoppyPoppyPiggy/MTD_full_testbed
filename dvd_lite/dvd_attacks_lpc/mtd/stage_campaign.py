#!/usr/bin/env python3
"""Runs the blocks of the stage experiment on several stacks at once (mtd/stage_run.py, one process per stack).

A block is one scenario and one seed with every cell (defence x attacker level) in a random order, all on one stack, so
the cells of a block are paired and stack or time drift is spread over them.  A run that is not valid is repeated once
in place; both records are kept.  No block is started that cannot finish before the time limit.

  stage_campaign.py --stacks 1,2,3 --cells none:3,all:3,all:4 --scenarios SC1_mission_hijack,SC2_mode_hijack \
      --hours 1 --window 180 --out DIR            (root; attacker = an allow-listed device unless --outsider)
"""
import argparse
import json
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from tifs.stack_lock import lock_stacks  # noqa: E402

lock = threading.Lock()


def one(stack, scenario, defence, level, block, seed, a, tag=""):
    env = {**os.environ, "TIFS_STACK": str(stack)}
    if not a.outsider:
        env["TIFS_EXTRA_ALLOW"] = f"10.{13 + stack}.0.240"
    cmd = [sys.executable, str(HERE / "stage_run.py"), "--scenario", scenario, "--defence", defence, "--level", str(level),
           "--window", str(a.window), "--block", f"{block}", "--seed", str(seed), "--out", str(Path(a.out) / ("runs" + tag))]
    try:
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=a.window + 600)
        line = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""
        res = json.loads(line) if line.startswith("{") else {"valid": False, "error": r.stderr[-400:]}
    except subprocess.TimeoutExpired:
        res = {"valid": False, "error": "run timed out"}
    res.update(stack=stack, scenario=scenario, defence=defence, level=level, block=block, seed=seed, t=time.time())
    with lock, open(Path(a.out) / "progress.jsonl", "a") as f:
        f.write(json.dumps(res) + "\n")
    return res["valid"]


def worker(stack, queue, a, t_end):
    while True:
        with lock:
            if not queue or time.time() + len(a.cells) * (a.window + a.overhead) > t_end:
                return
            block, scenario = queue.pop(0)
        cells = list(a.cells)
        random.Random(a.seed + block).shuffle(cells)
        for d, lv in cells:
            if not one(stack, scenario, d, lv, block, a.seed + block, a):
                one(stack, scenario, d, lv, block, a.seed + block, a, "_repeat")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stacks", required=True)
    ap.add_argument("--cells", required=True, help="defence:level,...  level = 0..4 or idle")
    ap.add_argument("--scenarios", required=True)
    ap.add_argument("--blocks", type=int, default=1000)
    ap.add_argument("--hours", type=float, default=1.0)
    ap.add_argument("--window", type=float, default=300.0)
    ap.add_argument("--overhead", type=float, default=200.0,
                    help="s per run beside the attack, for planning only: about 200 on the PC, 115 in the cloud")
    ap.add_argument("--seed", type=int, default=5000)
    ap.add_argument("--outsider", action="store_true")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    a.cells = [tuple(c.split(":")) for c in a.cells.split(",")]
    lock_stacks([int(k) for k in a.stacks.split(",")])
    Path(a.out).mkdir(parents=True, exist_ok=True)
    (Path(a.out) / "plan.json").write_text(json.dumps(vars(a) | {"t_start": time.time()}, indent=1))
    sc = a.scenarios.split(",")
    queue, t_end = [(b, sc[b % len(sc)]) for b in range(a.blocks)], time.time() + a.hours * 3600
    ts = [threading.Thread(target=worker, args=(int(k), queue, a, t_end)) for k in a.stacks.split(",")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    (Path(a.out) / "ALL_DONE").write_text(str(time.time()))


if __name__ == "__main__":
    main()
