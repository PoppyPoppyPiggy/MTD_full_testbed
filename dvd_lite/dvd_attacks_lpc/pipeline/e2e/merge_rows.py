#!/usr/bin/env python3
"""Merge the `rows` of several measurement files (repeated Wi-Fi effect passes) into one file; each row gets the
pass number as `rep`.  usage: merge_rows.py OUT IN1 IN2 ..."""
import json
import sys
from pathlib import Path

out, ins = Path(sys.argv[1]), sys.argv[2:]
res = {"merged_from": ins, "rows": [], "provenance": []}
for k, f in enumerate(ins):
    d = json.loads(Path(f).read_text())
    res["harness_version"] = d.get("harness_version")
    res["provenance"] += d.get("provenance", [])
    for r in d["rows"]:
        r["rep"] = k
        res["rows"].append(r)
out.write_text(json.dumps(res, indent=1, default=str))
print(f"{len(res['rows'])} rows from {len(ins)} passes -> {out}")
