"""
§29 E-D: the per-cell body of `mtd_internal/measure_levels.py windows` (cmd_windows, unchanged at HEAD), as functions
for tools/ed_eval.py.  measure_levels.py itself is not edited (shared by other experiments).

Same steps and column order as cmd_windows: cti/build_windows.window_rows -> LiveCTIHier.infer_batch -> u_<mech>,
spec, cell_id, cell_achieved; the row of a re-measured cell is the valid one (measure_levels.row_valid).
Added: a stack guard.  window_rows labels packets from tifs.config.ATTACKER_IP, which TIFS_STACK fixes at import
(10.<13+k>.0.240).  A cell recorded on stack k that is windowed in a process with a different TIFS_STACK gets every
window labelled benign, with no error (found 2026-12-27, smoke).  cmd_windows runs all stacks in one process, so it
has this fault; here a mismatch raises.  Equivalence: with TIFS_STACK=1 the frames match
results/eb25_smoke_s1/windows_cti.csv exactly (max abs diff 0, text columns identical).
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti"), str(ROOT / "mtd_internal")]

from measure_levels import row_valid  # noqa: E402


def load_rows(out):
    rows = {}
    out = Path(out)
    for f in list(out.glob("rows_part*.jsonl")) + list(out.glob("rows_stack*.jsonl")):
        for line in f.read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r["cell_id"] not in rows or row_valid(r):      # the valid row of a re-measured cell
                rows[r["cell_id"]] = r
    return rows


def cell_frame(cid, r, cti):
    import pandas as pd
    d = Path(r["run_dir"])
    if not (d / "meta.json").exists():
        return None
    meta = json.loads((d / "meta.json").read_text())
    from tifs.config import STACK
    st = int(meta.get("stack", r.get("stack", 0)))
    if st != STACK:
        raise ValueError(f"{cid} was recorded on stack {st}; run with TIFS_STACK={st} (this process: {STACK})")
    from build_windows import window_rows
    w = window_rows(d)
    df = pd.DataFrame(w).fillna(0)
    df = pd.concat([df.reset_index(drop=True), cti.infer_batch(w).reset_index(drop=True)], axis=1)
    for m, u in meta["intensity"].items():
        df[f"u_{m}"] = u
    df["spec"], df["cell_id"], df["cell_achieved"] = meta["spec"], cid, r["achieved"]
    return df
