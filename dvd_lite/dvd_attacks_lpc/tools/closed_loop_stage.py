#!/usr/bin/env python3
"""EVAL_CRITERIA §46: one run of closed_loop_rate.py with a §45 policy (mtd/stage_controller.py).  Differences:
  - the attack starts at a random time (20 to 60 s) drawn from the block, the same for every arm of the block
  - the DVD mission repeats its waypoints until the run ends (a DO_JUMP item at its end), so the vehicle is flying the
    route during the whole attack; a run whose mission could not be extended is not valid
  - meta.json gets "stage" (policy file, hashes, onset) ; the flown route is read afterwards by tools/mission_track.py

usage: closed_loop_stage.py --arm {none,constant,cti_stage,ppo_cti,ppo_nocti,ip_check} <closed_loop_rate.py arguments>
"""
import json
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "mtd_internal"), str(ROOT / "tools")]
import stage_controller as SC  # noqa: E402

LOOP = r'''
import json,time
from pymavlink import mavutil
c=mavutil.mavlink_connection("tcp:127.0.0.1:5760",source_system=250,source_component=191)
c.wait_heartbeat(timeout=8)
def count():
    c.mav.mission_request_list_send(1,1); m=c.recv_match(type="MISSION_COUNT",blocking=True,timeout=3)
    c.mav.mission_ack_send(1,1,0); return m.count if m else None
n=count(); ack=None
if n and n>10:
    c.mav.mission_write_partial_list_send(1,1,n,n); e=time.time()+10
    while time.time()<e:
        q=c.recv_match(type=["MISSION_REQUEST","MISSION_REQUEST_INT","MISSION_ACK"],blocking=True,timeout=2)
        if q is None: continue
        if q.get_type()=="MISSION_ACK": ack=q.type; break
        c.mav.mission_item_int_send(1,1,q.seq,0,177,0,1,1,-1,0,0,0,0,0)
print(json.dumps({"before":n,"ack":ack,"after":count()}))
'''


def onset(block):
    return round(random.Random(46000 + block).uniform(20, 60), 1)


def repeat_mission():
    """append DO_JUMP (to item 1, for ever) to the mission that is being flown, on the CC loopback"""
    from tifs.config import CC
    from tifs.testbed import sh
    r = sh(f"docker exec {CC} python3 -c '{LOOP}'", timeout=40)
    try:
        d = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return {"error": r.stderr[-200:], "ok": False}
    return {**d, "ok": bool(d["before"]) and d["after"] == d["before"] + 1}


def install(arm, block):
    """patches closed_loop_rate; argv still names the arm "ppo" because its parser knows only its own arms"""
    import closed_loop_s41  # noqa: F401  (endpoint rule, CC CPU log, classifier time log)
    import closed_loop_rate as clr
    box, t_on = {}, onset(block)
    clr.BENIGN_S = t_on

    class Load:
        @staticmethod
        def load(stem, seed=0):
            box["ctl"] = SC.StageController(arm, seed=seed, onset_s=t_on, pool=lambda: box["mm"]._pool["n"] if "mm" in box else 0)
            return box["ctl"]
    clr.rr.RateController = Load
    clr.make_policy = lambda *a, **k: None
    clr.PoissonMoves = lambda rng: SC.StageMoves(box["ctl"])
    mm_class, prep = clr.MultiMTD, clr.prepare

    def mm_make(*a, **k):
        box["mm"] = mm_class(*a, **k)
        return box["mm"]

    def prepare(context, log=None):
        d = prep(context, log)
        d["repeat_mission"] = repeat_mission()
        d["ok"] = bool(d["ok"]) and d["repeat_mission"]["ok"]
        return d
    clr.MultiMTD, clr.prepare = mm_make, prepare
    run = clr.run

    def run_stage(a):
        m = run(a)
        p = Path(a.out) / m["run_id"] / "meta.json"
        d = json.loads(p.read_text())
        pol = json.loads(SC.POLICIES.read_text())
        d["arm"] = m["arm"] = arm
        d["stage"] = {"policy": pol["arms"][arm], "price": pol["price"], "sha256": pol["sha256"], "onset_s": t_on}
        p.write_text(json.dumps(d, indent=1, default=str))
        return m
    clr.run = run_stage
    return clr


if __name__ == "__main__":
    v = sys.argv
    i = v.index("--arm") + 1
    arm, v[i] = v[i], "ppo"
    if arm not in json.loads(SC.POLICIES.read_text())["arms"]:
        raise SystemExit(f"unknown arm {arm}")
    os.environ["TIFS_ARM_LABEL"] = arm
    install(arm, int(v[v.index("--block") + 1])).main()
