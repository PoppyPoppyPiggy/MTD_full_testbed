"""Executes one fixed scenario on the testbed, step by step (shared by step 02 collection and step 08 closed loop),
and the single definition of "a technique achieved its real effect" (also used by step 06).

Per step three records are kept apart:
  attacker_log   what the attacker's tool did and returned (attack_lib events)
  ground_truth   real FC state before / after every manipulation or impact step, read on the CC loopback;
                 deceived = the MAVLink decoy logged the attacker during the step (what it got was fake)
  (defender view is built later from the captures only - no label leaks into it)
Randomised per step: duration U(15,30) s, rate x U(0.5,1.5) (recon fixed), dwell U(5,20) s before the next step.
"""
import os
import random
import subprocess
import time
from typing import Dict, List, Optional

from .attacks.success import STATE_VISIBLE, HarnessError, achieved  # noqa: F401  (STATE_VISIBLE re-exported)
from .config import CC_IP, CC_WIFI_IP, HARNESS_V3, MAV_PORT, NET3, WEB_PORT
from .probes import decoy_lines, gcs_heartbeat_monitor, max_gap_since
from .scenarios import SCENARIOS
from .taxonomy import CHANGES_VEHICLE, DEFAULT_RATE, STAGE
from .testbed import fc_state, kill_attacks, learned_endpoints, parse_events, run_attack, sh, state_changed  # noqa
from .testbed import ATTACKER_PORT_RULE, unknown_mav_port  # noqa: E402


def step_achieved(tech: str, log: Dict, gt: Optional[Dict], deceived: bool = False) -> bool:
    """Did the technique produce its real effect?  (tifs/attacks/success.py: one definition, KeyError on a log
    that lacks the key its tool writes)"""
    return achieved(tech, log, gt, deceived)


def attack_status(rc, timed_out: bool, log: Dict) -> str:
    """ok | attack_timeout | tool_error (the tool ran and reported an error / non-zero exit) | env_error (the tool
    could not be started: docker exec failed before the tool wrote anything).  _one_step also sets env_error when the
    outcome could not be scored.  A run with an env_error step says nothing about the defence and is not valid."""
    if timed_out:
        return "attack_timeout"
    if rc not in (0, None) and not log:
        return "env_error"
    if rc not in (0, None) or "error" in log:
        return "tool_error"
    return "ok"


def learned_wifi_endpoints(log: Dict, known: Dict) -> Dict:
    """Wi-Fi attacker: the CC is 192.168.13.1; under harness-v3 ip_shuffle its services move to an alias in
    192.168.13.150-199 (allow-listed members keep the published address).  Same rule as learned_endpoints."""
    known = dict(known)
    # 2026-12-17: the published address last, so it wins when it serves the port. Before, scan order made the
    # attacker take the ip_shuffle alias (.150-.199) whenever one existed, although as an allow-listed member it
    # keeps reaching the published address; its later steps then failed when the alias moved ("No route to host"),
    # which credited ip_shuffle with blocking a member it exempts. TIFS_ATTACKER_ALIAS_FIRST=1 restores that order.
    hosts = list((log.get("open_ports") or {}).items())
    if os.environ.get("TIFS_ATTACKER_ALIAS_FIRST") != "1":
        hosts.sort(key=lambda hp: hp[0] == CC_WIFI_IP)
    for host, ports in hosts:
        if host != CC_WIFI_IP and not (host.startswith("192.168.13.") and 150 <= int(host.rsplit(".", 1)[1]) <= 199):
            continue
        if MAV_PORT in ports:
            known["ATT_ROUTER"] = f"tcp:{host}:{MAV_PORT}"
        elif ATTACKER_PORT_RULE:                       # 2026-12-17: hopped MAVLink port (see testbed.py)
            moved = unknown_mav_port(ports)
            if moved:
                known["ATT_ROUTER"] = f"tcp:{host}:{moved}"
        if WEB_PORT in ports:
            known["ATT_WEB"] = f"http://{host}:{WEB_PORT}/login"
    return known


