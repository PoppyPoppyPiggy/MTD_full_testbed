#!/usr/bin/env python3
"""
Attack-flow graph for DVD campaigns: which technique can follow which (branches of the kill chain).

Single-attack runs label every window with one technique, so the classifier never sees how one step
leads into the next (recon -> fingerprint -> param dump -> spoof, or recon -> web brute force -> mode
injection ...).  A campaign is a path through this graph.  The graph is used three ways:
  1. collect_campaigns.py   samples paths and executes them for real on the testbed (ground truth),
  2. augment_flows.py       stitches real single-run segments along sampled paths (augmentation),
  3. flow_model.py          learns the transition matrix from TRAIN campaigns only and uses it to
                            filter the stage belief and forecast the next branch (-> MTD pre-emption).
Edge probabilities below are the sampling prior for data generation, NOT what the model is given.

Stages follow MITRE ATT&CK (Enterprise/ICS) tactic names; DVD wiki attack pages are the techniques.
"""
from __future__ import annotations

import random
from typing import Dict, List, Tuple

STAGE = {
    "benign": "BENIGN",
    "recon_scan": "RECON",                 # TA0043 Reconnaissance / Active Scanning
    "mavlink_fingerprint": "DISCOVERY",    # TA0007 Discovery (protocol / remote system)
    "cc_bruteforce": "CRED",               # TA0006 Credential Access (brute force)
    "param_extract": "COLLECT",            # TA0009 Collection / ICS T0801 Monitor Process State
    "mission_extract": "COLLECT",
    "waypoint_inject": "MANIP",            # ICS T0831 Manipulation of Control
    "mode_inject": "MANIP",
    "battery_spoof": "MANIP",              # ICS T0832 Manipulation of View
    "flight_termination": "IMPACT",        # ICS T0880 Loss of Safety / T0827 Loss of Control
    "link_flood": "IMPACT",                # ICS T0814 Denial of Service
}
STAGES = ["BENIGN", "RECON", "DISCOVERY", "CRED", "COLLECT", "MANIP", "IMPACT"]
TECHNIQUES = [t for t in STAGE if t != "benign"]

# sampling prior: technique -> [(next technique | "END", p)]
GRAPH: Dict[str, List[Tuple[str, float]]] = {
    "START": [("recon_scan", 0.60), ("mavlink_fingerprint", 0.25), ("cc_bruteforce", 0.15)],
    "recon_scan": [("mavlink_fingerprint", 0.50), ("cc_bruteforce", 0.30), ("param_extract", 0.20)],
    "cc_bruteforce": [("param_extract", 0.40), ("mission_extract", 0.30), ("mode_inject", 0.30)],
    "mavlink_fingerprint": [("param_extract", 0.35), ("mission_extract", 0.35), ("link_flood", 0.15),
                            ("mode_inject", 0.15)],
    "param_extract": [("battery_spoof", 0.35), ("flight_termination", 0.35), ("mission_extract", 0.30)],
    "mission_extract": [("waypoint_inject", 0.60), ("mode_inject", 0.40)],
    "battery_spoof": [("END", 0.70), ("flight_termination", 0.30)],
    "waypoint_inject": [("END", 1.0)],
    "mode_inject": [("END", 1.0)],
    "flight_termination": [("END", 1.0)],
    "link_flood": [("END", 1.0)],
}
TERMINAL_STAGES = {"MANIP", "IMPACT"}


def sample_path(rng: random.Random, max_len: int = 5) -> List[str]:
    path, cur = [], "START"
    while len(path) < max_len:
        nxt, ps = zip(*GRAPH[cur])
        cur = rng.choices(nxt, weights=ps)[0]
        if cur == "END":
            break
        path.append(cur)
    return path


def all_paths(max_len: int = 5) -> List[Tuple[List[str], float]]:
    out = []

    def rec(cur, path, p):
        if len(path) == max_len:
            out.append((path, p))
            return
        for nxt, q in GRAPH[cur]:
            if nxt == "END":
                out.append((path, p * q))
            else:
                rec(nxt, path + [nxt], p * q)
    rec("START", [], 1.0)
    return out


def covering_plan(n: int, seed: int = 0) -> List[List[str]]:
    """n paths that cover every edge of the graph at least once (greedy), then the most likely rest."""
    paths = sorted(all_paths(), key=lambda x: -x[1])
    edges_left = {(a, b) for a, nb in GRAPH.items() for b, _ in nb}
    chosen = []
    while edges_left and len(chosen) < n:
        best = max(paths, key=lambda pp: len(_edges(pp[0]) & edges_left) + pp[1])
        chosen.append(best[0])
        edges_left -= _edges(best[0])
    rng = random.Random(seed)
    while len(chosen) < n:
        chosen.append(sample_path(rng))
    rng.shuffle(chosen)
    return chosen


def _edges(path: List[str]):
    seq = ["START"] + path + ["END"]
    return set(zip(seq[:-1], seq[1:]))


if __name__ == "__main__":
    ps = all_paths()
    print(len(ps), "distinct paths;", "top:")
    for p, q in sorted(ps, key=lambda x: -x[1])[:10]:
        print(f"{q:.3f}", " > ".join(p))
    print("covering plan (24):")
    for p in covering_plan(24):
        print(" > ".join(p))
