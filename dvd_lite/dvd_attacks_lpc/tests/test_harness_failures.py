"""A failure of the harness or of a tool must never read as a successful defence (or a successful attack).
Offline: the testbed commands are replaced by stubs."""
import json
import random
import shlex
import subprocess
import sys
import types
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd_internal"), str(ROOT / "mtd"), str(ROOT / "cti")]

import dvd_internal_mtd  # noqa: E402
import multi_mtd  # noqa: E402
from tifs import probes, scenario_runner as sr, testbed  # noqa: E402
from tifs.attacks.success import achieved  # noqa: E402
from tifs.config import CC_IP, MECHS  # noqa: E402
from tifs.run_record import attack_end, attack_intervals, attack_start, invalid_reasons  # noqa: E402


# --------------------------------------------------------------------------------- success definition
def test_state_change_without_a_connection_is_not_the_attack():
    before, after = {"mode": 3, "armed": True}, {"mode": 9, "armed": False}
    gt = {"fc_before": before, "fc_after": after, "vehicle_changed": True}
    refused = {"connected": False, "error": "Connection refused"}
    assert achieved("mode_inject", refused, gt) is False
    assert achieved("mode_inject", {"connected": True}, gt) is True


@pytest.mark.parametrize("host,found", [(CC_IP, True), ("10.13.0.150", True), ("192.168.13.1", True),
                                        ("192.168.13.160", True), ("10.13.0.4", False), ("192.168.13.14", False)])
def test_recon_counts_the_drone_wherever_it_moved(host, found):
    assert achieved("recon_scan", {"open_ports": {host: [5760]}}) is found


def test_heartbeat_gap_that_spans_the_switch_on_counts():
    assert probes.max_gap_since({"gaps": [(98.6, 1.0), (99.6, 6.4), (106.0, 1.0)]}, 100.0) == 6.4
    assert probes.max_gap_since({"gaps": [(90.0, 8.0), (98.0, 1.0)]}, 100.0) is None      # over before t0


# --------------------------------------------------------------------------------- captures
def test_dead_tcpdump_is_an_error(monkeypatch, tmp_path):
    real = subprocess.Popen
    monkeypatch.setattr(testbed, "bridge_iface", lambda: "br0")
    monkeypatch.setattr(testbed, "cc_pid", lambda: "1")
    monkeypatch.setattr(testbed.time, "sleep", lambda s: None)
    started = []

    def popen(cmd, **kw):                       # the bridge capture dies at once, the Wi-Fi capture runs
        started.append(real(["false"] if cmd[0] == "tcpdump" else ["sleep", "30"], **kw))
        if cmd[0] == "tcpdump":
            started[-1].wait()
        return started[-1]
    monkeypatch.setattr(testbed.subprocess, "Popen", popen)
    with pytest.raises(RuntimeError, match="br"):
        testbed.start_captures(tmp_path)
    assert all(p.poll() is not None for p in started)


# --------------------------------------------------------------------------------- scenario runner
class Clock:
    def __init__(self, monkeypatch):
        self.t = 0.0
        monkeypatch.setattr(sr.time, "time", lambda: self.t)
        monkeypatch.setattr(sr.time, "sleep", lambda s: setattr(self, "t", self.t + s))


def step(tech, i, t0, t1, ok, log=None):
    return {"i": i, "technique": tech, "t_start": t0, "t_end": t1, "status": "ok", "achieved": ok,
            "attacker_log": log or {}}


def test_attack_starts_with_the_first_attempt(monkeypatch):
    clk, n = Clock(monkeypatch), []

    def one(i, tech, steps, dur, rate, known, wifi, logs):
        t0, clk.t = clk.t, clk.t + 200
        n.append(tech)
        return step(tech, i, t0, clk.t, len(n) > 1), known
    monkeypatch.setattr(sr, "_one_step", one)
    out = []
    sr.run_steps(["recon_scan", "mode_inject"], random.Random(0), out, profile="A2")
    meta = {"steps": out, "t_attack_start": out[0]["t_start"]}
    assert out[0]["t_start"] == 200 and attack_start(meta) == 0
    iv = attack_intervals(out)
    assert [x[0] for x in iv] == ["recon_scan", "recon_scan", "mode_inject"] and iv[0][1:3] == (0.0, 200.0)


