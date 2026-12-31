"""tools/c2_cost_b.py: the attacker's scans are not a cost of the defence"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import c2_cost_b as c  # noqa: E402


def row(block, arm, attacker, other):
    return {"block": block, "arm": arm, "attacker": attacker, "non_attacker": other, "runner": attacker + other}


def test_attacker_traffic_does_not_break_the_limit():
    rows = [row(b, "none", 27000., 19000.) for b in range(3)] + [row(b, "ppo", 90000., 19100. + b) for b in range(3)]
    e = c.extra(rows)["ppo"]
    assert e["runner"] > c.LIMIT and e["non_attacker"] == 101.0 and e["max_non_attacker"] == 102.0 and e["within_limit"]


def test_a_real_cost_does_and_only_pairs_count():
    rows = [row(0, "none", 0., 1000.), row(0, "ppo", 0., 1001. + c.LIMIT), row(1, "ppo", 0., 0.)]
    e = c.extra(rows)["ppo"]
    assert e["blocks"] == 1 and not e["within_limit"]


def test_a_run_without_the_runner_value_still_counts_in_the_pcap():
    rows = [row(b, "none", 0., 1000.) for b in range(2)] + [row(0, "ppo", 5., 1010.), {**row(1, "ppo", 5., 1030.), "runner": None}]
    e = c.extra(rows)["ppo"]
    assert e["blocks"] == 2 and e["blocks_runner"] == 1 and e["non_attacker"] == 20.0 and e["runner"] == 15.0
