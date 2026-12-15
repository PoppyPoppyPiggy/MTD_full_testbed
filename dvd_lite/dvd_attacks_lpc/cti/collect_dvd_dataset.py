#!/usr/bin/env python3
"""
Pipeline step 01 - labelled single-attack runs on the DVD-lite testbed (WSL host, root).

One run = fresh SITL (/reset + /stage1) -> operating context -> benign lead-in -> [attack] -> tail.
  context "ground": stage1 only (powered, C2 link up, on the pad)
  context "flight": stage2 (arm + takeoff) + stage3 (AUTO mission); the attack runs during the AUTO leg
Files per run (time-synchronised by the host clock):
  br.pcap       simulator bridge (attacker <-> CC router, CC web, SIM, FC links)
  wifi.pcap     CC wlan1 inside the companion-computer netns (C2 telemetry to the GCS over Wi-Fi)
  attack.jsonl  attacker-side action log with timestamps
  meta.json     plan, timestamps, context, preparation result
The attacker IP is used only to label windows (build_windows.py), never as a feature.

usage: collect_dvd_dataset.py --out ~/tifs/data/cti_raw [--reps 2 --benign-reps 5]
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
from tifs.config import ATTACKER_IP, SINGLE_DIR  # noqa: E402
from tifs.taxonomy import TECHNIQUES  # noqa: E402
from tifs.testbed import post, prepare, run_attack, sh, start_captures, stop  # noqa: E402

# fixed order: the seeded plan shuffle (reproducibility of the collected set) depends on it
ATTACKS = ["recon_scan", "mavlink_fingerprint", "cc_bruteforce", "param_extract", "mission_extract",
           "waypoint_inject", "mode_inject", "flight_termination", "link_flood", "battery_spoof"]
assert set(ATTACKS) == set(TECHNIQUES)
CONTEXTS = ["ground", "flight"]
PRE_S, ATTACK_S, POST_S = 25, 40, 20


def run_one(out: Path, run_id: str, attack: str, context: str) -> dict:
    rdir = out / run_id
    rdir.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": run_id, "attack": attack, "context": context, "pre_s": PRE_S, "attack_s": ATTACK_S,
            "post_s": POST_S, "attacker_ip": ATTACKER_IP, "host_time_start": time.time()}
    meta["prepare"] = prepare(context)
    procs, meta["bridge"] = start_captures(rdir)
    meta["t_capture_start"] = time.time()
    time.sleep(PRE_S)
    if attack != "benign":
        meta["t_attack_start"] = time.time()
        r = run_attack(attack, ATTACK_S)
        meta["t_attack_end"] = time.time()
        (rdir / "attack.jsonl").write_text(r.stdout)
        meta["attack_rc"] = r.returncode
        meta["attack_stderr_tail"] = r.stderr[-500:]
    else:
        time.sleep(ATTACK_S)
    time.sleep(POST_S)
    stop(procs)
    meta["t_capture_end"] = time.time()
    (rdir / "meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(SINGLE_DIR))
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--benign-reps", type=int, default=5)
    ap.add_argument("--attacks", default=",".join(ATTACKS))
    ap.add_argument("--contexts", default=",".join(CONTEXTS))
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    sh(f"docker cp {HERE / 'attack_lib.py'} attacker:/tmp/attack_lib.py")
    plan = [(atk, ctx, r) for atk, ctx, r in itertools.product(a.attacks.split(","), a.contexts.split(","),
                                                               range(a.reps))]
    plan += [("benign", ctx, r) for ctx in a.contexts.split(",") for r in range(a.benign_reps)]
    random.Random(a.seed).shuffle(plan)                   # interleave to avoid drift confounds
    (out / "plan.json").write_text(json.dumps(plan))
    t0 = time.time()
    for i, (atk, ctx, r) in enumerate(plan):
        if any(out.glob(f"*_{atk}_{ctx}_r{r}/meta.json")):
            continue                                       # resumable
        run_id = f"{time.strftime('%Y%m%dT%H%M%S')}_{atk}_{ctx}_r{r}"
        m = run_one(out, run_id, atk, ctx)
        print(f"[{i+1}/{len(plan)}] {run_id} rc={m.get('attack_rc')} hb={m['prepare'].get('hb')} "
              f"elapsed={time.time()-t0:.0f}s", flush=True)
    post("reset", 60)


if __name__ == "__main__":
    main()
