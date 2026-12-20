#!/usr/bin/env python3
"""
Endpoint-ambiguity parameters for the simulator (mtd/multi_mtd_ppo.py --endpoint-ambiguity), from measured
closed-loop runs.

Input: the JSON of tools/sim_real_gap_a2.py (summary.real.<arm>.rescans.found and per_technique).  Output:

  q_misid         P(a scan with BOTH port hops on returns the web hop port as the MAVLink endpoint)
                  = rescans found "web_hop_port_taken_as_mav" / all rescans, pooled over the arms that kept both
                  hops on (CTI+PPO and best static: both at ~100 % of the attack time).  The threshold arm (MAVLink hop
                  only) is the control: the model predicts q = 0 there, and it is reported, not pooled.
  p_web_relearn   P(one scan lets the attacker use the moved web port), per SCAN, the granularity at which the
                  simulator draws it (once for the scan before the step in TraceEnv.reset, once per A2 re-scan in
                  _retry_ok) = cc_bruteforce steps achieved / scans that informed a cc_bruteforce attempt
                  (one scan before each step + its re-scans), pooled over the same arms (the web hop was on during
                  every cc_bruteforce step of those arms).  A step-level rate would be counted again per retry.

Each value comes with n and a Wilson 95 % interval, so a sensitivity sweep can use the interval ends.

Circularity: these runs are also the ones the corrected simulator would be compared with.  Report any agreement
check on them as in-sample; out-of-sample checks need new runs or leave-one-flow-out fitting (--leave-out FLOW,
which refits without one flow from the per-run file; docs/SIM_FIDELITY_FIXES.md §4).

usage: fit_endpoint_ambiguity.py GAP_JSON OUT_JSON [--leave-out FLOW]
"""
import argparse
import json
import math
from pathlib import Path

BOTH_HOPS_ARMS = ("ppo", "static_all")
CONTROL_ARM = "threshold"


def wilson(k, n, z=1.96):
    if n == 0:
        return [float("nan"), float("nan")]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def est(k, n):
    return {"p": round(k / n, 4) if n else float("nan"), "k": int(k), "n": int(n), "wilson95": wilson(k, n)}


def counts_from_runs(runs, arms, leave_out=None):
    """per-run recount (allows leave-one-flow-out)"""
    k_mis = n_scan = k_web = n_web = 0
    for r in runs:
        if r["arm"] not in arms or r["flow"] == leave_out:
            continue
        for x in r["rescans"]:
            n_scan += 1
            k_mis += x["found"] == "web_hop_port_taken_as_mav"
        for s in r["steps"]:
            if s["tech"] == "cc_bruteforce":
                n_web += 1 + sum(d == "retry:rediscover_moved_target" for d in s["decisions"])
                k_web += bool(s["achieved"])
    return k_mis, n_scan, k_web, n_web


def counts_from_summary(real, arms):
    k_mis = n_scan = k_web = n_web = 0
    for a in arms:
        f = real[a]["rescans"]["found"]
        n_scan += sum(f.values())
        k_mis += f.get("web_hop_port_taken_as_mav", 0)
        t = real[a]["per_technique"].get("cc_bruteforce", {})
        n_web += t.get("n", 0) + t.get("rescans", 0)
        k_web += t.get("final_ok", 0)
    return k_mis, n_scan, k_web, n_web


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("gap_json")
    ap.add_argument("out_json")
    ap.add_argument("--leave-out", default=None, help="flow to leave out of the fit (out-of-sample check)")
    x = ap.parse_args()
    d = json.loads(Path(x.gap_json).read_text())
    real = d["summary"]["real"]
    if x.leave_out:
        km, ns, kw, nw = counts_from_runs(d["runs"], BOTH_HOPS_ARMS, x.leave_out)
        ck = counts_from_runs(d["runs"], (CONTROL_ARM,), x.leave_out)
    else:
        km, ns, kw, nw = counts_from_summary(real, BOTH_HOPS_ARMS)
        ck = counts_from_summary(real, (CONTROL_ARM,))
    out = {
        "q_misid": est(km, ns),
        "p_web_relearn": est(kw, nw),
        "control_mav_hop_only": {"q_misid": est(ck[0], ck[1]), "note": "model predicts 0 (one unknown high port)"},
        "hop_on_fraction": {a: {"mav": real[a].get("mav_hop_on_frac"), "web": real[a].get("web_hop_on_frac")}
                            for a in BOTH_HOPS_ARMS + (CONTROL_ARM,) if a in real},
        "fitted_on": {"source": x.gap_json, "arms": list(BOTH_HOPS_ARMS), "leave_out_flow": x.leave_out},
        "rule": "tifs/testbed.py unknown_mav_port (lowest unknown high port) and learned_endpoints (web only on 3000)",
    }
    Path(x.out_json).write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
