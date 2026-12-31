"""tools/cost_moves_b.py: costs and moves of every arm beside the verdict of Campaign B"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import cost_moves_b as c  # noqa: E402


def test_only_moves_during_the_attack_count():
    e = [{"mech": "mav_port_hop", "what": w, "t": t} for w, t in (("move", 9), ("move", 10), ("overlap_end", 12), ("move", 21))]
    assert c.moves({"t_attack_start": 10, "t_attack_end": 20, "mtd_actions": e}) == {"mav_port_hop": 1}


def test_extra_is_paired_and_every_arm_has_its_margin():
    def r(b, arm, cpu, n, minutes=2.):
        return {"block": b, "arm": arm, "cpu": cpu, "minutes": minutes, "clock_minutes": minutes / 2, "moves": {"web_port_hop": n} if n else {},
                "runner": 0., "attacker": 0., "non_attacker": 0.}
    t = c.table([r(0, "none", .1, 0), r(0, "constant", .15, 2), r(1, "constant", .9, 4), r(0, "ppo", .2, 6, 3.)])
    assert t["constant"]["cpu_extra"] == pytest.approx(.05) and t["none"]["cpu_extra"] == 0
    assert t["ppo"]["cpu_margin_to_limit"] == pytest.approx(c.LIMIT["cc_cpu_s"] - .1)
    assert t["ppo"]["moves_per_clock_minute"] == {"web_port_hop": 4}
    t = c.table([r(0, "none", .1, 0), r(0, "ppo", None, 1), r(1, "none", .1, 0), r(1, "ppo", .3, 1)])["ppo"]
    assert t["runs"] == 2 and t["runs_with_cpu"] == 1 and t["cpu_extra"] == pytest.approx(.2)
    t = c.table([r(0, "none", .1, 0), r(0, "constant", .15, 2), r(1, "constant", .9, 4), r(0, "ppo", .2, 6, 3.)])
    assert t["constant"]["moves_per_run"] == {"web_port_hop": 3} and t["ppo"]["moves_per_minute"] == {"web_port_hop": 2}
