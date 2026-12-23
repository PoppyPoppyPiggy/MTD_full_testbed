#!/usr/bin/env python3
"""
Re-measure one effect-matrix cell IN FLIGHT, per intensity (EVAL_CRITERIA §13, registered 2026-12-23 before the run).

For each repetition r and each condition (none, mech@level ...) in the order random.Random(seed_base + r).shuffle:
  1 prepare("flight")  fresh SITL, armed, takeoff, AUTO mission (as every closed-loop run)
  2 the Wi-Fi attacker joins at the closed-loop address (TIFS_EXTRA_ALLOW) and knows the pre-MTD endpoints
  3 MultiMTD(in_flight=True) switches only that condition on, 1 s settle
  4 one attempt of the technique with the closed-loop attack command (tifs.testbed.run_attack); duration U(15, 30) s
    and rate DEFAULT_RATE x U(0.5, 1.5) from random.Random(seed_base + r), as tifs/scenario_runner.run_steps draws them
  5 achieved = tifs.scenario_runner.step_achieved (FC state before / after)
Valid cell: FC armed, in AUTO with a mission before the attack; attacker associated and reaching the CC; tool status
not env_error.  An invalid cell is run once more with the same condition and seed, whatever its result.

usage: measure_flight_cell.py --mech rate_limit --levels 0.5,0.75,1.0 --tech waypoint_inject --reps 6 --out FILE
       (root, TIFS_EXTRA_ALLOW=<attacker ip>; the .venv python with scapy / pymavlink)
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
from tifs import wifi_attacker as wa  # noqa: E402
from tifs.config import EXTRA_ALLOW, HARNESS_VERSION, MECHS  # noqa: E402
from tifs.probes import gcs_heartbeat_monitor, max_gap_since  # noqa: E402
from tifs.provenance import provenance  # noqa: E402
from tifs.scenario_runner import attack_status, step_achieved  # noqa: E402
from tifs.taxonomy import CHANGES_VEHICLE, DEFAULT_RATE  # noqa: E402
from tifs.testbed import fc_state, kill_attacks, parse_events, prepare, run_attack, sh, state_changed  # noqa: E402

AUTO = 3          # ArduCopter custom mode AUTO


def one(cond, tech, ip, rng_seed):
    rng = random.Random(rng_seed)
    dur = rng.uniform(15, 30)
    rate = DEFAULT_RATE[tech] * rng.uniform(0.5, 1.5)
    name, _, lvl = cond.partition("@")
    row = {"cond": cond, "mech": name, "level": float(lvl) if lvl else 0.0, "tech": tech, "seed": rng_seed,
           "dur_req": round(dur, 2), "rate": round(rate, 3), "t": time.time()}
    row["prepare"] = prepare("flight")
    mm = MultiMTD(in_flight=True)
    mm.revert_all()
    j = wa.join(ip=ip)
    row["join"] = j
    before = fc_state()
    row["fc_before"] = before
    a = [0.0] * len(MECHS)
    if name != "none":
        a[MECHS.index(name)] = float(lvl)
    t0 = time.time()
    row["active"] = mm.step(a)
    row["applied"] = [e for e in mm.log if e["t"] >= t0]
    time.sleep(1.0)
    store = {}
    mon = gcs_heartbeat_monitor(dur + 15, store)
    timed_out = False
    t_att = time.time()
    try:
        r = run_attack(tech, dur, rate, wa.endpoints(), extra_env="-e ATT_WORDLIST=dvd")
        rc, out = r.returncode, r.stdout
    except subprocess.TimeoutExpired as e:
        timed_out, rc = True, None
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        kill_attacks()
    log = parse_events(out)
    row["elapsed_s"] = round(time.time() - t_att, 2)
    row["status"] = attack_status(rc, timed_out, log)
    row["attacker_log"] = log
    after = fc_state() if tech in CHANGES_VEHICLE else None
    row["fc_after"] = after
    gt = None if after is None else {"fc_before": before, "fc_after": after,
                                     "vehicle_changed": state_changed(before, after)}
    row["ground_truth"] = gt
    mon.join()
    g = store.get("gcs") or {}
    row["gcs_link"] = {"n": g.get("n"), "max_gap_s": max_gap_since(g, t0) if "gaps" in g else None}
    try:
        row["achieved"] = bool(step_achieved(tech, log, gt, False))
    except KeyError:
        row["achieved"] = False
    why = []
    if not (before and before.get("armed") and before.get("mode") == AUTO and (before.get("mission_count") or 0) > 0):
        why.append("vehicle not armed in AUTO with a mission before the attack")
    if not (j.get("associated") and j.get("ping_replies")):
        why.append("attacker not associated / not reaching the CC")
    if row["status"] == "env_error":
        why.append("tool env_error")
    row["valid"], row["invalid_reason"] = not why, why
    mm.revert_all()
    wa.leave()
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mech", default="rate_limit")
    ap.add_argument("--levels", default="0.5,0.75,1.0")
    ap.add_argument("--tech", default="waypoint_inject")
    ap.add_argument("--reps", type=int, default=6)
    ap.add_argument("--seed-base", type=int, default=1300)
    ap.add_argument("--attacker-ip", default="192.168.13.15")
    ap.add_argument("--out", required=True)
    x = ap.parse_args()
    if x.attacker_ip not in EXTRA_ALLOW:
        ap.error("--attacker-ip must be in TIFS_EXTRA_ALLOW")
    conds = ["none"] + [f"{x.mech}@{lv}" for lv in x.levels.split(",")]
    plan = []
    for r in range(1, x.reps + 1):
        order = list(conds)
        random.Random(x.seed_base + r).shuffle(order)
        plan += [(r, c) for c in order]
    out = Path(x.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    res = {"registered": "EVAL_CRITERIA §13 (2026-12-23)", "harness_version": HARNESS_VERSION,
           "provenance": [provenance(args=vars(x))], "plan": plan, "rows": []}
    if out.exists():                                  # resume: keep finished valid cells
        res["rows"] = json.loads(out.read_text()).get("rows", [])
    sh("docker cp " + str(HERE.parent / "cti" / "attack_lib.py") + " attacker:/tmp/attack_lib.py")
    done = {(rw["rep"], rw["cond"]) for rw in res["rows"] if rw.get("valid") or rw.get("final")}
    for i, (r, c) in enumerate(plan):
        if (r, c) in done:
            continue
        for attempt in (1, 2):
            try:
                row = one(c, x.tech, x.attacker_ip, x.seed_base + r)
            except Exception as e:  # noqa: BLE001
                row = {"cond": c, "error": repr(e), "valid": False, "invalid_reason": ["exception"], "achieved": None}
                try:
                    MultiMTD(in_flight=True).revert_all()
                    wa.leave()
                except Exception:  # noqa: BLE001
                    pass
            row.update(rep=r, attempt=attempt, final=row.get("valid") or attempt == 2)
            res["rows"].append(row)
            out.write_text(json.dumps(res, indent=1, default=str))
            print(f"[{i + 1}/{len(plan)}] r{r} {c:18s} try {attempt} achieved={row.get('achieved')} "
                  f"valid={row.get('valid')} {row.get('invalid_reason')} status={row.get('status')} "
                  f"log={str(row.get('attacker_log'))[:90]}", flush=True)
            if row.get("valid"):
                break
    prepare("ground")
    wa.leave()


if __name__ == "__main__":
    main()