A2_TIME_BUDGET_S = 600.0          # ATTACKER_PROFILES.md: no new attempt later than 600 s after the attack start
# a failed attempt whose tool could not reach / talk to its target: the endpoint may have moved -> re-discover first
_MOVED = ("refused", "no autopilot heartbeat", "no route", "timed out", "timeout", "unreachable", "reset by peer",
          "connected': false", '"connected": false', "connection")


def _looks_moved(st: Dict) -> bool:
    if st.get("status") == "attack_timeout":
        return True
    log = st.get("attacker_log") or {}
    if log.get("attempts") and log.get("unreachable") == log["attempts"]:      # cc_bruteforce: no HTTP answer at all
        return True
    txt = (str(log.get("error", "")) + " " + str(log.get("connected", ""))).lower()
    return str(log.get("connected")) == "False" or any(k in txt for k in _MOVED)


def run_steps(scenario, rng: random.Random, steps_out: List[Dict], logs_out: List[str] = None,
              wifi: Optional[Dict] = None, profile: str = "A1", retries: int = 2) -> None:
    """Appends one record per step to steps_out as it finishes (so a concurrent reader sees progress).
    scenario: a fixed scenario name (tifs/scenarios.py) or a technique sequence (tifs/flow_graph.py).
    wifi: attacker on the drone Wi-Fi ({"endpoints": wifi_attacker.endpoints(), "recon_env": "-e ATT_RECON_..."}):
    starts from the CC's Wi-Fi endpoints and scans the Wi-Fi segment.
    profile: A1 = one attempt per step (the scripted kill chain).  A2 (EVAL_CRITERIA §12, the simulator's
    TraceEnv._retry_ok): a step that did not achieve its effect is attempted again, up to `retries` times; when the
    tool could not reach its target (connection refused / no heartbeat / timeout: the endpoint may have moved) the
    attacker first re-runs its recon (the same full scan as step 0) and uses what it found at once; otherwise it
    retries directly.  No RETRY starts later than A2_TIME_BUDGET_S after the attack start (the first attempt of every
    step is always made, so each run contains the whole path).  The step record kept
    in steps_out is the LAST attempt; earlier attempts and every decision are in st["a2"].
    The per-step random draws (duration, rate, dwell) are taken in the same order as before, so A1 runs and the
    first attempt of A2 runs see the same values for the same seed (common random numbers across arms)."""
    steps = SCENARIOS[scenario]["steps"] if isinstance(scenario, str) else list(scenario)
    known: Dict = dict(wifi["endpoints"]) if wifi else wired_endpoints()
    t_attack0 = time.time()
    for i, tech in enumerate(steps):
        dur = rng.uniform(15, 30)
        rate = DEFAULT_RATE[tech] * (1.0 if tech == "recon_scan" else rng.uniform(0.5, 1.5))
        attempts, decisions = [], []
        for att in range(1 + (retries if profile == "A2" else 0)):
            st, known = _one_step(i, tech, steps, dur, rate, known, wifi, logs_out)
            if st["achieved"] or profile != "A2" or att == retries:
                break
            if st["status"] == "env_error":
                decisions.append({"attempt": att, "reason": "give_up:env_error"})
                break
            if time.time() - t_attack0 > A2_TIME_BUDGET_S:
                decisions.append({"attempt": att, "reason": "give_up:time_budget"})
                break
            attempts.append({k: st[k] for k in ("t_start", "t_end", "status", "achieved", "attacker_endpoints")
                             if k in st} | {"tool_result": {k: str(v)[:200] for k, v in st["attacker_log"].items()}})
            if tech != "recon_scan" and _looks_moved(st):
                r_st, known = _one_step(i, "recon_scan", steps, rng_free_recon_dur(dur), DEFAULT_RATE["recon_scan"],
                                        known, wifi, logs_out)
                decisions.append({"attempt": att, "reason": "retry:rediscover_moved_target", "t": time.time(),
                                  "rediscover": {k: r_st[k] for k in ("t_start", "t_end", "status", "achieved")},
                                  "found": {k: v for k, v in known.items() if k in ("ATT_ROUTER", "ATT_WEB")}})
                if time.time() - t_attack0 > A2_TIME_BUDGET_S:       # the re-scan itself used up the time
                    attempts.pop()                                   # st stays the last attempt
                    decisions.append({"attempt": att, "reason": "give_up:time_budget"})
                    break
            else:
                decisions.append({"attempt": att, "reason": "retry:stopped", "t": time.time()})
        if profile == "A2":
            st["a2"] = {"attempts_before_last": attempts, "decisions": decisions, "n_attempts": len(attempts) + 1}
        if i < len(steps) - 1:
            st["dwell_after"] = round(rng.uniform(5, 20), 1)
        steps_out.append(st)
        if i < len(steps) - 1:
            time.sleep(st["dwell_after"])


