#!/usr/bin/env python3
"""Merge multi_mtd_ppo.py outputs trained in parallel (one process per budget) into one directory.
usage: merge_ppo_reports.py --out DIR PART_DIR [PART_DIR ...]"""
import argparse
import json
import shutil
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("parts", nargs="+")
    x = ap.parse_args()
    out = Path(x.out)
    out.mkdir(parents=True, exist_ok=True)
    merged = None
    for d in map(Path, x.parts):
        r = json.loads((d / "multi_mtd_ppo_report.json").read_text())
        if merged is None:
            merged = r
            merged["merged_from"] = []
        else:
            merged["ppo"].update(r["ppo"])
            for k, v in r["baselines"].items():
                merged["baselines"].setdefault(k, v)
        merged["merged_from"].append(str(d))
        for f in list(d.glob("policy_*.json")) + list(d.glob("hist_*.csv")):
            shutil.copy2(f, out / f.name)
    (out / "multi_mtd_ppo_report.json").write_text(json.dumps(merged, indent=1))
    print(f"merged {len(x.parts)} parts, budgets {sorted(merged['ppo'], key=float)} -> {out}")


if __name__ == "__main__":
    main()
