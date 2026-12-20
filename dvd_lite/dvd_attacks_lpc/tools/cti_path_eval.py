#!/usr/bin/env python3
"""
Does a CTI model see an attacker that enters over the drone Wi-Fi?  (2026-12-17, entry-point shift)

For closed-loop run directories (br.pcap, wifi.pcap, meta.json with t_capture_start and the steps), rebuild the
per-second windows with tifs.features.Featurizer exactly as the closed loop does (both captures, time order), label
each window by the step it falls in (benign outside steps), and run every given model over the whole run in one
causal batch.  Per model: share of attack windows called non-benign (argmax pt != benign) per technique, false-alarm
rate on benign windows (lead-in and gaps), technique accuracy on attack windows, and the expected calibration error
(10 bins) of the top technique probability on attack windows.

usage: cti_path_eval.py --runs DIR [DIR ...] --models DIR [DIR ...] --out OUT.json     (GPU venv)
"""
import argparse
import heapq
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scapy.all import PcapReader

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti")]
from live_cti_hier import LiveCTIHier  # noqa: E402
from tifs.features import Featurizer  # noqa: E402


def packets(path, cap):
    try:
        from tifs import pcapio                     # X.pcap or X.pcap.zst (tools/pcap_zstd.sh)
        for p in pcapio.packets(path):
            yield float(p.time), cap, p
    except Exception:  # noqa: BLE001  (truncated capture at stop)
        return


def windows(rdir: Path):
    m = json.loads((rdir / "meta.json").read_text())
    t0 = m["t_capture_start"]
    fz = Featurizer(t0)
    last = 0
    for t, cap, p in heapq.merge(packets(rdir / "br.pcap", "br"), packets(rdir / "wifi.pcap", "wifi"),
                                 key=lambda x: x[0]):
        fz.add(cap, p)
        last = max(last, int(t - t0))
    rows = [fz.row(w) for w in range(last + 1)]
    lab = ["benign"] * len(rows)
    for s in m["steps"]:
        for w in range(max(0, int(s["t_start"] - t0)), min(len(rows), int(s["t_end"] - t0) + 1)):
            lab[w] = s["technique"]
    return m, rows, lab


def ece(conf, correct, bins=10):
    conf, correct = np.asarray(conf), np.asarray(correct, dtype=float)
    if not len(conf):
        return None
    e = 0.0
    for lo in np.linspace(0, 1, bins, endpoint=False):
        k = (conf >= lo) & (conf < lo + 1 / bins)
        if k.any():
            e += k.mean() * abs(conf[k].mean() - correct[k].mean())
    return float(e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    data = [(Path(r).name, *windows(Path(r))) for r in a.runs]
    res = {"runs": [d[0] for d in data], "models": {}}
    for md in a.models:
        L = LiveCTIHier(md)
        det, acc = defaultdict(list), []
        fa, conf, corr = [], [], []
        for name, m, rows, lab in data:
            B = L.infer_batch(rows)
            pt = B[[c for c in B.columns if c.startswith("pt_")]]
            top = pt.idxmax(axis=1).str[3:].to_numpy()
            pmax = pt.max(axis=1).to_numpy()
            for w, y in enumerate(lab):
                if y == "benign":
                    fa.append(top[w] != "benign")
                else:
                    det[y].append(top[w] != "benign")
                    acc.append(top[w] == y)
                    conf.append(pmax[w]); corr.append(top[w] == y)
        allatt = [v for vs in det.values() for v in vs]
        res["models"][md] = {
            "attack_windows": len(allatt), "detected_share": float(np.mean(allatt)) if allatt else None,
            "detected_by_technique": {t: [round(float(np.mean(v)), 3), len(v)] for t, v in sorted(det.items())},
            "benign_windows": len(fa), "false_alarm_rate": float(np.mean(fa)) if fa else None,
            "technique_accuracy": float(np.mean(acc)) if acc else None, "ece_top_attack": ece(conf, corr)}
        print(md, json.dumps({k: v for k, v in res["models"][md].items()}), flush=True)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
