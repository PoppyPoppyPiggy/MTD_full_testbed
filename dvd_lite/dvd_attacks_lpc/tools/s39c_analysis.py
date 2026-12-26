#!/usr/bin/env python3
"""
EVAL_CRITERIA §39c analysis: interleaved re-measure of the keyed ip_shuffle (move) resource rows.
Per stack: extra = level row - median of the stack's own no-MTD flight rows, for cc_cpu_s, c2_bytes_s, legit_unavail.
Per level: median over the stacks of the per-stack median extra; 95 % CI by a stack bootstrap (seed 2026, 10000).
Table: BASE (the §38a session-matched table) without the s23_m1 rows, plus one row per §39c level row with value =
pooled no-MTD flight median of BASE + that row's extra (source "s39c"); then tools/resources_monotone.py.
usage: s39c_analysis.py RESULTS_DIR BASE_TABLE OUT_DIR
"""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

RES = ("cc_cpu_s", "c2_bytes_s", "legit_unavail")
LEVELS = (0.5, 0.75, 1.0)


def main():
    rd, base_p, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    stacks = {}
    for f in sorted(rd.glob("stack*_r*/m1_rows.json")):
        k = f.parent.name.split("_")[0]
        stacks.setdefault(k, []).extend(json.loads(f.read_text())["rows"])
    per = {}
    for k, rows in stacks.items():
        ref = [r for r in rows if r["mech"] == "none" and r.get("context", "flight") == "flight"]
        if not ref:
            continue
        rm = {q: float(np.median([r[q] for r in ref if r.get(q) is not None])) for q in RES}
        per[k] = {"ref_n": len(ref), "ref": rm, "rows": []}
        for r in rows:
            if r["mech"] != "ip_shuffle_move":
                continue
            per[k]["rows"].append({"level": float(r["level"]), **{q: (None if r.get(q) is None else r[q] - rm[q])
                                                                   for q in RES}, "moves": r.get("moves")})
    summ = {}
    rng = np.random.default_rng(2026)
    ks = sorted(per)
    for lv in LEVELS:
        summ[str(lv)] = {}
        for q in RES:
            med = {k: np.median([x[q] for x in per[k]["rows"] if x["level"] == lv and x[q] is not None])
                   for k in ks if any(x["level"] == lv for x in per[k]["rows"])}
            v = np.array(list(med.values()), float)
            if not len(v):
                continue
            bs = [np.median(rng.choice(v, len(v))) for _ in range(10000)]
            summ[str(lv)][q] = {"median": float(np.median(v)), "ci95": [float(np.percentile(bs, 2.5)),
                                                                        float(np.percentile(bs, 97.5))],
                                "per_stack": {k: float(x) for k, x in med.items()},
                                "n_rows": int(sum(1 for k in ks for x in per[k]["rows"] if x["level"] == lv))}
    base = json.loads(base_p.read_text())
    rows = [r for r in base["rows"] if r.get("source") != "s23_m1"]
    ref_pool = {q: float(np.median([r[q] for r in rows if r["mech"] == "none" and r.get("context") == "flight"
                                    and r.get(q) is not None])) for q in RES}
    new = []
    for k in ks:
        for x in per[k]["rows"]:
            row = {"mech": "ip_shuffle_move", "level": x["level"], "context": "flight", "source": "s39c",
                   "stack": k, "fc_param_writes_per_min": 0.0, "moves": x["moves"]}
            for q in RES:
                row[q] = None if x[q] is None else ref_pool[q] + x[q]
            new.append(row)
    out.mkdir(parents=True, exist_ok=True)
    tab = dict(base, rows=rows + new)
    tab["sources"] = dict(base.get("sources") or {}, s39c=len(new))
    tab["s39c"] = {"replaced": "s23_m1", "ref_pool_flight": ref_pool}
    tp = out / "resources_e_s39c_raw.json"
    tp.write_text(json.dumps(tab, default=str))
    res = {"per_stack": per, "summary": summ, "ref_pool_flight": ref_pool, "table_raw": str(tp)}
    (out / "s39c_result.json").write_text(json.dumps(res, indent=1, default=float))
    for lv, d in summ.items():
        print(lv, {q: (round(v["median"], 4), [round(c, 4) for c in v["ci95"]], v["n_rows"]) for q, v in d.items()})
    mono = Path(__file__).resolve().parent / "resources_monotone.py"
    print(subprocess.run([sys.executable, str(mono), str(tp), str(out / "resources_e_s39c.json")], text=True,
                         capture_output=True).stdout[-1500:])


if __name__ == "__main__":
    main()
