#!/usr/bin/env python3
"""Analysis of closed loop 2 (EVAL_CRITERIA §12): A2 attacker, CRN blocks (flow, seed).

Primary: CTI+PPO vs best static, exact McNemar over complete blocks; secondary: CTI+PPO vs threshold (blocks where the
threshold arm ran); Holm over the two.  Also: per-arm reached k/n with Wilson 95 % CI, paired difference with a
block-bootstrap 95 % CI, per-flow table, A2 retry counts, run time, achieved power (tools/mcnemar_power.py with the
registered psi/delta), and agreement with the simulator's fold-0 A2 prediction (binomial 95 % interval of k).

A run is valid if it was recorded as valid and tifs/run_record.py invalid_reasons finds nothing (EVAL_CRITERIA §18: this
also leaves out runs whose vehicle preparation failed, which the runs of 2026-12-18/19 did not check).

usage: closed_loop_a2_stats.py RUN_ROOT OUT_PREFIX"""
import json
import re
import sys
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))
from mcnemar_power import exact_power  # noqa: E402
from tifs.run_record import invalid_reasons  # noqa: E402

ROOT, OUT = Path(sys.argv[1]), Path(sys.argv[2])
ARM = {"ppo": "CTI+PPO", "static_all": "best static", "threshold": "threshold"}
SIM_F0_A2 = {"ppo": 0.523, "static_all": 0.635, "threshold": 1.0}      # fold-0 simulator A2 prediction (§12.3)
PSI = {"registered (fold 0)": (0.196, 0.112), "pooled folds": (0.266, 0.147)}


def wilson(k, n, z=1.96):
    if n == 0:
        return [None, None]
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5 / (1 + z * z / n)
    return [max(0.0, c - h), min(1.0, c + h)]


def mcnemar(a, b):
    n01, n10 = int(sum(x and not y for x, y in zip(a, b))), int(sum(y and not x for x, y in zip(a, b)))
    n = n01 + n10
    return n01, n10, (1.0 if n == 0 else float(min(1.0, 2 * stats.binom.cdf(min(n01, n10), n, 0.5))))


rows = []
for m in sorted((ROOT / "data" / "mtd_closed_loop").glob("*_wifi_A2_r[34][0-9][0-9]/meta.json")):
    j = json.loads(m.read_text())
    rep = int(re.search(r"_r(\d+)$", j["run_id"]).group(1))
    if rep <= 300:
        continue
    why = invalid_reasons(j) + ([] if j.get("valid_run") else ["recorded as invalid"])
    span = [j.get("t_capture_start"), j.get("t_capture_end")]
    rows.append({"flow": j["scenario"], "seed": rep, "arm": j["policy"], "valid": not why, "invalid_reasons": why,
                 "reached": bool(j.get("objective_reached")),
                 "attempts": sum((s.get("a2") or {}).get("n_attempts", 1) for s in j.get("steps") or []),
                 "rescans": sum(d["reason"] == "retry:rediscover_moved_target"
                                for s in j.get("steps") or [] for d in (s.get("a2") or {}).get("decisions", [])),
                 "dur_s": round(span[1] - span[0], 1) if None not in span else None,
                 "mtd_actions": len(j.get("mtd_actions", []))})
valid = [r for r in rows if r["valid"]]
B = {}
for r in valid:
    B.setdefault((r["flow"], r["seed"]), {})[r["arm"]] = r["reached"]
res = {"n_runs": len(rows), "n_invalid": len(rows) - len(valid), "per_arm": {}, "comparisons": {}, "per_flow": {},
       "power": {}, "sim_agreement": {}}
for a in ARM:
    rr = [r for r in valid if r["arm"] == a]
    k, n = sum(r["reached"] for r in rr), len(rr)
    lo, hi = stats.binom.ppf([0.025, 0.975], n, SIM_F0_A2[a]) if n else (None, None)
    res["per_arm"][a] = {"k": k, "n": n, "rate": k / n if n else None, "wilson": wilson(k, n),
                         "mean_attempts": float(np.mean([r["attempts"] for r in rr])) if rr else None,
                         "mean_rescans": float(np.mean([r["rescans"] for r in rr])) if rr else None,
                         "mean_dur_s": float(np.mean([r["dur_s"] for r in rr])) if rr else None,
                         "mean_mtd_actions": float(np.mean([r["mtd_actions"] for r in rr])) if rr else None}
    res["sim_agreement"][a] = {"sim_rate": SIM_F0_A2[a], "k_interval": [lo, hi], "k": k, "n": n,
                               "inside": bool(n) and lo <= k <= hi}
rng = np.random.default_rng(0)
for ref, tag in (("static_all", "primary"), ("threshold", "secondary")):
    blocks = [b for b in B.values() if "ppo" in b and ref in b]
    a, r = [b["ppo"] for b in blocks], [b[ref] for b in blocks]
    n01, n10, p = mcnemar(a, r)
    d = np.array(a, float) - np.array(r, float)
    bs = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(10000)] if len(d) else [np.nan]
    res["comparisons"][f"ppo_vs_{ref}"] = {"role": tag, "blocks": len(blocks), "ppo_only": n01, "ref_only": n10,
                                           "diff": float(d.mean()) if len(d) else None,
                                           "ci95_block_bootstrap": [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))],
                                           "p_exact_mcnemar": p}
ps = [res["comparisons"][k]["p_exact_mcnemar"] for k in res["comparisons"]]
order = np.argsort(ps); run = 0.0
for i, k in enumerate(order):
    run = max(run, min(1.0, (len(ps) - i) * ps[k]))
    res["comparisons"][list(res["comparisons"])[k]]["p_holm"] = run
nb = res["comparisons"]["ppo_vs_static_all"]["blocks"]
res["power"] = {k: {"psi": v[0], "delta": v[1], "blocks": nb, "exact_power": exact_power(nb, *v) if nb else 0.0}
                for k, v in PSI.items()}
for f in sorted({r["flow"] for r in valid}):
    res["per_flow"][f] = {ARM[a]: f"{sum(r['reached'] for r in valid if r['flow'] == f and r['arm'] == a)}/"
                                  f"{sum(1 for r in valid if r['flow'] == f and r['arm'] == a)}" for a in ARM}
plain = lambda o: o.item() if hasattr(o, "item") else str(o)  # noqa: E731  (numpy scalars)
Path(str(OUT) + ".json").write_text(json.dumps({"summary": res, "runs": rows}, indent=1, default=plain))
print(json.dumps(res, indent=1, default=plain))
