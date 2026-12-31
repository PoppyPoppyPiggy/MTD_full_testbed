"""tools/stage_metrics.py: per-stage attack-evasion measures from closed-loop run records."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import stage_metrics as sm  # noqa: E402


def step(i, tech, stage, t0, t1, ok, deceived=False, before=(), decisions=(), ep=None):
    st = {"i": i, "technique": tech, "stage": stage, "t_start": t0, "t_end": t1, "status": "ok" if ok else "tool_error",
          "achieved": ok, "deceived": deceived, "attacker_endpoints": ep or {"ATT_ROUTER": "tcp:h:5760"}}
    if before or decisions:
        st["a2"] = {"attempts_before_last": list(before), "decisions": list(decisions),
                    "n_attempts": len(before) + 1}
    return st


def meta_breached():
    return {"steps": [step(0, "recon_scan", "RECON", 100, 120, True),
                      step(1, "mavlink_fingerprint", "DISCOVERY", 130, 150, True),
                      step(2, "waypoint_inject", "MANIP", 160, 180, True)]}


def meta_decoyed():
    fail = {"t_start": 130, "t_end": 150, "status": "tool_error", "achieved": False,
            "attacker_endpoints": {"ATT_ROUTER": "tcp:h:5770"}}
    return {"steps": [step(0, "recon_scan", "RECON", 100, 120, True),
                      step(1, "mavlink_fingerprint", "DISCOVERY", 190, 210, False, deceived=True, before=[fail],
                           decisions=[{"attempt": 0, "reason": "retry:rediscover_moved_target"}],
                           ep={"ATT_ROUTER": "tcp:h:5770"}),
                      step(2, "waypoint_inject", "MANIP", 220, 240, False)]}


def test_breached_run():
    m = sm.run_measures(meta_breached())
    assert m["chain_progress"] == 3 and m["steps_achieved"] == 3
    assert m["deepest_stage"] == "MANIP"
    assert m["t_stage"]["RECON"] == 20 and m["t_stage"]["MANIP"] == 80 and m["t_stage"]["IMPACT"] is None
    assert m["t_last_progress"] == 80 and m["t_attack_end"] == 80
    assert m["attempts"] == 3 and m["wasted_attempts"] == 0 and m["wasted_time_share"] == 0.0
    assert m["stale_attempts"] is None                     # no endpoint timeline


def test_decoyed_run():
    m = sm.run_measures(meta_decoyed())
    assert m["chain_progress"] == 1 and m["steps_achieved"] == 1 and m["deepest_stage"] == "RECON"
    assert m["attempts"] == 4 and m["wasted_attempts"] == 3
    assert m["deceived_attempts"] == 1 and m["rediscoveries"] == 1
    assert abs(m["wasted_time_share"] - 60 / 80) < 1e-9
    assert m["t_attack_end"] == 140


def test_stale_endpoints():
    meta = meta_decoyed()
    meta["endpoint_timeline"] = [{"t": 0, "endpoints": {"ATT_ROUTER": "tcp:h:5760"}},
                                 {"t": 200, "endpoints": {"ATT_ROUTER": "tcp:h:5770"}}]
    m = sm.run_measures(meta)
    # attempts at 130 and 190 used :5770 while :5760 was true -> stale; at 220 :5760 vs true :5770 -> stale
    assert m["stale_attempts"] == 3


def test_empty_run():
    m = sm.run_measures({"steps": []})
    assert m["chain_progress"] == 0 and m["deepest_stage"] is None


def test_summary_and_paired(tmp_path):
    for arm, mk in (("none", meta_breached), ("constant", meta_decoyed)):
        for b in range(4):
            d = tmp_path / arm / f"b{b}"
            d.mkdir(parents=True)
            (d / "meta.json").write_text(json.dumps(mk() | {"valid_run": True}))
    runs = sm.load_runs(tmp_path)
    assert len(runs) == 8 and {r["block"] for r in runs} == {0, 1, 2, 3}
    s = sm.summarise(runs, ref_arm="none")
    assert s["arms"]["none"]["deepest_stage"]["MANIP"] == 4
    assert s["arms"]["constant"]["deepest_stage"]["RECON"] == 4
    assert s["arms"]["none"]["time_to_stage"]["MANIP"]["survival"][-1] == 0.0
    assert s["arms"]["constant"]["time_to_stage"]["MANIP"]["survival"][-1] == 1.0
    p = s["paired_vs_none"]["constant"]["chain_progress"]
    assert p["n"] == 4 and p["mean"] == -2.0 and p["ci"] == [-2.0, -2.0]
