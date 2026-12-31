"""tools/closed_loop_s41.py: the ppo_nocti arm (argv rewrite + zero CTI vector) and the multi-start constant
override.  Each case runs in a fresh interpreter (the wrapper patches modules at import)."""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PROBE = r"""
import json, os, sys
sys.argv = ["closed_loop_s41.py"] + json.loads(os.environ["ARGV"])
sys.path.insert(0, os.environ["TOOLS"])
import closed_loop_s41 as w
import closed_loop_rate as clr
import numpy as np
class C: cti_columns = ["pt_a", "ps_b", "pn_c"]
x = clr.x_cti(C, {"pt_a": 0.7}, {"ps_b": 0.2}, {"pn_c": 0.1})
out = {"argv": sys.argv[1:], "mask": os.environ.get("TIFS_OBS_MASK"), "label": w.ARM_LABEL, "x": list(map(float, x))}
if os.environ.get("TIFS_CONST_JSON"):
    b, c = clr.arm_policy("constant", {}, "1.0")
    out["const"] = {"rho": b["rho"], "static": c["static_levels"], "start": b["start"]}
print("OUT" + json.dumps(out))
"""


def probe(argv, extra_env=None):
    env = {**os.environ, "ARGV": json.dumps(argv), "TOOLS": str(ROOT / "tools"), **(extra_env or {})}
    env.pop("TIFS_OBS_MASK", None) if "TIFS_OBS_MASK" not in (extra_env or {}) else None
    r = subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, text=True, cwd=ROOT)
    line = [l for l in r.stdout.splitlines() if l.startswith("OUT")]
    return r, (json.loads(line[-1][3:]) if line else None)


def test_ppo_nocti_rewrites_arm_and_zeros_cti():
    r, o = probe(["--arm", "ppo_nocti", "--scenario", "F02"])
    assert o is not None, r.stderr[-2000:]
    assert o["argv"] == ["--arm", "ppo", "--scenario", "F02"]
    assert o["mask"] == "cti" and o["label"] == "ppo_nocti"
    assert o["x"] == [0.0, 0.0, 0.0]


def test_ppo_keeps_cti():
    r, o = probe(["--arm", "ppo"])
    assert o is not None, r.stderr[-2000:]
    assert o["argv"] == ["--arm", "ppo"] and o["mask"] is None and o["label"] is None
    assert o["x"] == [0.7, 0.2, 0.1]


def test_mask_only_through_arm():
    r, o = probe(["--arm", "ppo"], {"TIFS_OBS_MASK": "cti"})
    assert o is None and r.returncode != 0


def test_constant_override_takes_winning_start_levels(tmp_path):
    ms = {"winner": {"start": "all_off", "rho": {"mav_port_hop": 0.01}, "static": {"rate_limit": 3.0}},
          "starts": {"all_off": {"start": {}, "rho": {"mav_port_hop": 0.01}, "static": {"rate_limit": 1.0}},
                     "registered": {"start": {}, "rho": {"mav_port_hop": 0.02}, "static": {"rate_limit": 0.5}}}}
    p = tmp_path / "ms.json"
    p.write_text(json.dumps(ms))
    r, o = probe(["--arm", "constant"], {"TIFS_CONST_JSON": str(p)})
    assert o is not None, r.stderr[-2000:]
    assert o["const"] == {"rho": {"mav_port_hop": 0.01}, "static": {"rate_limit": 1.0}, "start": "all_off"}


CAMPAIGN_B = ["--attacker-profile", "seeker", "--budget", "1.0", "--seed-pol", "6", "--block", "0",
              "--force-on", "src_quarantine@1.0"]
MODES = {"TIFS_IPS_MODE": "move", "TIFS_HOP_SCHEDULE": "1", "TIFS_STATIC_INTENSITY": "prob",
         "TIFS_DECOY_MODE": "pool", "TIFS_HOP_TARGET": "decoy"}


def refused(argv, env):
    """the check runs before any heavy import, so this needs neither PyTorch nor the policies"""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("TIFS_")}
    r = subprocess.run([sys.executable, str(ROOT / "tools/closed_loop_s41.py"), *argv, "--help"],
                       env={**clean, **env}, capture_output=True, text=True, cwd=ROOT)
    return r.stderr.split("not started, missing: ")[1].strip() if "not started" in r.stderr else None


def test_campaign_b_run_without_its_settings_is_refused():
    const = {**MODES, "TIFS_CONST_JSON": "x.json"}
    for arm in ("none", "constant", "ppo", "ppo_nocti"):
        assert refused(["--arm", arm, *CAMPAIGN_B], const) is None
        assert refused(["--arm", arm, *CAMPAIGN_B[:-2]], const) == "--force-on src_quarantine@1.0"
    assert refused(["--arm", "constant", *CAMPAIGN_B], MODES) == "TIFS_CONST_JSON"
    no_policy = [x for x in CAMPAIGN_B if x not in ("--budget", "1.0", "--seed-pol", "6")]
    assert refused(["--arm", "ppo", *no_policy], const) == "--budget, --seed-pol"
    assert refused(["--arm", "ppo", *CAMPAIGN_B], {**const, "TIFS_DECOY_MODE": ""}) == "TIFS_DECOY_MODE=pool"
