#!/usr/bin/env python3
"""
Stateful MAVLink decoy: answers like the drone it hides (runs inside the companion computer, TCP).

mavlink_decoy.py (the decoy of every run before this file) publishes 8 parameters, no ATTITUDE and an empty
mission, and it accepts a mission upload without asking for the items.  One look at the parameter count tells it from
an ArduCopter (cti/attack_lib.decoy_check).  This decoy closes those gaps:

  telemetry   the message types and rates recorded from the real autopilot (--snapshot), values from a motion model
  parameters  every name and type of the real table; numeric values changed, so nothing real leaks
  mission     a stored mission; an upload runs the full COUNT / REQUEST_INT / ITEM_INT / ACK handshake and reads back
  commands    a mode change, disarm or flight termination shows in the following heartbeats

One process serves many decoy ports (iptables REDIRECT).  The port the client dialled selects the vehicle, so two
decoys never look like copies of each other.

  mavlink_decoy_twin.py --capture FILE            record the snapshot from the autopilot on the loopback, then exit
  mavlink_decoy_twin.py --port 5770 --snapshot FILE [--log-connects] [--log FILE]

The log (one JSON line per inbound message, plus "port") has the format of mavlink_decoy.py, which the harness counts.
"""
import argparse
import json
import math
import random
import socket
import struct
import threading
import time

from pymavlink.dialects.v20 import ardupilotmega as mavd

SO_ORIGINAL_DST = 80                     # linux/netfilter_ipv4.h
# message types sent when no snapshot exists (Hz): the ArduCopter SITL default stream groups
DEFAULT_RATES = {"HEARTBEAT": 1.0, "SYS_STATUS": 2.0, "GLOBAL_POSITION_INT": 4.0, "ATTITUDE": 4.0, "VFR_HUD": 4.0,
                 "GPS_RAW_INT": 2.0}
# telemetry built by the motion model; every other recorded type is sent as recorded, with fresh time stamps
MODELLED = set(DEFAULT_RATES)
# replies and one-off messages: never streamed
NOT_STREAMED = {"PARAM_VALUE", "MISSION_COUNT", "MISSION_ITEM", "MISSION_ITEM_INT", "MISSION_ACK", "COMMAND_ACK",
                "STATUSTEXT", "BAD_DATA", "AUTOPILOT_VERSION", "FILE_TRANSFER_PROTOCOL"}
PARAM_PACE_S = 0.002                     # gap between PARAM_VALUE messages (about 500 / s)
M_PER_DEG = 111_320.0


# ----------------------------------------------------------------------------- snapshot of the real autopilot
def capture(path, endpoint="tcp:127.0.0.1:5760", listen_s=6.0, timeout_s=60.0):
    """Record parameter names, types and values, the streamed types with their rates, and the current position."""
    from pymavlink import mavutil
    m = mavutil.mavlink_connection(endpoint, source_system=250, source_component=191)
    hb = None
    while hb is None or hb.get_srcSystem() != 1 or hb.autopilot == mavd.MAV_AUTOPILOT_INVALID:
        hb = m.recv_match(type="HEARTBEAT", blocking=True, timeout=10)
        if hb is None:
            raise SystemExit("no autopilot heartbeat on the loopback")
    counts, last, t0 = {}, {}, time.time()
    while time.time() - t0 < listen_s:
        x = m.recv_match(blocking=True, timeout=1)
        if x is not None and x.get_srcSystem() == 1 and x.get_type() not in NOT_STREAMED:
            counts[x.get_type()] = counts.get(x.get_type(), 0) + 1
            last[x.get_type()] = {k: v for k, v in x.to_dict().items() if k != "mavpackettype"}
    m.mav.param_request_list_send(1, 1)
    params, total, t0 = {}, None, time.time()
    while time.time() - t0 < timeout_s and (total is None or len(params) < total):
        x = m.recv_match(type="PARAM_VALUE", blocking=True, timeout=3)
        if x is None:
            break
        total = x.param_count
        params[x.param_id] = [x.param_value, x.param_type]
    snap = {"params": params, "rates": {k: round(n / listen_s, 2) for k, n in counts.items()},
            "last": {k: v for k, v in last.items() if k not in MODELLED}}
    pos = last.get("GLOBAL_POSITION_INT")
    if pos:
        snap["origin"] = [pos["lat"] / 1e7, pos["lon"] / 1e7]
    with open(path, "w") as f:
        json.dump(snap, f, default=str)
    print(json.dumps({"params": len(params), "param_total": total, "types": len(counts)}))


