#!/usr/bin/env python3
"""Second closed-loop campaign (EVAL_CRITERIA §12): smoke check and the fixed block plan.

smoke: which flows of the 10-flow subset are scoreable over the Wi-Fi closed loop (no-MTD run reached the objective,
       valid run; flows already run in s09 count from there), and whether the A2 smoke run exercised the retry path.
plan : blocks k = 0, 1, ...: flow = scoreable flows in subset order, rotating; attack seed = first_seed + k (one seed
       per block, the same for every arm of the block); arms = CTI+PPO and best static in every block, the threshold
       rule in the first --threshold-blocks blocks only (its power is reached early, §12); arm order shuffled per
       block with random.Random(seed * 1000 + k).
"""
import argparse
import json
import random
import re
from pathlib import Path


def runs(data, pattern):
    out = []
    for m in sorted(Path(data).glob(pattern + "/meta.json")):
        out.append(json.loads(m.read_text()))
    return out


def smoke(x):
    subset, scen = x.subset.split(","), set(x.scen.split(","))
    ok, excluded = [], {}
    for f in subset:
        if f in (x.exclude or "").split(","):
            excluded[f] = "EVAL_CRITERIA 11.5: loses the vehicle or cuts the link (next flight cannot be set up)"
            continue
        if f in scen:
            ms = [m for m in runs(x.data, f"*_{f}_flight_none_wifi_r20[123]") if m.get("valid_run")]
            reached = sum(bool(m["objective_reached"]) for m in ms)
            (ok.append(f) if ms and reached == len(ms) else excluded.__setitem__(f, f"s09 none {reached}/{len(ms)}"))
            continue
        ms = runs(x.data, f"*_{f}_flight_none_wifi_r300")
        if not ms:
            excluded[f] = "no smoke run"
        elif not ms[-1].get("valid_run"):
            excluded[f] = "invalid smoke run: " + str(ms[-1].get("error") or ms[-1].get("attacker_error") or
                                                     "incomplete")
        elif not ms[-1]["objective_reached"]:
            last = ms[-1]["steps"][-1]
            excluded[f] = (f"objective not reached without MTD (last step {last['technique']}: status "
                           f"{last.get('status')}, tool {json.dumps(last.get('attacker_log'))[:160]})")
        else:
            ok.append(f)
    a2 = runs(x.data, "*_SC2_mode_hijack_flight_static_all_wifi_A2_r300")
    a2c = None
    if a2:
        m = a2[-1]
        a2c = {"run_id": m["run_id"], "valid_run": m.get("valid_run"), "objective_reached": m.get("objective_reached"),
               "attempts": [s.get("a2", {}).get("n_attempts") for s in m["steps"]],
               "decisions": [d["reason"] for s in m["steps"] for d in s.get("a2", {}).get("decisions", [])],
               "duration_s": round(m["t_capture_end"] - m["t_capture_start"], 1)}
    res = {"flows_ok": ok, "flows_excluded": excluded, "a2_smoke": a2c}
    Path(x.out).write_text(json.dumps(res, indent=1, ensure_ascii=False))
    print(json.dumps(res, indent=1, ensure_ascii=False))


def plan(x):
    s = json.loads(Path(x.smoke).read_text())
    flows = s["flows_ok"]
    lines = ["block\tflow\tseed\tarm_order"]
    for k in range(x.blocks):
        arms = ["ppo", "static"] + (["threshold"] if k < x.threshold_blocks else [])
        random.Random(x.seed * 1000 + k).shuffle(arms)
        lines.append(f"{k + 1}\t{flows[k % len(flows)]}\t{x.first_seed + k}\t{','.join(arms)}")
    Path(x.out).write_text("\n".join(lines) + "\n")
    print(f"{x.blocks} blocks over {len(flows)} flows ({', '.join(flows)}); threshold in blocks 1-{x.threshold_blocks}")


def invalid(x):
    """Invalid A2 main runs (valid_run false), one line each: dir flow arm seed (for the one re-run, §12.3)."""
    arm = {"ppo": "ppo", "static_all": "static", "threshold": "threshold"}
    for m in runs(x.data, "*_wifi_A2_r[34][0-9][0-9]"):
        if not m.get("valid_run") and int(re.search(r"_r(\d+)$", m["run_id"]).group(1)) > 300:
            print(Path(x.data) / m["run_id"], m["scenario"], arm.get(m["policy"], m["policy"]),
                  re.search(r"_r(\d+)$", m["run_id"]).group(1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["smoke", "plan", "invalid"])
    ap.add_argument("--data"); ap.add_argument("--subset"); ap.add_argument("--scen"); ap.add_argument("--smoke"); ap.add_argument("--exclude")
    ap.add_argument("--out", default="")
    ap.add_argument("--seed", type=int, default=2026); ap.add_argument("--first-seed", type=int, default=301)
    ap.add_argument("--blocks", type=int, default=130); ap.add_argument("--threshold-blocks", type=int, default=20)
    x = ap.parse_args()
    {"smoke": smoke, "plan": plan, "invalid": invalid}[x.mode](x)
