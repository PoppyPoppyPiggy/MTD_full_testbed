"""§22 hypothetical cost conditions: ip_shuffle's measured extra cc_cpu_s (over the no-MTD reference of its context,
the same median reference as multi_mtd_ppo.load_resources) multiplied by k.  Not a measurement: a sensitivity input."""
import json, statistics, sys
from pathlib import Path
src = "/home/user/tifs/e2e/e2e_20261217/results/mtd_resource_costs_hop_member.json"
out = Path("/home/user/tifs/runs/rate/s22_inputs"); out.mkdir(parents=True, exist_ok=True)
d = json.loads(Path(src).read_text())
for k in (2.6, 30.0):
    e = json.loads(json.dumps(d))
    r0 = {c: statistics.median([r["cc_cpu_s"] for r in d["rows"] if r["mech"] == "none" and r["context"] == c])
          for c in {r["context"] for r in d["rows"]}}
    n = 0
    for r in e["rows"]:
        if r["mech"] == "ip_shuffle":
            r["cc_cpu_s"] = r0[r["context"]] + k * max(0.0, r["cc_cpu_s"] - r0[r["context"]])
            n += 1
    e["s22_sensitivity"] = {"source": src, "mech": "ip_shuffle", "resource": "cc_cpu_s", "k": k, "rows_scaled": n,
                            "rule": "r0 + k * max(0, measured - r0), r0 = median no-MTD cc_cpu_s of the same context",
                            "note": "hypothetical sensitivity (EVAL_CRITERIA 22), not a measurement"}
    p = out / f"resources_ipshuffle_cpu_x{k:g}.json"
    p.write_text(json.dumps(e, indent=1))
    print(p, n, r0)
