"""Summarise results/mtd_wifi_path/wifi_path_*.json: per mechanism x technique outcome for the Wi-Fi attacker.

Outcome labels:
  through   technique achieved
  blocked   not achieved; the attacker kept its link (the mechanism stopped the technique)
  evicted   not achieved; the attacker lost its Wi-Fi association during the cell (the harness may call this a
            tool_error because the socket fails with "No route to host"; it is the mechanism's effect)
  env       the cell never ran (join failed) - excluded
Also: elapsed time relative to the same technique without MTD (delay), decoy deception, legit GCS link gap.
"""
import json
import sys
from collections import defaultdict
from pathlib import Path


def outcome(r):
    if r.get("achieved") is None or r.get("status") == "env_error":
        return "env"
    if r["achieved"]:
        return "through"
    if not (r.get("assoc_after_attack") or {}).get("associated", True):
        return "evicted"
    return "blocked"


def main(paths):
    for p in paths:
        d = json.loads(Path(p).read_text())
        rows = d["rows"]
        base = {r["tech"]: r.get("elapsed_s") for r in rows if r["mech"] == "none" and r.get("achieved")}
        techs = list(dict.fromkeys(r["tech"] for r in rows))
        mechs = list(dict.fromkeys(r["mech"] for r in rows))
        cell = {(r["mech"], r["tech"]): r for r in rows}
        print(f"## {p}  (harness {d.get('harness_version')}, {len(rows)} rows)\n")
        print("| mechanism | " + " | ".join(techs) + " | through |")
        print("|---|" + "---|" * (len(techs) + 1))
        for m in mechs:
            out, n_thr, n = [], 0, 0
            for t in techs:
                r = cell.get((m, t))
                if r is None:
                    out.append("-")
                    continue
                o = outcome(r)
                s = o
                if o == "through":
                    n_thr += 1
                    b, e = base.get(t), r.get("elapsed_s")
                    if m != "none" and b and e:
                        s += f" {e / b:.1f}x"
                if r.get("deceived"):
                    s += " (decoy hit)"
                gap = (r.get("gcs_link") or {}).get("max_gap_s")
                if gap is not None and gap >= 2.0:
                    s += f" [GCS gap {gap:.1f}s]"
                if o != "env":
                    n += 1
                out.append(s)
            print(f"| {m} | " + " | ".join(out) + f" | {n_thr}/{n} |")
        print()


if __name__ == "__main__":
    main(sys.argv[1:] or sorted(str(p) for p in Path("/home/user/tifs/results/mtd_wifi_path").glob("wifi_path_*.json")))
