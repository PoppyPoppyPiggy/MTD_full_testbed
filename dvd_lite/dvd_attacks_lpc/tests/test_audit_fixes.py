"""Fixes of docs/AUTHENTICITY_AUDIT.md (2026-12-23): mission-content scoring, link_flood on the C2 gap, no silent
KeyError -> not achieved, fresh vehicle per state-changing cell, corrected effect file."""
import ast
import json
import re
import sys
from pathlib import Path

import pytest

LPC = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(LPC), str(LPC / "tools")]

from tifs.attacks.success import WAYPOINT_PAYLOAD, HarnessError, achieved  # noqa: E402

LOG = {"connected": True, "items_sent": 3, "ack": 0}
ORIG = {"mode": 3, "armed": True, "mission_count": 60, "mission_head": [[1, 2], [3, 4], [5, 6]]}
INJ = {"mode": 3, "armed": True, "mission_count": 3, "mission_head": [[9, 9]] + WAYPOINT_PAYLOAD[1:]}  # item 0 = home


def gt(b, a):
    return {"fc_before": b, "fc_after": a, "vehicle_changed": b != a}


def test_payload_is_the_tools_waypoints():
    src = (LPC / "cti" / "attack_lib.py").read_text()
    m = re.search(r"def waypoint_inject.*?wps = (\[.*?\])\n", src, re.S)
    wps = ast.literal_eval(m.group(1))
    assert [[int(round(la * 1e7)), int(round(lo * 1e7))] for la, lo, _ in wps] == WAYPOINT_PAYLOAD


def test_injected_mission_is_achieved():
    assert achieved("waypoint_inject", LOG, gt(ORIG, INJ)) is True


def test_untouched_mission_is_not_achieved():
    assert achieved("waypoint_inject", LOG, gt(ORIG, ORIG)) is False


def test_unreset_mission_raises():
    # the bug: the previous cell's injected mission still in place -> count 3 -> 3 used to score "not achieved"
    with pytest.raises(HarnessError):
        achieved("waypoint_inject", LOG, gt(INJ, INJ))


def test_old_rows_without_head_keep_the_old_rule():
    b, a = dict(ORIG, mission_head=None), dict(INJ, mission_head=None)
    assert achieved("waypoint_inject", LOG, gt(b, a)) is True


def test_link_flood_scored_on_c2_gap():
    log = {"connected": True, "msgs": 500}
    assert achieved("link_flood", log, {"c2_gap_attack_s": 1.0}) is False
    assert achieved("link_flood", log, {"c2_gap_attack_s": 2.5}) is True


def test_no_silent_keyerror_default():
    for f in ("mtd_internal/measure_wifi_path.py", "mtd_internal/measure_flight_cell.py"):
        src = (LPC / f).read_text()
        assert not re.search(r"except KeyError:\s*\n\s*row\[\"achieved\"\] = False", src), f
    assert "ach = False" not in (LPC / "mtd_internal/measure_timing.py").read_text()


def test_fresh_vehicle_per_state_changing_cell():
    src = (LPC / "mtd_internal/measure_wifi_path.py").read_text()
    assert "t in CHANGES_VEHICLE" in src


def test_corrected_effect_file_replaces_cells():
    import effect_corrected as ec
    old = {"rows": [{"mech": "none", "tech": "waypoint_inject", "achieved": True},
                    {"mech": "rate_limit", "tech": "waypoint_inject", "achieved": False},
                    {"mech": "mav_port_hop", "tech": "waypoint_inject", "achieved": False},
                    {"mech": "rate_limit", "tech": "mode_inject", "achieved": False}]}
    new = [{"mech": "none", "tech": "waypoint_inject", "achieved": True},
           {"mech": "rate_limit@1.0", "tech": "waypoint_inject", "achieved": True}]
    res, gone = ec.build(old, [new])
    keys = {(r["mech"], r["tech"], r["achieved"]) for r in res["rows"]}
    assert ("rate_limit", "waypoint_inject", False) not in keys
    assert ("rate_limit@1.0", "waypoint_inject", True) in keys
    assert ("mav_port_hop", "waypoint_inject", False) in keys            # not re-measured: kept, listed
    assert ["mav_port_hop", "waypoint_inject"] in res["corrected"]["not_remeasured"]
    assert ("rate_limit", "mode_inject", False) in keys
    assert len(gone) == 2


def test_open_outage_counts_to_monitor_end():
    from tifs.probes import max_gap_since
    # heartbeats every 1 s until t=105, flood from t=100, monitor ends at t=130: the open outage is 25 s
    res = {"gaps": [(float(s), 1.0) for s in range(90, 105)], "last": 105.0, "t_start": 90.0, "t_end": 130.0}
    assert max_gap_since(res, 100.0) == 25.0
    assert max_gap_since({"gaps": [(101.0, 2.0)]}, 100.0) == 2.0          # old records: unchanged
    assert max_gap_since({"gaps": [], "last": None, "t_start": 90.0, "t_end": 130.0}, 100.0) == 30.0


def test_unread_mission_item_is_unknown():
    from tifs.attacks import success as s
    fc = {"mission_count": 3, "mission_head": [[0, 0], None, s.WAYPOINT_PAYLOAD[2]]}
    assert s.holds_payload(fc) is None


def test_failed_preparation_makes_runs_invalid():
    """closed loop: tests/test_harness_failures.py checks the behaviour of closed_loop.invalid_reasons"""
    assert 'log["ok"]' in (LPC / "tifs/testbed.py").read_text()
    assert "vehicle preparation failed" in (LPC / "mtd_internal/measure_flight_cell.py").read_text()
