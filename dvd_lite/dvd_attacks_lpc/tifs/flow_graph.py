"""
Attack-flow graph of the DVD techniques (restored from cti/_superseded/campaign_graph.py, commit 8d01d1b) and the
40 attack flows used for scenario identification: the 39 paths of the graph plus the fixed scenario SC7, which
the graph does not contain.  The 7 fixed scenarios of tifs/scenarios.py are 7 of these 40 flows.

A flow is identified by its technique sequence.  Flows share prefixes; after k observed techniques only the flows
consistent with that prefix are possible, which bounds the accuracy any classifier can reach at step k
(prefix_bound).  Branch points are prefixes followed by more than one technique.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from .scenarios import SCENARIOS

# technique -> possible next techniques ("END" ends the flow); edges of the DVD kill chain (ATT&CK tactic order)
GRAPH: Dict[str, List[str]] = {
    "START": ["recon_scan", "mavlink_fingerprint", "cc_bruteforce"],
    "recon_scan": ["mavlink_fingerprint", "cc_bruteforce", "param_extract"],
    "cc_bruteforce": ["param_extract", "mission_extract", "mode_inject"],
    "mavlink_fingerprint": ["param_extract", "mission_extract", "link_flood", "mode_inject"],
    "param_extract": ["battery_spoof", "flight_termination", "mission_extract"],
    "mission_extract": ["waypoint_inject", "mode_inject"],
    "battery_spoof": ["END", "flight_termination"],
    "waypoint_inject": ["END"],
    "mode_inject": ["END"],
    "flight_termination": ["END"],
    "link_flood": ["END"],
}
MAX_LEN = 5


def graph_paths(max_len: int = MAX_LEN) -> List[Tuple[str, ...]]:
    out = set()

    def walk(cur, p):
        for n in GRAPH[cur]:
            if n == "END" or len(p) == max_len:
                out.add(tuple(p))
                continue
            walk(n, p + [n])
    walk("START", [])
    return sorted(out, key=lambda p: (len(p), p))


def flows() -> Dict[str, Tuple[str, ...]]:
    """flow id -> technique sequence.  Fixed scenarios keep their SC name; graph paths get F01.. ids."""
    named = {tuple(v["steps"]): k for k, v in SCENARIOS.items()}
    out, i = {}, 0
    for p in graph_paths():
        if p in named:
            out[named[p]] = p
        else:
            i += 1
            out[f"F{i:02d}"] = p
    for p, k in named.items():
        out.setdefault(k, p)
    return dict(sorted(out.items(), key=lambda kv: (not kv[0].startswith("SC"), kv[0])))


FLOWS = flows()
FLOW_IDS = list(FLOWS)
PATH_TO_FLOW = {">".join(p): k for k, p in FLOWS.items()}


def consistent(prefix) -> List[str]:
    prefix = tuple(prefix)
    return [k for k, p in FLOWS.items() if p[:len(prefix)] == prefix]


def prefix_bound(prefix) -> float:
    """best expected accuracy from the technique prefix alone (uniform prior over consistent flows)"""
    return 1.0 / max(1, len(consistent(prefix)))


def branch_points() -> Dict[Tuple[str, ...], List[str]]:
    nxt: Dict[Tuple[str, ...], set] = {}
    for p in FLOWS.values():
        for k in range(0, len(p)):
            nxt.setdefault(tuple(p[:k]), set()).add(p[k])
    return {p: sorted(v) for p, v in nxt.items() if len(v) > 1}
