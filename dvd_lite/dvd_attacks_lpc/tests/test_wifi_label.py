"""2026-12-25: a Wi-Fi attacker's packets (Wi-Fi capture, its own address) must count into attacker_pkts (labels
only); the default stays the wired attacker on the bridge, and attacker_pkts is never a feature."""
import pytest

pytest.importorskip("scapy")
from scapy.all import IP, UDP, Ether  # noqa: E402

from tifs.config import ATTACKER_IP  # noqa: E402
from tifs.features import Featurizer  # noqa: E402


def _pkt(src, t):
    p = Ether() / IP(src=src, dst="192.168.13.1") / UDP(sport=40000, dport=14550)
    p.time = t
    return p


def test_default_counts_wired_attacker_only():
    fz = Featurizer(0.0)
    fz.add("br", _pkt(ATTACKER_IP, 0.5))
    fz.add("wifi", _pkt("192.168.13.200", 0.5))
    assert fz.attacker_pkts[0] == 1


def test_wifi_attacker_counted_on_wifi_capture():
    fz = Featurizer(0.0, label_src={(ATTACKER_IP, "br"), ("192.168.13.200", "wifi")})
    fz.add("wifi", _pkt("192.168.13.200", 1.2))
    fz.add("br", _pkt("192.168.13.200", 1.2))          # same address on the other capture: not counted
    assert fz.attacker_pkts[1] == 1
    assert "attacker_pkts" not in fz.row(1)
