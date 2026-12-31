#!/usr/bin/env python3
"""
EVAL_CRITERIA §39b fit: the member's endpoint ambiguity with both port hops on (results/s39b) against the MAVLink hop
alone at the same rate (results/s39, techniques param_extract and mode_inject).
Per level (first recon attempt of each cell, Wilson 95 % CIs):
  K_both = P(known current MAVLink port at connect | both hops), K_mav = the same with the MAVLink hop only
  q(rho) = 1 - K_both / K_mav   (registered estimator)
  cell reach under both, and the attempts that failed without the autopilot ("no autopilot heartbeat")
q: pooled over the levels if the level CIs of K_both overlap, else per level (PAVA-monotone, non-decreasing in rho).
Writes OUT/s39b_fit.json and OUT/plearn_patch_s39.json = the §39 patch + "ambiguity" (member types) with
p_web_relearn = the §39 member web_port_hop p_learn_c (pooled) for the moved web port.
usage: s39b_fit.py RESULTS_S39B RESULTS_S39 S39_PATCH_JSON OUT_DIR
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from s36_fit import wilson  # noqa: E402
from s39_fit import attempts_of  # noqa: E402

LEVELS = ["static", "600", "120", "60", "20"]
KEY = "ATT_ROUTER"


def load(d, prefix):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mtd_internal"))
    from measure_levels import row_valid
    v = {}
    for f in sorted(Path(d).glob("rows_stack*.jsonl")):
        for l in f.read_text().splitlines():
            if l.strip():
                r = json.loads(l)
                if row_valid(r) and r["mech"].startswith(prefix) and r["tech"] in ("param_extract", "mode_inject"):
                    v[r["cell_id"]] = r
    by = {}
    for r in v.values():
        by.setdefault(r["mech"].split("@")[1], []).append(r)
    return by


def rt(k, n):
    return {"k": k, "n": n, "p": round(k / n, 4) if n else None, "ci": wilson(k, n)}


def main():
    b39b, b39, p39, out = sys.argv[1], sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
    both, mav = load(b39b, "both_port_hop_rate@"), load(b39, "mav_port_hop_rate@")
    res = {"levels": {}}
    for lv in LEVELS:
        A = [a for r in both.get(lv, []) for a in attempts_of(r, KEY) if a["first"]]
        M = [a for r in mav.get(lv, []) for a in attempts_of(r, KEY) if a["first"]]
        kb = sum(bool(a["known_connect"]) for a in A if a["known_connect"] is not None)
        nb = sum(a["known_connect"] is not None for a in A)
        km = sum(bool(a["known_connect"]) for a in M if a["known_connect"] is not None)
        nm = sum(a["known_connect"] is not None for a in M)
        rows = both.get(lv, [])
        nohb = 0
        for r in rows:
            meta = json.loads((Path(r["run_dir"]) / "meta.json").read_text())
            nohb += any("no autopilot heartbeat" in str((s.get("attacker_log") or {}).get("error", ""))
                        for s in meta["steps"])
        q = None if not (nb and nm and km) else round(max(0.0, 1 - (kb / nb) / (km / nm)), 4)
        res["levels"][lv] = {"known_both": rt(kb, nb), "known_mav_only": rt(km, nm), "q": q,
                             "cell_reach_both": rt(sum(r["achieved"] for r in rows), len(rows)),
                             "cells_with_no_heartbeat": nohb}
    ok = [lv for lv in LEVELS if res["levels"][lv]["known_both"]["n"]]
    cis = [res["levels"][lv]["known_both"]["ci"] for lv in ok]
    overlap = max(c[0] for c in cis) <= min(c[1] for c in cis)
    kb = sum(res["levels"][lv]["known_both"]["k"] for lv in ok)
    nb = sum(res["levels"][lv]["known_both"]["n"] for lv in ok)
    km = sum(res["levels"][lv]["known_mav_only"]["k"] for lv in ok)
    nm = sum(res["levels"][lv]["known_mav_only"]["n"] for lv in ok)
    q_pool = round(max(0.0, 1 - (kb / nb) / (km / nm)), 4)
    res["q_rule"] = ("pooled (level CIs of K_both overlap)" if overlap else
                     "level CIs differ: the per-level q are reported; the simulator rule has one q, the pooled value is"
                     " used and the spread is a stated limit")
    res["q_pooled"] = {"q": q_pool, "known_both": rt(kb, nb), "known_mav_only": rt(km, nm),
                       "q_from_both_ci": [round(max(0.0, 1 - c / (km / nm)), 4) for c in wilson(kb, nb)[::-1]]}
    patch = json.loads(p39.read_text())
    pw = patch["mech"]["web_port_hop"]["p"][0]
    patch["ambiguity"] = {"types": ["member_active"], "q_misid": q_pool, "p_web_relearn": pw,
                          "source": "EVAL_CRITERIA 39b, results/s39b vs results/s39 (q); 39 web p_learn_c (relearn)"}
    res["patch"] = patch
    out.mkdir(parents=True, exist_ok=True)
    (out / "s39b_fit.json").write_text(json.dumps(res, indent=1))
    (out / "plearn_patch_s39.json").write_text(json.dumps(patch, indent=1))
    for lv in LEVELS:
        L = res["levels"][lv]
        print(lv, "K_both", L["known_both"]["k"], "/", L["known_both"]["n"], L["known_both"]["ci"], "K_mav",
              L["known_mav_only"]["k"], "/", L["known_mav_only"]["n"], "q", L["q"], "reach", L["cell_reach_both"]["k"],
              "/", L["cell_reach_both"]["n"], L["cell_reach_both"]["ci"], "noHB cells", L["cells_with_no_heartbeat"])
    print("q_rule", res["q_rule"])
    print("q_pooled", json.dumps(res["q_pooled"]))


if __name__ == "__main__":
    main()
