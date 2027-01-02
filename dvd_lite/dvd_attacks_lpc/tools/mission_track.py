#!/usr/bin/env python3
"""What the drone really flew during a run, read from the C2 link capture (RUN/wifi.pcap: flight controller -> ground station).

  mission_track.py RUN_DIR ...      writes RUN/mission_track.json and prints one line per run
Per second of the attacker's clock (the clock of P and R) from the attack start: flight mode, armed, waypoint in work, altitude, ground speed, battery.
route_s    seconds of the attack time spent flying the own route: AUTO, armed, and the waypoint number moved in the last 10 s,
           before the vehicle was first changed.  R_route = route_s / window.  Seconds without telemetry count as not flown.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tifs.config import GCS_WIFI_IP  # noqa: E402
from tifs.metrics.progress import attack_progress, attempts  # noqa: E402
from tifs.taxonomy import CHANGES_VEHICLE  # noqa: E402

AUTO = 3


def telemetry(pcap, gcs=GCS_WIFI_IP):
    """{field: [(time, value)]} of the vehicle's own messages to the ground station"""
    from pymavlink.dialects.v20 import ardupilotmega as mav
    from scapy.all import IP, UDP
    from tifs.pcapio import packets
    link, out = mav.MAVLink(None), {k: [] for k in ("mode", "armed", "wp", "alt", "speed", "battery")}
    link.robust_parsing = True
    for p in packets(pcap):
        if not (IP in p and UDP in p and p[IP].dst == gcs):
            continue
        for m in link.parse_buffer(bytes(p[UDP].payload)) or []:
            if m.get_srcSystem() != 1 or m.get_srcComponent() != 1:
                continue
            t, k = float(p.time), m.get_type()
            if k == "HEARTBEAT":
                out["mode"].append((t, m.custom_mode)), out["armed"].append((t, bool(m.base_mode & 128)))
            elif k == "MISSION_CURRENT":
                out["wp"].append((t, m.seq))
            elif k == "GLOBAL_POSITION_INT":
                out["alt"].append((t, round(m.relative_alt / 1000, 2))), out["speed"].append((t, round((m.vx ** 2 + m.vy ** 2) ** .5 / 100, 2)))
            elif k == "SYS_STATUS":
                out["battery"].append((t, m.battery_remaining))
    return out


def per_second(tel, t0, n, hold_s=3.0):
    """last value of every field in each second; None when nothing came for hold_s"""
    rows = {}
    for k, v in tel.items():
        col, i, last = [], 0, None
        for s in range(n):
            while i < len(v) and v[i][0] < t0 + s + 1:
                last, i = v[i], i + 1
            col.append(last[1] if last and t0 + s + 1 - last[0] <= hold_s else None)
        rows[k] = col
    return rows


def attack_seconds(pauses, t0, n):
    """wall-clock seconds from the attack start that the attacker's clock counted: the seconds in which the harness stopped
    it to read the vehicle state are left out, so second s here is second s of R and P"""
    gaps, before = [], 0.0
    for end, total in pauses:
        gaps.append((end - t0 - (total - before), end - t0))
        before = total
    out, w = [], 0
    while len(out) < n:
        if not any(a <= w + .5 < b for a, b in gaps):
            out.append(w)
        w += 1
    return out


def route_seconds(rows, changed_s=None, moved_s=10):
    """seconds (list of 0/1) on the own route"""
    wp, out = rows["wp"], []
    for s in range(len(wp)):
        seen = {w for w in wp[max(0, s - moved_s):s + 1] if w is not None}
        on = rows["mode"][s] == AUTO and bool(rows["armed"][s]) and (len(seen) > 1 or s < moved_s)
        out.append(int(on and (changed_s is None or s < changed_s)))
    return out


def outcome(meta):
    """P, R and the time of the first real vehicle change (battery_spoof only changes what the display shows)"""
    t0, T = meta["t_attack_start"], int(meta["window_s"])
    done = lambda a: a.get("t_attack_end", a["t_end"] - t0)  # noqa: E731
    ch = min((done(a) for a in attempts(meta) if a["achieved"] and a["technique"] in CHANGES_VEHICLE
              and a["technique"] != "battery_spoof" and done(a) <= T), default=None)
    return {"P": attack_progress(meta).get("progress"), "R": (T if ch is None else ch) / T, "changed_s": ch}


def track(run):
    run = Path(run)
    meta = json.loads((run / "meta.json").read_text())
    t0, T, o = meta["t_attack_start"], int(meta["window_s"]), outcome(meta)
    ch = o["changed_s"]
    keep = attack_seconds((meta.get("attacker") or {}).get("pauses", ()), t0, T)
    tel = telemetry(run / "wifi.pcap")
    rows = {k: [v[w] for w in keep] for k, v in per_second(tel, t0, keep[-1] + 1).items()}
    # a run whose attacker finished early stops on the wall clock, up to the length of the pauses before second T: the
    # seconds after the recording keep its last state (no telemetry during the recording still counts as not flown)
    end = max((v[-1][0] for v in tel.values() if v), default=t0) - t0
    seen = max(1, sum(w < int(end) for w in keep))
    on = route_seconds(rows, ch)
    on[seen:] = [on[seen - 1] if ch is None else 0] * (T - seen)
    last = max((w for w in rows["wp"] if w is not None), default=None)
    res = {"run_id": meta["run_id"], "arm": meta["arm"], "block": meta["block"], "scenario": meta["scenario"], "window_s": T, **o,
           "R_route": round(sum(on) / T, 4), "last_wp": last,
           "t_last_wp_first": next((s for s, w in enumerate(rows["wp"]) if w == last), None),
           "telemetry_gap_s": sum(m is None for m in rows["mode"][:seen]), "after_recording_s": T - seen, "rows": rows, "route": on}
    (run / "mission_track.json").write_text(json.dumps(res))
    return res


if __name__ == "__main__":
    for d in sys.argv[1:]:
        r = track(d)
        print(json.dumps({k: v for k, v in r.items() if k not in ("rows", "route")}))
