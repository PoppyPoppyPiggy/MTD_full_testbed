#!/usr/bin/env python3
"""
Stage check for the pipeline scripts (run after every step under `set -euo pipefail`): exits non-zero with a
reason when a step's output is missing, short, or carries non-ok statuses, so a failed step can no longer be
logged as "rc=0" and passed on.

  check_stage.py runs DIR [--min N]                  run folders: meta.json parses, status ok, all steps present
  check_stage.py json FILE [--key rows] [--min N]    result JSON: list length, rows whose "status" is not ok
  check_stage.py csv FILE [--min N]                  table: row count
"""
import argparse
import json
import sys
from pathlib import Path

import pandas as pd


def check_runs(d: Path, n_min: int):
    metas = sorted(d.glob("*/meta.json"))
    bad = []
    for m in metas:
        try:
            meta = json.loads(m.read_text())
        except Exception as e:  # noqa: BLE001
            bad.append((m.parent.name, f"unreadable meta.json: {e}"))
            continue
        st = meta.get("status", "ok")
        if st != "ok":
            bad.append((m.parent.name, f"status {st}"))
        path = meta.get("path") or []
        if meta.get("kind") == "campaign" and len(meta.get("steps", [])) != len(path):
            bad.append((m.parent.name, f"{len(meta.get('steps', []))}/{len(path)} steps"))
        for s in meta.get("steps", []):
            if s.get("status", "ok") != "ok":
                bad.append((m.parent.name, f"step {s.get('i')} {s.get('technique')}: {s.get('status')}"))
    return len(metas), bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=["runs", "json", "csv"])
    ap.add_argument("path")
    ap.add_argument("--min", type=int, default=1)
    ap.add_argument("--key", default="rows")
    ap.add_argument("--allow-bad", type=int, default=0, help="tolerated number of non-ok entries")
    a = ap.parse_args()
    p = Path(a.path)
    if not p.exists():
        sys.exit(f"[check_stage] FAIL {p}: missing")
    if a.kind == "runs":
        n, bad = check_runs(p, a.min)
    elif a.kind == "json":
        d = json.loads(p.read_text())
        rows = d[a.key] if a.key else d
        n = len(rows)
        bad = [(i, r.get("status")) for i, r in enumerate(rows) if isinstance(r, dict) and r.get("status", "ok") != "ok"]
    else:
        n, bad = len(pd.read_csv(p, usecols=[0])), []
    msg = f"[check_stage] {a.kind} {p}: n={n} (min {a.min}), non-ok={len(bad)}"
    for b in bad[:20]:
        msg += f"\n   {b}"
    if n < a.min or len(bad) > a.allow_bad:
        sys.exit(msg + "\n[check_stage] FAIL")
    print(msg + "\n[check_stage] OK")


if __name__ == "__main__":
    main()
