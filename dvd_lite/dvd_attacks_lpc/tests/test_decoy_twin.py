"""mtd_internal/mavlink_decoy_twin.py: a decoy that stops streaming after its first second gives itself away."""
import socket
import sys
import threading
import time
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd_internal")]

mavd = pytest.importorskip("pymavlink.dialects.v20.ardupilotmega")
import mavlink_decoy_twin as twin  # noqa: E402

SERVOS = {f"servo{i}_raw": 1500 for i in range(1, 17)}
SNAPSHOT = {"rates": {"SERVO_OUTPUT_RAW": 4.0, "ATTITUDE": 4.0, "RAW_IMU": 4.0, "SYSTEM_TIME": 4.0},
            "last": {"SERVO_OUTPUT_RAW": {"time_usec": 68907426, "port": 0, **SERVOS},      # 32-bit time field
                     "RAW_IMU": {"time_usec": 68907426, "xacc": 0, "yacc": 0, "zacc": -999, "xgyro": 0, "ygyro": 0,
                                 "zgyro": 0, "xmag": 1, "ymag": 1, "zmag": 1, "id": 0, "temperature": 2901},
                     "SYSTEM_TIME": {"time_unix_usec": 1, "time_boot_ms": 68907}}}


def stream(snapshot, seconds):
    """What a client that only listens receives: [(t, type)]"""
    ours, theirs = socket.socketpair()
    log = types.SimpleNamespace(write=lambda s: None, flush=lambda: None)
    s = twin.Session(theirs, ("10.0.0.9", 1), 23456, twin.Vehicle(23456, snapshot), snapshot, log, False)
    threading.Thread(target=s.serve, daemon=True).start()
    parser, got, t0 = mavd.MAVLink(None), [], time.time()
    ours.settimeout(0.2)
    while time.time() - t0 < seconds:
        try:
            got += [(time.time() - t0, m.get_type()) for m in parser.parse_buffer(ours.recv(4096)) or []]
        except socket.timeout:
            pass
    ours.close()
    return got


def test_every_recorded_type_keeps_coming():
    got = stream(SNAPSHOT, 2.0)
    for kind in ("HEARTBEAT", *SNAPSHOT["rates"]):
        assert max((t for t, k in got if k == kind), default=0) > 1.0, kind


def test_one_unsendable_type_does_not_stop_the_others():
    bad = {**SNAPSHOT, "last": {**SNAPSHOT["last"], "RAW_IMU": {**SNAPSHOT["last"]["RAW_IMU"], "xacc": 10 ** 6}}}
    got = stream(bad, 2.0)
    assert not any(k == "RAW_IMU" for _, k in got)
    assert max(t for t, k in got if k == "ATTITUDE") > 1.0
