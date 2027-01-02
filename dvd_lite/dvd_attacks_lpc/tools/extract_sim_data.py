#!/usr/bin/env python3
"""Compact copy of finished stage runs for fitting the stage simulator (read only; nothing is started or changed).

    python3 tools/extract_sim_data.py RUNS_DIR -o DIR [--cti CLEAN]     CLEAN: output of tools/recompute_cti.py

Writes DIR/runs.json.gz  one entry per valid run: attempts, rescans, moves, decoy intensity, member probes, CPU / bytes
       DIR/cti.npz       per run the classifier's output of every one-second window (columns in runs.json.gz)
Times are seconds since the attack started on the attacker's clock (the measurement pauses are taken out).
No address, port or key is copied.  An endpoint is written as "real" / "decoy" / "stale" from the defender's own log.
"""
import argparse
import gzip
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.metrics.progress import attack_clock, attack_progress, attempts, endpoint_timeline  # noqa: E402

CTI_PREFIX = ("pt_", "pn_")                         # technique now, technique next (with pn_none = no attack yet)


def endpoint_kind(a, timeline):
    ep = a.get("endpoint")
    if not ep:
        return None
    if a.get("deceived"):
        return "decoy"
    real = next(e["endpoints"] for e in reversed(timeline) if e["t"] <= a["t_start"])
    return "real" if int(ep.rpartition(":")[2]) in (real["mavlink"], real["web"]) else "stale"


def one(m, clean=None):
    att = m["attacker"]
    t0, pauses = att["t_start"], att.get("pauses", ())
    base = attack_clock(t0, pauses)
    clock = lambda t: round(attack_clock(t, pauses) - base, 2)          # noqa: E731
    tl = endpoint_timeline(m.get("mtd_actions") or [])
    log = m.get("mtd_log") or []
    row = {"scenario": m["scenario"], "path": m["path"], "arm": m["arm"], "block": m["block"], "window_s": m["window_s"],
           "progress": attack_progress(m).get("progress"), "ended": att.get("ended"), "overrun": bool(m.get("attacker_overrun")),
           "attempts": [{"tech": a["technique"], "i": a["i"], "t": clock(a["t_start"]),
                         "end": round(a.get("t_attack_end", clock(a["t_end"])), 2), "raw_s": round(a["t_end"] - a["t_start"], 2),
                         "status": a.get("status"), "achieved": bool(a.get("achieved")), "deceived": bool(a.get("deceived")),
                         "believed": a.get("believed"), "kind": endpoint_kind(a, tl), "dwell": a.get("dwell_after")}
                        for a in attempts(m)],
           "rescans": [{"mode": r["mode"], "t": clock(r["t_start"]), "s": round(r["t_end"] - r["t_start"], 2),
                        "error": bool(r.get("error"))} for r in att.get("rescans", [])],
           "candidates": [[clock(h["t"]), h["event"], h.get("n_candidates"), h.get("flagged")] for h in att.get("knowledge", [])],
           "moves": [[clock(e["t"]), e["mech"], e.get("what")] for e in (m.get("mtd_actions") or [])
                     if e["mech"] in ("ip_shuffle", "mav_port_hop", "web_port_hop", "mav_decoy", "fc_stream_div")],
           "member": [[clock(p["t"]), bool(p.get("mav_tcp")), bool(p.get("web"))] for p in m.get("member_probes", [])],
           "resources": m.get("resources"), "log_every_s": 1.0,
           "rho": {k: [round(float(e["rho"][k]), 4) for e in log] for k in (log[0]["rho"] if log else {})},
           "u": {k: [round(float(e["u"][k]), 3) for e in log] for k in (log[0].get("u") or {} if log else {})},
           "t_log": [clock(e["t_decision"]) for e in log]}
    cols = [c for c in (log[0]["cti"] if log else {}) if c.startswith(CTI_PREFIX)] + ["ps_none"] * bool(log)
    x = np.array([[e["cti"].get(c, np.nan) for c in cols] for e in log], dtype=np.float32) if log else np.zeros((0, 0), np.float32)
    if log and clean is not None:                     # the classifier's output without our own probe's packets
        z = np.load(clean)
        at = {c: i for i, c in enumerate(z["cols"])}
        if len(z["clean"]) != len(log):
            raise SystemExit(f"{clean}: {len(z['clean'])} rows for {len(log)} seconds")
        x = z["clean"][:, [at[c] for c in cols]]
    return row, cols, x


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("runs", type=Path)
    ap.add_argument("-o", type=Path, required=True)
    ap.add_argument("--cti", type=Path)
    a = ap.parse_args()
    a.o.mkdir(parents=True, exist_ok=True)
    rows, arrays, columns = [], {}, None
    for f in sorted(a.runs.glob("**/meta.json")):
        m = json.loads(f.read_text())
        if not m.get("valid_run") or "window_s" not in m or not (m.get("attacker") or {}).get("t_start"):
            continue
        row, cols, x = one(m, a.cti and a.cti / f"{f.parent.name}.npz")
        if cols:
            columns = columns or cols
            if cols != columns:
                raise SystemExit(f"{f}: other CTI columns")
            arrays[f"r{len(rows)}"] = (np.clip(x, 0, 1) * 10000).round().astype(np.uint16)
        rows.append(row)
    with gzip.open(a.o / "runs.json.gz", "wt") as g:
        json.dump({"cti_columns": columns, "runs": rows}, g)
    np.savez_compressed(a.o / "cti.npz", **arrays)
    print(json.dumps({"runs": len(rows), "cti_runs": len(arrays), "bytes": sum(p.stat().st_size for p in a.o.iterdir())}))


if __name__ == "__main__":
    main()
