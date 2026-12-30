#!/usr/bin/env python3
"""Campaign B of docs/EXPERIMENT_DESIGN.md (H2, H3): none (allow-list only), constant, PPO and PPO without CTI against
the level 4 seeker on the drone's Wi-Fi, 30 blocks.  One process per run (tools/closed_loop_s41.py), one block per
stack at a time, the arms of a block in a random order on one stack.  Policies, constant and CTI model are those of
EVAL_CRITERIA 41b (runs/s41b/start.json); their SHA-256 are checked before the first run.

A run that is not valid is repeated once in place; both records are kept.  Started again, it goes on with what is
missing: a (block, arm) with a valid run, or with two invalid ones, is not run again.

  campaign_b.py --stacks 0,1,2,3,4 --out DIR [--blocks 30] [--first-block 0]     (root, .venv_gpu python)
"""
import argparse
import hashlib
import json
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tifs.stack_lock import lock_stacks  # noqa: E402

ARMS = ("none", "constant", "ppo", "ppo_nocti")
SCENARIOS = ("SC1_mission_hijack", "SC2_mode_hijack", "SC3_crash", "SC4_telemetry_deception", "SC6_web_pivot",
             "SC7_exfiltration")
SEED, WINDOW_S = 5000, 300
CTI_DIR = "/home/user/tifs/e2e/e2e_20261217/results/cti_live_pooled"
PR4 = "/home/user/tifs/wt_d35/dvd_lite/dvd_attacks_lpc/mtd"
ENV = {"TIFS_EXTRA_ALLOW": "192.168.13.200", "TIFS_IPS_MODE": "move", "TIFS_HOP_SCHEDULE": "1",
       "TIFS_STATIC_INTENSITY": "prob", "TIFS_DECOY_MODE": "pool", "TIFS_HOP_TARGET": "decoy", "TIFS_PR4": PR4}
lock = threading.Lock()


def arm_order(block):
    arms = list(ARMS)
    random.Random(SEED + block).shuffle(arms)
    return arms


def command(arm, block, rep, out, start):
    pol, seed_pol = ((start["policy_dir_nocti"], start["seed_pol_nocti"]) if arm == "ppo_nocti"
                     else (start["policy_dir"], start["seed_pol"]))
    return [sys.executable, str(ROOT / "tools/closed_loop_s41.py"), "--arm", arm, "--policy-dir", pol, "--budget", "1.0",
            "--seed-pol", str(seed_pol), "--force-on", "src_quarantine@1.0", "--cti-dir", CTI_DIR,
            "--attacker-type", "member", "--attacker-profile", "seeker", "--attacker-level", "4",
            "--window", str(WINDOW_S), "--context", "flight", "--scenario", SCENARIOS[block % len(SCENARIOS)],
            "--block", str(block), "--seed", str(SEED + block), "--rep", str(rep), "--out", str(Path(out) / "runs")]


def environment(stack, start):
    env = {k: v for k, v in os.environ.items() if k not in ("TIFS_EP_ORDER", "TIFS_OBS_MASK", "TIFS_ARM_LABEL")}
    return {**env, **ENV, "TIFS_STACK": str(stack), "TIFS_CONST_JSON": start["const_json"]}


def tries(progress):
    """(block, arm) -> [valid, ...] of the runs so far"""
    out = {}
    for line in progress.read_text().splitlines() if progress.exists() else []:
        r = json.loads(line)
        out.setdefault((r["block"], r["arm"]), []).append(bool(r["valid"]))
    return out


def finished(done, block, arm):
    v = done.get((block, arm), [])
    return any(v) or len(v) >= 2


def one(stack, block, arm, rep, a, start):
    subprocess.run(["bash", "-c", f"source {ROOT}/infra_stacks/run_guard.sh; source {ROOT}/infra_stacks/mtd_guard.sh; "
                                  f"disk_guard campaign_b; mtd_guard {stack} b{block}_{arm}"])
    log, t0 = Path(a.out) / "logs" / f"b{block:03d}_{arm}_t{rep}.txt", time.time()
    res = {"valid": False}
    with open(log, "w") as f:
        try:
            subprocess.run(command(arm, block, rep, a.out, start), env=environment(stack, start), cwd=ROOT, stdout=f,
                           stderr=subprocess.STDOUT, timeout=WINDOW_S + 1800)
        except subprocess.TimeoutExpired:
            res["error"] = "run timed out"
    last = (log.read_text().strip().splitlines() or [""])[-1]
    if last.startswith("{"):
        res.update(json.loads(last))
    elif "error" not in res:
        res["error"] = last[:300]
    res.update(block=block, arm=arm, rep=rep, stack=stack, t_start=t0, run_s=round(time.time() - t0, 1), t=time.time())
    with lock, open(Path(a.out) / "progress.jsonl", "a") as f:
        f.write(json.dumps(res) + "\n")
    print(time.strftime("%H:%M:%S"), json.dumps({k: res.get(k) for k in ("stack", "block", "arm", "rep", "valid", "error", "run_s")}),
          flush=True)
    return res["valid"]


def worker(stack, queue, done, a, start):
    in_a_row = 0
    while in_a_row < 4:                              # four invalid runs in a row: the stack is broken, the others go on
        with lock:
            if not queue:
                return
            block = queue.pop(0)
        for arm in arm_order(block):
            while not finished(done, block, arm):
                ok = one(stack, block, arm, len(done.get((block, arm), [])), a, start)
                done.setdefault((block, arm), []).append(ok)
                in_a_row = 0 if ok else in_a_row + 1
    print(f"stack {stack} stopped: {in_a_row} invalid runs in a row", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stacks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--blocks", type=int, default=30)
    ap.add_argument("--first-block", type=int, default=0, help="a test block takes a number outside the campaign")
    ap.add_argument("--start-json", default="/home/user/tifs/runs/s41b/start.json")
    a = ap.parse_args()
    start = json.loads(Path(a.start_json).read_text())
    for p, h in start["sha256"].items():
        if "/runs/s40/" in p and hashlib.sha256(Path(p).read_bytes()).hexdigest() != h:
            raise SystemExit(f"{p} is not the file of section 41b")
    stacks = [int(k) for k in a.stacks.split(",")]
    lock_stacks(stacks)
    (Path(a.out) / "logs").mkdir(parents=True, exist_ok=True)
    blocks = range(a.first_block, a.first_block + a.blocks)
    git = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                         text=True).stdout.strip()
    with open(Path(a.out) / "plan.jsonl", "a") as f:
        f.write(json.dumps(vars(a) | {"t_start": time.time(), "code": git, "env": ENV, "window_s": WINDOW_S,
                                      "arm_order": {b: arm_order(b) for b in blocks},
                                      "scenario": {b: SCENARIOS[b % len(SCENARIOS)] for b in blocks}}) + "\n")
    done = tries(Path(a.out) / "progress.jsonl")
    queue = [b for b in blocks if not all(finished(done, b, arm) for arm in ARMS)]
    ts = [threading.Thread(target=worker, args=(k, queue, done, a, start)) for k in stacks]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    if all(finished(done, b, arm) for b in blocks for arm in ARMS):
        (Path(a.out) / "ALL_DONE").write_text(time.strftime("%F %T"))
    else:
        raise SystemExit("campaign incomplete")


if __name__ == "__main__":
    main()
