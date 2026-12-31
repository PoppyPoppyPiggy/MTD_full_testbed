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
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.config import CC, FC, MECHS, RESOURCE_COSTS, WIFI_MECHS as WIFI  # noqa: E402
from tifs.probes import gcs_heartbeat_monitor, legit_probe, legit_probe_member, max_gap_since  # noqa: E402
from tifs.testbed import ns, prepare, sh  # noqa: E402
from tifs.hop import HOP_KEY, HOP_SCHEDULE  # noqa: E402

# --member (2026-12-17): run with TIFS_HOP_SCHEDULE=1; a member client that follows the hop schedule is probed next
# to the uninformed one, every PROBE_EVERY s (more often than the default 10 s, to catch slot boundaries)
MEMBER = False
PROBE_EVERY = 10


def cg_usage(container):
    cid = sh(f"docker inspect -f '{{{{.Id}}}}' {container}").stdout.strip()
    for p in glob.glob(f"/sys/fs/cgroup/system.slice/docker-{cid}.scope/cpu.stat") + \
            glob.glob(f"/sys/fs/cgroup/docker/{cid}/cpu.stat"):
        for line in open(p):
            if line.startswith("usage_usec"):
                return int(line.split()[1]) / 1e6
    return None


def link_bytes():
    # /proc/net/dev, not /sys/class/net: nsenter -n switches the network namespace but keeps the host's sysfs mount,
    # so /sys/class/net/wlan1 there is the host's own (idle) wlan1 and every earlier c2_bytes_s read 0 (2026-12-25)
    out = ns(CC, "cat /proc/net/dev", check=False)
    for line in out.stdout.splitlines():
        name, _, rest = line.partition(":")
        if name.strip() == "wlan1":
            f = rest.split()
            try:
                return int(f[0]) + int(f[8])           # rx_bytes + tx_bytes
            except (IndexError, ValueError):
                return None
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
    # C2 down time on the Wi-Fi path (EVAL_CRITERIA 26): a heartbeat gap > 2 s (tifs/attacks/success.py, two
    # consecutive 1 Hz heartbeats missing) counts as down from 1 s after the last heartbeat until the next one
    gaps = [d for (s, d) in (store.get("gcs") or {}).get("gaps", []) if s >= t0]
    c2_down = sum(d - 1.0 for d in gaps if d > 2.0)
    member = (1 - ok_m / max(probes, 1)) if MEMBER else 0.0
    return {"mech": mech, "level": level, "window_s": round(dt, 1),
            "c2_down_frac": c2_down / dt, "legit_unavail_any": max(c2_down / dt, member, 1 - ok / max(probes, 1)),
            "static_intensity": getattr(mm, "static_intensity", "registered"),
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
            "fc_param_writes_per_min": 60 * sum(len(e.get("rates") or {}) for e in acts) / dt}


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
    ap.add_argument("--reps", type=int, default=1, help="repetitions per (mechanism, level, context)")
    ap.add_argument("--mover-window", action="store_true", help="moving mechanisms: window = 3 periods + 10 s "
                    "(>= 3 moves at every level), static ones --window (EVAL_CRITERIA 26)")
    ap.add_argument("--mech-levels", default="", help="per-mechanism levels, e.g. src_quarantine=0.5:1.0;...")
    ap.add_argument("--part", default="0/1")
    x = ap.parse_args()
    global MEMBER, PROBE_EVERY
    MEMBER, PROBE_EVERY = x.member, x.probe_every
    if MEMBER and not HOP_SCHEDULE:
        raise SystemExit("--member needs TIFS_HOP_SCHEDULE=1")
    out = Path(x.out)
    res = json.loads(out.read_text()) if out.exists() else {"rows": []}
    done = {(r["mech"], r["level"], r.get("context"), r.get("rep", 0)) for r in res["rows"]}
    ml = dict(kv.split("=") for kv in x.mech_levels.split(";") if kv)
    plan = []
    for k in range(x.reps):
        for ctx in ("flight", "ground"):
            if k < x.ref_reps:
                plan += [("none", 0.0, ctx, k)]
            plan += [(m, float(l), ctx, k) for m in MECHS for l in ml.get(m, x.levels).replace(":", ",").split(",")
                     if (m in WIFI) == (ctx == "ground") and (not x.mechs or m in x.mechs.split(","))]
    pi, pn = (int(v) for v in x.part.split("/"))
    plan = plan[pi::pn]
    from tifs.config import MOVING_MECHS, move_period_s
    cur_ctx = None
    for i, (mech, level, ctx, k) in enumerate(plan):
        if (mech, level, ctx, k) in done:
            continue
        if ctx != cur_ctx or i % 8 == 0:              # re-prepare periodically (battery drain, mission end)
            prepare(ctx)
            cur_ctx = ctx
        mm = MultiMTD(in_flight=(ctx == "flight"))
        mm.revert_all()
        win = 3 * move_period_s(level) + 10 if (x.mover_window and mech in MOVING_MECHS) else x.window
        row = hold(mm, mech, level, win)
        row.update(context=ctx, rep=k, t=time.time())
        res["rows"].append(row)
        out.write_text(json.dumps(res, indent=1, default=str))
        print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()
