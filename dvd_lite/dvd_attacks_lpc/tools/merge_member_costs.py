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
new = [dict(r, legit_unavail=r["legit_unavail_member"]) for r in N["rows"] if r["mech"] in hop and "legit_unavail_member" in r]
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
