"""tools/audit_s42.py on small synthetic verdict / episode / report files."""
import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import audit_s42 as a42  # noqa: E402


def boot_ref(d, clusters, n_boot=5000, seed=0):
    """reference cluster bootstrap written from PR 4 multi_mtd_ppo.cluster_boot / paired_R's definition"""
    d = np.asarray(d, float)
    keys = sorted(set(clusters))
    cl = np.asarray(clusters)
    s = np.array([d[cl == k].sum() for k in keys])
    c = np.array([(cl == k).sum() for k in keys])
    pick = np.random.default_rng(seed).integers(0, len(keys), (n_boot, len(keys)))
    bs = s[pick].sum(1) / c[pick].sum(1)
    return (float(d.mean()), [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))],
            [float(np.percentile(bs, 1.25)), float(np.percentile(bs, 98.75))],
            float(min(1.0, 2 * min((bs <= 0).mean(), (bs >= 0).mean()))))


RUNS = ["r_m1"] * 3 + ["r_m2"] * 3 + ["r_o1"] * 2 + ["r_o2"] * 2 + ["r_o3"] * 2
TYPES = ["member_active"] * 6 + ["outsider_active"] * 6
SCEN = {"r_m1": "SC1", "r_m2": "SC4", "r_o1": "F01", "r_o2": "F02", "r_o3": "F03"}


def block(R, B, feas=True):
    return {"R": float(np.mean(R)), "breach": float(np.mean(B)), "R_ep": list(map(float, R)),
            "breach_ep": list(map(int, B)), "run_ep": list(RUNS), "type_ep": list(TYPES), "feasible_all": feas}


def make(tmp, ppo, const, myo, nom, arm="armA", cond_wrap=False, nocti=None):
    epdir = tmp / "episodes"
    epdir.mkdir(exist_ok=True)
    rep = {"baselines": {"no_mtd": block(*nom), "myopic_rate_f1.0": {"myopic_rate": block(*myo), "mu": 1.0}}}
    rp = tmp / ("report_%s.json" % arm)
    rp.write_text(json.dumps(rep))
    ep = {"seed": 1, "ppo": block(*ppo), "constant_ms": block(*const), "scenario_of_run": SCEN}
    (epdir / (arm + ".json")).write_text(json.dumps(ep))
    arms = {arm: verdict_block(ppo, const, myo, nom, str(epdir / (arm + ".json")), str(rp))}
    if nocti is not None:
        ep2 = dict(ep, ppo=block(*nocti))
        (epdir / (arm + "_noCTI.json")).write_text(json.dumps(ep2))
        arms[arm + "_noCTI"] = verdict_block(nocti, const, myo, nom, str(epdir / (arm + "_noCTI.json")), str(rp))
    res = {"section": "test", "arms": arms}
    if cond_wrap:
        res = {"section": "s42 test", "conditions": {"budget_x0.5": res}}
    tj = tmp / "verdict.json"
    tj.write_text(json.dumps(res))
    return tj, epdir


def verdict_block(ppo, const, myo, nom, ep_path, rp):
    comps, ps = {}, {}
    Rp, Bp = np.asarray(ppo[0], float), np.asarray(ppo[1], float)
    for name, b in (("constant_rate", const), ("myopic_rate", myo)):
        m, ci, ci975, p = boot_ref(Rp - np.asarray(b[0], float), RUNS)
        bm, bci, _, _ = boot_ref(Bp - np.asarray(b[1], float), RUNS)
        comps[name] = {"ppo_R": float(Rp.mean()), "baseline_R": float(np.mean(b[0])), "R_diff": m,
                       "R_ci95_cluster": ci, "R_ci975_cluster": ci975, "p_cluster": p, "breach_diff": bm,
                       "breach_ci95_cluster": bci}
        ps[name] = p
    o = sorted(ps, key=ps.get)
    h = {o[0]: min(1, 2 * ps[o[0]])}
    h[o[1]] = max(h[o[0]], ps[o[1]])
    for name, v in comps.items():
        v["p_holm"] = h[name]
        ck = {"holm_and_lower_bound": h[name] < 0.05 and v["R_ci975_cluster"][0] > 0,
              "min_diff": v["R_diff"] >= 0.01, "feasible": True,
              "breach_non_inferior": v["breach_ci95_cluster"][1] <= 0.02, "ppo_feasible": True,
              "baseline_feasible": True}
        v["checks"] = ck
        v["ppo_better"] = all(ck[k] for k in ("holm_and_lower_bound", "min_diff", "feasible",
                                              "breach_non_inferior"))
    claim = all(v["ppo_better"] for v in comps.values())
    return {"episodes": ep_path, "report": rp, "heldout_episodes": len(RUNS),
            "heldout_runs_by_type": {"member_active": 2, "outsider_active": 3},
            "policies": {"ppo": {"R": float(Rp.mean()), "breach": float(Bp.mean())},
                         "constant_multistart": {"R": float(np.mean(const[0])), "breach": float(np.mean(const[1]))},
                         "myopic": {"R": float(np.mean(myo[0])), "breach": float(np.mean(myo[1]))},
                         "no_mtd": {"R": float(np.mean(nom[0])), "breach": float(np.mean(nom[1]))}},
            "comparisons": comps, "claim": claim, "verdict": "confirmed" if claim else "not confirmed"}


