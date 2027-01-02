#!/usr/bin/env python3
"""MTD for an attacker who is already inside: end open connections, give the vehicle its mission back, change the Wi-Fi key
in flight.  (multi_mtd.py moves what an attacker has to find; these act after it was found.  EVAL_CRITERIA 47b.)

  mav_session_reset  every open MAVLink TCP connection through the router is cut; who wants in must connect again, at the
                     present port and address.  A move lets the old port live for HOP_OVERLAP_S: a reset asked for in that
                     time waits for its end, or the attacker walks back in through the old port.
  mission_refresh    mission_restore.py inside the companion computer
  wifi_key_rot       hostapd takes the new key beside the old one, the members change over one by one, then the old key is
                     removed: stations that still use it are disconnected.  The AP never restarts.
                     Stops a stolen key.  Does not stop an attacker on a member device: it gets the new key too.
The flight link (mavlink-routerd to the ground station, UDP) is not touched by the session reset.
"""
import json
import secrets
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from tifs.config import CC, GCS, MAV_PORT  # noqa: E402
from tifs.hop import HOP_OVERLAP_S  # noqa: E402
from tifs.testbed import ns, sh  # noqa: E402

CHAIN, MASK = "TM_SESSION", 0xFF0000            # connmark bits of our own (src_quarantine uses 0x300)
PSK_FILE, KEPT = "/etc/hostapd.wpa_psk", "/tmp/kept_mission.json"
MEMBERS = ((GCS, "wlan2"),)


def session_rules(epoch, port=MAV_PORT, skip="! -i lo"):
    """every new connection carries the number of the reset it was opened after; older ones are refused"""
    m = f"0x{epoch << 16:x}/0x{MASK:x}"
    return (f"*mangle\n-F {CHAIN}\n-A {CHAIN} {skip} -p tcp -m conntrack --ctstate NEW -j CONNMARK --set-xmark {m}\nCOMMIT\n"
            f"*filter\n-F {CHAIN}\n-A {CHAIN} {skip} -p tcp --dport {port} -m conntrack --ctstate ESTABLISHED "
            f"-m connmark ! --mark {m} -j REJECT --reject-with tcp-reset\nCOMMIT")


class SessionReset:
    def __init__(self, run=lambda cmd, check=True: ns(CC, cmd, check=check), port=MAV_PORT, skip="! -i lo"):
        self.run, self.port, self.skip, self.epoch, self.wait_until = run, port, skip, 0, None
        for table, hook in (("mangle", "PREROUTING"), ("filter", "INPUT")):
            if run(f"iptables -t {table} -L {CHAIN} -n", check=False).returncode:
                run(f"iptables -t {table} -N {CHAIN}")
                run(f"iptables -t {table} -I {hook} -j {CHAIN}")
        self._apply()                                  # connections from now on are numbered; older ones carry 0

    def _apply(self):
        self.run(f"iptables-restore --noflush <<'TIFS_RULES'\n{session_rules(self.epoch, self.port, self.skip)}\nTIFS_RULES")

    def reset(self, last_move=None, now=None):
        """cut now, or at the end of a running move's overlap"""
        now = time.time() if now is None else now
        self.wait_until = max(now, (last_move or 0) + HOP_OVERLAP_S)
        return self.due(now)

    def due(self, now=None):
        """call once a second"""
        now = time.time() if now is None else now
        if self.wait_until is None or now < self.wait_until:
            return None
        self.wait_until, self.epoch = None, self.epoch % 255 + 1
        self._apply()
        return {"t": now, "mech": "mav_session_reset", "what": "move", "epoch": self.epoch}

    def revert(self):
        for table, hook in (("mangle", "PREROUTING"), ("filter", "INPUT")):
            for c in (f"-D {hook} -j {CHAIN}", f"-F {CHAIN}", f"-X {CHAIN}"):
                self.run(f"iptables -t {table} {c}", check=False)


