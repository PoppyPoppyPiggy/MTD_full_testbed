"""Campaign B: the runner's plan, and names that are used but never bound in the runners (Dec 31: closed_loop_rate.main
used ATTACKER without importing it; importing the module did not show it, the first real run would have died)."""
import ast
import builtins
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import campaign_b as cb  # noqa: E402

RUNNERS = sorted([*ROOT.glob("mtd/*.py"), *ROOT.glob("tools/closed_loop_*.py"), *ROOT.glob("tools/stage_*.py"),
                  *ROOT.glob("tifs/**/*.py"), ROOT / "tools/campaign_b.py", ROOT / "mtd_internal/multi_mtd.py",
                  ROOT / "cti/attack_lib.py"])


def unbound(src):
    tree, bound = ast.parse(src), set(dir(builtins)) | {"__file__"}
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            bound |= {(x.asname or x.name).split(".")[0] for x in n.names}
        elif isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            bound.add(n.name)
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
        elif isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            bound.add(n.id)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bound.add(n.name)
    return sorted({n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id not in bound})


def test_the_check_sees_a_missing_import():
    assert unbound("def main():\n    return ATTACKER\n") == ["ATTACKER"]


@pytest.mark.parametrize("f", RUNNERS, ids=lambda f: str(f.relative_to(ROOT)))
def test_no_unbound_name(f):
    src = f.read_text()
    if f.name == "hop.py":
        src += "\ndef hop_port(): pass\ndef ip_alias(): pass\n"          # bound by exec
    assert unbound(src) == []


START = {"policy_dir": "/p", "policy_dir_nocti": "/n", "seed_pol": 6, "seed_pol_nocti": 7, "const_json": "/c.json"}


def test_plan_is_the_registered_one():
    assert Counter(cb.SCENARIOS[b % len(cb.SCENARIOS)] for b in range(30)) == {s: 5 for s in cb.SCENARIOS}
    assert not any(s.startswith("SC5") for s in cb.SCENARIOS)
    orders = [cb.arm_order(b) for b in range(30)]
    assert all(sorted(o) == sorted(cb.ARMS) for o in orders) and len({tuple(o) for o in orders}) > 5
    assert orders == [cb.arm_order(b) for b in range(30)]


def test_command_pairs_the_arms_and_picks_the_policy():
    opt = lambda c, k: c[c.index(k) + 1]  # noqa: E731
    cs = {arm: cb.command(arm, 7, 0, "/o", START) for arm in cb.ARMS}
    for k, v in (("--seed", "5007"), ("--block", "7"), ("--window", "300"), ("--attacker-level", "4"),
                 ("--attacker-profile", "seeker"), ("--attacker-type", "member"), ("--force-on", "src_quarantine@1.0")):
        assert {opt(c, k) for c in cs.values()} == {v}
    assert opt(cs["ppo_nocti"], "--policy-dir") == "/n" and opt(cs["ppo"], "--policy-dir") == "/p"
    assert opt(cs["ppo_nocti"], "--seed-pol") == "7"


def test_environment_drops_the_old_endpoint_order(monkeypatch):
    monkeypatch.setenv("TIFS_EP_ORDER", "high")
    e = cb.environment(3, START)
    assert "TIFS_EP_ORDER" not in e and e["TIFS_STACK"] == "3" and e["TIFS_CONST_JSON"] == "/c.json"
    assert e["TIFS_DECOY_MODE"] == "pool" and e["TIFS_HOP_TARGET"] == "decoy"


def test_restart_skips_valid_runs_and_two_failures(tmp_path):
    p = tmp_path / "progress.jsonl"
    p.write_text("".join(json.dumps({"block": b, "arm": "ppo", "valid": v}) + "\n"
                         for b, v in ((0, True), (1, False), (2, False), (2, False), (3, False), (3, True))))
    done = cb.tries(p)
    assert [cb.finished(done, b, "ppo") for b in range(5)] == [True, False, True, True, False]
    assert cb.tries(tmp_path / "none.jsonl") == {}


def test_a_failed_nocti_run_keeps_its_name():
    """closed_loop_s41 renamed the arm only after the run returned: a run that raised was recorded as ppo"""
    assert 'os.environ["TIFS_ARM_LABEL"] = ARM_LABEL' in (ROOT / "tools/closed_loop_s41.py").read_text()
    assert '"arm": os.environ.get("TIFS_ARM_LABEL") or a.arm' in (ROOT / "mtd/closed_loop_rate.py").read_text()
