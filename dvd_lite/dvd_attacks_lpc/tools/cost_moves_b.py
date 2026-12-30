#!/usr/bin/env python3
"""Campaign B, beside the verdict: CPU, C2 bytes and moves of every arm.  Reads no outcome of the attack.

    tools/cost_moves_b.py DIR        needs DIR/_audit/c2_cost.json (tools/c2_cost_b.py); writes DIR/_audit/cost_moves.json

Time bases: CPU and the runner's C2 cover the attack only; non-attacker and attacker C2 cover all of wifi.pcap, the
benign start and the rest of the window included.  CPU also serves the attacker's scans.  Taking out the attacker's
frames takes out what the decoys answered to the attacker, so the attacker column stands beside it.
Moves are those between the start and the end of the attack; the attack ends earlier in some arms, hence also per minute.
"""
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT = json.loads((ROOT / "docs/s40_phys_budget.json").read_text())["budgets"]
ARMS = ("none", "constant", "ppo", "ppo_nocti")


def moves(m):
    """{mechanism: moves during the attack}"""
    t0, t1 = m["t_attack_start"], m["t_attack_end"]
    return Counter(e["mech"] for e in m["mtd_actions"] if e["what"] == "move" and t0 <= e["t"] <= t1)


def mean(v):
    return sum(v) / len(v) if v else None


def table(rows):
    """rows: {block, arm, cpu, minutes, moves, runner, attacker, non_attacker}"""
    none, out = {r["block"]: r for r in rows if r["arm"] == "none"}, {}
    for arm in ARMS:
        rs = [r for r in rows if r["arm"] == arm]
        if not rs:
            continue
        cpu = [r["cpu"] for r in rs if r["cpu"] is not None]
        pairs = [(r, none[r["block"]]) for r in rs if r["block"] in none]
        # the runner stores no CPU or C2 value when the attacker overran the window by 5 min
        ex = {k: mean([r[k] - n[k] for r, n in pairs if None not in (r[k], n[k])]) for k in ("cpu", "runner", "attacker", "non_attacker")}
        mech = sorted({k for r in rs for k in r["moves"]})
        out[arm] = {"runs": len(rs), "runs_with_cpu": len(cpu), "cpu_cores": mean(cpu), "cpu_max": max(cpu, default=None),
                    "cpu_extra": ex["cpu"],
                    "cpu_margin_to_limit": None if ex["cpu"] is None else LIMIT["cc_cpu_s"] - ex["cpu"],
                    "c2_extra_runner_attack_only": ex["runner"], "c2_extra_attacker_whole_pcap": ex["attacker"],
                    "c2_extra_non_attacker_whole_pcap": ex["non_attacker"], "attack_minutes": mean([r["minutes"] for r in rs]),
                    "moves_per_run": {k: mean([r["moves"].get(k, 0) for r in rs]) for k in mech},
                    "moves_per_minute": {k: sum(r["moves"].get(k, 0) for r in rs) / sum(r["minutes"] for r in rs)
                                         for k in mech},
                    # the harness stops both the attack clock and the move clock while it reads the vehicle state
                    "clock_minutes": mean([r["clock_minutes"] for r in rs]),
                    "moves_per_clock_minute": {k: sum(r["moves"].get(k, 0) for r in rs) / sum(r["clock_minutes"] for r in rs)
                                               for k in mech}}
    return out


def main():
    d = Path(sys.argv[1])
    c2 = {r["run"]: r for r in json.loads((d / "_audit/c2_cost.json").read_text())["runs"]}
    rows = []
    for f in sorted(d.glob("runs/*/meta.json")):
        m = json.loads(f.read_text())
        if m.get("valid_run"):
            c = c2[f.parent.name]
            rows.append({"block": m["block"], "arm": m["arm"], "cpu": (m.get("resources") or {}).get("cc_cpu_s"), "moves": moves(m),
                         "minutes": (m["t_attack_end"] - m["t_attack_start"]) / 60,
                         "clock_minutes": (m["t_attack_end"] - m["t_attack_start"] - (m["attacker"].get("harness_s") or 0)) / 60,
                         **{k: c[k] for k in ("runner", "attacker", "non_attacker")}})
    res = table(rows)
    (d / "_audit/cost_moves.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1, default=float))


if __name__ == "__main__":
    main()
