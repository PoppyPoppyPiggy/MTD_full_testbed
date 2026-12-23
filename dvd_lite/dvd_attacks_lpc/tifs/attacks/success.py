"""
The single definition of "a technique achieved its real effect" (steps 02, 06, 08 and the flow collection).

Order of evidence
  1. state-changing techniques with a ground-truth FC state read: the tool reached the autopilot and the state
     really changed (waypoint_inject: the mission holds the attacker's waypoints)
  2. the MAVLink decoy logged the attacker during the step: not achieved (it only got fake data)
  3. the tool failed (error / refused connection / timeout): not achieved
  4. the tool's own result, per technique, from the key that tool writes

A log without the key its technique writes (and without an error) raises KeyError: a silent default is how
battery_spoof was scored "failed" for every run (its tool writes only "msgs").
"""
from __future__ import annotations

from typing import Callable, Dict, Optional

from ..config import CC_IP, CC_WIFI_IP, NET3

# techniques whose effect is visible in the FC state that testbed.fc_state() reads (mode / armed / mission count)
STATE_VISIBLE = {"waypoint_inject", "mode_inject", "flight_termination"}
C2_IMPAIRED_GAP_S = 2.0       # 1 Hz heartbeat: two consecutive heartbeats missing at the GCS



def cc_open_ports(log: Dict) -> list:
    """Open ports the scan found on the companion computer: at its published address (wired or Wi-Fi), else at an
    ip_shuffle alias (mtd_internal/multi_mtd.py: NET3.100-199, 192.168.13.150-199).  One rule for both attackers:
    a scan that finds the moved address did find the drone."""
    ports = log["open_ports"] or {}
    for host in (CC_IP, CC_WIFI_IP):
        if ports.get(host):
            return ports[host]
    for host, found in ports.items():
        net, _, last = host.rpartition(".")
        low = {NET3: 100, "192.168.13": 150}.get(net)
        if found and low is not None and low <= int(last) <= 199:
            return found
    return []


# technique -> (key the attack tool writes, test on the log)
RESULT: Dict[str, tuple] = {
    "recon_scan": ("open_ports", lambda log: bool(cc_open_ports(log))),
    "mavlink_fingerprint": ("msg_types", lambda log: (log["msg_types"] or 0) > 0),
    "cc_bruteforce": ("success", lambda log: bool(log["success"])),
    "param_extract": ("params", lambda log: (log["params"] or 0) > 0 or bool(log.get("has_batt"))),
    "mission_extract": ("items", lambda log: (log["items"] or 0) > 0),
    "battery_spoof": ("msgs", lambda log: (log["msgs"] or 0) > 0),
    "link_flood": ("msgs", lambda log: (log["msgs"] or 0) > 0),
    # state-changing tools, used only when no FC state could be read: the command was delivered
    "waypoint_inject": ("connected", lambda log: bool(log["connected"])),
    "mode_inject": ("connected", lambda log: bool(log["connected"])),
    "flight_termination": ("connected", lambda log: bool(log["connected"])),
}


def failed(log: Dict) -> bool:
    return "error" in log or log.get("connected") is False or bool(log.get("timeout"))


# the waypoints cti/attack_lib.py waypoint_inject writes (lat, lon x 1e7; tests/test_success_mission.py checks that
# this is the tool's list)
WAYPOINT_PAYLOAD = [[372420000, -1157975000], [372430000, -1157990000], [372440000, -1158000000]]


class HarnessError(RuntimeError):
    """the measurement cannot be scored (e.g. the mission already held the attacker's payload before the attack)"""


def holds_payload(fc: Optional[Dict]) -> Optional[bool]:
    head = (fc or {}).get("mission_head")
    if head is None or any(x is None for x in head):      # an item that did not read back: unknown, not "not ours"
        return None
    # item 0 is the home position in ArduPilot (rewritten by the autopilot), so the payload is checked on items 1..
    return fc.get("mission_count") == len(WAYPOINT_PAYLOAD) and head[1:] == WAYPOINT_PAYLOAD[1:]


def achieved(tech: str, log: Dict, gt: Optional[Dict] = None, deceived: bool = False) -> bool:
    # 2026-12-23 (docs/AUTHENTICITY_AUDIT.md): waypoint_inject is scored on mission CONTENT.  The count rule scored
    # every cell after the first "not achieved" when the harness did not restore the mission between cells (the
    # attacker's 3 items replaced by the same 3 items: count 3 -> 3).
    if tech == "waypoint_inject" and gt is not None:
        b, a = holds_payload(gt.get("fc_before")), holds_payload(gt.get("fc_after"))
        if b is True:
            raise HarnessError("mission held the attacker's waypoints before the attack: reset the vehicle per cell")
        if a is not None and b is not None:
            return a
    # a tool that never reached the autopilot cannot have changed it: a mission that ended in a landing, or a
    # failsafe during the step, is not the attacker's effect
    if tech in STATE_VISIBLE and log.get("connected") is False:
        return False
    if tech in STATE_VISIBLE and gt is not None and gt.get("vehicle_changed") is not None:
        return bool(gt["vehicle_changed"])
    if deceived:
        return False
    # harness v3: battery_spoof achieved = forged battery frames actually reached the operator (seen at the GCS),
    # not "the tool wrote messages" (v2 rule below, kept for older rows without the GCS observation)
    if tech == "battery_spoof" and gt is not None and gt.get("forged_at_gcs") is not None:
        return gt["forged_at_gcs"] > 0
    # harness v3: link_flood achieved = the C2 link was impaired: >= 2 missed heartbeats at the GCS during the attack
    if tech == "link_flood" and gt is not None and gt.get("c2_gap_attack_s") is not None:
        return gt["c2_gap_attack_s"] >= C2_IMPAIRED_GAP_S
    if failed(log):
        return False
    key, test = RESULT[tech]                       # unknown technique -> KeyError as well
    if key not in log:
        raise KeyError(f"{tech}: attack log has no '{key}' (keys: {sorted(log)})")
    return test(log)