def fallback_params(n=900):
    """A table of ArduCopter size for tests without an autopilot; a real run uses the snapshot."""
    named = {"SYSID_THISMAV": [1, 4], "SYSID_MYGCS": [255, 4], "FS_GCS_ENABLE": [0, 2], "FENCE_ENABLE": [0, 2],
             "WPNAV_SPEED": [1000, 9], "RTL_ALT": [1500, 6], "BATT_CAPACITY": [3300, 6], "AFS_TERM_ACTION": [0, 2]}
    named.update({f"PARAM_{i:04d}": [float(i), 9] for i in range(n - len(named))})
    return named


def changed_value(name, value, rng):
    """Identity and on/off settings stay plausible; every tunable number differs from the real one."""
    if name.startswith("SYSID") or abs(value) <= 20 and float(value).is_integer():
        return float(value)
    v = value * rng.uniform(0.8, 1.25)
    return float(round(v)) if float(value).is_integer() else v


# ----------------------------------------------------------------------------- one decoy vehicle
class Vehicle:
    """State of the vehicle behind one decoy port: a circular flight leg, a mission, parameters, mode and arming."""

    def __init__(self, port, snapshot):
        rng = random.Random(port)
        self.t0 = time.time() - rng.uniform(60, 900)
        lat, lon = snapshot.get("origin") or (37.2418610, -115.7969170)
        bearing, dist = rng.uniform(0, 2 * math.pi), rng.uniform(80, 400)
        self.lat = lat + dist * math.cos(bearing) / M_PER_DEG
        self.lon = lon + dist * math.sin(bearing) / (M_PER_DEG * math.cos(math.radians(lat)))
        self.alt, self.speed, self.radius = rng.uniform(15, 40), rng.uniform(3, 7), rng.uniform(40, 120)
        self.phase = rng.uniform(0, 2 * math.pi)
        self.volt0 = rng.uniform(11.9, 12.5)
        self.mode, self.armed = 3, True
        self.frozen_at = None                      # the vehicle stops moving when it is disarmed or loiters
        self.mission = [(int((self.lat + rng.uniform(-1, 1) * 1e-3) * 1e7),
                         int((self.lon + rng.uniform(-1, 1) * 1e-3) * 1e7), 20.0) for _ in range(rng.randint(5, 12))]
        table = snapshot.get("params") or fallback_params()
        self.params = {k: [changed_value(k, float(v), rng), int(t)] for k, (v, t) in table.items()}
        self.lock = threading.Lock()

    def set_mode(self, mode):
        self.mode = int(mode)
        self.frozen_at = time.time() if self.mode in (5, 9) else None

    def disarm(self):
        self.armed, self.frozen_at = False, time.time()

    def position(self):
        t = self.frozen_at or time.time()
        a = self.phase + self.speed * (t - self.t0) / self.radius
        moving = 0.0 if self.frozen_at else self.speed
        return {"lat": int((self.lat + self.radius * math.sin(a) / M_PER_DEG) * 1e7),
                "lon": int((self.lon + self.radius * math.cos(a) / (M_PER_DEG * math.cos(math.radians(self.lat)))) * 1e7),
                "vn": moving * math.cos(a), "ve": -moving * math.sin(a), "speed": moving,
                "yaw": math.atan2(-math.sin(a), math.cos(a)),
                "alt": 0.0 if not self.armed else self.alt + 0.3 * math.sin(t / 7)}


