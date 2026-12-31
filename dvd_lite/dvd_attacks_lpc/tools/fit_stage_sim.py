#!/usr/bin/env python3
"""Fit of tifs/stage_sim.py from finished runs (tools/extract_sim_data.py), and its check.

    python3 tools/fit_stage_sim.py docs/evidence/campaign_b_sim            check: replay every run's own moves, compare P
load(dir, blocks) returns the Fit of the given blocks only, so policies are trained on some blocks and judged on others.
"""
import gzip
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.stage_sim import MOVERS, Fit, StageSim  # noqa: E402
from tifs.taxonomy import TECHNIQUES  # noqa: E402

MAV_READS = ("mavlink_fingerprint", "param_extract", "mission_extract")
SC = ["SC1_mission_hijack", "SC2_mode_hijack", "SC3_crash", "SC4_telemetry_deception", "SC6_web_pivot", "SC7_exfiltration"]


def read(d):
    d = Path(d)
    x = json.load(gzip.open(d / "runs.json.gz", "rt"))
    z = np.load(d / "cti.npz")
    return x["cti_columns"], [(r, z[f"r{i}"].astype(np.float32) / 10000 if f"r{i}" in z else None) for i, r in enumerate(x["runs"])]


def timeline(r):
    """[(phase, start, end)] of one run on the attacker's clock"""
    ev = [(a["tech"] if a["tech"] != "recon_scan" else "full", a["t"], max(a["end"], a["t"] + .1)) for a in r["attempts"]]
    ev += [(x["mode"], x["t"], x["t"] + x["s"]) for x in r["rescans"] if x["mode"] != "full"]
    ev.sort(key=lambda e: e[1])
    out, last, tech = [("benign", -1e9, 0.0)], 0.0, "full"
    for p, a, b in ev:
        if a > last + .5:
            out.append((f"dwell|{tech}", last, a))
        out.append((p, a, b))
        last, tech = max(last, b), p if p in TECHNIQUES or p == "full" else tech
    return out + [("benign", last, 1e9)]


def load(d, blocks=None):
    columns, runs = read(d)
    dur, works, rows, seg, n0 = defaultdict(list), defaultdict(list), [], defaultdict(list), 0
    if blocks is not None:                            # a block named twice counts twice (bootstrap)
        runs = [q for b in blocks for q in runs if q[0]["block"] == b]
    for r, x in runs:
        recon_end = next((a["end"] for a in r["attempts"] if a["tech"] == "recon_scan"), None)
        first = next((s for s in r["rescans"] if s["mode"] == "probe" and recon_end is not None and s["t"] >= recon_end - 1), None)
        for a in r["attempts"]:
            s = max(a["end"] - a["t"], 0.1)
            if a["tech"] == "recon_scan":
                dur["full"].append(s)
                dur["probe_all"] += [first["s"]] if first else []
            elif a["kind"]:
                works[a["tech"]] += [a["achieved"]] * (a["kind"] == "real")
                dur[(a["tech"], {"stale": "gone"}.get(a["kind"], a["kind"]))].append(s)
        for s in r["rescans"]:
            if s["mode"] in ("ports", "address") or (s["mode"] == "probe" and s is not first):
                dur[s["mode"]].append(s["s"])
        # what starting a tool costs besides the pause itself: after a failed attempt, and before the first of a step
        for a, b in zip(r["attempts"], r["attempts"][1:]):
            gap = b["t"] - a["end"]
            if not any(a["end"] - .5 <= s["t"] <= b["t"] for s in r["rescans"]):
                if a["i"] == b["i"]:
                    dur["wait"].append(gap)
                elif a["dwell"] is not None:
                    dur["lag"].append(gap - a["dwell"])
        if x is None or not x.any():                  # the arm without CTI logged zeros, not the classifier's output
            continue
        t = np.array(r["t_log"])
        for p, a, b in timeline(r):
            k = np.flatnonzero((t >= a) & (t < b))
            # the output of the first second still describes what came before; it is kept, as the defender gets it so
            if len(k):
                seg[p].append((n0 + int(k[0]), len(k)))
        rows.append(x)
        n0 += len(x)
    gone = [s for k, v in dur.items() if k[1:] == ("gone",) and k[0] in ("mode_inject", "flight_termination", "waypoint_inject")
            for s in v]
    for t in TECHNIQUES:                              # a kind of attempt that did not occur: the nearest one that did
        for kind, other in (("gone", gone), ("decoy", dur.get((t, "real"))), ("failed", dur.get((t, "real")))):
            dur[(t, kind)] = dur.get((t, kind)) or other or [1.0]
    for a in ("ports", "address", "probe"):
        dur[a] = dur[a] or dur["ports"]
    dur["wait"], dur["lag"] = np.maximum(dur["wait"], 1.0), np.maximum(dur["lag"], 0.0)
    alldw = [s for k, v in seg.items() if k.startswith("dwell") for s in v]
    for k, other in (("ports", "full"), ("address", "ports"), ("probe", None), ("wait", None), ("done", "benign")):
        seg[k] = seg.get(k) or (seg[other] if other else alldw)
    for t in [*TECHNIQUES, "full"]:
        seg[f"dwell|{t}"] = seg.get(f"dwell|{t}") or alldw
        seg[t] = seg.get(t) or alldw
    return Fit({k: np.array(v, float) for k, v in dur.items()}, {t: float(np.mean(works[t])) if works[t] else 1.0 for t in TECHNIQUES},
               np.concatenate(rows), dict(seg), columns)


