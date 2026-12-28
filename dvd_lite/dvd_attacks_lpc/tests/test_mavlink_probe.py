"""cti/attack_lib.py:_mav_probe against a small MAVLink server: the attacker must recognise the real router in any order
of messages (stage runs of 2026-12-28: a parameter meant for another client came first and the port was dropped)."""
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti")]

mavd = pytest.importorskip("pymavlink.dialects.v20.ardupilotmega")
import attack_lib  # noqa: E402


def serve(messages):
    """port of a server that sends `messages` (functions of the MAVLink encoder) 20 ms apart to one client"""
    srv = socket.create_server(("127.0.0.1", 0))

    def run():
        conn, _ = srv.accept()
        enc = mavd.MAVLink(None, srcSystem=1, srcComponent=1)
        try:
            for make in messages:
                conn.sendall(make(enc).pack(enc))
                time.sleep(0.02)
            time.sleep(1.5)
        except OSError:
            pass
        conn.close()

    threading.Thread(target=run, daemon=True).start()
    return srv.getsockname()[1]


def param(enc):
    return enc.param_value_encode(b"WPNAV_SPEED", 500.0, 9, 1383, 7)


def heartbeat(enc):
    return enc.heartbeat_encode(mavd.MAV_TYPE_QUADROTOR, mavd.MAV_AUTOPILOT_ARDUPILOTMEGA, 81, 3, 4)


@pytest.mark.parametrize("messages", [[heartbeat, param], [param, param, heartbeat], [param, heartbeat, param]])
def test_real_router_is_recognised_in_any_order(messages):
    p = attack_lib._mav_probe(f"tcp:127.0.0.1:{serve(messages)}", 1.0)
    assert p["heartbeat"] and p["param_count"] == 1383


def test_heartbeat_alone_is_mavlink_without_parameters():
    p = attack_lib._mav_probe(f"tcp:127.0.0.1:{serve([heartbeat])}", 0.8)
    assert p["heartbeat"] and p["param_count"] is None
