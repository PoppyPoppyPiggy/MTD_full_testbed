#!/usr/bin/env python3
"""
Apply EW scenarios from ``ew_channel.py`` to the live DVD Wi-Fi testbed and measure them.

Run as root inside WSL (needs nsenter + tc on the host, docker access):
    sudo python3 ew_testbed.py show
    sudo python3 ew_testbed.py apply barrage_1w      # netem on both ends of the hwsim link
    sudo python3 ew_testbed.py measure --seconds 10
    sudo python3 ew_testbed.py deauth --seconds 8    # real 802.11 deauth frames from the attacker
    sudo python3 ew_testbed.py clear
    sudo python3 ew_testbed.py validate              # model vs. testbed, writes JSON

Data plane (DVD Wi-Fi mode, stage1 running):
    CC  wlan1 192.168.13.1  (hostapd AP "Drone_Wifi", ch 6, WPA2-PSK, no 802.11w)
      --MAVLink UDP--> GCS wlan2 192.168.13.14:14550 (mavproxy)
    attacker wlan0 / wlan3 (hwsim radios moved in by attach_wifi_to_attacker.sh)

Downlink impairment goes on CC wlan1 egress, uplink impairment on GCS wlan2 egress.
Physical-layer jamming is emulated with netem (hwsim has no RF model); deauthentication
is real 802.11 management traffic on the shared hwsim medium.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ew_channel import EWChannelModel, presets  # noqa: E402

CC, GCS, ATT = "companion-computer-lite", "ground-control-station-lite", "attacker"
CC_IF, GCS_IF = "wlan1", "wlan2"
CC_WIFI_IP = "192.168.13.1"
MAV_PORT = 14550
OUT_DIR = Path(os.environ.get("TIFS_ROOT", "/home/user/tifs")) / "results" / "ew"


def sh(cmd: str, timeout: float = 60, check: bool = False) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd}\n{r.stderr}")
    return r


def pid(container: str) -> str:
    return sh(f"docker inspect -f '{{{{.State.Pid}}}}' {container}", check=True).stdout.strip()


def ns(container: str, cmd: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return sh(f"nsenter -t {pid(container)} -n {cmd}", timeout=timeout)


# ----------------------------------------------------------------------------- netem
def netem_apply(container: str, iface: str, p: Dict[str, float]) -> str:
    jitter = f" {p['jitter_ms']}ms distribution normal" if p["jitter_ms"] > 0.01 else ""
    cmd = (f"tc qdisc replace dev {iface} root netem limit 10000 delay {p['delay_ms']}ms{jitter} "
           f"loss {p['loss_pct']}% rate {p['rate_mbit']}mbit")
    r = ns(container, cmd)
    if r.returncode != 0:
        raise RuntimeError(f"{container}:{iface} {cmd}\n{r.stderr}")
    return cmd


def netem_clear():
    for c, i in ((CC, CC_IF), (GCS, GCS_IF)):
        ns(c, f"tc qdisc del dev {i} root")


def apply_scenario(name: str) -> Dict:
    sc = presets()[name]
    m = EWChannelModel()
    up, down = m.link(sc, "uav", 0.0), m.link(sc, "gcs", 0.0)   # median channel (no shadowing draw)
    applied = {}
    # deauth is emulated with real frames (see deauth()), GNSS has no Wi-Fi effect
    if not sc.deauth_flood and name != "clean":
        applied["cc_wlan1(downlink)"] = netem_apply(CC, CC_IF, down.to_netem())
        applied["gcs_wlan2(uplink)"] = netem_apply(GCS, GCS_IF, up.to_netem())
    return {"scenario": name, "model_uplink": up.__dict__, "model_downlink": down.__dict__, "applied": applied}


# ----------------------------------------------------------------------------- measurement
def _assoc_timeline(g: str, seconds: float, period: float = 0.25):
    """Poll ``iw dev wlan2 link`` in the GCS netns; returns [(t, associated)]."""
    out, t_end = [], time.time() + seconds
    while time.time() < t_end:
        r = sh(f"nsenter -t {g} -n iw dev {GCS_IF} link", timeout=5)
        out.append((time.time(), "Connected to" in r.stdout))
        time.sleep(period)
    return out


def measure(seconds: float = 10.0) -> Dict:
    """MAVLink stream at the GCS (rate, largest gap), ICMP over the Wi-Fi link and
    association state, all sampled concurrently over the same window."""
    import threading
    g = pid(GCS)
    t_start = time.time()
    cap = subprocess.Popen(f"nsenter -t {g} -n timeout {seconds} tcpdump -ni {GCS_IF} -tt -q udp dst port {MAV_PORT}",
                           shell=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    n_ping = int(max(20, seconds / 0.05))
    png = subprocess.Popen(f"nsenter -t {g} -n ping -q -i 0.05 -W 1 -w {int(round(seconds))} -c {n_ping} {CC_WIFI_IP}",
                           shell=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    tl: list = []
    th = threading.Thread(target=lambda: tl.extend(_assoc_timeline(g, seconds)))
    th.start()
    cap_out, _ = cap.communicate(timeout=seconds + 20)
    png_out, _ = png.communicate(timeout=seconds + 20)
    th.join()
    ts = [float(l.split()[0]) for l in cap_out.splitlines() if l[:1].isdigit()]
    edges = [t_start] + ts + [t_start + seconds]
    gaps = [b - a for a, b in zip(edges, edges[1:])]
    loss = re.search(r"([\d.]+)% packet loss", png_out)
    rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", png_out)
    down = sum(1 for _, up in tl if not up)
    return {
        "mav_pkts": len(ts), "mav_pps": round(len(ts) / seconds, 2),
        "mav_max_gap_s": round(max(gaps), 3),
        "icmp_loss_pct": float(loss.group(1)) if loss else 100.0,
        "icmp_rtt_avg_ms": float(rtt.group(2)) if rtt else None,
        "icmp_rtt_mdev_ms": float(rtt.group(4)) if rtt else None,
        "assoc_down_fraction": round(down / max(1, len(tl)), 3),
        "associated_at_end": bool(tl and tl[-1][1]),
        "_assoc_timeline": tl,
    }


# ----------------------------------------------------------------------------- deauth (real 802.11)
def _bssid() -> str:
    return sh(f"docker exec {CC} cat /sys/class/net/{CC_IF}/address", check=True).stdout.strip()


def _monitor_iface() -> str:
    """Put one attacker hwsim radio into monitor mode on channel 6."""
    ifs = sh(f"docker exec {ATT} sh -c 'ls /sys/class/net | grep -E \"^wlan\"'").stdout.split()
    if not ifs:
        raise RuntimeError("attacker has no wlan interface; run infra/attach_wifi_to_attacker.sh")
    mon = "wlan0" if "wlan0" in ifs else ifs[0]
    a = pid(ATT)
    for c in (f"ip link set {mon} down", f"iw dev {mon} set type monitor", f"ip link set {mon} up",
              f"iw dev {mon} set channel 6"):
        ns(ATT, c)
    return mon


def deauth(seconds: float = 8.0, measure_s: Optional[float] = None) -> Dict:
    mon, bssid = _monitor_iface(), _bssid()
    measure_s = measure_s or seconds + 6
    t0 = time.time()
    att = subprocess.Popen(
        f"docker exec {ATT} timeout {seconds} aireplay-ng --deauth 0 -a {bssid} {mon} --ignore-negative-one",
        shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    m = measure(measure_s)
    att.wait(timeout=seconds + 30)
    tl = m.pop("_assoc_timeline")
    t_stop = t0 + seconds
    # first associated sample after the flood stopped -> re-association delay
    after = [t for t, up in tl if t >= t_stop and up]
    reassoc = round(after[0] - t_stop, 2) if after else None
    during = [up for t, up in tl if t0 <= t < t_stop]
    m["assoc_down_fraction_during_flood"] = round(1 - sum(during) / max(1, len(during)), 3)
    return {"bssid": bssid, "monitor": mon, "flood_s": seconds, "measure": m, "reassoc_after_flood_s": reassoc}


# ----------------------------------------------------------------------------- validation
def validate(seconds: float, scenarios) -> Dict:
    out = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "seconds": seconds, "rows": []}
    netem_clear()
    base = measure(seconds); base.pop("_assoc_timeline", None)
    out["baseline"] = base
    for name in scenarios:
        netem_clear()
        if name == "deauth":
            d = deauth(seconds)
            st = EWChannelModel().link(presets()["deauth"], "gcs", 0.0)
            out["rows"].append({"scenario": name, "model": st.__dict__, "measured": d["measure"],
                                "reassoc_after_flood_s": d["reassoc_after_flood_s"]})
        else:
            a = apply_scenario(name)
            time.sleep(1.0)
            x = measure(seconds); x.pop("_assoc_timeline", None)
            out["rows"].append({"scenario": name, "model": a["model_downlink"], "netem": a["applied"],
                                "measured": x})
        netem_clear()
        time.sleep(3.0)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    p = OUT_DIR / f"ew_validation_{time.strftime('%Y%m%d_%H%M%S')}.json"
    p.write_text(json.dumps(out, indent=2))
    out["path"] = str(p)
    return out


def _print_validation(v: Dict):
    b = v["baseline"]
    print(f"baseline: MAVLink {b['mav_pps']} pkt/s, max gap {b['mav_max_gap_s']} s, ICMP loss {b['icmp_loss_pct']}%, "
          f"RTT {b['icmp_rtt_avg_ms']} ms, assoc-down {b['assoc_down_fraction']}")
    print(f"{'scenario':14s} | {'model loss%':>11s} {'model dly':>9s} {'FS_p':>6s} | {'icmp loss%':>10s} {'rtt ms':>7s} "
          f"{'mav pps':>7s} {'max gap s':>9s} {'FS obs':>6s}")
    for r in v["rows"]:
        m, x = r["model"], r["measured"]
        ml = 100 * m["app_loss"]
        fs_obs = x["mav_max_gap_s"] >= 5.0
        print(f"{r['scenario']:14s} | {ml:11.3f} {m['mean_delay_ms']:9.3f} {m['gcs_failsafe_p']:6.3f} | "
              f"{x['icmp_loss_pct']:10.1f} {x['icmp_rtt_avg_ms'] or float('nan'):7.2f} {x['mav_pps']:7.2f} "
              f"{x['mav_max_gap_s']:9.2f} {str(fs_obs):>6s}" +
              (f"  reassoc {r.get('reassoc_after_flood_s')} s" if r["scenario"] == "deauth" else ""))
    print("saved:", v.get("path"))


def main():
    if os.geteuid() != 0:
        sys.exit("run as root (nsenter/tc)")
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    p = sub.add_parser("apply"); p.add_argument("scenario")
    sub.add_parser("clear")
    p = sub.add_parser("measure"); p.add_argument("--seconds", type=float, default=10)
    p = sub.add_parser("deauth"); p.add_argument("--seconds", type=float, default=8)
    p = sub.add_parser("validate"); p.add_argument("--seconds", type=float, default=10)
    p.add_argument("--scenarios", default="far_edge,sweep_10w,reactive_1w,barrage_1w,deauth")
    a = ap.parse_args()
    if a.cmd == "show":
        for c, i in ((CC, CC_IF), (GCS, GCS_IF)):
            print(c, i, ns(c, f"tc qdisc show dev {i}").stdout.strip())
    elif a.cmd == "apply":
        print(json.dumps(apply_scenario(a.scenario)["applied"], indent=2))
    elif a.cmd == "clear":
        netem_clear(); print("cleared")
    elif a.cmd == "measure":
        m = measure(a.seconds); m.pop("_assoc_timeline", None)
        print(json.dumps(m, indent=2))
    elif a.cmd == "deauth":
        print(json.dumps(deauth(a.seconds), indent=2))
    elif a.cmd == "validate":
        _print_validation(validate(a.seconds, [s for s in a.scenarios.split(",") if s]))


if __name__ == "__main__":
    main()
