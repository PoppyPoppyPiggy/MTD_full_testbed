#!/usr/bin/env python3
"""
EVAL_CRITERIA §37b audit: in every run meta.json under the given roots, count the MAVLink attempts whose endpoint
differs from the port(s) the same attacker's latest recon fingerprinted as MAVLink (attacker_log.mavlink_ports):
"fingerprint-correct but wrong-port" attempts, the §37 harness error of tifs/scenario_runner.learned_wifi_endpoints.
Per group (directory two levels above meta.json, or the group regex): runs, Wi-Fi runs, runs whose recon logs carry
fingerprints at all (the branch exists since c83f25f, 2026-12-25), runs with a MAVLink port move, wrong-port
attempts / MAVLink attempts after a fingerprinted recon, runs with any, and of those runs not reaching the objective.
usage: audit_endpoint_rule.py OUT_JSON ROOT [ROOT ...]
"""
import collections
import json
import os
import sys
from pathlib import Path

MAV_STEPS = {"mavlink_fingerprint", "param_extract", "mission_extract", "mode_inject", "battery_spoof",
             "waypoint_inject", "flight_termination", "link_flood"}


def port_of(ep):
    try:
        return int(str(ep).rsplit(":", 1)[1].split("/")[0])
    except Exception:
        return None


def audit(meta):
    st = meta.get("steps") or []
    out = {"fp_logs": False, "mav_attempts_after_fp": 0, "wrong": 0}
    fp = None
    for s in st:
        lg = s.get("attacker_log") or {}
        if s.get("technique") == "recon_scan" or "mavlink_ports" in lg:
            if "mavlink_ports" in lg:
                out["fp_logs"] = True
                ps = {p for v in (lg.get("mavlink_ports") or {}).values() for p in (v or [])}
                fp = ps or None
            if s.get("technique") == "recon_scan":
                continue
        if s.get("technique") not in MAV_STEPS:
            continue
        for a in ((s.get("a2") or {}).get("attempts_before_last") or []) + [s]:
            p = port_of((a.get("attacker_endpoints") or {}).get("ATT_ROUTER"))
            if p is None or fp is None:
                continue
            out["mav_attempts_after_fp"] += 1
            out["wrong"] += p not in fp
    return out


def main():
    outp, roots = sys.argv[1], sys.argv[2:]
    G = collections.defaultdict(collections.Counter)
    for root in roots:
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if not d.startswith("_superseded")] + [d for d in dn if d.startswith("_superseded")]
            if "meta.json" not in fn:
                continue
            try:
                m = json.loads((Path(dp) / "meta.json").read_text())
            except Exception:
                continue
            if not isinstance(m, dict) or "steps" not in m:
                continue
            g = str(Path(dp).parent.parent) if Path(dp).parent.name == "runs" else str(Path(dp).parent)
            c = G[g]
            a = audit(m)
            wifi = bool(m.get("wifi_attacker")) or m.get("attacker_type") == "member"
            mav_move = any(e.get("mech") == "mav_port_hop" for e in (m.get("moves") or []) if isinstance(e, dict)) \
                or "mav_port_hop" in json.dumps(m.get("mtd_actions") or m.get("policy") or "")[:20000]
            reached = bool(m.get("objective_reached"))
            c["runs"] += 1
            c["wifi_runs"] += wifi
            c["runs_with_fp_logs"] += a["fp_logs"]
            c["runs_with_mav_move"] += mav_move
            c["mav_attempts_after_fp"] += a["mav_attempts_after_fp"]
            c["wrong_port_attempts"] += a["wrong"]
            c["runs_with_wrong"] += a["wrong"] > 0
            c["runs_with_wrong_not_reached"] += a["wrong"] > 0 and not reached
            if a["wrong"]:
                c[f"wrong_by_arm:{m.get('arm') or m.get('policy')}"] += a["wrong"]
                c[f"runs_wrong_by_arm:{m.get('arm') or m.get('policy')}"] += 1
    res = {g: dict(c) for g, c in sorted(G.items())}
    Path(outp).write_text(json.dumps(res, indent=1))
    for g, c in res.items():
        if c.get("wifi_runs") or c.get("runs_with_fp_logs") or c.get("wrong_port_attempts"):
            print(g, json.dumps(c))
    print(len(res), "groups;", sum(c["runs"] for c in res.values()), "runs")


if __name__ == "__main__":
    main()
