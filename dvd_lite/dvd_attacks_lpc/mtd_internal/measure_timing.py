#!/usr/bin/env python3
"""
Round 3: are the 0/1 effects a property of the attack tool or of the protocol?

The effect matrix gives the attacker its pre-MTD knowledge and switches the mechanism on before the attack, so a
moving mechanism always invalidates that knowledge (stopped = 1) and a static one never matters to a technique it
does not touch (0).  Here the attacker re-does its reconnaissance while the mechanism keeps moving, then waits a
dwell time and attacks: whether a move falls between reconnaissance and connection is a matter of timing, so the
outcome becomes a probability that can be predicted from the move period.

Trial (mechanism m at level L, move period T = move_period_s(L)):
  m on and moving (step every 0.5 s); random phase U(0, T); recon_scan with a full port sweep of the CC;
  endpoint learned from the recon (new service address for ip_shuffle, unknown open port of the CC for
  mav_port_hop); dwell U(5, 20) s; mavlink_fingerprint for 15 s.  achieved = MAVLink messages received.
  Also recorded: times of every move, and whether a move happened between the end of the recon and the connection.
Prediction under a uniform phase: P(achieved) ~ max(0, 1 - (dwell + recon tail) / T).

Output results/mtd_timing/timing.json.  usage: measure_timing.py [--n 8] [--seed 3]
"""
import argparse
import json
import random
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.config import CC_IP, HARNESS_VERSION, MAV_PORT, MECHS, RESULTS, move_period_s  # noqa: E402
from tifs.provenance import provenance  # noqa: E402
from tifs.scenario_runner import step_achieved  # noqa: E402
from tifs.testbed import learned_endpoints, parse_events, prepare, run_attack, sh  # noqa: E402

KNOWN_SERVICES = {22, 554, 3000, 5762, 5763, 8000, 8554, 5770}


def learn(log, known):
    """learned_endpoints + an unknown open port of the CC is taken as the moved MAVLink endpoint"""
    known = learned_endpoints(log, known)
    ports = set((log.get("open_ports") or {}).get(CC_IP, []))
    if MAV_PORT not in ports:
        cand = sorted(p for p in ports if p not in KNOWN_SERVICES and p >= 1024)
        if cand:
            known["ATT_ROUTER"] = f"tcp:{CC_IP}:{cand[0]}"
    return known


class Mover(threading.Thread):
    def __init__(self, mm, a):
        super().__init__(daemon=True)
        self.mm, self.a, self.stop_evt = mm, a, threading.Event()

    def run(self):
        while not self.stop_evt.is_set():
            self.mm.step(self.a)
            time.sleep(0.5)


