"""Per-second window features from the two capture points - one implementation for the offline dataset
(cti/build_windows.py, pcap files) and the live closed loop (mtd/closed_loop.py, tcpdump pipes).

Capture points: "br" = simulator bridge (attacker, CC, FC, SIM), "wifi" = CC wlan1 (C2 link to the GCS).
Identity is never a feature: no IPs, MACs or port numbers as values.  The attacker IP is only counted into
attacker_pkts, which is used for labels and dropped before training.
"""
from collections import Counter, defaultdict

from pymavlink.dialects.v20 import ardupilotmega as mavd
from scapy.all import IP, TCP, UDP, Raw

from .config import ATTACKER_IP

CMD = {"COMMAND_LONG", "COMMAND_INT", "SET_MODE", "COMMAND_ACK"}
MISSION = {"MISSION_COUNT", "MISSION_ITEM", "MISSION_ITEM_INT", "MISSION_REQUEST", "MISSION_REQUEST_INT",
           "MISSION_REQUEST_LIST", "MISSION_ACK", "MISSION_CLEAR_ALL", "MISSION_CURRENT"}
PARAM = {"PARAM_REQUEST_LIST", "PARAM_REQUEST_READ", "PARAM_VALUE", "PARAM_SET"}
STATUS = {"SYS_STATUS", "BATTERY_STATUS"}
MAV_TYPE_GCS = 6
FC_SRC = (1, 1)
PROBE_PORTS = {47101, 47102}        # local ports of the latency probe (tifs/netprobe.py); its packets are skipped
# local ports of the availability probe (mtd/live_parts.member_loop, every 3 s), skipped since 2026-01-03: until then the
# classifier took it for a scan (69 % of its outputs right after a probe in quiet flight, EVAL_CRITERIA 47b/47c)
MEMBER_PORTS = range(47110, 47190)


class FlowParser:
    """One robust MAVLink parser per (capture, 5-tuple) so interleaved streams do not corrupt each other."""

    def __init__(self):
        self.p = defaultdict(self._new)

    @staticmethod
    def _new():
        m = mavd.MAVLink(None)
        m.robust_parsing = True
        return m

    def feed(self, key, data):
        try:
            return [x for x in self.p[key].parse_buffer(data) or [] if x.get_type() != "BAD_DATA"]
        except Exception:
            return []


class Featurizer:
    def __init__(self, t0: float, label_src=None, skip=None):
        self.t0, self.skip = t0, skip          # skip(time, ip, l4) -> True: leave this packet out (tools/recompute_cti.py)
        # (source IP, capture) pairs counted into attacker_pkts (labels only, never a feature).  Default: the wired
        # attacker on the bridge.  2026-12-25: a Wi-Fi attacker (meta wifi_attacker.ip) sends on the Wi-Fi capture
        # only, so its windows were all labelled benign before (build_windows passes it now).
        self.label_src = set(label_src) if label_src else {(ATTACKER_IP, "br")}
        self.W = defaultdict(Counter)                           # window -> counters
        self.sets = defaultdict(lambda: defaultdict(set))       # window -> distinct-value sets
        self.attacker_pkts = Counter()                          # window -> attacker packets (labels only)
        self.tele = {"mode": None, "armed": None, "batt": None, "alt": None}
        self.parser = FlowParser()

    def row(self, w: int) -> dict:
        r = dict(self.W[w])
        for k, s in self.sets[w].items():
            r[f"{k}_n"] = len(s)
        return r

    def add(self, cap: str, pkt) -> None:
        w = int(float(pkt.time) - self.t0)
        if w < 0 or IP not in pkt:
            return
        ip, c, s = pkt[IP], self.W[w], self.sets[w]
        l4 = pkt[TCP] if TCP in pkt else (pkt[UDP] if UDP in pkt else None)
        if l4 is not None and any(p in PROBE_PORTS or p in MEMBER_PORTS for p in (l4.sport, l4.dport)):
            return                                              # measurement probe (tifs/netprobe.py), not traffic
        if self.skip and self.skip(float(pkt.time), ip, l4):
            return
        c[f"{cap}_pkts"] += 1
        c[f"{cap}_bytes"] += len(pkt)
        if (ip.src, cap) in self.label_src:
            self.attacker_pkts[w] += 1
        s[f"{cap}_src"].add(ip.src)
        if l4 is None:
            return
        s[f"{cap}_dport"].add(l4.dport)
        if TCP in pkt:
            fl = int(pkt[TCP].flags)
            c[f"{cap}_tcp"] += 1
            if fl & 0x02 and not fl & 0x10:
                c[f"{cap}_syn"] += 1
            if fl & 0x04:
                c[f"{cap}_rst"] += 1
        else:
            c[f"{cap}_udp"] += 1
        if Raw not in pkt:
            return
        data = bytes(pkt[Raw].load)
        if data[:5] == b"POST ":
            c["http_post"] += 1
        elif data[:4] == b"GET ":
            c["http_get"] += 1
        if data[:1] not in (b"\xfd", b"\xfe") and b"\xfd" not in data[:64]:
            return
        for m in self.parser.feed((cap, ip.src, l4.sport, ip.dst, l4.dport), data):
            self._mavlink(cap, w, c, s, m)

    def _mavlink(self, cap, w, c, s, m) -> None:
        t, src, tele = m.get_type(), (m.get_srcSystem(), m.get_srcComponent()), self.tele
        c[f"{cap}_mav"] += 1
        s[f"{cap}_mavsrc"].add(src)
        if t in CMD:
            c[f"{cap}_mav_cmd"] += 1
        if t in MISSION:
            c[f"{cap}_mav_mission"] += 1
        if t in PARAM:
            c[f"{cap}_mav_param"] += 1
        if t in STATUS:
            c[f"{cap}_mav_status"] += 1
        if t == "HEARTBEAT":
            c[f"{cap}_mav_hb"] += 1
            if m.type == MAV_TYPE_GCS:
                c[f"{cap}_mav_hb_gcs"] += 1
        if src != FC_SRC or cap != "wifi":
            return
        # telemetry as the operator sees it (FC messages on the C2 link)
        if t == "HEARTBEAT":
            armed = bool(m.base_mode & 128)
            if tele["mode"] is not None and m.custom_mode != tele["mode"]:
                c["tele_mode_change"] += 1
            if tele["armed"] is not None and armed != tele["armed"]:
                c["tele_arm_change"] += 1
            tele["mode"], tele["armed"] = m.custom_mode, armed
        elif t == "SYS_STATUS":
            if tele["batt"] is not None:
                c["tele_batt_jump"] = max(c["tele_batt_jump"], abs(m.battery_remaining - tele["batt"]))
            tele["batt"] = m.battery_remaining
        elif t == "GLOBAL_POSITION_INT":
            alt = m.relative_alt / 1000.0
            if tele["alt"] is not None:
                c["tele_alt_delta"] = max(c["tele_alt_delta"], int(100 * abs(alt - tele["alt"])))
            tele["alt"] = alt
