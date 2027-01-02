#!/usr/bin/env python3
"""Campaign of EVAL_CRITERIA §46: the §45 policies on the testbed, with the runner, the attacker and the settings of
campaign B (tools/campaign_b.py).

  campaign_stage.py check --stacks 0,1,2,3,4 --out DIR                 IP-move check: blocks 90-94, none and ip_check
  campaign_stage.py main  --stacks 0,1,2,3,4 --out DIR --blocks N      constant, cti_stage, ppo_cti, ppo_nocti
(root, .venv_gpu python).  Started again, it goes on with what is missing.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import campaign_b as B  # noqa: E402

POL = ROOT / "docs/evidence/s46_policies"
ARMS = {"main": ("constant", "cti_stage", "ppo_cti", "ppo_nocti"), "check": ("none", "ip_check")}


def command(arm, block, rep, out, start):
    return [sys.executable, str(ROOT / "tools/closed_loop_stage.py"), "--arm", arm, "--policy-dir", str(POL), "--budget", "1.0",
            "--seed-pol", "2", "--force-on", "src_quarantine@1.0", "--cti-dir", B.CTI_DIR,
            "--attacker-type", "member", "--attacker-profile", "seeker", "--attacker-level", "4",
            "--window", str(B.WINDOW_S), "--context", "flight", "--scenario", B.SCENARIOS[block % len(B.SCENARIOS)],
            "--block", str(block), "--seed", str(B.SEED + block), "--rep", str(rep), "--out", str(Path(out) / "runs")]


def setup(kind, argv):
    for f, h in json.loads((POL / "policies.json").read_text())["sha256"].items():
        if hashlib.sha256((POL / f).read_bytes()).hexdigest() != h:
            raise SystemExit(f"{f} is not the registered policy")
    B.ARMS, B.SEED, B.command = ARMS[kind], 6000, command
    B.environment = lambda stack, start: {**{k: v for k, v in B.os.environ.items() if k not in
                                             ("TIFS_EP_ORDER", "TIFS_OBS_MASK", "TIFS_ARM_LABEL", "TIFS_CONST_JSON")},
                                          **B.ENV, "TIFS_STACK": str(stack)}
    empty = Path("/tmp/campaign_stage_start.json")
    empty.write_text('{"sha256": {}}')                # campaign B's own policy files are not used here
    return [argv[0], *argv[2:], "--start-json", str(empty)] + (["--first-block", "90", "--blocks", "5"] if kind == "check" else [])


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in ARMS:
        raise SystemExit(__doc__)
    sys.argv = setup(sys.argv[1], sys.argv)
    B.main()
