"""Re-applying a moving mechanism's rules must never leave the real port / published address open (EVAL_CRITERIA §30
G1: a web_port_hop breach through the old :3000 in the gap between `-F` and the re-added REJECT).  Every flush of an
active mover's chain must come in the same iptables-restore transaction as its rules."""
import re
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd_internal")]

import multi_mtd  # noqa: E402
from tifs.config import MECHS  # noqa: E402
from test_ips_modes import KEY, Clock  # noqa: E402


def make(monkeypatch, mode=None):
    calls = []
    ok = types.SimpleNamespace(returncode=0, stdout="")
    clk = Clock(1_000_000.0)
    monkeypatch.setattr(multi_mtd, "time", clk)
    monkeypatch.setattr(multi_mtd, "ns", lambda c, cmd, check=True: calls.append(cmd) or ok)
    monkeypatch.setattr(multi_mtd, "sh", lambda cmd, check=False: calls.append(cmd) or ok)
    monkeypatch.setattr(multi_mtd, "InternalMTD", lambda: types.SimpleNamespace(state={}))
    monkeypatch.setattr(multi_mtd, "load_key", lambda: KEY)
    mm = multi_mtd.MultiMTD(in_flight=True, ips_mode=mode)
    mm.cc_dev = "eth0"
    return mm, calls, clk


def vec(mech, level=1.0):
    a = [0.0] * len(MECHS)
    a[MECHS.index(mech)] = level
    return a


def check_atomic(calls, ch):
    for c in calls:
        if re.search(rf"-F {ch}\b", c):
            # a flush is only allowed inside a restore transaction that re-adds the REJECT in the same commit
            assert c.startswith("iptables-restore"), c
            assert "REJECT" in c, c
        assert not re.match(rf"iptables (-t \w+ )?-A {ch}\b", c), c     # no rule added outside a transaction


@pytest.mark.parametrize("mech", ["web_port_hop", "mav_port_hop"])
def test_hop_moves_and_overlap_end_are_atomic(monkeypatch, mech):
    mm, calls, clk = make(monkeypatch)
    mm.step(vec(mech))
    calls.clear()                                   # moves and overlap ends after the mechanism is on
    for _ in range(12):
        clk.sleep(2.0)
        mm.step(vec(mech))
    ch = mm._chain(mech)
    assert any(ch in c and c.startswith("iptables-restore") for c in calls)      # it did move
    check_atomic(calls, ch)
    restore = [c for c in calls if c.startswith("iptables-restore") and ch in c]
    for c in restore:
        nat = c.split("*nat")[1].split("COMMIT")[0] if "*nat" in c else ""
        assert "REDIRECT" in nat                    # the new port mapping is in the same transaction


@pytest.mark.parametrize("mech", ["src_quarantine", "rate_limit"])
def test_static_level_changes_are_atomic(monkeypatch, mech):
    mm, calls, _ = make(monkeypatch)
    mm.static_intensity = "prob"
    for lv in (0.5, 1.0, 0.75, 1.0):
        mm.step(vec(mech, lv))
    ch = mm._chain(mech)
    assert sum(1 for c in calls if c.startswith("iptables-restore") and ch in c) >= 3
    for c in calls:
        assert not re.search(rf"-F {ch}\b", c) or c.startswith("iptables-restore"), c
        assert not re.match(rf"iptables (-t \w+ )?-A {ch}\b", c), c


def test_ip_shuffle_move_is_atomic(monkeypatch):
    mm, calls, clk = make(monkeypatch, "move")
    mm.step(vec("ip_shuffle"))
    calls.clear()
    for _ in range(30):
        clk.sleep(2.0)
        mm.step(vec("ip_shuffle"))
    ch = mm._chain("ip_shuffle")
    assert any(ch in c and c.startswith("iptables-restore") for c in calls)
    check_atomic(calls, ch)
