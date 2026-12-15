#!/usr/bin/env python3
"""
Measured values for the simulator constants that had no basis (docs/REWARD_REDESIGN.md section 3).

  p_base      1 - success rate of attack steps on the undefended DVD (single-attack runs, tool outcomes)
  alpha(mtd)  P(step fails | MTD mode) - P(step fails | no MTD) on MAVLink steps of real campaigns
  h, gamma    attacker re-acquisition time after an endpoint rotation (MTD event -> next step that really
              reaches the router); gamma_decay = 2^(-1/h) per 1 s step, W = 95th percentile of h
  c_i         C2 outage per action (max FC-heartbeat gap at the GCS) / FS_GCS_TIMEOUT (5 s, ArduPilot default)
  kappa       success by attacker profile (insider vs outsider, stealthy vs noisy) - reported, mapping to the
              manuscript's levels is a modelling choice stated in the paper
Every value is reported with n and a Wilson / bootstrap interval; small n is flagged instead of hidden.

usage: fit_calibration.py RAW_SINGLES CAMPAIGNS INTERNAL_MTD_COSTS.json OUT.json
"""
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

FS_GCS_TIMEOUT = 5.0   # ArduPilot Copter default, https://ardupilot.org/copter/docs/gcs-failsafe.html


def wilson(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return {"p": round(p, 4), "lo": round(c - h, 4), "hi": round(c + h, 4), "n": n, "k": k}


def step_success(tech, out, context="ground"):
    """success of one attack step judged from the attacker tool output (what was really returned)."""
    if out.get("connect_failed") or out.get("error"):
        return False
    if tech == "recon_scan":
        return bool(out.get("open_ports", {}).get("10.13.0.3"))
    if tech == "cc_bruteforce":
        return bool(out.get("success"))
    if tech == "mavlink_fingerprint":
        return bool(out.get("ok", True))
    if tech == "param_extract":
        return out.get("params", 0) > 0
    if tech == "mission_extract":
        return out.get("items", 0) > 0 if context == "flight" else None    # no mission on the pad: n/a
    if tech == "waypoint_inject":
        return out.get("ack") == 0
    if tech == "flight_termination":
        return out.get("ack_term") == 0 or out.get("ack_disarm") == 0
    if tech in ("mode_inject", "link_flood", "battery_spoof"):
        return (out.get("injections", 0) or out.get("msgs", 0)) > 0
    return None


def parse_end(lines):
    out = {}
    for l in lines:
        if not l.startswith("{"):
            continue
        e = json.loads(l)
        if e["event"] == "end":
            out.update({k: v for k, v in e.items() if k not in ("t", "attack", "event")})
        elif e["event"] == "error":
            out["error"] = e.get("error")
        elif e["event"] == "connected" and not e.get("ok"):
            out["connect_failed"] = True
    return out


def main():
    raw, camp, costs, dst = (Path(x) for x in sys.argv[1:5])
    res = {}
    # ---- p_base from undefended single-attack runs
    per_t = defaultdict(lambda: [0, 0])
    for m in raw.glob("*/meta.json"):
        meta = json.loads(m.read_text())
        if meta["attack"] == "benign" or not (m.parent / "attack.jsonl").exists():
            continue
        ok = step_success(meta["attack"], parse_end((m.parent / "attack.jsonl").read_text().splitlines()),
                          meta["context"])
        if ok is None:
            continue
        per_t[meta["attack"]][0] += int(ok)
        per_t[meta["attack"]][1] += 1
    k = sum(v[0] for v in per_t.values()); n = sum(v[1] for v in per_t.values())
    s = wilson(k, n)
    res["p_base"] = {"value": round(1 - s["p"], 4) if s else None, "attack_success_undefended": s,
                     "per_technique": {t: wilson(*v) for t, v in per_t.items()}}
    # ---- campaigns: alpha by MTD mode, re-acquisition time, profile effects
    fail = defaultdict(lambda: [0, 0])
    reacq, prof = [], defaultdict(lambda: [0, 0])
    for m in camp.glob("*/meta.json"):
        meta = json.loads(m.read_text())
        mode = meta["mtd_mode"]
        mtd_t = meta["mtd_events"][0]["t"] if meta.get("mtd_events") else None
        for st in meta["steps"]:
            reach = st["omniscient"]["packets_reach"]
            if reach == "n/a":
                continue
            after = mtd_t is not None and st["t_start"] > mtd_t
            key = mode if after else "none"
            really_ok = reach == "real_router" and bool(step_success(st["technique"], st["attacker"]["tool_output"],
                                                                     meta["context"]))
            fail[key][0] += int(not really_ok)
            fail[key][1] += 1
        if mode == "rotate" and mtd_t is not None:
            nxt = [st for st in meta["steps"] if st["t_start"] > mtd_t and st["omniscient"]["packets_reach"] == "real_router"]
            reacq.append(nxt[0]["t_start"] - mtd_t if nxt else float("nan"))
        p = meta["truth_profile"]
        reached = (meta.get("end_reason") or {}).get("why") == "goal reached"
        real = all(st["omniscient"].get("real_effect") is not False for st in meta["steps"]
                   if st["stage"] in ("MANIP", "IMPACT"))
        for key in (f"insider={p['insider']}", f"stealthy={p['stealthy']}", f"wordlist={p['wordlist']}"):
            prof[key][0] += int(reached and real and mode == "none")
            prof[key][1] += int(mode == "none")
    base_fail = wilson(*fail["none"]) if fail["none"][1] else None
    res["alpha_by_mtd_mode"] = {}
    for mode in ("rotate", "rotate_decoy"):
        w = wilson(*fail[mode]) if fail[mode][1] else None
        res["alpha_by_mtd_mode"][mode] = {"fail_rate": w, "fail_rate_no_mtd": base_fail,
                                         "alpha": round(w["p"] - base_fail["p"], 4) if (w and base_fail) else None}
    h = np.array([x for x in reacq if not math.isnan(x)])
    res["reacquisition"] = {"n_rotate_campaigns": len(reacq), "never_reacquired": int(sum(math.isnan(x) for x in reacq)),
                            "h_median_s": float(np.median(h)) if len(h) else None,
                            "h_p95_s": float(np.percentile(h, 95)) if len(h) else None}
    if len(h):
        res["gamma_decay"] = round(2 ** (-1 / max(1.0, float(np.median(h)))), 4)
        res["W_steps"] = int(math.ceil(np.percentile(h, 95)))
    res["profile_success_no_mtd"] = {k: wilson(*v) for k, v in prof.items() if v[1]}
    # ---- c_i from the internal MTD measurement
    if costs.exists():
        c = json.loads(costs.read_text())["summary"]
        res["c_i"] = {a: {"c2_max_gap_s": v.get("c2_max_gap_s_median"),
                          "c_norm": round(v["c2_max_gap_s_median"] / FS_GCS_TIMEOUT, 4)
                          if v.get("c2_max_gap_s_median") is not None else None,
                          "rediscovery_scan_s": v.get("rediscovery_scan_s")} for a, v in c.items()}
    res["notes"] = {"FS_GCS_TIMEOUT_s": FS_GCS_TIMEOUT,
                    "small_n": "values with n < 10 are indicative only"}
    dst.write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
