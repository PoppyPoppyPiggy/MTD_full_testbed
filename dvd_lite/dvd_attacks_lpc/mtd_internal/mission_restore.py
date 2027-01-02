#!/usr/bin/env python3
"""Put the vehicle back on its own mission (runs inside the companion computer, next to the router).

  mission_restore.py save FILE [ENDPOINT]      before the flight: keep a copy of the mission
  mission_restore.py restore FILE [ENDPOINT]   in flight: read the mission and the mode back; repair only what differs

An intact vehicle is only read, never written, so the mechanism can run on a healthy flight.  A vehicle whose motors were
stopped is reported (armed false) and not touched: arming in the air is not ours to decide.
Item 0 is ArduPilot's home position and is not compared.  One JSON line on stdout.
"""
import json
import sys
import time

from pymavlink import mavutil

AUTO = 3
FIELDS = ("frame", "command", "param1", "param2", "param3", "param4", "x", "y", "z")


def link(endpoint):
    c = mavutil.mavlink_connection(endpoint, source_system=255, source_component=191)
    end = time.time() + 10
    while time.time() < end:
        h = c.recv_match(type="HEARTBEAT", blocking=True, timeout=2)
        if h and h.get_srcSystem() == 1 and h.autopilot != mavutil.mavlink.MAV_AUTOPILOT_INVALID:
            return c, h
    raise SystemExit("no autopilot heartbeat")


def ask(c, send, kind, ok=lambda m: True, tries=3):
    for _ in range(tries):
        send()
        end = time.time() + 1.5
        while time.time() < end:
            m = c.recv_match(type=kind, blocking=True, timeout=.5)
            if m and m.get_srcSystem() == 1 and ok(m):
                return m
    raise SystemExit(f"no {kind}")


def read(c):
    n = ask(c, lambda: c.mav.mission_request_list_send(1, 1), "MISSION_COUNT").count
    out = []
    for i in range(n):
        m = ask(c, lambda: c.mav.mission_request_int_send(1, 1, i), "MISSION_ITEM_INT", lambda m: m.seq == i)
        out.append([getattr(m, f) for f in FIELDS])
    return out


def write(c, items):
    c.mav.mission_count_send(1, 1, len(items))
    end = time.time() + 20
    while time.time() < end:
        m = c.recv_match(type=["MISSION_REQUEST", "MISSION_REQUEST_INT", "MISSION_ACK"], blocking=True, timeout=2)
        if m is None or m.get_srcSystem() != 1:
            continue
        if m.get_type() == "MISSION_ACK":
            if m.type:
                raise SystemExit(f"mission refused: {m.type}")
            return
        fr, cmd, p1, p2, p3, p4, x, y, z = items[m.seq]
        c.mav.mission_item_int_send(1, 1, m.seq, fr, cmd, int(m.seq == 0), 1, p1, p2, p3, p4, x, y, z)
    raise SystemExit("mission upload did not finish")


def same(a, b):
    """equal up to the 32-bit floats of the protocol"""
    return len(a) == len(b) and all(all(abs(p - q) <= 1e-4 * max(1, abs(p)) if i not in (6, 7) else p == q for i, (p, q) in enumerate(zip(u, v)))
                                    for u, v in zip(a[1:], b[1:]))


def restore(endpoint, kept):
    t0 = time.time()
    c, h = link(endpoint)
    out = {"armed": bool(h.base_mode & 128), "mode_before": h.custom_mode, "mission_changed": not same(kept["items"], read(c))}
    if out["armed"]:
        if out["mission_changed"]:
            write(c, kept["items"])
            c.mav.command_long_send(1, 1, mavutil.mavlink.MAV_CMD_DO_SET_MISSION_CURRENT, 0, kept.get("current", 1), 0, 0, 0, 0, 0, 0)
        if h.custom_mode != AUTO:
            c.mav.set_mode_send(1, mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, AUTO)
        if out["mission_changed"] or h.custom_mode != AUTO:            # say "restored" only after reading it back
            end, mode = time.time() + 5, None
            while mode != AUTO and time.time() < end:
                m = c.recv_match(type="HEARTBEAT", blocking=True, timeout=2)
                mode = m.custom_mode if m and m.get_srcSystem() == 1 and m.autopilot != mavutil.mavlink.MAV_AUTOPILOT_INVALID else mode
            out["restored"] = mode == AUTO and same(kept["items"], read(c))
        else:                                                         # intact: remember the waypoint to come back to
            m = c.recv_match(type="MISSION_CURRENT", blocking=True, timeout=1.5)
            if m and m.get_srcSystem() == 1:
                kept["current"] = max(1, m.seq)
    out["took_s"] = round(time.time() - t0, 2)
    return out


if __name__ == "__main__":
    cmd, path, endpoint = sys.argv[1], sys.argv[2], (sys.argv[3:] or ["tcp:127.0.0.1:5760"])[0]
    if cmd == "save":
        items = read(link(endpoint)[0])
        if len(items) < 2:
            raise SystemExit("the vehicle has no mission to keep")
        json.dump({"items": items, "current": 1}, open(path, "w"))
        print(json.dumps({"items": len(items)}))
    else:
        kept = json.load(open(path))
        print(json.dumps(restore(endpoint, kept)))
        json.dump(kept, open(path, "w"))