def test_no_retry_after_a_rescan_that_used_up_the_time(monkeypatch):
    clk, calls = Clock(monkeypatch), []

    def one(i, tech, steps, dur, rate, known, wifi, logs):
        t0, clk.t = clk.t, clk.t + (500 if tech == "mode_inject" else 150)
        calls.append((tech, t0))
        return step(tech, i, t0, clk.t, False, {"error": "Connection refused"}), known
    monkeypatch.setattr(sr, "_one_step", one)
    out = []
    sr.run_steps(["mode_inject"], random.Random(0), out, profile="A2")
    assert [c[0] for c in calls] == ["mode_inject", "recon_scan"]
    assert attack_end({"steps": out, "t_attack_end": out[-1]["t_end"]}) == 650       # the scan is attack time too
    assert out[0]["a2"]["n_attempts"] == 1 and out[0]["a2"]["decisions"][-1]["reason"] == "give_up:time_budget"


def test_unreachable_web_login_looks_moved():
    log = {"attempts": 20, "success": False}
    assert sr._looks_moved({"status": "ok", "attacker_log": dict(log, unreachable=20)})
    assert not sr._looks_moved({"status": "ok", "attacker_log": dict(log, unreachable=3)})     # reached, wrong password
    assert not sr._looks_moved({"status": "ok", "attacker_log": log})                         # old log


def _run_one(monkeypatch, tech, stdout, rc=0, fc=None):
    monkeypatch.setattr(sr, "decoy_lines", lambda: 0)
    monkeypatch.setattr(sr, "fc_state", lambda: fc or {"mode": 3, "armed": True, "mission_count": 60})
    monkeypatch.setattr(sr, "run_attack", lambda *a, **k: types.SimpleNamespace(returncode=rc, stdout=stdout))
    return sr._one_step(0, tech, [tech], 1.0, 1.0, {}, None, None)[0]


def test_step_that_cannot_be_scored_is_an_environment_error(monkeypatch):
    st = _run_one(monkeypatch, "param_extract", "", rc=1)
    assert st["status"] == "env_error" and st["achieved"] is False and "KeyError" in st["score_error"]


def test_failed_gcs_monitor_is_not_replaced_by_messages_sent(monkeypatch):
    monkeypatch.setattr(sr, "HARNESS_V3", True)

    def monitor(window, store):
        store["gcs"] = {"error": "sniff failed"}
        return types.SimpleNamespace(join=lambda: None)
    monkeypatch.setattr(sr, "gcs_heartbeat_monitor", monitor)
    st = _run_one(monkeypatch, "link_flood", json.dumps({"t": 0, "attack": "x", "event": "end", "msgs": 500}))
    assert st["status"] == "env_error" and "GCS monitor" in st["score_error"]


# --------------------------------------------------------------------------------- attack tool
def _mav_stub(monkeypatch, requests):
    import attack_lib
    out, sent = [], []
    msgs = [types.SimpleNamespace(get_type=lambda: "MISSION_REQUEST", seq=q) if isinstance(q, int) else
            types.SimpleNamespace(get_type=lambda: "MISSION_ACK", type=0) for q in requests]
    m = types.SimpleNamespace(target_system=1, target_component=1, recv_match=lambda **k: msgs.pop(0) if msgs else None)
    m.mav = types.SimpleNamespace(mission_count_send=lambda *a: None,
                                  mission_item_int_send=lambda s, c, seq, *a: sent.append(seq))
    link = types.SimpleNamespace(MAV_FRAME_GLOBAL_RELATIVE_ALT_INT=6, MAV_CMD_NAV_WAYPOINT=16)
    monkeypatch.setattr(attack_lib, "mav", lambda a: (m, types.SimpleNamespace(mavlink=link)))
    monkeypatch.setattr(attack_lib, "emit", lambda a, ev, **k: out.append((ev, k)))
    return attack_lib, out, sent


def test_waypoint_upload_survives_repeated_requests(monkeypatch):
    lib, out, sent = _mav_stub(monkeypatch, [0, 0, 1, 7, 2, "ack"])
    lib.waypoint_inject("waypoint_inject", 5, 1.0)
    assert sent == [0, 0, 1, 2]                       # item 2 is sent although item 0 was asked for twice
    assert out[-1] == ("end", {"items_sent": 3, "items_resent": 1, "ack": 0})


