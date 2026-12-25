#!/usr/bin/env python3
"""
EVAL_CRITERIA §36 fit: the member's p_learn for keyed ip_shuffle vs the move rate, from results/s36 rows.
Per level (rho = 1/P; static = 0; none = no MTD):
  marginal   p(rho)  = P(saw_current[ATT_ROUTER])                 (validation only, §36 2a)
  conditional p_c    = P(saw_current | no move in (sight, recon end]),  sight = recon start + a * recon duration
  known_at_connect   = P(known_current_at_connect[ATT_ROUTER])
  predicted_connect  = mean over attempts of exp(-rho * (connect - sight)) * p_c   (the simulator's rule:
                       stale iff moved after the sight OR not learned; Poisson moves), checked against the measured CI
Primary unit: the first recon attempt of each cell; all attempts reported too.  Wilson 95 % CIs.
Patch: all level CIs of p_c overlap -> one pooled value on [0, 1/20]; else PAVA (non-increasing in rho, weights n)
+ linear interpolation.  exp(-rho d) (d = member recon median) is drawn as a comparison curve only.
usage: s36_fit.py RESULTS_DIR OUT_DIR [--a 0.07]
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

KEY = "ATT_ROUTER"
LEVELS = [("static", 0.0), ("600", 1 / 600), ("180", 1 / 180), ("60", 1 / 60), ("20", 1 / 20)]


def wilson(k, n, z=1.96):
    if n == 0:
        return [None, None]
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def pava_dec(y, w):
    """non-increasing isotonic regression"""
    blocks = [[yi, wi, 1] for yi, wi in zip(y, w)]
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][0] < blocks[i + 1][0] - 1e-12:
            a, b = blocks[i], blocks[i + 1]
            blocks[i] = [(a[0] * a[1] + b[0] * b[1]) / (a[1] + b[1]), a[1] + b[1], a[2] + b[2]]
            del blocks[i + 1]
            i = max(0, i - 1)
        else:
            i += 1
    return [b[0] for b in blocks for _ in range(b[2])]


def attempts_of(row, a_addr):
    meta = json.loads((Path(row["run_dir"]) / "meta.json").read_text())
    st = meta["steps"]
    rec = [j for j, s in enumerate(st) if s["technique"] == "recon_scan"]
    mv = sorted(float(t) for t in (row.get("move_times") or []))
    out = []
    for n_at, (at, j) in enumerate(zip(row["attempts"], rec)):
        s = st[j]
        sight = s["t_start"] + a_addr * (s["t_end"] - s["t_start"])
        conn = st[j + 1]["t_start"] if j + 1 < len(st) and st[j + 1]["technique"] != "recon_scan" else None
        out.append({"first": n_at == 0, "saw": bool((at.get("saw_current") or {}).get(KEY)),
                    "known_connect": None if at.get("known_current_at_connect") is None
                    else bool(at["known_current_at_connect"].get(KEY)),
                    "moved_in_recon": any(sight < t <= s["t_end"] for t in mv),
                    "gap_s": None if conn is None else conn - sight, "recon_s": s["t_end"] - s["t_start"]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results")
    ap.add_argument("out")
    ap.add_argument("--a", type=float, default=0.07)
    x = ap.parse_args()
    rows = [json.loads(l) for f in sorted(Path(x.results).glob("rows_stack*.jsonl")) for l in f.read_text().splitlines()
            if l.strip()]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mtd_internal"))
    from measure_levels import row_valid             # the registered validity rule (§36: as measure_levels)
    valid = {}
    for r in rows:                                    # last valid row per cell
        if row_valid(r):
            valid[r["cell_id"]] = r
    by = {}
    for r in valid.values():
        lv = r["mech"].split("@")[1] if "@" in r["mech"] else "none"
        by.setdefault(lv, []).extend(dict(a, tech=r["tech"]) for a in attempts_of(r, x.a))
    res = {"n_rows": len(rows), "n_cells_valid": len(valid), "a_address": x.a, "levels": {}}
    rec_all = [a["recon_s"] for v in by.values() for a in v]
    d = float(np.median(rec_all)) if rec_all else None
    for lv, rho in LEVELS + [("none", None)]:
        A = by.get(lv, [])
        out = {"rho": rho}
        for unit, U in (("first", [a for a in A if a["first"]]), ("all", A)):
            k, n = sum(a["saw"] for a in U), len(U)
            C = [a for a in U if not a["moved_in_recon"]]
            kc, nc = sum(a["saw"] for a in C), len(C)
            K = [a for a in U if a["known_connect"] is not None]
            kk, nk = sum(a["known_connect"] for a in K), len(K)
            out[unit] = {"marginal": {"k": k, "n": n, "p": round(k / n, 4) if n else None, "ci": wilson(k, n)},
                         "conditional": {"k": kc, "n": nc, "p": round(kc / nc, 4) if nc else None,
                                         "ci": wilson(kc, nc)},
                         "known_at_connect": {"k": kk, "n": nk, "p": round(kk / nk, 4) if nk else None,
                                              "ci": wilson(kk, nk)},
                         "moved_in_recon": sum(a["moved_in_recon"] for a in U)}
        res["levels"][lv] = out
    # patch from the primary unit
    lv_m = [(lv, rho) for lv, rho in LEVELS if res["levels"][lv]["first"]["conditional"]["n"]]
    cis = [res["levels"][lv]["first"]["conditional"]["ci"] for lv, _ in lv_m]
    overlap = max(c[0] for c in cis) <= min(c[1] for c in cis)
    ks = [res["levels"][lv]["first"]["conditional"]["k"] for lv, _ in lv_m]
    ns = [res["levels"][lv]["first"]["conditional"]["n"] for lv, _ in lv_m]
    if overlap:
        p = sum(ks) / sum(ns)
        pts = {"rho": [0.0, 0.05], "p": [round(p, 4)] * 2}
        rule = f"all level CIs overlap: pooled {sum(ks)}/{sum(ns)}"
    else:
        y = pava_dec([k / n for k, n in zip(ks, ns)], ns)
        pts = {"rho": [rho for _, rho in lv_m], "p": [round(v, 4) for v in y]}
        rule = "PAVA (non-increasing, weights n) + linear interpolation"
    res["patch"] = {"types": ["member_active"], "mech": {"ip_shuffle": pts},
                    "source": f"EVAL_CRITERIA 36, results/s36 first attempts, conditional p_learn; {rule}"}
    # validation: predicted P(known at connect) with the simulator's rule on the measured gaps
    f = lambda r: float(np.interp(r, pts["rho"], pts["p"]))          # noqa: E731
    res["validation"] = {}
    for lv, rho in LEVELS:
        U = [a for a in by.get(lv, []) if a["first"] and a["gap_s"] is not None]
        if not U:
            continue
        pred = float(np.mean([math.exp(-rho * a["gap_s"]) * f(rho) for a in U]))
        ci = res["levels"][lv]["first"]["known_at_connect"]["ci"]
        res["validation"][lv] = {"predicted": round(pred, 4), "measured_ci": ci,
                                 "inside": bool(ci[0] <= pred <= ci[1]), "median_gap_s": round(float(np.median(
                                     [a["gap_s"] for a in U])), 1)}
    res["comparison_exp_rho_d"] = {"d_member_recon_median_s": d,
                                   "values": {lv: round(math.exp(-rho * d), 4) for lv, rho in LEVELS} if d else None}
    o = Path(x.out)
    o.mkdir(parents=True, exist_ok=True)
    (o / "s36_fit.json").write_text(json.dumps(res, indent=1))
    (o / "plearn_patch_s36.json").write_text(json.dumps(res["patch"], indent=1))
    print(json.dumps(res, indent=1))
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(6.4, 4.0), dpi=150)
        R = [rho for _, rho in LEVELS]
        for key, lab, mk, col in (("marginal", "P(saw current) at recon end", "o", "#2a6fdb"),
                                  ("conditional", "P(saw current | no move in recon)", "s", "#d9480f"),
                                  ("known_at_connect", "P(knew current at connect)", "^", "#2b8a3e")):
            P = [res["levels"][lv]["first"][key]["p"] for lv, _ in LEVELS]
            lo = [res["levels"][lv]["first"][key]["ci"][0] for lv, _ in LEVELS]
            hi = [res["levels"][lv]["first"][key]["ci"][1] for lv, _ in LEVELS]
            ok = [i for i, v in enumerate(P) if v is not None]
            ax.errorbar([R[i] for i in ok], [P[i] for i in ok],
                        yerr=[[P[i] - lo[i] for i in ok], [hi[i] - P[i] for i in ok]],
                        marker=mk, ms=6, lw=1.5, capsize=3, color=col, label=lab)
        if d:
            rr = np.linspace(0, 0.05, 200)
            ax.plot(rr, np.exp(-rr * d), ls="--", lw=1.2, color="#868e96", label=f"exp(-rho d), d = {d:.1f} s (comparison)")
        ax.axhline(0.0606, ls=":", lw=1, color="#495057")
        ax.text(0.0495, 0.075, "registered constant 4/66 (20 s, used at every rate)", fontsize=7, color="#495057",
                ha="right")
        ax.set_xlabel("ip_shuffle move rate rho (1/s)")
        ax.set_ylabel("probability (first recon attempt, Wilson 95% CI)")
        ax.set_ylim(-0.02, 1.05)
        ax.set_title("Member recon vs keyed ip_shuffle move rate (EVAL_CRITERIA 36)", fontsize=9)
        ax.legend(fontsize=7, loc="center right", frameon=True, framealpha=0.9)
        ax.grid(alpha=0.25)
        fig.tight_layout()
        fig.savefig(o / "fig_s36_plearn.png")
    except Exception as e:                            # the figure is a convenience; the JSON is the result
        print("figure skipped:", e)


if __name__ == "__main__":
    main()
