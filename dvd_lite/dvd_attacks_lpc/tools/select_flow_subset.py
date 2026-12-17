#!/usr/bin/env python3
"""Representative attack-flow subset for the defence experiments (EVAL_CRITERIA §11, registered 2026-12-17 before
any result of the subset was seen).

Rule (deterministic, no results used):
  1. start with the fixed scenarios SC1-SC7 of the original paper (they are 7 of the 40 flows);
  2. elements to cover: every technique, every final goal (last technique), and every edge of the attack graph,
     START -> first technique included (an edge is a branch outcome: which technique follows which);
  3. greedy set cover: repeatedly add the flow that covers the most uncovered elements; ties -> the lower flow id;
  4. stop when every element is covered or at MAX_FLOWS flows.
Entry path (wired / Wi-Fi) is not a property of a flow: every subset flow is replayed for both standings.

  select_flow_subset.py [--max 12] [--out results/flow_subset.json]
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.flow_graph import FLOWS, GRAPH, branch_points  # noqa: E402


def elements(p):
    e = {("tech", t) for t in p} | {("goal", p[-1])}
    seq = ("START",) + tuple(p)
    e |= {("edge", f"{a}>{b}") for a, b in zip(seq, seq[1:])}
    return e


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max", type=int, default=12)
    ap.add_argument("--out", default="")
    x = ap.parse_args()
    universe = set().union(*(elements(p) for p in FLOWS.values()))
    chosen = sorted(k for k in FLOWS if k.startswith("SC"))
    cov = set().union(*(elements(FLOWS[k]) for k in chosen))
    order = [{"flow": k, "why": "fixed scenario of the original paper", "new": len(elements(FLOWS[k]))} for k in chosen]
    while cov != universe and len(chosen) < x.max:
        best = max(sorted(k for k in FLOWS if k not in chosen), key=lambda k: len(elements(FLOWS[k]) - cov))
        gain = elements(FLOWS[best]) - cov
        if not gain:
            break
        chosen.append(best)
        cov |= gain
        order.append({"flow": best, "why": "greedy: covers " + ", ".join(sorted(f"{a}:{b}" for a, b in gain)),
                      "new": len(gain)})
    kinds = ("tech", "goal", "edge")
    coverage = {k: {"covered": sum(1 for e in cov if e[0] == k), "total": sum(1 for e in universe if e[0] == k)}
                for k in kinds}
    # branch points (prefixes with more than one next technique) whose every outcome is in the subset
    bp = branch_points()
    sub_paths = [FLOWS[k] for k in chosen]
    bp_full = sum(1 for pre, nxt in bp.items()
                  if all(any(p[:len(pre) + 1] == pre + (n,) for p in sub_paths) for n in nxt))
    coverage["branch_point_all_outcomes"] = {"covered": bp_full, "total": len(bp)}
    missing = sorted(f"{a}:{b}" for a, b in universe - cov)
    res = {"rule": __doc__.split("Rule (deterministic, no results used):")[1].split("Entry path")[0].strip(),
           "max_flows": x.max, "chosen": chosen, "paths": {k: ">".join(FLOWS[k]) for k in chosen}, "order": order,
           "coverage": coverage, "uncovered": missing,
           "techniques_in_subset": sorted({t for k in chosen for t in FLOWS[k]})}
    s = json.dumps(res, indent=1)
    if x.out:
        Path(x.out).write_text(s)
    print(s)


if __name__ == "__main__":
    main()
