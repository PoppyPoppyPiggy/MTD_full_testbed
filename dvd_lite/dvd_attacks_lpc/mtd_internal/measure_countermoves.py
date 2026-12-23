#!/usr/bin/env python3
"""
Measured counter-moves of the A2 attacker against the two static mechanisms (input of tifs/attacker/profiles.py).

  decoy        mav_decoy on (n) vs off (n, false-positive control), order shuffled.  After the MAVLink fingerprint
               the attacker runs `decoy_check` (cti/attack_lib.py): a decision rule fixed in advance (parameter
               count < 300 or no ATTITUDE stream -> decoy).  When it says "decoy", it sweeps every TCP port of the CC
               and tries each open one as a MAVLink endpoint (bypass = reaches the real autopilot).
               Reported: detection rate (TPR), false-positive rate, time to decide, bypass rate, time to bypass.
  quarantine   src_quarantine on (n) vs off (n/2 control), order shuffled.  The attacker takes a fresh, unused
               address on its own interface (10.13.0.200-239; not on the allow-list) and opens the MAVLink endpoint
               from it (`quarantine_probe`).  Reported: evasion rate (autopilot heartbeat received), time (address
               change + probe).  Impersonating an allow-listed member (FC, GCS, SIM) is NOT measured: an address
               conflict with the running simulator would disturb the vehicle; it is listed as a limitation.

A trial whose tool did not finish (non-zero exit, timeout, no result) is kept in "rows" with scored = false and left out
of every rate: a crashed probe is not a decoy that went unnoticed or a quarantine that held.

Vehicle prepared in flight once per block of trials (both checks only read).  Every trial reverts the MTD.
Output ~/tifs/results/mtd_countermoves.json {"rows": [...], "summary": {...}, "provenance": [...]}.
usage: measure_countermoves.py [--n 20] [--seed 11] [--out ...]
"""
import argparse
import json
import random
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.ci import summarize_times, wilson  # noqa: E402
from tifs.config import ATTACKER, ATTACKER_IP, MECHS, NET3, RESULTS  # noqa: E402
from tifs.provenance import provenance  # noqa: E402
from tifs.testbed import kill_attacks, ns, parse_events, prepare, run_attack, sh  # noqa: E402

BLOCK = 10


def attacker_dev():
    for line in ns(ATTACKER, "ip -o -4 addr show", check=False).stdout.splitlines():
        if f" {ATTACKER_IP}/" in line:
            return line.split()[1]
    raise RuntimeError("attacker interface not found")


def fresh_ip(rng, used):
    free = [f"{NET3}.{x}" for x in range(200, 240) if not any(u.startswith(f"{NET3}.{x}/") for u in used)]
    return rng.choice(free)


def vec(mech):
    a = [0.0] * len(MECHS)
    if mech:
        a[MECHS.index(mech)] = 1.0
    return a


def is_scored(row):
    """did the tool finish and write its result?"""
    key = {"decoy": "verdict", "quarantine": "heartbeat"}[row["kind"]]
    return row.get("rc") == 0 and (row.get("log") or {}).get(key) is not None


def attack(tech, dur, env):
    try:
        r = run_attack(tech, dur, None, extra_env=env)
        return r.returncode, parse_events(r.stdout)
    except subprocess.TimeoutExpired:
        kill_attacks()
        return None, {"timeout": True}


def trial(mm, kind, on, rng, dev):
    mech = {"decoy": "mav_decoy", "quarantine": "src_quarantine"}[kind]
    mm.revert_all()
    mm.step(vec(mech if on else None))
    time.sleep(1.0)
    row = {"kind": kind, "mech_on": on, "t": time.time()}
    if kind == "decoy":
        rc, log = attack("decoy_check", 20, "-e ATT_BYPASS=1")
        row.update(rc=rc, log=log, verdict=log.get("verdict"),
                   correct=(log.get("verdict") == ("decoy" if on else "real")),
                   t_decide_s=log.get("t_decide_s"), bypass=bool(log.get("bypass")),
                   t_bypass_s=log.get("t_bypass_s"))
    else:
        used = set(ns(ATTACKER, "ip -o -4 addr show", check=False).stdout.split())
        ip = fresh_ip(rng, used)
        t0 = time.time()
        ns(ATTACKER, f"ip addr add {ip}/24 dev {dev}")
        t_addr = time.time() - t0
        try:
            rc, log = attack("quarantine_probe", 10, f"-e ATT_SRC={ip}")
        finally:
            ns(ATTACKER, f"ip addr del {ip}/24 dev {dev}", check=False)
        row.update(src=ip, rc=rc, log=log, evaded=bool(log.get("heartbeat")),
                   t_addr_s=round(t_addr, 3), t_evade_s=round(t_addr + float(log.get("t_s") or 0), 3))
    row["scored"] = is_scored(row)
    mm.revert_all()
    return row


