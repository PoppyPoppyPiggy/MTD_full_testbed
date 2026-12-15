"""Executes one fixed scenario on the testbed, step by step (shared by step 02 collection and step 08 closed loop),
and the single definition of "a technique achieved its real effect" (also used by step 06).

Per step three records are kept apart:
  attacker_log   what the attacker's tool did and returned (attack_lib events)
  ground_truth   real FC state before / after every manipulation or impact step, read on the CC loopback;
                 deceived = the MAVLink decoy logged the attacker during the step (what it got was fake)
  (defender view is built later from the captures only - no label leaks into it)
Randomised per step: duration U(15,30) s, rate x U(0.5,1.5) (recon fixed), dwell U(5,20) s before the next step.
"""
import random
import time
from typing import Dict, List, Optional

from .config import CC_IP
from .probes import decoy_lines
from .scenarios import SCENARIOS
from .taxonomy import CHANGES_VEHICLE, DEFAULT_RATE, STAGE
from .testbed import fc_state, learned_endpoints, parse_events, run_attack, state_changed

# techniques whose effect is visible in the FC state that fc_state() reads (mode / armed / mission count)
STATE_VISIBLE = {"waypoint_inject", "mode_inject", "flight_termination"}


def step_achieved(tech: str, log: Dict, gt: Optional[Dict], deceived: bool = False) -> bool:
    """Did the technique produce its real effect?
    - mode / mission / arming changes: the FC state really changed (ground truth)
    - anything answered by the decoy: no (the attacker only got fake data / talked to a fake endpoint)
    - discovery / collection / credential: the tool returned real results
    - battery_spoof, link_flood (effect not in the FC state we read): the tool connected and ran without error"""
    if tech in STATE_VISIBLE and gt is not None and gt.get("vehicle_changed") is not None:
        return bool(gt["vehicle_changed"])
    if deceived:
        return False
    if tech == "mavlink_fingerprint":
        return (log.get("msg_types") or 0) > 0
    if tech == "recon_scan":
        return bool((log.get("open_ports") or {}).get(CC_IP))
    if tech == "cc_bruteforce":
        return bool(log.get("success"))
    if log.get("connected") is False or "error" in log:
        return False
    if tech == "param_extract":
        return (log.get("params") or 0) > 0 or bool(log.get("has_batt"))
    if tech == "mission_extract":
        return (log.get("items") or 0) > 0
    return bool(log.get("connected"))


def run_steps(scenario: str, rng: random.Random, steps_out: List[Dict], logs_out: List[str] = None) -> None:
    """Appends one record per step to steps_out as it finishes (so a concurrent reader sees progress)."""
    steps = SCENARIOS[scenario]["steps"]
    known: Dict = {}
    for i, tech in enumerate(steps):
        dur = rng.uniform(15, 30)
        rate = DEFAULT_RATE[tech] * (1.0 if tech == "recon_scan" else rng.uniform(0.5, 1.5))
        before = fc_state() if tech in CHANGES_VEHICLE else None
        d0 = decoy_lines()
        t_s = time.time()
        r = run_attack(tech, dur, rate, known, extra_env="-e ATT_WORDLIST=dvd")
        st = {"i": i, "technique": tech, "stage": STAGE[tech],
              "next_technique": steps[i + 1] if i + 1 < len(steps) else "END",
              "t_start": t_s, "t_end": time.time(), "dur_req": round(dur, 1), "rate": round(rate, 3),
              "rc": r.returncode, "attacker_endpoints": known, "attacker_log": parse_events(r.stdout)}
        if logs_out is not None:
            logs_out.append(r.stdout)
        gt = None
        if before is not None:
            after = fc_state()
            gt = {"fc_before": before, "fc_after": after, "vehicle_changed": state_changed(before, after)}
            st["ground_truth"] = gt
        st["deceived"] = decoy_lines() > d0
        st["achieved"] = step_achieved(tech, st["attacker_log"], gt, st["deceived"])
        if tech == "recon_scan":
            known = learned_endpoints(st["attacker_log"], known)
        if i < len(steps) - 1:
            st["dwell_after"] = round(rng.uniform(5, 20), 1)
        steps_out.append(st)
        if i < len(steps) - 1:
            time.sleep(st["dwell_after"])


def objective_reached(steps: List[Dict]) -> bool:
    """Ground truth: the scenario's final step achieved its real effect (step_achieved).  Older run files without
    the per-step 'achieved' field are re-evaluated from their attacker log and ground truth."""
    if not steps:
        return False
    last = steps[-1]
    if "achieved" in last:
        return bool(last["achieved"])
    return step_achieved(last["technique"], last.get("attacker_log", {}), last.get("ground_truth"),
                         bool(last.get("deceived", False)))
