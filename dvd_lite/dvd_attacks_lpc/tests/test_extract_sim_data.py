"""tools/extract_sim_data.py on a made-up run: clock without pauses, kinds of endpoint, no address in the output."""
import gzip
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_compact_copy(tmp_path):
    t0 = 1000.0
    st = lambda i, tech, a, b, ep, **k: {"i": i, "technique": tech, "t_start": t0 + a, "t_end": t0 + b, "status": "ok",  # noqa: E731
                                         "achieved": True, "deceived": False, "endpoint": ep, **k}
    m = {"valid_run": True, "scenario": "X", "path": ["recon_scan", "mavlink_fingerprint"], "arm": "ppo", "block": 0, "window_s": 100,
         "attacker": {"t_start": t0, "t_end": t0 + 60, "pauses": [[t0 + 20, 5.0]], "knowledge": [], "ended": "path_done",
                      "rescans": [{"mode": "ports", "t_start": t0 + 21, "t_end": t0 + 23}]},
         "steps": [st(0, "recon_scan", 0, 10, None, t_attack_end=10),
                   st(1, "mavlink_fingerprint", 40, 60, "192.168.13.150:23456", t_attack_end=55)],
         "mtd_actions": [{"t": t0 + 30, "mech": "mav_port_hop", "what": "move", "port": 23456}],
         "mtd_log": [{"rho": {"mav_port_hop": .05}, "u": {"mav_decoy": .5}, "t_decision": t0 + s,
                      "cti": {"pt_benign": .5, "ps_none": .1, "ps_x": .3, "pn_END": .2}} for s in range(3)],
         "member_probes": [{"t": t0 + 1, "mav_tcp": True, "web": False}], "resources": {}}
    d = tmp_path / "runs" / "a"
    d.mkdir(parents=True)
    (d / "meta.json").write_text(json.dumps(m))
    subprocess.run([sys.executable, str(ROOT / "tools/extract_sim_data.py"), str(tmp_path / "runs"), "-o", str(tmp_path / "o")], check=True)
    text = gzip.open(tmp_path / "o/runs.json.gz", "rt").read()
    d = json.loads(text)
    r = d["runs"][0]
    assert "192.168" not in text and "23456" not in text
    assert d["cti_columns"] == ["pt_benign", "pn_END", "ps_none"]
    assert r["attempts"][1]["kind"] == "real" and r["attempts"][1]["t"] == 35.0 and r["attempts"][1]["end"] == 55
    assert r["moves"] == [[25.0, "mav_port_hop", "move"]] and r["rescans"][0]["t"] == 16.0
