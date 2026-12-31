"""§42 verdict (tools/s42_verdict.py): the §40 rule per condition via tools/s40_verdict.py, small fixtures."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "tools"), str(HERE)]
import s40_verdict as v40  # noqa: E402
import s42_verdict as v42  # noqa: E402
import test_s40_verdict as t40  # noqa: E402   (fixtures of the §40 verdict tests)

mm = t40.mm
PY = "/home/user/tifs/.venv_gpu/bin/python"
COND = "mix0.25"
CTI, NOCTI = f"fix_{COND}", f"fix_{COND}_noCTI"


def seed_cmd(phys, hook=(), out="/runs/x/seed0"):
    return [PY, *hook, "/t/phys_budget.py", "/code", "/patch.json", str(phys), "--", "--budgets", "1.0",
            "--out", out, "--seed-list", "0"]


def setup(tmp, gap_cti=0.05, gap_nocti=0.0, with_ms=True, with_ep=True, phys_job=None, drop_job=None):
    t40.fixture(tmp, arm=CTI, gap=gap_cti, with_ms=with_ms, with_ep=with_ep)
    t40.fixture(tmp, arm=NOCTI, gap=gap_nocti)
    phys = tmp / "phys.json"
    phys.write_text(json.dumps(t40.PHYS))
    hook = ("/t/s42_hooks.py", "--drop-types", drop_job) if drop_job else ()
    jobs = [{"name": f"{a}_s0", "cmd": seed_cmd(phys_job or phys, hook), "cwd": "/"} for a in (CTI, NOCTI)]
    (tmp / "train" / "jobs.jsonl").write_text("\n".join(json.dumps(j) for j in jobs) + "\n")
    (tmp / "conditions.json").write_text(json.dumps({"trained": {COND: {
        "mix": "outsider_active:0.75,member_active:0.25", "phys_budget": str(phys), "drop_types": None,
        "seeds": [0, 1, 2], "arms": [CTI, NOCTI]}}, "eval_only": {}}))
    return tmp


def args(tmp, *extra):
    return ["--train-dir", str(tmp / "train"), "--eval-dir", str(tmp / "eval"), "--const-dir", str(tmp / "const"),
            "--episodes-dir", str(tmp / "ep"), "--conditions", str(tmp / "conditions.json"), *extra]


def run_main(tmp, *extra):
    out = tmp / "out" / "v.json"
    rc = v42.main(args(tmp, "--out", str(out), *extra))
    return rc, json.loads(out.read_text()), out.with_suffix(".md").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------------------------- job plumbing
def test_worker_argv_strips_the_hook_prefix_and_moves_out():
    for hook, opts in (((), {}), (("/t/s42_hooks.py", "--drop-types", "member_active"), {"drop-types": "member_active"}),
                       (("/t/s42_hooks.py", "--reeval-from", "/runs/s40/seed0"), {"reeval-from": "/runs/s40/seed0"})):
        job = {"name": "a_s0", "cmd": seed_cmd("/phys.json", hook)}
        code, patch, phys, argv, o = v42.worker_argv(job, "/tmp/scratch")
        assert (str(code), str(patch), str(phys)) == ("/code", "/patch.json", "/phys.json") and o == opts
        assert argv[argv.index("--out") + 1] == "/tmp/scratch" and "/runs/x/seed0" in job["cmd"]
        assert argv == ["--budgets", "1.0", "--out", "/tmp/scratch", "--seed-list", "0"]
    with pytest.raises(SystemExit):
        v42.job_parts({"name": "x", "cmd": [PY, "/t/const_multistart.py", "/code", "/p", "/r", "/f", "--"]})


def test_arm_table_phys_per_condition_and_consistency(tmp_path):
    t = setup(tmp_path)
    tab = v42.arm_table(t / "conditions.json", t / "train", t / "eval", t / "train" / "jobs.jsonl", None, None)
    assert tab[CTI]["phys"] == str(t / "phys.json") and tab[CTI]["cti"] and not tab[NOCTI]["cti"]
    assert tab[CTI]["condition"] == tab[NOCTI]["condition"] == COND and tab[CTI]["seeds"] == 3
    # the seed job must use the condition's budget file and the same --drop-types
    t2 = setup(tmp_path / "b", phys_job="/other.json")
    with pytest.raises(SystemExit, match="PHYS_JSON"):
        v42.arm_table(t2 / "conditions.json", t2 / "train", t2 / "eval", t2 / "train" / "jobs.jsonl")
    t3 = setup(tmp_path / "c", drop_job="member_active")
    with pytest.raises(SystemExit, match="drop-types"):
        v42.arm_table(t3 / "conditions.json", t3 / "train", t3 / "eval", t3 / "train" / "jobs.jsonl")


def test_eval_only_arm_takes_dir_and_phys_from_its_job(tmp_path):
    c = {"trained": {}, "eval_only": {"retries5": {"arms": ["eval_retries5_fix_mix0.5"]}}}
    (tmp_path / "c.json").write_text(json.dumps(c))
    job = {"name": "eval_retries5_fix_mix0.5_s0",
           "cmd": seed_cmd("/s40_phys.json", ("/t/s42_hooks.py", "--reeval-from", "/runs/s40/seed0"))}
    (tmp_path / "jobs.jsonl").write_text(json.dumps(job) + "\n")
    tab = v42.arm_table(tmp_path / "c.json", "/tr", "/ev", tmp_path / "jobs.jsonl")
    t = tab["eval_retries5_fix_mix0.5"]
    assert t["dir"] == "/ev" and t["phys"] == "/s40_phys.json" and t["kind"] == "eval_only" and t["seeds"] == 10
    assert t["hooks"] == {"reeval-from": "/runs/s40/seed0"}
    with pytest.raises(SystemExit):           # an arm outside §42 needs --phys
        v42.arm_table(tmp_path / "c.json", "/tr", "/ev", None, None, ["fix_mix0.5"])


# ---------------------------------------------------------------------------------------------- labels, power
def verdict(lo_hi_c, lo_hi_m, claim=False):
    return {"claim": claim, "comparisons": {"constant_rate": {"R_ci975_cluster": lo_hi_c},
                                            "myopic_rate": {"R_ci975_cluster": lo_hi_m}}}


def test_labels():
    assert v42.label_of(verdict([0.01, 0.05], [0.02, 0.04], True)) == (v42.LABEL_WIN, [])
    assert v42.label_of(verdict([-0.05, -0.001], [-0.01, 0.02])) == (v42.LABEL_LOSE, ["constant_rate"])
    assert v42.label_of(verdict([-0.05, -0.001], [-0.03, -0.01])) == (v42.LABEL_LOSE, ["constant_rate", "myopic_rate"])
    assert v42.label_of(verdict([-0.016, 0.0], [-0.016, 0.0])) == (v42.LABEL_NC, [])      # §40: upper bound 0
    assert v42.label_of(verdict([0.001, 0.02], [0.001, 0.02])) == (v42.LABEL_NC, [])      # rule not passed


def test_informative_runs_definition():
    run = ["a"] * 3 + ["b"] * 3 + ["c"] * 3
    typ = ["member_active"] * 6 + ["outsider_active"] * 3
    one = np.ones(9)
    p = {"run_ep": run, "R_ep": one.tolist()}
    nm = {"run_ep": run, "R_ep": np.r_[1, 0.5, 1, 1, 1, 1, 1, 1, 1].tolist()}       # only no-MTD < 1 on a
    c = {"run_ep": run, "R_ep": np.r_[1, 1, 1, 1, 1, 0.9, 1, 1, 1].tolist()}        # constant < 1 on b
    out = v42.informative_runs({"ppo": p, "no_mtd": nm, "constant_multistart": c}, run, typ)
    assert out["n_informative"] == 2 and out["informative_runs"] == ["a", "b"]
    assert out["informative_by_type"] == {"member_active": 2} and out["n_heldout_runs"] == 3
    assert out["n_runs_where_policies_differ"] == 2
    with pytest.raises(SystemExit):
        v42.informative_runs({"ppo": p, "x": {"run_ep": run[::-1], "R_ep": one.tolist()}}, run, typ)


# ---------------------------------------------------------------------------------------------- end to end
def test_condition_map_win_and_not_confirmed_and_reuse_is_verbatim(tmp_path):
    t = setup(tmp_path, gap_cti=0.05, gap_nocti=0.0)
    rc, res, md = run_main(t)
    assert rc == 0 and res["status"] == "complete"
    row = res["condition_map"][COND]
    assert row["CTI"]["label"] == v42.LABEL_WIN and row["noCTI"]["label"] == v42.LABEL_NC
    assert row["noCTI"]["text"].startswith(v42.NOT_CONFIRMED_TEXT)
    assert row["CTI"]["informative_runs"] == 12 and row["CTI"]["heldout_runs"] == 12      # fixture R < 1 everywhere
    nomtd = json.loads((t / "train" / CTI / "merged" / "multi_mtd_ppo_report.json").read_text())["baselines"]["no_mtd"]
    assert row["CTI"]["max_gain_over_no_mtd"] == pytest.approx(1 - np.mean(nomtd["R_ep"]))
    # the per-arm result is s40_verdict.verdict_arm's, untouched, with the condition's physical budget
    for arm in (CTI, NOCTI):
        ref = v40.verdict_arm(mm, arm, t / "train", t / "const", t / "ep", t40.PHYS)
        got = {k: v for k, v in res["arms"][arm].items() if k != "s42"}
        assert json.dumps(got, sort_keys=True, default=float) == json.dumps(ref, sort_keys=True, default=float)
    # CTI - noCTI: the same paired_R on the two PPO episode vectors
    a = json.loads((t / "ep" / f"{CTI}.json").read_text())["ppo"]
    b = json.loads((t / "ep" / f"{NOCTI}.json").read_text())["ppo"]
    ref = mm.paired_R(a["R_ep"], b["R_ep"], clusters=a["run_ep"])
    d = row["cti_minus_nocti"]
    assert d["status"] == "complete" and d["R_diff"] == pytest.approx(ref["mean_diff"]) and d["R_ci95_cluster"] == \
        ref["ci95_cluster"] and d["p_cluster"] == ref["p_cluster"] and d["member_breach_diff"]["n_episodes"] == 30
    # wording: never "equivalent"; the power note and the counts are there
    assert "equivalent" not in md.replace('never "equivalent"', "") and "동등" not in md
    assert "3 seeds" in md and "12 of 12" in md and "| mix0.25 | CTI" in md


def test_loses_when_an_upper_bound_is_below_zero(tmp_path):
    t = setup(tmp_path, gap_cti=-0.08)
    rc, res, _ = run_main(t, "--arms", CTI)
    r = res["condition_map"][COND]["CTI"]
    assert rc == 0 and r["label"] == v42.LABEL_LOSE and set(r["loses_vs"]) == {"constant_rate", "myopic_rate"}
    assert res["condition_map"][COND]["noCTI"] == {"status": "not requested"}
    assert "cti_minus_nocti" not in res["condition_map"][COND]


@pytest.mark.parametrize("ms, ep", [(False, True), (True, False)])
def test_missing_multistart_or_episodes_is_missing_and_nonzero(tmp_path, ms, ep):
    t = setup(tmp_path, with_ms=ms, with_ep=ep)
    rc, res, md = run_main(t)
    assert rc == 1 and res["arms"][CTI]["s42"]["status"] == "missing" and res["arms"][CTI]["s42"]["label"] is None
    assert res["status"] == {"not_complete": {CTI: "missing"}}
    assert res["condition_map"][COND]["cti_minus_nocti"]["status"].startswith("not computed")
    assert res["arms"][NOCTI]["s42"]["status"] == "complete"


def test_missing_report_and_missing_inputs_fail(tmp_path):
    t = setup(tmp_path)
    (t / "train" / NOCTI / "merged" / "multi_mtd_ppo_report.json").unlink()
    rc, res, _ = run_main(t)
    assert rc == 1 and res["arms"][NOCTI]["s42"]["status"] == "missing"
    with pytest.raises(SystemExit, match="input missing"):
        v42.main(args(t, "--out", str(t / "o.json"), "--jobs-file", str(t / "nope.jsonl")))


def test_reeval_cap_and_skips(tmp_path, monkeypatch):
    t = setup(tmp_path, with_ms=False, with_ep=False)
    tab = v42.arm_table(t / "conditions.json", t / "train", t / "eval", t / "train" / "jobs.jsonl")
    with pytest.raises(SystemExit):
        v42.reeval(tab, [CTI], t / "train" / "jobs.jsonl", t / "const", t / "ep", jobs=9)
    started = []
    monkeypatch.setattr(v42.subprocess, "Popen", lambda cmd, **k: started.append(cmd) or
                        type("P", (), {"poll": lambda s: 0, "wait": lambda s: 0})())
    rc = v42.reeval(tab, [CTI, NOCTI], t / "train" / "jobs.jsonl", t / "const", t / "ep", jobs=2, force=True)
    assert rc[CTI] == "skipped: no multi-start winner" and rc[NOCTI] == 0
    cmd = started[0]
    assert cmd[:3] == ["nice", "-n", "10"] and cmd[cmd.index("--worker") + 1] == NOCTI
    assert cmd[cmd.index("--worker-report-dir") + 1] == str(t / "train")


def test_dry_check_flags_missing_pt(tmp_path, capsys):
    t = setup(tmp_path)
    rc = v42.main(args(t, "--dry-check"))
    plan = json.loads(capsys.readouterr().out.split("\ndry-check:")[0])
    assert rc == 1 and "ppo_pt_ok" in plan[CTI]["not_ready"] and "code_ok" in plan[CTI]["not_ready"]
    assert plan[CTI]["phys_job_equals_condition"] is True and plan[CTI]["multistart_has_winner"] is True
