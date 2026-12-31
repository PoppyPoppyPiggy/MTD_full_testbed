#!/usr/bin/env python3
"""
EVAL_CRITERIA §39 fit: the member's p_learn for the keyed port hops vs the move rate, from results/s39 rows, with the
§36 method (tools/s36_fit.py) per mover:
  mav_port_hop: endpoint ATT_ROUTER (techniques param_extract, mode_inject); web_port_hop: ATT_WEB (cc_bruteforce)
  marginal P(saw current at recon end) (validation), conditional P(saw | no move in (sight, recon end]) with the
  simulator's port sight a = 1.0 (recon end), P(known current at connect), and
  P(achieved | known current at connect) (item 2's break term: a move during the technique that ends the session).
Primary unit: first recon attempt of each cell; all attempts too.  Wilson 95 % CIs.
Patch: conditional p_c per mover pooled if all level CIs overlap, else PAVA (non-increasing) + interpolation; the
§36 ip_shuffle patch is merged in.  p_break(rho) is written only if some level's CI does not overlap static's.
usage: s39_fit.py RESULTS_DIR OUT_DIR S36_PATCH_JSON
"""
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from s36_fit import pava_dec, wilson  # noqa: E402

LEVELS = [("static", 0.0), ("600", 1 / 600), ("120", 1 / 120), ("60", 1 / 60), ("20", 1 / 20)]
MOVERS = {"mav_port_hop": "ATT_ROUTER", "web_port_hop": "ATT_WEB"}
A_PORT = 1.0


def attempts_of(row, key):
    meta = json.loads((Path(row["run_dir"]) / "meta.json").read_text())
    st = meta["steps"]
    rec = [j for j, s in enumerate(st) if s["technique"] == "recon_scan"]
    mv = sorted(float(t) for t in (row.get("move_times") or []))
    out = []
    for n_at, (at, j) in enumerate(zip(row["attempts"], rec)):
        s = st[j]
        sight = s["t_start"] + A_PORT * (s["t_end"] - s["t_start"])
        has_conn = j + 1 < len(st) and st[j + 1]["technique"] != "recon_scan"
        conn = st[j + 1] if has_conn else None
        kc = at.get("known_current_at_connect")
        out.append({"first": n_at == 0, "saw": bool((at.get("saw_current") or {}).get(key)),
                    "known_connect": None if kc is None else bool(kc.get(key)),
                    "achieved": bool(at.get("achieved")),
                    "moved_in_recon": any(sight - 1e-9 < t <= s["t_end"] for t in mv) if A_PORT < 1 else False,
                    "moved_during_tech": None if conn is None else any(conn["t_start"] <= t <= conn["t_end"] for t in mv),
                    "gap_s": None if conn is None else conn["t_start"] - sight, "recon_s": s["t_end"] - s["t_start"],
                    "tech_s": None if conn is None else conn["t_end"] - conn["t_start"]})
    return out


def rate(U, f, g=lambda a: True):
    V = [a for a in U if g(a)]
    k, n = sum(bool(f(a)) for a in V), len(V)
    return {"k": k, "n": n, "p": round(k / n, 4) if n else None, "ci": wilson(k, n)}


