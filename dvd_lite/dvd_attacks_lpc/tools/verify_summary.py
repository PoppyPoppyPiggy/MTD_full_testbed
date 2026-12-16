#!/usr/bin/env python3
"""Summarise results/mtd_verify/verify_<v>.json into one table per harness version (markdown on stdout and
results/mtd_verify/verify_summary.md).  Cell = first probe result for each port: o = open, r = refused (RST),
t = timeout (dropped), - = not probed / error."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.config import RESULTS  # noqa: E402

D = RESULTS / "mtd_verify"
ABBR = {"open": "o", "refused": "r", "timeout": "t"}


def cell(p, port):
    if not isinstance(p, dict) or str(port) not in p:
        return "-"
    return ABBR.get(p[str(port)]["first"], p[str(port)]["first"][:6])


def row_txt(r):
    if "error" in r and "after" not in r:
        return f"| {r['mech']} | error: {r['error'][:60]} |" + " |" * 8
    ports = ["5760", "3000", "22"]
    extra = ""
    if r["mech"] in ("mav_port_hop", "web_port_hop"):
        new = [e.get("port") for e in r.get("log", []) if e.get("port")]
        if new:
            extra = f"new port {new[-1]}: wired {cell(r['after']['wired'], new[-1])}, wifi {cell(r['after']['wifi'], new[-1])}, member {cell(r['after']['member'], new[-1])}"
    if r["mech"] == "ip_shuffle" and "after_new_ip" in r:
        n = r["after_new_ip"]
        extra = "new IP: " + ", ".join(f"{w} {''.join(cell(n[w], p) for p in ports)}" for w in ("wired", "wifi", "member"))
    if r["mech"] == "rate_limit" and "burst_wired" in r:
        b = r["burst_wired"].get("5760", {})
        extra = f"40-connect burst: {b.get('open')}/{b.get('n')} open"
    if r["mech"] == "mav_decoy":
        extra = f"decoy logged attacker: {r.get('decoy_hit_after')}"
    if "gcs_heartbeat_10s" in r:
        extra += f" GCS heartbeat within 10 s: {r['gcs_heartbeat_10s']}"
    b, a = r["baseline"], r.get("after", {})
    f = lambda d: "".join(cell(d.get(w) if isinstance(d, dict) else None, p) for w in [None] for p in ports)  # noqa
    cols = []
    for w in ("wired", "wifi", "member"):
        cols.append("".join(cell(b.get(w), p) for p in ports) + " → " + "".join(cell(a.get(w), p) for p in ports))
    po = r.get("ping_out_attacker", {}).get("replies", "-")
    pb = b.get("ping_out_attacker", {}).get("replies", "-")
    ts = r.get("t_effect_s")
    return (f"| {r['mech']} | {r.get('step_s')} | {'-' if ts is None else ts} | " + " | ".join(cols) +
            f" | {pb} → {po} | {extra} |")


def main():
    out = ["Ports per cell: 5760 3000 22 (o open, r refused, t dropped). before → after switching the mechanism on.", ""]
    for f in sorted(D.glob("verify_v*.json")):
        res = json.loads(f.read_text())
        out += [f"## {res['harness_version']} ({f.name})", "",
                "| Mechanism | step s | effect seen s | wired attacker | Wi-Fi non-member | GCS member | CC→attacker ping replies | notes |",
                "|---|---|---|---|---|---|---|---|"]
        out += [row_txt(r) for r in res["rows"]]
        out.append("")
    txt = "\n".join(out)
    try:
        (D / "verify_summary.md").write_text(txt)
    except PermissionError:          # the directory belongs to root while a verification run is writing it
        pass
    print(txt)


if __name__ == "__main__":
    main()
