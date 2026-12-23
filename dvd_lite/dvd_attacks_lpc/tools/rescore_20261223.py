#!/usr/bin/env python3
"""
Re-scoring from the logs for four scoring rules found on 2026-12-23 (EVAL_CRITERIA §18).  Original scores are kept;
this writes a separate file.  Nothing is re-run.

  a  prepare: a run whose vehicle preparation failed (stage error / no heartbeat) was still valid.  Closed loop 2:
     re-count the registered comparison without the blocks that contain such a run.
  b  mission read-back None (success.holds_payload): count rows; none can exist before the content rule.
  c  max_gap_since missed an outage still open at the end of the monitor: rows recorded before 2026-12-23 carry no
     monitor end time, so they cannot be re-scored; listed.
  d  wired recon_scan scored only the published CC address: rows whose scan found an ip_shuffle alias.

usage: rescore_20261223.py RUN_ROOT OUT.json
"""
import glob
import json
import math
import re
import sys
from pathlib import Path

CC_IP = "10.13.0.3"


def prep_bad(pr):
    pr = pr or {}
    return pr.get("hb") is not True or any(str(v).startswith("err") for k, v in pr.items() if k != "hb")


def mcnemar_exact(b, c):
    n, k = b + c, min(b, c)
    if n == 0:
        return 1.0
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def closed_loop2(root):
    runs = {}
    for p in sorted(glob.glob(str(root / "data/mtd_closed_loop/*_wifi_A2_r[34][0-9][0-9]/meta.json"))):
        m = json.loads(Path(p).read_text())
        rep = int(re.search(r"_r(\d+)$", m["run_id"]).group(1))
        runs.setdefault((m["scenario"], rep, m["policy"]), []).append(m)
    # latest valid run per (flow, seed, arm), as the registered stats take it
    last = {k: sorted([m for m in v if m.get("valid_run")], key=lambda m: m["run_id"])[-1:] for k, v in runs.items()}
    last = {k: v[0] for k, v in last.items() if v}
    bad = sorted(m["run_id"] for m in last.values() if prep_bad(m.get("prepare")))
    blocks = {(f, s) for (f, s, a) in last if a == "ppo"} & {(f, s) for (f, s, a) in last if a == "static_all"}

    def count(excl):
        bl = [b for b in blocks if not any(prep_bad(last[(b[0], b[1], a)].get("prepare")) for a in ("ppo", "static_all"))
              ] if excl else list(blocks)
        pp = sum(bool(last[(f, s, "ppo")]["objective_reached"]) for f, s in bl)
        st = sum(bool(last[(f, s, "static_all")]["objective_reached"]) for f, s in bl)
        b = sum(last[(f, s, "ppo")]["objective_reached"] and not last[(f, s, "static_all")]["objective_reached"]
                for f, s in bl)
        c = sum(not last[(f, s, "ppo")]["objective_reached"] and last[(f, s, "static_all")]["objective_reached"]
                for f, s in bl)
        thr = [m for (f, s, a), m in last.items() if a == "threshold" and (not excl or not prep_bad(m.get("prepare")))]
        return {"blocks": len(bl), "ppo_reached": pp, "static_reached": st, "discordant_ppo_only": b,
                "discordant_static_only": c, "mcnemar_exact_p": round(mcnemar_exact(b, c), 4),
                "threshold": f"{sum(bool(m['objective_reached']) for m in thr)}/{len(thr)}"}
    detail = [{"run_id": r, "prepare": {k: str(v)[:40] for k, v in m["prepare"].items()},
               "fc_before_first_state_step": next(({k: (s["ground_truth"].get("fc_before") or {}).get(k)
                                                    for k in ("mode", "armed", "mission_count")}
                                                   for s in m["steps"] if s.get("ground_truth")), None),
               "objective_reached": m["objective_reached"]}
              for m in last.values() for r in [m["run_id"]] if r in bad]
    return {"as_registered": count(False), "without_failed_preparation": count(True), "failed_preparation": detail}


def wired_recon(root):
    out = []
    for p in glob.glob(str(root / "results/mtd_effect_matrix*.json")):
        try:
            rows = json.loads(Path(p).read_text()).get("rows", [])
        except Exception:  # noqa: BLE001
            continue
        for r in rows:
            if r.get("tech") != "recon_scan" or r.get("achieved") is not False:
                continue
            op = (r.get("attacker_log") or {}).get("open_ports") or {}
            alias = {h: v for h, v in op.items() if h != CC_IP and h.startswith("10.13.0.") and v
                     and int(h.rsplit(".", 1)[1]) >= 100}
            if alias:
                out.append({"file": Path(p).name, "mech": r.get("mech"), "alias_found": alias, "rescored": True})
    return out


def main():
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    wifi = json.loads((root / "results/mtd_wifi_path/effect_for_ppo.json").read_text())["rows"]
    lf_rows = [r for r in wifi if r.get("tech") == "link_flood"]
    flight = []
    for p in glob.glob(str(root / "results/mtd_flight_cell/*.json")) + glob.glob(str(root / "results/mtd_effect_v2/*.json")):
        flight += json.loads(Path(p).read_text()).get("rows", [])
    res = {"registered": "EVAL_CRITERIA §18 (2026-12-23)",
           "a_prepare_closed_loop2": closed_loop2(root),
           "a_prepare_effect_cells": sum(1 for r in flight if r.get("valid") and prep_bad(r.get("prepare"))),
           "b_mission_readback_none": sum(1 for r in flight if any(x is None for x in
                                          ((r.get("fc_after") or {}).get("mission_head") or []))),
           "c_link_flood_rows_without_monitor_end": {"wifi_effect_matrix": len(lf_rows),
                                                     "note": "no t_end/last recorded before 2026-12-23: cannot be "
                                                             "re-scored; replaced by the §17 re-measurement"},
           "d_wired_recon_alias": wired_recon(root)}
    out.write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps({k: v for k, v in res.items() if k != "a_prepare_closed_loop2"}, indent=1, default=str)[:1500])
    print(json.dumps({k: v for k, v in res["a_prepare_closed_loop2"].items() if k != "failed_preparation"}, indent=1))
    for d in res["a_prepare_closed_loop2"]["failed_preparation"]:
        print(d)


if __name__ == "__main__":
    main()
