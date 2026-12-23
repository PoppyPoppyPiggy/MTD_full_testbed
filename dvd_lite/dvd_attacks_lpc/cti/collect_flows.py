#!/usr/bin/env python3
"""
Real runs of the 40 attack flows (tifs/flow_graph.py: 39 graph paths + SC7) on the DVD-lite testbed (WSL, root).

Order: round-robin over repetitions (every flow once in a shuffled order, then every flow again, ...), so a slow
drift of the testbed over the night does not fall on one flow.  Repetition r runs in context CONTEXTS[r].
A run is kept only if every step has status "ok" and the C2 heartbeat came back after prepare; otherwise its
folder is moved to <out>_failed_<date>/ (not deleted) and the run is collected again at the end (up to --retries).
Run folders and meta.json have the same format as collect_campaigns.py (kind "campaign"), plus "flow".

usage: collect_flows.py --out ~/tifs/data/cti_flows40 [--reps 3] [--seed 1] [--retries 2]
"""
import argparse
import json
import random
import shutil
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from tifs.config import ATTACKER_IP, DATA  # noqa: E402
from tifs import netprobe  # noqa: E402
from tifs.flow_graph import FLOWS  # noqa: E402
from tifs.provenance import provenance  # noqa: E402
from tifs.run_record import attack_end, attack_start  # noqa: E402
from tifs.scenario_runner import run_steps  # noqa: E402
from tifs.testbed import fc_state, post, prepare, sh, start_captures, stop  # noqa: E402

PRE_S, POST_S = 20, 15
PROBE = True                                  # --probe off for the probe on/off check
PROBE_CFG = {"script": "cti/net_probe.py", "where": "GCS container", "paths": ["wired", "wifi"], "timesync_hz": 1.0,
             "command": "MAV_CMD_REQUEST_MESSAGE(AUTOPILOT_VERSION)", "command_every_s": 30.0, "timeout_s": 3.0,
             "local_ports": [47101, 47102], "excluded_from_features": True}
CONTEXTS = ["flight", "flight", "ground"]


def run_flow(out: Path, rid: str, fid: str, context: str, rng: random.Random) -> dict:
    steps = list(FLOWS[fid])
    rdir = out / rid
    rdir.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": rid, "attack": "campaign", "kind": "campaign", "flow": fid,
            "scenario": fid if fid.startswith("SC") else None, "context": context, "attacker_ip": ATTACKER_IP,
            "path": steps, "path_str": ">".join(steps), "steps": [], "provenance": provenance()}
    meta["net_probe"] = dict(PROBE_CFG, enabled=PROBE)
    procs, probe, logs = [], None, []
    live = threading.Event()

    def progress():                          # for the live dashboard: steps finished so far, step under way
        while not live.wait(3):
            done = list(meta["steps"])
            if "t_capture_start" not in meta:        # still preparing
                continue
            cur = steps[len(done)] if len(done) < len(steps) and time.time() - meta["t_capture_start"] >= PRE_S else None
            (rdir / "progress.json").write_text(json.dumps(
                {"run_id": rid, "flow": fid, "context": context, "path": steps, "t_capture_start": meta["t_capture_start"],
                 "current": cur, "current_i": len(done) if cur else None,
                 "steps": [{k: s.get(k) for k in ("i", "technique", "t_start", "t_end", "status", "achieved", "elapsed_s")}
                           for s in done]}, default=str))
    threading.Thread(target=progress, daemon=True).start()
    try:
        meta["prepare"] = prepare(context)
        meta["fc_initial"] = fc_state()
        procs, meta["bridge"] = start_captures(rdir)
        meta["t_capture_start"] = time.time()
        probe = netprobe.start(rdir, PROBE_CFG["command_every_s"]) if PROBE else None
        time.sleep(PRE_S)
        run_steps(steps, rng, meta["steps"], logs)
        meta["t_attack_start"], meta["t_attack_end"] = attack_start(meta), attack_end(meta)
        time.sleep(POST_S)
    except Exception as e:  # noqa: BLE001  a crashed run is recorded and collected again
        meta["error"] = repr(e)
    finally:
        live.set()
        netprobe.stop(probe)
        stop(procs)
        meta["t_capture_end"] = time.time()
        (rdir / "attack.jsonl").write_text("".join(logs))
        meta["status"] = run_status(meta, len(steps))
        (rdir / "meta.json").write_text(json.dumps(meta, indent=2, default=str))
        try:                                  # active-probe part now; the pcap part is added by tools/net_metrics.py
            netprobe.write_run_metrics(rdir, meta, probe_cfg=meta["net_probe"])
        except Exception as e:  # noqa: BLE001
            print(f"net_metrics failed for {rid}: {e!r}", flush=True)
    return meta


def run_status(meta: dict, n_steps: int) -> str:
    if meta.get("error"):
        return "env_error"
    if len(meta["steps"]) != n_steps:
        return "incomplete"
    bad = [s.get("status", "ok") for s in meta["steps"] if s.get("status", "ok") != "ok"]
    if bad:
        return bad[0]
    prep = meta.get("prepare") or {}
    if not (prep.get("ok", True) and prep.get("hb", True)):       # records before 2026-12-23 have no "ok"
        return "env_error"
    return "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(DATA / "cti_flows40"))
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--flows", default=",".join(FLOWS))
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--retries", type=int, default=2)
    ap.add_argument("--rep-start", type=int, default=0)
    ap.add_argument("--probe", choices=["on", "off"], default="on")
    a = ap.parse_args()
    global PROBE
    PROBE = a.probe == "on"
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    failed_dir = Path(f"{out}_failed_{time.strftime('%Y%m%d')}")
    sh(f"docker cp {HERE / 'attack_lib.py'} attacker:/tmp/attack_lib.py")
    flows = a.flows.split(",")
    plan = []
    for r in range(a.rep_start, a.rep_start + a.reps):
        order = flows[:]
        random.Random(a.seed * 100 + r).shuffle(order)
        plan += [(f, CONTEXTS[r % len(CONTEXTS)], r) for f in order]
    (out / "plan.json").write_text(json.dumps({"plan": plan, "provenance": provenance(a.seed, vars(a))}))
    t0 = time.time()
    for attempt in range(a.retries + 1):
        todo = [(i, p) for i, p in enumerate(plan) if not any(out.glob(f"*_{p[0]}_{p[1]}_r{p[2]}/meta.json"))]
        if not todo:
            break
        for i, (fid, ctx, r) in todo:
            tag = f"{fid}_{ctx}_r{r}"
            rid = f"{time.strftime('%Y%m%dT%H%M%S')}_{tag}"
            m = run_flow(out, rid, fid, ctx, random.Random(a.seed * 10_000 + i + 1000 * attempt))
            print(f"[{i+1}/{len(plan)} try {attempt}] {rid} status={m['status']} "
                  f"steps={[s.get('status') for s in m['steps']]} elapsed={time.time()-t0:.0f}s", flush=True)
            if m["status"] != "ok":
                failed_dir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(out / rid), str(failed_dir / rid))
    left = [p for p in plan if not any(out.glob(f"*_{p[0]}_{p[1]}_r{p[2]}/meta.json"))]
    print(json.dumps({"collected": len(plan) - len(left), "planned": len(plan), "missing": left}), flush=True)
    post("reset", 60)
    sys.exit(1 if left else 0)


if __name__ == "__main__":
    main()
