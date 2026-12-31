#!/usr/bin/env python3
"""
Corrected effect file for the PPO simulator (EVAL_CRITERIA §17, docs/AUTHENTICITY_AUDIT.md, 2026-12-23).

Every row carries its harness and context; a cell is used only if its rows come from a valid harness, and its stop
probability is taken against the no-MTD baseline of the SAME harness and context.

  old rows (effect_for_ppo.json, Wi-Fi harness v3, vehicle on the ground; flight_termination: wired fallback)
    invalid  waypoint_inject  achieved False with items_sent 3: the unreset mission already held the payload
             (the five fake cells); a refused / unreachable attempt stays valid
    invalid  link_flood       scored "tool sent messages", no C2 gap
    invalid  flight_termination wired-outsider fallback (the simulator models the Wi-Fi member)
  new rows (measure_flight_cell.py, §13 / §17): valid cells, final attempt, their own context
  a re-measured cell replaces the old cell; a technique's no-MTD baseline is kept per (harness, context)
  no valid baseline for a cell's (harness, context) -> the cell is MISSING (not 0)

multi_mtd_ppo.load_effect pools every row of a technique into one baseline.  So the output keeps, per technique,
only the rows of one (harness, context) group whose baseline matches: if two groups of a technique have different
baselines, the eval-context group is kept, the other cells are listed as "dropped_baseline_mismatch".  The exact
per-cell values (k, n, baseline, stop) are written to "cells" for the report.

usage: effect_corrected.py EFFECT_FOR_PPO.json OUT.json [--eval-context flight] MEASURED.json [MEASURED.json ...]
"""
import argparse
import json
from collections import defaultdict
from pathlib import Path

OLD_WIFI = "wifi_v3"


def _ctx_old(r):
    return r.get("context") or "ground"          # the v3 Wi-Fi harness ran on the pad (EVAL_CRITERIA §17)


def old_row_valid(r):
    """-> (valid, reason)"""
    t, lg = r["tech"], r.get("attacker_log") if isinstance(r.get("attacker_log"), dict) else {}
    if r.get("source") == "wired_flight_fallback":
        return False, "wired outsider fallback"
    if t == "link_flood":
        return False, "scored on messages sent, no C2 gap"
    if t == "waypoint_inject" and r.get("achieved") is False and lg.get("items_sent") == 3:
        return False, "mission not reset: payload already present"
    return True, ""


def tag_old(rows):
    out, bad = [], []
    for r in rows:
        ok, why = old_row_valid(r)
        h = "wired_fallback" if r.get("source") == "wired_flight_fallback" else OLD_WIFI
        rr = {**r, "harness": h, "context": _ctx_old(r)}
        (out if ok else bad).append(rr if ok else {**rr, "invalid_reason": why})
    return out, bad


def measured_rows(path):
    d = json.loads(Path(path).read_text())
    out = []
    for r in d["rows"]:
        if not r.get("valid") or r.get("achieved") is None:
            continue
        name, _, lvl = r["cond"].partition("@")
        out.append({"mech": name if name == "none" else f"{name}@{lvl or '1.0'}", "tech": r["tech"],
                    "achieved": bool(r["achieved"]), "status": r.get("status", "ok"), "context": r.get("context"),
                    "harness": "flight_cell_v2", "source": f"{Path(path).name} ({d.get('registered')})",
                    "rep": r.get("rep"), "attacker_log": r.get("attacker_log")})
    return out


def _cell(r):
    name, _, lvl = r["mech"].partition("@")
    return name, (float(lvl) if lvl else 1.0), r["tech"]