class MissionRefresh:
    def __init__(self):
        sh(f"docker cp {Path(__file__).with_name('mission_restore.py')} {CC}:/tmp/mission_restore.py", check=True)

    def _run(self, cmd):
        r = sh(f"docker exec {CC} python3 /tmp/mission_restore.py {cmd} {KEPT}", timeout=60)
        if r.returncode:
            return {"error": (r.stderr or r.stdout).strip()[-200:]}
        return json.loads(r.stdout.strip().splitlines()[-1])

    def save(self):
        """before the flight and before any attack"""
        return self._run("save")

    def refresh(self):
        return {"t": time.time(), "mech": "mission_refresh", "what": "move", **self._run("restore")}


class WifiKeyRotation:
    def __init__(self, run=sh):
        self.run, self.key = run, None

    def _keys(self, keys):
        text = "".join(f"00:00:00:00:00:00 {k}\\n" for k in keys)
        self.run(f"docker exec {CC} sh -c \"umask 077; printf '{text}' > {PSK_FILE}\"", check=True)

    def _reload(self):
        r = self.run(f"docker exec {CC} hostapd_cli reload_wpa_psk", check=True)
        if "OK" not in r.stdout:
            raise RuntimeError(f"hostapd refused reload_wpa_psk: {r.stdout.strip()[-200:]}")

    def prepare(self, key="1234567890"):
        """on the ground: the AP reads its keys from a file instead of one fixed line (one restart of its config)"""
        self.key = key
        self._keys([key])
        self.run(f"docker exec {CC} sh -c \"grep -q '^wpa_psk_file=' /etc/hostapd.conf || "
                 f"sed -i 's#^wpa_passphrase=.*#wpa_psk_file={PSK_FILE}#' /etc/hostapd.conf\"", check=True)
        self.run(f"docker exec {CC} pkill -HUP -x hostapd", check=True)

    def _associated(self, member, dev, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if "wpa_state=COMPLETED" in self.run(f"docker exec {member} wpa_cli -i {dev} status").stdout:
                return True
            time.sleep(.05)
        return False

    def restore(self, key="1234567890"):
        """after the run: back to one fixed key, as the harness expects it"""
        self.run(f"docker exec {CC} sed -i 's#^wpa_psk_file=.*#wpa_passphrase={key}#' /etc/hostapd.conf", check=True)
        self.run(f"docker exec {CC} pkill -HUP -x hostapd", check=True)
        for member, dev in MEMBERS:
            self.run(f"docker exec {member} wpa_cli -i {dev} set_network 0 psk '\"{key}\"'", check=True)
            self.run(f"docker exec {member} wpa_cli -i {dev} reassociate", check=True)
        self.key = None

    def rotate(self):
        """in flight.  A member that does not come back with the new key keeps the old one alive: losing the flight link is
        worse than a key that stays one period longer."""
        if self.key is None:
            raise RuntimeError("prepare() on the ground first")
        old, new, t0, gap = self.key, secrets.token_hex(10), time.time(), {}
        self._keys([old, new])
        self._reload()
        for member, dev in MEMBERS:
            t = time.time()
            self.run(f"docker exec {member} wpa_cli -i {dev} set_network 0 psk '\"{new}\"'", check=True)
            self.run(f"docker exec {member} wpa_cli -i {dev} reassociate", check=True)
            time.sleep(.1)                                # the old association is still shown at first
            if not self._associated(member, dev):
                self.run(f"docker exec {member} wpa_cli -i {dev} set_network 0 psk '\"{old}\"'", check=False)
                self.run(f"docker exec {member} wpa_cli -i {dev} reassociate", check=False)
                self._keys([old])
                self._reload()
                return {"t": t0, "mech": "wifi_key_rot", "what": "refused", "member": member}
            gap[member] = round(time.time() - t, 3)
        self._keys([new])
        self._reload()
        self.key = new
        return {"t": t0, "mech": "wifi_key_rot", "what": "move", "changeover_s": gap, "apply_s": round(time.time() - t0, 3)}
