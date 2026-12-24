#!/usr/bin/env python3
"""
Per-run network metrics (net_metrics.json in every run folder) and a summary over runs.

  net_metrics.py runs DIR[,DIR..] [--jobs 2]        add the passive part (pcap: heartbeat gaps, RFC 3550 jitter,
                                                    RFC 5481 PDV / IPDV, MAVLink sequence loss, throughput) to each
                                                    run's net_metrics.json, next to the active-probe part
  net_metrics.py summary DIR[,DIR..] --out JSON     p50 / p95 / p99 per phase over all runs (+ sample counts)
  net_metrics.py probecheck --on DIR --off DIR --out JSON
                                                    does the probe change the experiment?  heartbeat gaps and attack
                                                    success with and without it
Phases: pre (before the first attack step), attack, post; closed-loop runs also mtd (seconds with an MTD action).
"""
import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs import netprobe  # noqa: E402


def one(rdir):
    rdir = Path(rdir)
    from tifs.metrics.network import analyse_run
    meta = json.loads((rdir / "meta.json").read_text())
    try:
        _, rows = analyse_run(rdir)
    except Exception as e:  # noqa: BLE001
        rows = [{"phase": "error", "error": repr(e)}]
    netprobe.write_run_metrics(rdir, meta, passive=rows)
    return rdir.name


def run_dirs(spec):
    return [m.parent for d in spec.split(",") for m in sorted(Path(d).glob("*/meta.json"))]


def cmd_runs(a):
    todo = [d for d in run_dirs(a.dirs) if a.redo or "passive" not in
            (json.loads((d / "net_metrics.json").read_text()) if (d / "net_metrics.json").exists() else {})]
    with ProcessPoolExecutor(a.jobs) as ex:
        for i, name in enumerate(ex.map(one, todo)):
            print(f"[{i + 1}/{len(todo)}] {name}", flush=True)


def collect(dirs):
    out = []
    for d in run_dirs(dirs):
        f = d / "net_metrics.json"
        if f.exists():
            nm = json.loads(f.read_text())
            nm["_meta"] = json.loads((d / "meta.json").read_text())
            out.append(nm)
    return out


def pooled(runs):
    """per phase: active RTT (all probes pooled) and passive per-run p95s pooled"""
    res = {}
    for ph in ("pre", "attack", "post", "mtd", "all"):
        r = {}
        for key in ("wired_timesync", "wifi_timesync", "wired_command_ack", "wifi_command_ack"):
            vals = [x for nm in runs for x in [nm.get("active", {}).get(ph, {}).get(key)] if x]
            if vals:
                r[key] = {"runs": len(vals),
                          "rtt_ms_p50_median": float(np.median([v["rtt_ms_p50"] for v in vals if v["rtt_ms_p50"] is not None] or [np.nan])),
                          "rtt_ms_p95_median": float(np.median([v["rtt_ms_p95"] for v in vals if v["rtt_ms_p95"] is not None] or [np.nan])),
                          "rtt_ms_p99_median": float(np.median([v["rtt_ms_p99"] for v in vals if v["rtt_ms_p99"] is not None] or [np.nan])),
                          "loss_pct_mean": float(np.mean([v["loss_pct"] for v in vals])),
                          "samples": int(sum(v["rtt_ms_n"] for v in vals))}
                if "jitter_rfc3550_ms" in vals[0]:
                    r[key]["jitter_ms_median"] = float(np.nanmedian([v.get("jitter_rfc3550_ms") or np.nan for v in vals]))
        pas = [nm["passive"][ph] for nm in runs if ph in nm.get("passive", {})]
        if pas:
            r["passive"] = {k: float(np.nanmedian([p.get(k) if p.get(k) is not None else np.nan for p in pas]))
                            for k in ("hb_gap_s_p95", "jitter_ms_p95", "pdv_ms_p95", "ipdv_ms_p95", "loss_pct",
                                      "wifi_kbps_mean", "br_kbps_mean")}
            r["passive"]["runs"] = len(pas)
        if r:
            res[ph] = r
    dl = [nm["defence_loop"] for nm in runs if nm.get("defence_loop")]
    if dl:
        res["defence_loop"] = {"runs": len(dl), **{k: float(np.nanmedian([d[k] if d.get(k) is not None else np.nan for d in dl]))
                                                    for k in ("attack_to_detection_s", "detection_to_mtd_s", "decision_ms_p95")}}
    return res


def cmd_summary(a):
    runs = collect(a.dirs)
    res = {"runs": len(runs), "by_phase": pooled(runs)}
    Path(a.out).write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1)[:3000])


def cmd_probecheck(a):
    out = {}
    for tag, d in (("probe_on", a.on), ("probe_off", a.off)):
        runs = collect(d)
        gaps = [nm.get("passive", {}).get("all", {}).get("hb_gap_s_p95") for nm in runs]
        gmax = [nm.get("passive", {}).get("all", {}).get("hb_gap_s_max") for nm in runs]
        ach = [s.get("achieved") for nm in runs for s in nm["_meta"].get("steps", [])]
        out[tag] = {"runs": len(runs), "hb_gap_s_p95_per_run": gaps, "hb_gap_s_max_per_run": gmax,
                    "steps": len(ach), "steps_achieved": int(sum(bool(x) for x in ach)),
                    "objective_reached": [bool(nm["_meta"]["steps"][-1].get("achieved")) if nm["_meta"].get("steps") else None
                                          for nm in runs],
                    "wifi_kbps_mean": [nm.get("passive", {}).get("all", {}).get("wifi_kbps_mean") for nm in runs]}
    on, off = out["probe_on"], out["probe_off"]
    worst = lambda x: max([v for v in x if v is not None] or [0])  # noqa: E731
    reasons = []
    if worst(on["hb_gap_s_max_per_run"]) >= 5.0 > worst(off["hb_gap_s_max_per_run"]):
        reasons.append("C2 heartbeat gap reached the 5 s failsafe only with the probe")
    if worst(on["hb_gap_s_p95_per_run"]) > worst(off["hb_gap_s_p95_per_run"]) + 0.5:
        reasons.append("heartbeat-gap p95 more than 0.5 s worse with the probe")
    if on["steps"] and off["steps"] and on["steps_achieved"] / on["steps"] < off["steps_achieved"] / off["steps"] - 0.2:
        reasons.append("attack-step success more than 20 points lower with the probe")
    for tag, r in out.items():                          # nothing to compare is not "no difference"
        if not any(v is not None for v in r["hb_gap_s_max_per_run"]) or not r["steps"]:
            reasons.append(f"{tag}: no run with heartbeat gaps and attack steps")
    out["probe_ok"], out["reasons"] = not reasons, reasons
    Path(a.out).write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("runs"); r.add_argument("dirs"); r.add_argument("--jobs", type=int, default=2)
    r.add_argument("--redo", action="store_true")
    s = sub.add_parser("summary"); s.add_argument("dirs"); s.add_argument("--out", required=True)
    p = sub.add_parser("probecheck"); p.add_argument("--on", required=True); p.add_argument("--off", required=True)
    p.add_argument("--out", required=True)
    a = ap.parse_args()
    {"runs": cmd_runs, "summary": cmd_summary, "probecheck": cmd_probecheck}[a.cmd](a)


if __name__ == "__main__":
    main()
