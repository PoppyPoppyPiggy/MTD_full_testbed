#!/usr/bin/env python3
"""
Minimal MAVLink honey endpoint (runs inside the companion computer, TCP).

Plays a plausible ArduCopter (sysid 1, compid 1): 1 Hz HEARTBEAT, SYS_STATUS and GLOBAL_POSITION_INT,
answers PARAM_REQUEST_LIST / PARAM_REQUEST_READ with a fake parameter table, MISSION_REQUEST_LIST with
an empty mission, and ACKs every COMMAND_LONG with MAV_RESULT_ACCEPTED while doing nothing.
Every inbound message is logged as JSON lines (/tmp/mavlink_decoy.jsonl) - this is CTI data
(attacker commands captured without touching the real FC), in the spirit of HoneyDrone (U7) and the
in-situ MAVLink honeypot (U6) in docs/LIT_MTD_WHAT_WHEN_HOW_AND_UAV_CTI.md.
"""
import argparse
import json
import socket
import threading
import time

from pymavlink.dialects.v20 import ardupilotmega as mavd

FAKE_PARAMS = {"SYSID_THISMAV": 1, "SYSID_MYGCS": 255, "FS_GCS_ENABLE": 1, "FENCE_ENABLE": 1,
               "ARMING_CHECK": 1, "WPNAV_SPEED": 500, "RTL_ALT": 1500, "BATT_CAPACITY": 5200}


def serve(conn, addr, log):
    out = mavd.MAVLink(conn.makefile("wb", buffering=0), srcSystem=1, srcComponent=1)
    inp = mavd.MAVLink(None)
    inp.robust_parsing = True
    alive = {"on": True}

    def beat():
        lat, lon = 372418610, -1157969170
        while alive["on"]:
            try:
                out.heartbeat_send(mavd.MAV_TYPE_QUADROTOR, mavd.MAV_AUTOPILOT_ARDUPILOTMEGA, 81, 4, 4)
                out.sys_status_send(0, 0, 0, 500, 12100, 1500, 78, 0, 0, 0, 0, 0, 0)
                out.global_position_int_send(int(time.time() * 1000) & 0xFFFFFFFF, lat, lon, 1500, 3000,
                                             0, 0, 0, 9000)
            except OSError:
                break
            time.sleep(1.0)

    threading.Thread(target=beat, daemon=True).start()
    try:
        while True:
            data = conn.recv(4096)
            if not data:
                break
            for m in inp.parse_buffer(data) or []:
                t = m.get_type()
                if t == "BAD_DATA":
                    continue
                log.write(json.dumps({"t": time.time(), "src": addr[0], "type": t,
                                      "sys": m.get_srcSystem(), "comp": m.get_srcComponent()}) + "\n")
                log.flush()
                if t == "PARAM_REQUEST_LIST":
                    for i, (k, v) in enumerate(FAKE_PARAMS.items()):
                        out.param_value_send(k.encode(), float(v), mavd.MAV_PARAM_TYPE_REAL32, len(FAKE_PARAMS), i)
                elif t == "PARAM_REQUEST_READ":
                    k = m.param_id
                    out.param_value_send(k.encode(), float(FAKE_PARAMS.get(k, 0)), mavd.MAV_PARAM_TYPE_REAL32,
                                         len(FAKE_PARAMS), 0)
                elif t == "MISSION_REQUEST_LIST":
                    out.mission_count_send(m.get_srcSystem(), m.get_srcComponent(), 0)
                elif t in ("COMMAND_LONG", "COMMAND_INT"):
                    out.command_ack_send(m.command, mavd.MAV_RESULT_ACCEPTED)
                elif t == "MISSION_COUNT":
                    out.mission_ack_send(m.get_srcSystem(), m.get_srcComponent(), mavd.MAV_MISSION_ACCEPTED)
    finally:
        alive["on"] = False
        conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5770)
    ap.add_argument("--log-connects", action="store_true",
                    help="also log every accepted connection (a passive reader sends nothing but still got fake data)")
    a = ap.parse_args()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", a.port))
    s.listen(8)
    log = open("/tmp/mavlink_decoy.jsonl", "a")
    while True:
        c, addr = s.accept()
        if a.log_connects:
            log.write(json.dumps({"t": time.time(), "src": addr[0], "type": "CONNECT"}) + "\n")
            log.flush()
        threading.Thread(target=serve, args=(c, addr, log), daemon=True).start()


if __name__ == "__main__":
    main()
