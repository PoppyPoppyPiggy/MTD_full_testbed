#!/usr/bin/env python3
"""
EVAL_CRITERIA §39d: decoy x MAVLink hop for the Wi-Fi member.  Per move period (results/s39d, plan s39d):
  P_dec  = P(the endpoint the member took after its first recon is the decoy, port 5770 | decoy 0.5, hop on)
  reach_contact = P(cell achieved | the member's attempts went to the decoy)
  reach_nocontact = P(cell achieved) of the §39 mav_port_hop cells (same techniques and periods, no decoy)
Wilson 95 % CIs; pooled over the periods when their CIs overlap (§39 rule), else per period (the sim then takes the
period-weighted mean, reported).  s_dec = 1 - reach_contact / reach_nocontact.
Adds patch["decoy_hop"] = {types [member_active], p_dec, s_dec, source} to the §39 patch -> OUT_PATCH.
usage: s39d_fit.py S39D_DIR S39_DIR PATCH_IN OUT_DIR
"""
import json
import math
import sys
from pathlib import Path


def wilson(k, n, z=1.96):
    if n == 0:
        return [0.0, 1.0]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [max(0.0, c - h), min(1.0, c + h)]


def rows(d):
    out = {}
    for f in Path(d).glob("rows_stack*.jsonl"):
        for line in f.read_text().splitlines():
            if line.strip():
                r = json.loads(line)
                out[r["cell_id"]] = r                   # the last row of a cell (a retried cell keeps its last try)
    return list(out.values())


def period(cid):
    return cid.split("_rate_")[1].split("__")[0]


def main():
    d39d, d39, pin, out = map(Path, sys.argv[1:5])
    R = [r for r in rows(d39d) if r.get("status") not in ("env_error", "tool_error")]
    per = {}
    for r in R:
        p = period(r["cell_id"])
        a0 = (r.get("attempts") or [{}])[0]
        ep = (a0.get("known") or {}).get("ATT_ROUTER", "")
        dec = ep.endswith(":5770")
        x = per.setdefault(p, {"n": 0, "dec": 0, "dec_reach": 0, "nodec": 0, "nodec_reach": 0, "deceived_any": 0})
        x["n"] += 1
        x["dec"] += dec
        x["deceived_any"] += any((a.get("attacker_log") or {}).get("deceived") in (True, "True") for a in r["attempts"])
        if dec:
            x["dec_reach"] += bool(r["achieved"])
        else:
            x["nodec"] += 1
            x["nodec_reach"] += bool(r["achieved"])
    R39 = [r for r in rows(d39) if r["cell_id"].startswith("mb_mav_port_hop_rate_")
           and r.get("status") not in ("env_error", "tool_error")]
    base = {}
    for r in R39:
        b = base.setdefault(period(r["cell_id"]), [0, 0])
        b[0] += bool(r["achieved"]); b[1] += 1
    for p, x in per.items():
        x["P_dec"], x["P_dec_ci"] = x["dec"] / x["n"], wilson(x["dec"], x["n"])
        x["reach_contact"] = x["dec_reach"] / x["dec"] if x["dec"] else None
        x["reach_contact_ci"] = wilson(x["dec_reach"], x["dec"])
        k, n = base.get(p, [0, 0])
        x["reach_nocontact_s39"], x["reach_nocontact_s39_ci"], x["n_s39"] = (k / n if n else None), wilson(k, n), n

    def overlap(key_k, key_n):
        cis = [wilson(x[key_k], x[key_n]) for x in per.values() if x[key_n]]
        return max(c[0] for c in cis) <= min(c[1] for c in cis)

    tot = {k: sum(x[k] for x in per.values()) for k in ("n", "dec", "dec_reach")}
    k39, n39 = sum(b[0] for b in base.values()), sum(b[1] for b in base.values())
    pooled = overlap("dec", "n") and overlap("dec_reach", "dec")
    if pooled:
        p_dec, r_c = tot["dec"] / tot["n"], (tot["dec_reach"] / tot["dec"] if tot["dec"] else 0.0)
    else:                                               # period-weighted mean (reported as not pooled)
        p_dec = sum(x["P_dec"] * x["n"] for x in per.values()) / tot["n"]
        r_c = sum(x["dec_reach"] for x in per.values()) / max(1, tot["dec"])
    r_n = k39 / n39
    s_dec = max(0.0, 1.0 - r_c / r_n) if r_n > 0 else 0.0
    res = {"per_period": per, "pooled": pooled, "p_dec": p_dec, "p_dec_ci": wilson(tot["dec"], tot["n"]),
           "reach_contact": r_c, "reach_contact_ci": wilson(tot["dec_reach"], tot["dec"]),
           "reach_nocontact_s39": r_n, "reach_nocontact_s39_ci": wilson(k39, n39), "n_s39": n39, "s_dec": s_dec,
           "n_cells": tot["n"]}
    out.mkdir(parents=True, exist_ok=True)
    (out / "s39d_fit.json").write_text(json.dumps(res, indent=1))
    patch = json.loads(pin.read_text())
    patch["decoy_hop"] = {"types": ["member_active"], "p_dec": p_dec, "s_dec": s_dec,
                          "source": "EVAL_CRITERIA §39d, results/s39d (decoy 0.5 + mav_port_hop, member)"}
    (out / "plearn_patch_s39d.json").write_text(json.dumps(patch, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "per_period"}, indent=1))
    for p, x in sorted(per.items()):
        print(p, {k: x[k] for k in ("n", "dec", "dec_reach", "nodec", "nodec_reach", "deceived_any", "n_s39")},
              "reach_s39", x["reach_nocontact_s39"])


if __name__ == "__main__":
    main()
