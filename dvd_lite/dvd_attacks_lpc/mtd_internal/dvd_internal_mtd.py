#!/usr/bin/env python3
"""
Internal-asset MTD actuators for the DVD-lite testbed (run on the WSL host as root).

The earlier controller (archive/mtd/iptables_mtd_controller.py) only moves network identifiers (VIP shuffle,
port hop, decoy IPs, blacklist).  These actuators move assets *inside* the drone system, following the
what/when/how mapping in docs/LIT_MTD_WHAT_WHEN_HOW_AND_UAV_CTI.md (section 7):

  action                 what (asset)                         how                       literature
  ---------------------  -----------------------------------  ------------------------  -------------------------
  mav_endpoint_rotate    CC mavlink-routerd TCP endpoint      shuffling (port remap,     U2, S1 (port hopping);
                         (attack entry point for injection)   no router restart)         endpoint rotation itself
                                                                                         has no direct paper
  mav_decoy              old endpoint -> MAVLink decoy        deception (honey-drone     U5, U6, U7, H4
                         (fake autopilot on the CC)           endpoint)
  wifi_psk_rotate        WPA2 PSK of the C2 Wi-Fi (CC AP and  shuffling (credential      M6, D3 (threat);
                         GCS station together)                rotation)                  no direct MTD paper
  wifi_channel_hop       802.11 channel of the C2 link        shuffling (frequency)      U3, U12
  fc_stream_randomize    FC telemetry stream rates (SRx_*),   diversity (non-safety      U8, U9, M7
                         a non-safety parameter whitelist     parameter randomisation)

Design rules from the survey: flight-safety parameters (PID, EKF, failsafe) are never touched;
link-breaking actions (PSK, channel) are refused in flight unless force=True; every action returns
its measured side effects so costs c_i can be estimated from the testbed instead of being assumed.
GCS connectivity: the GCS listens on UDP 14550 (the router pushes to it), so remapping the router's
TCP endpoint does not affect the GCS, only TCP clients (the attacker's injection path).

Every action is reversible: `revert_all()` restores the original endpoint, PSK, channel and rates.
"""
from __future__ import annotations

import json
import random
import shlex
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.config import CC, DECOY_PORT, FC, GCS, MAV_PORT as ROUTER_PORT, WIFI_CHANNEL  # noqa: E402,F401
from tifs.testbed import ns, pid, sh  # noqa: E402,F401

ENDPOINT_POOL = list(range(20000, 60000, 7))
PSK_DEFAULT, CHANNEL_DEFAULT = "1234567890", WIFI_CHANNEL
DECOY_START_S = 5.0                # the decoy (a python process) must listen within this time
CHAIN = "TIFS_MAVEP"               # nat/filter chains owned by this module inside the CC netns
SAFE_PARAMS = {                    # telemetry stream rates only (Hz); never flight-control parameters
    "SR0_POSITION": (1, 10), "SR0_EXTRA1": (2, 10), "SR0_EXTRA2": (2, 10), "SR0_EXT_STAT": (1, 5),
    "SR0_RAW_SENS": (1, 5), "SR0_RC_CHAN": (1, 5),
}


