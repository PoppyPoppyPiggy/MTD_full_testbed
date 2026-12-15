#!/usr/bin/env python3
"""
Real multi-step attack campaigns driven by a goal-directed attacker agent (run on the WSL host as root).

The branch a campaign takes is NOT drawn from a transition table.  The agent (attacker_model.py) has a
hidden profile (goal, planned option, stealth, insider/outsider, wordlist) and chooses each next technique
from what it currently believes, and its belief is updated only from what its tools really returned:
  - the brute force succeeds only if its wordlist happens to contain the real password,
  - mission_extract on the pad returns no mission (DVD loads the mission at stage 3) -> a hijacker re-plans
    from waypoint injection to mode injection,
  - the defender may move the MAVLink endpoint mid-campaign (mtd=rotate): the attacker's next MAVLink step
    is refused, its endpoint belief goes stale and it re-scans; with mtd=rotate_decoy it keeps talking to
    a decoy autopilot and believes it succeeded.
Three views are logged per step (meta.json["steps"]):
  attacker   : facts it believes before/after, its stated reason for the choice, what its tools returned
  defender   : the MTD action it took (if any) - the CTI-side inference is done offline (train_eval_flow.py)
  omniscient : true goal/profile, where its packets really went (real router / refused / decoy),
               real FC state (mode, armed, mission count) before and after every manipulation/impact step

usage: collect_campaigns.py --out ~/tifs/data/cti_campaigns --n 24 [--seed 1]
"""
import argparse
import json
import os
import random
import sys
import time
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mtd_internal"))
from attacker_model import Knowledge, attacker_update, initial_knowledge, policy, sample_profile  # noqa: E402
from campaign_graph import STAGE  # noqa: E402
from collect_dvd_dataset import HERE, post, prepare, sh, start_captures, stop  # noqa: E402

DEFAULT_RATE = {"recon_scan": 1.0, "mavlink_fingerprint": 1.0, "cc_bruteforce": 4.0, "param_extract": 1.0,
                "mission_extract": 1.0, "waypoint_inject": 1.0, "mode_inject": 0.5,
                "flight_termination": 1.0, "link_flood": 200.0, "battery_spoof": 5.0}
PRE_S, POST_S, MAX_STEPS = 20, 15, 7
MTD_AFTER = {"mavlink_fingerprint", "param_extract", "mission_extract", "cc_bruteforce"}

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
    ev = [json.loads(l) for l in stdout.splitlines() if l.startswith("{")]
    out = {}
    for e in ev:
        if e["event"] == "connected":
            out["ok"] = e.get("ok")
            out["fc_seen"] = {k: e.get(k) for k in ("armed", "custom_mode", "mav_type")}
            if not e.get("ok"):
                out["connect_failed"] = True
        elif e["event"] == "end":
            out.update({k: v for k, v in e.items() if k not in ("t", "attack", "event")})
        elif e["event"] == "error":
            out["error"] = e.get("error")
            if "Connection refused" in str(e.get("error")) or "reset" in str(e.get("error")).lower() \
                    or "no autopilot heartbeat" in str(e.get("error")):
                out["connect_failed"] = True
    return out


