#!/usr/bin/env python3
"""Effect file for the PPO simulator (EVAL_CRITERIA §11.7): the Wi-Fi path rows, except for techniques that the
Wi-Fi harness cannot score.  The harness runs with the vehicle on the ground and disarmed, so a technique whose
success is a change of the armed state (flight_termination) never succeeds even without MTD (no-MTD reference 0):
its cells carry no information about any mechanism.  For such techniques the rows of the wired matrix measured in
flight (mtd_effect_matrix_r5.json) are used instead, tagged source=wired_flight_fallback.

  effect_fallback.py WIFI.json WIRED.json OUT.json
"""
import json
import sys
from pathlib import Path


def main():
    wifi, wired, out = sys.argv[1:4]
    W = json.loads(Path(wifi).read_text())
    rows = W["rows"]
    base = {}
    for r in rows:
        if r.get("mech") == "none" and r.get("achieved") is not None and r.get("status") in ("ok", "attack_timeout"):
            base.setdefault(r["tech"], []).append(bool(r["achieved"]))
    dead = sorted(t for t, v in base.items() if not any(v))
    keep = [r for r in rows if r["tech"] not in dead]
    add = [{**r, "source": "wired_flight_fallback"} for r in json.loads(Path(wired).read_text())["rows"]
           if r["tech"] in dead and not r.get("superseded")
           and r["mech"] in {x["mech"] for x in rows}]          # same mechanism specs as the Wi-Fi file
    res = {**{k: v for k, v in W.items() if k != "rows"}, "rows": keep + add,
           "fallback": {"techniques": dead, "reason": "no-MTD reference 0 on the Wi-Fi harness (vehicle on the ground, "
                        "disarmed); rows from the wired matrix measured in flight", "wired_file": wired,
                        "rows_dropped": len(rows) - len(keep), "rows_added": len(add)}}
    Path(out).write_text(json.dumps(res, indent=1))
    print(json.dumps(res["fallback"]))


if __name__ == "__main__":
    main()