# ----------------------------------------------------------------------------- one client connection
class Session:
    def __init__(self, conn, addr, port, vehicle, snapshot, log, log_connects):
        self.conn, self.addr, self.port, self.v, self.log = conn, addr, port, vehicle, log
        self.rates = {**DEFAULT_RATES, **{k: r for k, r in (snapshot.get("rates") or {}).items() if r > 0}}
        self.replay = snapshot.get("last") or {}
        self.out = mavd.MAVLink(None, srcSystem=1, srcComponent=1)
        self.wlock, self.alive = threading.Lock(), True
        self.upload = None                         # items received so far during a mission upload
        if log_connects:
            self.record("CONNECT")

    def record(self, kind, **kw):
        self.log.write(json.dumps({"t": time.time(), "src": self.addr[0], "port": self.port, "type": kind, **kw}) + "\n")
        self.log.flush()

    def send(self, msg):
        with self.wlock:
            self.conn.sendall(msg.pack(self.out))
            self.out.seq = (self.out.seq + 1) % 256

    # ---- telemetry
    def telemetry(self, kind):
        v, p, o = self.v, self.v.position(), self.out
        boot = int((time.time() - v.t0) * 1000) & 0xFFFFFFFF
        hdg = int(math.degrees(p["yaw"]) % 360)
        if kind == "HEARTBEAT":
            return o.heartbeat_encode(mavd.MAV_TYPE_QUADROTOR, mavd.MAV_AUTOPILOT_ARDUPILOTMEGA,
                                      81 | (128 if v.armed else 0), v.mode, 4 if v.armed else 3)
        if kind == "SYS_STATUS":
            used = min(0.9, (time.time() - v.t0) / 3000)
            return o.sys_status_encode(0x3FFFFFF, 0x3FFFFFF, 0x3FFFFFF, 0, int(1000 * (v.volt0 - used)),
                                       int(random.gauss(1800, 60)), int(100 * (1 - used)), 0, 0, 0, 0, 0, 0)
        if kind == "GLOBAL_POSITION_INT":
            return o.global_position_int_encode(boot, p["lat"], p["lon"], int(1000 * (584 + p["alt"])),
                                                int(1000 * p["alt"]), int(100 * p["vn"]), int(100 * p["ve"]), 0, hdg * 100)
        if kind == "ATTITUDE":
            return o.attitude_encode(boot, random.gauss(0.02, 0.01), random.gauss(-0.05, 0.01), p["yaw"],
                                     random.gauss(0, 0.01), random.gauss(0, 0.01), random.gauss(0, 0.01))
        if kind == "VFR_HUD":
            return o.vfr_hud_encode(p["speed"], p["speed"], hdg, 35 if v.armed else 0, 584 + p["alt"], 0.0)
        if kind == "GPS_RAW_INT":
            return o.gps_raw_int_encode(int(time.time() * 1e6), 6, p["lat"], p["lon"], int(1000 * (584 + p["alt"])),
                                        121, 200, int(100 * p["speed"]), hdg * 100, 10)
        fields = self.replay.get(kind)
        if fields is None:
            return None
        # time_usec counts from boot, as on the real autopilot (it is only 32 bits wide in SERVO_OUTPUT_RAW)
        clock = {"time_boot_ms": boot, "time_usec": boot * 1000 & 0xFFFFFFFF, "time_unix_usec": int(time.time() * 1e6),
                 "ts1": time.time_ns()}
        try:
            return getattr(o, kind.lower() + "_encode")(**{**fields, **{k: v for k, v in clock.items() if k in fields}})
        except Exception:                          # a field that does not survive JSON: leave this type out
            return None

    def stream(self):
        due = {k: time.time() + random.random() / r for k, r in self.rates.items()}
        while self.alive:
            now = time.time()
            for kind in [k for k, t in due.items() if t <= now]:
                msg = self.telemetry(kind)
                if msg is None:
                    due.pop(kind)
                    continue
                try:
                    self.send(msg)
                except OSError:
                    self.alive = False
                    return
                except struct.error:               # a value that does not fit its field: only this type stops
                    self.record("UNSENDABLE", telemetry=kind)
                    due.pop(kind)
                    continue
                due[kind] = max(due[kind] + 1.0 / self.rates[kind], now)     # keep the recorded rate
            time.sleep(0.02)

    # ---- replies
    def answer(self, m):
        kind, o, v = m.get_type(), self.out, self.v
        sys_, comp = m.get_srcSystem(), m.get_srcComponent()
        self.record(kind, sys=sys_, comp=comp)
        if kind == "PARAM_REQUEST_LIST":
            for i, (name, (value, ptype)) in enumerate(v.params.items()):
                self.send(o.param_value_encode(name.encode(), value, ptype, len(v.params), i))
                time.sleep(PARAM_PACE_S)
        elif kind in ("PARAM_REQUEST_READ", "PARAM_SET"):
            names = list(v.params)
            name = m.param_id if kind == "PARAM_SET" or m.param_index < 0 else \
                (names[m.param_index] if m.param_index < len(names) else "")
            if name in v.params:
                if kind == "PARAM_SET":
                    v.params[name][0] = float(m.param_value)
                self.send(o.param_value_encode(name.encode(), *v.params[name], len(names), names.index(name)))
        elif kind == "MISSION_REQUEST_LIST":
            self.send(o.mission_count_encode(sys_, comp, len(v.mission)))
        elif kind in ("MISSION_REQUEST", "MISSION_REQUEST_INT") and m.seq < len(v.mission):
            lat, lon, alt = v.mission[m.seq]
            self.send(o.mission_item_int_encode(sys_, comp, m.seq, mavd.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
                                                mavd.MAV_CMD_NAV_WAYPOINT, int(m.seq == 1), 1, 0, 0, 0, 0, lat, lon, alt))
        elif kind == "MISSION_COUNT":
            self.upload = {"n": m.count, "items": []}
            if m.count:
                self.send(o.mission_request_int_encode(sys_, comp, 0))
            else:
                self.finish_upload(sys_, comp)
        elif kind in ("MISSION_ITEM_INT", "MISSION_ITEM") and self.upload and m.seq == len(self.upload["items"]):
            k = 1 if kind == "MISSION_ITEM_INT" else 1e7
            self.upload["items"].append((int(m.x * k), int(m.y * k), m.z))
            if len(self.upload["items"]) < self.upload["n"]:
                self.send(o.mission_request_int_encode(sys_, comp, len(self.upload["items"])))
            else:
                self.finish_upload(sys_, comp)
        elif kind == "MISSION_CLEAR_ALL":
            v.mission = []
            self.send(o.mission_ack_encode(sys_, comp, mavd.MAV_MISSION_ACCEPTED))
        elif kind == "SET_MODE":
            v.set_mode(m.custom_mode)
        elif kind in ("COMMAND_LONG", "COMMAND_INT"):
            if m.command == mavd.MAV_CMD_DO_FLIGHTTERMINATION and m.param1 >= 1:
                v.disarm()
            elif m.command == mavd.MAV_CMD_COMPONENT_ARM_DISARM:
                v.disarm() if m.param1 < 0.5 else setattr(v, "armed", True)
            elif m.command == mavd.MAV_CMD_DO_SET_MODE:
                v.set_mode(m.param2)
            self.send(o.command_ack_encode(m.command, mavd.MAV_RESULT_ACCEPTED))

    def finish_upload(self, sys_, comp):
        self.v.mission, self.upload = self.upload["items"], None
        self.send(self.out.mission_ack_encode(sys_, comp, mavd.MAV_MISSION_ACCEPTED))

    def serve(self):
        parser = mavd.MAVLink(None)
        parser.robust_parsing = True
        threading.Thread(target=self.stream, daemon=True).start()
        try:
            while self.alive:
                data = self.conn.recv(4096)
                if not data:
                    break
                for m in parser.parse_buffer(data) or []:
                    if m.get_type() != "BAD_DATA":
                        with self.v.lock:
                            self.answer(m)
        except OSError:
            pass
        finally:
            self.alive = False
            self.conn.close()


