"""tifs/metrics/progress.py: equal-time attacker progress and what the attacker's knowledge was worth."""
from tifs.config import CC_IP, CC_WIFI_IP, MAV_PORT, WEB_PORT
from tifs.metrics.progress import attack_progress, endpoint_timeline, knowledge_validity

PATH = ["recon_scan", "mavlink_fingerprint", "mission_extract", "waypoint_inject"]


def step(i, t0, t1, ok, deceived=False, before=()):
    return {"i": i, "technique": PATH[i], "t_start": t0, "t_end": t1, "achieved": ok, "deceived": deceived,
            "seeker": {"attempts_before_last": list(before)}}


def meta(steps, T=100.0, **kw):
    return {"path": PATH, "window_s": T, "steps": steps, "attacker": {"t_start": 1000.0, **kw}}


def test_progress_is_area_under_depth():
    p = attack_progress(meta([step(0, 1000, 1020, True), step(1, 1030, 1060, True)]))
    # depth 1/4 for 40 s, 2/4 for 40 s
    assert p["progress"] == round((0.25 * 40 + 0.5 * 40) / 100, 4)
    assert p["depth"] == 0.5 and p["deepest_stage"] == "DISCOVERY"
    assert p["time_to_stage"] == {"RECON": 20.0, "DISCOVERY": 60.0, "COLLECT": None, "MANIP": None}


def test_earlier_is_more_progress_and_none_is_zero():
    fast = attack_progress(meta([step(0, 1000, 1010, True)]))["progress"]
    slow = attack_progress(meta([step(0, 1000, 1090, True)]))["progress"]
    assert fast > slow > 0
    assert attack_progress(meta([step(0, 1000, 1010, False)]))["progress"] == 0


def test_success_after_the_window_does_not_count():
    p = attack_progress(meta([step(0, 1000, 1020, True), step(1, 1080, 1105, True)]))
    assert p["depth"] == 0.25 and p["time_to_stage"]["DISCOVERY"] is None


def test_decoy_time_and_earlier_attempts_are_counted():
    before = [{"t_start": 1030, "t_end": 1040, "status": "ok", "achieved": False, "deceived": True}]
    p = attack_progress(meta([step(0, 1000, 1020, True, deceived=True), step(1, 1050, 1060, True, before=before)]))
    assert p["attempts"] == 3 and p["decoy_attempts"] == 1 and p["t_on_decoys_s"] == 10


ACTIONS = [{"t": 1010, "mech": "mav_port_hop", "what": "move", "port": 30000},
           {"t": 1020, "mech": "ip_shuffle", "what": "move", "service_ip": "10.13.0.150", "wifi_service_ip": "192.168.13.160"},
           {"t": 1025, "mech": "mav_decoy", "what": "move"},
           {"t": 1030, "mech": "ip_shuffle", "what": "overlap_end"},
           {"t": 1090, "mech": "mav_port_hop", "what": "off"}]


def test_timeline_follows_the_defenders_log():
    tl = endpoint_timeline(ACTIONS)
    assert [e["t"] for e in tl] == [0.0, 1010, 1020, 1090]
    assert tl[0]["endpoints"] == {"ip": CC_IP, "wifi_ip": None, "mavlink": MAV_PORT, "web": WEB_PORT}
    assert tl[2]["endpoints"] == {"ip": "10.13.0.150", "wifi_ip": "192.168.13.160", "mavlink": 30000, "web": WEB_PORT}
    assert tl[3]["endpoints"]["mavlink"] == MAV_PORT


def test_knowledge_is_right_until_the_move():
    m = meta([], t_end=1100.0, knowledge=[
        {"t": 1000, "mavlink": f"{CC_WIFI_IP}:{MAV_PORT}", "web": None},
        {"t": 1040, "mavlink": None, "web": None},
        {"t": 1060, "mavlink": "192.168.13.160:30000", "web": None}])
    m["mtd_actions"] = ACTIONS
    k = knowledge_validity(m)
    # known 0-40 and 60-100; right 0-10 and 60-90
    assert k["mavlink"] == {"share_known": 0.8, "share_right": 0.4}
    assert k["web"] == {"share_known": 0.0, "share_right": 0.0}


def test_defence_stays_on_while_the_attackers_clock_runs():
    """Campaign B, 2026-12-31: 482 s of measurement pauses in a run of 300 s; the wall-clock limit ended the MTD early"""
    from tifs.metrics.progress import overran
    t_end, pauses = 1320.0, [[1400.0, 200.0], [1700.0, 482.0]]
    assert not overran(1320.0 + 300, t_end, pauses)            # the old rule ended the defence here
    assert not overran(t_end + 482 + 299, t_end, pauses)
    assert overran(t_end + 482 + 300, t_end, pauses)
    assert overran(t_end + 300, t_end, ())                     # an attacker without pauses: unchanged