def wired_endpoints() -> Dict:
    """what the wired attacker targets before its recon: the published addresses of THIS stack (attack_lib.py's
    own defaults are stack 0's)"""
    return {"ATT_ROUTER": f"tcp:{CC_IP}:{MAV_PORT}", "ATT_WEB": f"http://{CC_IP}:{WEB_PORT}/login"}


def wired_recon_env() -> str:
    return f"-e ATT_RECON_NET={NET3}.0/24 -e ATT_RECON_HOSTS={NET3}.2-5 -e ATT_SCAN_HOST={CC_IP}"


def rng_free_recon_dur(dur: float) -> float:
    """Duration requested for an A2 re-discovery scan: the step's own drawn duration (no extra random draw, so the
    common random numbers of later steps stay aligned across arms).  The full scan runs to completion regardless."""
    return dur


def _one_step(i, tech, steps, dur, rate, known, wifi, logs_out):
    """One attempt of one technique; returns (record, updated endpoint knowledge)."""
    before = fc_state() if tech in CHANGES_VEHICLE else None
    mon, store = None, {}
    if HARNESS_V3 and tech in ("battery_spoof", "link_flood"):   # impact seen at the operator (GCS)
        mon = gcs_heartbeat_monitor(dur + 10, store)
    d0 = decoy_lines()
    t_s = time.time()
    timed_out = False
    try:
        env = "-e ATT_WORDLIST=dvd"
        if tech == "recon_scan":
            env += " " + (wifi["recon_env"] if wifi else wired_recon_env())
        r = run_attack(tech, dur, rate, known, extra_env=env)
        rc, out = r.returncode, r.stdout
    except subprocess.TimeoutExpired as e:
        timed_out, rc = True, None
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        kill_attacks()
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
    gt, unscorable = None, None
    if before is not None:
        after = fc_state()
        gt = {"fc_before": before, "fc_after": after, "vehicle_changed": state_changed(before, after)}
        if mon is not None:
            mon.join()
            if tech == "battery_spoof":
                gt["forged_at_gcs"] = (store.get("gcs") or {}).get("forged_batt")
                seen = gt["forged_at_gcs"]
            else:
                gt["c2_gap_attack_s"] = seen = max_gap_since(store.get("gcs"), t_s)
            if seen is None:                   # never fall back to "the tool sent messages"
                unscorable = f"GCS monitor returned no record: {(store.get('gcs') or {}).get('error', '')[-120:]}"
        st["ground_truth"] = gt
    st["deceived"] = decoy_lines() > d0
    try:
        st["achieved"] = step_achieved(tech, log, gt, st["deceived"])
    except (KeyError, HarnessError) as e:
        unscorable = repr(e)
    if unscorable:
        st.update(achieved=False, status="env_error", score_error=unscorable)
    if tech == "recon_scan":
        known = (learned_wifi_endpoints if wifi else learned_endpoints)(st["attacker_log"], known)
    return st, known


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