def test_failed_nmap_is_a_tool_error(monkeypatch):
    import attack_lib
    monkeypatch.setattr(attack_lib, "emit", lambda *a, **k: None)
    monkeypatch.setattr(attack_lib.subprocess, "run",
                        lambda *a, **k: types.SimpleNamespace(returncode=1, stdout="", stderr="no interface"))
    with pytest.raises(RuntimeError, match="no interface"):
        attack_lib.recon_scan("recon_scan", 1, 1.0)


# --------------------------------------------------------------------------------- MTD actuators
def test_stream_rate_script_survives_the_shell(monkeypatch):
    seen = []
    monkeypatch.setattr(dvd_internal_mtd, "sh", lambda cmd, **k: seen.append(cmd) or
                        types.SimpleNamespace(returncode=0, stdout="6\n", stderr=""))
    r = dvd_internal_mtd.InternalMTD().fc_stream_randomize(seed=1)
    script = shlex.split(seen[0])[-1]
    compile(script, "fc_stream", "exec")
    ns = {}
    exec([ln for ln in script.splitlines() if ln.startswith("rates=")][0], ns)
    assert ns["rates"] == r["rates"] and r["ok"] and r["acked"] == 6


class FailingIM:
    def __init__(self):
        self.state = {"decoy": False, "psk": dvd_internal_mtd.PSK_DEFAULT, "channel": dvd_internal_mtd.CHANNEL_DEFAULT}
        self.restored = []

    def _start_decoy(self):
        raise RuntimeError("decoy is not listening")

    def fc_stream_randomize(self):
        return {"rates": {"SR0_POSITION": 3}, "acked": 0, "ok": False}

    def wifi_psk_rotate(self, psk, force=False):
        self.restored.append(psk)


def _mtd(monkeypatch, async_decoy, conf=""):
    calls = []
    ok = types.SimpleNamespace(returncode=0, stdout="")
    monkeypatch.setattr(multi_mtd, "ns", lambda c, cmd, check=True: calls.append(cmd) or ok)
    monkeypatch.setattr(multi_mtd, "sh", lambda cmd, check=False: types.SimpleNamespace(
        returncode=0, stdout=conf if "hostapd.conf" in cmd else ""))
    monkeypatch.setattr(multi_mtd, "InternalMTD", FailingIM)
    return multi_mtd.MultiMTD(in_flight=True, async_decoy=async_decoy), calls


@pytest.mark.parametrize("async_decoy", [False, True])
def test_mechanism_that_failed_to_start_is_not_active(monkeypatch, async_decoy):
    mm, calls = _mtd(monkeypatch, async_decoy)
    a = np.zeros(len(MECHS))
    a[[MECHS.index("mav_decoy"), MECHS.index("fc_stream_div")]] = 1.0
    mm.step(a)
    if mm._decoy_thread:
        mm._decoy_thread.join(5)
    assert mm.step(a) == {}
    assert {e["mech"] for e in mm.log if e["what"] == "failed"} == {"mav_decoy", "fc_stream_div"}
    assert not any("REDIRECT" in c for c in calls)            # nothing redirected to a dead port


def test_new_object_restores_a_password_left_by_a_crash(monkeypatch):
    mm, _ = _mtd(monkeypatch, False, conf="wpa_passphrase=leftover\nchannel=6\n")
    mm.revert_all()
    assert mm.im.restored == [dvd_internal_mtd.PSK_DEFAULT]


def test_effect_cell_that_cannot_be_scored_is_kept_out(monkeypatch):
    import measure_mtd_effect as mme
    assert mme.score("recon_scan", {}, None, False, "env_error") == (None, "env_error")
    assert mme.score("recon_scan", {"open_ports": {}}, None, False, "ok") == (False, "ok")


def test_rescoring_marks_an_unscorable_row_for_remeasurement(monkeypatch, tmp_path):
    import measure_mtd_effect as mme
    f = tmp_path / "m.json"
    f.write_text(json.dumps({"rows": [{"mech": "none", "tech": "recon_scan", "attacker_log": {}, "status": "ok",
                                       "achieved": False}]}))
    monkeypatch.setattr(sys, "argv", ["x", "--rescore", "--out", str(f)])
    mme.main()
    r = json.loads(f.read_text())["rows"][0]
    assert (r["achieved"], r["status"], r["achieved_recorded"], r["status_recorded"]) == (None, "env_error", False, "ok")


