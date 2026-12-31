"""ip_shuffle variants (TIFS_IPS_MODE, EVAL_CRITERIA §23): offline, the testbed commands are replaced by recorders."""
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd_internal")]

import multi_mtd  # noqa: E402
from _ipt import expand  # noqa: E402
from tifs import hop  # noqa: E402
from tifs.config import CC_IP, GCS_IP, GCS_WIFI_IP, MECHS, NET3, move_period_s  # noqa: E402

KEY = "ab" * 32


class Clock:
    def __init__(self, t):
        self.t = t

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


def make(monkeypatch, mode, t=1_000_000.0):
    calls = []
    ok = types.SimpleNamespace(returncode=0, stdout="")
    clk = Clock(t)
    monkeypatch.setattr(multi_mtd, "time", clk)
    monkeypatch.setattr(multi_mtd, "ns", lambda c, cmd, check=True: calls.extend(expand(cmd)) or ok)
    monkeypatch.setattr(multi_mtd, "sh", lambda cmd, check=False: calls.append(cmd) or ok)
    monkeypatch.setattr(multi_mtd, "InternalMTD", lambda: types.SimpleNamespace(state={}))
    monkeypatch.setattr(multi_mtd, "load_key", lambda: KEY)
    mm = multi_mtd.MultiMTD(in_flight=True, ips_mode=mode)
    mm.cc_dev = "eth0"
    return mm, calls, clk


def vec(level):
    a = [0.0] * len(MECHS)
    a[MECHS.index("ip_shuffle")] = level
    return a


def test_default_mode_is_registered_design(monkeypatch):
    mm, calls, _ = make(monkeypatch, None)
    assert mm.ips_mode == "both"
    mm.step(vec(1.0))
    rej = [c for c in calls if "REJECT" in c and f"--ctorigdst {CC_IP}" in c]
    assert rej and all("--ctstate" not in c for c in rej)          # registered: established sessions cut too
    assert any(f"-s {GCS_IP} " in c and "RETURN" in c for c in calls)  # members exempt
    assert any(c.startswith("ip addr add") for c in calls)


def test_unknown_mode_refused(monkeypatch):
    with pytest.raises(ValueError):
        make(monkeypatch, "shuffle")


def test_block_mode_no_alias_and_static(monkeypatch):
    mm, calls, clk = make(monkeypatch, "block")
    mm.step(vec(1.0))
    assert not any(c.startswith("ip addr add") for c in calls)
    assert any(f"-s {GCS_IP} " in c and "RETURN" in c for c in calls)
    assert any("REJECT" in c and f"--ctorigdst {CC_IP}" in c for c in calls)
    n = len(calls)
    clk.sleep(3 * move_period_s(1.0))
    mm.step(vec(1.0))
    assert len(calls) == n                                        # nothing to re-randomise
    assert [e["what"] for e in mm.log] == ["set"]


