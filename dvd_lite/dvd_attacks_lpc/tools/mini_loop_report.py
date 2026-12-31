#!/usr/bin/env python3
"""Round 2 report: closed-loop runs with a given rep tag (default r90).  Per run: harness version, policy, result,
which mechanisms were in force at the first attacker contact of each step (in force = t_in_force of the decision
that switched it on, or the decoy's own completion time), and per-step outcome.  Markdown on stdout."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.config import CLOSED_LOOP_DIR, MECHS  # noqa: E402

FIRST_CONTACT_S = 1.0


def in_force_at(meta, t):
    """mechanisms whose switch-on was in force at time t and still on (from the per-second log)"""
    on = {}
    for e in meta["mtd_log"]:
        tf = e.get("t_in_force")
        if tf is None or tf > t:
            break
        for m in MECHS:
            if m in e["applied"]:
                on.setdefault(m, tf)
            else:
                on.pop(m, None)
    for a in meta.get("mtd_actions", []):                     # asynchronous decoy: its own completion time
        if a["mech"] == "mav_decoy" and a["what"] == "move" and "mav_decoy" in on and a["t"] > t:
            on.pop("mav_decoy")
    return sorted(on)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rep", default="90")
    a = ap.parse_args()
    runs = sorted(CLOSED_LOOP_DIR.glob(f"*_r{a.rep}/meta.json"))
    print("| Run | harness | policy | objective | valid | first decision before attack (s) | per step: technique achieved [mechanisms in force at first contact] |")
    print("|---|---|---|---|---|---|---|")
    for f in runs:
        m = json.loads(f.read_text())
        t_att = m.get("t_attack_start")
        first = next((e for e in m["mtd_log"] if e["applied"]), None)
        lead = None if (first is None or t_att is None) else round(t_att - first["t_in_force"], 1)
        steps = []
        for s in m["steps"]:
            act = in_force_at(m, s["t_start"] + FIRST_CONTACT_S)
            steps.append(f"{s['technique']} {'Y' if s.get('achieved') else 'n'} [{','.join(x[:8] for x in act)}]")
        print(f"| {m['scenario']} | {m.get('harness_version', 'v1')} | {m['policy']} | {m['objective_reached']} | "
              f"{m['valid_run']} | {lead} | {'; '.join(steps)} |")


if __name__ == "__main__":
    main()
