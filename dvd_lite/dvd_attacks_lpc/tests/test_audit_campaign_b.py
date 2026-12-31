"""tools/audit_campaign_b.py: its own progress formula against tifs/metrics/progress.py, the move count, the settings"""
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import audit_campaign_b as au  # noqa: E402
from tifs.metrics.progress import attack_progress  # noqa: E402

PATH = ["recon_scan", "mavlink_fingerprint", "param_extract", "mode_inject"]


def meta(rng):
    t, steps = 0.0, []
    for i, tech in enumerate(PATH):
        tries = []
        for _ in range(rng.randint(1, 3)):
            t += rng.uniform(5, 60)
            tries.append({"t_start": 1000 + t - 4, "t_end": 1000 + t, "t_attack_end": round(t, 3), "achieved": rng.random() < .6,
                          "status": "ok", "deceived": False})
        steps.append({**tries[-1], "i": i, "technique": tech, "seeker": {"attempts_before_last": tries[:-1]}})
    return {"steps": steps, "path": PATH, "window_s": 300.0, "attacker": {"t_start": 1000.0}}


def test_two_formulas_of_progress_agree():
    rng = random.Random(3)
    for _ in range(300):
        m = meta(rng)
        p = attack_progress(m)
        assert au.progress(m)[0] == pytest.approx(p["progress"], abs=6e-5)
        assert au.progress(m)[1] == pytest.approx(p["depth"])


def test_expected_moves_leave_out_pauses():
    log = [{"t_rel": float(i), "applied": ["mav_port_hop"], "rho": {"mav_port_hop": 0.1}} for i in range(1, 102)]
    m = {"attacker": {"pauses": [[1050.5, 20.0]]}, "t_capture_start": 1000.0, "movers": ["mav_port_hop"], "mtd_log": log,
         "moves": [{"mech": "mav_port_hop", "kind": "switch_on"}, {"mech": "mav_port_hop", "kind": "poisson"}]}
    n, e = au.expected_moves(m)["mav_port_hop"]
    assert n == 1 and e == pytest.approx(8.0)


def test_settings_find_a_wrong_policy_and_seed():
    win = {"rho": {"mav_port_hop": .1}, "static": {"mav_decoy": .5}}
    m = {"arm": "constant", "block": 1, "scenario": "SC2_mode_hijack", "policy_stem": au.POLICY["constant"], "env": dict(au.ENV),
         "forced_on": "src_quarantine@1.0", "window_s": 300.0, "attacker_type": "member", "attacker_profile": "seeker",
         "context": "flight", "attacker": {"level": 4}, "arm_values": {"rho": win["rho"], "static_levels": win["static"]},
         "provenance": {"argv": ["x", "--seed", "5001", "--attacker-level", "4"]}}
    assert au.settings(m, win) == []
    assert len(au.settings({**m, "arm_values": {"rho": {}, "static_levels": {}}}, win)) == 1
    assert len(au.settings({**m, "policy_stem": "other"}, win)) == 1
    assert len(au.settings({**m, "block": 2}, win)) == 2                 # seed and goal


def test_overrun_finds_a_depth_reached_after_the_mtd_was_off():
    def m(t_hit, clock):
        s = [{"i": 0, "achieved": True, "t_end": 1040.0, "t_attack_end": 40.0},
             {"i": 1, "achieved": True, "t_end": t_hit, "t_attack_end": clock}]
        return {"attacker_overrun": True, "t_capture_start": 980.0, "mtd_log": [{"t_rel": 600.0}], "steps": s,
                "attacker": {"t_start": 1000.0, "pauses": [[1500.0, 310.0], [1590.0, 330.0]]}}
    assert au.overrun(m(1610.0, 280.0)) == {"mtd_off_at_s": 270.0, "deeper_after": [2]}
    assert au.overrun(m(1650.0, 320.0))["deeper_after"] == []             # past the window, not in P
    assert au.overrun(m(1550.0, 240.0))["deeper_after"] == []             # with the MTD on
    assert au.overrun({"mtd_log": []}) is None
