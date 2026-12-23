#!/usr/bin/env python3
"""
Corrected effect file for the PPO simulator (EVAL_CRITERIA §17, docs/AUTHENTICITY_AUDIT.md, 2026-12-23).

Starts from effect_for_ppo.json and
  1 drops the rows of every (technique) re-measured by measure_flight_cell.py (§13, §17) and adds the new rows
    (valid cells only, final attempt); the dropped rows go to OUT_DIR/_superseded_mission_reset_bug/ with the reason;
  2 so, for waypoint_inject, the cells scored with the mission-count rule after an unreset mission are replaced;
    for link_flood the rows scored "tool sent messages" are replaced by rows scored on the C2 gap; for
    flight_termination the wired outsider fallback rows of the re-measured mechanisms are replaced by member rows.
A (mechanism, technique) cell that was not re-measured keeps its old rows and is listed in "not_remeasured".

usage: effect_corrected.py EFFECT_FOR_PPO.json OUT.json MEASURED.json [MEASURED.json ...]
"""
import json
import sys
from pathlib import Path


def measured_rows(path):
    d = json.loads(Path(path).read_text())
    out = []
    for r in d["rows"]:
        if not r.get("valid") or r.get("achieved") is None:
            continue
        name, _, lvl = r["cond"].partition("@")
        out.append({"mech": name if name == "none" else f"{name}@{lvl or '1.0'}", "tech": r["tech"],
                    "achieved": bool(r["achieved"]), "status": r.get("status", "ok"), "context": r.get("context"),
                    "source": f"{Path(path).name} ({d.get('registered')})", "rep": r.get("rep"),
                    "attacker_log": r.get("attacker_log")})
    return out


def build(old, measured):
    new = [r for m in measured for r in m]
    cells = {(r["mech"].partition("@")[0], r["tech"]) for r in new}
    techs = {r["tech"] for r in new}
    keep, gone = [], []
    for r in old["rows"]:
        name = r["mech"].partition("@")[0]
        # a re-measured cell replaces every old row of that cell; the old no-MTD reference of a re-measured
        # technique goes too (stop = 1 - p(mech) / p(none) must use one harness)
        if (name, r["tech"]) in cells or (name == "none" and r["tech"] in techs):
            gone.append(r)
        else:
            keep.append(r)
    old_cells = {(r["mech"].partition("@")[0], r["tech"]) for r in old["rows"]}
    res = {**{k: v for k, v in old.items() if k != "rows"}, "rows": keep + new,
           "corrected": {"registered": "EVAL_CRITERIA §17 (2026-12-23)", "replaced_cells": sorted(map(list, cells)),
                         "rows_dropped": len(gone), "rows_added": len(new),
                         "not_remeasured": sorted(map(list, {c for c in old_cells if c[1] in techs} - cells))}}
    return res, gone


def main():
    src, out, *ms = sys.argv[1:]
    old = json.loads(Path(src).read_text())
    res, gone = build(old, [measured_rows(m) for m in ms])
    Path(out).write_text(json.dumps(res, indent=1, default=str))
    sup = Path(out).parent / "_superseded_mission_reset_bug"
    sup.mkdir(exist_ok=True)
    (sup / "rows_replaced.json").write_text(json.dumps(
        {"reason": "docs/AUTHENTICITY_AUDIT.md: mission not reset between cells (waypoint_inject), link_flood scored "
                   "without the C2 gap, flight_termination from the wired outsider fallback; replaced by §13/§17 rows",
         "source": src, "rows": gone}, indent=1, default=str))
    print(json.dumps(res["corrected"]))


if __name__ == "__main__":
    main()
