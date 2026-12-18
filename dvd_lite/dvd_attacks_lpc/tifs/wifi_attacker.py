"""Wi-Fi attacker position: the attacker container's client radio (wlan3, hwsim, moved in by
infra/attach_wifi_to_attacker.sh) joins the drone's WPA2 network with the PSK it has cracked (the DVD wiki's WPA2
cracking step; the initial PSK is the DVD default) and attacks the CC over the C2 Wi-Fi segment instead of the
simulator bridge.  WSL host, root.

  join(psk)   wpa_supplicant on wlan3, static 192.168.13.200/24; returns {associated, t_assoc_s, ping}
  status()    associated? + current BSS frequency
  leave()     supplicant stopped, address flushed, radio down (idempotent)
  endpoints() ATT_ROUTER / ATT_WEB for attack_lib.py through the Wi-Fi segment
"""
import subprocess
import time
from typing import Dict

from .config import ATTACKER, CC_WIFI_IP, MAV_PORT, WEB_PORT, WIFI_SSID
from .testbed import sh

DEV, IP = "wlan3", "192.168.13.200"
SSID = WIFI_SSID
DEFAULT_PSK = "1234567890"


def _x(cmd: str, timeout: float = 30):
    return sh(f"docker exec {ATTACKER} sh -c '{cmd}'", timeout=timeout)


def status() -> Dict:
    out = _x(f"iw dev {DEV} link").stdout
    freq = None
    for line in out.splitlines():
        if "freq:" in line:
            freq = line.split("freq:")[1].strip()
    return {"associated": out.startswith("Connected"), "freq": freq}


def leave() -> None:
    _x("[ -f /tmp/wpa_att.pid ] && kill $(cat /tmp/wpa_att.pid) 2>/dev/null; rm -f /tmp/wpa_att.pid; true")
    _x(f"ip addr flush dev {DEV}; ip link set {DEV} down; true")


def join(psk: str = DEFAULT_PSK, timeout: float = 25, ip: str = IP) -> Dict:
    """ip = GCS_WIFI_IP impersonates the allow-listed GCS on the Wi-Fi segment (member-address spoofing)"""
    leave()
    conf = f'ctrl_interface=/tmp/wpa_att\\nnetwork={{\\n ssid=\\"{SSID}\\"\\n psk=\\"{psk}\\"\\n scan_ssid=1\\n}}\\n'
    _x(f'printf "{conf}" > /tmp/wpa_att.conf')
    _x(f"ip link set {DEV} up")
    t0 = time.time()
    _x(f"wpa_supplicant -B -i {DEV} -c /tmp/wpa_att.conf -P /tmp/wpa_att.pid")
    assoc = False
    while time.time() - t0 < timeout:
        if status()["associated"]:
            assoc = True
            break
        time.sleep(0.5)
    t_assoc = round(time.time() - t0, 2)
    _x(f"ip addr add {ip}/24 dev {DEV} 2>/dev/null; true")
    # reachability over the Wi-Fi segment: TCP connect to the CC's MAVLink port from the Wi-Fi address (the attacker
    # image has no ping); a few tries while the WPA2 4-way handshake completes
    code = ("import socket,time\nok=0\nfor i in range(6):\n try:\n  s=socket.socket();s.bind(('%s',0));"
            "s.settimeout(2);s.connect(('%s',%d));s.close();ok=1;break\n except Exception:\n  time.sleep(1)\n"
            "print(ok)") % (ip, CC_WIFI_IP, MAV_PORT)
    try:
        r = subprocess.run(["docker", "exec", ATTACKER, "python3", "-c", code], capture_output=True, text=True,
                           timeout=40)
        reach = r.stdout.strip().endswith("1")
    except subprocess.TimeoutExpired:
        reach = False
    return {"associated": assoc, "t_assoc_s": t_assoc if assoc else None, "ping_replies": int(reach),
            "reach": "tcp_connect"}


def endpoints() -> Dict:
    return {"ATT_ROUTER": f"tcp:{CC_WIFI_IP}:{MAV_PORT}", "ATT_WEB": f"http://{CC_WIFI_IP}:{WEB_PORT}/login"}
