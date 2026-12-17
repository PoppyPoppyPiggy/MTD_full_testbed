#!/usr/bin/env python3
"""
Observation delay of a PSK-holding attacker against member-synchronised port hopping (2026-12-17, owner-approved
install of aircrack-ng + python3-scapy in the attacker container only).

The attacker puts its second hwsim radio (wlan0) in monitor mode on the BSS frequency, captures the GCS's WPA2 4-way
handshake (the GCS is made to reassociate, standing in for a deauthentication), and decrypts the GCS <-> CC traffic
with the PSK (airdecap-ng).  A legitimate member on the Wi-Fi path (the GCS, wlan2) follows the hop schedule
(tifs.hop) and connects every PROBE_EVERY s to the current MAVLink and web ports of the CC's Wi-Fi address.
For every hop (slot boundary, port known from the schedule), the observation delay is
    D_wire = time of the first decrypted GCS SYN to the new port - hop time
and the attacker's processing delay is the airdecap-ng time per second of capture (an online attacker decrypts
1 s chunks).  Old ports stay mapped for HOP_OVERLAP_S after each hop.

Run as root with TIFS_HOP_SCHEDULE=1 and harness v3 on, testbed otherwise idle.
Output: ~/tifs/results/mtd_observe/observe_delay.json
usage: measure_observe_delay.py [--plan 1.0:600,0.75:300,0.5:300] [--probe-every 3]
"""
import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.config import CC, CC_WIFI_IP, GCS, GCS_WIFI_IP, MECHS, MAV_PORT, RESULTS, WEB_PORT, move_period_s  # noqa
from tifs.hop import HOP_KEY, HOP_OVERLAP_S, HOP_SCHEDULE, hop_port  # noqa: E402
from tifs.probes import legit_probe_member  # noqa: E402

ATT, MON, SSID, PSK = "attacker", "wlan0", "Drone_Wifi", "1234567890"
OUT = RESULTS / "mtd_observe"


def sh(cmd, timeout=120, check=False):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"{cmd}: {r.stderr[-300:]}")
    return r


def ax(cmd, timeout=120):
    return sh(f"docker exec {ATT} sh -c {json.dumps(cmd)}", timeout)


def bss_freq():
    out = sh(f"docker exec {CC} hostapd_cli status").stdout
    for line in out.splitlines():
        if line.startswith("freq="):
            return int(line.split("=")[1])
    return 2437


