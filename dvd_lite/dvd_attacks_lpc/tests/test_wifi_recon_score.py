"""§31 addendum 3: a Wi-Fi attacker's recon_scan is scored by the CC's ports on the Wi-Fi segment"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from tifs.attacks.success import RESULT  # noqa: E402
from tifs.config import CC_IP, CC_WIFI_IP, WIFI_SUBNET  # noqa: E402
from rescore_wifi_recon import rescore_row  # noqa: E402

rule = RESULT["recon_scan"][1]


def test_success_rule_both_segments():
    assert rule({"open_ports": {CC_IP: [5760]}})
    assert rule({"open_ports": {CC_WIFI_IP: [22, 5760]}})
    assert not rule({"open_ports": {CC_WIFI_IP: [], "192.168.13.14": []}})
    assert not rule({"open_ports": {}})
    assert rule({"open_ports": {"192.168.13.170": [22, 3000]}})          # keyed alias, as scenario_runner scores it
    assert not rule({"open_ports": {"192.168.13.200": [22]}})            # another host on the Wi-Fi


def _row(ports, env=f"-e ATT_RECON_NET={WIFI_SUBNET}", ach=False):
    return {"tech": "recon_scan", "mech": "none", "status": "ok", "achieved": ach, "achieved_first": ach,
            "attacker_recon_env": env, "attempts": [{"attacker_log": {"open_ports": ports}}]}


def test_rescore_wifi_row():
    r = _row({CC_WIFI_IP: [22, 5760]})
    assert rescore_row(r).startswith("changed") and r["achieved"] is True and r["achieved_first"] is True
    assert r["rescored_wifi_recon"]["achieved"] is False


def test_rescore_leaves_wired_and_unlogged_rows():
    r = _row({}, env="-e ATT_RECON_NET=10.0.0.0/24", ach=True)
    assert rescore_row(r) == "wired_not_touched" and r["achieved"] is True
    r = {"tech": "recon_scan", "mech": "none", "status": "ok", "achieved": False,
         "attacker_recon_env": f"-e ATT_RECON_NET={WIFI_SUBNET}"}
    assert rescore_row(r) == "no_attempt_log" and r["achieved"] is False
