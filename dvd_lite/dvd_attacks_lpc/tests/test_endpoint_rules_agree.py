"""§37b regression: the wired (tifs.testbed.learned_endpoints) and Wi-Fi (scenario_runner.learned_wifi_endpoints with
tools/endpoint_rule_fix installed) endpoint rules must pick the same MAVLink and web endpoints for the same recon log
on the CC's address.  Before the fix the Wi-Fi rule ignored the fingerprint and took the lowest unknown high port."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

from tifs.config import CC_WIFI_IP, MAV_PORT, WEB_PORT  # noqa: E402
from tifs.testbed import learned_endpoints  # noqa: E402
import endpoint_rule_fix  # noqa: E402

sr = endpoint_rule_fix.install()
H = CC_WIFI_IP
K0 = {"ATT_ROUTER": f"tcp:{H}:{MAV_PORT}", "ATT_WEB": f"http://{H}:{WEB_PORT}/login"}

CASES = [
    # §37 case: web hop port below the MAVLink hop port, both fingerprinted
    {"open_ports": {H: [22, 554, 28444, 30921]}, "mavlink_ports": {H: [30921]}, "http_ports": {H: [28444]}},
    # web hop port above the MAVLink hop port
    {"open_ports": {H: [22, 554, 30921, 41000]}, "mavlink_ports": {H: [30921]}, "http_ports": {H: [41000]}},
    # published ports, decoy present
    {"open_ports": {H: [22, 554, 3000, 5760, 5770]}, "mavlink_ports": {H: [5760]}, "http_ports": {H: [3000]}},
    # MAVLink hop only, no fingerprint data (non-fingerprinting attacker): lowest unknown high port in both rules
    {"open_ports": {H: [22, 554, 3000, 30921]}},
    # nothing found: the last known endpoints are kept
    {"open_ports": {H: []}},
]


@pytest.mark.parametrize("log", CASES)
def test_wifi_rule_matches_wired_rule(log):
    wired = learned_endpoints(log, K0, net="192.168.13", skip=("192.168.13.200",))
    wifi = sr.learned_wifi_endpoints(log, K0)
    assert wifi["ATT_ROUTER"] == wired["ATT_ROUTER"]
    assert wifi["ATT_WEB"] == wired["ATT_WEB"]


def test_s37_case_takes_the_fingerprinted_port():
    wifi = sr.learned_wifi_endpoints(CASES[0], K0)
    assert wifi["ATT_ROUTER"] == f"tcp:{H}:30921"
    assert wifi["ATT_WEB"] == f"http://{H}:28444/login"
    # the unpatched rule is the §37 harness error
    assert sr._orig_learned_wifi_endpoints(CASES[0], K0)["ATT_ROUTER"] == f"tcp:{H}:28444"