def trial(spec, rng):
    name, _, lv = spec.partition("@")
    level = float(lv) if lv else 1.0
    mm = MultiMTD(in_flight=True)
    mm.revert_all()
    a = [0.0] * len(MECHS)
    mover = None
    period = None
    if name != "none":
        a[MECHS.index(name)] = level
        period = move_period_s(level)
        mover = Mover(mm, a)
        mover.start()
    phase = rng.uniform(0, period) if period else 0.0
    time.sleep(phase)
    t_rs = time.time()
    r = run_attack("recon_scan", 20, None, {}, extra_env="-e ATT_SCAN=full")
    rlog = parse_events(r.stdout)
    t_re = time.time()
    known = learn(rlog, {})
    dwell = rng.uniform(5, 20)
    time.sleep(dwell)
    t_as = time.time()
    try:
        r2 = run_attack("mavlink_fingerprint", 15, None, known)
        log = parse_events(r2.stdout)
    except Exception as e:                       # recorded as a failed attack
        log = {"error": repr(e)}
    t_ae = time.time()
    if mover:
        mover.stop_evt.set()
        mover.join(5)
    moves = [e["t"] for e in mm.log if e["what"] == "move"]
    # endpoint in force when the attack started vs the one the recon learned (stale knowledge = the cause of a
    # failure; the recon's end time is not when it probed the CC: nmap version detection keeps running on the
    # GCS ports for up to ~30 s after the CC was scanned)
    mv = [e for e in mm.log if e["what"] == "move" and e["t"] <= t_as]
    live = mv[-1] if mv else {}
    live_ep = (f"tcp:{live['service_ip']}:{MAV_PORT}" if "service_ip" in live else
               f"tcp:{CC_IP}:{live['port']}" if "port" in live else f"tcp:{CC_IP}:{MAV_PORT}")
    mm.revert_all()
    try:
        ach = step_achieved("mavlink_fingerprint", log, None, False)
    except KeyError:      # the tool wrote no result: unscored (None), not "not achieved" (AUTHENTICITY_AUDIT 2026-12-23)
        ach = None
    return {"spec": spec, "level": level, "period_s": period, "phase_s": round(phase, 2), "dwell_s": round(dwell, 2),
            "t_recon_start": t_rs, "t_recon_end": t_re, "t_attack_start": t_as, "t_attack_end": t_ae,
            "learned": known, "recon_open_cc": (rlog.get("open_ports") or {}).get(CC_IP),
            "moves": moves, "move_between_recon_and_attack": any(t_re - 5 <= t <= t_as + 1 for t in moves),
            "move_log": [{k: e.get(k) for k in ("t", "service_ip", "port")} for e in mm.log if e["what"] == "move"],
            "endpoint_live_at_attack": live_ep, "endpoint_learned": known.get("ATT_ROUTER"),
            "knowledge_fresh": known.get("ATT_ROUTER") == live_ep,
            "attacker_log": log, "achieved": ach,
            "predicted_p": None if not period else round(max(0.0, 1 - (dwell + 5) / period), 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=8)
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--specs", default="ip_shuffle@1.0,ip_shuffle@0.5,mav_port_hop@1.0,mav_port_hop@0.5")
    ap.add_argument("--out", default=str(RESULTS / "mtd_timing" / "timing.json"))
    x = ap.parse_args()
    out = Path(x.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(x.seed)
    sh(f"docker cp {Path(__file__).resolve().parent.parent / 'cti' / 'attack_lib.py'} attacker:/tmp/attack_lib.py")
    plan = [s for s in x.specs.split(",") for _ in range(x.n)] + ["none"] * max(2, x.n // 2)
    rng.shuffle(plan)
    res = {"harness_version": HARNESS_VERSION, "provenance": [provenance(args=vars(x))], "prepare": prepare("flight"),
           "rows": []}
    for i, spec in enumerate(plan):
        if i % 8 == 7:
            res.setdefault("re_prepare", []).append(prepare("flight"))
        try:
            row = trial(spec, rng)
        except Exception as e:
            row = {"spec": spec, "error": repr(e)}
            MultiMTD(in_flight=True).revert_all()
        res["rows"].append(row)
        out.write_text(json.dumps(res, indent=1, default=str))
        print(json.dumps({k: row.get(k) for k in ("spec", "phase_s", "dwell_s", "learned", "achieved",
                                                   "move_between_recon_and_attack", "predicted_p", "error")},
                         default=str), flush=True)
    summ = {}
    for spec in sorted(set(plan)):
        rr = [r for r in res["rows"] if r["spec"] == spec and "error" not in r]
        scored = [r for r in rr if r["achieved"] is not None]
        if rr:
            summ[spec] = {"n": len(rr), "n_unscored": len(rr) - len(scored),
                          "achieved": sum(r["achieved"] for r in scored) / len(scored) if scored else None,
                          "predicted_mean": None if rr[0].get("predicted_p") is None else
                          round(sum(r["predicted_p"] for r in rr) / len(rr), 3),
                          "move_between": sum(r["move_between_recon_and_attack"] for r in rr)}
    res["summary"] = summ
    out.write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
