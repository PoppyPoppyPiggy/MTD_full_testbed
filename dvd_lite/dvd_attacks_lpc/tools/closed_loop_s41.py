#!/usr/bin/env python3
"""
EVAL_CRITERIA §41: tools/closed_loop_fp.py (the §37b/§37c runner) with three additions, each off unless its
environment variable is set:
  TIFS_OBS_MASK=cti      the noCTI arm: the policy sees a zero CTI vector, as the simulator's --obs-mask cti
                         (multi_mtd_ppo.TraceEnv._obs); the TCN still runs every window, so the timing is the same
  TIFS_CONST_JSON=path   the constant arm takes the §40 multi-start winner (tools/const_multistart.py output: winner
                         rho and static levels) instead of the report's registered constant_rate baseline
  (always)               TCN inference time alone, per window: RUN/tcn_ms.json (one value per cti.infer call, in
                         the order of meta.json mtd_log), beside mtd_log's infer_ms (TCN + policy) and mtd_step_ms
usage: closed_loop_s41.py <closed_loop_rate.py arguments>
"""
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

# --arm ppo_nocti: closed_loop_rate.py's argparse knows only ppo; run it as ppo with the CTI mask on and label the
# run ppo_nocti in meta.json afterwards (the policy dir is the noCTI merge, given by --policy-dir)
ARM_LABEL = None
if "--arm" in sys.argv and sys.argv[sys.argv.index("--arm") + 1] == "ppo_nocti":
    sys.argv[sys.argv.index("--arm") + 1] = "ppo"
    os.environ["TIFS_OBS_MASK"] = "cti"
    ARM_LABEL = "ppo_nocti"
    os.environ["TIFS_ARM_LABEL"] = ARM_LABEL          # also when the run raises before it is renamed below
elif os.environ.get("TIFS_OBS_MASK"):
    raise SystemExit("TIFS_OBS_MASK is set only through --arm ppo_nocti")

def missing_settings(argv, env):
    """what a seeker run (campaign B, docs/EXPERIMENT_DESIGN.md section 5) leaves to a default that would silently
    change an arm: the policy file, the allow-list of every arm, the tuned fixed policy, the mode of the movers"""
    if "seeker" not in argv:
        return []
    out = [o for o in ("--budget", "--seed-pol", "--block") if o not in argv]
    if "--force-on" not in argv or "src_quarantine@1.0" not in argv[argv.index("--force-on") + 1]:
        out.append("--force-on src_quarantine@1.0")
    if "constant" in argv and not env.get("TIFS_CONST_JSON"):
        out.append("TIFS_CONST_JSON")
    want = {"TIFS_IPS_MODE": "move", "TIFS_HOP_SCHEDULE": "1", "TIFS_STATIC_INTENSITY": "prob",
            "TIFS_DECOY_MODE": "pool", "TIFS_HOP_TARGET": "decoy"}
    return out + [f"{k}={v}" for k, v in want.items() if env.get(k) != v]


if missing_settings(sys.argv, os.environ):
    raise SystemExit("not started, missing: " + ", ".join(missing_settings(sys.argv, os.environ)))

import closed_loop_fp  # noqa: F401  (installs the endpoint rule, the order variant and the CC CPU log)
import closed_loop_rate as clr
import live_cti_hier

TCN_MS = []
_infer = live_cti_hier.LiveCTIHier.infer


def infer(self, rows):
    t = time.perf_counter()
    out = _infer(self, rows)
    TCN_MS.append(round(1000 * (time.perf_counter() - t), 2))
    return out


live_cti_hier.LiveCTIHier.infer = infer

if os.environ.get("TIFS_OBS_MASK") == "cti":
    _x_cti = clr.x_cti

    def x_cti(ctl, pt, ps, pn):
        _x_cti(ctl, pt, ps, pn)                     # same column check as the CTI arm
        return np.zeros(len(ctl.cti_columns), dtype=float)

    clr.x_cti = x_cti

if os.environ.get("TIFS_CONST_JSON"):
    _ms = json.loads(Path(os.environ["TIFS_CONST_JSON"]).read_text())
    # the winning start's own record: its "static" holds levels (the winner's "static" holds level indices when
    # the env is discrete); rho is the same in both
    WIN = {**_ms["starts"][_ms["winner"]["start"]], "start": _ms["winner"]["start"]}
    _arm_policy = clr.arm_policy

    def arm_policy(arm, report, budget):
        if arm != "constant":
            return _arm_policy(arm, report, budget)
        b = {"rho": dict(WIN["rho"]), "static_levels": dict(WIN["static"]), "source": os.environ["TIFS_CONST_JSON"],
             "start": WIN["start"]}
        return b, b

    clr.arm_policy = arm_policy

_run = clr.run


def run(a):
    TCN_MS.clear()
    m = _run(a)
    d = Path(a.out) / m["run_id"]
    if ARM_LABEL:
        m["arm"] = ARM_LABEL
        mp = d / "meta.json"
        if mp.exists():
            meta = json.loads(mp.read_text())
            meta["arm"], meta["obs_mask"] = ARM_LABEL, "cti"
            mp.write_text(json.dumps(meta, indent=1, default=str))
    d.joinpath("tcn_ms.json").write_text(json.dumps({"tcn_ms": TCN_MS, "obs_mask": os.environ.get("TIFS_OBS_MASK"),
                                                     "const_json": os.environ.get("TIFS_CONST_JSON")}))
    return m


clr.run = run
if __name__ == "__main__":
    clr.main()
