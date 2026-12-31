import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "mtd")]

from tifs.ci import summarize_times, wilson  # noqa: E402


def test_wilson_bounds():
    w = wilson(0, 5)
    assert w["p"] == 0 and w["lo"] == 0 and 0.4 < w["hi"] < 0.45          # 0/5 -> [0, 0.434]
    w = wilson(5, 5)
    assert w["hi"] == 1 and 0.55 < w["lo"] < 0.6
    assert wilson(0, 0)["p"] is None
    assert summarize_times([1, None, 3])["median"] == 2


def test_effect_matrix_cells_skip_superseded():
    from effect_matrix_ci import cells
    rows = ([{"mech": "none", "tech": "x", "achieved": True, "status": "ok"}] * 5
            + [{"mech": "ip_shuffle", "tech": "x", "achieved": a, "status": "ok"} for a in (1, 0, 0, 0, 1)]
            + [{"mech": "ip_shuffle", "tech": "x", "achieved": True, "status": "env_error", "superseded": True}])
    c = {(r["mech"], r["tech"]): r for r in cells(rows)}
    r = c[("ip_shuffle", "x")]
    assert r["n"] == 5 and r["k_achieved"] == 2 and abs(r["S"] - 0.6) < 1e-9 and r["S_lo"] < 0.6 < r["S_hi"]


def test_load_countermoves(tmp_path):
    from attacker_env import load_countermoves
    p = tmp_path / "cm.json"
    p.write_text(json.dumps({"summary": {
        "mav_decoy": {"p_detect": wilson(19, 20), "t_detect_s": {"median": 4.2}, "p_bypass_given_detect": wilson(0, 19),
                      "t_bypass_s": {"median": None}, "t_sweep_s": {"median": 30.0}},
        "src_quarantine": {"p_evade": wilson(0, 20), "t_evade_s": {"median": None}, "t_attempt_s": {"median": 5.1}}}}))
    c = load_countermoves(p)
    assert c["mav_decoy"]["p_detect"] == 0.95 and c["mav_decoy"]["t_bypass_s"] == 30.0
    assert c["src_quarantine"] == {"p_evade": 0.0, "t_evade_s": 5.1}
    assert load_countermoves(tmp_path / "missing.json") is None
