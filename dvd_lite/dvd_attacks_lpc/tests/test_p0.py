"""P0 fixes: success predicates, per-step status, stage checks, provenance, the 40-flow graph."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tifs.attacks.success import achieved  # noqa: E402
from tifs.flow_graph import FLOWS, PATH_TO_FLOW, branch_points, consistent, graph_paths, prefix_bound  # noqa: E402
from tifs.provenance import config_hash, provenance  # noqa: E402
from tifs.scenario_runner import attack_status, step_achieved  # noqa: E402
from tifs.scenarios import SCENARIOS  # noqa: E402


# ---------------------------------------------------------------- success predicates
def test_battery_spoof_counts_messages():           # the bug: msgs-only log was always "failed"
    assert achieved("battery_spoof", {"msgs": 150}) is True
    assert achieved("battery_spoof", {"msgs": 0}) is False


def test_missing_key_raises():
    with pytest.raises(KeyError):
        achieved("battery_spoof", {"sent": 3})
    with pytest.raises(KeyError):
        achieved("mission_extract", {"connected": True})


def test_error_timeout_deceived_are_failures():
    assert achieved("param_extract", {"error": "x"}) is False
    assert achieved("param_extract", {"params": 5, "timeout": True}) is False
    assert achieved("param_extract", {"params": 5}, deceived=True) is False
    assert achieved("param_extract", {"params": 5}) is True


def test_state_visible_uses_ground_truth():
    assert achieved("mode_inject", {"connected": True}, {"vehicle_changed": False}) is False
    assert achieved("mode_inject", {}, {"vehicle_changed": True}) is True
    assert achieved("mode_inject", {"connected": True}, None) is True


def test_scenario_runner_uses_same_definition():
    assert step_achieved("battery_spoof", {"msgs": 3}, None) is True


def test_unknown_technique_raises():
    with pytest.raises(KeyError):
        achieved("no_such_tech", {"x": 1})


# ---------------------------------------------------------------- per-step status
def test_attack_status():
    assert attack_status(0, False, {"msgs": 1}) == "ok"
    assert attack_status(None, True, {}) == "attack_timeout"
    assert attack_status(1, False, {"error": "boom"}) == "tool_error"
    assert attack_status(0, False, {"error": "boom"}) == "tool_error"
    assert attack_status(125, False, {}) == "env_error"


# ---------------------------------------------------------------- check_stage
def _check(*args):
    return subprocess.run([sys.executable, str(ROOT / "tools" / "check_stage.py"), *args], capture_output=True, text=True)


def test_check_stage_runs(tmp_path):
    ok = tmp_path / "r1"; ok.mkdir()
    (ok / "meta.json").write_text(json.dumps({"kind": "campaign", "path": ["a", "b"], "status": "ok",
                                              "steps": [{"i": 0, "status": "ok"}, {"i": 1, "status": "ok"}]}))
    assert _check("runs", str(tmp_path), "--min", "1").returncode == 0
    bad = tmp_path / "r2"; bad.mkdir()
    (bad / "meta.json").write_text(json.dumps({"kind": "campaign", "path": ["a", "b"],
                                               "steps": [{"i": 0, "status": "attack_timeout"}]}))
    r = _check("runs", str(tmp_path))
    assert r.returncode != 0 and "attack_timeout" in r.stdout + r.stderr


def test_check_stage_json_and_min(tmp_path):
    f = tmp_path / "x.json"
    f.write_text(json.dumps({"rows": [{"status": "ok"}, {"status": "tool_error"}]}))
    assert _check("json", str(f)).returncode != 0
    assert _check("json", str(f), "--allow-bad", "1").returncode == 0
    assert _check("json", str(f), "--min", "5", "--allow-bad", "1").returncode != 0
    assert _check("json", str(tmp_path / "missing.json")).returncode != 0


def test_pipelines_are_strict():
    for sh in (ROOT / "infra_wsl").glob("flows40_pipeline.sh"):
        assert "set -euo pipefail" in sh.read_text()


# ---------------------------------------------------------------- provenance
def test_provenance_fields():
    p = provenance(seed=3, args={"a": 1})
    assert p["seed"] == 3 and len(p["config_hash"]) == 16 and "commit" in p
    assert config_hash() == config_hash()


# ---------------------------------------------------------------- 40 flows
def test_flow_set():
    assert len(graph_paths()) == 39
    assert len(FLOWS) == 40
    for name, s in SCENARIOS.items():                 # every fixed scenario is one of the flows, under its name
        assert FLOWS[name] == tuple(s["steps"])
        assert PATH_TO_FLOW[">".join(s["steps"])] == name


def test_prefix_bound():
    assert prefix_bound(()) == pytest.approx(1 / 40)
    for p in FLOWS.values():
        assert prefix_bound(p) == 1.0 or len(consistent(p)) > 1   # a full path can be a prefix of a longer one
    assert () in branch_points()
