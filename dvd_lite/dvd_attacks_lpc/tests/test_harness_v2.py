"""Harness v2/v3 (offline: the testbed commands are replaced by recorders)."""
import sys
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd_internal")]

import multi_mtd  # noqa: E402
from _ipt import expand  # noqa: E402
from tifs.attacks.success import achieved  # noqa: E402
from tifs.config import MECHS  # noqa: E402


class FakeIM:
    def __init__(self, decoy_s=1.4):
        self.state = {"decoy": False, "psk": "1234567890", "channel": 6}
        self.decoy_s = decoy_s

    def _start_decoy(self):
        time.sleep(self.decoy_s)

    def fc_stream_randomize(self):
        return {"rates": {}}


def make(monkeypatch, async_decoy, decoy_s=1.4):
    calls = []
    ok = types.SimpleNamespace(returncode=0, stdout="")
    monkeypatch.setattr(multi_mtd, "ns", lambda c, cmd, check=True: calls.extend((time.time(), x) for x in expand(cmd)) or ok)
    monkeypatch.setattr(multi_mtd, "sh", lambda cmd, check=False: calls.append((time.time(), cmd)) or ok)
    monkeypatch.setattr(multi_mtd, "InternalMTD", lambda: FakeIM(decoy_s))
    mm = multi_mtd.MultiMTD(in_flight=True, async_decoy=async_decoy)    # in flight: Wi-Fi mechanisms refused
    mm.cc_dev = "eth0"
    return mm, calls


def all_on():
    return [1.0] * len(MECHS)


def test_quarantine_and_rate_limit_applied_first(monkeypatch):
    mm, _ = make(monkeypatch, async_decoy=False, decoy_s=0.0)
    mm.step(all_on())
    order = [e["mech"] for e in mm.log if e["what"] != "refused"]
    assert order[:2] == ["src_quarantine", "rate_limit"]


def test_quarantine_in_force_quickly_even_with_decoy(monkeypatch):
    mm, calls = make(monkeypatch, async_decoy=True, decoy_s=1.4)
    t0 = time.time()
    try:
        mm.step(all_on())
        step_s = time.time() - t0
    finally:
        mm._decoy_thread.join(5)              # inside the test: the fakes must still be in place
    q = [t for t, c in calls if "TM_SRC_QUARANT" in c and c.endswith("-j DROP")]
    assert q and q[0] - t0 < 0.5
    assert step_s < 1.0                       # the decoy start no longer holds the step
    assert any(e["mech"] == "mav_decoy" and e["what"] == "move" for e in mm.log)


def test_sync_decoy_unchanged_for_effect_matrix(monkeypatch):
    mm, _ = make(monkeypatch, async_decoy=False, decoy_s=0.3)
    a = [0.0] * len(MECHS)
    a[MECHS.index("mav_decoy")] = 1.0
    t0 = time.time()
    mm.step(a)
    assert time.time() - t0 >= 0.3            # single-mechanism measurement: decoy ready before the attack starts


def test_returned_active_set_keeps_mechs_order(monkeypatch):
    mm, _ = make(monkeypatch, async_decoy=False, decoy_s=0.0)
    act = mm.step(all_on())
    assert list(act) == [m for m in MECHS if m in act]


def test_battery_spoof_v3_rule():
    log = {"msgs": 40}
    assert achieved("battery_spoof", log) is True                                     # v2: tool wrote messages
    assert achieved("battery_spoof", log, {"vehicle_changed": False, "forged_at_gcs": 0}) is False
    assert achieved("battery_spoof", log, {"vehicle_changed": False, "forged_at_gcs": 12}) is True
    assert achieved("battery_spoof", log, {"forged_at_gcs": 12}, deceived=True) is False


def test_link_flood_v3_rule_is_impact():
    log = {"msgs": 5000}
    assert achieved("link_flood", log) is True                                         # v2: tool sent messages
    assert achieved("link_flood", log, {"vehicle_changed": False, "c2_gap_attack_s": 1.005}) is False
    assert achieved("link_flood", log, {"vehicle_changed": False, "c2_gap_attack_s": 3.2}) is True


def test_ground_reference_spec():
    import measure_mtd_effect as mme
    assert mme.parse_spec("none:ground") == ("none", 1.0)
    assert mme.parse_spec("rate_limit@0.5") == ("rate_limit", 0.5)


def test_harness_modules_import():
    """every module the testbed scripts import must load (round 1 / 2 failed on a '%' in a format string)"""
    import importlib
    for m in ("tifs.probes", "tifs.scenario_runner", "verify_mechanisms", "measure_mtd_effect"):
        importlib.import_module(m)
    from tifs.probes import GCS_MON
    assert "forged_batt" in GCS_MON and "14550" in GCS_MON


def test_closed_loop_decides_during_benign_period():
    src = (ROOT / "mtd" / "closed_loop.py").read_text()
    assert "time.sleep(20)" not in src
    assert "t_attack = t0 + BENIGN_S" in src and "att.start()" in src
    assert '"t_in_force"' in src and "harness_version" in src
