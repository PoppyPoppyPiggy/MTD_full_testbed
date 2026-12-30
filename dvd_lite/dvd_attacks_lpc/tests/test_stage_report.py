"""tools/stage_report.py: the decision rules on made-up rows with a known answer."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import stage_report as sr  # noqa: E402
from tifs.hypotheses import by_id  # noqa: E402


def rows(n=30, seed=0, sd=0.05, **means):
    rng = np.random.default_rng(seed)
    base = rng.normal(0, .1, n)
    return [{"arm": a, "block": b, "valid": True, "scenario": "S", "progress": m + base[b] + rng.normal(0, sd)}
            for a, m in means.items() for b in range(n)]


def test_three_verdicts():
    h = by_id("H1")
    assert sr.decide(h, rows(none_L4=.7, all_L4=.3))["verdict"] == "confirmed"
    assert sr.decide(h, rows(none_L4=.3, all_L4=.7))["verdict"] == "reversed"
    assert sr.decide(h, rows(none_L4=.5, all_L4=.5))["verdict"] == "not confirmed"


def test_too_few_blocks_and_invalid_runs():
    h, r = by_id("H1"), rows(none_L4=.7, all_L4=.3)
    for x in r[:3]:
        x["valid"] = False
    d = sr.decide(h, r)
    assert d["verdict"] == "confirmed" and d["contrasts"][0]["n"] == 27          # 90 % of 30
    r[3]["valid"] = False
    assert sr.decide(h, r)["verdict"] == "not enough blocks"
    assert sr.decide(h, rows(none_L4=.7, all_L4=.3), blocks=40)["verdict"] == "not enough blocks"


def test_runs_that_do_not_belong_together_are_refused():
    r = rows(none_L4=.7, all_L4=.3)
    with pytest.raises(ValueError):
        sr.decide(by_id("H1"), r + [r[0]])
    r[0]["scenario"] = "other"
    with pytest.raises(ValueError):
        sr.decide(by_id("H1"), r)
    with pytest.raises(ValueError):
        sr.decide(by_id("H1"), [dict(x, block=-1) for x in rows(none_L4=.7)])


def test_every_contrast_must_hold():
    h = by_id("H4")
    assert sr.decide(h, rows(ports_L4=.6, decoys_L4=.6, ports_decoys_L4=.3))["verdict"] == "confirmed"
    assert sr.decide(h, rows(ports_L4=.6, decoys_L4=.3, ports_decoys_L4=.3))["verdict"] == "not confirmed"


def test_false_alarm_rate_without_an_effect():
    h = by_id("H1")
    assert h.ci_level == 0.99
    hits = sum(sr.decide(h, rows(seed=s, none_L4=.5, all_L4=.5))["verdict"] == "confirmed" for s in range(200))
    assert hits <= 6                                      # one side of a 99 % interval: 0.5 % expected, 1 of 200


def idle(none, full, cpu=0.01, member=1.0):
    return [dict(r, c2_on_time=none if r["arm"] == "none_idle" else full, member_mav_ok=member, member_web_ok=1.0,
                 cc_cpu_s=.1 + (cpu if r["arm"] == "all_idle" else 0), c2_bytes_s=9000.0)
            for r in rows(n=10, none_idle=0, all_idle=0)]


def test_c2_margin():
    h = by_id("H6")
    assert sr.decide(h, idle(1.0, .999))["verdict"] == "confirmed"
    assert sr.decide(h, idle(1.0, .990))["verdict"] == "void"                    # below the floor of 99.8 %
    assert sr.decide(h, idle(.990, .989))["verdict"] == "void"                   # a small loss on a bad link is no pass
    assert sr.decide(h, idle(1.0, .999, member=.9))["verdict"] == "void"


def test_a_policy_over_the_limits_cannot_win():
    r = [dict(x, cc_cpu_s=.1 + (.5 if x["arm"] == "ppo_L4" else 0), c2_bytes_s=9000.0)
         for x in rows(none_L4=.8, constant_L4=.6, ppo_L4=.2)]
    d = sr.decide(by_id("H2"), r)
    assert d["verdict"] == "void" and "cc_cpu_s" in d["broken"][0]
    for x in r:
        x["cc_cpu_s"] = .1
    assert sr.decide(by_id("H2"), r)["verdict"] == "confirmed"


def test_independence_gap():
    ind = rows(sd=.001, none_L4=.8, ports_L4=.4, decoys_L4=.4, ports_decoys_L4=.2)
    for r in ind:                                         # no common block term: ratios are exact
        r["progress"] = {"none_L4": .8, "ports_L4": .4, "decoys_L4": .4, "ports_decoys_L4": .2}[r["arm"]]
    assert abs(sr.independence_gap(ind)["gap"]) < 1e-9
    for r in ind:
        if r["arm"] == "ports_decoys_L4":
            r["progress"] = .05
    g = sr.independence_gap(ind)
    assert g["ci"][1] < 0


def test_equal_time_resilience_fills_an_early_end():
    c = pd.DataFrame({"q_c2": [1.0] * 10, "q_int": [1.0] * 5 + [0.0] * 5})
    c["Q"] = c.q_c2 * c.q_int
    ok = [True] * 8 + [False] * 2
    assert sr.equal_time_resilience(c, ok, 0, 20) == {"R": .25, "c2_on_time": .9}
    c["q_int"] = 1.0
    c["Q"] = 1.0
    assert sr.equal_time_resilience(c, ok, 0, 20)["R"] == 1.0


def test_game_table_needs_a_full_table():
    g = sr.game_table(rows(sd=.001, none_L1=.8, none_L4=.8, all_L1=.2, all_L4=.4))
    assert g["solved"] and g["mix"]["all"] == 1.0 and g["exploitability"]["all"][0] == 0
    assert g["value"][1][0] <= g["value"][0] <= g["value"][1][1]
    assert not sr.game_table(rows(none_L4=.8, all_L4=.4))["solved"]              # one behaviour is no game


def test_gates():
    base = {"ended": "path_done", "depth": 1, "c2_on_time": 1.0, "member_mav_ok": 1.0, "member_web_ok": 1.0,
            "move_time_s": 300, "rates": {}, "moves": {}, "deepest_stage": "MANIP"}
    r = [base | x for x in rows(none_L4=.8, all_L4=.3, constant_L4=.1)]
    for x in r:
        if x["arm"] == "all_L4":
            x.update(rates={"mav_port_hop": 1 / 30}, moves={"mav_port_hop": 10})
        if x["arm"] == "constant_L4":
            x["deepest_stage"] = "RECON"
    g = sr.gates(r)
    assert [g[k]["pass"] for k in ("G1", "G2", "G3", "G4", "G5")] == [True, True, True, True, False]
    for x in r:
        x["moves"] = {}                                          # a clock that never fires
        if x["arm"] == "none_L4" and x["block"] < 4:
            x["ended"] = "time_up"
        x["valid"] = not (x["arm"] == "all_L4" and x["block"] < 2)
    g = sr.gates(r)
    assert [g[k]["pass"] for k in ("G1", "G2", "G4")] == [False, False, False]