def run_campaign(out: Path, cid: str, context: str, mtd_mode: str, rng: random.Random):
    from dvd_internal_mtd import InternalMTD
    h = sample_profile(rng)
    wordlist = "dvd" if rng.random() < 0.5 else "generic"
    k: Knowledge = initial_knowledge(h)
    att_port = 5760 if "endpoint" in k.facts else None
    rdir = out / cid
    rdir.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": cid, "attack": "campaign", "kind": "campaign", "context": context, "mtd_mode": mtd_mode,
            "attacker_ip": "10.13.0.240", "truth_profile": {**asdict(h), "terminal": h.terminal,
                                                            "wordlist": wordlist}, "steps": [], "mtd_events": []}
    meta["prepare"] = prepare(context, {})
    meta["fc_initial"] = fc_state()
    procs, br = start_captures(rdir)
    meta["bridge"], meta["t_capture_start"] = br, time.time()
    time.sleep(PRE_S)
    mtd = InternalMTD()
    mtd_state = {"rotated": False, "decoy": False, "port": 5760}
    logs = []
    try:
        for i in range(MAX_STEPS):
            dist, why = policy(h, k)
            if not dist:
                meta["end_reason"] = why
                break
            tech = rng.choices(list(dist), weights=list(dist.values()))[0]
            belief_before = sorted(k.facts)
            port = att_port or 5760
            env = f"-e ATT_ROUTER=tcp:10.13.0.3:{port} -e ATT_WORDLIST={wordlist}"
            if tech == "recon_scan" and "endpoint_stale" in k.facts:
                env += " -e ATT_SCAN=full"
            # omniscient: where do the attacker's MAVLink packets really go right now
            if tech in ("recon_scan", "cc_bruteforce"):
                dest = "n/a"
            elif mtd_state["rotated"] and port == 5760:
                dest = "decoy" if mtd_state["decoy"] else "refused"
            else:
                dest = "real_router"
            fc_before = fc_state() if STAGE[tech] in ("MANIP", "IMPACT") else None
            dur = rng.uniform(15, 30)
            rate = DEFAULT_RATE[tech] * (1.0 if tech == "recon_scan" else rng.uniform(0.5, 1.5))
            t_s = time.time()
            r = sh(f"docker exec {env} attacker python3 /tmp/attack_lib.py {tech} --duration {dur:.1f} "
                   f"--rate {rate:.3f}", timeout=dur + 240)
            t_e = time.time()
            logs.append(r.stdout)
            res = parse_events(r.stdout)
            note = attacker_update(k, tech, res)
            if "endpoint_port" in note:
                att_port = note["endpoint_port"]
            step = {"i": i, "technique": tech, "stage": STAGE[tech], "t_start": t_s, "t_end": t_e,
                    "dur_req": round(dur, 1), "rate": round(rate, 3), "rc": r.returncode,
                    "attacker": {"belief_before": belief_before, "belief_after": sorted(k.facts),
                                 "blocked": sorted(k.blocked), "choice_dist": {t: round(p, 3) for t, p in dist.items()},
                                 "reason": why, "tool_output": res, "note": note, "port_used": port},
                    "omniscient": {"packets_reach": dest, "mtd": dict(mtd_state)}}
            if fc_before is not None:
                fc_after = fc_state()
                step["omniscient"]["fc_before"], step["omniscient"]["fc_after"] = fc_before, fc_after
                step["omniscient"]["real_effect"] = (fc_before != fc_after) if "error" not in fc_after else None
            meta["steps"].append(step)
            # defender's MTD reaction (scripted trigger, so that belief divergence is observed for real)
            if mtd_mode != "none" and not mtd_state["rotated"] and tech in MTD_AFTER:
                ev = mtd.mav_endpoint_rotate(decoy=(mtd_mode == "rotate_decoy"))
                mtd_state.update(rotated=True, decoy=mtd_mode == "rotate_decoy", port=ev["port"])
                meta["mtd_events"].append({**ev, "after_step": i})
            if i < MAX_STEPS - 1:
                gap = rng.uniform(5, 20)
                step["dwell_after"] = round(gap, 1)
                time.sleep(gap)
        else:
            meta["end_reason"] = {"why": "max steps"}
    finally:
        if mtd_state["rotated"]:
            meta["mtd_revert"] = mtd.revert_all()
    meta["path"] = [s["technique"] for s in meta["steps"]]
    meta["path_str"] = ">".join(meta["path"])
    if meta["steps"]:
        meta["t_attack_start"], meta["t_attack_end"] = meta["steps"][0]["t_start"], meta["steps"][-1]["t_end"]
    meta["attacker_final_belief"] = sorted(k.facts)
    time.sleep(POST_S)
    stop(procs)
    meta["t_capture_end"] = time.time()
    (rdir / "attack.jsonl").write_text("".join(logs))
    (rdir / "meta.json").write_text(json.dumps(meta, indent=2, default=str))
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
    mtd_cycle = ["none", "none", "rotate", "rotate_decoy"]
    plan = [(("ground", "flight")[i % 2], mtd_cycle[(i // 2) % 4]) for i in range(a.n)]
    (out / "plan.json").write_text(json.dumps(plan))
    t0 = time.time()
    for i, (ctx, mtd_mode) in enumerate(plan):
        tag = f"c{i:02d}"
        crng = random.Random(a.seed * 1000 + i)            # per-campaign stream -> resumable & reproducible
        if any(out.glob(f"*_{tag}_*/meta.json")):
            continue
        cid = f"{time.strftime('%Y%m%dT%H%M%S')}_{tag}_{ctx}_{mtd_mode}"
        m = run_campaign(out, cid, ctx, mtd_mode, crng)
        print(f"[{i+1}/{len(plan)}] {cid} goal={m['truth_profile']['goal']} path={m['path_str']} "
              f"end={m.get('end_reason', {}).get('why')} elapsed={time.time()-t0:.0f}s", flush=True)
    post("reset", 60)


if __name__ == "__main__":
    main()
