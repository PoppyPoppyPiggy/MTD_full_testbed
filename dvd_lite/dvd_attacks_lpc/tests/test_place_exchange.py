"""Place exchange (hop_target="decoy", decoy_mode="pool"): at each move the MAVLink service takes over a decoy's port."""
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd_internal")]

import multi_mtd  # noqa: E402
from test_ips_modes import KEY, Clock  # noqa: E402
from tifs.config import DECOY_PORT, MAV_PORT, MECHS  # noqa: E402

MOVES = 40


def make(monkeypatch, decoys):
    """MultiMTD with both mechanisms on; the last transaction of each chain is kept in `rules`"""
    ok, rules, clk = types.SimpleNamespace(returncode=0, stdout=""), {}, Clock(1_000_000.0)
    monkeypatch.setattr(multi_mtd, "time", clk)
    monkeypatch.setattr(multi_mtd, "ns", lambda c, cmd, check=True: ok)
    monkeypatch.setattr(multi_mtd, "sh", lambda cmd, check=False: ok)
    monkeypatch.setattr(multi_mtd, "InternalMTD", lambda: types.SimpleNamespace(state={}))
    monkeypatch.setattr(multi_mtd, "load_key", lambda: KEY)
    monkeypatch.setattr(multi_mtd, "HOP_SCHEDULE", True)
    mm = multi_mtd.MultiMTD(in_flight=True, event_moves={"mav_port_hop"}, decoy_mode="pool", hop_target="decoy")
    mm.cc_dev = "eth0"
    monkeypatch.setattr(mm, "_swap", lambda mech, tables, **kw: rules.__setitem__(mech, tables))
    a = [0.0] * len(MECHS)
    a[MECHS.index("mav_port_hop")], a[MECHS.index("mav_decoy")] = 1.0, decoys / 8
    mm.step(a)
    return mm, a, rules, clk


def decoy_dports(rules):
    return {int(r.split("--dport ")[1].split()[0]) for r in rules["mav_decoy"]["nat"] if "REDIRECT" in r}


@pytest.mark.parametrize("decoys", [1, 4, 8])
def test_service_takes_over_a_decoy_port_and_leaves_a_decoy_behind(monkeypatch, decoys):
    mm, a, rules, clk = make(monkeypatch, decoys)
    exchanged, seen = 0, []
    for _ in range(MOVES):
        before, usable = mm.param["mav_port_hop"], set(mm._pool["ports"]) - {mm._pool["retired"]}
        clk.sleep(20.0)
        mm.move_now("mav_port_hop")
        now = mm.param["mav_port_hop"]
        assert now != before
        if usable:
            assert now in usable
            exchanged += 1
        during = decoy_dports(rules)
        assert not {now, before} & during                   # both still lead to the service during the overlap
        clk.sleep(multi_mtd.HOP_OVERLAP_S + 0.1)
        mm.step(a)
        after = decoy_dports(rules)
        assert before in after and now not in after         # the old port answers with a fake vehicle
        assert len(after - {MAV_PORT, DECOY_PORT}) == decoys
        seen.append(now)
    assert exchanged >= (MOVES - 1 if decoys > 1 else 1)
    assert len(set(seen)) >= MOVES - 1                       # no small closed set of places


def test_no_exchange_without_decoys(monkeypatch):
    mm, _, _, clk = make(monkeypatch, 0)
    clk.sleep(20.0)
    mm.move_now("mav_port_hop")
    assert not any(e["what"] == "swap" for e in mm.log)
