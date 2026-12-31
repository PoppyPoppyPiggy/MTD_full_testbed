"""§42: the condition-analysis job files (tools/s42_jobs.py) and the budget variants."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import phys_budget as pb  # noqa: E402

S40 = Path("/home/user/tifs/runs/s40/train/jobs.jsonl")
J42 = Path("/home/user/tifs/runs/s42/train/jobs.jsonl")
MS42 = Path("/home/user/tifs/runs/s42/train/ms_jobs.jsonl")
pytestmark = pytest.mark.skipif(not (S40.exists() and J42.exists()), reason="needs runs/s40 and runs/s42 job files")
RES = ["cc_cpu_s", "c2_bytes_s", "legit_unavail", "fc_param_writes_per_min"]
FIX = ["--gae-lambda", "1.0", "--eps-per-iter", "64", "--rate-logprob", "clipped", "--rate-init-std", "0.5"]
MIX = {"mix0.00": "outsider_active:1.0", "mix0.25": "outsider_active:0.75,member_active:0.25",
       "mix0.75": "outsider_active:0.25,member_active:0.75"}
BUDF = {"mix0.5_ball0.5": "all_x0.5", "mix0.5_ball2": "all_x2", "mix0.5_bc2x0.5": "c2_x0.5", "mix0.5_bc2x2": "c2_x2"}
CONDS = list(MIX) + list(BUDF)
# flags a §42 job may change relative to its §40 source job
CHANGED = {"--attack-surface-mix", "--seeds", "--out", "--from-seed-dirs", "--retries"}


def load(p):
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


def args_of(cmd):
    return cmd[cmd.index("--", cmd.index(next(c for c in cmd if c.endswith("phys_budget.py")))) + 1:]


def val(a, f):
    return a[a.index(f) + 1] if f in a else None


def flagmap(a):
    """argv -> {flag: value or True}; positional values follow their flag"""
    out, i = {}, 0
    while i < len(a):
        if i + 1 < len(a) and not a[i + 1].startswith("--"):
            out[a[i]] = a[i + 1]; i += 2
        else:
            out[a[i]] = True; i += 1
    return out


@pytest.fixture(scope="module")
def jobs():
    return {j["name"]: j for j in load(J42)}


@pytest.fixture(scope="module")
def s40():
    return {j["name"]: j for j in load(S40)}


def test_counts(jobs):
    seeds = [n for n in jobs if not n.startswith("eval_") and not n.endswith("_merge")]
    merges = [n for n in jobs if not n.startswith("eval_") and n.endswith("_merge")]
    ev = [n for n in jobs if n.startswith("eval_")]
    assert len(seeds) == 42 and len(merges) == 14 and len(ev) == 22
    assert len(jobs) == len(load(J42))                       # unique names
    for c in CONDS:
        for cti in ("", "_noCTI"):
            assert {f"fix_{c}{cti}_s{s}" for s in range(3)} <= set(jobs) and f"fix_{c}{cti}_merge" in jobs


def test_only_the_factor_changes(jobs, s40):
    for c in CONDS:
        for cti in ("", "_noCTI"):
            for s in list(range(3)) + ["merge"]:
                nm = f"fix_{c}{cti}_s{s}" if s != "merge" else f"fix_{c}{cti}_merge"
                src = s40[f"fix_mix0.5{cti}_s{s}" if s != "merge" else f"fix_mix0.5{cti}_merge"]
                a, b = flagmap(args_of(jobs[nm]["cmd"])), flagmap(args_of(src["cmd"]))
                assert {k for k in set(a) | set(b) if a.get(k) != b.get(k)} <= CHANGED, nm
                assert jobs[nm]["cwd"] == src["cwd"] == "/home/user/tifs/wt_d35/dvd_lite/dvd_attacks_lpc"
                al = args_of(jobs[nm]["cmd"])
                assert al[-len(FIX):] == FIX and val(al, "--breach-rule") == "last_step"
                assert val(al, "--budgets") == "1.0" and val(al, "--seeds") == "3"
                assert val(al, "--resources") == "/home/user/tifs/runs/s40/inputs/resources_e_s39c.json"
                assert ("--obs-mask" in al and val(al, "--obs-mask") == "cti") == (cti == "_noCTI")
                assert val(al, "--retries") is None
                mix = MIX.get(c, "outsider_active:0.5,member_active:0.5")
                assert val(al, "--attack-surface-mix") == mix
                cmd = jobs[nm]["cmd"]
                i = next(k for k, v in enumerate(cmd) if v.endswith("phys_budget.py"))
                assert cmd[i + 2] == "/home/user/tifs/runs/s39d/plearn_patch_s39d.json"
                phys = cmd[i + 3]
                if c in BUDF:
                    assert phys.endswith(f"docs/s42_budgets/{BUDF[c]}.json")
                else:
                    assert phys.endswith("docs/s40_phys_budget.json")
                hooked = "--drop-types" in cmd[:i]
                assert hooked == (c == "mix0.00")
                if hooked:
                    assert cmd[cmd.index("--drop-types") + 1] == "member_active"
                if s == "merge":
                    assert val(al, "--seed-list") is None and "--skip-baselines" not in al
                    dirs = val(al, "--from-seed-dirs").split(",")
                    assert dirs == [f"/home/user/tifs/runs/s42/train/fix_{c}{cti}/seed{k}" for k in range(3)]
                    assert val(al, "--out") == f"/home/user/tifs/runs/s42/train/fix_{c}{cti}/merged"
                    assert jobs[nm]["deps"] == [f"fix_{c}{cti}_s{k}" for k in range(3)]
                else:
                    assert val(al, "--seed-list") == str(s) and "--skip-baselines" in al
                    assert val(al, "--out") == f"/home/user/tifs/runs/s42/train/fix_{c}{cti}/seed{s}"
                    assert jobs[nm]["deps"] == []


def test_eval_only_retries5(jobs, s40):
    for cti in ("", "_noCTI"):
        tag = f"eval_retries5_fix_mix0.5{cti}"
        for s in range(10):
            j = jobs[f"{tag}_s{s}"]
            cmd = j["cmd"]
            assert cmd[cmd.index("--reeval-from") + 1] == f"/home/user/tifs/runs/s40/train/fix_mix0.5{cti}/seed{s}"
            a, b = flagmap(args_of(cmd)), flagmap(args_of(s40[f"fix_mix0.5{cti}_s{s}"]["cmd"]))
            assert {k for k in set(a) | set(b) if a.get(k) != b.get(k)} == {"--retries", "--out"}
            assert a["--retries"] == "5" and a["--seeds"] == "10"
        m = jobs[f"{tag}_merge"]
        assert "s42_hooks.py" not in " ".join(m["cmd"])
        a, b = flagmap(args_of(m["cmd"])), flagmap(args_of(s40[f"fix_mix0.5{cti}_merge"]["cmd"]))
        assert {k for k in set(a) | set(b) if a.get(k) != b.get(k)} == {"--retries", "--out", "--from-seed-dirs"}
        assert a["--from-seed-dirs"].split(",") == [f"/home/user/tifs/runs/s42/eval/{tag}/seed{s}" for s in range(10)]
        assert m["deps"] == [f"{tag}_s{s}" for s in range(10)]


def test_budget_files_differ_only_where_intended():
    base = json.loads((REPO / "docs" / "s40_phys_budget.json").read_text(encoding="utf-8"))
    vb = pb.vector(RES, base)
    want = {"all_x0.5": vb * 0.5, "all_x2": vb * 2.0,
            "c2_x0.5": vb * np.array([1, 0.5, 1, 1]), "c2_x2": vb * np.array([1, 2.0, 1, 1])}
    for name, w in want.items():
        d = json.loads((REPO / "docs" / "s42_budgets" / f"{name}.json").read_text(encoding="utf-8"))
        v = pb.vector(RES, d)
        assert np.allclose(np.maximum(v, 1e-9), np.maximum(w, 1e-9)), name
        for k in base:                            # everything else as the base, apart from the label fields
            if k not in ("budgets", "factor", "section"):
                assert d[k] == base[k], (name, k)
    c2 = {n: pb.vector(RES, json.loads((REPO / "docs" / "s42_budgets" / f"{n}.json").read_text()))[1]
          for n in ("c2_x0.5", "c2_x2")}
    assert c2 == {"c2_x0.5": 11400.0, "c2_x2": 45600.0}


def test_multistart_jobs(jobs):
    ms = {j["name"]: j for j in load(MS42)}
    arms = [f"fix_{c}{cti}" for c in CONDS for cti in ("", "_noCTI")] + \
           [f"eval_retries5_fix_mix0.5{cti}" for cti in ("", "_noCTI")]
    starts = ["registered", "ip_max_only", "ip_075_only", "all_off", "ip_shuffle_max", "mav_port_hop_max",
              "web_port_hop_max"]
    assert len(ms) == len(arms) * 8 == 128
    for arm in arms:
        src = jobs[f"{arm}_s0"]
        phys_src = next(c for c in src["cmd"] if c.endswith(".json") and "budget" in c)
        files = []
        for st in starts:
            j = ms[f"ms_{arm}_{st}"]
            assert f"MS_ONLY={st}" in j["cmd"] and f"PHYS_BUDGET={phys_src}" in j["cmd"]
            assert j["deps"] == [f"{arm}_merge"]
            assert ("--drop-types" in j["cmd"]) == arm.startswith("fix_mix0.00")
            files.append(j["cmd"][j["cmd"].index("--") - 1])
        assert files == [f"/home/user/tifs/runs/s42/const/ms_{arm}_{st}.json" for st in starts]
        mg = ms[f"ms_{arm}_MERGE"]
        assert f"MS_MERGE={','.join(files)}" in mg["cmd"]          # explicit list of this arm's own files
        assert mg["deps"] == [f"ms_{arm}_{st}" for st in starts]
        i = mg["cmd"].index("--")
        rep = mg["cmd"][i - 2]
        root = "eval" if arm.startswith("eval_") else "train"
        assert rep == f"/home/user/tifs/runs/s42/{root}/{arm}/merged/multi_mtd_ppo_report.json"
        # the seed-process arguments are the arm's own (mix, budget, obs mask, retries), --out redirected
        a, b = flagmap(mg["cmd"][i + 1:]), flagmap(args_of(src["cmd"]))
        assert {k for k in set(a) | set(b) if a.get(k) != b.get(k)} == {"--out"}
    # every dependency names a job of one of the two files (both run with base dir runs/s42/train)
    names = set(ms) | set(jobs)
    assert all(d in names for j in list(ms.values()) + list(jobs.values()) for d in j["deps"])
