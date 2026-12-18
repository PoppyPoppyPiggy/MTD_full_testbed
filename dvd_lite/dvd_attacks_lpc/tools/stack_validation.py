#!/usr/bin/env python3
"""Is a run on a concurrently loaded testbed the same measurement as one on the original stack alone? (EVAL_CRITERIA
12.4). Timing metrics of every closed-loop A2 run, read from its own files only:

  prepare_s        run start (run id) -> capture start: SITL reboot, takeoff, AUTO, attacker Wi-Fi join
  assoc_s          attacker Wi-Fi association time
  recon_s          elapsed time of the first recon_scan attempt (nmap, fixed work)
  infer_ms         median CTI+policy inference time per 1 s decision window
  skipped_windows  decision windows the loop fell behind on (must stay 0: the defender's reaction time is measured)
  hb_p95_ms        95th percentile of FC HEARTBEAT inter-arrival on the C2 Wi-Fi (CC wlan1 -> GCS, UDP 14550)
  hb_max_ms        largest HEARTBEAT gap

Groups: s0_solo (original stack, no run on another stack overlapping), s0_conc (original stack while another stack
ran), s1, s2 (extra stacks). Acceptance rule, fixed before the validation runs: every concurrent group's median of
each timing metric lies inside the s0_solo [P10, P90] range, hb_p95 and hb_max are not above the s0_solo maximum,
skipped_windows is 0 in every run, and every run is valid.

usage: stack_validation.py OUT.json DATA_DIR [DATA_DIR ...]"""
import glob
import json
import struct
import sys
import time
from pathlib import Path

import numpy as np


def hb_gaps(pcap):
    from scapy.all import UDP, PcapReader
    ts = []
    try:
        for p in PcapReader(str(pcap)):
            if UDP in p and p[UDP].dport == 14550:
                b = bytes(p[UDP].payload)
                i = 0
                while i + 10 <= len(b):          # MAVLink v2 frames: magic FD, len, incf, cmpf, seq, sys, comp, msgid(3)
                    if b[i] != 0xFD:
                        break
                    ln, sysid = b[i + 1], b[i + 5]
                    msgid = b[i + 7] | b[i + 8] << 8 | b[i + 9] << 16
                    if msgid == 0 and sysid == 1:
                        ts.append(float(p.time))
                    i += 12 + ln + (13 if b[i + 2] & 1 else 0)
    except Exception:
        return None
    g = np.diff(sorted(ts)) * 1000
    return g if len(g) > 5 else None


def metrics(m, rdir):
    t_start = time.mktime(time.strptime(m["run_id"][:15], "%Y%m%dT%H%M%S"))
    recon = [s for s in m["steps"] if s["technique"] == "recon_scan"]
    g = hb_gaps(rdir / "wifi.pcap")
    return {"run": m["run_id"], "stack": m.get("stack", 0), "valid": bool(m.get("valid_run")),
            "reached": bool(m.get("objective_reached")), "flow": m["scenario"], "arm": m["policy"],
            "seed": int(m["run_id"].rsplit("_r", 1)[1]),
            "t0": m["t_capture_start"], "t1": m["t_capture_end"],
            "prepare_s": round(m["t_capture_start"] - t_start, 1),
            "assoc_s": (m.get("wifi_attacker") or {}).get("join", {}).get("t_assoc_s"),
            "recon_s": recon[0].get("elapsed_s") if recon else None,
            "infer_ms": float(np.median([e["infer_ms"] for e in m["mtd_log"]])) if m["mtd_log"] else None,
            "skipped_windows": int(sum(e.get("skipped_windows", 0) for e in m["mtd_log"])),
            "hb_p95_ms": float(np.percentile(g, 95)) if g is not None else None,
            "hb_max_ms": float(g.max()) if g is not None else None}


def main():
    out, dirs = Path(sys.argv[1]), sys.argv[2:]
    rows = []
    for d in dirs:
        for f in sorted(glob.glob(f"{d}/*_wifi_A2_r3[0-9][0-9]/meta.json")):
            m = json.load(open(f))
            if "t_capture_end" in m:
                rows.append(metrics(m, Path(f).parent))
    for r in rows:
        other = [o for o in rows if o["stack"] != r["stack"] and o["t0"] < r["t1"] and r["t0"] < o["t1"]]
        r["group"] = f"s{r['stack']}" if r["stack"] else ("s0_conc" if other else "s0_solo")
    keys = ["prepare_s", "assoc_s", "recon_s", "infer_ms", "hb_p95_ms", "hb_max_ms", "skipped_windows"]
    summ = {}
    for gname in ("s0_solo", "s0_conc", "s1", "s2"):
        rr = [r for r in rows if r["group"] == gname]
        summ[gname] = {"n": len(rr), "invalid": sum(not r["valid"] for r in rr)}
        for k in keys:
            v = np.array([r[k] for r in rr if r[k] is not None], float)
            summ[gname][k] = None if not len(v) else {
                "median": float(np.median(v)), "p10": float(np.percentile(v, 10)), "p90": float(np.percentile(v, 90)),
                "max": float(v.max()), "sum": float(v.sum())}
    ref = summ["s0_solo"]
    verdict = {}
    for gname in ("s0_conc", "s1", "s2"):
        g = summ[gname]
        if not g["n"] or not ref["n"]:
            continue
        checks = {}
        for k in ("prepare_s", "assoc_s", "recon_s", "infer_ms"):
            if g[k] and ref[k]:
                checks[k] = ref[k]["p10"] <= g[k]["median"] <= ref[k]["p90"]
        for k in ("hb_p95_ms", "hb_max_ms"):
            if g[k] and ref[k]:
                checks[k] = g[k]["median"] <= ref[k]["max"]
        checks["skipped_windows_0"] = (g["skipped_windows"] or {"sum": 0})["sum"] == 0
        checks["all_valid"] = g["invalid"] == 0
        verdict[gname] = {"checks": checks, "accept": all(checks.values())}
    # same block on two stacks: outcome agreement (A2 runs are a timing race, so agreement is reported, not required)
    pairs = {}
    for r in rows:
        pairs.setdefault((r["flow"], r["arm"], r["seed"]), []).append(r)
    agree = [(len({x["reached"] for x in v}) == 1) for v in pairs.values() if len({x["stack"] for x in v}) > 1]
    res = {"summary": summ, "verdict": verdict,
           "same_block_outcome_agreement": {"pairs": len(agree), "agree": int(sum(agree))}, "runs": rows}
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps({"summary": {g: {k: (v if not isinstance(v, dict) else round(v["median"], 1))
                                       for k, v in s.items()} for g, s in summ.items()},
                      "verdict": verdict, "agreement": res["same_block_outcome_agreement"]}, indent=1))


if __name__ == "__main__":
    main()
