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

Each (mechanism, intensity) is held with no attack running, for a whole number of move periods (at least MIN_PERIODS
and at least WINDOW seconds): the switch-on is itself a move, so a window shorter than the period charged one full move
to a fraction of it (60 s at level 0.5, period 120 s, doubled the cost per second).  Levels: 0.25 (off below the
0.4/0.5 hysteresis, kept as a check), 0.5, 0.75, 1.0.

Output: ~/tifs/results/mtd_resource_costs.json  {"rows": [...], "reference": {...}}
usage: measure_mtd_resources.py [--window 60] [--levels 0.5,0.75,1.0]
"""
import argparse
import glob
import json
import math
import resource
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.config import CC, FC, MECHS, MOVING_MECHS, RESOURCE_COSTS, WIFI_MECHS as WIFI, move_period_s  # noqa: E402
from tifs.probes import gcs_heartbeat_monitor, legit_probe, legit_probe_member, max_gap_since  # noqa: E402
from tifs.testbed import ns, prepare, sh  # noqa: E402
from tifs.hop import HOP_KEY, HOP_SCHEDULE  # noqa: E402

# --member (2026-12-17): run with TIFS_HOP_SCHEDULE=1; a member client that follows the hop schedule is probed next
# to the uninformed one, every PROBE_EVERY s (more often than the default 10 s, to catch slot boundaries)
MEMBER = False
PROBE_EVERY = 10


MIN_PERIODS = 2


def hold_s(mech, level, window):
    """measurement time: a whole number of move periods, >= MIN_PERIODS periods and >= window"""
    if mech not in MOVING_MECHS:
        return window
    T = move_period_s(level)
    return T * max(MIN_PERIODS, math.ceil(window / T))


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
    mon = gcs_heartbeat_monitor(window + 2, store)
    time.sleep(1)
    c0, f0, b0, s0, t0 = cg_usage(CC), cg_usage(FC), link_bytes(), self_cpu(), time.time()
    n_log0 = len(mm.log)
    probes, ok, ok_m, fails_m = 0, 0, 0, []
    next_probe = t0
    while time.time() - t0 < window:
        mm.step(a)                                  # re-randomises when the mechanism's period elapses
        if time.time() >= next_probe:
            p = legit_probe()
            probes += 1
            ok += int(bool(p.get("mav_tcp")) and bool(p.get("web")))
            if MEMBER:
                pm = legit_probe_member(HOP_KEY, mm.param.get("mav_port_hop_period", 0.0),
                                        mm.param.get("web_port_hop_period", 0.0))
                good = bool(pm.get("mav_tcp")) and bool(pm.get("web"))
                ok_m += int(good)
                if not good:
                    fails_m.append({"t": round(time.time() - t0, 1), **pm})
            next_probe += PROBE_EVERY
        time.sleep(1)
    dt = time.time() - t0
    c1, f1, b1, s1 = cg_usage(CC), cg_usage(FC), link_bytes(), self_cpu()
    mon.join()
    acts = mm.log[n_log0:]
    mm.revert_all()
    gap = max_gap_since(store.get("gcs"), t0)
    return {"mech": mech, "level": level, "window_s": round(dt, 1),
            "cc_cpu_s": None if c0 is None else (c1 - c0 + s1 - s0) / dt,
            "fc_cpu_s": None if f0 is None else (f1 - f0) / dt,
            "c2_bytes_s": None if b0 is None else (b1 - b0) / dt,
            "c2_gap_s": gap,
            "legit_unavail": 1 - ok / max(probes, 1),
            **({"legit_unavail_uninformed": 1 - ok / max(probes, 1),
                "legit_unavail_member": 1 - ok_m / max(probes, 1), "member_failures": fails_m,
                "hop_schedule": True, "probes": probes} if MEMBER else {}),
            "moves": sum(1 for e in acts if e["what"] in ("move", "set")),
            "refused": sum(1 for e in acts if e["what"] == "refused"),
            "fc_param_writes_per_min": 60 * sum(int(e.get("acked") or 0) for e in acts) / dt,
            "failed": [e for e in acts if e["what"] == "failed"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", type=float, default=60)
    ap.add_argument("--levels", default="0.5,0.75,1.0")
    ap.add_argument("--ref-reps", type=int, default=3)
    ap.add_argument("--out", default=str(RESOURCE_COSTS))
    ap.add_argument("--mechs", default="", help="only these mechanisms (comma separated), plus the references")
    ap.add_argument("--member", action="store_true", help="probe a schedule-following member too (needs "
                    "TIFS_HOP_SCHEDULE=1)")
    ap.add_argument("--probe-every", type=float, default=10)
    x = ap.parse_args()
    global MEMBER, PROBE_EVERY
    MEMBER, PROBE_EVERY = x.member, x.probe_every
    if MEMBER and not HOP_SCHEDULE:
        raise SystemExit("--member needs TIFS_HOP_SCHEDULE=1")
    out = Path(x.out)
    res = json.loads(out.read_text()) if out.exists() else {"rows": []}
    done = {(r["mech"], r["level"], r.get("context"), r.get("rep", 0)) for r in res["rows"]}
    plan = []
    for ctx in ("flight", "ground"):
        plan += [("none", 0.0, ctx, k) for k in range(x.ref_reps)]
        plan += [(m, float(l), ctx, 0) for m in MECHS for l in x.levels.split(",")
                 if (m in WIFI) == (ctx == "ground") and (not x.mechs or m in x.mechs.split(","))]
    cur_ctx = None
    for i, (mech, level, ctx, k) in enumerate(plan):
        if (mech, level, ctx, k) in done:
            continue
        if ctx != cur_ctx or i % 8 == 0:              # re-prepare periodically (battery drain, mission end)
            prepare(ctx)
            cur_ctx = ctx
        mm = MultiMTD(in_flight=(ctx == "flight"))
        mm.revert_all()
        try:
            row = hold(mm, mech, level, hold_s(mech, level, x.window))
        finally:
            mm.revert_all()
        row.update(context=ctx, rep=k, t=time.time())
        res["rows"].append(row)
        out.write_text(json.dumps(res, indent=1, default=str))
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