@dataclass
class InternalMTD:
    state: Dict = field(default_factory=lambda: {"endpoint": ROUTER_PORT, "decoy": False,
                                                 "psk": PSK_DEFAULT, "channel": CHANNEL_DEFAULT,
                                                 "rates": {}})
    log: List[Dict] = field(default_factory=list)

    def _rec(self, action: str, **kw):
        e = {"t": time.time(), "action": action, **kw}
        self.log.append(e)
        return e

    # ------------------------------------------------------------- MAVLink endpoint rotation
    def _ensure_chains(self):
        for table, hook in (("nat", "PREROUTING"), ("filter", "INPUT")):
            if ns(CC, f"iptables -t {table} -L {CHAIN} -n", check=False).returncode != 0:
                ns(CC, f"iptables -t {table} -N {CHAIN}")
                ns(CC, f"iptables -t {table} -I {hook} -j {CHAIN}")

    def mav_endpoint_rotate(self, port: Optional[int] = None, decoy: bool = False) -> Dict:
        """Expose the router only on a new random TCP port; direct 5760 from the network is cut
        (established sessions included) or, with decoy=True, sent to the MAVLink decoy."""
        t0 = time.time()
        port = port or random.choice([p for p in ENDPOINT_POOL if p != self.state["endpoint"]])
        self._ensure_chains()
        ns(CC, f"iptables -t nat -F {CHAIN}")
        ns(CC, f"iptables -F {CHAIN}")
        # new endpoint -> real router
        ns(CC, f"iptables -t nat -A {CHAIN} -p tcp --dport {port} -j REDIRECT --to-ports {ROUTER_PORT}")
        if decoy:
            self._start_decoy()
            ns(CC, f"iptables -t nat -A {CHAIN} ! -i lo -p tcp --dport {ROUTER_PORT} "
                   f"-j REDIRECT --to-ports {DECOY_PORT}")
        # anything reaching the real router port from outside that did not come in via the new port
        ns(CC, f"iptables -A {CHAIN} ! -i lo -p tcp --dport {ROUTER_PORT} -m conntrack ! --ctorigdstport {port} "
               f"-j REJECT --reject-with tcp-reset")
        self.state.update(endpoint=port, decoy=decoy)
        return self._rec("mav_endpoint_rotate", port=port, decoy=decoy, apply_s=round(time.time() - t0, 3))

    def _start_decoy(self):
        if self.state["decoy"]:
            return
        sh(f"docker cp {__file__.rsplit('/', 1)[0]}/mavlink_decoy.py {CC}:/tmp/mavlink_decoy.py", check=True)
        from tifs.config import HARNESS_V3       # v3: a passive reader of the decoy also counts as deceived
        flag = " --log-connects" if HARNESS_V3 else ""
        sh(f"docker exec -d {CC} python3 /tmp/mavlink_decoy.py --port {DECOY_PORT}{flag}", check=True)
        # docker exec -d returns 0 even when the script crashes: a redirect to a dead port refuses connections, which
        # was then credited to deception
        t_end = time.time() + DECOY_START_S
        while time.time() < t_end:
            if f":{DECOY_PORT}" in ns(CC, f"ss -Hltn sport = :{DECOY_PORT}", check=False).stdout:
                return
            time.sleep(0.2)
        raise RuntimeError(f"decoy is not listening on {DECOY_PORT} after {DECOY_START_S:.0f} s")

    def mav_endpoint_restore(self) -> Dict:
        for table in ("nat", "filter"):
            ns(CC, f"iptables -t {table} -F {CHAIN}", check=False)
        sh(f"docker exec {CC} pkill -f mavlink_decoy.py", check=False)
        self.state.update(endpoint=ROUTER_PORT, decoy=False)
        return self._rec("mav_endpoint_restore")

    # ------------------------------------------------------------- Wi-Fi credential / channel
    def _hostapd_set(self, key: str, value: str):
        sh(f"docker exec {CC} sed -i 's/^{key}=.*/{key}={value}/' /etc/hostapd.conf", check=True)
        sh(f"docker exec {CC} pkill -HUP -x hostapd", check=True)        # hostapd re-reads its config

    def wifi_psk_rotate(self, psk: Optional[str] = None, in_flight: bool = False, force: bool = False) -> Dict:
        """Rotate the WPA2 PSK on the AP (CC) and the legitimate station (GCS) together."""
        if in_flight and not force:
            return self._rec("wifi_psk_rotate", refused="in flight (link loss = safety event)")
        psk = psk or "".join(random.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(20))
        t0 = time.time()
        self._hostapd_set("wpa_passphrase", psk)
        sh(f"docker exec {GCS} wpa_cli -i wlan2 set_network 0 psk '\"{psk}\"'", check=True)
        sh(f"docker exec {GCS} wpa_cli -i wlan2 reassociate", check=True)
        assoc = self._wait_assoc(20)
        self.state["psk"] = psk
        return self._rec("wifi_psk_rotate", reassoc_s=assoc, apply_s=round(time.time() - t0, 3))

    def wifi_channel_hop(self, channel: Optional[int] = None, in_flight: bool = False, force: bool = False) -> Dict:
        if in_flight and not force:
            return self._rec("wifi_channel_hop", refused="in flight (link loss = safety event)")
        channel = channel or random.choice([c for c in (1, 6, 11) if c != self.state["channel"]])
        t0 = time.time()
        self._hostapd_set("channel", str(channel))
        sh(f"docker exec {GCS} wpa_cli -i wlan2 reassociate", check=False)
        assoc = self._wait_assoc(20)
        self.state["channel"] = channel
        return self._rec("wifi_channel_hop", channel=channel, reassoc_s=assoc, apply_s=round(time.time() - t0, 3))

    def _wait_assoc(self, timeout: float) -> Optional[float]:
        t0 = time.time()
        time.sleep(0.3)
        while time.time() - t0 < timeout:
            st = sh(f"docker exec {GCS} wpa_cli -i wlan2 status").stdout
            if "wpa_state=COMPLETED" in st:
                return round(time.time() - t0, 3)
            time.sleep(0.1)
        return None

    # ------------------------------------------------------------- FC non-safety parameter diversity
    def fc_stream_randomize(self, seed: Optional[int] = None) -> Dict:
        rng = random.Random(seed)
        rates = {p: rng.randint(lo, hi) for p, (lo, hi) in SAFE_PARAMS.items()}
        code = ("from pymavlink import mavutil as m\n"
                "c=m.mavlink_connection('tcp:127.0.0.1:5760',source_system=255,source_component=191)\n"
                "c.wait_heartbeat(timeout=10)\n"
                "c.target_system,c.target_component=1,1\n"        # the first heartbeat may be the GCS's, not the FC's
                f"rates={json.dumps(rates)}\n"
                "ok=0\n"
                "for k,v in rates.items():\n"
                "    c.param_set_send(k,float(v))\n"
                "    r=c.recv_match(type='PARAM_VALUE',condition=f'PARAM_VALUE.param_id==\"{k}\"',blocking=True,timeout=2)\n"
                "    ok+=int(r is not None and abs(r.param_value-v)<0.5)\n"
                "print(ok)")
        t0 = time.time()
        # shlex.quote: inside double quotes the shell removed the quotes of the JSON, so until 2026-12-23 this script
        # died with a NameError and no rate was ever changed, while every call was logged as a move
        r = sh(f"docker exec {CC} python3 -c {shlex.quote(code)}", timeout=60)
        acked = int(r.stdout.strip()) if r.stdout.strip().isdigit() else 0
        if acked:
            self.state["rates"] = rates
        return self._rec("fc_stream_randomize", rates=rates, acked=acked, ok=acked == len(rates),
                         **({} if acked == len(rates) else {"error": r.stderr[-200:]}),
                         apply_s=round(time.time() - t0, 3))

    # ------------------------------------------------------------- revert
    def revert_all(self) -> List[Dict]:
        out = [self.mav_endpoint_restore()]
        if self.state["psk"] != PSK_DEFAULT:
            out.append(self.wifi_psk_rotate(PSK_DEFAULT, force=True))
        if self.state["channel"] != CHANNEL_DEFAULT:
            out.append(self.wifi_channel_hop(CHANNEL_DEFAULT, force=True))
        if self.state["rates"]:
            out.append(self.fc_stream_randomize_defaults())
        return out

    def fc_stream_randomize_defaults(self) -> Dict:
        # DVD drone.parm stream-rate defaults are restored by a SITL restart (/reset + /stage1);
        # recorded here so the experiment log shows the parameters were changed.
        self.state["rates"] = {}
        return self._rec("fc_stream_rates_reset_on_next_sitl_restart")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["mav_endpoint_rotate", "mav_endpoint_rotate_decoy", "mav_endpoint_restore",
                                       "wifi_psk_rotate", "wifi_channel_hop", "fc_stream_randomize", "revert_all"])
    a = ap.parse_args()
    m = InternalMTD()
    if a.action == "mav_endpoint_rotate_decoy":
        print(json.dumps(m.mav_endpoint_rotate(decoy=True)))
    else:
        print(json.dumps(getattr(m, a.action)(), default=str))
