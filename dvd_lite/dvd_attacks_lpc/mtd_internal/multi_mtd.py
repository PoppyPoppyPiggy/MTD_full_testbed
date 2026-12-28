#!/usr/bin/env python3
"""
Concurrent multi-mechanism MTD on the DVD-lite testbed (WSL host, root).

The defender's action is NOT one choice among several MTDs.  It is a vector a in [0,1]^M with one entry per
mechanism; every mechanism whose entry exceeds its threshold is active at the same time, and the entry sets its
intensity (how often the moving parameter is re-randomised).  Each mechanism owns its own iptables chain inside
the companion-computer (CC) network namespace, so mechanisms compose without interfering, and each can be
turned off independently (revert).

  #  name            what moves (asset)                    how                          blocks / affects
  -  --------------  ------------------------------------  ---------------------------  -----------------------------
  0  ip_shuffle      CC service address (alias IP)          shuffling: services answer  every attack that targets
                                                            only on a fresh alias IP    10.13.0.3 by address
  1  mav_port_hop    MAVLink router TCP endpoint            shuffling: port remap       MAVLink techniques via TCP
  2  mav_decoy       old MAVLink endpoint -> fake autopilot deception                   MAVLink techniques via TCP
  3  web_port_hop    C2 web UI port (3000)                  shuffling: port remap       cc_bruteforce, web pivot
  4  rate_limit      per-source new-connection/packet rate  hardening (hashlimit)       link_flood, bruteforce, scans
  5  src_quarantine  non-allow-listed sources to CC         blocking (time-limited)     everything from a new source
  6  fc_stream_div   FC telemetry stream rates (SR0_*)      diversity (non-safety)      fingerprinting baselines
  7  wifi_psk_rot    C2 Wi-Fi PSK (AP + GCS)                credential rotation         Wi-Fi attacker (ground only)
  8  wifi_chan_hop   C2 Wi-Fi channel                       frequency shuffling         Wi-Fi attacker (ground only)

Allow-list (legitimate system): FC 10.13.0.2, GCS 10.13.0.4, SIM 10.13.0.5, loopback, Wi-Fi subnet 192.168.13.0/24.
Flight-safety rule: 7 and 8 are refused in flight (they drop the C2 link).
"""
from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from dvd_internal_mtd import InternalMTD  # noqa: E402
from tifs.config import ALLOW_LIST as ALLOW, CC, CC_IP, DECOY_PORT as DECOY, MAV_PORT as MAV  # noqa: E402
from tifs.config import MECHS, WEB_PORT as WEB, WIFI_MECHS as LINK_BREAKING, move_period_s as period  # noqa: E402
from tifs.testbed import ns, sh  # noqa: E402

from tifs.config import CC_WIFI_IP, FC_IP, GCS_WIFI_IP, HARNESS_V3, NET3, SIM_IP, SSH_PORT  # noqa: E402
from tifs.decoy_pool import DECOY_HOLD_S, decoy_count, decoy_ports  # noqa: E402
from tifs.hop import HOP_KEY, HOP_OVERLAP_S, HOP_SCHEDULE, IPS_RANGES, hop_port, ip_alias, load_key  # noqa: E402

CC_WIFI_DEV = "wlan1"                               # hostapd interface of the CC (infra: start.sh --wifi)
# ip_shuffle variants (2026-12-25, docs/MTD_MECHANISM_REDESIGN.md, EVAL_CRITERIA §23).  Per process, never for a queue:
#   both  (default) the registered design: published-IP REJECT for non-members + a random alias nobody legitimate uses
#   block           the published-IP REJECT for non-members only, no alias (a static ACL on the service ports)
#   move            keyed move, no block: the alias of slot floor(t / P) is derived from the hop key (tifs/hop.py
#                   ip_alias), the GCS follows it (also the C2 downlink, via the route source address), the published
#                   IP refuses NEW connections from every client, the previous alias stays open for IPS_OVERLAP_S and
#                   keeps its established sessions until the next move
IPS_MODES = ("both", "block", "move")
IPS_MODE = os.environ.get("TIFS_IPS_MODE", "both")
IPS_OVERLAP_S = float(os.environ.get("TIFS_IPS_OVERLAP_S", HOP_OVERLAP_S))
# move mode exempts only testbed infrastructure that is not a C2 client (FC, simulator, the CC's own Wi-Fi address,
# loopback); the GCS (wired and Wi-Fi) is NOT exempt
IPS_INFRA = [FC_IP, SIM_IP, CC_WIFI_IP, "127.0.0.0/8"]
# intensity of mav_decoy and src_quarantine (2026-12-25, docs/MTD_MECHANISM_REDESIGN.md, EVAL_CRITERIA §24).
#   registered (default): the level does not change the rule (on = every non-member redirected / dropped)
#   prob: level u = probability that a non-member NEW connection is redirected to the decoy / dropped, decided once
#         per connection (decoy: nat sees only the first packet; quarantine: the draw is stored in the connmark, so
#         SYN retransmissions of the same connection get the same decision).  u = 1.0 is the registered rule.
STATIC_INTENSITY = os.environ.get("TIFS_STATIC_INTENSITY", "registered")
QMARK_DROP, QMARK_PASS, QMARK_MASK = "0x100", "0x200", "0x300"