def build(old, measured, eval_context="flight"):
    new = [r for m in measured for r in m]
    old_ok, old_bad = tag_old(old["rows"])
    re_cells = {(_cell(r)[0], r["tech"]) for r in new if r["mech"] != "none"}
    rows = [r for r in old_ok if (_cell(r)[0], r["tech"]) not in re_cells] + new
    gone = [r for r in old_ok if (_cell(r)[0], r["tech"]) in re_cells] + old_bad
    # baseline per (tech, harness, context)
    base = defaultdict(list)
    for r in rows:
        if r["mech"] == "none":
            base[(r["tech"], r["harness"], r["context"])].append(bool(r["achieved"]))
    grp = defaultdict(list)
    for r in rows:
        if r["mech"] != "none":
            grp[(_cell(r), r["harness"], r["context"])].append(bool(r["achieved"]))
    cells, missing = [], []
    for (c, h, ctx), a in sorted(grp.items(), key=str):
        b = base.get((c[2], h, ctx))
        rec = {"mech": c[0], "level": c[1], "tech": c[2], "harness": h, "context": ctx, "k": sum(a), "n": len(a)}
        if not b or sum(b) == 0:
            missing.append({**rec, "reason": "no valid no-MTD baseline with achievement in this harness/context"})
            continue
        pb = sum(b) / len(b)
        cells.append({**rec, "baseline": round(pb, 4), "baseline_n": len(b),
                      "stop": round(min(1.0, max(0.0, 1 - (sum(a) / len(a)) / pb)), 4)})
    # one (harness, context) group per technique for the pooled loader
    out_rows, mismatch = [], []
    by_tech = defaultdict(set)
    for c in cells:
        by_tech[c["tech"]].add((c["harness"], c["context"]))
    keep_groups = {}
    for t, gs in by_tech.items():
        bases = {g: sum(base[(t, *g)]) / len(base[(t, *g)]) for g in gs}
        if len(set(round(v, 6) for v in bases.values())) <= 1:
            keep_groups[t] = gs                       # equal baselines: pooling is exact
        else:
            pref = [g for g in gs if g[1] == eval_context and g[0] == "flight_cell_v2"] or \
                   [g for g in gs if g[1] == eval_context] or sorted(gs)
            keep_groups[t] = {pref[0]}
            mismatch += [{"tech": t, "harness": g[0], "context": g[1], "baseline": round(bases[g], 4),
                          "kept_baseline": round(bases[pref[0]], 4)} for g in gs if g != pref[0]]
    # a technique that never succeeded without MTD in any valid group (measured rate 0, n > 0) has no stop to
    # estimate, but its rate is a measurement: keep its no-MTD rows so the loader reads base 0 (the replay then
    # never lets it succeed), instead of dropping them and leaving the rate unknown.  (§17 L1/L2: link_flood 0/27)
    zero_rate = []
    for t in sorted({k[0] for k in base} - set(keep_groups)):
        gs = {(h, ctx) for (tt, h, ctx) in base if tt == t}
        if all(sum(base[(t, *g)]) == 0 for g in gs):
            valid_gs = {g for g in gs if g[0] == "flight_cell_v2"} or gs
            keep_groups[t] = valid_gs
            zero_rate.append({"tech": t, "groups": sorted(map(list, valid_gs)),
                              "n": sum(len(base[(t, *g)]) for g in valid_gs)})
    # same for one context of a technique that succeeds elsewhere (§17c G1: flight_termination 0/3 on the pad,
    # disarmed): the loader reads the no-MTD rate per (technique, context) when rows carry a context (PR 4 35be4155)
    for t in sorted(keep_groups):
        have = {g[1] for g in keep_groups[t]}
        for (tt, h, ctx) in sorted(base, key=str):
            if tt == t and ctx not in have and sum(base[(t, h, ctx)]) == 0 and h == "flight_cell_v2":
                keep_groups[t] = set(keep_groups[t]) | {(h, ctx)}
                zero_rate.append({"tech": t, "groups": [[h, ctx]], "n": len(base[(t, h, ctx)])})
    ok_cells = {(c["mech"], c["level"], c["tech"], c["harness"], c["context"]) for c in cells}
    for r in rows:
        t = r["tech"]
        g = (r["harness"], r["context"])
        if t not in keep_groups or g not in keep_groups[t]:
            continue
        if r["mech"] == "none" or (*_cell(r), *g) in ok_cells:
            out_rows.append(r)
    res = {**{k: v for k, v in old.items() if k != "rows"}, "rows": out_rows, "cells": cells,
           "corrected": {"registered": "EVAL_CRITERIA §17 (2026-12-23)", "eval_context": eval_context,
                         "replaced_cells": sorted(map(list, re_cells)),
                         "old_rows_invalid": len(old_bad), "rows_dropped": len(gone), "rows_added": len(new),
                         "missing_cells": missing, "dropped_baseline_mismatch": mismatch,
                         "zero_rate_techniques": zero_rate}}
    return res, gone


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("measured", nargs="+")
    ap.add_argument("--eval-context", default="flight")
    a = ap.parse_args()
    old = json.loads(Path(a.src).read_text())
    res, gone = build(old, [measured_rows(m) for m in a.measured], a.eval_context)
    Path(a.out).write_text(json.dumps(res, indent=1, default=str))
    sup = Path(a.out).parent / "_superseded_mission_reset_bug"
    sup.mkdir(exist_ok=True)
    (sup / "rows_replaced.json").write_text(json.dumps(
        {"reason": "docs/AUTHENTICITY_AUDIT.md: mission not reset between cells (waypoint_inject), link_flood scored "
                   "without the C2 gap, flight_termination from the wired outsider fallback; replaced by §13/§17 rows",
         "source": a.src, "rows": gone}, indent=1, default=str))
    c = res["corrected"]
    print(json.dumps({k: (len(v) if isinstance(v, list) and k in ("missing_cells", "dropped_baseline_mismatch") else v)
                      for k, v in c.items()}))


if __name__ == "__main__":
    main()
