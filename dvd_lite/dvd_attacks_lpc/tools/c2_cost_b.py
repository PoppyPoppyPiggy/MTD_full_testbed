#!/usr/bin/env python3
"""C2 cost of the defence in Campaign B without the attacker's own frames (EVAL_CRITERIA 41 and 43, supplement of Dec 31).

The runner counts every byte on the companion computer's wlan1, so its "extra over no MTD" is mostly the scans of the
Wi-Fi attacker.  Here the attacker's frames are taken out of wifi.pcap (s41_analysis.pcap_stats) before the paired
difference to the same block without MTD.  Reads no outcome of the attack.

    tools/c2_cost_b.py DIR [--jobs 4]        writes DIR/_audit/c2_cost.json
"""
import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from s41_analysis import pcap_stats  # noqa: E402

LIMIT = json.loads((ROOT / "docs/s40_phys_budget.json").read_text())["budgets"]["c2_bytes_s"]


def read(d):
    m = json.loads((Path(d) / "meta.json").read_text())
    if not m.get("valid_run"):
        return None
    s = pcap_stats(Path(d) / "wifi.pcap", m["wifi_attacker"]["ip"])
    if not s["mac_learned"] or s["span_s"] <= 0:
        raise SystemExit(f"{d}: the attacker's frames cannot be told apart")
    return {"block": m["block"], "arm": m["arm"], "run": Path(d).name, "runner": (m.get("resources") or {}).get("c2_bytes_s"),
            "attacker": s["attacker_bytes"] / s["span_s"], "non_attacker": s["non_attacker_bytes"] / s["span_s"]}


def extra(rows):
    """{arm: mean paired difference to no MTD, over the blocks that have both}"""
    none, out = {r["block"]: r for r in rows if r["arm"] == "none"}, {}
    for arm in sorted({r["arm"] for r in rows} - {"none"}):
        p = [(r, none[r["block"]]) for r in rows if r["arm"] == arm and r["block"] in none]
        if p:
            # the runner stores no value when the attacker overran the window by 5 min
            v = {k: [r[k] - n[k] for r, n in p if None not in (r[k], n[k])] for k in ("runner", "attacker", "non_attacker")}
            e = {k: sum(x) / len(x) if x else None for k, x in v.items()}
            out[arm] = {"blocks": len(p), "blocks_runner": len(v["runner"]), **{k: x if x is None else round(x, 1) for k, x in e.items()},
                        "max_non_attacker": round(max(r["non_attacker"] - n["non_attacker"] for r, n in p), 1),
                        "within_limit": e["non_attacker"] <= LIMIT}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    dirs = sorted(str(f.parent) for f in Path(a.dir, "runs").glob("*/meta.json"))
    with ProcessPoolExecutor(a.jobs) as ex:
        rows = [r for r in ex.map(read, dirs) if r]
    res = {"limit": LIMIT, "extra_over_none_Bps": extra(rows), "runs": rows}
    out = Path(a.dir, "_audit", "c2_cost.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(res, indent=1))
    print(json.dumps({k: res[k] for k in ("limit", "extra_over_none_Bps")}, indent=1))


if __name__ == "__main__":
    main()
