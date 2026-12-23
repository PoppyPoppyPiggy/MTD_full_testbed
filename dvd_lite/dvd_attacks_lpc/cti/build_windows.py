#!/usr/bin/env python3
"""
Pipeline step 03 - raw runs (steps 01, 02) -> 1-second window feature table for the CTI classifier.

One row = one 1 s window (= one policy step).  Features come from tifs/features.py (the same code the live
closed loop uses).  Identity is never a feature; the attacker IP is used ONLY for the ground-truth label.
Two labels are written so the effect of label noise can be measured:
  label_time : window overlaps an attack step
  label      : label_time AND the attacker sent >= 1 packet in the window (attributed), else benign
Scenario runs also get scenario, latest_step and next_tech (ground truth for the forecaster).

A retrying attacker's failed attempts and re-scans are attack windows too (tifs/run_record.py attack_intervals).
A run without both captures, or an attack run without a single attacker packet, is not usable: it is listed, left out,
and the exit code is 1 (0 with --allow-skipped), so missing data cannot pass as benign traffic.

usage: build_windows.py RAW_DIR[,RAW_DIR2] OUT.csv [--allow-skipped]
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs import pcapio  # noqa: E402
from tifs.features import Featurizer  # noqa: E402
from tifs.run_record import attack_end, attack_intervals, attack_start  # noqa: E402
from tifs.taxonomy import STAGE  # noqa: E402


def window_rows(run_dir: Path):
    meta = json.loads((run_dir / "meta.json").read_text())
    t0, t1 = meta["t_capture_start"], meta["t_capture_end"]
    ta, tb = attack_start(meta), attack_end(meta)
    n = int(t1 - t0) + 1
    fz = Featurizer(t0)
    for cap in ("br", "wifi"):
        f = pcapio.resolve(run_dir / f"{cap}.pcap")         # X.pcap or X.pcap.zst (tools/pcap_zstd.sh)
        if not f.exists() or (f.suffix != ".zst" and f.stat().st_size < 30):
            raise ValueError(f"{cap}.pcap is missing or empty")
        for pkt in pcapio.packets(f):
            if float(pkt.time) - t0 < n:
                fz.add(cap, pkt)
    attacker_pkts = fz.attacker_pkts

    # ground-truth intervals: one per scenario step, or the single attack of a single-attack run
    if meta.get("steps"):
        steps = attack_intervals(meta["steps"])
    elif ta is not None:
        steps = [(meta["attack"], ta, tb, 0)]
    else:
        steps = []
    if any(tech != "benign" for tech, *_ in steps) and not sum(attacker_pkts.values()):
        raise ValueError("attack run without any attacker packet in the capture")
    path = meta.get("path_str", meta["attack"])
    nexts = {s["i"]: s.get("next_technique", "END") for s in meta.get("steps", [])}
    rows = []
    for w in range(n):
        ts = t0 + w
        act = [(tech, i) for tech, s, e, i in steps if ts + 1 > s and ts < e]
        tech, step_i = act[-1] if act else ("benign", -1)
        started = [i for _, s, _, i in steps if ts + 1 > s]          # latest step already started (or running)
        last_i = max(started) if started else -1
        r = {"run_id": meta["run_id"], "attack": meta["attack"], "context": meta["context"], "w": w,
             "kind": meta.get("kind", "single"), "path": path, "step_i": step_i,
             "scenario": meta.get("scenario", "none"), "latest_step": last_i,
             "next_tech": ("none" if last_i < 0 else nexts.get(last_i, "END")) if nexts else "none",
             "t_rel_attack": (ts - ta) if ta else np.nan}
        r.update(fz.row(w))
        r["label_time"] = tech
        r["label"] = tech if (act and attacker_pkts[w] > 0) else "benign"
        r["stage"] = STAGE[r["label"]]
        r["attacker_pkts"] = int(attacker_pkts[w])       # ground truth only, dropped before training
        rows.append(r)
    return rows


def main():
    args = [x for x in sys.argv[1:] if x != "--allow-skipped"]
    raws, out = [Path(x) for x in args[0].split(",")], Path(args[1])
    rows, skipped = [], []
    for d in sorted(p for raw in raws for p in raw.iterdir() if (p / "meta.json").exists()):
        try:
            rows += window_rows(d)
            print("ok", d.name, flush=True)
        except Exception as e:
            skipped.append(d.name)
            print("skip", d.name, repr(e), flush=True)
    df = pd.DataFrame(rows).fillna(0)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print(df.shape, df["label"].value_counts().to_dict())
    if skipped:
        print(f"{len(skipped)} runs left out: {', '.join(skipped)}", flush=True)
        if "--allow-skipped" not in sys.argv:
            sys.exit(1)


if __name__ == "__main__":
    main()
