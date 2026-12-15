"""Latency probe: protocol handling against a fake FC router, the summary, and that probe packets stay out of
the defender's features and the passive link metrics."""
import io
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti")]

pymav = pytest.importorskip("pymavlink.dialects.v20.ardupilotmega")
from tifs import netprobe  # noqa: E402


def fake_router(port, stop, drop_every=0):
    """answers TIMESYNC (tc1 = now, ts1 echoed) and COMMAND_ACK, like ArduPilot behind mavlink-router"""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", port))
    srv.listen(1)
    srv.settimeout(5)
    c, _ = srv.accept()
    c.settimeout(0.2)
    mav = pymav.MAVLink(None, srcSystem=1, srcComponent=1)
    mav.robust_parsing = True
    n = 0
    while not stop.is_set():
        try:
            data = c.recv(4096)
        except socket.timeout:
            continue
        for m in mav.parse_buffer(data) or []:
            if m.get_type() == "TIMESYNC":
                n += 1
                if drop_every and n % drop_every == 0:
                    continue
                c.sendall(mav.timesync_encode(time.time_ns(), m.ts1).pack(mav))
            elif m.get_type() == "COMMAND_LONG":
                c.sendall(mav.command_ack_encode(m.command, 0, 0, 0, m.get_srcSystem(), 0).pack(mav))
    c.close()
    srv.close()


def test_probe_against_fake_router():
    import net_probe
    stop = threading.Event()
    th = threading.Thread(target=fake_router, args=(47990, stop, 3), daemon=True)
    th.start()
    time.sleep(0.2)
    buf = io.StringIO()
    old = sys.stdout
    sys.stdout = buf
    pstop = threading.Event()
    pt = threading.Thread(target=net_probe.run_path, args=("wired", "127.0.0.1", "127.0.0.1", 47991, 47990, pstop, 2.0))
    pt.start()
    time.sleep(7.5)
    pstop.set()
    pt.join(5)
    stop.set()
    sys.stdout = old
    recs = [json.loads(x) for x in buf.getvalue().splitlines()]
    ts = [r for r in recs if r["kind"] == "timesync"]
    ok = [r for r in ts if r["rtt_ms"] is not None]
    lost = [r for r in ts if r["rtt_ms"] is None]
    acks = [r for r in recs if r["kind"] == "command_ack" and r["rtt_ms"] is not None]
    assert len(ok) >= 3 and all(0 <= r["rtt_ms"] < 500 for r in ok)
    assert len(lost) >= 1                        # every third TIMESYNC was not answered -> counted as lost
    assert acks, recs


def test_summary_phases_and_jitter():
    meta = {"t_capture_start": 0, "t_capture_end": 100, "t_attack_start": 40, "t_attack_end": 80}
    recs = [{"path": "wifi", "kind": "timesync", "t_send": t, "t_recv": t + 0.01,
             "rtt_ms": 10.0 + (5.0 if 40 <= t < 80 else 0.0) + (t % 2)} for t in range(100)]
    recs.append({"path": "wifi", "kind": "timesync", "t_send": 50.5, "t_recv": None, "rtt_ms": None})
    s = netprobe.probe_summary(recs, meta)
    assert s["pre"]["wifi_timesync"]["rtt_ms_n"] == 40
    assert s["attack"]["wifi_timesync"]["rtt_ms_p50"] > s["pre"]["wifi_timesync"]["rtt_ms_p50"]
    assert s["attack"]["wifi_timesync"]["loss_pct"] == pytest.approx(100 / 41, rel=1e-2)
    assert 0 < s["pre"]["wifi_timesync"]["jitter_rfc3550_ms"] <= 1.0


def test_rfc3550_converges():
    import numpy as np
    x = np.array([0, 2] * 400, float)            # |D| = 2 every step -> J -> 2
    assert netprobe.rfc3550_jitter(x) == pytest.approx(2.0, abs=1e-3)


def test_probe_ports_consistent():
    import net_probe
    from tifs.features import PROBE_PORTS
    assert {p[2] for p in net_probe.PATHS.values()} == PROBE_PORTS == netprobe.PROBE_PORTS


def test_featurizer_skips_probe_packets():
    scapy = pytest.importorskip("scapy.all")
    from tifs.features import Featurizer
    fz = Featurizer(0.0)
    mav = pymav.MAVLink(None, srcSystem=245, srcComponent=190)
    payload = mav.timesync_encode(0, 1).pack(mav)
    p_probe = scapy.IP(src="192.168.13.14", dst="192.168.13.1") / scapy.TCP(sport=47102, dport=5760) / scapy.Raw(payload)
    p_probe.time = 0.5
    fz.add("wifi", p_probe)
    assert fz.row(0) == {}
    p_real = scapy.IP(src="192.168.13.14", dst="192.168.13.1") / scapy.TCP(sport=40000, dport=5760) / scapy.Raw(payload)
    p_real.time = 0.5
    fz.add("wifi", p_real)
    assert fz.row(0)["wifi_pkts"] == 1
