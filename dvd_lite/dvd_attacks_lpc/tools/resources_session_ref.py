#!/usr/bin/env python3
"""
Session-matched no-MTD reference for the resource table (EVAL_CRITERIA §38a).

multi_mtd_ppo.load_resources charges a mechanism its median use minus the median of ALL no-MTD rows of the context.
resources_e.json pools two measurement sessions whose no-MTD C2 traffic differs by a factor of two (flight:
s26_ec none median 14.3 kB/s, 5 rows; s23_m1 none median 27.9 kB/s, 2 rows).  ip_shuffle_move was measured only in
s23_m1, so its "extra" C2 use was taken against the other session's reference: 10.4-15.7 kB/s instead of the
0-2.4 kB/s it adds over its own session's reference.  The closed loop (tools/realised_use.py on runs/s33/main)
measured ~0.1 kB/s extra C2 on the CC wlan1 for the constant arm, which moved ip_shuffle about once per run.

This writes a copy of the table in which every row of a session is shifted by (pooled reference - that session's
reference), per context and resource, so that load_resources (unchanged) charges each mechanism its use over the
reference of its own session.  Sessions are the rows' `source` field; a session without no-MTD rows in a context
is left as it is (and listed).  Shifts are recorded in the output under "session_ref".
usage: resources_session_ref.py IN_JSON OUT_JSON
"""
import json
import statistics as st
import sys
from pathlib import Path

RES = ["cc_cpu_s", "fc_cpu_s", "c2_bytes_s", "legit_unavail", "fc_param_writes_per_min"]
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
d = json.loads(src.read_text())
rows = d["rows"]


def med(rs, k):
    v = [float(r[k]) for r in rs if r.get(k) is not None]
    return st.median(v) if v else None


info, unmatched = {}, []
for ctx in sorted({r["context"] for r in rows}):
    none = [r for r in rows if r["context"] == ctx and r["mech"] == "none"]
    pooled = {k: med(none, k) for k in RES}
    for s in sorted({str(r.get("source")) for r in rows if r["context"] == ctx}):
        own = [r for r in none if str(r.get("source")) == s]
        if not own:
            unmatched.append([ctx, s])
            continue
        shift = {k: (pooled[k] - med(own, k)) if pooled[k] is not None and med(own, k) is not None else 0.0 for k in RES}
        info[f"{ctx}|{s}"] = {"n_ref": len(own), "own_ref": {k: med(own, k) for k in RES}, "pooled_ref": pooled,
                              "shift": shift}
        for r in rows:
            if r["context"] == ctx and str(r.get("source")) == s and r["mech"] != "none":
                for k in RES:
                    if r.get(k) is not None:
                        r[k] = float(r[k]) + shift[k]
d["session_ref"] = {"rule": "row + (pooled no-MTD median - own-session no-MTD median), per context and resource",
                    "from": str(src), "sessions": info, "unmatched": unmatched}
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(json.dumps(d, indent=1))
print(json.dumps({k: {"n_ref": v["n_ref"], "shift_c2": round(v["shift"]["c2_bytes_s"]), "shift_cc": round(v["shift"]["cc_cpu_s"], 4)}
                  for k, v in info.items()}, indent=1), "unmatched", unmatched)
