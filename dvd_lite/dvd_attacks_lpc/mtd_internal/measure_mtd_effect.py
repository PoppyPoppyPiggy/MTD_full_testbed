#!/usr/bin/env python3
"""
Measured effect matrix of every MTD mechanism against every attack technique (WSL host, root).

For each mechanism m (alone, intensity 1.0; and "none" as the reference) and each technique t:
  1. prepare the vehicle (flight; ground for the Wi-Fi mechanisms, which are refused in flight)
  2. switch m on, run t with the attacker's pre-MTD knowledge (tcp:10.13.0.3:5760, web :3000)
  3. record: attacker tool result, real vehicle change (FC read on the CC loopback), C2 heartbeat gap at the GCS
  4. switch m off
Output ~/tifs/results/mtd_effect_matrix.json:
  {"rows": [{mech, tech, context, attack_rc, attacker_log, vehicle_changed, achieved, gcs_hb_max_gap_s, ...}]}
"achieved" = the technique produced its observable result (connected and its end event reports success /
items / params, or the vehicle changed for manipulation / impact techniques).  This matrix is what the
trace-driven training environment (mtd/multi_mtd_env.py) uses instead of assumed constants.

usage: measure_mtd_effect.py [--reps 1] [--mechs all] [--techs all]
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
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "cti"))
from campaign_graph import STAGE  # noqa: E402
from collect_campaigns import fc_state, parse_events  # noqa: E402
from collect_dvd_dataset import prepare, sh  # noqa: E402
from measure_internal_mtd import GCS, GCS_MON, bg  # noqa: E402
from multi_mtd import MECHS, MultiMTD  # noqa: E402

TECHS = ["recon_scan", "mavlink_fingerprint", "cc_bruteforce", "param_extract", "mission_extract",
         "waypoint_inject", "mode_inject", "flight_termination", "link_flood", "battery_spoof"]
DUR = {"recon_scan": 20, "cc_bruteforce": 20, "link_flood": 15}
RATE = {"cc_bruteforce": 4.0, "link_flood": 200.0, "battery_spoof": 5.0, "mode_inject": 0.5}


def decoy_lines():
    r = sh("docker exec companion-computer-lite sh -c 'wc -l < /tmp/mavlink_decoy.jsonl 2>/dev/null || echo 0'")
    try:
        return int(r.stdout.strip() or 0)
    except ValueError:
        return 0


def achieved(tech, log, gt, deceived=False):
    if STAGE[tech] in ("MANIP", "IMPACT") and gt is not None and gt.get("vehicle_changed") is not None:
        return bool(gt["vehicle_changed"])
    if deceived:                                   # everything the attacker got came from the decoy
        return False
    if tech == "mavlink_fingerprint":
        return (log.get("msg_types") or 0) > 0
    if tech == "recon_scan":
        return bool((log.get("open_ports") or {}).get("10.13.0.3"))
    if tech == "cc_bruteforce":
        return bool(log.get("success"))
    if log.get("connected") is False or "error" in log:
        return False
    if tech == "param_extract":
        return (log.get("params") or log.get("n_params") or 0) > 0 or bool(log.get("has_batt"))
    if tech == "mission_extract":
        return log.get("items") is not None and log.get("items", 0) > 0
    return bool(log.get("connected"))


LEGIT_PROBE = r'''
import json,socket,sys,time,urllib.request
ip,mp,wp=sys.argv[1],int(sys.argv[2]),int(sys.argv[3])
out={}
try:
    s=socket.create_connection((ip,mp),timeout=3); s.settimeout(3); d=s.recv(64); out["mav_tcp"]=len(d)>0; s.close()
except Exception: out["mav_tcp"]=False
try:
    urllib.request.urlopen(f"http://{ip}:{wp}/login",timeout=4); out["web"]=True
except Exception as e: out["web"]=getattr(e,"code",None) is not None
print(json.dumps(out))
'''


def legit_probe(ip="10.13.0.3", mp=5760, wp=3000):
    """A legitimate operator client on the GCS host (allow-listed address).  Default = published endpoints
    (an operator tool that is not told about the move); with the current mapping = an informed client."""
    r = subprocess.run(["docker", "exec", GCS, "python3", "-c", LEGIT_PROBE, ip, str(mp), str(wp)],
                       capture_output=True, text=True, timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {"error": r.stderr[-200:]}


def one(mm: MultiMTD, mech, tech, ctx):
    a = [0.0] * len(MECHS)
    name, _, lvl = mech.partition("@")              # "rate_limit@0.5" = mechanism at intensity 0.5
    if name != "none":
        a[MECHS.index(name)] = float(lvl) if lvl else 1.0
    gt_before = fc_state() if STAGE[tech] in ("MANIP", "IMPACT") else None
    store = {}
    dur = DUR.get(tech, 15)
    mon = threading.Thread(target=bg, args=(GCS, GCS_MON, dur + 12, store, "gcs"))
    mon.start()
    time.sleep(1.5)
    t0 = time.time()
    active = mm.step(a)
    applied = [e for e in mm.log if e["t"] >= t0]
    time.sleep(1.0)
    legit = legit_probe()
    legit_informed = legit_probe("10.13.0.3", mm.param.get("mav_port_hop", 5760), mm.param.get("web_port_hop", 3000))
    d0 = decoy_lines()
    r = sh(f"docker exec -e ATT_WORDLIST=dvd attacker python3 /tmp/attack_lib.py {tech} --duration {dur} "
           f"--rate {RATE.get(tech, 1.0)}", timeout=dur + 240)
    log = parse_events(r.stdout)
    deceived = decoy_lines() > d0                  # ground truth: the decoy logged the attacker's messages
    gt = None
    if gt_before is not None:
        after = fc_state()
        gt = {"fc_before": gt_before, "fc_after": after,
              "vehicle_changed": (gt_before != after) if "error" not in after else None}
    mon.join()
    mm.revert_all()
    g = store.get("gcs") or {}
    gaps = [d for (s, d) in g.get("gaps", []) if s >= t0 - 1]
    return {"mech": mech, "tech": tech, "context": ctx, "active": active, "applied": applied, "attack_rc": r.returncode,
            "attacker_log": log, "ground_truth": gt, "deceived": deceived, "legit_probe": legit, "legit_probe_informed": legit_informed,
            "achieved": achieved(tech, log, gt, deceived),
            "gcs_hb_max_gap_s": round(max(gaps), 2) if gaps else None, "gcs_hb_n": g.get("n")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--mechs", default="none," + ",".join(MECHS))
    ap.add_argument("--techs", default=",".join(TECHS))
    ap.add_argument("--out", default="/home/user/tifs/results/mtd_effect_matrix.json")
    x = ap.parse_args()
    out = Path(x.out)
    res = json.loads(out.read_text()) if out.exists() else {"rows": []}
    done = {(r["mech"], r["tech"], r.get("rep", 0)) for r in res["rows"]}
    sh(f"docker cp {HERE.parent / 'cti' / 'attack_lib.py'} attacker:/tmp/attack_lib.py")
    plan = [(m, t, k) for k in range(x.reps) for m in x.mechs.split(",") for t in x.techs.split(",")]
    for i, (mech, tech, k) in enumerate(plan):
        if (mech, tech, k) in done:
            continue
        ctx = "ground" if mech.split("@")[0] in ("wifi_psk_rot", "wifi_chan_hop") else "flight"
        prep = prepare(ctx, {})
        mm = MultiMTD(in_flight=(ctx == "flight"))
        mm.revert_all()
        row = one(mm, mech, tech, ctx)
        row.update(rep=k, prepare=prep, t=time.time())
        res["rows"].append(row)
        out.write_text(json.dumps(res, indent=1, default=str))
        print(f"[{i+1}/{len(plan)}] {mech:15s} {tech:20s} achieved={row['achieved']} rc={row['attack_rc']} "
              f"gap={row['gcs_hb_max_gap_s']}", flush=True)


if __name__ == "__main__":
    main()
