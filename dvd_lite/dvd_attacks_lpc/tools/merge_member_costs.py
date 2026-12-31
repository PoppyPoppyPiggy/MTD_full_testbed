#!/usr/bin/env python3
"""
Resource-cost file with member-synchronised port hopping (2026-12-17).

Takes the measured cost file and the port-hop rows re-measured with the hop schedule (measure_mtd_resources.py
--member, TIFS_HOP_SCHEDULE=1), and writes a cost file in which the port-hop rows are the new ones with
legit_unavail = legit_unavail_member (the legitimate members follow the schedule); every other row is unchanged.
The uninformed-client value is kept as legit_unavail_uninformed.

usage: merge_member_costs.py BASE.json MEMBER.json OUT.json
"""
import json
import sys
from pathlib import Path

base, member, out = (Path(p) for p in sys.argv[1:4])
B = json.loads(base.read_text())
N = json.loads(member.read_text())
hop = {"mav_port_hop", "web_port_hop"}
# CPU is re-based: the re-measurement ran while the host was loaded (its own no-MTD reference was ~2x the base
# file's), so each new row keeps its difference to its own reference, added to the base file's reference
def ref(rows, ctx, k):
    v = [r[k] for r in rows if r["mech"] == "none" and r.get("context") == ctx and r.get(k) is not None]
    return sum(v) / len(v) if v else None


new = []
for r in N["rows"]:
    if r["mech"] not in hop or "legit_unavail_member" not in r:
        continue
    q = dict(r, legit_unavail=r["legit_unavail_member"])
    for k in ("cc_cpu_s", "fc_cpu_s"):
        rn, rb = ref(N["rows"], r.get("context"), k), ref(B["rows"], r.get("context"), k)
        if r.get(k) is not None and rn is not None and rb is not None:
            q[k + "_raw"] = r[k]
            q[k] = rb + (r[k] - rn)
    new.append(q)
replaced = {(r["mech"], float(r["level"]), r.get("context")) for r in new}
rows = [r for r in B["rows"] if (r["mech"], float(r["level"]), r.get("context")) not in replaced] + new
res = dict(B, rows=rows, member_sync={"source": str(member), "replaced": sorted(map(list, replaced)),
                                     "note": "port-hop rows re-measured with member-synchronised hopping; "
                                             "legit_unavail = share of probes a schedule-following member failed"})
out.write_text(json.dumps(res, indent=1, default=str))
for r in new:
    print(r["mech"], r["level"], r.get("context"), "member", round(r["legit_unavail_member"], 3),
          "uninformed", round(r["legit_unavail_uninformed"], 3), "probes", r.get("probes"),
          "cpu", round(r["cc_cpu_s"] or 0, 4), "gap", r["c2_gap_s"])
