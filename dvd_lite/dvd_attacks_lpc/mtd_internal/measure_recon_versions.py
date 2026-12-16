"""Effect of the recon fix (543e799) on (a) the re-discovery time h and (b) the traffic the CTI sees.

recon_v1 = cti/attack_lib.py before 543e799 (service scan only on 10.13.0.2-5; used for the 39 x 3 CTI collection
and every result before 2026-12-17 03:15); recon_v2 = current (service scan also on every host the sweep found).
No MTD is active (the condition of the collection runs that h was measured from).  Per trial: 10 s benign, then
recon_scan as the scenario runner runs it; capture of the simulator bridge; elapsed time; the windows through the
featurizer and the live hierarchical CTI (per-window probabilities).  Trials of both versions are interleaved.

Output results/recon_versions/recon_versions.json.  Needs root (tcpdump) and torch (.venv_gpu).
"""
import argparse
import json
import random
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "cti"))
from multi_mtd import MultiMTD  # noqa: E402
from scapy.all import PcapReader  # noqa: E402
from tifs.config import RESULTS  # noqa: E402
from tifs.features import Featurizer  # noqa: E402
from tifs.provenance import provenance  # noqa: E402
from tifs.taxonomy import DEFAULT_RATE  # noqa: E402
from tifs.testbed import kill_attacks, parse_events, run_attack, sh, start_captures, stop  # noqa: E402

V1_COMMIT = "543e799^"
BENIGN_S = 10


def version_file(ver: str, tmp: Path) -> Path:
    if ver == "recon_v2":
        return ROOT / "cti" / "attack_lib.py"
    f = tmp / "attack_lib_recon_v1.py"
    if not f.exists():
        txt = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(ROOT), "show", f"{V1_COMMIT}:dvd_lite/dvd_attacks_lpc/cti/attack_lib.py"],
                             capture_output=True, text=True, check=True).stdout
        f.write_text(txt)
    return f


def trial(ver, i, out_dir, tmp, cti):
    sh(f"docker cp {version_file(ver, tmp)} attacker:/tmp/attack_lib.py")
    rdir = out_dir / f"{i:02d}_{ver}"
    rdir.mkdir(parents=True, exist_ok=True)
    procs, br = start_captures(rdir)
    t0 = time.time()
    time.sleep(BENIGN_S)
    t_s = time.time()
    timed_out = False
    try:
        r = run_attack("recon_scan", 20, DEFAULT_RATE["recon_scan"], {}, extra_env="-e ATT_WORDLIST=dvd")
        log = parse_events(r.stdout)
    except subprocess.TimeoutExpired:
        timed_out, log = True, {}
        kill_attacks()
    t_e = time.time()
    time.sleep(3)
    stop(procs)
    time.sleep(1)
    fz = Featurizer(t0)
    for cap in ("br", "wifi"):                       # the CTI was trained on both captures
        for pkt in PcapReader(str(rdir / f"{cap}.pcap")):
            fz.add(cap, pkt)
    n_w = int(t_e - t0) + 1
    rows = [fz.row(w) for w in range(n_w)]
    P = cti.infer_batch(rows)
    rec = list(range(int(t_s - t0), n_w))
    pt_cols = [c for c in P.columns if c.startswith("pt_")]
    top = P[pt_cols].idxmax(axis=1).str[3:]
    return {"version": ver, "i": i, "elapsed_s": round(t_e - t_s, 2), "timed_out": timed_out,
            "open_ports": log.get("open_ports"), "hosts_found": sorted((log.get("open_ports") or {}).keys()),
            "recon_windows": len(rec),
            "pkts_recon": int(sum(rows[w].get("br_pkts", 0) for w in rec)),
            "attacker_pkts_recon": int(sum(fz.attacker_pkts[w] for w in rec)),
            "top_technique_recon_windows": top.iloc[rec].value_counts().to_dict(),
            "share_top_recon": float((top.iloc[rec] == "recon_scan").mean()),
            "share_non_benign": float((top.iloc[rec] != "benign").mean()),
            "active_windows": int(sum(fz.attacker_pkts[w] > 0 for w in rec)),
            "share_non_benign_active": float(np.mean([top.iloc[w] != "benign" for w in rec if fz.attacker_pkts[w] > 0]
                                                     or [np.nan])),
            "false_alarm_benign_windows": float((top.iloc[:int(t_s - t0)] != "benign").mean()),
            "feature_means_recon": {k: float(np.mean([rows[w].get(k, 0) for w in rec]))
                                    for k in sorted({k for w in rec for k in rows[w]})},
            "pcap": str(rdir / "br.pcap")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-v1", type=int, default=5)
    ap.add_argument("--n-v2", type=int, default=10)
    ap.add_argument("--seed", type=int, default=17)
    ap.add_argument("--out", default=str(RESULTS / "recon_versions"))
    x = ap.parse_args()
    from live_cti_hier import LiveCTIHier
    cti = LiveCTIHier()
    out_dir = Path(x.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / "_src"
    tmp.mkdir(exist_ok=True)
    plan = ["recon_v1"] * x.n_v1 + ["recon_v2"] * x.n_v2
    random.Random(x.seed).shuffle(plan)
    MultiMTD(in_flight=False).revert_all()
    res = {"provenance": [provenance(args=vars(x))], "v1_commit": V1_COMMIT, "rows": []}
    try:
        for i, ver in enumerate(plan):
            try:
                row = trial(ver, i, out_dir, tmp, cti)
            except Exception as e:                   # recorded, the series goes on
                row = {"version": ver, "i": i, "error": repr(e)}
                kill_attacks()
            res["rows"].append(row)
            (out_dir / "recon_versions.json").write_text(json.dumps(res, indent=1, default=str))
            print(json.dumps({k: row.get(k) for k in ("version", "elapsed_s", "hosts_found", "pkts_recon",
                                                      "share_top_recon", "error")}), flush=True)
    finally:
        sh(f"docker cp {ROOT / 'cti' / 'attack_lib.py'} attacker:/tmp/attack_lib.py")   # leave recon_v2 in place
    summ = {}
    for ver in ("recon_v1", "recon_v2"):
        rs = [r for r in res["rows"] if r.get("version") == ver and "error" not in r]
        if rs:
            summ[ver] = {"n": len(rs), "elapsed_median_s": float(np.median([r["elapsed_s"] for r in rs])),
                         "elapsed_p95_s": float(np.percentile([r["elapsed_s"] for r in rs], 95)),
                         "pkts_recon_median": float(np.median([r["pkts_recon"] for r in rs])),
                         "share_top_recon_mean": float(np.mean([r["share_top_recon"] for r in rs])),
                         "share_non_benign_mean": float(np.mean([r["share_non_benign"] for r in rs])),
                         "share_non_benign_active_mean": float(np.nanmean([r["share_non_benign_active"] for r in rs])),
                         "false_alarm_benign_mean": float(np.mean([r["false_alarm_benign_windows"] for r in rs]))}
    res["summary"] = summ
    (out_dir / "recon_versions.json").write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
