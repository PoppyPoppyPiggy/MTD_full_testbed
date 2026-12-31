"""tools/interim_blocks.py: the registered formula, and nothing about the mean in its output"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import interim_blocks as ib  # noqa: E402


def test_formula_and_limits():
    assert ib.blocks_needed([0.05, 0.16]) == 30                     # 29.9 -> 30, the number of section 4
    assert ib.blocks_needed([0.05, 0.20]) == 47
    assert ib.blocks_needed([0.5]) == 60


def campaign(tmp_path, n, shift):
    (tmp_path / "runs").mkdir()
    lines = []
    for b in range(n):
        for i, arm in enumerate(("none", "constant", "ppo", "ppo_nocti")):
            lines.append(json.dumps({"block": b, "arm": arm, "valid": True}))
            t = 100 + 10 * (b % 3) * i + (shift if arm == "ppo" else 0)
            d = tmp_path / "runs" / f"{arm}{b}"
            d.mkdir()
            (d / "meta.json").write_text(json.dumps({
                "valid_run": True, "block": b, "arm": arm, "path": ["recon_scan"], "window_s": 300.0,
                "attacker": {"t_start": 0.0}, "steps": [{"i": 0, "technique": "recon_scan", "t_start": 0.0, "t_end": t,
                                                         "t_attack_end": t, "achieved": True}]}))
    (tmp_path / "progress.jsonl").write_text("\n".join(lines))


def run(d):
    return subprocess.run([sys.executable, str(ROOT / "tools/interim_blocks.py"), str(d), "--out", str(d / "i.json")],
                          capture_output=True, text=True)


def test_waits_for_ten_blocks(tmp_path):
    campaign(tmp_path, 9, 0)
    assert run(tmp_path).returncode == 2


def test_the_mean_does_not_show(tmp_path):
    out = []
    for k, shift in enumerate((0, 60)):
        d = tmp_path / str(k)
        d.mkdir()
        campaign(d, 10, shift)
        out.append(run(d).stdout)
    assert out[0] == out[1] and "mean" not in out[0] and json.loads(out[0])["blocks"] == 30
