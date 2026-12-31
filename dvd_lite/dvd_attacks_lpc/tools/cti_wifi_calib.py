#!/usr/bin/env python3
"""
Alarm-rule calibration of a CTI model per entry point (2026-12-17).

The closed-loop threshold rule switches on after K consecutive alarm windows, an alarm window being one where an
attack technique is the most probable class and P(benign) < c (deployed: c = 0.5, K = 2, calibrated on wired runs).
The pooled CTI raises more single-window alarms on Wi-Fi benign traffic, so (c, K) is chosen again on Wi-Fi
VALIDATION runs and reported on Wi-Fi TEST runs (and on wired runs, to show what it costs there).

Choice rule (fixed before looking at the test runs): among (c, K) with no switch-on before the attack in any
validation run, the smallest mean delay from the attack start to the switch-on (runs never switched on count as the
run length); ties -> larger c, then smaller K.

usage: cti_wifi_calib.py --model DIR --val RUN... --test RUN... [--wired RUN...] --out OUT.json   (GPU venv)
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent)]
from cti_path_eval import windows, LiveCTIHier  # noqa: E402

CS = [0.5, 0.3, 0.2, 0.1, 0.05, 0.02]
KS = [1, 2, 3, 4, 6]


def prep(L, runs):
    out = []
    for r in runs:
        m, rows, lab = windows(Path(r))
        B = L.infer_batch(rows)
        pt = B[[c for c in B.columns if c.startswith("pt_")]]
        top_attack = (pt.idxmax(axis=1) != "pt_benign").to_numpy()
        pb = pt["pt_benign"].to_numpy()
        t_att = int(m["steps"][0]["t_start"] - m["t_capture_start"])
        out.append({"run": Path(r).name, "pb": pb, "top": top_attack, "t_att": t_att, "lab": lab})
    return out


def rule(d, c, k):
    alarm = d["top"] & (d["pb"] < c)
    run = 0
    for w, a in enumerate(alarm):
        run = run + 1 if a else 0
        if run >= k:
            return w
    return None


def score(data, c, k):
    pre, delay, never = 0, [], 0
    fa_w, ben_w = 0, 0
    for d in data:
        w = rule(d, c, k)
        alarm = d["top"] & (d["pb"] < c)
        ben = np.array([y == "benign" for y in d["lab"]])
        fa_w += int((alarm & ben).sum()); ben_w += int(ben.sum())
        if w is not None and w < d["t_att"]:
            pre += 1
        elif w is None:
            never += 1
            delay.append(len(d["pb"]) - d["t_att"])
        else:
            delay.append(w - d["t_att"])
    return {"runs": len(data), "switched_on_before_attack": pre, "never_switched_on": never,
            "mean_delay_s": round(float(np.mean(delay)), 1) if delay else None,
            "delays_s": delay, "benign_window_alarm_rate": round(fa_w / max(1, ben_w), 4)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--val", nargs="+", required=True)
    ap.add_argument("--test", nargs="+", required=True)
    ap.add_argument("--wired", nargs="*", default=[])
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    L = LiveCTIHier(a.model)
    V, T, W = prep(L, a.val), prep(L, a.test), prep(L, a.wired)
    grid = []
    for c in CS:
        for k in KS:
            s = score(V, c, k)
            grid.append({"c": c, "k": k, "val": s})
    ok = [g for g in grid if g["val"]["switched_on_before_attack"] == 0]
    best = sorted(ok, key=lambda g: (g["val"]["mean_delay_s"], -g["c"], g["k"]))[0] if ok else None
    res = {"model": a.model, "val_runs": [d["run"] for d in V], "test_runs": [d["run"] for d in T],
           "wired_runs": [d["run"] for d in W], "choice_rule": __doc__.split("Choice rule")[1].split("usage")[0].strip(),
           "grid": grid, "chosen": None if best is None else {"c": best["c"], "k": best["k"]}}
    for name, (c, k) in {"deployed": (0.5, 2), "chosen": (best["c"], best["k"]) if best else (0.5, 2)}.items():
        res[name + "_rule"] = {"c": c, "k": k, "val": score(V, c, k), "test": score(T, c, k),
                               "wired": score(W, c, k) if W else None}
        print(name, c, k, json.dumps({kk: {x: y for x, y in v.items() if x != "delays_s"} if v else v
                                      for kk, v in res[name + "_rule"].items() if kk in ("val", "test", "wired")}))
    Path(a.out).write_text(json.dumps(res, indent=1, default=float))


if __name__ == "__main__":
    main()