def test_move_mode_keyed_alias_no_member_exemption(monkeypatch):
    mm, calls, clk = make(monkeypatch, "move")
    mm.step(vec(1.0))
    P = move_period_s(1.0)
    slot = int(clk.t // P)
    lo, n = hop.IPS_RANGES["wired"]
    want = hop.ip_alias(KEY, "wired", P, slot, NET3, lo, n)
    assert mm.param["ip_shuffle"] == want
    assert f"ip addr add {want}/24 dev eth0" in calls
    rej = [c for c in calls if "REJECT" in c]
    assert rej and all("--ctstate NEW" in c for c in rej)         # established sessions kept
    assert not any(f"-s {GCS_IP} " in c or f"-s {GCS_WIFI_IP} " in c for c in calls)   # GCS must follow
    if multi_mtd.HARNESS_V3:
        assert any(c.startswith(f"ip route replace {GCS_WIFI_IP}/32") and mm.param["ip_shuffle_wifi"] in c
                   for c in calls)


def test_move_mode_overlap_then_retire(monkeypatch):
    mm, calls, clk = make(monkeypatch, "move", t=1_000_000.0)
    P = move_period_s(1.0)
    clk.t = (int(clk.t // P) + 0.5) * P
    mm.step(vec(1.0))
    a1 = mm.param["ip_shuffle"]
    clk.t = (int(clk.t // P) + 1) * P + 0.1                       # next slot boundary
    mm.step(vec(1.0))
    a2 = mm.param["ip_shuffle"]
    if a2 == a1:
        pytest.skip("two consecutive slots drew the same alias")
    assert not any(c == f"ip addr del {a1}/24 dev eth0" for c in calls)    # previous alias kept
    assert not any("REJECT" in c and f"--ctorigdst {a1} " in c for c in calls)   # open during the overlap
    clk.sleep(multi_mtd.IPS_OVERLAP_S + 0.1)
    mm.step(vec(1.0))
    assert any("--ctstate NEW" in c and f"--ctorigdst {a1} " in c for c in calls)   # NEW refused after it
    assert mm.log[-1]["what"] == "overlap_end"
    clk.t = (int(clk.t // P) + 1) * P + 0.1
    mm.step(vec(1.0))
    if mm.param["ip_shuffle"] != a1:
        assert f"ip addr del {a1}/24 dev eth0" in calls             # gone one move later


def test_move_mode_counts_only_real_moves(monkeypatch):
    mm, _, clk = make(monkeypatch, "move")
    mm.step(vec(1.0))
    mm._apply("ip_shuffle", 1.0)                                  # same slot again
    assert [e["what"] for e in mm.log] == ["move", "hold"]


def test_move_mode_revert_restores_route(monkeypatch):
    mm, calls, _ = make(monkeypatch, "move")
    mm.step(vec(1.0))
    a = mm.param["ip_shuffle"]
    mm.step(vec(0.0))
    assert f"ip addr del {a}/24 dev eth0" in calls
    assert f"ip route del {GCS_WIFI_IP}/32 dev wlan1" in calls


def test_event_moves_only_on_move_now(monkeypatch):
    mm, calls, clk = make(monkeypatch, "move")
    mm.event_moves, mm._event_n = {"ip_shuffle"}, {"ip_shuffle": 0}
    mm.step(vec(1.0))                                     # switch-on = the first move, slot 0
    first = mm.param["ip_shuffle"]
    assert mm.param["ip_shuffle_slot"] == 0
    assert first == mm.ips_alias(move_period_s(1.0), 0)[0]
    for _ in range(10):                                   # 100 s: five periods of the clock schedule, no move
        clk.sleep(10)
        mm.step(vec(1.0))
    assert sum(1 for e in mm.log if e["what"] == "move") == 1
    e = mm.move_now("ip_shuffle")
    assert e["what"] == "move" and mm.param["ip_shuffle_slot"] == 1
    assert mm.param["ip_shuffle"] == mm.ips_alias(move_period_s(1.0), 1)[0]
    assert mm.move_now("mav_port_hop") is None            # not an event mover


def make_static(monkeypatch, si):
    calls = []
    ok = types.SimpleNamespace(returncode=0, stdout="")
    monkeypatch.setattr(multi_mtd, "ns", lambda c, cmd, check=True: calls.extend(expand(cmd)) or ok)
    monkeypatch.setattr(multi_mtd, "sh", lambda cmd, check=False: calls.append(cmd) or ok)
    im = types.SimpleNamespace(state={}, _start_decoy=lambda: None)
    monkeypatch.setattr(multi_mtd, "InternalMTD", lambda: im)
    mm = multi_mtd.MultiMTD(in_flight=True, static_intensity=si)
    mm.cc_dev = "eth0"
    return mm, calls


def one(mech, level):
    a = [0.0] * len(MECHS)
    a[MECHS.index(mech)] = level
    return a


def test_static_registered_level_is_noop(monkeypatch):
    for lv in (0.5, 1.0):
        mm, calls = make_static(monkeypatch, None)
        mm.step(one("src_quarantine", lv))
        mm.step(one("mav_decoy", lv))
        assert not any("statistic" in c for c in calls)
        assert any(c.endswith("-j DROP") and "TM_SRC_QUARANTI" in c for c in calls)


def test_static_prob_quarantine_per_connection(monkeypatch):
    mm, calls = make_static(monkeypatch, "prob")
    mm.step(one("src_quarantine", 0.5))
    draw = [c for c in calls if "statistic" in c]
    assert len(draw) == 1 and "--probability 0.5000" in draw[0] and "CONNMARK" in draw[0]
    assert any(f"--mark {multi_mtd.QMARK_DROP}/{multi_mtd.QMARK_MASK} -j DROP" in c for c in calls)
    assert not any(c.startswith(f"iptables -A {multi_mtd.QUAR_OUT} -j DROP") for c in calls)   # no egress drop
    assert any(f"-s {GCS_IP} " in c and "RETURN" in c for c in calls)                          # members exempt
    n = len(calls)
    mm.step(one("src_quarantine", 1.0))                       # level change: re-applied as the full ACL
    new = calls[n:]
    assert not any("statistic" in c for c in new)
    assert any(c.endswith("-j DROP") and "TM_SRC_QUARANTI" in c for c in new)


def test_static_prob_decoy(monkeypatch):
    mm, calls = make_static(monkeypatch, "prob")
    mm.step(one("mav_decoy", 0.75))
    red = [c for c in calls if "REDIRECT" in c and "TM_MAV_DECOY" in c]
    assert red and "--probability 0.7500" in red[-1]
    assert mm.log[-1]["p_redirect"] == 0.75
    mm.step(one("mav_decoy", 1.0))
    red = [c for c in calls if "REDIRECT" in c and "TM_MAV_DECOY" in c]
    assert "statistic" not in red[-1]


def test_ip_alias_deterministic_and_in_range():
    for slot in range(50):
        a = hop.ip_alias(KEY, "wired", 20.0, slot, NET3, 100, 100)
        assert a == hop.ip_alias(KEY, "wired", 20.0, slot, NET3, 100, 100)
        assert 100 <= int(a.rsplit(".", 1)[1]) < 200
        w = hop.ip_alias(KEY, "wifi", 20.0, slot, "192.168.13", 150, 50)
        assert 150 <= int(w.rsplit(".", 1)[1]) < 200
