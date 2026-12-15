#!/usr/bin/env python3
"""
Real scenario campaigns on the DVD-lite testbed (run on the WSL host as root).

The attacker runs one fixed scenario (cti/scenarios.py) step by step; nothing adapts.  Per step the run log
keeps three separate records:
  attacker log  : what the attacker's tool did and returned (attack_lib events)
  ground truth  : scenario, step index, technique, stage, next technique, real FC state before/after every
                  manipulation / impact step (mode, armed, mission count read on the companion computer)
  (CTI view)    : built later from the captures only (build_windows.py) - no labels leak into it
Randomised per run: dwell between steps 5-20 s, step length 15-30 s, attack rate x0.5-1.5.

usage: collect_campaigns.py --out ~/tifs/data/cti_campaigns [--flight-reps 3 --ground-reps 1] [--seed 1]
"""
import argparse
import itertools
import json
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from campaign_graph import STAGE  # noqa: E402
from collect_dvd_dataset import HERE, post, prepare, sh, start_captures, stop  # noqa: E402
from scenarios import SCENARIOS  # noqa: E402

DEFAULT_RATE = {"recon_scan": 1.0, "mavlink_fingerprint": 1.0, "cc_bruteforce": 4.0, "param_extract": 1.0,
                "mission_extract": 1.0, "waypoint_inject": 1.0, "mode_inject": 0.5,
                "flight_termination": 1.0, "link_flood": 200.0, "battery_spoof": 5.0}
PRE_S, POST_S = 20, 15

FC_STATE = r'''
import json,time
from pymavlink import mavutil
c=mavutil.mavlink_connection("tcp:127.0.0.1:5760",source_system=250,source_component=191)
hb=None;e=time.time()+8
while time.time()<e:
    x=c.recv_match(type="HEARTBEAT",blocking=True,timeout=1)
    if x and x.get_srcSystem()==1 and x.autopilot!=8: hb=x;break
c.mav.mission_request_list_send(1,1); mc=c.recv_match(type="MISSION_COUNT",blocking=True,timeout=3)
print(json.dumps({"mode":hb.custom_mode if hb else None,"armed":bool(hb.base_mode&128) if hb else None,
                  "mission_count":mc.count if mc else None}))
'''


def fc_state():
    r = sh(f"docker exec companion-computer-lite python3 -c '{FC_STATE}'", timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {"error": r.stderr[-200:]}


def parse_events(stdout: str):
    out = {}
    for line in stdout.splitlines():
        if not line.startswith("{"):
            continue
        e = json.loads(line)
        if e["event"] == "connected":
            out["connected"] = e.get("ok")
        elif e["event"] == "end":
            out.update({k: v for k, v in e.items() if k not in ("t", "attack", "event")})
        elif e["event"] == "error":
            out["error"] = e.get("error")
    return out


def learned_endpoints(log, known):
    """The scripted attacker targets what its recon found: a host with 5760 open -> MAVLink endpoint, a host with
    3000 open -> web UI.  If recon finds nothing new (e.g. the port moved), the last known endpoint is kept.
    This is why MTD timing / intensity matters: a move AFTER recon makes the learned endpoint stale."""
    known = dict(known)
    for host, ports in (log.get("open_ports") or {}).items():
        if not host.startswith("10.13.0.") or host in ("10.13.0.2", "10.13.0.4", "10.13.0.5", "10.13.0.240"):
            continue
        if 5760 in ports:
            known["ATT_ROUTER"] = f"tcp:{host}:5760"
        if 3000 in ports:
            known["ATT_WEB"] = f"http://{host}:3000/login"
    return known


def env_flags(known):
    return " ".join(f"-e {k}={v}" for k, v in known.items())


def run_scenario(out: Path, rid: str, scen: str, context: str, rng: random.Random):
    steps = SCENARIOS[scen]["steps"]
    rdir = out / rid
    rdir.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": rid, "attack": "campaign", "kind": "campaign", "scenario": scen,
            "objective": SCENARIOS[scen]["objective"], "context": context, "attacker_ip": "10.13.0.240",
            "path": steps, "path_str": ">".join(steps), "steps": []}
    meta["prepare"] = prepare(context, {})
    meta["fc_initial"] = fc_state()
    procs, br = start_captures(rdir)
    meta["bridge"], meta["t_capture_start"] = br, time.time()
    time.sleep(PRE_S)
    logs = []
    known = {}
    for i, tech in enumerate(steps):
        dur = rng.uniform(15, 30)
        rate = DEFAULT_RATE[tech] * (1.0 if tech == "recon_scan" else rng.uniform(0.5, 1.5))
        fc_before = fc_state() if STAGE[tech] in ("MANIP", "IMPACT") else None
        t_s = time.time()
        r = sh(f"docker exec -e ATT_WORDLIST=dvd {env_flags(known)} attacker python3 /tmp/attack_lib.py {tech} "
               f"--duration {dur:.1f} --rate {rate:.3f}", timeout=dur + 240)
        t_e = time.time()
        logs.append(r.stdout)
        st = {"i": i, "technique": tech, "stage": STAGE[tech],
              "next_technique": steps[i + 1] if i + 1 < len(steps) else "END",
              "t_start": t_s, "t_end": t_e, "dur_req": round(dur, 1), "rate": round(rate, 3), "rc": r.returncode,
              "attacker_endpoints": known, "attacker_log": parse_events(r.stdout)}
        if tech == "recon_scan":
            known = learned_endpoints(st["attacker_log"], known)
        if fc_before is not None:
            fc_after = fc_state()
            st["ground_truth"] = {"fc_before": fc_before, "fc_after": fc_after,
                                  "vehicle_changed": (fc_before != fc_after) if "error" not in fc_after else None}
        meta["steps"].append(st)
        if i < len(steps) - 1:
            st["dwell_after"] = round(rng.uniform(5, 20), 1)
            time.sleep(st["dwell_after"])
    meta["t_attack_start"], meta["t_attack_end"] = meta["steps"][0]["t_start"], meta["steps"][-1]["t_end"]
    time.sleep(POST_S)
    stop(procs)
    meta["t_capture_end"] = time.time()
    (rdir / "attack.jsonl").write_text("".join(logs))
    (rdir / "meta.json").write_text(json.dumps(meta, indent=2, default=str))
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.expanduser("~user/tifs/data/cti_campaigns"))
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
        print(f"[{i+1}/{len(plan)}] {rid} rcs={[s['rc'] for s in m['steps']]} "
              f"changed={[s.get('ground_truth', {}).get('vehicle_changed') for s in m['steps'] if 'ground_truth' in s]} "
              f"elapsed={time.time()-t0:.0f}s", flush=True)
    post("reset", 60)


if __name__ == "__main__":
    main()