def gcs_state():
    return sh(f"docker exec {GCS} wpa_cli -i wlan2 status").stdout


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", default="1.0:600,0.75:300,0.5:300")
    ap.add_argument("--probe-every", type=float, default=3.0)
    x = ap.parse_args()
    if not HOP_SCHEDULE:
        raise SystemExit("needs TIFS_HOP_SCHEDULE=1")
    OUT.mkdir(parents=True, exist_ok=True)
    res = {"t_start": time.time(), "probe_every_s": x.probe_every, "overlap_s": HOP_OVERLAP_S,
           "tools": ax("aircrack-ng --help 2>&1 | head -2; dpkg -l aircrack-ng python3-scapy | tail -2").stdout,
           "holds": [], "probes": []}
    freq = bss_freq()
    res["freq"] = freq
    # monitor radio on the BSS frequency
    ax(f"ip link set {MON} down; iw dev {MON} set type monitor; ip link set {MON} up; iw dev {MON} set freq {freq}")
    res["monitor"] = ax(f"iw dev {MON} info").stdout
    ax("rm -f /tmp/obs.pcap /tmp/obs-dec.pcap; true")
    sh(f"docker exec -d {ATT} tcpdump -i {MON} -U -w /tmp/obs.pcap")
    time.sleep(3)
    # GCS reassociates (stands in for a deauth): the attacker captures its 4-way handshake
    t_re = time.time()
    sh(f"docker exec {GCS} wpa_cli -i wlan2 reassociate")
    for _ in range(40):
        time.sleep(0.5)
        if "wpa_state=COMPLETED" in gcs_state() and time.time() - t_re > 2:
            break
    res["reassoc"] = {"t": t_re, "state": gcs_state()[-200:]}
    time.sleep(3)
    mm = MultiMTD(in_flight=True)
    mm.revert_all()
    for item in x.plan.split(","):
        lvl, dur = item.split(":")
        lvl, dur = float(lvl), float(dur)
        a = [0.0] * len(MECHS)
        for m in ("mav_port_hop", "web_port_hop"):
            a[MECHS.index(m)] = lvl
        t0 = time.time()
        n0 = len(mm.log)
        next_probe = t0
        while time.time() - t0 < dur:
            mm.step(a)
            if time.time() >= next_probe:
                tp = time.time()
                pm = legit_probe_member(HOP_KEY, mm.param.get("mav_port_hop_period", 0.0),
                                        mm.param.get("web_port_hop_period", 0.0), ip=CC_WIFI_IP)
                res["probes"].append({"t": tp, "level": lvl, **pm})
                next_probe += x.probe_every
            time.sleep(0.2)
        res["holds"].append({"level": lvl, "t0": t0, "t1": time.time(), "period_s": move_period_s(lvl),
                             "log": mm.log[n0:]})
        mm.revert_all()
        time.sleep(5)
    time.sleep(3)
    ax("pkill tcpdump; sleep 1; true")
    t_d = time.time()
    r = ax(f"cd /tmp && airdecap-ng -e {SSID} -p {PSK} /tmp/obs.pcap", timeout=900)
    res["airdecap"] = {"wall_s": round(time.time() - t_d, 2), "out": r.stdout[-800:]}
    parse = ("from scapy.all import PcapReader, IP, TCP\nimport json\nout=[]\n"
             "for p in PcapReader('/tmp/obs-dec.pcap'):\n"
             " if IP in p and TCP in p and (p[TCP].flags & 0x02) and not (p[TCP].flags & 0x10):\n"
             "  out.append([float(p.time), p[IP].src, p[IP].dst, int(p[TCP].dport)])\n"
             "print(json.dumps(out))")
    r = subprocess.run(["docker", "exec", ATT, "python3", "-c", parse], capture_output=True, text=True, timeout=900)
    try:
        syns = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        syns, res["parse_error"] = [], r.stderr[-500:]
    res["n_syn"] = len(syns)
    res["capture_s"] = res["holds"][-1]["t1"] - res["holds"][0]["t0"] if res["holds"] else None
    # hops: switch-on (first port of the hold) and every slot boundary, per mechanism
    hops = []
    for h in res["holds"]:
        P = h["period_s"]
        for mech, base in (("mav_port_hop", MAV_PORT), ("web_port_hop", WEB_PORT)):
            starts = [h["t0"]] + [k * P for k in range(math.floor(h["t0"] / P) + 1, math.floor(h["t1"] / P) + 1)]
            for t_h in starts:
                port = hop_port(HOP_KEY, mech, P, math.floor((t_h + 1e-6) / P))
                first = [s[0] for s in syns if s[1] == GCS_WIFI_IP and s[2] == CC_WIFI_IP and s[3] == port and s[0] >= t_h - 1]
                hops.append({"mech": mech, "level": h["level"], "t_hop": t_h, "port": port,
                             "switch_on": t_h == h["t0"], "t_first_syn": min(first) if first else None,
                             "d_wire_s": round(min(first) - t_h, 3) if first else None})
    res["hops"] = hops
    seen = [h["d_wire_s"] for h in hops if h["d_wire_s"] is not None]
    cs = res["capture_s"] or 1
    res["summary"] = {"hops": len(hops), "observed": len(seen),
                      "d_wire_median_s": sorted(seen)[len(seen) // 2] if seen else None,
                      "d_wire_max_s": max(seen) if seen else None,
                      "airdecap_s_per_capture_s": round(res["airdecap"]["wall_s"] / cs, 4)}
    # restore the attacker radio
    ax(f"ip link set {MON} down; iw dev {MON} set type managed; true")
    (OUT / "observe_delay.json").write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(res["summary"]))


if __name__ == "__main__":
    main()
