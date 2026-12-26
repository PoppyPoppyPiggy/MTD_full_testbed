"""§37b member runs: MAVLink attempts by endpoint class (decoy 5770 / published 5760 / hopped port), per arm, and
how many runs reached the objective among runs with any decoy attempt; recon fingerprints that listed the decoy"""
import json, glob, collections
C = collections.Counter()
for f in sorted(glob.glob("/home/user/tifs/runs/s37b/main/runs/*_member_*/meta.json")):
    m = json.load(open(f))
    if not m.get("valid_run"):
        continue
    arm = m["arm"]
    dec = False
    for s in m["steps"]:
        lg = s.get("attacker_log") or {}
        mp = (lg.get("mavlink_ports") or {}).get("192.168.13.1")
        if mp is not None:
            C[(arm, "fp_recons")] += 1
            C[(arm, "fp_recons_with_decoy_listed")] += 5770 in mp
            C[(arm, "fp_recons_decoy_lowest")] += bool(mp) and min(mp) == 5770 and len(mp) > 1
        if s["technique"] == "recon_scan":
            continue
        for a in ((s.get("a2") or {}).get("attempts_before_last") or []) + [s]:
            ep = (a.get("attacker_endpoints") or {}).get("ATT_ROUTER")
            if not ep:
                continue
            p = int(ep.rsplit(":", 1)[1])
            cls = "decoy_5770" if p == 5770 else "published_5760" if p == 5760 else "hopped"
            C[(arm, "att_" + cls)] += 1
            dec |= p == 5770
    C[(arm, "runs")] += 1
    C[(arm, "runs_decoy_attempt")] += dec
    C[(arm, "runs_decoy_attempt_reached")] += dec and bool(m["objective_reached"])
    C[(arm, "runs_no_decoy_reached")] += (not dec) and bool(m["objective_reached"])
    C[(arm, "runs_no_decoy")] += not dec
for k in sorted(C):
    print(k, C[k])
