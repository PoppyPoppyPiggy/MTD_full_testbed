#!/usr/bin/env python3
"""
Re-score recon_scan rows of a Wi-Fi attacker (2026-12-25, EVAL_CRITERIA §31 addendum 3).

tifs/attacks/success.py scored recon_scan as "the attack tool found open ports on CC_IP", the CC's address on the
wired bridge.  A Wi-Fi attacker scans the Wi-Fi segment, where the CC is CC_WIFI_IP; its scan found the CC's ports
(MAVLink 5760 fingerprinted, web 3000) and was still scored "not achieved".  The rule this script applies is the
fixed success.py rule: open ports on the CC's address on the attacker's own segment (here CC_WIFI_IP).

Only recon_scan rows of a Wi-Fi attacker (recon net = the Wi-Fi subnet) whose attempts carry the tool log are
re-scored; wired rows are never touched (their CC_IP is per stack) (achieved = any attempt found CC ports,
achieved_first = the first attempt did); every changed row keeps its old values under "rescored_wifi_recon".
Rows without attempt logs are left as they are and counted.  Rows copied from a re-scored row (the member_exempt
copies of build_inputs_e, "copied_from" = its cell id) take the re-scored value.  Applied to a frozen input file,
so nothing else in the inputs changes.

usage: rescore_wifi_recon.py IN_EFFECT.json OUT_EFFECT.json
"""
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from tifs.attacks.success import cc_ports  # noqa: E402
from tifs.config import WIFI_SUBNET  # noqa: E402


def found(att):
    lg = att.get("attacker_log") if isinstance(att.get("attacker_log"), dict) else {}
    op = {k: v for k, v in (lg.get("open_ports") or {}).items() if k.startswith(WIFI_SUBNET[:-4])}
    return bool(cc_ports(op))           # Wi-Fi keys only: CC_WIFI_IP or a keyed alias 150-199


def on_wifi(r):
    """the attacker scanned the Wi-Fi segment (its recon net is the Wi-Fi subnet); CC_IP differs per stack, so
    wired rows are not touched here"""
    env = str(r.get("attacker_recon_env") or "")
    return f"ATT_RECON_NET={WIFI_SUBNET}" in env or str(r.get("attacker_ip") or "").startswith(WIFI_SUBNET[:-4])


def rescore_row(r):
    """re-score one row in place; returns what happened (a short tag)"""
    if r.get("tech") != "recon_scan":
        return "other_tech"
    if not on_wifi(r):
        return "wired_not_touched"
    att = r.get("attempts")
    if not isinstance(att, list) or not att:
        return "no_attempt_log"
    if r.get("status") not in ("ok", "attack_timeout"):
        return "status_" + str(r.get("status"))
    new, first = any(found(a) for a in att), found(att[0])
    if bool(r.get("achieved")) != new or ("achieved_first" in r and bool(r["achieved_first"]) != first):
        r["rescored_wifi_recon"] = {"achieved": r.get("achieved"), "achieved_first": r.get("achieved_first")}
        r["achieved"] = new
        if "achieved_first" in r:
            r["achieved_first"] = first
        return f"changed {r.get('standing')} {r['mech']} {r.get('context')} -> {new}"
    return "unchanged"


def main():
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    d = json.loads(src.read_text())
    n = Counter(rescore_row(r) for r in d["rows"])
    n.pop("other_tech", None)
    # rows copied from a re-scored row (build_inputs_e member_exempt: copied_from = the source cell id) follow it
    new = {r["cell_id"]: r["achieved"] for r in d["rows"] if "rescored_wifi_recon" in r and r.get("cell_id")}
    for r in d["rows"]:
        c = r.get("copied_from")
        if c in new and r.get("tech") == "recon_scan" and "rescored_wifi_recon" not in r and r["achieved"] != new[c]:
            r["rescored_wifi_recon"] = {"achieved": r["achieved"], "copied_from": c}
            r["achieved"] = new[c]
            n[f"copy follows {r.get('source')} {r['mech']} {r.get('context')} -> {new[c]}"] += 1
    d.setdefault("notes", [])
    if isinstance(d["notes"], list):
        d["notes"].append("recon_scan rows re-scored by tools/rescore_wifi_recon.py (EVAL_CRITERIA §31 addendum 3)")
    dst.write_text(json.dumps(d))
    for k, v in sorted(n.items()):
        print(f"{v:5d}  {k}")


if __name__ == "__main__":
    main()
