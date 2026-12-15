#!/usr/bin/env python3
"""Summarise ~/tifs/runs/v10fix/<strategy>/seed_<n>/eval.jsonl (final evaluation per seed, mean ± 95% CI)."""
import json, os, sys
from pathlib import Path
import numpy as np

root = Path(sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/tifs/runs/v10fix"))
keys = ["breach", "mttc", "cost", "pdef", "des", "cdi"] + [f"L{l}_breach" for l in range(5)]
out = {}
for strat in sorted(p.name for p in root.iterdir() if p.is_dir()):
    finals, done = [], 0
    for sd in sorted((root / strat).glob("seed_*")):
        lines = (sd / "eval.jsonl").read_text().splitlines() if (sd / "eval.jsonl").exists() else []
        if lines:
            ev = json.loads(lines[-1])
            finals.append(ev)
            done += ev["episode"] >= 2000
    if not finals:
        continue
    s = {"seeds": len(finals), "finished": done}
    for k in keys:
        v = np.array([f[k] for f in finals], dtype=float)
        ci = 1.96 * v.std(ddof=1) / np.sqrt(len(v)) if len(v) > 1 else 0.0
        s[k] = f"{v.mean():.4f} ± {ci:.4f}"
    out[strat] = s
print(json.dumps(out, indent=2, ensure_ascii=False))
dst = Path(os.path.expanduser("~/tifs/results/v10fix_summary.json"))
dst.write_text(json.dumps(out, indent=2, ensure_ascii=False))