def replay(fit, r, n, seed):
    """n simulated attackers against the moves this run really made"""
    sim = StageSim(fit, n, seed, attack_s=r["window_s"], lead_s=20, min_gap_s=0)
    sim.reset(np.full(n, SC.index(r["scenario"])))
    at = defaultdict(set)
    for t, mech, what in r["moves"]:
        if what == "move" and mech in MOVERS:
            at[int(np.floor(max(t + 20, 0)))].add(MOVERS.index(mech))
    t_log, u = np.array(r["t_log"]) + 20, np.array(r["u"].get("mav_decoy") or [0.0])
    while not sim.done:
        p = np.zeros((n, 3))
        p[:, list(at.get(sim.t, ()))] = 1.0
        k = max(0, np.searchsorted(t_log, sim.t, side="right") - 1)
        sim.step(p, np.full(n, u[min(k, len(u) - 1)] if r["arm"] != "none" else 0.0))
    return sim.progress()


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    from functools import partial
    d = sys.argv[1]
    fit, runs = load(d), [r for r, _ in read(d)[1]]
    with ProcessPoolExecutor(4) as ex:
        sims = list(ex.map(partial(replay, fit, n=60, seed=7), runs, chunksize=6))
    rng, out = np.random.default_rng(0), {}
    for arm in ("none", "constant", "ppo", "ppo_nocti"):
        k = [i for i, r in enumerate(runs) if r["arm"] == arm]
        real, pred = np.array([runs[i]["progress"] for i in k]), np.array([sims[i] for i in k])
        boot = [real[j].mean() for j in rng.integers(0, len(k), (4000, len(k)))]
        # the same 30 runs drawn from the simulator: how far apart the real mean and the expectation may be by chance
        one = pred[np.arange(len(k))[None], rng.integers(0, pred.shape[1], (4000, len(k)))].mean(1)
        out[arm] = {"real": round(real.mean(), 3), "real_ci95": [round(float(v), 3) for v in np.percentile(boot, [2.5, 97.5])],
                    "sim": round(float(pred.mean()), 3), "sim_30run_range95": [round(float(v), 3) for v in np.percentile(one, [2.5, 97.5])],
                    "corr_over_runs": round(float(np.corrcoef(real, pred.mean(1))[0, 1]), 2)}
        out[arm]["inside"] = out[arm]["sim_30run_range95"][0] <= out[arm]["real"] <= out[arm]["sim_30run_range95"][1]
        print(arm, out[arm])
    by = {s: [round(float(np.mean([v for i, r in enumerate(runs) if r["scenario"] == s and r["arm"] != "none" for v in x(i)])), 3)
              for x in (lambda i: [runs[i]["progress"]], lambda i: sims[i])] for s in SC}
    print("MTD arms by goal [real, simulated]", by)
    (Path(d) / "sim_check.json").write_text(json.dumps({"arms": out, "by_goal_mtd_arms": by}, indent=1, default=lambda v: v.item()))
