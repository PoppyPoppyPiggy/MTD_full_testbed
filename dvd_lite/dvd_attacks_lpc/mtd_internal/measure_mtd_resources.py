#!/usr/bin/env python3
"""
Resource consumption of each MTD mechanism at each intensity on the DVD-lite testbed (WSL host, root).

Why: MTD intensity is a trade-off against the drone's limited resources.  The companion computer (CC) has a
small CPU, the C2 link has limited capacity, the GCS link must not go silent longer than the autopilot's GCS
failsafe timeout, and legitimate operator tools must keep working.  The policy has to choose intensities that
are optimal under these limits, so the cost of every intensity level is MEASURED here, per resource:

  cc_cpu_s        CPU seconds per second used by the CC container + the MTD executor (it runs on the CC in a
                  real deployment) - minus the no-MTD reference
  c2_bytes_s      extra bytes/s on the C2 Wi-Fi link (wlan1 tx+rx in the CC) - minus the reference
  c2_gap_s        largest GCS heartbeat gap while the mechanism runs (ArduPilot FS_GCS_TIMEOUT = 5 s)
  legit_unavail   fraction of legitimate-client probes (published endpoints, not informed) that failed
  fc_param_writes FC parameter writes per minute (flash / MAVLink load on the autopilot)
  moves           number of re-randomisations in the window (intensity -> period, multi_mtd.period)

Each (mechanism, intensity) is held for WINDOW seconds with no attack running.  Levels: 0.25 (off below the
0.4/0.5 hysteresis, kept as a check), 0.5, 0.75, 1.0.

Output: ~/tifs/results/mtd_resource_costs.json  {"rows": [...], "reference": {...}}
usage: measure_mtd_resources.py [--window 60] [--levels 0.5,0.75,1.0]
"""
import argparse
import glob
import json
import resource
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "cti")]
from collect_dvd_dataset import prepare, sh  # noqa: E402
from dvd_internal_mtd import CC, FC, ns  # noqa: E402
from measure_internal_mtd import GCS, GCS_MON, bg  # noqa: E402
from measure_mtd_effect import legit_probe  # noqa: E402
from multi_mtd import MECHS, MultiMTD  # noqa: E402

WIFI = {"wifi_psk_rot", "wifi_chan_hop"}


def cg_usage(container):
    cid = sh(f"docker inspect -f '{{{{.Id}}}}' {container}").stdout.strip()
    for p in glob.glob(f"/sys/fs/cgroup/system.slice/docker-{cid}.scope/cpu.stat") + \
            glob.glob(f"/sys/fs/cgroup/docker/{cid}/cpu.stat"):
        for line in open(p):
            if line.startswith("usage_usec"):
                return int(line.split()[1]) / 1e6
    return None


def link_bytes():
    out = ns(CC, "cat /sys/class/net/wlan1/statistics/tx_bytes /sys/class/net/wlan1/statistics/rx_bytes", check=False)
    try:
        return sum(int(x) for x in out.stdout.split())
    except ValueError:
        return None


def self_cpu():
    a, b = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + a.ru_stime + b.ru_utime + b.ru_stime


def hold(mm, mech, level, window):
    a = [0.0] * len(MECHS)
    if mech != "none":
        a[MECHS.index(mech)] = level
    store = {}
    mon = threading.Thread(target=bg, args=(GCS, GCS_MON, window + 2, store, "gcs"))
    mon.start()
    time.sleep(1)
    c0, f0, b0, s0, t0 = cg_usage(CC), cg_usage(FC), link_bytes(), self_cpu(), time.time()
    n_log0 = len(mm.log)
    probes, ok = 0, 0
    next_probe = t0
    while time.time() - t0 < window:
        mm.step(a)                                  # re-randomises when the mechanism's period elapses
        if time.time() >= next_probe:
            p = legit_probe()
            probes += 1
            ok += int(bool(p.get("mav_tcp")) and bool(p.get("web")))
            next_probe += 10
        time.sleep(1)
    dt = time.time() - t0
    c1, f1, b1, s1 = cg_usage(CC), cg_usage(FC), link_bytes(), self_cpu()
    mon.join()
    acts = mm.log[n_log0:]
    mm.revert_all()
    gaps = [g for (s, g) in (store.get("gcs") or {}).get("gaps", []) if s >= t0]
    return {"mech": mech, "level": level, "window_s": round(dt, 1),
            "cc_cpu_s": None if c0 is None else (c1 - c0 + s1 - s0) / dt,
            "fc_cpu_s": None if f0 is None else (f1 - f0) / dt,
            "c2_bytes_s": None if b0 is None else (b1 - b0) / dt,
            "c2_gap_s": round(max(gaps), 3) if gaps else None,
            "legit_unavail": 1 - ok / max(probes, 1),
            "moves": sum(1 for e in acts if e["what"] in ("move", "set")),
            "refused": sum(1 for e in acts if e["what"] == "refused"),
            "fc_param_writes_per_min": 60 * sum(len(e.get("rates") or {}) for e in acts) / dt}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", type=float, default=60)
    ap.add_argument("--levels", default="0.5,0.75,1.0")
    ap.add_argument("--ref-reps", type=int, default=3)
    ap.add_argument("--out", default="/home/user/tifs/results/mtd_resource_costs.json")
    x = ap.parse_args()
    out = Path(x.out)
    res = json.loads(out.read_text()) if out.exists() else {"rows": []}
    done = {(r["mech"], r["level"], r.get("context"), r.get("rep", 0)) for r in res["rows"]}
    plan = []
    for ctx in ("flight", "ground"):
        plan += [("none", 0.0, ctx, k) for k in range(x.ref_reps)]
        plan += [(m, float(l), ctx, 0) for m in MECHS for l in x.levels.split(",")
                 if (m in WIFI) == (ctx == "ground")]
    cur_ctx = None
    for i, (mech, level, ctx, k) in enumerate(plan):
        if (mech, level, ctx, k) in done:
            continue
        if ctx != cur_ctx or i % 8 == 0:              # re-prepare periodically (battery drain, mission end)
            prepare(ctx, {})
            cur_ctx = ctx
        mm = MultiMTD(in_flight=(ctx == "flight"))
        mm.revert_all()
        row = hold(mm, mech, level, x.window)
        row.update(context=ctx, rep=k, t=time.time())
        res["rows"].append(row)
        out.write_text(json.dumps(res, indent=1, default=str))
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
