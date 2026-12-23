"""Re-discovery time h with the fixed recon (recon_v2).

h_v1 as used until 2026-12-23 (since then rediscover_from_runs uses recon_scan only) pooled the elapsed times of the recon_scan and mavlink_fingerprint
steps of the 39 x 3 collection, which ran recon_v1. Only recon changed, so:
  h_v1          as used so far (collection, recon_v1)
  h_v2_direct   collection mavlink_fingerprint samples + recon_v2 samples measured now
  h_v2_shift    collection recon samples shifted by (median v2 - median v1, both measured now, interleaved) +
                collection mavlink_fingerprint samples (keeps the collection's sample size)
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.attacker.profiles import rediscover_from_runs  # noqa: E402

COLL = ["/home/user/tifs/data/cti_flows40"]
RV = Path("/home/user/tifs/results/recon_versions/recon_versions.json")


def stats(v):
    return {"median_s": round(float(np.median(v)), 2), "p95_s": round(float(np.percentile(v, 95)), 2), "n": len(v)}


def main():
    rec = rediscover_from_runs(COLL, techniques=("recon_scan",))["samples"]
    fp = rediscover_from_runs(COLL, techniques=("mavlink_fingerprint",))["samples"]
    rv = [r for r in json.loads(RV.read_text())["rows"] if "error" not in r and not r.get("timed_out")]
    v1 = [r["elapsed_s"] for r in rv if r["version"] == "recon_v1"]
    v2 = [r["elapsed_s"] for r in rv if r["version"] == "recon_v2"]
    shift = float(np.median(v2) - np.median(v1))
    out = {"collection_recon_v1": stats(rec), "collection_fingerprint": stats(fp),
           "now_recon_v1": stats(v1), "now_recon_v2": stats(v2), "recon_shift_s": round(shift, 2),
           "h_v1": stats(rec + fp), "h_v2_direct": stats(fp + v2), "h_v2_shift": stats([x + shift for x in rec] + fp)}
    print(json.dumps(out, indent=1))
    (RV.parent / "h_recon_v2.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
