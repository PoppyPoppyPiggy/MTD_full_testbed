#!/usr/bin/env python3
"""What the classifier would have said in finished runs without the packets of our own availability probe (EVAL_CRITERIA §47b/§47c).

  recompute_cti.py MODEL_DIR OUT RUN_DIR ...      .venv_gpu python (torch); reads the captures, changes nothing in the runs
For every run, twice: with all packets (must reproduce the logged output) and without the probe's.  A probe packet is a TCP packet
of the ground station on the probed port within 5 s of a probe's start (member_probes of meta.json); only the probe speaks TCP there.
Writes OUT/<run>.npz (clean, logged; columns as in meta.json) and prints per run the largest difference to the log and the share
of quiet seconds called an attack, before and after.
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti")]
from tifs.features import Featurizer  # noqa: E402

PROBE_S = 5.0


def probe_filter(probes, gcs):
    at = np.array([p["t"] for p in probes])

    def skip(t, ip, l4):
        if ip.src not in gcs and ip.dst not in gcs or not hasattr(l4, "window"):       # UDP has no window field
            return False
        k = np.flatnonzero((at <= t + .05) & (at > t - PROBE_S))
        return any(p in (probes[i]["mav_port"], probes[i]["web_port"]) for i in k for p in (l4.sport, l4.dport))
    return skip


def rows(run, meta, skip):
    from tifs.pcapio import packets
    fz = Featurizer(meta["t_capture_start"], skip=skip)
    todo = [(float(p.time), c, p) for c in ("br", "wifi") for p in packets(run / f"{c}.pcap")]
    for _, c, p in sorted(todo, key=lambda x: x[0]):
        fz.add(c, p)
    return [fz.row(w) for w in range(int(max(e["t_rel"] for e in meta["mtd_log"])))]


def one(job):
    from live_cti_hier import LiveCTIHier
    model, out, run = job
    meta, cti = json.loads((run / "meta.json").read_text()), LiveCTIHier(model)
    log, k = meta["mtd_log"], meta.get("stack", 0)
    cols, w = list(log[0]["cti"]), [int(e["t_rel"]) - 1 for e in log]
    logged = np.array([[e["cti"][c] for c in cols] for e in log], float)
    gcs = {f"10.{13 + k}.0.4", "192.168.13.14"}

    def outputs(skip):
        r = rows(run, meta, skip)
        return np.array([[{**a, **b, **c}[n] for n in cols] for a, b, c in map(cti.infer, (r[:i + 1] for i in w))], float)
    again, clean = outputs(None), outputs(probe_filter(meta["member_probes"], gcs))
    np.savez_compressed(out / f"{run.name}.npz", clean=clean.astype(np.float32), logged=logged.astype(np.float32), cols=cols, w=w)
    quiet, b = np.array([e["t_decision"] for e in log]) < meta["attacker"]["t_start"], cols.index("pt_benign")
    far = np.abs(again - logged).max(1)
    return {"run": run.name, "seconds": len(w), "log_reproduced": round(float((far < .02).mean()), 3),
            "quiet_alarm_logged": round(float((logged[quiet, b] < .5).mean()), 3), "quiet_alarm_clean": round(float((clean[quiet, b] < .5).mean()), 3)}


if __name__ == "__main__":
    model, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(2) as ex:
        for r in ex.map(one, [(model, out, Path(d)) for d in sys.argv[3:]]):
            print(json.dumps(r), flush=True)
