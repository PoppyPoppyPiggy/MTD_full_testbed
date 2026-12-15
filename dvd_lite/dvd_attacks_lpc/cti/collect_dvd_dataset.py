#!/usr/bin/env python3
"""
Labeled CTI data collection on the DVD-lite testbed (run on the WSL host as root).

One run = fresh SITL (/reset + /stage1) -> operating context -> benign lead-in -> [attack] -> tail.
  context "ground": stage1 only (P0: powered, C2 link up, on the pad)
  context "flight": stage2 (arm + takeoff) + stage3 (AUTO mission), attack during the AUTO leg (P2)
Sensors per run (time-synchronised by the host clock):
  br.pcap    simulator bridge (attacker <-> CC router, CC web, SIM, FC links)
  wifi.pcap  CC wlan1 inside the companion-computer netns (C2 telemetry to the GCS over Wi-Fi)
  attack.jsonl  attacker-side action log with timestamps (ground truth for windows)
  meta.json  plan, timestamps, context, versions
Ground truth is kept separate from features: the attacker IP is used only to label windows
(see build_windows.py), never as a feature.

usage: collect_dvd_dataset.py --plan default --out ~/tifs/data/cti_raw [--reps 2]
"""
import argparse
import itertools
import json
import os
import random
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
SIM_API = "http://127.0.0.1:8000"
ATTACKS = ["recon_scan", "mavlink_fingerprint", "cc_bruteforce", "param_extract", "mission_extract",
           "waypoint_inject", "mode_inject", "flight_termination", "link_flood", "battery_spoof"]
CONTEXTS = ["ground", "flight"]
PRE_S, ATTACK_S, POST_S = 25, 40, 20


def sh(cmd, **kw):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, **kw)


def post(stage, timeout=180):
    req = urllib.request.Request(f"{SIM_API}/{stage}", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except Exception as e:
        return f"err:{e}"


def bridge_iface():
    nid = sh("docker network inspect simulator -f '{{.Id}}'").stdout.strip()[:12]
    for cand in ("br-simulator", f"br-{nid}"):
        if sh(f"ip link show {cand}").returncode == 0:
            return cand
    raise RuntimeError("simulator bridge not found")


def cc_pid():
    return sh("docker inspect -f '{{.State.Pid}}' companion-computer-lite").stdout.strip()


def wait_heartbeat(timeout=90):
    code = ("from pymavlink import mavutil as m\n"
            "c=m.mavlink_connection('tcp:192.168.13.1:5760',source_system=254)\n"
            "print(c.wait_heartbeat(timeout=%d) is not None)" % timeout)
    r = sh(f"docker exec ground-control-station-lite python3 -c \"{code}\"", timeout=timeout + 20)
    return "True" in r.stdout


def prepare(context, log):
    log["reset"] = post("reset", 60)
    time.sleep(3)
    log["stage1"] = post("stage1", 180)
    # a CC container restart drops its Wi-Fi radio back to the host; re-attach it (idempotent)
    log["wifi_reattach"] = sh("bash /home/user/tifs/infra/reattach_cc_wifi.sh", timeout=90).stdout.strip()[-60:]
    log["hb"] = wait_heartbeat()
    time.sleep(5)
    if context == "flight":
        log["stage2"] = post("stage2", 180)
        time.sleep(3)
        log["stage3"] = post("stage3", 180)
        time.sleep(8)                      # mission uploaded, AUTO leg running
    return log


def start_captures(rdir):
    br = bridge_iface()
    p1 = subprocess.Popen(["tcpdump", "-i", br, "-s", "512", "-U", "-w", str(rdir / "br.pcap")],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    p2 = subprocess.Popen(["nsenter", "-t", cc_pid(), "-n", "tcpdump", "-i", "wlan1", "-s", "512", "-U",
                           "-w", str(rdir / "wifi.pcap")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    return [p1, p2], br


def stop(procs):
    for p in procs:
        p.send_signal(signal.SIGINT)
    for p in procs:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()


def run_one(out, run_id, attack, context):
    rdir = out / run_id
    rdir.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": run_id, "attack": attack, "context": context, "pre_s": PRE_S, "attack_s": ATTACK_S,
            "post_s": POST_S, "attacker_ip": "10.13.0.240", "host_time_start": time.time()}
    meta["prepare"] = prepare(context, {})
    procs, br = start_captures(rdir)
    meta["bridge"] = br
    meta["t_capture_start"] = time.time()
    time.sleep(PRE_S)
    if attack != "benign":
        meta["t_attack_start"] = time.time()
        r = sh(f"docker exec attacker python3 /tmp/attack_lib.py {attack} --duration {ATTACK_S}",
               timeout=ATTACK_S + 120)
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
    ap.add_argument("--out", default=os.path.expanduser("~user/tifs/data/cti_raw"))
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
        run_id = f"{time.strftime('%Y%m%dT%H%M%S')}_{atk}_{ctx}_r{r}"
        if any(out.glob(f"*_{atk}_{ctx}_r{r}/meta.json")):
            continue                                       # resumable
        m = run_one(out, run_id, atk, ctx)
        print(f"[{i+1}/{len(plan)}] {run_id} rc={m.get('attack_rc')} hb={m['prepare'].get('hb')} "
              f"elapsed={time.time()-t0:.0f}s", flush=True)
    post("reset", 60)


if __name__ == "__main__":
    main()
