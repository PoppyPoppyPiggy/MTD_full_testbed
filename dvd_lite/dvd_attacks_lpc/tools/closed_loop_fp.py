#!/usr/bin/env python3
"""
EVAL_CRITERIA §37b: mtd/closed_loop_rate.py with the fingerprint-aware Wi-Fi endpoint rule (tools/endpoint_rule_fix)
and the CC CPU of each run logged (brief item 2: measured, not only the cost model): cgroup CPU of the CC container
plus this process (the controller runs here), over the run, appended to OUT/cc_cpu.jsonl.
usage: closed_loop_fp.py <closed_loop_rate.py arguments>
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "mtd_internal"), str(ROOT / "tools")]
import endpoint_rule_fix  # noqa: E402

endpoint_rule_fix.install()
import endpoint_order  # noqa: E402

endpoint_order.install()          # §37c: no-op unless TIFS_EP_ORDER is rand / high
import closed_loop_rate as clr  # noqa: E402
from measure_mtd_resources import cg_usage, self_cpu  # noqa: E402
from tifs.config import CC as CC_CT  # noqa: E402

_run = clr.run


def run(a):
    endpoint_order.reset()
    c0 = (cg_usage(CC_CT), self_cpu(), time.time())
    m = _run(a)
    c1 = (cg_usage(CC_CT), self_cpu(), time.time())
    rec = {"run_id": m["run_id"], "arm": m["arm"], "attacker_type": m.get("attacker_type"), "block": m.get("block"),
           "window_s": round(c1[2] - c0[2], 2)}
    if None not in (c0[0], c1[0]):
        rec["cc_cpu_cores"] = round((c1[0] - c0[0] + c1[1] - c0[1]) / (c1[2] - c0[2]), 5)
    with open(Path(a.out) / "cc_cpu.jsonl", "a") as f:
        f.write(json.dumps(rec) + "\n")
    return m                     # meta.json's provenance.argv[0] (this script) records the endpoint rule


clr.run = run
if __name__ == "__main__":
    clr.main()