def test_costs_are_measured_over_whole_move_periods():
    import measure_mtd_resources as mmr
    assert mmr.hold_s("rate_limit", 0.5, 60) == 60                        # static: the window
    assert [mmr.hold_s("ip_shuffle", lv, 60) for lv in (0.5, 0.75, 1.0)] == [240, 140, 60]


def test_crashed_countermove_trials_are_not_defence_wins():
    import measure_countermoves as mc
    def decoy(rc, verdict):
        return {"kind": "decoy", "mech_on": True, "rc": rc, "log": {"verdict": verdict} if verdict else {},
                "verdict": verdict, "t_decide_s": 1.0, "bypass": False, "t_bypass_s": None}
    s = mc.summarize([decoy(0, "decoy")] * 15 + [decoy(1, None)] * 5)
    assert s["mav_decoy"]["p_detect"]["p"] == 1.0 and s["mav_decoy"]["p_detect"]["n"] == 15
    assert s["unscored"]["decoy"] == 5


# --------------------------------------------------------------------------------- closed loop
def good_run():
    return {"objective_complete_run": True, "attacker_alive_at_end": False, "prepare": {"ok": True},
            "capture_events": [], "steps": [{"i": 0, "technique": "mode_inject", "status": "ok"}]}


@pytest.mark.parametrize("change", [{"prepare": {"ok": False}}, {"error": "x"}, {"attacker_error": "x"},
                                    {"objective_complete_run": False}, {"attacker_alive_at_end": True},
                                    {"steps": [{"i": 0, "technique": "mode_inject", "status": "env_error"}]},
                                    {"capture_events": [{"capture": "br", "ended_early": True}]}])
def test_run_that_says_nothing_about_the_defence_is_invalid(change):
    import closed_loop as cl
    assert cl.invalid_reasons(good_run()) == []
    assert len(cl.invalid_reasons({**good_run(), **change})) == 1


def test_failed_rescan_makes_the_run_invalid():
    run = good_run()
    run["steps"][0]["a2"] = {"decisions": [{"rediscover": {"t_start": 1, "t_end": 2, "status": "env_error"}}]}
    assert invalid_reasons(run) == ["step 0 mode_inject: env_error in a re-discovery scan"]


def test_unmeasured_c2_gap_is_not_allowed_in_flight(tmp_path):
    import closed_loop as cl
    f = tmp_path / "r.json"
    f.write_text(json.dumps({"measured": {"c2_gap_s": {
        "rate_limit": {"0.5": 1.0, "0.75": None, "1.0": float("nan")}, "ip_shuffle": {"0.5": 6.0, "0.75": 1.0, "1.0": 1.0}}}}))
    mk = cl.level_mask(True, f, excluded=["ip_shuffle"])
    assert mk[MECHS.index("rate_limit")].tolist() == [True, True, False, False]
    assert mk[MECHS.index("ip_shuffle")].tolist() == [True, False, False, False]
    assert mk[MECHS.index("mav_decoy")].tolist() == [True, False, False, False]
    assert cl.level_mask(False, f).all()


def test_policy_trained_without_cti_gets_zeros():
    import closed_loop as cl
    pol = cl.NumpyPolicy.__new__(cl.NumpyPolicy)
    pol.layout, pol.cti_masked = {"pt": ["pt_a"], "ps": ["ps_a"], "pn": ["pn_a"]}, True
    o = pol.obs({"pt_a": 0.9}, {"ps_a": 0.8}, {"pn_a": 0.7}, 1.0, [0.5])
    assert o.tolist() == [0, 0, 0, 1.0, 0.5]


def test_setup_failure_leaves_an_invalid_record(monkeypatch, tmp_path):
    import closed_loop as cl
    monkeypatch.setattr(cl, "OUT", tmp_path)

    def fail(context):
        raise RuntimeError("docker is down")
    monkeypatch.setattr(cl, "prepare", fail)
    a = types.SimpleNamespace(seed=0, attacker_profile="A2", retries=2, scenario="SC2_mode_hijack", context="flight",
                              policy="none", wifi_attacker_ip="", rep=1, ppo="")
    with pytest.raises(RuntimeError):
        cl.run(a)
    meta = json.loads(next(tmp_path.glob("*/meta.json")).read_text())
    assert meta["valid_run"] is False and "docker is down" in meta["error"]
