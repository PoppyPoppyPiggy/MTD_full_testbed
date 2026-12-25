#!/usr/bin/env python3
"""
Realised resource use of the closed-loop arms (§33, §37) against the budget, two ways:

1. cost model (the simulator's): every 1 s window of a run's mtd_log, the mechanisms in force (`applied`: static
   levels; movers at their rate `rho`) are charged as the simulator charges them (RateEnv._use: U[ctx][m, level]
   for static mechanisms, the measured piecewise-linear line _use_at(m, rho) for movers, divided by env.scale).
   The simulator's budget is on the episode mean of this use, per resource; the per-window values are reported
   too.  The env is built as a seed process builds it (training replaced), so the cost model is that of CODE_DIR.
2. measured C2 bytes: wifi.pcap is the capture on the CC's wlan1 (tifs/testbed.py), the interface whose rx+tx
   bytes resources_e.json measured.  Bytes per second of every frame (wire length) between the capture start and
   min(capture end, start + 600 s), with the Wi-Fi attacker's frames (its MAC, from its IP in meta.wifi_attacker)
   left out; the extra use of an arm is its rate minus that of the same block's ACL-only (none) run, divided by
   env.scale[c2_bytes_s].  CC CPU was not logged in the closed loop, so it has the cost model only.

usage: realised_use.py CODE_DIR RUNS_DIR OUT_JSON -- <a seed process's arguments>
"""
import glob
import json
import struct
import sys
from pathlib import Path

import numpy as np

code, runs_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
argv = sys.argv[sys.argv.index("--") + 1:]
sys.path[:0] = [str(code / "mtd"), str(code)]
import multi_mtd_ppo as mm  # noqa: E402
import rate_policy as rp  # noqa: E402

WINDOW_S = 600.0


def pcap_rate(path, t0, t1, skip_ip):
    """bytes/s on the link in [t0, t1], frames to or from the MAC that carries skip_ip left out"""
    with open(path, "rb") as f:
        hdr = f.read(24)
        magic = struct.unpack("<I", hdr[:4])[0]
        en = "<" if magic in (0xa1b2c3d4, 0xa1b23c4d) else ">"
        nano = magic in (0xa1b23c4d, 0x4d3cb2a1)
        skip_mac, tot, skipped, buf = set(), 0, 0, []
        ipb = bytes(int(x) for x in skip_ip.split(".")) if skip_ip else None
        while True:
            h = f.read(16)
            if len(h) < 16:
                break
            ts, tf, incl, orig = struct.unpack(en + "IIII", h)
            data = f.read(incl)
            t = ts + tf * (1e-9 if nano else 1e-6)
            if ipb and len(data) >= 34 and data[12:14] == b"\x08\x00":
                if data[26:30] == ipb:
                    skip_mac.add(data[6:12])
                if data[30:34] == ipb:
                    skip_mac.add(data[0:6])
            elif ipb and len(data) >= 42 and data[12:14] == b"\x08\x06" and data[28:32] == ipb:
                skip_mac.add(data[6:12])
            if t0 <= t <= t1:
                buf.append((data[0:6], data[6:12], orig))
    for d, s, n in buf:
        if d in skip_mac or s in skip_mac:
            skipped += n
        else:
            tot += n
    return tot / (t1 - t0), skipped / (t1 - t0)


def lv_index(x):
    return int(np.argmin([abs(x - l) for l in mm.LEVELS]))


def run_use(env, m):
    env.ctx = m["context"]
    W = []
    for e in m["mtd_log"]:
        if e.get("t_rel", 0) > WINDOW_S:
            break
        ap, rho = e.get("applied") or {}, e.get("rho") or {}
        u = np.zeros(len(mm.RESOURCES))
        for i, name in enumerate(mm.MECHS):
            if i in env.mov:
                r = float(rho.get(name, 0.0)) if float(ap.get(name, 0.0)) > 0 else 0.0
                if r > 0:
                    u = u + env._use_at(i, r)
            elif float(ap.get(name, 0.0)) > 0:
                u = u + env.U[env.ctx][i, lv_index(float(ap[name]))]
        W.append(u / env.scale)
    return np.array(W)


