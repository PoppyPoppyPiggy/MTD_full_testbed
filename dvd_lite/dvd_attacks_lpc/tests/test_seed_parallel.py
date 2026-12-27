"""--seed-list / --skip-baselines / --from-seed-dirs give the same report as one sequential run (synthetic inputs)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("torch")
ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "tests" / "fixtures" / "cli_smoke"
CLI = [sys.executable, str(ROOT / "mtd" / "multi_mtd_ppo.py"), "--pred", str(FX / "pred.csv"),
       "--effect", str(FX / "eff.json"), "--resources", str(FX / "res.json"), "--timing-model", str(FX / "tm2.json"),
       "--stop-rule", "first_contact", "--budgets", "0.5", "--iters", "2", "--eval-reps", "1",
       "--action-space", "rate", "--val-frac", "0.3", "--exclude", "fc_stream_div"]


def run(*args):
    r = subprocess.run(CLI + list(args), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]


def strip(rep):
    rep = json.loads(Path(rep).read_text())
    rep.get("attacker_model", {}).pop("source_dirs", None)
    return rep


def test_skip_baselines_merge_equals_sequential(tmp_path):
    run("--seeds", "2", "--out", str(tmp_path / "seq"))
    for s in (0, 1):
        run("--seeds", "2", "--seed-list", str(s), "--skip-baselines", "--out", str(tmp_path / f"s{s}"))
    run("--seeds", "2", "--from-seed-dirs", f"{tmp_path / 's0'},{tmp_path / 's1'}", "--out", str(tmp_path / "merge"))
    a, b = strip(tmp_path / "seq" / "multi_mtd_ppo_report.json"), strip(tmp_path / "merge" / "multi_mtd_ppo_report.json")
    assert a["baselines"] == b["baselines"]
    assert a["ppo"] == b["ppo"]
