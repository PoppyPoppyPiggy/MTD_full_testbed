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
import random
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from dvd_internal_mtd import CHANNEL_DEFAULT, PSK_DEFAULT, InternalMTD  # noqa: E402
from tifs.config import ALLOW_LIST as ALLOW, CC, CC_IP, DECOY_PORT as DECOY, MAV_PORT as MAV  # noqa: E402
from tifs.config import MECHS, WEB_PORT as WEB, WIFI_MECHS as LINK_BREAKING, move_period_s as period  # noqa: E402
from tifs.testbed import ns, sh  # noqa: E402

from tifs.config import CC_WIFI_IP, HARNESS_V3, NET3, SSH_PORT  # noqa: E402
from tifs.hop import HOP_KEY, HOP_OVERLAP_S, HOP_SCHEDULE, hop_port  # noqa: E402

CC_WIFI_DEV = "wlan1"                               # hostapd interface of the CC (infra: start.sh --wifi)

M = len(MECHS)
ON, OFF = 0.45, 0.3                                 # thresholds on a_i (policy levels: 0, 0.5, 0.75, 1.0)
SERVICES = f"{MAV},{WEB},554,8554" + (f",{SSH_PORT}" if HARNESS_V3 else "")
# application order within one control step: the broad, cheap mechanisms first (in force within ~0.3 s), the decoy
# (process start) last; the order only matters when several mechanisms are switched on in the same step
APPLY_ORDER = ["src_quarantine", "rate_limit", "ip_shuffle", "mav_port_hop", "web_port_hop", "mav_decoy",
               "fc_stream_div", "wifi_psk_rot", "wifi_chan_hop"]
RETRY_S = 10.0                                      # a mechanism that failed to start is tried again after this time
QUAR_OUT = "TM_SRC_QUAR_OUT"                        # v3: quarantine also drops CC -> non-member traffic
STATIC = {"rate_limit", "src_quarantine", "mav_decoy"}     # intensity = strictness, not a move period
CHAINS = {"ip_shuffle": ("filter",), "mav_port_hop": ("nat", "filter"), "mav_decoy": ("nat",),
          "web_port_hop": ("nat", "filter"), "rate_limit": ("filter",), "src_quarantine": ("filter",)}


