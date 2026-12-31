#!/usr/bin/env python3
"""
ASSUMPTION_REGISTER #9 / EVAL_CRITERIA §40: cost rows of one session against a drifting no-MTD baseline.
For every non-baseline row of SOURCE (per context, ordered by time t): extra = row - baseline(t), baseline(t) = the
linear interpolation between the no-MTD rows just before and just after it (only the one before when none follows);
the row is written back as pooled reference + extra, pooled reference = median of that context's no-MTD rows of
SOURCE.  Rows of other sources are kept unchanged and listed.  Resources: cc_cpu_s, fc_cpu_s, c2_bytes_s,
legit_unavail (legit: the no-MTD rows are 0, so this leaves it unchanged).
usage: bracket_ref.py IN_JSON OUT_JSON [SOURCE=s26_ec]
"""
import json
import statistics as st
import sys
from pathlib import Path

RES = ("cc_cpu_s", "fc_cpu_s", "c2_bytes_s", "legit_unavail")


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    S = sys.argv[3] if len(sys.argv) > 3 else "s26_ec"
    t = json.loads(src.read_text())
    rows = t["rows"]
    log = {"rule": __doc__.strip().splitlines()[1].strip(), "source": S, "contexts": {}, "kept_other_sources": {}}
    for ctx in sorted({r.get("context") for r in rows}):
        R = sorted([r for r in rows if r.get("source", S) == S and r.get("context") == ctx and r.get("t")],
                   key=lambda r: r["t"])
        N = [r for r in R if r["mech"] == "none"]
        if not N:
            continue
        pool = {q: st.median([n[q] for n in N if n.get(q) is not None]) for q in RES if any(n.get(q) is not None for n in N)}
        shifts = []
        for r in R:
            if r["mech"] == "none":
                continue
            prev = [n for n in N if n["t"] <= r["t"]]
            nxt = [n for n in N if n["t"] > r["t"]]
            if not prev:
                prev = [N[0]]
            a = max(prev, key=lambda n: n["t"])
            b = min(nxt, key=lambda n: n["t"]) if nxt else None
            w = (r["t"] - a["t"]) / (b["t"] - a["t"]) if b else 0.0
            for q in pool:
                if r.get(q) is None:
                    continue
                base = a[q] if b is None else (1 - w) * a[q] + w * b[q]
                new = pool[q] + (r[q] - base)
                shifts.append((q, new - r[q]))
                r[q] = new
            r["baseline_rule"] = "bracketed" if b else "leading"
        log["contexts"][ctx] = {"n_ref": len(N), "pooled_ref": pool, "n_rows": len(R) - len(N),
                                "mean_shift": {q: st.mean([s for k, s in shifts if k == q]) for q in pool if any(k == q for k, _ in shifts)}}
    for r in rows:
        if r.get("source", S) != S:
            log["kept_other_sources"][r["source"]] = log["kept_other_sources"].get(r["source"], 0) + 1
    t["bracket_ref"] = log
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(t, default=str))
    print(json.dumps(log, indent=1, default=float))


if __name__ == "__main__":
    main()
