#!/usr/bin/env python3
"""EVAL_CRITERIA 27 structural check: per-mechanism mean intensity of PPO (selected seed, greedy and stochastic,
and the mean over seeds) and of the constant_rate / myopic_rate baselines, with each mechanism's share of the
intensity mass.  A policy with more than 90 % of its mass on one mechanism is flagged ("collapses onto one
mechanism"; the person: the result must rest on all mechanisms, not on IP alone).
usage: intensity_mass.py REPORT.json [--budget 0.5] [--out OUT.json]"""
import argparse
import json
from pathlib import Path

FLAG = 0.9


def mass(mi):
    tot = sum(v for v in mi.values() if v)
    share = {m: (v / tot if tot else 0.0) for m, v in mi.items()}
    top = max(share, key=share.get) if share else None
    return {"mean_intensity": {m: round(v, 4) for m, v in mi.items()}, "share": {m: round(v, 4) for m, v in share.items()},
            "top": top, "top_share": round(share.get(top, 0.0), 4) if top else 0.0,
            "flag_one_mechanism": bool(top) and share[top] > FLAG}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--budget", default="0.5")
    ap.add_argument("--out", default="")
    x = ap.parse_args()
    r = json.loads(Path(x.report).read_text())
    b = x.budget
    out = {}
    p = r["ppo"][b]
    sel = p["selected_median"]["seed"]
    seeds = p["seeds"]
    for mode in ("greedy", "stochastic"):
        out[f"ppo_selected_s{sel}_{mode}"] = mass(seeds[sel][mode]["mean_intensity"])
        ms = [s[mode]["mean_intensity"] for s in seeds]
        out[f"ppo_seed_mean_{mode}"] = mass({m: sum(d[m] for d in ms) / len(ms) for m in ms[0]})
    for k in (f"constant_rate_f{b}", f"myopic_rate_f{b}"):
        v = r["baselines"].get(k, {})
        inner = v.get(k.split("_f")[0]) or {}
        if inner.get("mean_intensity"):
            out[k] = mass(inner["mean_intensity"])
    print(f"{'policy':34s} {'top mechanism':16s} share  flag")
    for k, v in out.items():
        print(f"{k:34s} {str(v['top']):16s} {v['top_share']:.2f}  {'ONE-MECHANISM' if v['flag_one_mechanism'] else ''}")
    if x.out:
        Path(x.out).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