# mav_decoy variants (docs/MTD_SURFACE.md).  Per process, never for a queue:
#   single  (default) the registered decoy: one listener on the fixed DECOY_PORT, published port redirected to it
#   pool    stateful decoys (mavlink_decoy_twin.py) on a keyed set of ports that changes with mav_port_hop; the level
#           is the number of decoys (tifs/decoy_pool.py) and the port the real service left becomes a decoy
DECOY_MODES = ("single", "pool")
DECOY_MODE = os.environ.get("TIFS_DECOY_MODE", "single")
# where the MAVLink service goes when it moves (pool mode).  Per process:
#   new    (default) a new keyed port; the decoys move too
#   decoy  it exchanges its port with one of the decoys, the service swap of mtd/iptables_mtd_controller_v08.py
#          (swap_with_decoy): a scan shows the same open ports before and after
HOP_TARGETS = ("new", "decoy")
HOP_TARGET = os.environ.get("TIFS_HOP_TARGET", "new")
DECOY_SNAPSHOT = "/tmp/decoy_snapshot.json"         # inside the CC

M = len(MECHS)
ON, OFF = 0.45, 0.3                                 # thresholds on a_i (policy levels: 0, 0.5, 0.75, 1.0)
SERVICES = f"{MAV},{WEB},554,8554" + (f",{SSH_PORT}" if HARNESS_V3 else "")
# application order within one control step: the broad, cheap mechanisms first (in force within ~0.3 s), the decoy
# (process start) last; the order only matters when several mechanisms are switched on in the same step
APPLY_ORDER = ["src_quarantine", "rate_limit", "ip_shuffle", "mav_port_hop", "web_port_hop", "mav_decoy",
               "fc_stream_div", "wifi_psk_rot", "wifi_chan_hop"]
QUAR_OUT = "TM_SRC_QUAR_OUT"                        # v3: quarantine also drops CC -> non-member traffic
STATIC = {"rate_limit", "src_quarantine", "mav_decoy"}     # intensity = strictness, not a move period
CHAINS = {"ip_shuffle": ("filter",), "mav_port_hop": ("nat", "filter"), "mav_decoy": ("nat",),
          "web_port_hop": ("nat", "filter"), "rate_limit": ("filter",), "src_quarantine": ("filter",)}