class MultiMTD:
    def __init__(self, in_flight: bool = False, log_path: Optional[Path] = None, async_decoy: bool = False):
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
        self._retry_at: Dict[str, float] = {}         # mechanism that failed to start -> time of the next try
        self._decoy_failed = False                    # set by the asynchronous decoy start
        self._chains()

    # ------------------------------------------------------------------ plumbing
    def _chain(self, mech):
        return "TM_" + mech.upper()[:12]

    def _chains(self):
        hooks = {"nat": "PREROUTING", "filter": "INPUT"}
        for mech, tables in CHAINS.items():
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
        for t in CHAINS.get(mech, ()):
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

    def _hop_rules(self, mech, real, ports):
        ch = self._chain(mech)
        self._flush(mech)
        for p in ports:
            ns(CC, f"iptables -t nat -A {ch} -p tcp --dport {p} -j REDIRECT --to-ports {real}")
        ns(CC, f"iptables -A {ch} ! -i lo -p tcp --dport {real} -m conntrack --ctstate NEW "
               f"--ctorigdstport {real} -j REJECT --reject-with tcp-reset")

    def _expire_overlap(self):
        now = time.time()
        for mech, t_exp in list(self._hop_prev.items()):
            if now >= t_exp:
                self._hop_prev.pop(mech)
                if mech in self.active and self.param.get(mech):
                    self._hop_rules(mech, MAV if mech == "mav_port_hop" else WEB, [self.param[mech]])
                    self._rec(mech, "overlap_end", port=self.param[mech])

    def _allow_rules(self, ch, tail):
        for a in ALLOW:
            ns(CC, f"iptables -A {ch} -s {a} {tail} -j RETURN")

    # ------------------------------------------------------------------ mechanisms: (re)apply
    def _apply(self, mech, a):
        ch = self._chain(mech)
        t0 = time.time()
        if mech == "ip_shuffle":
            old = self.param.get(mech)
            new = f"{NET3}.{random.choice([x for x in range(100, 200) if f'{NET3}.{x}' != old])}"
            ns(CC, f"ip addr add {new}/24 dev {self.cc_dev}")
            self._flush(mech)
            # match the ORIGINAL destination: REDIRECT (port hop) rewrites the destination to the primary address
            self._allow_rules(ch, "")
            ns(CC, f"iptables -A {ch} -m conntrack --ctorigdst {CC_IP} -p tcp -m multiport --dports {SERVICES},{DECOY} "
                   f"-j REJECT --reject-with tcp-reset")
            extra = {}
            if HARNESS_V3:
                # the Wi-Fi segment too: the CC's Wi-Fi address stops serving non-members, the services move to a
                # new Wi-Fi alias (members are allow-listed above and keep the published address)
                old_w = self.param.get("ip_shuffle_wifi")
                new_w = f"192.168.13.{random.choice([x for x in range(150, 200) if f'192.168.13.{x}' != old_w])}"
                ns(CC, f"ip addr add {new_w}/24 dev {CC_WIFI_DEV}", check=False)
                ns(CC, f"iptables -A {ch} -m conntrack --ctorigdst {CC_WIFI_IP} -p tcp -m multiport "
                       f"--dports {SERVICES},{DECOY} -j REJECT --reject-with tcp-reset")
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
            slot = int(time.time() // P)
            port = hop_port(HOP_KEY, mech, P, slot)
            prev = self.param.get(mech)
            self._hop_rules(mech, real, [port] + ([prev] if prev and prev != port else []))
            if prev and prev != port:
                self._hop_prev[mech] = time.time() + HOP_OVERLAP_S
            self.param[mech] = port
            self.param[mech + "_period"] = P             # told to the members (control channel)
            self._slot_next[mech] = (slot + 1) * P       # moves on the slot boundaries members compute
            return self._rec(mech, "move", port=port, slot=slot, period_s=P, overlap_prev=prev,
                             apply_s=round(time.time() - t0, 3))
        if mech in ("mav_port_hop", "web_port_hop"):
            real = MAV if mech == "mav_port_hop" else WEB
            port = random.randrange(20000, 60000)
            self._flush(mech)
            ns(CC, f"iptables -t nat -A {ch} -p tcp --dport {port} -j REDIRECT --to-ports {real}")
            # only NEW connections are refused on the old port: sessions opened before the move keep working
            ns(CC, f"iptables -A {ch} ! -i lo -p tcp --dport {real} -m conntrack --ctstate NEW "
                   f"! --ctorigdstport {port} -j REJECT --reject-with tcp-reset")
            self.param[mech] = port
            return self._rec(mech, "move", port=port, apply_s=round(time.time() - t0, 3))
        if mech == "mav_decoy":
            def start():
                if not self.param.get(mech):
                    try:
                        self.im._start_decoy()
                    except Exception as e:  # noqa: BLE001   recorded; no redirect is installed to a dead port
                        self._decoy_failed = True
                        return self._rec(mech, "failed", error=repr(e)[:200])
                    self.im.state["decoy"] = True
                self._flush(mech)
                # legitimate members (GCS on the wired and on the Wi-Fi side, FC, SIM) keep the real router
                for src in ALLOW:
                    ns(CC, f"iptables -t nat -A {ch} -s {src} -j RETURN")
                ns(CC, f"iptables -t nat -A {ch} ! -i lo -p tcp --dport {MAV} -j REDIRECT --to-ports {DECOY}")
                self.param[mech] = DECOY
                return self._rec(mech, "move", decoy_port=DECOY, apply_s=round(time.time() - t0, 3))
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
            self._flush(mech)
            self._allow_rules(ch, "")
            ns(CC, f"iptables -A {ch} -p tcp --syn -m hashlimit --hashlimit-name tm_conn --hashlimit-mode srcip "
                   f"--hashlimit-above {conn}/sec --hashlimit-burst {conn * 2} -j DROP")
            ns(CC, f"iptables -A {ch} -m hashlimit --hashlimit-name tm_pps --hashlimit-mode srcip "
                   f"--hashlimit-above {pps}/sec --hashlimit-burst {pps} -j DROP")
            self.param[mech] = {"conn_per_s": conn, "pkt_per_s": pps}
            return self._rec(mech, "set", **self.param[mech], apply_s=round(time.time() - t0, 3))
        if mech == "src_quarantine":
            self._flush(mech)
            self._allow_rules(ch, "")
            ns(CC, f"iptables -A {ch} -j DROP")
            if HARNESS_V3:                             # both directions: no reply / retransmission to a non-member
                for d in ALLOW:
                    ns(CC, f"iptables -A {QUAR_OUT} -d {d} -j RETURN")
                ns(CC, f"iptables -A {QUAR_OUT} -o lo -j RETURN")
                ns(CC, f"iptables -A {QUAR_OUT} -j DROP")
            self.param[mech] = "allow-list only"
            return self._rec(mech, "set", apply_s=round(time.time() - t0, 3))
        if mech == "fc_stream_div":
            r = self.im.fc_stream_randomize()
            if r.get("ok") is False:
                return self._rec(mech, "failed", acked=r.get("acked"), error=r.get("error"))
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
        if mech == "ip_shuffle" and self.param.get(mech):
            ns(CC, f"ip addr del {self.param[mech]}/24 dev {self.cc_dev}", check=False)
        if mech == "ip_shuffle" and self.param.get("ip_shuffle_wifi"):
            ns(CC, f"ip addr del {self.param.pop('ip_shuffle_wifi')}/24 dev {CC_WIFI_DEV}", check=False)
        if mech == "mav_decoy":
            sh(f"docker exec {CC} pkill -f mavlink_decoy.py", check=False)
            self.im.state["decoy"] = False
        if mech == "wifi_psk_rot" and self.im.state["psk"] != PSK_DEFAULT:
            self.im.wifi_psk_rotate(PSK_DEFAULT, force=True)
        if mech == "wifi_chan_hop" and self.im.state["channel"] != CHANNEL_DEFAULT:
            self.im.wifi_channel_hop(CHANNEL_DEFAULT, force=True)
        note = {}
        if mech == "fc_stream_div":
            # no re-randomisation from now on; the last SR0_* rates stay until the SITL reset of the next run
            note = {"note": "last stream rates persist until SITL reset"}
        self.param.pop(mech, None)
        self.param.pop(mech + "_period", None)
        self._hop_prev.pop(mech, None)
        return self._rec(mech, "off", apply_s=round(time.time() - t0, 3), **note)

    # ------------------------------------------------------------------ control step
    def step(self, a) -> Dict[str, float]:
        """Apply action vector a (len M, values in [0,1]).  Returns the active set {mech: intensity}: only
        mechanisms that are in force (or, for the asynchronous decoy, starting).  A mechanism that is refused or
        fails to start is not in it, so neither the policy's observation nor the log claims it as active."""
        now = time.time()
        if self._decoy_failed:
            self._decoy_failed = False
            self.active.pop("mav_decoy", None)
            self._retry_at["mav_decoy"] = now + RETRY_S
        if self._hop_prev:
            self._expire_overlap()
        for mech in APPLY_ORDER:
            ai = float(a[MECHS.index(mech)])
            on = mech in self.active
            if not on and now < self._retry_at.get(mech, 0):
                continue
            if (not on and ai > ON) or (on and ai > OFF):
                if mech in STATIC:
                    # static mechanisms have nothing to re-randomise: (re)apply only when switched on or when the
                    # intensity changes, and do it at once (the active level is what the policy observes)
                    if not on or abs(ai - self.active[mech]) >= 0.1:
                        if not self._in_force(mech, self._apply(mech, ai), now):
                            continue
                else:
                    # 2026-12-17: a changed intensity takes effect from the last move (before, the next move stayed
                    # one period of the OLD level away: raising ip_shuffle from 0.5 to 1.0 kept a 120 s wait)
                    if on and abs(ai - self.active[mech]) >= 0.1 and mech in self._last_move and \
                            not (HOP_SCHEDULE and mech in ("mav_port_hop", "web_port_hop")):
                        self.next_move[mech] = min(self.next_move.get(mech, 0), self._last_move[mech] + period(ai))
                    if not on or now >= self.next_move.get(mech, 0):
                        if not self._in_force(mech, self._apply(mech, ai), now):
                            continue
                        self._last_move[mech] = now
                        self.next_move[mech] = self._slot_next.pop(mech, now + period(ai))
                self.active[mech] = ai
            elif on:
                self._revert(mech)
                self.active.pop(mech)
                self.next_move.pop(mech, None)
        return {m: self.active[m] for m in MECHS if m in self.active}

    def _in_force(self, mech, rec, now) -> bool:
        if rec["what"] == "failed":
            if mech == "mav_decoy":                  # another mechanism's failure must not hide the decoy's
                self._decoy_failed = False
            self._retry_at[mech] = now + RETRY_S
            if mech in self.active:                  # a later move failed: the setting of the last move stays
                self.next_move[mech] = now + RETRY_S
            return False
        return rec["what"] != "refused"

    def _restore_wifi(self):
        """Reset PSK and channel to the defaults if hostapd's file says otherwise.  A new MultiMTD object does not
        know what an earlier, crashed measurement left behind, and the attacker always joins with the default PSK."""
        conf = sh(f"docker exec {CC} grep -E '^(wpa_passphrase|channel)=' /etc/hostapd.conf", check=False).stdout
        now = dict(ln.split("=", 1) for ln in conf.split() if "=" in ln)
        if now.get("wpa_passphrase", PSK_DEFAULT) != PSK_DEFAULT:
            self.im.wifi_psk_rotate(PSK_DEFAULT, force=True)
            self._rec("wifi_psk_rot", "restored")
        if now.get("channel", str(CHANNEL_DEFAULT)) != str(CHANNEL_DEFAULT):
            self.im.wifi_channel_hop(CHANNEL_DEFAULT, force=True)
            self._rec("wifi_chan_hop", "restored")

    def revert_all(self):
        if self._decoy_thread is not None:
            self._decoy_thread.join(timeout=30)
            self._decoy_thread = None
        for mech in list(self.active):
            self._revert(mech)
        self.active.clear()
        self._retry_at.clear()
        self._decoy_failed = False
        self._restore_wifi()
        for mech in CHAINS:
            self._flush(mech)
        ns(CC, f"iptables -F {QUAR_OUT}", check=False)       # harmless when the chain does not exist (v1/v2)
        sh(f"docker exec {CC} pkill -f mavlink_decoy.py", check=False)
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
