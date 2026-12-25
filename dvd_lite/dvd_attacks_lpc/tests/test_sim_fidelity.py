"""Simulator-testbed fidelity options of mtd/multi_mtd_ppo.py TraceEnv (docs/SIM_FIDELITY_FIXES.md) and the URS
baseline.  Synthetic one-run traces; no testbed, no training."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd")]

import multi_mtd_ppo as mm  # noqa: E402

M, L, K = len(mm.MECHS), len(mm.LEVELS), len(mm.RESOURCES)
IX = {m: i for i, m in enumerate(mm.MECHS)}


def make_pred(path, run_id="r1", context="flight", pre=3, per_step=5):
    rows, w = [], 0
    for _ in range(pre):
        rows.append({"label": "benign", "latest_step": -1})
    for k, t in enumerate(path):
        for _ in range(per_step):
            rows.append({"label": t, "latest_step": k})
    rows.append({"label": "benign", "latest_step": -1})
    df = pd.DataFrame(rows)
    df["w"] = np.arange(len(df), dtype=float)
    df["run_id"], df["path"], df["context"], df["scenario"] = run_id, ">".join(path), context, "SCX"
    df["pt_benign"] = (df["label"] == "benign").astype(float)
    df["pt_attack"] = 1.0 - df["pt_benign"]
    return df


def make_env(path, S=None, use=0.0):
    pred = make_pred(path)
    U = {c: np.full((M, L, K), use) for c in mm.CONTEXTS}
    for c in mm.CONTEXTS:
        U[c][:, 0, :] = 0.0
    gap = {c: np.zeros((M, L)) for c in mm.CONTEXTS}
    base = {t: 1.0 for t in path}
    env = mm.TraceEnv(pred, S or {}, base, U, gap)
    env.stop_rule = "first_contact"
    return env


def on(*mechs, level=3):
    lv = np.zeros(M, dtype=int)
    for m in mechs:
        lv[IX[m]] = level
    return lv


def breach(env, lv):
    return mm.evaluate(env, mm.static_policy(lv), reps=3)["breach"]


SC2 = ["recon_scan", "mavlink_fingerprint", "mode_inject"]


def test_defaults_are_the_registered_model():
    env = make_env(SC2)
    assert (env.breach_rule, env.decoy_model, env.ambiguity) == ("all_steps", "independent", None)


def test_breach_rule_last_step_lets_the_attacker_go_on_after_a_failed_step():
    env = make_env(SC2, S={("rate_limit", 1.0, "mavlink_fingerprint"): 1.0})
    lv = on("rate_limit")
    assert breach(env, lv) == 0.0                    # every step must succeed
    env.breach_rule = "last_step"
    assert breach(env, lv) == 1.0                    # the final step (mode_inject) still succeeds


def test_decoy_needs_the_default_port():
    env = make_env(SC2, S={("mav_decoy", 1.0, "mode_inject"): 1.0})
    env.breach_rule = "last_step"
    assert breach(env, on("mav_decoy")) == 0.0                     # decoy alone: deceives
    assert breach(env, on("mav_decoy", "mav_port_hop")) == 0.0     # independent model: still deceives
    env.decoy_model = "needs_default_port"
    assert breach(env, on("mav_decoy", "mav_port_hop")) == 1.0     # hop on: no contact with the decoy
    assert breach(env, on("mav_decoy")) == 0.0                     # hop off: the decoy still works


def timing_for(env):
    rid = str(env.all_runs[0]["run_id"].iloc[0])
    return {"a": {"port": 1.0, "address": 0.07}, "recon": {rid: [3.0, 8.0]},
            "p_learn_used": {m: 1.0 for m in mm.MECHS}, "recon_extra_samples": [0.0],
            "moving": {"mav_port_hop": ("router",), "web_port_hop": ("web",)},
            "observe_delay_s": None, "overlap_s": 3.0, "move_model": "slot"}


@pytest.mark.parametrize("q,both,expect", [(1.0, True, 0.0), (0.0, True, 1.0), (1.0, False, 1.0)])
def test_endpoint_ambiguity(q, both, expect):
    env = make_env(SC2)
    env.timing, env.profile, env.retries, env.breach_rule = timing_for(env), "A2", 2, "last_step"
    env.ambiguity = {"q_misid": q, "p_web_relearn": 0.0}
    lv = on("mav_port_hop", "web_port_hop") if both else on("mav_port_hop")
    # timing race alone never stops A2 here (a = 1: the re-scan sees the port in force); only the ambiguity can
    assert breach(env, lv) == expect


def test_ambiguity_off_is_timing_only():
    env = make_env(SC2)
    env.timing, env.profile, env.retries, env.breach_rule = timing_for(env), "A2", 2, "last_step"
    assert breach(env, on("mav_port_hop", "web_port_hop")) == 1.0


def test_moved_web_port_is_not_relearned_under_the_ambiguity_model():
    path = ["cc_bruteforce", "mission_extract"]
    env = make_env(path)
    env.timing, env.profile, env.retries = timing_for(env), "A2", 2
    env.reset(env.all_runs[0])
    env.lv = on("web_port_hop")
    iw = IX["web_port_hop"]
    assert env._retry_ok(i=iw, k=0, tech="cc_bruteforce") is True        # timing only: re-scan always rescues
    env.ambiguity = {"q_misid": 0.0, "p_web_relearn": 0.0}
    env._draw = {}
    assert env._retry_ok(i=iw, k=0, tech="cc_bruteforce") is False


def test_urs_is_random_masked_and_budget_feasible():
    env = make_env(SC2, use=0.2)
    env.budgets = np.full(K, 0.3)
    pol = mm.urs_policy(1)
    rng = np.random.default_rng(0)
    o = env.reset(env.all_runs[0])
    seen = set()
    for _ in range(env.horizon):
        lv = pol(o, env, rng)
        assert env._mk[np.arange(M), lv].all()                       # only allowed levels (no Wi-Fi in flight)
        use = env.U[env.ctx][np.arange(M), lv].sum(0) / env.scale
        assert (use <= env.budgets + 1e-9).all()
        seen.add(tuple(lv))
        o, _, _, done, _ = env.step(lv)
        if done:
            break
    assert len(seen) > 1                                             # it does re-draw


def test_fit_endpoint_ambiguity_pools_both_hop_arms(tmp_path):
    import json
    import subprocess
    real = {"ppo": {"rescans": {"found": {"web_hop_port_taken_as_mav": 3, "mav_port_current": 1}},
                    "per_technique": {"cc_bruteforce": {"n": 4, "final_ok": 0, "rescans": 8}}},
            "static_all": {"rescans": {"found": {"web_hop_port_taken_as_mav": 1, "mav_port_current": 3}},
                           "per_technique": {"cc_bruteforce": {"n": 4, "final_ok": 1, "rescans": 4}}},
            "threshold": {"rescans": {"found": {"mav_port_current": 5}}, "per_technique": {}}}
    gap, out = tmp_path / "gap.json", tmp_path / "amb.json"
    gap.write_text(json.dumps({"summary": {"real": real}, "runs": []}))
    subprocess.run([sys.executable, str(ROOT / "tools/fit_endpoint_ambiguity.py"), str(gap), str(out)],
                   check=True, capture_output=True)
    r = json.loads(out.read_text())
    assert (r["q_misid"]["k"], r["q_misid"]["n"], r["q_misid"]["p"]) == (4, 8, 0.5)
    assert (r["p_web_relearn"]["k"], r["p_web_relearn"]["n"]) == (1, 20)     # per scan: steps + re-scans
    assert r["control_mav_hop_only"]["q_misid"]["k"] == 0                # threshold arm: reported, not pooled


def test_ambiguity_and_timing_are_joint_per_attempt():
    """a retry that identifies the port but meets a stale port fails too: with q = 0 the timing race alone decides,
    and with every retry made stale (p_t = 1) the step must fail even when every scan identifies correctly"""
    env = make_env(SC2)
    env.timing, env.profile, env.retries, env.breach_rule = timing_for(env), "A2", 2, "last_step"
    env.ambiguity = {"q_misid": 0.0, "p_web_relearn": 0.0}
    env._timing_retry_fail_p = lambda i: 1.0             # every re-scan meets a moved port
    env.timing_stale = lambda i, k, tech: True           # and the first attempt's port is stale
    assert breach(env, on("mav_port_hop", "web_port_hop")) == 0.0


def test_urs_projection_ignores_the_attack_path():
    """same random draws, costs and context -> same URS action, whatever the attack path"""
    acts = []
    for path in (SC2, ["recon_scan", "param_extract", "battery_spoof"]):
        S = {("mav_port_hop", 1.0, t): 1.0 for t in path}           # path-dependent stop probabilities
        env = make_env(path, S=S, use=0.2)
        env.budgets = np.full(K, 0.3)
        o = env.reset(env.all_runs[0])
        acts.append(tuple(mm.urs_policy(1)(o, env, np.random.default_rng(7))))
    assert acts[0] == acts[1]


def test_identification_persists_between_steps_without_a_rescan():
    """A1 (no re-scan): one identification from the recon decides every MAVLink step, so with timing staleness off
    fingerprint and mode_inject succeed or fail together"""
    env = make_env(SC2)
    env.timing, env.profile = timing_for(env), "A1"
    env.ambiguity = {"q_misid": 0.5, "p_web_relearn": 0.0}
    env.timing_stale = lambda i, k, tech: False
    env.breach_rule = "last_step"
    for seed in range(20):
        env.crn, env._draw = (seed, 1, 0), {}
        env.reset(env.all_runs[0])
        lv, done = on("mav_port_hop", "web_port_hop"), False
        while not done:
            _, _, _, done, _ = env.step(lv)
        assert env.alive[1] == env.alive[2]
    env.crn = None


def test_web_retry_needs_relearn_and_timing():
    path = ["cc_bruteforce", "mission_extract"]
    env = make_env(path)
    env.timing, env.profile, env.retries = timing_for(env), "A2", 2
    env.reset(env.all_runs[0])
    env.lv = on("web_port_hop")
    iw = IX["web_port_hop"]
    env.ambiguity = {"q_misid": 0.0, "p_web_relearn": 1.0}
    assert env._retry_ok(i=iw, k=0, tech="cc_bruteforce") is True
    env._timing_retry_fail_p = lambda i: 1.0
    env._draw = {}
    assert env._retry_ok(i=iw, k=0, tech="cc_bruteforce") is False


def test_cli_rejects_ambiguity_with_until_end(tmp_path):
    import subprocess
    r = subprocess.run([sys.executable, str(ROOT / "mtd/multi_mtd_ppo.py"), "--pred", "x", "--effect", "x",
                        "--resources", "x", "--out", str(tmp_path), "--timing-model", "x",
                        "--endpoint-ambiguity", "x"], capture_output=True, text=True)
    assert r.returncode != 0 and "first_contact" in r.stderr


def test_ambiguity_skipped_for_observer():
    env = make_env(SC2)
    env.timing, env.profile, env.breach_rule = timing_for(env), "A2", "last_step"
    env.timing["observe_delay_s"] = 0.0
    env.ambiguity = {"q_misid": 1.0, "p_web_relearn": 0.0}
    assert breach(env, on("mav_port_hop", "web_port_hop")) == 1.0


def test_urs_projection_keeps_to_allowed_levels():
    env = make_env(SC2)
    Uc = np.zeros((M, L, K))
    Uc[IX["rate_limit"], 1:, 0] = [0.1, 0.5, 0.9]          # level 0.75 (index 2) disallowed below
    env.U = {c: Uc for c in mm.CONTEXTS}
    env.scale = np.ones(K)
    env.budgets = np.full(K, 0.6)
    o = env.reset(env.all_runs[0])
    env._mk = env._mk.copy()
    env._mk[:, 1:] = False
    env._mk[IX["rate_limit"]] = [True, True, False, True]
    for seed in range(10):
        env._urs_lv = None
        lv = mm.urs_policy(1)(o, env, np.random.default_rng(seed))
        assert env._mk[np.arange(M), lv].all()
        assert lv[IX["rate_limit"]] in (0, 1)              # 3 is over budget; 2 is not allowed


def test_web_hop_after_recon_keeps_the_recon_identification():
    """A1, q = 1, no staleness: web hop switched on only after the recon's sight -> the recon saw one unknown port
    and identified MAVLink; breach as without ambiguity"""
    env = make_env(SC2)
    env.timing, env.profile, env.breach_rule = timing_for(env), "A1", "last_step"
    env.ambiguity = {"q_misid": 1.0, "p_web_relearn": 0.0}
    env.timing_stale = lambda i, k, tech: False
    env.reset(env.all_runs[0])
    done = False
    while not done:
        lv = on("mav_port_hop") if env.t < 9 else on("mav_port_hop", "web_port_hop")   # sight at w = 8
        _, _, _, done, info = env.step(lv)
    assert info["breach"] == 1.0


def test_wrong_identification_is_kept_when_the_web_hop_goes_off():
    """A1, q = 1, recon with both hops on -> wrong port; web hop off later without a re-scan: still wrong"""
    env = make_env(SC2)
    env.timing, env.profile, env.breach_rule = timing_for(env), "A1", "last_step"
    env.ambiguity = {"q_misid": 1.0, "p_web_relearn": 0.0}
    env.timing_stale = lambda i, k, tech: False
    env.reset(env.all_runs[0])
    done = False
    while not done:
        lv = on("mav_port_hop", "web_port_hop") if env.t < 12 else on("mav_port_hop")
        _, _, _, done, info = env.step(lv)
    assert info["breach"] == 0.0


def test_web_rescans_update_the_mavlink_identification():
    """SC6-like path: web retries re-scan with both hops on (q = 1) -> the later MAVLink step uses a wrong port"""
    path = ["recon_scan", "cc_bruteforce", "mode_inject"]
    env = make_env(path)
    env.timing, env.profile, env.retries, env.breach_rule = timing_for(env), "A2", 2, "last_step"
    env.ambiguity = {"q_misid": 1.0, "p_web_relearn": 0.0}
    env.timing["recon"] = {k: [3.0, 6.0] for k in env.timing["recon"]}        # recon sight at w = 6
    # the web endpoint is stale for the web step only (as the real timing_stale: endpoint check); MAVLink never stale
    env.timing_stale = lambda i, k, tech: mm.MECHS[i] == "web_port_hop" and tech == "cc_bruteforce"
    calls = []
    orig = env._retry_ok
    env._retry_ok = lambda *a, **kw: calls.append(a[2] if len(a) > 2 else kw.get("tech")) or orig(*a, **kw)
    env.reset(env.all_runs[0])
    done = False
    while not done:
        # MAVLink hop only at the recon's sight (w <= 7), both from cc_bruteforce's first window (w = 8)
        lv = on("mav_port_hop") if env.t < 7 else on("mav_port_hop", "web_port_hop")
        _, _, _, done, info = env.step(lv)
    assert "cc_bruteforce" in calls                  # the web retries (re-scans) did run
    assert info["breach"] == 0.0                     # and left a wrong MAVLink identification for mode_inject


def test_a2_retries_a_step_that_failed_on_its_own():
    env = make_env(SC2)
    env.base = {t: 0.5 for t in SC2}
    env.profile, env.retries = "A1", 2
    a1 = breach(env, np.zeros(len(mm.MECHS), dtype=int))
    env.profile = "A2"
    a2 = breach(env, np.zeros(len(mm.MECHS), dtype=int))
    env.retry_base_failures = False                       # registered behaviour: A2 = A1 without mechanisms
    legacy = breach(env, np.zeros(len(mm.MECHS), dtype=int))
    assert legacy == a1 and a2 >= a1


def test_resilience_uses_the_raw_legit_unavailability():
    env = make_env(SC2, S={("rate_limit", 1.0, "mode_inject"): 1.0}, use=0.1)   # 0.1 of each resource per level
    env.scale[:] = 2.0                                    # normalisation must not change Q(t)
    r = mm.evaluate(env, mm.static_policy(on("rate_limit")), reps=1)
    assert r["breach"] == 0.0
    assert r["R"] == pytest.approx(0.9)                   # Q = 1 - 0.1 (raw) while the attack runs


def test_missing_effect_cells_are_flagged_not_zero():
    masks = {"ground": np.ones((len(mm.MECHS), len(mm.LEVELS)), dtype=bool)}
    S = {(m, 1.0, "mode_inject"): 0.5 for m in mm.MECHS}
    miss = mm.missing_effect_cells(S, {"mode_inject": 1.0, "link_flood": 0.0}, {"mode_inject", "link_flood"}, masks)
    assert not [c for c in miss if c[1] == "mode_inject"]
    assert not [c for c in miss if c[1] == "link_flood"]          # base 0: never succeeds, effect irrelevant
    miss = mm.missing_effect_cells(S, {"mode_inject": 1.0}, {"mode_inject", "gps_spoof"}, masks)
    assert {c[2] for c in miss if c[1] == "gps_spoof"} == {"no usable no-MTD rate"}   # no-MTD rate unmeasured
    S.pop(("rate_limit", 1.0, "mode_inject"))
    miss = mm.missing_effect_cells(S, {"mode_inject": 1.0}, {"mode_inject"}, masks)
    assert {c[0].split("@")[0] for c in miss} == {"rate_limit"}


def test_no_mtd_rate_is_per_context(tmp_path):
    """effect_v2: flight_termination succeeds in flight (3/3) but 0/3 on the ground (disarmed); the ground Wi-Fi
    cells then need no measurement and the ground step never succeeds"""
    rows = ([{"mech": "none", "tech": "flight_termination", "achieved": True, "context": "flight"}] * 3
            + [{"mech": "none", "tech": "flight_termination", "achieved": False, "context": "ground"}] * 3
            + [{"mech": "mav_port_hop@1.0", "tech": "flight_termination", "achieved": False, "context": "flight"}] * 3)
    f = tmp_path / "eff.json"
    f.write_text(json.dumps({"rows": rows}))
    S, base = mm.load_effect(str(f))
    bc = mm.load_effect_base_ctx(str(f))
    assert bc == {("flight_termination", "flight"): 1.0, ("flight_termination", "ground"): 0.0}
    assert S[("mav_port_hop", 1.0, "flight_termination")] == 1.0          # against the flight rate, not pooled 0.5
    masks = {"ground": np.ones((len(mm.MECHS), len(mm.LEVELS)), dtype=bool)}
    assert mm.missing_effect_cells(S, base, {"flight_termination"}, masks, bc) == []
    assert mm.missing_effect_cells(S, base, {"flight_termination"}, masks)           # pooled 0.5: would be flagged


def test_mech_rows_use_a_measured_variant_for_a_slot(tmp_path):
    rows = ([{"mech": "none", "tech": "mode_inject", "achieved": True}] * 2
            + [{"mech": "ip_shuffle@1.0", "tech": "mode_inject", "achieved": False}] * 2          # legacy: blocks
            + [{"mech": "ip_shuffle_move@1.0", "tech": "mode_inject", "achieved": True}] * 2)    # move only: not
    f = tmp_path / "eff.json"
    f.write_text(json.dumps({"rows": rows}))
    assert mm.load_effect(str(f))[0][("ip_shuffle", 1.0, "mode_inject")] == 1.0
    mm.MECH_ROWS = {"ip_shuffle": "ip_shuffle_move"}
    try:
        S, _ = mm.load_effect(str(f))
    finally:
        mm.MECH_ROWS = {}
    assert S[("ip_shuffle", 1.0, "mode_inject")] == 0.0 and not any(k[0] == "ip_shuffle_move" for k in S)


def test_force_on_is_a_floor_every_arm_has():
    env = make_env(SC2, S={("src_quarantine", 1.0, "mode_inject"): 1.0})
    none = mm.evaluate(env, mm.static_policy(np.zeros(len(mm.MECHS), dtype=int)), reps=1)
    env.forced = np.zeros(len(mm.MECHS), dtype=int)
    env.forced[mm.MECHS.index("src_quarantine")] = mm.LEVELS.index(1.0)
    forced = mm.evaluate(env, mm.static_policy(np.zeros(len(mm.MECHS), dtype=int)), reps=1)
    assert none["breach"] == 1.0 and forced["breach"] == 0.0
    assert forced["mean_intensity"]["src_quarantine"] > 0


def test_measured_relearn_time_replaces_the_port_rescan_for_that_mechanism():
    env = make_env(SC2)
    env.timing = timing_for(env)
    env.reset(env.all_runs[0])
    i, j = mm.MECHS.index("ip_shuffle"), mm.MECHS.index("mav_port_hop")
    g_ip, g_mav = env._retry_gap(i), env._retry_gap(j)
    env.timing["relearn_s"] = {"ip_shuffle": {"samples": [2.5]}}
    env.reset(env.all_runs[0])
    assert g_ip != 2.5 and env._retry_gap(i) == 2.5 and env._retry_gap(j) == g_mav


def test_unmeasured_levels_can_be_masked():
    env = make_env(SC2, S={("rate_limit", 1.0, "mode_inject"): 1.0})
    lm = np.ones((len(mm.MECHS), len(mm.LEVELS)), dtype=bool)
    i = mm.MECHS.index("rate_limit")
    lm[i, 1:-1] = False                                   # only level 1.0 measured
    env.level_measured = lm
    mk = env.mask(False)
    assert not mk[i, 1:-1].any() and mk[i, -1]


def test_effect_rows_of_another_capability_are_not_pooled(tmp_path):
    rows = ([{"mech": "none", "tech": "mode_inject", "achieved": True}] * 2
            + [{"mech": "mav_port_hop@1.0", "tech": "mode_inject", "achieved": False, "capability": "topports"}] * 2
            + [{"mech": "mav_port_hop@1.0", "tech": "mode_inject", "achieved": True, "capability": "fullscan"}] * 2)
    f = tmp_path / "eff.json"
    f.write_text(json.dumps({"rows": rows}))
    assert mm.load_effect(str(f))[0][("mav_port_hop", 1.0, "mode_inject")] == 0.5          # pooled
    mm.EFFECT_CAPABILITY = "fullscan"
    try:
        assert mm.load_effect(str(f))[0][("mav_port_hop", 1.0, "mode_inject")] == 0.0
    finally:
        mm.EFFECT_CAPABILITY = None


def test_effect_rows_of_another_standing_are_not_pooled(tmp_path):
    # the source ACL stops an outsider but exempts an allow-listed member: the two must never be pooled
    rows = ([{"mech": "none", "tech": "mode_inject", "achieved": True}] * 2
            + [{"mech": "src_quarantine@1.0", "tech": "mode_inject", "achieved": False, "standing": "outsider"}] * 2
            + [{"mech": "src_quarantine@1.0", "tech": "mode_inject", "achieved": True, "standing": "member"}] * 2)
    f = tmp_path / "eff.json"
    f.write_text(json.dumps({"rows": rows}))
    for st, want in (("outsider", 1.0), ("member", 0.0)):
        mm.EFFECT_STANDING = st
        try:
            assert mm.load_effect(str(f))[0][("src_quarantine", 1.0, "mode_inject")] == want
        finally:
            mm.EFFECT_STANDING = None