class MultiMTD:
    def __init__(self, in_flight: bool = False, log_path: Optional[Path] = None, async_decoy: bool = False,
                 ips_mode: Optional[str] = None, static_intensity: Optional[str] = None, event_moves=(),
                 decoy_mode: Optional[str] = None, hop_target: Optional[str] = None):
        # event_moves (EVAL_CRITERIA 28): these keyed movers never move on their own clock; the rate controller
        # schedules every move (Poisson) and calls move_now(mech).  The keyed slot is then the move counter, which
        # the members are told on the control channel (param[mech + "_slot"]) instead of computing floor(t / P).
        self.event_moves = set(event_moves)
        self._event_n: Dict[str, int] = {m: 0 for m in self.event_moves}
        self.static_intensity = static_intensity or STATIC_INTENSITY
        if self.static_intensity not in ("registered", "prob"):
            raise ValueError(f"static intensity {self.static_intensity!r} not in ('registered', 'prob')")
        self.ips_mode = ips_mode or IPS_MODE
        if self.ips_mode not in IPS_MODES:
            raise ValueError(f"ip_shuffle mode {self.ips_mode!r} not in {IPS_MODES}")
        self._ips_key = load_key() if self.ips_mode == "move" else ""
        self._ips_prev = None                         # move mode: (wired, wifi) alias of the previous slot
        self._ips_prev_open_until = 0.0
        self.decoy_mode = decoy_mode or DECOY_MODE
        if self.decoy_mode not in DECOY_MODES:
            raise ValueError(f"decoy mode {self.decoy_mode!r} not in {DECOY_MODES}")
        self.hop_target = hop_target or HOP_TARGET
        if self.hop_target not in HOP_TARGETS:
            raise ValueError(f"hop target {self.hop_target!r} not in {HOP_TARGETS}")
        self.chains = dict(CHAINS)
        if self.decoy_mode == "pool":
            self.chains["mav_decoy"] = ("nat", "filter")
            self._pool_key = load_key()
            self._pool = {"slot": 0, "n": 0, "ports": [], "leaving": [], "retired": None, "since": 0.0}
        self.im = InternalMTD()
        self.in_flight = in_flight
        self.async_decoy = async_decoy                 # closed loop: do not hold the other mechanisms for ~1.4 s
        self._decoy_thread = None
        self.active: Dict[str, float] = {}            # mechanism -> intensity
        self.next_move: Dict[str, float] = {}
        self.param: Dict[str, object] = {}
        self.log: List[Dict] = []
        self.log_path = log_path
        self.cc_dev = None
        self._hop_prev: Dict[str, float] = {}
        self._slot_next: Dict[str, float] = {}
        self._last_move: Dict[str, float] = {}
        self._chains()

    # ------------------------------------------------------------------ plumbing
    def _chain(self, mech):
        return "TM_" + mech.upper()[:12]

    def _chains(self):
        hooks = {"nat": "PREROUTING", "filter": "INPUT"}
        for mech, tables in self.chains.items():
            for t in tables:
                ch = self._chain(mech)
                if ns(CC, f"iptables -t {t} -L {ch} -n", check=False).returncode != 0:
                    ns(CC, f"iptables -t {t} -N {ch}")
                    ns(CC, f"iptables -t {t} -A {hooks[t]} -j {ch}")
        if HARNESS_V3 and ns(CC, f"iptables -L {QUAR_OUT} -n", check=False).returncode != 0:
            ns(CC, f"iptables -N {QUAR_OUT}")
            ns(CC, f"iptables -A OUTPUT -j {QUAR_OUT}")
        # order matters for nat: decoy (old port -> decoy) must see packets before port-hop REDIRECTs;
        # both only match their own ports, so the order of the jump rules is irrelevant otherwise.
        dev = ns(CC, f"ip -o -4 addr show", check=False).stdout
        for line in dev.splitlines():
            if f" {CC_IP}/" in line:
                self.cc_dev = line.split()[1]

    def _flush(self, mech):
        for t in self.chains.get(mech, ()):
            ns(CC, f"iptables -t {t} -F {self._chain(mech)}", check=False)
        if mech == "src_quarantine":
            ns(CC, f"iptables -F {QUAR_OUT}", check=False)

    def _rec(self, mech, what, **kw):
        e = {"t": time.time(), "mech": mech, "what": what, **kw}
        self.log.append(e)
        if self.log_path:
            with open(self.log_path, "a") as f:
                f.write(json.dumps(e, default=str) + "\n")
        return e

    def _swap(self, mech, rules, filter_extra=None):
        """replace the chain's rules in ONE iptables-restore transaction per table (flush + add commit atomically).
        Before 2026-12-25 a re-apply was `-F` followed by one `-A` per rule, each its own nsenter call: for the
        ~0.1-0.3 s in between the real port / published address was open to everyone (EVAL_CRITERIA §30 G1, a
        web_port_hop breach through the old :3000 at an overlap end).  rules: {"nat": [spec, ...], "filter": [...]},
        spec = the part after `-A CHAIN`.  filter_extra: {other filter chain: [spec, ...]} replaced in the same filter
        commit (src_quarantine's egress chain)."""
        ch = self._chain(mech)
        lines = []
        for t in ("nat", "filter"):
            if t in self.chains.get(mech, ()) or rules.get(t):
                body = [f"-F {ch}"] + [f"-A {ch} {s}" for s in rules.get(t, ())]
                if t == "filter":
                    for c2, specs in (filter_extra or {}).items():
                        body += [f"-F {c2}"] + [f"-A {c2} {s}" for s in specs]
                lines += [f"*{t}"] + body + ["COMMIT"]
        # here-document through the shell of ns(): the rule text stays in the command log (TIFS_CMDLOG)
        ns(CC, "iptables-restore --noflush <<'TIFS_RULES'\n" + "\n".join(lines) + "\nTIFS_RULES")

    def _hop_rules(self, mech, real, ports):
        self._swap(mech, {
            "nat": [f"-p tcp --dport {p} -j REDIRECT --to-ports {real}" for p in ports],
            "filter": [f"! -i lo -p tcp --dport {real} -m conntrack --ctstate NEW "
                       f"--ctorigdstport {real} -j REJECT --reject-with tcp-reset"]})

    # ------------------------------------------------------------------ ip_shuffle variants (§23)
    def _ips_block_rules(self, ch):
        """the registered published-IP REJECT for non-members (no --ctstate: established sessions are cut too)"""
        self._allow_rules(ch, "")
        ns(CC, f"iptables -A {ch} -m conntrack --ctorigdst {CC_IP} -p tcp -m multiport --dports {SERVICES},{DECOY} "
               f"-j REJECT --reject-with tcp-reset")
        if HARNESS_V3:
            ns(CC, f"iptables -A {ch} -m conntrack --ctorigdst {CC_WIFI_IP} -p tcp -m multiport "
                   f"--dports {SERVICES},{DECOY} -j REJECT --reject-with tcp-reset")

    def _ips_move_rules(self, ch, closed=()):
        """move mode: NEW connections to the published addresses and to retired aliases are refused for every client
        but the testbed infrastructure; established sessions are kept (as the port hops)"""
        self._swap("ip_shuffle", {"filter": [f"-s {a} -j RETURN" for a in IPS_INFRA] + [
            f"-p tcp -m conntrack --ctstate NEW --ctorigdst {dst} -m multiport --dports {SERVICES},{DECOY} "
            f"-j REJECT --reject-with tcp-reset"
            for dst in [CC_IP] + ([CC_WIFI_IP] if HARNESS_V3 else []) + [d for d in closed if d]]})

    def _slot(self, mech, P):
        if mech in self.event_moves:
            self.param[mech + "_slot"] = self._event_n[mech]
            return self._event_n[mech]
        return int(time.time() // P)

    def move_now(self, mech):
        """event-driven move of an active keyed mover (event_moves): next slot, same rules as a clock move"""
        if mech not in self.event_moves or mech not in self.active:
            return None
        self._event_n[mech] += 1
        e = self._apply(mech, self.active[mech])
        self._last_move[mech] = time.time()
        self._slot_next.pop(mech, None)
        return e

    def ips_alias(self, P, slot):
        """(wired, wifi) alias of a slot, as a key-holding member computes it"""
        lo, n = IPS_RANGES["wired"]
        w = ip_alias(self._ips_key, "wired", P, slot, NET3, lo, n)
        lo, n = IPS_RANGES["wifi"]
        return w, ip_alias(self._ips_key, "wifi", P, slot, "192.168.13", lo, n)

    def _ips_move(self, a, t0):
        ch = self._chain("ip_shuffle")
        P = period(a)
        slot = self._slot("ip_shuffle", P)
        new, new_w = self.ips_alias(P, slot)
        cur = self.param.get("ip_shuffle"), self.param.get("ip_shuffle_wifi")
        moved = cur != (new, new_w)
        if moved:
            old2 = self._ips_prev                       # the alias before the previous one: its sessions end here
            ns(CC, f"ip addr add {new}/24 dev {self.cc_dev}", check=False)
            if HARNESS_V3:
                ns(CC, f"ip addr add {new_w}/24 dev {CC_WIFI_DEV}", check=False)
                # C2 downlink: mavlink-routerd sends from unconnected sockets bound to 0.0.0.0, so the source
                # address follows the route; the GCS's MAVProxy (udpin) replies to the latest source
                ns(CC, f"ip route replace {GCS_WIFI_IP}/32 dev {CC_WIFI_DEV} src {new_w}", check=False)
            if old2:
                for addr, dev in ((old2[0], self.cc_dev), (old2[1], CC_WIFI_DEV)):
                    if addr and addr not in (new, new_w) and addr not in cur:
                        ns(CC, f"ip addr del {addr}/24 dev {dev}", check=False)
            self._ips_prev = cur if cur[0] else None
            self._ips_prev_open_until = time.time() + IPS_OVERLAP_S
            self._ips_move_rules(ch)                     # previous alias open (overlap)
            self.param["ip_shuffle"], self.param["ip_shuffle_wifi"] = new, new_w
        self.param["ip_shuffle_period"] = P             # told to the members (control channel)
        self._slot_next["ip_shuffle"] = (slot + 1) * P
        return self._rec("ip_shuffle", "move" if moved else "hold", mode="move", service_ip=new, wifi_service_ip=new_w, slot=slot,
                         period_s=P, overlap_prev=self._ips_prev, overlap_s=IPS_OVERLAP_S,
                         apply_s=round(time.time() - t0, 3))

    def _ips_expire(self):
        if self._ips_prev and self._ips_prev_open_until and time.time() >= self._ips_prev_open_until:
            self._ips_prev_open_until = 0.0
            if "ip_shuffle" in self.active:
                self._ips_move_rules(self._chain("ip_shuffle"), closed=self._ips_prev)
                self._rec("ip_shuffle", "overlap_end", closed=self._ips_prev)

    def _expire_overlap(self):
        now = time.time()
        for mech, t_exp in list(self._hop_prev.items()):
            if now >= t_exp:
                self._hop_prev.pop(mech)
                if mech == "mav_port_hop":
                    self._pool_overlap_end()
                if mech in self.active and self.param.get(mech):
                    self._hop_rules(mech, MAV if mech == "mav_port_hop" else WEB, [self.param[mech]])
                    self._rec(mech, "overlap_end", port=self.param[mech])

    def _allow_rules(self, ch, tail):
        for a in ALLOW:
            ns(CC, f"iptables -A {ch} -s {a} {tail} -j RETURN")

    # ------------------------------------------------------------------ decoy pool (decoy_mode="pool")
    # the listener's own port answers nobody directly
    _POOL_CLOSED = (f"! -i lo -p tcp --dport {DECOY} -m conntrack --ctstate NEW --ctorigdstport {DECOY} "
                    f"-j REJECT --reject-with tcp-reset")

    def _pool_real_ports(self):
        return {p for p in (self.param.get("mav_port_hop"), self.param.get("web_port_hop"),
                            self._pool.get("next_retired"), MAV, WEB, DECOY) if p}

    def start_decoy_pool(self):
        """Copy the decoy into the CC, record the real autopilot once per container, start the listener.
        Takes several seconds the first time: the closed loop calls it before the attack starts."""
        if self.decoy_mode != "pool" or self.im.state.get("decoy"):
            return
        here = Path(__file__).resolve().parent
        sh(f"docker cp {here / 'mavlink_decoy_twin.py'} {CC}:/tmp/mavlink_decoy_twin.py", check=True)
        sh(f"docker exec {CC} sh -c 'test -s {DECOY_SNAPSHOT} || "
           f"python3 /tmp/mavlink_decoy_twin.py --capture {DECOY_SNAPSHOT}'", check=True)
        flag = " --log-connects" if HARNESS_V3 else ""
        sh(f"docker exec -d {CC} python3 /tmp/mavlink_decoy_twin.py --port {DECOY} --snapshot {DECOY_SNAPSHOT}{flag}",
           check=True)
        time.sleep(1.0)
        self.im.state["decoy"] = True

    def _pool_rules(self):
        """All decoy ports lead to the decoy.  The published port does so for everyone once the real service hops
        (members know the key), for non-members otherwise.  The listener's own port is refused."""
        to_decoy = "-j REDIRECT --to-ports " + str(DECOY)
        ports = [p for p in dict.fromkeys(self._pool["ports"] + self._pool["leaving"])
                 if p not in self._pool_real_ports()]
        nat = [f"! -i lo -p tcp --dport {p} {to_decoy}" for p in ports]
        if "mav_port_hop" not in self.param:
            nat += [f"-s {src} -j RETURN" for src in ALLOW]
        nat += [f"! -i lo -p tcp --dport {MAV} {to_decoy}"]
        self._swap("mav_decoy", {"nat": nat, "filter": [self._POOL_CLOSED]})
        self.param["mav_decoy"] = list(ports)

    def _pool_choose(self):
        """Ports of the current slot; the retired real port counts as one of the n decoys."""
        p = self._pool
        keep = [p["retired"]] if p["retired"] and p["n"] else []
        p["ports"] = keep + decoy_ports(self._pool_key, p["slot"], max(0, p["n"] - len(keep)),
                                        taken=self._pool_real_ports() | set(keep))

    def _pool_set(self, n, t0):
        """n decoys from now on, on the ports of the current slot"""
        self.start_decoy_pool()
        self._pool.update(n=n, since=time.time())
        self._pool_choose()
        self._pool_rules()
        return self._rec("mav_decoy", "set", mode="pool", n=n, ports=list(self._pool["ports"]),
                         apply_s=round(time.time() - t0, 3))

    def _swap_port(self, mech, prev):
        """hop_target "decoy": the decoy port the MAVLink service takes over at this move, else None"""
        if (mech != "mav_port_hop" or self.hop_target != "decoy" or self.decoy_mode != "pool" or not prev
                or "mav_decoy" not in self.active or not self._pool["ports"]):
            return None
        return self._pool["ports"][self._event_n.get(mech, int(time.time())) % len(self._pool["ports"])]

    def _pool_move(self, retired, swapped=None):
        """The real port has moved: a new decoy set.  The old set stays for the hop overlap, as the old real port
        does, so the attacker sees all endpoints change together."""
        if self.decoy_mode != "pool" or "mav_decoy" not in self.active:
            return
        p = self._pool
        if swapped and p["n"] == decoy_count(self.active["mav_decoy"]):
            p.update(ports=[q for q in p["ports"] if q != swapped], leaving=[], next_retired=retired, swapped=True)
            self._pool_rules()
            self._rec("mav_decoy", "swap", mode="pool", service_port=swapped, decoy_port=retired)
            return
        p["leaving"], p["retired"] = (p["ports"] if retired else []), None
        p["slot"] += 1
        p["n"] = decoy_count(self.active["mav_decoy"])
        p["since"] = time.time()
        p["next_retired"] = retired                    # still leads to the real service until the overlap ends
        self._pool_choose()
        self._pool_rules()
        self._rec("mav_decoy", "move", mode="pool", n=p["n"], ports=list(p["ports"]))

    def _pool_overlap_end(self):
        """The old real port no longer leads to the real service: it becomes a decoy, the old decoys go"""
        if self.decoy_mode != "pool" or "mav_decoy" not in self.active:
            return
        p = self._pool
        p["leaving"], p["retired"] = [], p.pop("next_retired", None)
        if p.pop("swapped", False) and p["retired"]:
            p["ports"].append(p["retired"])
        else:
            self._pool_choose()
        self._pool_rules()
        self._rec("mav_decoy", "retired_port_is_decoy", mode="pool", port=p["retired"], ports=list(p["ports"]))

    def _pool_step(self, a):
        """More decoys at once; fewer at the next port move or after DECOY_HOLD_S."""
        n, p = decoy_count(a), self._pool
        if "mav_decoy" not in self.active:
            if n:
                self._apply("mav_decoy", a)
                self.active["mav_decoy"] = a
            return
        if n > p["n"] or (n < p["n"] and time.time() - p["since"] >= DECOY_HOLD_S):
            if n == 0:
                self._revert("mav_decoy")
                self.active.pop("mav_decoy")
                return
            self._apply("mav_decoy", a)
        self.active["mav_decoy"] = a

    # ------------------------------------------------------------------ mechanisms: (re)apply
    def _apply(self, mech, a):
        ch = self._chain(mech)
        t0 = time.time()
        if mech == "ip_shuffle" and self.ips_mode == "move":
            return self._ips_move(a, t0)
        if mech == "ip_shuffle" and self.ips_mode == "block":
            self._flush(mech)
            self._ips_block_rules(ch)
            self.param[mech] = "block"
            return self._rec(mech, "set", mode="block", apply_s=round(time.time() - t0, 3))
        if mech == "ip_shuffle":
            old = self.param.get(mech)
            new = f"{NET3}.{random.choice([x for x in range(100, 200) if f'{NET3}.{x}' != old])}"
            ns(CC, f"ip addr add {new}/24 dev {self.cc_dev}")
            # match the ORIGINAL destination: REDIRECT (port hop) rewrites the destination to the primary address
            rej = lambda dst: (f"-m conntrack --ctorigdst {dst} -p tcp -m multiport --dports {SERVICES},{DECOY} "  # noqa: E731
                               f"-j REJECT --reject-with tcp-reset")
            filt = [f"-s {a} -j RETURN" for a in ALLOW] + [rej(CC_IP)]
            extra = {}
            if HARNESS_V3:
                # the Wi-Fi segment too: the CC's Wi-Fi address stops serving non-members, the services move to a
                # new Wi-Fi alias (members are allow-listed above and keep the published address)
                old_w = self.param.get("ip_shuffle_wifi")
                new_w = f"192.168.13.{random.choice([x for x in range(150, 200) if f'192.168.13.{x}' != old_w])}"
                ns(CC, f"ip addr add {new_w}/24 dev {CC_WIFI_DEV}", check=False)
                filt.append(rej(CC_WIFI_IP))
            self._swap(mech, {"filter": filt})              # one transaction: no window with the address open
            if HARNESS_V3:
                if old_w:
                    ns(CC, f"ip addr del {old_w}/24 dev {CC_WIFI_DEV}", check=False)
                self.param["ip_shuffle_wifi"] = new_w
                extra = {"wifi_service_ip": new_w}
            if old:
                ns(CC, f"ip addr del {old}/24 dev {self.cc_dev}", check=False)
            self.param[mech] = new
            return self._rec(mech, "move", service_ip=new, apply_s=round(time.time() - t0, 3), **extra)
        if mech in ("mav_port_hop", "web_port_hop") and HOP_SCHEDULE:
            # member-synchronised hopping (2026-12-17): the port of slot floor(t / P) is derived from a key shared
            # with the legitimate members (hop_port); members that know the key and the current period P compute it
            # themselves.  The previous slot's port stays mapped for HOP_OVERLAP_S (clock skew, connects in flight).
            # NEW connections that dialled the real port directly are refused; established sessions are kept.
            real = MAV if mech == "mav_port_hop" else WEB
            P = period(a)
            slot = self._slot(mech, P)
            prev = self.param.get(mech)
            swapped = self._swap_port(mech, prev)
            port = swapped or hop_port(HOP_KEY, mech, P, slot)
            self._hop_rules(mech, real, [port] + ([prev] if prev and prev != port else []))
            if prev and prev != port:
                self._hop_prev[mech] = time.time() + HOP_OVERLAP_S
            self.param[mech] = port
            self.param[mech + "_period"] = P             # told to the members (control channel)
            if mech == "mav_port_hop" and prev != port:
                self._pool_move(retired=prev, swapped=swapped)
            self._slot_next[mech] = (slot + 1) * P       # moves on the slot boundaries members compute
            return self._rec(mech, "move", port=port, slot=slot, period_s=P, overlap_prev=prev,
                             apply_s=round(time.time() - t0, 3))
        if mech in ("mav_port_hop", "web_port_hop"):
            real = MAV if mech == "mav_port_hop" else WEB
            port = random.randrange(20000, 60000)
            # only NEW connections are refused on the old port: sessions opened before the move keep working
            self._swap(mech, {"nat": [f"-p tcp --dport {port} -j REDIRECT --to-ports {real}"],
                              "filter": [f"! -i lo -p tcp --dport {real} -m conntrack --ctstate NEW "
                                         f"! --ctorigdstport {port} -j REJECT --reject-with tcp-reset"]})
            self.param[mech] = port
            return self._rec(mech, "move", port=port, apply_s=round(time.time() - t0, 3))
        if mech == "mav_decoy" and self.decoy_mode == "pool":
            return self._pool_set(decoy_count(a), t0)
        if mech == "mav_decoy":
            def start():
                if not self.param.get(mech):
                    self.im._start_decoy()
                    self.im.state["decoy"] = True
                # legitimate members (GCS on the wired and on the Wi-Fi side, FC, SIM) keep the real router
                prob = self.static_intensity == "prob" and a < 0.999
                stat = f"-m statistic --mode random --probability {a:.4f} " if prob else ""
                self._swap(mech, {"nat": [f"-s {src} -j RETURN" for src in ALLOW]
                                  + [f"! -i lo -p tcp --dport {MAV} {stat}-j REDIRECT --to-ports {DECOY}"]})
                self.param[mech] = DECOY
                return self._rec(mech, "move", decoy_port=DECOY, p_redirect=(round(a, 4) if prob else 1.0),
                                 apply_s=round(time.time() - t0, 3))
            if self.async_decoy and not self.param.get(mech):
                # redirect installed once the decoy listens (logged then, with its own time stamp)
                self._decoy_thread = threading.Thread(target=start, daemon=True)
                self._decoy_thread.start()
                return {"t": t0, "mech": mech, "what": "starting"}
            return start()
        if mech == "rate_limit":
            # stronger a -> lower allowed rate (new TCP connections / s and packets / s per source)
            conn = max(1, int(round(10 * (1.5 - a))))
            pps = max(20, int(round(400 * (1.5 - a))))
            self._swap(mech, {"filter": [f"-s {s} -j RETURN" for s in ALLOW] + [
                f"-p tcp --syn -m hashlimit --hashlimit-name tm_conn --hashlimit-mode srcip "
                f"--hashlimit-above {conn}/sec --hashlimit-burst {conn * 2} -j DROP",
                f"-m hashlimit --hashlimit-name tm_pps --hashlimit-mode srcip "
                f"--hashlimit-above {pps}/sec --hashlimit-burst {pps} -j DROP"]})
            self.param[mech] = {"conn_per_s": conn, "pkt_per_s": pps}
            return self._rec(mech, "set", **self.param[mech], apply_s=round(time.time() - t0, 3))
        if mech == "src_quarantine":
            allow = [f"-s {s} -j RETURN" for s in ALLOW]
            out_ex = {QUAR_OUT: []} if HARNESS_V3 else {}
            if self.static_intensity == "prob" and a < 0.999:
                # a non-member NEW connection is dropped with probability a, decided once (connmark); connections
                # that drew "pass" work normally, so there is no egress drop at this level
                self._swap(mech, {"filter": allow + [
                    f"-m conntrack --ctstate NEW -m connmark --mark 0x0/{QMARK_MASK} -m statistic --mode random "
                    f"--probability {a:.4f} -j CONNMARK --set-xmark {QMARK_DROP}/{QMARK_MASK}",
                    f"-m conntrack --ctstate NEW -m connmark --mark 0x0/{QMARK_MASK} "
                    f"-j CONNMARK --set-xmark {QMARK_PASS}/{QMARK_MASK}",
                    f"-m connmark --mark {QMARK_DROP}/{QMARK_MASK} -j DROP"]}, filter_extra=out_ex)
                self.param[mech] = {"p_drop": round(a, 4)}
                return self._rec(mech, "set", p_drop=round(a, 4), apply_s=round(time.time() - t0, 3))
            if HARNESS_V3:                             # both directions: no reply / retransmission to a non-member
                out_ex = {QUAR_OUT: [f"-d {d} -j RETURN" for d in ALLOW] + ["-o lo -j RETURN", "-j DROP"]}
            self._swap(mech, {"filter": allow + ["-j DROP"]}, filter_extra=out_ex)
            self.param[mech] = "allow-list only"
            return self._rec(mech, "set", apply_s=round(time.time() - t0, 3))
        if mech == "fc_stream_div":
            r = self.im.fc_stream_randomize()
            self.param[mech] = r.get("rates")
            return self._rec(mech, "move", **{k: v for k, v in r.items() if k not in ("t", "action")})
        if mech in LINK_BREAKING:
            if self.in_flight:
                return self._rec(mech, "refused", reason="in flight: C2 link loss is a safety event")
            r = self.im.wifi_psk_rotate() if mech == "wifi_psk_rot" else self.im.wifi_channel_hop()
            self.param[mech] = True
            return self._rec(mech, "move", **{k: v for k, v in r.items() if k not in ("t", "action")})
        raise KeyError(mech)

    def _revert(self, mech):
        t0 = time.time()
        if mech == "mav_decoy" and self._decoy_thread is not None:
            self._decoy_thread.join(timeout=30)        # a decoy still starting would re-install its redirect
            self._decoy_thread = None
        self._flush(mech)
        if mech == "ip_shuffle" and self.param.get(mech) and self.param[mech] != "block":
            ns(CC, f"ip addr del {self.param[mech]}/24 dev {self.cc_dev}", check=False)
        if mech == "ip_shuffle" and self.param.get("ip_shuffle_wifi"):
            ns(CC, f"ip addr del {self.param.pop('ip_shuffle_wifi')}/24 dev {CC_WIFI_DEV}", check=False)
        if mech == "ip_shuffle" and self.ips_mode == "move":
            for addr, dev in zip(self._ips_prev or (), (self.cc_dev, CC_WIFI_DEV)):
                if addr:
                    ns(CC, f"ip addr del {addr}/24 dev {dev}", check=False)
            self._ips_prev, self._ips_prev_open_until = None, 0.0
            ns(CC, f"ip route del {GCS_WIFI_IP}/32 dev {CC_WIFI_DEV}", check=False)   # C2 source back to the CC
            self._slot_next.pop(mech, None)
        if mech == "mav_decoy":
            if self.decoy_mode == "pool":              # the listener keeps running, unreachable, for the next use
                self._pool.update(n=0, ports=[], leaving=[], retired=None)
                self._swap(mech, {"filter": [self._POOL_CLOSED]})
            else:
                sh(f"docker exec {CC} pkill -f mavlink_decoy.py", check=False)
                self.im.state["decoy"] = False
        if mech in ("wifi_psk_rot", "wifi_chan_hop"):
            self.im._sync_wifi_state()       # the AP's live values, not this process's memory
        if mech == "wifi_psk_rot" and self.im.state["psk"] != "1234567890":
            self.im.wifi_psk_rotate("1234567890", force=True)
        if mech == "wifi_chan_hop" and self.im.state["channel"] != 6:
            self.im.wifi_channel_hop(6, force=True)
        note = {}
        if mech == "fc_stream_div":
            # no re-randomisation from now on; the last SR0_* rates stay until the SITL reset of the next run
            note = {"note": "last stream rates persist until SITL reset"}
        self.param.pop(mech, None)
        self.param.pop(mech + "_period", None)
        self._hop_prev.pop(mech, None)
        if mech == "mav_port_hop" and self.decoy_mode == "pool" and "mav_decoy" in self.active:
            self._pool_rules()                         # the published port serves the members again
        return self._rec(mech, "off", apply_s=round(time.time() - t0, 3), **note)

    # ------------------------------------------------------------------ control step
    def step(self, a) -> Dict[str, float]:
        """Apply action vector a (len M, values in [0,1]).  Returns the active set {mech: intensity}."""
        now = time.time()
        if self._hop_prev:
            self._expire_overlap()
        if self._ips_prev_open_until:
            self._ips_expire()
        keyed = {"ip_shuffle"} if self.ips_mode == "move" else set()
        if HOP_SCHEDULE:
            keyed |= {"mav_port_hop", "web_port_hop"}
        for mech in APPLY_ORDER:
            ai = float(a[MECHS.index(mech)])
            if mech == "mav_decoy" and self.decoy_mode == "pool":
                self._pool_step(ai)
                continue
            on = mech in self.active
            if (not on and ai > ON) or (on and ai > OFF):
                if mech in STATIC or (mech == "ip_shuffle" and self.ips_mode == "block"):
                    # static mechanisms have nothing to re-randomise: (re)apply only when switched on or when the
                    # intensity changes, and do it at once (the active level is what the policy observes)
                    if not on or abs(ai - self.active[mech]) >= 0.1:
                        if self._apply(mech, ai)["what"] == "refused":
                            continue
                else:
                    # 2026-12-17: a changed intensity takes effect from the last move (before, the next move stayed
                    # one period of the OLD level away: raising ip_shuffle from 0.5 to 1.0 kept a 120 s wait)
                    if on and abs(ai - self.active[mech]) >= 0.1 and mech in self._last_move and mech not in keyed:
                        self.next_move[mech] = min(self.next_move.get(mech, 0), self._last_move[mech] + period(ai))
                    if mech in self.event_moves and on:
                        pass                               # moves come from move_now() only
                    elif not on or now >= self.next_move.get(mech, 0):
                        if self._apply(mech, ai)["what"] == "refused":
                            continue
                        self._last_move[mech] = now
                        self.next_move[mech] = self._slot_next.pop(mech, now + period(ai))
                self.active[mech] = ai
            elif on:
                self._revert(mech)
                self.active.pop(mech)
                self.next_move.pop(mech, None)
        return {m: self.active[m] for m in MECHS if m in self.active}

    def revert_all(self):
        if self._decoy_thread is not None:
            self._decoy_thread.join(timeout=30)
            self._decoy_thread = None
        for mech in list(self.active):
            self._revert(mech)
        self.active.clear()
        # a Wi-Fi rotation left by a process that died before its revert is not in self.active: restore it from the
        # AP's live config (no-op when the AP is at the defaults)
        self.im._sync_wifi_state()
        if self.im.state["psk"] != "1234567890":
            self.im.wifi_psk_rotate("1234567890", force=True)
        if self.im.state["channel"] != 6:
            self.im.wifi_channel_hop(6, force=True)
        for mech in self.chains:
            self._flush(mech)
        ns(CC, f"iptables -F {QUAR_OUT}", check=False)       # harmless when the chain does not exist (v1/v2)
        ns(CC, f"ip route del {GCS_WIFI_IP}/32 dev {CC_WIFI_DEV}", check=False)    # keyed ip_shuffle C2 source
        sh(f"docker exec {CC} pkill -f mavlink_decoy", check=False)      # both decoys
        self.im.state["decoy"] = False
        dev = ns(CC, "ip -o -4 addr show", check=False).stdout
        for line in dev.splitlines():                          # stale alias IPs from an aborted run
            addr = line.split()[3]
            if addr.startswith(NET3 + ".") and addr.split("/")[0] != CC_IP:
                ns(CC, f"ip addr del {addr} dev {line.split()[1]}", check=False)
            if addr.startswith("192.168.13.") and addr.split("/")[0] != CC_WIFI_IP:
                ns(CC, f"ip addr del {addr} dev {line.split()[1]}", check=False)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["apply", "revert_all", "status"])
    ap.add_argument("--a", default="", help="comma separated vector, e.g. 0,1,1,0,0.7,0,0,0,0")
    ap.add_argument("--flight", action="store_true")
    x = ap.parse_args()
    m = MultiMTD(in_flight=x.flight)
    if x.cmd == "apply":
        print(json.dumps(m.step([float(v) for v in x.a.split(",")]), indent=1))
        print(json.dumps(m.log, indent=1, default=str))
    elif x.cmd == "revert_all":
        m.revert_all()
        print("reverted")
    else:
        for t in ("nat", "filter"):
            print(ns(CC, f"iptables -t {t} -S", check=False).stdout)
        print(ns(CC, "ip -o -4 addr show", check=False).stdout)
