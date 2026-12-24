"""Reading a run's meta.json: when the attack really started, every interval in which the attacker was active, and
whether the run can be used at all.

An A2 step record keeps the LAST attempt in t_start / t_end; earlier attempts and re-discovery scans are in
step["a2"].  Taking steps[0]["t_start"] as the attack start therefore counted the failed first attempts of a retried
first step as benign time.  Every reader goes through the functions below.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple


def first_attempt_start(step: Dict) -> float:
    """start of the step's first attempt (= t_start when it was not retried)"""
    earlier = (step.get("a2") or {}).get("attempts_before_last") or []
    return min([step["t_start"], *(a["t_start"] for a in earlier if a.get("t_start") is not None)])


def attack_start(meta: Dict) -> Optional[float]:
    """start of the first attempt of the first step; single-attack runs have no steps and record it directly"""
    steps = meta.get("steps") or []
    if steps and steps[0].get("t_start") is not None:
        return first_attempt_start(steps[0])
    return meta.get("t_attack_start")


def attack_end(meta: Dict) -> Optional[float]:
    """end of the last attempt or re-discovery scan: a scan that uses up the time budget of the final step ends after
    that step's t_end.  Single-attack runs record it directly."""
    ends = [x[2] for x in attack_intervals(meta.get("steps") or [])]
    return max(ends) if ends else meta.get("t_attack_end")


def attack_intervals(steps: List[Dict]) -> List[Tuple[str, float, float, int]]:
    """(technique, t_start, t_end, step index) of every attempt and every re-discovery scan, in time order"""
    out = []
    for s in steps:
        a2 = s.get("a2") or {}
        out += [(s["technique"], a["t_start"], a["t_end"], s["i"]) for a in a2.get("attempts_before_last") or []]
        out += [("recon_scan", d["rediscover"]["t_start"], d["rediscover"]["t_end"], s["i"])
                for d in a2.get("decisions") or [] if d.get("rediscover")]
        out.append((s["technique"], s["t_start"], s["t_end"], s["i"]))
    return sorted(out, key=lambda x: x[1])


def invalid_reasons(meta: Dict) -> List[str]:
    """why a closed-loop run says nothing about the defence (empty = valid).  A step that could not be run or scored leaves the
    vehicle unchanged, which would otherwise read as a successful defence."""
    why = []
    if not meta.get("objective_complete_run"):
        why.append("not every step was run")
    why += [k for k in ("error", "attacker_error") if k in meta]
    if meta.get("attacker_alive_at_end"):
        why.append("attacker still running at the end")
    if (meta.get("prepare") or {}).get("ok", True) is False:      # 2026-12-23: stages ok, heartbeat; flight = AUTO
        why.append("vehicle preparation failed")
    why += [f"step {s['i']} {s['technique']}: env_error" for s in meta.get("steps") or []
            if s.get("status") == "env_error"]
    why += [f"step {s['i']} {s['technique']}: env_error in a re-discovery scan" for s in meta.get("steps") or []
            if any((d.get("rediscover") or {}).get("status") == "env_error"
                   for d in (s.get("a2") or {}).get("decisions") or [])]
    if any(e.get("ended_early") for e in meta.get("capture_events") or []):
        why.append("live capture ended early")
    return why
