#!/usr/bin/env python3
"""The one interim look of docs/EXPERIMENT_DESIGN.md section 4: the number of blocks from the spread of the paired
differences in the first ten blocks.  Only the standard deviation is computed and printed, never the mean or its sign.
n = (3.42 sd / 0.10)^2 for each primary contrast of the campaign; the largest counts, at least 30, at most 60.

  interim_blocks.py DIR --out DIR/interim.json     exit code 2 while the first ten blocks are not complete
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from tifs.metrics.progress import attack_progress  # noqa: E402

FIRST, LOW, HIGH = 10, 30, 60
CONTRASTS = {"H2": ("constant", "ppo"), "H3": ("ppo_nocti", "ppo")}


def blocks_needed(sds):
    return min(HIGH, max([LOW, *(math.ceil((3.42 * s / 0.10) ** 2) for s in sds)]))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dir", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    tries, P = {}, {}
    for line in (a.dir / "progress.jsonl").read_text().splitlines():
        r = json.loads(line)
        tries.setdefault((r["block"], r["arm"]), []).append(r["valid"])
    arms = ("none", "constant", "ppo", "ppo_nocti")
    if not all(any(tries.get((b, x), [])) or len(tries.get((b, x), [])) >= 2 for b in range(FIRST) for x in arms):
        sys.exit(2)
    for f in (a.dir / "runs").rglob("meta.json"):
        m = json.loads(f.read_text())
        if m.get("valid_run") and 0 <= m["block"] < FIRST:
            P[m["block"], m["arm"]] = attack_progress(m)["progress"]
    sd, n = {}, {}
    for h, (x, y) in CONTRASTS.items():
        d = [P[b, x] - P[b, y] for b in range(FIRST) if (b, x) in P and (b, y) in P]
        sd[h], n[h] = round(float(np.std(d, ddof=1)), 4), len(d)
    res = {"sd_of_paired_differences": sd, "pairs": n, "blocks": blocks_needed(sd.values())}
    a.out.write_text(json.dumps(res))
    print(json.dumps(res))


if __name__ == "__main__":
    main()
