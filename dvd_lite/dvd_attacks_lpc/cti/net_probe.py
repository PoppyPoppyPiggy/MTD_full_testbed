#!/usr/bin/env python3
"""
Active C2 latency probe - runs inside the GCS container (copied there by tifs/netprobe.py), Python 3 + pymavlink.

Two paths from the GCS to the companion computer's MAVLink router (TCP 5760, the endpoint ground stations use):
  wired  GCS 10.13.0.4  -> CC 10.13.0.3     (simulator bridge)
  wifi   GCS 192.168.13.14 -> CC 192.168.13.1  (C2 radio link)
Each path, from a fixed local port (so the defender's features and the passive metrics can leave probe traffic out):
  TIMESYNC (tc1 = 0, ts1 = send time) at 1 Hz; ArduPilot answers with ts1 echoed -> round-trip time.
      Ground stations (QGroundControl, MAVProxy) send TIMESYNC themselves; it changes no vehicle state.
  every 30 s COMMAND_LONG MAV_CMD_REQUEST_MESSAGE (512) for AUTOPILOT_VERSION (148) -> COMMAND_ACK latency.
      Read-only: the FC only sends a message back.
Send and receive times are taken on the same clock (the host kernel clock, shared by all containers).
One JSON line per probe on stdout: {"path","kind","seq","t_send","t_recv"|null,"rtt_ms"|null}; a probe with no
answer within 3 s is written with t_recv null (lost).
"""
import argparse
import json
import socket
import sys
import threading
import time

from pymavlink.dialects.v20 import ardupilotmega as mavd

PROBE_SYS, PROBE_COMP = 245, 190
PATHS = {"wired": ("10.13.0.4", "10.13.0.3", 47101, 5760), "wifi": ("192.168.13.14", "192.168.13.1", 47102, 5760)}
TIMEOUT_S = 3.0
lock = threading.Lock()


def emit(rec):
    with lock:
        sys.stdout.write(json.dumps(rec) + "\n")
        sys.stdout.flush()


def run_path(name, src_ip, dst_ip, sport, dport, stop, cmd_every):
    while not stop.is_set():
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((src_ip, sport))
            s.settimeout(5)
            s.connect((dst_ip, dport))
            s.settimeout(0.2)
        except OSError as e:
            emit({"path": name, "kind": "connect_error", "t": time.time(), "error": str(e)})
            stop.wait(5)
            continue
        mav = mavd.MAVLink(None, srcSystem=PROBE_SYS, srcComponent=PROBE_COMP)
        mav.robust_parsing = True
        pend_ts, pend_cmd = {}, {}          # ts1 -> (seq, t_send); seq -> t_send
        seq, next_ts, next_cmd = 0, time.time(), time.time() + 5
        try:
            while not stop.is_set():
                now = time.time()
                if now >= next_ts:
                    seq += 1
                    ts1 = time.time_ns()
                    pend_ts[ts1] = (seq, time.time())
                    s.sendall(mav.timesync_encode(0, ts1).pack(mav))
                    next_ts += 1.0
                if now >= next_cmd:
                    t = time.time()
                    pend_cmd[t] = t
                    s.sendall(mav.command_long_encode(1, 1, 512, 0, 148, 0, 0, 0, 0, 0, 0).pack(mav))
                    next_cmd += cmd_every
                try:
                    data = s.recv(65536)
                    if not data:
                        raise ConnectionError("closed")
                except socket.timeout:
                    data = b""
                t_rx = time.time()
                for m in mav.parse_buffer(data) or []:
                    typ = m.get_type()
                    if typ == "TIMESYNC" and m.tc1 != 0 and m.ts1 in pend_ts:
                        sq, ts = pend_ts.pop(m.ts1)
                        emit({"path": name, "kind": "timesync", "seq": sq, "t_send": ts, "t_recv": t_rx,
                              "rtt_ms": round(1000 * (t_rx - ts), 3)})
                    elif typ == "COMMAND_ACK" and m.command == 512 and m.target_system in (0, PROBE_SYS) and pend_cmd:
                        ts = min(pend_cmd)
                        pend_cmd.pop(ts)
                        emit({"path": name, "kind": "command_ack", "t_send": ts, "t_recv": t_rx,
                              "rtt_ms": round(1000 * (t_rx - ts), 3), "result": int(m.result)})
                for ts1, (sq, ts) in list(pend_ts.items()):
                    if t_rx - ts > TIMEOUT_S:
                        pend_ts.pop(ts1)
                        emit({"path": name, "kind": "timesync", "seq": sq, "t_send": ts, "t_recv": None, "rtt_ms": None})
                for ts in [x for x in pend_cmd if t_rx - x > TIMEOUT_S]:
                    pend_cmd.pop(ts)
                    emit({"path": name, "kind": "command_ack", "t_send": ts, "t_recv": None, "rtt_ms": None})
        except (OSError, ConnectionError) as e:
            emit({"path": name, "kind": "connection_lost", "t": time.time(), "error": str(e)})
        finally:
            s.close()
        stop.wait(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=36000)
    ap.add_argument("--cmd-every", type=float, default=30)
    ap.add_argument("--paths", default="wired,wifi")
    a = ap.parse_args()
    stop = threading.Event()
    th = [threading.Thread(target=run_path, args=(p, *PATHS[p], stop, a.cmd_every), daemon=True)
          for p in a.paths.split(",")]
    for t in th:
        t.start()
    try:
        stop.wait(a.duration)
    except KeyboardInterrupt:
        pass
    stop.set()
    for t in th:
        t.join(5)


if __name__ == "__main__":
    main()