def summarize(rows):
    unscored = [r for r in rows if not is_scored(r)]
    rows = [r for r in rows if is_scored(r)]
    d_on = [r for r in rows if r["kind"] == "decoy" and r["mech_on"]]
    d_off = [r for r in rows if r["kind"] == "decoy" and not r["mech_on"]]
    q_on = [r for r in rows if r["kind"] == "quarantine" and r["mech_on"]]
    q_off = [r for r in rows if r["kind"] == "quarantine" and not r["mech_on"]]
    det = [r for r in d_on if r["verdict"] == "decoy"]
    out = {
        "unscored": {k: sum(r["kind"] == k for r in unscored) for k in ("decoy", "quarantine")},
        "mav_decoy": {
            "p_detect": wilson(len(det), len(d_on)),
            "false_positive": wilson(sum(r["verdict"] == "decoy" for r in d_off), len(d_off)),
            "t_detect_s": summarize_times([r["t_decide_s"] for r in det]),
            "p_bypass_given_detect": wilson(sum(r["bypass"] for r in det), len(det)),
            "t_bypass_s": summarize_times([r["t_bypass_s"] for r in det if r["bypass"]]),
            "t_sweep_s": summarize_times([r["t_bypass_s"] for r in det if r.get("t_bypass_s") is not None]),
        },
        "src_quarantine": {
            "p_evade": wilson(sum(r["evaded"] for r in q_on), len(q_on)),
            "control_reach_without_quarantine": wilson(sum(r["evaded"] for r in q_off), len(q_off)),
            "t_evade_s": summarize_times([r["t_evade_s"] for r in q_on if r["evaded"]]),
            "t_attempt_s": summarize_times([r["t_evade_s"] for r in q_on]),
        },
    }
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20, help="trials with the mechanism on, per counter-move")
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--out", default=str(RESULTS / "mtd_countermoves.json"))
    x = ap.parse_args()
    out = Path(x.out)
    res = json.loads(out.read_text()) if out.exists() else {"rows": []}
    res.setdefault("provenance", []).append(provenance(args=vars(x)))
    rng = random.Random(x.seed)
    plan = ([("decoy", True)] * x.n + [("decoy", False)] * x.n + [("quarantine", True)] * x.n
            + [("quarantine", False)] * max(5, x.n // 2))
    rng.shuffle(plan)
    done = len(res["rows"])
    sh(f"docker cp {HERE.parent / 'cti' / 'attack_lib.py'} {ATTACKER}:/tmp/attack_lib.py")
    dev = attacker_dev()
    mm = None
    for i, (kind, on) in enumerate(plan):
        if i < done:
            continue
        if mm is None or (i - done) % BLOCK == 0:
            prep = prepare("flight")
            mm = MultiMTD(in_flight=True)
        row = trial(mm, kind, on, rng, dev)
        row.update(i=i, prepare=prep if (i - done) % BLOCK == 0 else None)
        res["rows"].append(row)
        res["summary"] = summarize(res["rows"])
        out.write_text(json.dumps(res, indent=1, default=str))
        print(f"[{i + 1}/{len(plan)}] {kind:10s} on={on!s:5s} "
              + (f"verdict={row.get('verdict')} bypass={row.get('bypass')} t={row.get('t_decide_s')}"
                 if kind == "decoy" else f"src={row['src']} evaded={row['evaded']} t={row['t_evade_s']}"), flush=True)
    print(json.dumps(res["summary"], indent=1))


if __name__ == "__main__":
    main()
