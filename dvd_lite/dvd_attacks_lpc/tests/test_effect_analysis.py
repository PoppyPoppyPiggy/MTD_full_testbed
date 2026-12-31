"""tools/effect_analysis.py: measurement state, cell statistics, consistency and the noisy-OR prediction"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import effect_analysis as EA  # noqa: E402


def row(m, t, ach, rep=0, status="ok", hb=True, **kw):
    return {"mech": m, "tech": t, "achieved": ach, "rep": rep, "status": status, "prepare": {"hb": hb}, **kw}


def test_select_interim_uses_complete_reps_and_drops_pending():
    plan = [f"{m}|t1|{k}" for k in range(3) for m in ("none", "a")]
    rows = [row("none", "t1", True, 0), row("a", "t1", False, 0),
            row("none", "t1", True, 1), row("a", "t1", True, 1, status="env_error"),
            row("none", "t1", True, 2)]                       # rep 2 incomplete
    use, st = EA.select({"rows": rows, "plan_order": plan})
    assert st["status"] == "interim" and st["reps_complete"] == 2 and st["rows_pending_remeasure"] == 1
    assert {(r["mech"], r["rep"]) for r in use} == {("none", 0), ("a", 0), ("none", 1)}


def test_select_final_after_remeasure():
    plan = [f"{m}|t1|0" for m in ("none", "a")]
    rows = [row("none", "t1", True), row("a", "t1", True, status="env_error", superseded=True),
            row("a", "t1", False, remeasure_of=1)]
    use, st = EA.select({"rows": rows, "plan_order": plan})
    assert st["status"] == "final" and len(use) == 2


def test_cells_stop_probability_and_ref_zero():
    rows = [row("none", "t1", True, k) for k in range(4)] + [row("a", "t1", k == 0, k) for k in range(4)] + \
           [row("none", "t2", False, k) for k in range(4)] + [row("a", "t2", False, k) for k in range(4)]
    cs = {(c["spec"], c["tech"]): c for c in EA.cells(rows)}
    assert cs[("a", "t1")]["S"] == pytest.approx(0.75)
    assert cs[("a", "t1")]["S_lo"] <= 0.75 <= cs[("a", "t1")]["S_hi"]
    assert cs[("a", "t2")]["S"] is None                        # technique never works without MTD


def test_fleiss_kappa_perfect_and_cochran():
    assert EA.fleiss_kappa([[1, 1, 1], [0, 0, 0], [1, 1, 1]]) == pytest.approx(1.0)
    q, p = EA.cochran_q([[1, 0], [1, 0], [1, 0], [1, 0], [1, 0]])
    assert q == pytest.approx(5.0) and p < 0.05


def test_noisy_or_prediction_from_closed_loop(tmp_path):
    S = {("m1", 1.0, "t1"): 0.5, ("m2", 1.0, "t1"): 0.5}
    base = {"t1": 0.8}
    d = tmp_path / "20261216T000000_SC1_x_flight_static_all_r2"
    d.mkdir()
    meta = {"run_id": d.name, "kind": "closed_loop", "valid_run": True, "policy": "static_all", "t_capture_start": 100.0,
            "mtd_log": [{"t_rel": 1, "applied": {"m1": 1.0}}, {"t_rel": 5, "applied": {"m1": 1.0, "m2": 0.5}}],
            "steps": [{"i": 0, "technique": "t1", "t_start": 103.0, "t_end": 110.0, "achieved": True}]}
    (d / "meta.json").write_text(json.dumps(meta))
    obs, _ = EA.closed_loop_obs(S, base, tmp_path)
    # m2 is applied at 105.4 s, after the attacker's first contact (103 + 1 s): only m1 is in force
    assert len(obs) == 1 and obs[0]["n_active"] == 1 and obs[0]["rep"] == 2
    assert obs[0]["pred"] == pytest.approx(0.8 * 0.5)
    # the earlier rule (any decision up to the step's end) counts m2; m2 at 0.5 was not measured, level 1.0 is used
    assert obs[0]["n_active_any_during"] == 2
    assert obs[0]["pred_any_during"] == pytest.approx(0.8 * 0.5 * 0.5)
    res = EA.noisy_or_sensitivity(obs)
    assert res["combo_groups"] == 1 and res["by_n_active"][">=2"]["O"] == 1


def test_mechanism_applied_after_success_does_not_count(tmp_path):
    """quarantine whose application ends 3 s after the step starts: the step is predicted as with no mechanism"""
    S = {("src_quarantine", 1.0, "recon_scan"): 1.0}
    base = {"recon_scan": 1.0}
    d = tmp_path / "20261216T000000_SC1_x_flight_static_all_r0"
    d.mkdir()
    meta = {"run_id": d.name, "kind": "closed_loop", "valid_run": True, "policy": "static_all", "t_capture_start": 100.0,
            "mtd_log": [{"t_rel": 19, "mtd_step_ms": 3600, "applied": {"src_quarantine": 1.0}}],
            "steps": [{"i": 0, "technique": "recon_scan", "t_start": 120.0, "t_end": 160.0, "achieved": True}]}
    (d / "meta.json").write_text(json.dumps(meta))
    obs, _ = EA.closed_loop_obs(S, base, tmp_path)
    assert obs[0]["n_active"] == 0 and obs[0]["pred"] == pytest.approx(1.0)
    assert obs[0]["n_active_any_during"] == 1 and obs[0]["pred_any_during"] == pytest.approx(0.0)