ONES = [1.0] * 12
ZEROS = [0] * 12


def lossy(vals):
    """member episodes (first 6) get the given R values, outsiders 1"""
    return list(vals) + [1.0] * 6


def test_null_case_matches_and_informative_count(tmp_path):
    ppo = (lossy([0.9, 1, 1, 1, 1, 1]), [1, 0, 0, 0, 0, 0] + [0] * 6)
    const = (lossy([1, 1, 1, 1, 1, 1]), ZEROS)
    myo = (lossy([1, 1, 1, 1, 1, 1]), ZEROS)
    nom = (lossy([0.7, 0.7, 0.7, 1, 1, 1]), [1, 1, 1, 0, 0, 0] + [0] * 6)
    tj, ed = make(tmp_path, ppo, const, myo, nom)
    rep = a42.audit(str(tj), str(ed))
    assert rep["overall"] == "PASS", [c for c in rep["comparisons"] if c["pass"] is False]
    v = rep["audit_values"]["_"]["armA"]
    assert v["comparisons"]["constant_rate"]["R_diff"] == pytest.approx(-0.1 / 12, abs=1e-12)
    assert v["comparisons"]["constant_rate"]["breach_diff"] == pytest.approx(1 / 12, abs=1e-12)
    assert v["power"]["n_informative"] == 1 and v["power"]["informative_runs"] == ["r_m1"]
    assert v["power"]["max_gain_vs_no_mtd"] == pytest.approx(0.3 * 3 / 12, abs=1e-12)
    assert v["claim"] is False and v["comparisons"]["constant_rate"]["label"] in ("lose", "not_confirmed")
    assert v["power"]["sources"]["myopic"].startswith("report:myopic_rate_f1.0")


def test_claim_case_wins(tmp_path):
    ppo = (ONES, ZEROS)
    base = ([0.5, 0.5, 0.5, 0.6, 0.6, 0.6] + [0.9] * 6, [1] * 12)      # every cluster loses: bootstrap p = 0
    tj, ed = make(tmp_path, ppo, base, base, base)
    rep = a42.audit(str(tj), str(ed))
    assert rep["overall"] == "PASS"
    v = rep["audit_values"]["_"]["armA"]
    assert v["claim"] is True and v["label"] == "win"
    assert v["comparisons"]["myopic_rate"]["p_holm"] < 0.05


def test_tampered_tool_value_fails(tmp_path):
    ppo = (lossy([0.9, 1, 1, 1, 1, 1]), [1] + [0] * 11)
    const = (ONES, ZEROS)
    tj, ed = make(tmp_path, ppo, const, const, const)
    res = json.loads(tj.read_text())
    res["arms"]["armA"]["comparisons"]["constant_rate"]["R_diff"] += 1e-6
    tj.write_text(json.dumps(res))
    out = tmp_path / "a.json"
    assert a42.main([str(tj), str(ed), "--out", str(out)]) == 1
    rep = json.loads(out.read_text())
    bad = [c["quantity"] for c in rep["comparisons"] if c["pass"] is False]
    assert bad == ["armA.constant_rate.R_diff"]


def test_condition_map_and_cti_difference(tmp_path):
    ppo = (lossy([0.9, 1, 1, 1, 1, 1]), [1] + [0] * 11)
    nocti = (lossy([0.8, 1, 1, 1, 1, 1]), [1] + [0] * 11)
    const = (ONES, ZEROS)
    tj, ed = make(tmp_path, ppo, const, const, const, cond_wrap=True, nocti=nocti)
    rep = a42.audit(str(tj), str(ed))
    assert rep["conditions"] == ["conditions/budget_x0.5"]
    assert rep["overall"] == "PASS"
    v = rep["audit_values"]["conditions/budget_x0.5"]["armA"]
    assert v["cti_minus_nocti"]["R_diff"] == pytest.approx(0.1 / 12, abs=1e-12)


def test_episode_order_mismatch_is_an_integrity_error(tmp_path):
    ppo = (ONES, ZEROS)
    tj, ed = make(tmp_path, ppo, ppo, ppo, ppo)
    ep = json.loads((ed / "armA.json").read_text())
    ep["constant_ms"]["run_ep"] = list(reversed(ep["constant_ms"]["run_ep"]))
    (ed / "armA.json").write_text(json.dumps(ep))
    rep = a42.audit(str(tj), str(ed))
    assert rep["overall"] == "FAIL"
    assert any(e["kind"] == "episode_order_differs_from_ppo" for e in rep["integrity"]["errors"])


def test_holm_and_cluster_boot_reference():
    assert a42.holm({"a": 0.01, "b": 0.04}) == {"a": 0.02, "b": 0.04}
    assert a42.holm({"a": 0.03, "b": 0.02}) == {"b": 0.04, "a": 0.04}
    d = np.r_[np.full(3, -0.1), np.zeros(9)]
    r = a42.cluster_boot(d, RUNS, 5000, 0)
    m, ci, ci975, p = boot_ref(d, RUNS)
    assert (r["mean"], r["ci95"], r["ci975"], r["p"]) == (m, ci, ci975, p)
    assert r["ci95"][1] == 0.0                   # a resample without the informative cluster
