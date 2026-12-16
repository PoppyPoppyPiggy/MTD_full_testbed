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
import subprocess
import time
from typing import Dict, List, Optional

from .attacks.success import STATE_VISIBLE, achieved  # noqa: F401  (STATE_VISIBLE re-exported)
from .config import HARNESS_V3
from .probes import decoy_lines, gcs_heartbeat_monitor, max_gap_since
from .scenarios import SCENARIOS
from .taxonomy import CHANGES_VEHICLE, DEFAULT_RATE, STAGE
from .testbed import fc_state, learned_endpoints, parse_events, run_attack, sh, state_changed


def step_achieved(tech: str, log: Dict, gt: Optional[Dict], deceived: bool = False) -> bool:
    """Did the technique produce its real effect?  (tifs/attacks/success.py: one definition, KeyError on a log
    that lacks the key its tool writes)"""
    return achieved(tech, log, gt, deceived)


def attack_status(rc, timed_out: bool, log: Dict) -> str:
    """ok | attack_timeout | tool_error (the tool ran and reported an error / non-zero exit) | env_error (the tool
    could not be started: docker exec failed before the tool wrote anything)"""
    if timed_out:
        return "attack_timeout"
    if rc not in (0, None) and not log:
        return "env_error"
    if rc not in (0, None) or "error" in log:
        return "tool_error"
    return "ok"


def run_steps(scenario, rng: random.Random, steps_out: List[Dict], logs_out: List[str] = None) -> None:
    """Appends one record per step to steps_out as it finishes (so a concurrent reader sees progress).
    scenario: a fixed scenario name (tifs/scenarios.py) or a technique sequence (tifs/flow_graph.py)."""
    steps = SCENARIOS[scenario]["steps"] if isinstance(scenario, str) else list(scenario)
    known: Dict = {}
    for i, tech in enumerate(steps):
        dur = rng.uniform(15, 30)
        rate = DEFAULT_RATE[tech] * (1.0 if tech == "recon_scan" else rng.uniform(0.5, 1.5))
        before = fc_state() if tech in CHANGES_VEHICLE else None
        mon, store = None, {}
        if HARNESS_V3 and tech in ("battery_spoof", "link_flood"):   # impact seen at the operator (GCS)
            mon = gcs_heartbeat_monitor(dur + 10, store)
        d0 = decoy_lines()
        t_s = time.time()
        timed_out = False
        try:
            r = run_attack(tech, dur, rate, known, extra_env="-e ATT_WORDLIST=dvd")
            rc, out = r.returncode, r.stdout
        except subprocess.TimeoutExpired as e:
            timed_out, rc = True, None
            out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
            sh("docker exec attacker pkill -f attack_lib.py", check=False)
        log = parse_events(out)
        if timed_out:
            log["timeout"] = True
        st = {"i": i, "technique": tech, "stage": STAGE[tech],
              "next_technique": steps[i + 1] if i + 1 < len(steps) else "END",
              "t_start": t_s, "t_end": time.time(), "elapsed_s": round(time.time() - t_s, 2),
              "dur_req": round(dur, 1), "rate": round(rate, 3),
              "rc": rc, "status": attack_status(rc, timed_out, {k: v for k, v in log.items() if k != "timeout"}),
              "attacker_endpoints": known, "attacker_log": log}
        if logs_out is not None:
            logs_out.append(out)
        gt = None
        if before is not None:
            after = fc_state()
            gt = {"fc_before": before, "fc_after": after, "vehicle_changed": state_changed(before, after)}
            if mon is not None:
                mon.join()
                if tech == "battery_spoof":
                    gt["forged_at_gcs"] = (store.get("gcs") or {}).get("forged_batt")
                else:
                    gt["c2_gap_attack_s"] = max_gap_since(store.get("gcs"), t_s)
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