def probe(env, B, **kw):
    B = np.atleast_1d(np.asarray(B, dtype=float))
    rows = []
    for f in sorted(glob.glob(str(runs_dir / "*" / "meta.json"))):
        m = json.load(open(f))
        if not m.get("valid_run"):
            continue
        W = run_use(env, m)
        if not len(W):
            continue
        t0 = float(m["t_capture_start"])
        t1 = min(float(m["t_capture_end"]), t0 + WINDOW_S)
        wa = (m.get("wifi_attacker") or {}).get("ip")
        pc = Path(f).parent / "wifi.pcap"
        c2, c2_att = pcap_rate(pc, t0, t1, wa) if pc.exists() else (None, None)
        rows.append({"run": m["run_id"], "block": m.get("block"), "arm": m["arm"], "type": m["attacker_type"],
                     "scenario": m["scenario"], "context": m["context"], "n_windows": len(W),
                     "mean": dict(zip(mm.RESOURCES, map(float, W.mean(0)))),
                     "p95": dict(zip(mm.RESOURCES, map(float, np.percentile(W, 95, axis=0)))),
                     "frac_windows_over": dict(zip(mm.RESOURCES, map(float, (W > B).mean(0)))),
                     "over_budget_mean": bool((W.mean(0) > B + 1e-9).any()),
                     "c2_bytes_s_measured": c2, "c2_bytes_s_attacker": c2_att})
    # measured extra C2 use, paired with the same block's ACL-only run
    none = {(r["block"], r["type"]): r for r in rows if r["arm"] == "none"}
    for r in rows:
        n = none.get((r["block"], r["type"]))
        if n and r["c2_bytes_s_measured"] is not None and n["c2_bytes_s_measured"] is not None:
            r["c2_extra_measured_norm"] = (r["c2_bytes_s_measured"] - n["c2_bytes_s_measured"]) / float(
                env.scale[mm.RESOURCES.index("c2_bytes_s")])
    summ = {}
    for arm in sorted({r["arm"] for r in rows}):
        for ty in sorted({r["type"] for r in rows}):
            rs = [r for r in rows if r["arm"] == arm and r["type"] == ty]
            if not rs:
                continue
            M = np.array([[r["mean"][k] for k in mm.RESOURCES] for r in rs])
            ex = [r["c2_extra_measured_norm"] for r in rs if "c2_extra_measured_norm" in r]
            summ[f"{arm}|{ty}"] = {
                "runs": len(rs),
                "model_mean": dict(zip(mm.RESOURCES, map(float, M.mean(0)))),
                "model_max_run": dict(zip(mm.RESOURCES, map(float, M.max(0)))),
                "runs_over_budget": int(sum(r["over_budget_mean"] for r in rs)),
                "frac_windows_over": {k: float(np.mean([r["frac_windows_over"][k] for r in rs])) for k in mm.RESOURCES},
                "c2_bytes_s_measured_mean": float(np.mean([r["c2_bytes_s_measured"] for r in rs])),
                "c2_extra_measured_norm_mean": float(np.mean(ex)) if ex else None,
                "c2_extra_measured_norm_ci95": (float(1.96 * np.std(ex, ddof=1) / np.sqrt(len(ex))) if len(ex) > 1 else None)}
    res = {"runs_dir": str(runs_dir), "code": str(code), "budget": dict(zip(mm.RESOURCES, map(float, B))),
           "scale": dict(zip(mm.RESOURCES, map(float, env.scale))), "summary": summ, "rows": rows}
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps({"budget": res["budget"], "summary": summ}, indent=1))
    raise SystemExit(0)


rp.train_rate = probe
sys.argv = ["multi_mtd_ppo.py"] + argv
try:
    mm.main()
except SystemExit as e:
    if e.code not in (0, None):
        raise
