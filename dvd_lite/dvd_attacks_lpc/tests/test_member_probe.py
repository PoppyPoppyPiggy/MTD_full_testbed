"""The availability probe of a run must work, and must be invisible to the classifier's features."""
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "tools")]
import live_parts  # noqa: E402
from recompute_cti import probe_filter  # noqa: E402
from scapy.all import IP, TCP, UDP  # noqa: E402
from tifs.features import MEMBER_PORTS, PROBE_PORTS, Featurizer  # noqa: E402


def packet(t, src, dst, sport, dport, l4=TCP):
    p = IP(src=src, dst=dst) / l4(sport=sport, dport=dport)
    p.time = t
    return p


def test_probe_works_from_its_own_ports():
    import socket
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.client_address[1])
            self.send_response(200), self.end_headers()

        def log_message(self, *a):
            pass
    web = HTTPServer(("127.0.0.1", 0), H)
    mav = socket.create_server(("127.0.0.1", 0))

    def serve():
        c, a = mav.accept()
        seen.append(a[1]), c.sendall(b"\xfd"), c.recv(1)
    for f in (web.serve_forever, serve):
        threading.Thread(target=f, daemon=True).start()
    r = subprocess.run([sys.executable, "-c", live_parts.MEMBER_PROBE, "127.0.0.1", str(mav.getsockname()[1]), str(web.server_port),
                        str(MEMBER_PORTS[2])], capture_output=True, text=True, timeout=20)
    assert json.loads(r.stdout) == {"mav_tcp": True, "web": True}
    assert set(seen) <= set(MEMBER_PORTS) and len(seen) == 2 and not set(MEMBER_PORTS) & PROBE_PORTS


def test_features_leave_the_probe_out_live_and_in_old_captures():
    fz = Featurizer(0.0)
    fz.add("br", packet(1.1, "10.13.0.4", "10.13.0.3", MEMBER_PORTS[0], 5760))
    fz.add("br", packet(1.2, "10.13.0.240", "10.13.0.3", 40000, 5760))
    assert fz.row(1)["br_pkts"] == 1
    skip = probe_filter([{"t": 1.0, "mav_port": 5760, "web_port": 3000}], {"10.13.0.4"})
    old = Featurizer(0.0, skip=skip)
    for p in (packet(1.1, "10.13.0.4", "10.13.0.3", 50000, 5760), packet(1.2, "10.13.0.3", "10.13.0.4", 3000, 50001),
              packet(1.3, "10.13.0.240", "10.13.0.3", 40000, 5760), packet(1.4, "10.13.0.3", "10.13.0.4", 14550, 5760, UDP),
              packet(9.0, "10.13.0.4", "10.13.0.3", 50000, 5760)):
        old.add("br", p)
    assert old.row(1)["br_pkts"] == 2 and old.row(9)["br_pkts"] == 1
