#!/usr/bin/env python3
"""
Real multi-step attack campaigns on the DVD-lite testbed (run on the WSL host as root).

One campaign = fresh SITL -> context (ground / flight) -> benign lead-in -> step_1 .. step_k along a path
of campaign_graph.GRAPH, separated by benign dwell gaps of random length -> tail.
Each step's technique, stage, host-clock start/end and rate are written to meta.json["steps"], so
build_windows.py labels every 1 s window with (technique, stage, step index, campaign path) -
the measured ground truth that augmented flows are tested against.

Randomised per campaign (to avoid a classifier keyed on fixed timing): dwell 5-20 s, step length
15-30 s, attack rate x0.5-1.5 of the attack_lib default (except nmap, which runs to completion).

usage: collect_campaigns.py --out ~/tifs/data/cti_campaigns --n 24 [--seed 1]
"""
import argparse
import json
import os
import random
import time
from pathlib import Path

from campaign_graph import STAGE, covering_plan
from collect_dvd_dataset import HERE, post, prepare, sh, start_captures, stop

DEFAULT_RATE = {"recon_scan": 1.0, "mavlink_fingerprint": 1.0, "cc_bruteforce": 4.0, "param_extract": 1.0,
                "mission_extract": 1.0, "waypoint_inject": 1.0, "mode_inject": 0.5,
                "flight_termination": 1.0, "link_flood": 200.0, "battery_spoof": 5.0}
PRE_S, POST_S = 20, 15


def run_campaign(out: Path, cid: str, path, context, rng: random.Random):
    rdir = out / cid
    rdir.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": cid, "attack": "campaign", "path": path, "path_str": ">".join(path), "context": context,
            "attacker_ip": "10.13.0.240", "kind": "campaign", "steps": []}
    meta["prepare"] = prepare(context, {})
    procs, br = start_captures(rdir)
    meta["bridge"], meta["t_capture_start"] = br, time.time()
    time.sleep(PRE_S)
    logs = []
    for i, tech in enumerate(path):
        dur = rng.uniform(15, 30)
        rate = DEFAULT_RATE[tech] * (1.0 if tech == "recon_scan" else rng.uniform(0.5, 1.5))
        t_s = time.time()
        r = sh(f"docker exec attacker python3 /tmp/attack_lib.py {tech} --duration {dur:.1f} --rate {rate:.3f}",
               timeout=dur + 180)
        t_e = time.time()
        logs.append(r.stdout)
        meta["steps"].append({"i": i, "technique": tech, "stage": STAGE[tech], "t_start": t_s, "t_end": t_e,
                              "dur_req": round(dur, 1), "rate": round(rate, 3), "rc": r.returncode,
                              "stderr_tail": r.stderr[-300:]})
        if i < len(path) - 1:
            gap = rng.uniform(5, 20)
            meta["steps"][-1]["dwell_after"] = round(gap, 1)
            time.sleep(gap)
    meta["t_attack_start"] = meta["steps"][0]["t_start"]
    meta["t_attack_end"] = meta["steps"][-1]["t_end"]
    time.sleep(POST_S)
    stop(procs)
    meta["t_capture_end"] = time.time()
    (rdir / "attack.jsonl").write_text("".join(logs))
    (rdir / "meta.json").write_text(json.dumps(meta, indent=2))
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.expanduser("~user/tifs/data/cti_campaigns"))
    ap.add_argument("--n", type=int, default=24)
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    sh(f"docker cp {HERE / 'attack_lib.py'} attacker:/tmp/attack_lib.py")
    rng = random.Random(a.seed)
    plan = [(p, ("ground", "flight")[i % 2]) for i, p in enumerate(covering_plan(a.n, a.seed))]
    (out / "plan.json").write_text(json.dumps(plan, indent=1))
    t0 = time.time()
    for i, (path, ctx) in enumerate(plan):
        tag = f"c{i:02d}"
        if any(out.glob(f"*_{tag}_*/meta.json")):
            continue
        cid = f"{time.strftime('%Y%m%dT%H%M%S')}_{tag}_{ctx}"
        m = run_campaign(out, cid, path, ctx, rng)
        print(f"[{i+1}/{len(plan)}] {cid} {m['path_str']} rcs={[s['rc'] for s in m['steps']]} "
              f"hb={m['prepare'].get('hb')} elapsed={time.time()-t0:.0f}s", flush=True)
    post("reset", 60)


if __name__ == "__main__":
    main()
