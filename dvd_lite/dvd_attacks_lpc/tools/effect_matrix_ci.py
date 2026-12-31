#!/usr/bin/env python3
"""
Per-cell blocking probability of the repeated effect matrix, with Wilson 95 % intervals.

For each (mechanism spec, technique): n valid rows (superseded environment failures excluded), k achieved,
P(achieve | m) with its Wilson interval, the no-MTD reference P(achieve | none) with its interval, and the
stop probability used by mtd/multi_mtd_ppo.py, S = clip(1 - P(achieve | m) / P(achieve | none), 0, 1).  The interval
of S propagates the Wilson bounds of P(achieve | m) at the reference point estimate (the reference interval is
reported next to it).  Status counts (ok / tool_error / attack_timeout / env_error) per cell.

usage: effect_matrix_ci.py --effect results/mtd_effect_matrix_r5.json --out results/mtd_effect_matrix_r5_ci
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.ci import wilson  # noqa: E402


def cells(rows):
    rows = [r for r in rows if not r.get("superseded")]
    by = {}
    for r in rows:
        by.setdefault((r["mech"], r["tech"]), []).append(r)
    ref = {t: wilson(sum(bool(r["achieved"]) for r in v), len(v)) for (m, t), v in by.items() if m == "none"}
    out = []
    for (m, t), v in sorted(by.items()):
        w = wilson(sum(bool(r["achieved"]) for r in v), len(v))
        b = ref.get(t, {}).get("p")
        row = {"mech": m, "tech": t, "n": w["n"], "k_achieved": w["k"], "p_achieve": w["p"],
               "p_achieve_lo": w["lo"], "p_achieve_hi": w["hi"],
               "ref_p": b, "ref_lo": ref.get(t, {}).get("lo"), "ref_hi": ref.get(t, {}).get("hi"),
               "status": dict(Counter(r.get("status", "?") for r in v))}
        if m != "none" and b:
            row["S"] = min(1.0, max(0.0, 1 - w["p"] / b))
            row["S_lo"] = min(1.0, max(0.0, 1 - w["hi"] / b))
            row["S_hi"] = min(1.0, max(0.0, 1 - w["lo"] / b))
        out.append(row)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--effect", required=True)
    ap.add_argument("--out", required=True, help="path prefix: writes .json and .csv")
    x = ap.parse_args()
    res = json.loads(Path(x.effect).read_text())
    c = cells(res["rows"])
    n = [r["n"] for r in c]
    summ = {"cells": len(c), "rows_valid": sum(n), "rows_superseded": sum(bool(r.get("superseded")) for r in res["rows"]),
            "n_per_cell_min": min(n) if n else 0, "n_per_cell_max": max(n) if n else 0,
            "cells_with_0_lt_S_lt_1": sum(1 for r in c if r.get("S") is not None and 0 < r["S"] < 1)}
    Path(x.out + ".json").write_text(json.dumps({"summary": summ, "cells": c}, indent=1))
    pd.DataFrame([{k: v for k, v in r.items() if k != "status"} | {"status": json.dumps(r["status"])} for r in c]) \
        .to_csv(x.out + ".csv", index=False)
    print(json.dumps(summ))


if __name__ == "__main__":
    main()