def dialled_port(conn):
    """The destination port before the REDIRECT; the listening port when there was none."""
    try:
        raw = conn.getsockopt(socket.SOL_IP, SO_ORIGINAL_DST, 16)
        return struct.unpack("!H", raw[2:4])[0]
    except OSError:
        return conn.getsockname()[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture", metavar="FILE", help="record the snapshot of the real autopilot and exit")
    ap.add_argument("--port", type=int, default=5770)
    ap.add_argument("--snapshot", default="")
    ap.add_argument("--log", default="/tmp/mavlink_decoy.jsonl")
    ap.add_argument("--log-connects", action="store_true",
                    help="also log every accepted connection (a passive reader sends nothing but still got fake data)")
    a = ap.parse_args()
    if a.capture:
        return capture(a.capture)
    snapshot = {}
    if a.snapshot:
        with open(a.snapshot) as f:
            snapshot = json.load(f)
    vehicles, vlock, log = {}, threading.Lock(), open(a.log, "a")
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", a.port))
    s.listen(64)
    while True:
        conn, addr = s.accept()
        port = dialled_port(conn)
        with vlock:
            v = vehicles.setdefault(port, None) or Vehicle(port, snapshot)
            vehicles[port] = v
        threading.Thread(target=Session(conn, addr, port, v, snapshot, log, a.log_connects).serve, daemon=True).start()


if __name__ == "__main__":
    main()