def main():
    res_dir, out, s36p = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    rows = [json.loads(l) for f in sorted(res_dir.glob("rows_stack*.jsonl")) for l in f.read_text().splitlines()
            if l.strip()]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mtd_internal"))
    from measure_levels import row_valid
    valid = {}
    for r in rows:
        if row_valid(r):
            valid[r["cell_id"]] = r
    res = {"n_rows": len(rows), "n_cells_valid": len(valid), "a_port": A_PORT, "movers": {}}
    patch = json.loads(s36p.read_text())
    patch["mech"] = dict(patch["mech"])
    brk = {}
    for mover, key in MOVERS.items():
        by = {}
        techs = set()
        for r in valid.values():
            m = r["mech"]
            if m.startswith(mover + "_rate@"):
                lv = m.split("@")[1]
            elif m == "none":
                lv = "none"
            else:
                continue
            by.setdefault(lv, []).append(r)
            if lv != "none":
                techs.add(r["tech"])
        att = {lv: [dict(a, tech=r["tech"]) for r in rs if lv != "none" or r["tech"] in techs
                    for a in attempts_of(r, key)] for lv, rs in by.items()}
        R = {"key": key, "techniques": sorted(techs), "levels": {}}
        for lv, rho in LEVELS + [("none", None)]:
            A = att.get(lv, [])
            o = {"rho": rho, "cells": sum(1 for r in by.get(lv, []) if lv != "none" or r["tech"] in techs)}
            for unit, U in (("first", [a for a in A if a["first"]]), ("all", A)):
                o[unit] = {"marginal": rate(U, lambda a: a["saw"]),
                           "conditional": rate(U, lambda a: a["saw"], lambda a: not a["moved_in_recon"]),
                           "known_at_connect": rate(U, lambda a: a["known_connect"], lambda a: a["known_connect"] is not None),
                           "achieved": rate(U, lambda a: a["achieved"]),
                           "achieved_given_known": rate(U, lambda a: a["achieved"], lambda a: a["known_connect"]),
                           "moved_during_tech": rate(U, lambda a: a["moved_during_tech"],
                                                     lambda a: a["moved_during_tech"] is not None)}
            o["cell_achieved"] = rate(by.get(lv, []) if lv != "none" else [r for r in by.get("none", []) if r["tech"] in techs],
                                      lambda r: r["achieved"])
            R["levels"][lv] = o
        lv_m = [(lv, rho) for lv, rho in LEVELS if R["levels"][lv]["first"]["conditional"]["n"]]
        cis = [R["levels"][lv]["first"]["conditional"]["ci"] for lv, _ in lv_m]
        ks = [R["levels"][lv]["first"]["conditional"]["k"] for lv, _ in lv_m]
        ns = [R["levels"][lv]["first"]["conditional"]["n"] for lv, _ in lv_m]
        if not lv_m:
            continue
        if max(c[0] for c in cis) <= min(c[1] for c in cis):
            p = sum(ks) / sum(ns)
            pts = {"rho": [0.0, 0.05], "p": [round(p, 4)] * 2}
            rule = f"all level CIs overlap: pooled {sum(ks)}/{sum(ns)}"
        else:
            y = pava_dec([k / n for k, n in zip(ks, ns)], ns)
            pts = {"rho": [rho for _, rho in lv_m], "p": [round(v, 4) for v in y]}
            if pts["rho"][-1] < 0.05:
                raise SystemExit(f"{mover}: highest measured rate {pts['rho'][-1]} < rho_max")
            rule = "PAVA (non-increasing, weights n) + linear interpolation"
        R["patch_rule"] = rule
        patch["mech"][mover] = pts
        # break term: achieved | known current at connect, vs static
        st = R["levels"]["static"]["first"]["achieved_given_known"]
        diff = [lv for lv, _ in LEVELS[1:] if R["levels"][lv]["first"]["achieved_given_known"]["n"]
                and st["n"] and R["levels"][lv]["first"]["achieved_given_known"]["ci"][1] < st["ci"][0]]
        R["break_levels_below_static"] = diff
        if diff and st["p"]:
            lv_b = [(lv, rho) for lv, rho in LEVELS if R["levels"][lv]["first"]["achieved_given_known"]["n"]]
            ratio = [min(1.0, R["levels"][lv]["first"]["achieved_given_known"]["p"] / st["p"]) for lv, _ in lv_b]
            w = [R["levels"][lv]["first"]["achieved_given_known"]["n"] for lv, _ in lv_b]
            y = pava_dec(ratio, w)
            brk[mover] = {"rho": [rho for _, rho in lv_b], "p_break": [round(1 - v, 4) for v in y],
                          "techniques": sorted(techs)}
        # validation of the connect rule with the fitted p_c
        f = lambda r, pts=pts: float(np.interp(r, pts["rho"], pts["p"]))   # noqa: E731
        R["validation"] = {}
        for lv, rho in LEVELS:
            U = [a for a in att.get(lv, []) if a["first"] and a["gap_s"] is not None]
            if not U:
                continue
            pred = float(np.mean([math.exp(-rho * max(a["gap_s"], 0.0)) * f(rho) for a in U]))
            ci = R["levels"][lv]["first"]["known_at_connect"]["ci"]
            R["validation"][lv] = {"predicted_known_at_connect": round(pred, 4), "measured_ci": ci,
                                   "inside": bool(ci[0] is not None and ci[0] <= pred <= ci[1]),
                                   "median_gap_s": round(float(np.median([a["gap_s"] for a in U])), 1)}
        res["movers"][mover] = R
    if brk:
        patch["break"] = brk
    patch["source"] = (patch.get("source", "") + " | EVAL_CRITERIA 39, results/s39 first attempts, conditional "
                       "p_learn of the port hops").strip(" |")
    res["patch"] = patch
    out.mkdir(parents=True, exist_ok=True)
    (out / "s39_fit.json").write_text(json.dumps(res, indent=1))
    (out / "plearn_patch_s39.json").write_text(json.dumps(patch, indent=1))
    print(json.dumps({m: {"rule": R.get("patch_rule"), "break_below_static": R.get("break_levels_below_static"),
                          "levels": {lv: {k: (v["first"][k]["k"], v["first"][k]["n"], v["first"][k]["ci"])
                                          for k in ("marginal", "conditional", "known_at_connect", "achieved",
                                                    "achieved_given_known")} for lv, v in R["levels"].items()},
                          "validation": R.get("validation")} for m, R in res["movers"].items()}, indent=1))
    print("patch", json.dumps(patch))


if __name__ == "__main__":
    main()
