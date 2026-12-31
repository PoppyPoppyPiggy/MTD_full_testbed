"""§40 verdict (tools/s40_verdict.py): the §20 rule with the multi-start constant and myopic, small fixtures."""
import json
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import s40_verdict as sv  # noqa: E402

mm = sv.stats_module()
RES = ["cc_cpu_s", "c2_bytes_s", "legit_unavail", "fc_param_writes_per_min"]
PHYS = {"budgets": {"cc_cpu_s": 0.333, "c2_bytes_s": 22800.0, "legit_unavail": 0.002, "fc_param_writes_per_min": 0.0},
        "factor": 1.0, "sensitivity": {"legit_99pct": 0.01}}
FEAS = {k: True for k in RES}


def episodes(n_runs=12, reps=5, seed=0):
    """run ids with flows, half member, half outsider (as the §40 held-out set: run_ep sorted by run)"""
    runs, types_ = [], []
    for i in range(n_runs):
        flow = f"F{i % 6:02d}" if i % 2 else f"SC{i % 4 + 1}"
        rid = f"2026121{i % 10}T0000{i:02d}_{flow}_flight_r{i % 3}"
        runs += [rid] * reps
        types_ += [("member_active" if i < n_runs // 2 else "outsider_active")] * reps
    return runs, types_


def ev(R, breach, runs, types_, use=None, feasible=True):
    R, breach = np.asarray(R, float), np.asarray(breach, int)
    return {"R": float(R.mean()), "breach": float(breach.mean()), "R_ep": R.tolist(), "breach_ep": breach.tolist(),
            "run_ep": list(runs), "type_ep": list(types_), "resource_use": use or {k: 0.1 for k in RES},
            "feasible": {k: bool(feasible) for k in RES}, "feasible_all": bool(feasible),
            "by_type": None, "mean_intensity": {}}


def fixture(tmp, arm="fix_mix0.5", gap=0.05, base_feasible=True, with_ms=True, with_ep=True):
    runs, types_ = episodes()
    rng = np.random.default_rng(1)
    n = len(runs)
    base_R = np.clip(0.9 + 0.02 * rng.standard_normal(n), 0, 1)
    ppo = ev(np.clip(base_R + gap, 0, 1), np.zeros(n), runs, types_)
    my = ev(base_R, (rng.random(n) < 0.05).astype(int), runs, types_)
    const = ev(base_R - 0.01, (rng.random(n) < 0.05).astype(int), runs, types_, feasible=base_feasible)
    nomtd = ev(base_R - 0.2, np.ones(n), runs, types_)
    nomtd.pop("feasible"), nomtd.pop("feasible_all")
    he = {k: v for k, v in ppo.items() if k != "breach_ep"}           # as the merged report stores it
    rep = {"resources": RES, "baselines": {"myopic_rate_f1.0": {"myopic_rate": my}, "no_mtd": nomtd},
           "ppo": {"1.0": {"selection": {"rule": "median"}, "selected_median": {"seed": 6, "heldout_eval": he}}}}
    d = tmp / "train" / arm / "merged"
    d.mkdir(parents=True)
    (d / "multi_mtd_ppo_report.json").write_text(json.dumps(rep))
    (tmp / "const").mkdir(exist_ok=True)
    ms_heldout = {k: const[k] for k in ("breach", "R", "by_type", "resource_use", "feasible", "feasible_all")}
    if with_ms:
        (tmp / "const" / f"multistart_{arm}.json").write_text(json.dumps(
            {"winner": {"start": "registered", "rho": {"ip_shuffle": 0.01}, "static": {"src_quarantine": 1.0},
                        "heldout": ms_heldout}}))
    (tmp / "ep").mkdir(exist_ok=True)
    if with_ep:
        cm = dict(const, start="registered", rho={"ip_shuffle": 0.01}, static={"src_quarantine": 1.0})
        (tmp / "ep" / f"{arm}.json").write_text(json.dumps(
            {"ppo": ppo, "constant_ms": cm, "scenario_of_run": {r: sv.flow_of_run(r) for r in runs}}))
    return tmp


def edit_json(f, fn):
    d = json.loads(f.read_text())
    fn(d)
    f.write_text(json.dumps(d))


def run(tmp, arm="fix_mix0.5"):
    return sv.verdict_arm(mm, arm, tmp / "train", tmp / "const", tmp / "ep", PHYS)


# ---------------------------------------------------------------------------------------------- Holm, rule
def test_holm_step_down():
    assert mm.holm({"a": 0.01, "b": 0.04}) == pytest.approx({"a": 0.02, "b": 0.04})
    assert mm.holm({"a": 0.03, "b": 0.02}) == pytest.approx({"a": 0.04, "b": 0.04})     # monotone
    assert mm.holm({"a": 0.6, "b": 0.7}) == pytest.approx({"a": 1.0, "b": 1.0})          # capped at 1


def comp(diff=0.02, lo=0.005, p_holm=0.01, bub=0.0):
    return {"ppo_R": 0.99, "baseline_R": 0.99 - diff, "mean_diff": diff, "ci95_cluster": [lo, diff + 0.01],
            "ci975_cluster": [lo, diff + 0.02], "p_cluster": p_holm / 2, "p_holm": p_holm,
            "breach_diff": {"mean_diff": 0.0, "ci95_cluster": [-0.01, bub]}}


@pytest.mark.parametrize("kw, ppo_f, base_f, ok", [
    ({}, True, True, True),
    ({"diff": 0.01}, True, True, True),             # dR >= 0.01 (boundary passes)
    ({"diff": 0.0099}, True, True, False),
    ({"bub": 0.02}, True, True, True),              # breach upper bound <= +0.02 (boundary passes)
    ({"bub": 0.0201}, True, True, False),
    ({"p_holm": 0.05}, True, True, False),          # p_holm < 0.05 strictly
    ({"lo": 0.0}, True, True, False),               # 97.5 % cluster lower bound > 0 strictly
    ({}, False, True, False),                       # PPO infeasible
    ({}, True, False, False),                       # comparator infeasible
])
def test_decision_rule_edges(kw, ppo_f, base_f, ok):
    row = sv.judge_comparison(comp(**kw), ppo_f, base_f)
    assert row["ppo_better"] is ok
    assert row["checks"]["ppo_feasible"] is ppo_f and row["checks"]["baseline_feasible"] is base_f


# ---------------------------------------------------------------------------------------------- end to end
def test_clear_win_is_claimed_and_myopic_holm_family_of_two(tmp_path):
    r = run(fixture(tmp_path))
    assert r["status"] == "complete" and r["claim"] is True
    c = r["comparisons"]
    assert set(c) == {"constant_rate", "myopic_rate"}
    assert c["myopic_rate"]["R_diff"] == pytest.approx(0.05, abs=1e-3)
    # Holm over exactly the two comparisons
    ps = {k: c[k]["p_cluster"] for k in c}
    assert {k: c[k]["p_holm"] for k in c} == pytest.approx(mm.holm(ps))
    assert r["heldout_runs_by_type"] == {"member_active": 6, "outsider_active": 6}
    mb = c["myopic_rate"]["member_breach_diff"]
    assert mb["n_episodes"] == 30 and mb["ci95_flow"][0] <= mb["mean_diff"] <= mb["ci95_flow"][1]


def test_no_gap_is_not_confirmed(tmp_path):
    r = run(fixture(tmp_path, gap=0.0))
    assert r["status"] == "complete" and r["claim"] is False and r["verdict"].startswith("not confirmed")


def test_infeasible_constant_blocks_the_claim(tmp_path):
    r = run(fixture(tmp_path, base_feasible=False))
    assert r["comparisons"]["constant_rate"]["ppo_better"] is False
    assert r["comparisons"]["myopic_rate"]["ppo_better"] is True
    assert r["claim"] is False and "passes only (b) myopic" in r["verdict"]


@pytest.mark.parametrize("ms, ep", [(False, True), (True, False), (False, False)])
def test_missing_inputs_are_incomplete_not_a_verdict(tmp_path, ms, ep):
    r = run(fixture(tmp_path, with_ms=ms, with_ep=ep))
    assert r["status"] == "incomplete" and "comparisons" not in r and r["missing"]
    assert "myopic" in r["policies"] and "ppo" in r["policies"]


def test_missing_report(tmp_path):
    (tmp_path / "train").mkdir()
    assert run(tmp_path)["status"] == "missing report"


def test_episode_file_must_match_report(tmp_path):
    t = fixture(tmp_path)
    f = t / "ep" / "fix_mix0.5.json"
    e = json.loads(f.read_text())
    e["ppo"]["R_ep"][0] += 0.1
    f.write_text(json.dumps(e))
    with pytest.raises(SystemExit):
        run(t)


REP = ("train", "fix_mix0.5", "merged", "multi_mtd_ppo_report.json")


@pytest.mark.parametrize("field, value", [("R", 0.5), ("breach", 0.9), ("rho", {"ip_shuffle": 0.02}),
                                          ("static", {"src_quarantine": 1.0, "rate_limit": 0.5})])
def test_winner_in_episode_file_must_equal_multistart(tmp_path, field, value):
    t = fixture(tmp_path)
    edit_json(t / "ep" / "fix_mix0.5.json", lambda d: d["constant_ms"].__setitem__(field, value))
    r = run(t)
    assert r["status"] == "incomplete" and field in r["verdict"] and "comparisons" not in r


def test_myopic_none_is_incomplete(tmp_path):
    t = fixture(tmp_path)
    edit_json(t.joinpath(*REP), lambda d: d["baselines"]["myopic_rate_f1.0"].__setitem__("myopic_rate", None))
    r = run(t)
    assert r["status"] == "incomplete" and "myopic" in r["verdict"] and "myopic" not in r["policies"]


def test_worker_failure_is_incomplete(tmp_path):
    t = fixture(tmp_path)
    r = sv.verdict_arm(mm, "fix_mix0.5", t / "train", t / "const", t / "ep", PHYS, worker_rc=1)
    assert r["status"] == "incomplete" and "worker failed" in r["verdict"]
    r = sv.verdict_arm(mm, "fix_mix0.5", t / "train", t / "const", t / "ep", PHYS, worker_rc=0)
    assert r["status"] == "complete"


def test_myopic_block_must_match_the_report(tmp_path):
    t = fixture(tmp_path)
    e = json.loads((t / "ep" / "fix_mix0.5.json").read_text())["ppo"]
    rep = json.loads(t.joinpath(*REP).read_text())
    my = rep["baselines"]["myopic_rate_f1.0"]["myopic_rate"]
    good = mm.paired_R(e["R_ep"], my["R_ep"], clusters=my["run_ep"])
    good["breach_diff"] = mm.paired(e["breach_ep"], my["breach_ep"], clusters=my["run_ep"])
    edit_json(t.joinpath(*REP), lambda d: d["ppo"]["1.0"]["selected_median"].__setitem__(
        "paired_R_vs", {"myopic_rate": good}))
    r = run(t)
    assert r["status"] == "complete" and all(r["check_myopic_matches_report"].values())
    edit_json(t.joinpath(*REP), lambda d: d["ppo"]["1.0"]["selected_median"]["paired_R_vs"]["myopic_rate"]
              .__setitem__("p_cluster", good["p_cluster"] + 0.01))
    r = run(t)
    assert r["status"] == "incomplete" and r["check_myopic_matches_report"]["p_cluster"] is False
    assert "comparisons" not in r and "claim" not in r and "comparisons_unchecked" in r


def test_reeval_skips_arms_without_multistart(tmp_path, capsys, monkeypatch):
    t = fixture(tmp_path, with_ms=False, with_ep=False)
    monkeypatch.setattr(sv.subprocess, "Popen", lambda *a, **k: pytest.fail("no worker may start"))
    rc = sv.reeval(["fix_mix0.5"], t / "train", t / "const", t / "ep", jobs=1)
    assert rc == {"fix_mix0.5": "skipped: no multi-start winner"} and "skipping fix_mix0.5" in capsys.readouterr().out
    r = sv.verdict_arm(mm, "fix_mix0.5", t / "train", t / "const", t / "ep", PHYS, worker_rc=rc["fix_mix0.5"])
    assert r["status"] == "incomplete" and "multi-start winner" in r["verdict"]


# ---------------------------------------------------------------------------------------------- pieces
def test_member_breach_flow_bootstrap_matches_cluster_boot():
    runs, types_ = episodes()
    n = len(runs)
    p = ev(np.ones(n), np.r_[np.ones(10), np.zeros(n - 10)], runs, types_)
    b = ev(np.ones(n), np.zeros(n), runs, types_)
    flows = [sv.flow_of_run(r) for r in runs]
    out = sv.member_breach_diff(mm, p, b, flows)
    m = np.array(types_) == "member_active"
    ref = mm.cluster_boot((np.asarray(p["breach_ep"]) - 0)[m], [f for f, k in zip(flows, m) if k], 5000, 2026)
    assert out["ci95_flow"] == ref["ci95_cluster"] and out["mean_diff"] == pytest.approx(10 / 30)
    assert sv.member_breach_diff(mm, ev([1], [0], ["r_F01_x"], ["outsider_active"]),
                                 ev([1], [0], ["r_F01_x"], ["outsider_active"]), ["F01"]) is None


def test_physical_units_and_sensitivity_budgets():
    use = {"cc_cpu_s": 0.5, "c2_bytes_s": 0.06, "legit_unavail": 4.0, "fc_param_writes_per_min": 0.0}
    s = sv.summary({"resource_use": use, "R": 1.0, "breach": 0.0}, sv.phys_vector(RES, PHYS), RES, PHYS)
    up = s["resource_use_physical"]
    assert up["cc_cpu_s"] == pytest.approx(0.1665) and up["c2_bytes_s"] == pytest.approx(1368.0)
    assert up["legit_unavail"] == pytest.approx(0.008)
    assert s["sensitivity"]["sik_c2_1315_Bps"]["feasible_strict"] is False       # 1368 > 1315
    assert s["sensitivity"]["sik_c2_1315_Bps"]["feasible_tol2pct"] is False      # 1368 > 1341.3
    assert s["sensitivity"]["legit_99pct_0.01"]["feasible_strict"] is True


def test_flow_of_run_and_reachable_flows():
    assert sv.flow_of_run("20261216T051843_F01_flight_r0") == "F01"
    assert sv.flow_of_run("20261225T132141_s4_F02_flight_none_wifi_A2_r0") == "F02"
    assert sv.flow_of_run("20261226T163040_s1_SC1_mission_hijack_flight") == "SC1"
    nm = {"type_ep": ["member_active"] * 4 + ["outsider_active"], "breach_ep": [1, 0, 0, 0, 1]}
    reach, rate = sv.reachable_flows(nm, ["A", "A", "B", "B", "C"])
    assert reach == {"A"} and rate == {"A": 0.5, "B": 0.0}


def test_worker_argv_moves_out_to_scratch():
    job = {"cmd": ["py", "phys_budget.py", "/code", "/patch.json", "/phys.json", "--", "--budgets", "1.0",
                   "--out", "/runs/s40/train/x/seed0", "--seed-list", "0"]}
    code, patch, phys, argv = sv.worker_argv(job, "/tmp/scratch")
    assert (str(code), str(patch), str(phys)) == ("/code", "/patch.json", "/phys.json")
    assert argv[argv.index("--out") + 1] == "/tmp/scratch" and job["cmd"][9] == "/runs/s40/train/x/seed0"


def fake_sim(ppo_ev, const_ev, cont):
    calls = []
    MECHS = ["ip_shuffle", "mav_port_hop", "src_quarantine", "rate_limit"]

    def evaluate(env, pol, budgets=None):
        calls.append(pol)
        return ppo_ev if pol[0] == "ppo" else const_ev
    fmm = types.SimpleNamespace(MECHS=MECHS, evaluate=evaluate, run_scenario=lambda g: "SC9")
    frp = types.SimpleNamespace(rate_policy=lambda net, greedy: ("ppo", net, greedy),
                                constant_rate_policy=lambda rho, lv: ("const", rho, lv))
    env = types.SimpleNamespace(mov=[0, 1], cont=[3] if cont else [],
                                test_runs=[pd.DataFrame({"run_id": ["r_SC9_a"]})])
    return fmm, frp, env, calls


@pytest.mark.parametrize("cont", [True, False])
def test_collect_reproduces_and_rebuilds_the_winner(cont):
    runs, types_ = ["r_SC9_a"] * 2, ["member_active"] * 2
    p = ev([0.9, 1.0], [0, 0], runs, types_)
    c = ev([0.8, 1.0], [1, 0], runs, types_)
    rep = {"ppo": {"1.0": {"selected_median": {"seed": 6, "heldout_eval": {k: v for k, v in p.items()
                                                                           if k != "breach_ep"}}}}}
    ms = {"winner": {"rho": {"ip_shuffle": 0.02}, "static": {"src_quarantine": 1.0, "rate_limit": 3.0 if not cont
                                                              else 0.47}, "heldout": c}}
    fmm, frp, env, calls = fake_sim(p, c, cont)
    pt = {"net": "NET", "seed": 6, "ev": {"greedy": {"breach_ep": [0, 0]}}}
    out = sv.collect(fmm, frp, env, np.ones(4), rep, ms, "x.pt", lambda f: pt)
    assert all(out["checks"].values()) and out["scenario_of_run"] == {"r_SC9_a": "SC9"}
    _, rho, lv = calls[1]
    assert rho == [0.02, 0.0]
    assert (lv.dtype.kind == "f") is cont and lv[3] == (0.47 if cont else 3)
    # a winner that does not reproduce its stored held-out result stops the worker
    bad = dict(ms, winner=dict(ms["winner"], heldout=dict(c, R=0.5)))
    with pytest.raises(SystemExit):
        sv.collect(fmm, frp, env, np.ones(4), rep, bad, "x.pt", lambda f: pt)
    # the PPO's per-episode breach must equal the .pt's stored greedy breach_ep exactly (and must be there)
    for ev_ in ({"greedy": {"breach_ep": [0, 1]}}, {"greedy": {}}):
        with pytest.raises(SystemExit):
            sv.collect(fmm, frp, env, np.ones(4), rep, ms, "x.pt", lambda f: dict(pt, ev=ev_))
