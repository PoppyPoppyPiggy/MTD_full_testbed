import numpy as np

from tifs.attacker.profiles import SLOTS, MAX_ATTEMPTS, Attacker, alternatives, completions, decompose
from tifs.config import MECHS

PATH = ["recon_scan", "mavlink_fingerprint", "mode_inject"]           # SC2
RL = MECHS.index("rate_limit")


def run(profile, stop_tech, base=None, retries=2, seed=0, horizon=400, lv_level=3):
    U = np.random.default_rng(seed).random((MAX_ATTEMPTS, SLOTS))
    sp = lambda m, l, t: 1.0 if (t == stop_tech and m == "rate_limit") else 0.0  # noqa: E731
    a = Attacker(profile, PATH, base or {}, sp, {}, [3, 3, 3], U, h=10, retries=retries)
    lv = np.zeros(len(MECHS), dtype=int)
    lv[RL] = lv_level
    a.begin(1)
    for t in range(1, horizon):
        if a.window(t, lv):
            break
    return a


def test_a1_stops_at_first_failure():
    a = run("A1", "mavlink_fingerprint")
    assert not a.reached and a.gave_up
    assert [e["event"] for e in a.log] == ["stop"]
    assert a.stop_cause[0] == {"tech": "mavlink_fingerprint", "pos": 1, "cause": "rate_limit", "retry": 0}


def test_a1_without_mtd_reaches_objective():
    a = run("A1", "mavlink_fingerprint", lv_level=0)
    assert a.reached and a.done_steps == PATH


def test_a2_retries_then_switches_branch_and_reaches_objective():
    a = run("A2", "mavlink_fingerprint", retries=2)
    ev = [e["event"] for e in a.log]
    assert ev[:3] == ["retry", "retry", "switch"]
    sw = a.log[2]
    assert sw["reason"] == "retries_exhausted" and sw["branch_depth"] == 1
    assert a.reached and "mavlink_fingerprint" not in a.plan and a.plan[0] == "recon_scan"
    assert tuple(a.plan) in set(completions(["recon_scan"]))


def test_a2_choice_rule_prefers_higher_no_mtd_success():
    base = {"cc_bruteforce": 0.2, "param_extract": 0.9, "mavlink_fingerprint": 1.0, "recon_scan": 1.0,
            "mode_inject": 1.0, "battery_spoof": 1.0, "flight_termination": 1.0, "mission_extract": 1.0}
    # with base < 1 some attempts fail without MTD; seed chosen so recon succeeds
    for seed in range(20):
        a = run("A2", "mavlink_fingerprint", base=base, seed=seed)
        sw = [e for e in a.log if e["event"] == "switch"]
        if sw and sw[0]["branch_depth"] == 1:
            assert sw[0]["to"].split(">")[1] == "param_extract"
            return
    raise AssertionError("no switch at depth 1 observed")


def test_a2_backtracks_and_gives_up_when_every_branch_is_blocked():
    U = np.random.default_rng(0).random((MAX_ATTEMPTS, SLOTS))
    a = Attacker("A2", PATH, {}, lambda m, l, t: 1.0 if m == "rate_limit" else 0.0, {}, [2, 2, 2], U, h=1, retries=0)
    lv = np.zeros(len(MECHS), dtype=int)
    lv[RL] = 3
    a.begin(1)
    for t in range(1, 2000):
        a.window(t, lv)
    assert not a.reached and a.gave_up
    assert a.log[-1]["reason"] == "no_untried_branch"
    assert {e["reason"] for e in a.log if e["event"] == "switch"} >= {"retries_exhausted"}


def test_common_random_numbers():
    a, b = run("A2", "mavlink_fingerprint", seed=3), run("A2", "mavlink_fingerprint", seed=3)
    assert a.log == b.log


def _static(mech, counter, profile="A2", horizon=600):
    U = np.random.default_rng(0).random((MAX_ATTEMPTS, SLOTS))
    sp = lambda m, l, t: 1.0 if (m == mech and t == "mavlink_fingerprint") else 0.0  # noqa: E731
    a = Attacker(profile, PATH, {}, sp, {}, [3, 3, 3], U, h=10, retries=2, counter=counter)
    lv = np.zeros(len(MECHS), dtype=int)
    lv[MECHS.index(mech)] = 3
    a.begin(1)
    for t in range(1, horizon):
        if a.window(t, lv):
            break
    return a


def test_decoy_detected_and_bypassed_then_objective():
    a = _static("mav_decoy", {"mav_decoy": {"p_detect": 1.0, "t_detect_s": 7, "p_bypass": 1.0, "t_bypass_s": 20}})
    cm = [e for e in a.log if e["event"] == "countermove"]
    assert cm and cm[0]["reason"] == "decoy_identified_and_bypassed" and cm[0]["wait_s"] == 27
    assert a.reached and a.plan == PATH and "mav_decoy" in a.neutralized


def test_decoy_detected_not_bypassed_leaves_branch_without_retries():
    a = _static("mav_decoy", {"mav_decoy": {"p_detect": 1.0, "t_detect_s": 5, "p_bypass": 0.0}})
    ev = [e["event"] for e in a.log]
    assert ev[:2] == ["countermove", "switch"] and "retry" not in ev[:2]
    assert a.reached and "mavlink_fingerprint" not in a.plan


def test_decoy_not_detected_deceives():
    a = _static("mav_decoy", {"mav_decoy": {"p_detect": 0.0, "t_detect_s": 5, "p_bypass": 1.0}})
    assert a.gave_up and not a.reached and a.log[-1]["reason"] == "deceived_by_decoy"


def test_quarantine_evasion_and_a1_ignores_countermoves():
    c = {"src_quarantine": {"p_evade": 1.0, "t_evade_s": 3}}
    a = _static("src_quarantine", c)
    assert a.reached and a.log[0]["reason"] == "quarantine_evaded_new_source"
    a1 = _static("src_quarantine", c, profile="A1")
    assert a1.gave_up and not a1.reached
    a0 = _static("src_quarantine", {"src_quarantine": {"p_evade": 0.0, "t_evade_s": 3}})
    assert "quarantine_evaded_new_source" not in {e.get("reason") for e in a0.log}


def test_alternatives_and_decomposition():
    assert alternatives(["recon_scan"], ["mavlink_fingerprint"]) == ["cc_bruteforce", "param_extract"]
    rows = decompose(lambda m, l, t, h: 1.0 if np.isinf(h) else 1 - np.exp(-h / (220 - 200 * l)), ["x"],
                     h_values=(60, float("inf")))
    r = {(x["level"], x["h_s"]): x for x in rows}
    assert abs(r[(1.0, 60)]["p_move_between_discovery_and_use"] - (1 - np.exp(-3))) < 1e-9
    assert r[(0.5, float("inf"))]["chain_survives_3_steps"] == 0.0
