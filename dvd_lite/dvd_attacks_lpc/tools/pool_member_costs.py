#!/usr/bin/env python3
"""
Pool repeated member-synchronised port-hop cost measurements (EVAL_CRITERIA §11.9, 2026-12-18).

Each MEMBER file is merged on its own with merge_member_costs.py's rule (legit_unavail = legit_unavail_member),
then the legitimate-user fields of the port-hop rows are averaged per (mechanism, level, context) over the files;
the other fields come from the first MEMBER file.  Every other row of BASE is unchanged.
The output keeps n, the per-rep values and a 95% normal CI of legit_unavail for every pooled cell.

usage: pool_member_costs.py BASE.json OUT.json MEMBER1.json [MEMBER2.json ...]
"""
import json
import statistics as st
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

base, out, members = Path(sys.argv[1]), Path(sys.argv[2]), [Path(p) for p in sys.argv[3:]]
merge = Path(__file__).with_name("merge_member_costs.py")
B = json.loads(base.read_text())
hop = {"mav_port_hop", "web_port_hop"}
cells = defaultdict(list)
with tempfile.TemporaryDirectory() as td:
    for i, m in enumerate(members):
        o = Path(td) / f"m{i}.json"
        subprocess.run([sys.executable, str(merge), str(base), str(m), str(o)], check=True, stdout=subprocess.DEVNULL)
        for r in json.loads(o.read_text())["rows"]:
            if r["mech"] in hop and "legit_unavail_member" in r:
                cells[(r["mech"], float(r["level"]), r.get("context"))].append(dict(r, source=str(m)))
# only the legitimate-user fields are pooled; CPU, bytes, gaps and writes stay those of the first MEMBER file
# (the unloaded measurement: the repeats ran beside the PPO grid, which loads the host CPU)
NUM = ("legit_unavail", "legit_unavail_member", "legit_unavail_uninformed")
pooled = []
for k, rs in sorted(cells.items()):
    q = dict(rs[0])
    for f in NUM:
        v = [r[f] for r in rs if r.get(f) is not None]
        if v:
            q[f] = sum(v) / len(v)
    lu = [r["legit_unavail"] for r in rs]
    ci = 1.96 * st.stdev(lu) / len(lu) ** .5 if len(lu) > 1 else None
    q.update(n=len(rs), legit_unavail_reps=lu, legit_unavail_ci95=ci, source=[r["source"] for r in rs])
    q.pop("member_failures", None)
    pooled.append(q)
replaced = {(r["mech"], float(r["level"]), r.get("context")) for r in pooled}
rows = [r for r in B["rows"] if (r["mech"], float(r["level"]), r.get("context")) not in replaced] + pooled
out.write_text(json.dumps(dict(B, rows=rows, member_sync={
    "sources": [str(m) for m in members], "replaced": sorted(map(list, replaced)),
    "note": "port-hop rows: mean over member-synchronised re-measurements (n per row); legit_unavail = share of "
            "probes a schedule-following member failed"}), indent=1, default=str))
for r in pooled:
    print(r["mech"], r["level"], r.get("context"), "n", r["n"], "legit", round(r["legit_unavail"], 4),
          "+-", round(r["legit_unavail_ci95"] or 0, 4), r["legit_unavail_reps"], "cpu", round(r["cc_cpu_s"], 4))
