#!/usr/bin/env python3
"""
Fast check that every MTD mechanism does what the effect analysis assumes, without the attack tools (WSL host, root).

For each mechanism (intensity 1.0; the Wi-Fi ones on the ground) it is switched on alone and short socket probes are
sent from
  wired   the attacker container (10.13.0.240, not a system member)
  wifi    a temporary non-member address on the GCS Wi-Fi interface (192.168.13.200, removed afterwards)
  member  the GCS on its wired address (must keep working)
in both directions (outbound = the CC starts a connection / ping to the attacker).  Recorded per mechanism:
apply time per change (multi_mtd log), the time until a probe first sees the effect (polled), the probe results,
and an iptables-save snapshot of the CC.  Output: results/mtd_verify/verify_<harness>.json.

usage: verify_mechanisms.py [--mechs ip_shuffle,...] [--skip-wifi-link]
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.config import (ATTACKER, ATTACKER_IP, CC, CC_IP, DECOY_PORT, GCS, HARNESS_VERSION, MAV_PORT, MECHS,  # noqa
                         RESULTS, WEB_PORT, WIFI_MECHS, CC_WIFI_IP)
from tifs.probes import decoy_lines  # noqa: E402
from tifs.testbed import ns, pid, prepare, sh, wait_heartbeat  # noqa: E402

WIFI_PROBE_IP = "192.168.13.200"
PROBE = r'''
import json,socket,sys,time
src,dst,ports,n=sys.argv[1],sys.argv[2],[int(p) for p in sys.argv[3].split(",")],int(sys.argv[4])
out={}
for p in ports:
    ok=0; res=[]; t_all=time.time(); slow=0
    for i in range(n):
        t=time.time()
        s=socket.socket(); s.settimeout(1.5)
        if src!="-": s.bind((src,0))
        try:
            s.connect((dst,p)); r="open"; ok+=1
        except ConnectionRefusedError: r="refused"
        except socket.timeout: r="timeout"
        except OSError as e: r="oserr:%s"%e.errno
        finally: s.close()
        if time.time()-t>0.5: slow+=1      # connected only after a SYN retransmission (first SYN dropped)
        res.append(r)
    out[str(p)]={"open":ok,"n":n,"first":res[0],"kinds":sorted(set(res)),"slow":slow,"t_total":round(time.time()-t_all,2)}
print(json.dumps(out))
'''


def probe_in(where, dst, ports, n=1):
    """connect probes towards the CC; where = wired | wifi | member.  On the Wi-Fi side the CC is reached at its
    Wi-Fi address (10.13.0.0/24 is not routed over the C2 link): CC_IP is mapped to CC_WIFI_IP there, other
    destinations (e.g. a shuffled service address) are probed as given."""
    if where == "wifi" and dst == CC_IP:
        dst = CC_WIFI_IP
    if where == "wired":
        cmd = ["docker", "exec", ATTACKER, "python3", "-c", PROBE, "-", dst, ports, str(n)]
    else:
        src = WIFI_PROBE_IP if where == "wifi" else "-"
        cmd = ["nsenter", "-t", pid(GCS), "-n", "python3", "-c", PROBE, src, dst, ports, str(n)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60 + 3 * n)
    except subprocess.TimeoutExpired:
        return {"error": "probe timeout"}
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {"error": (r.stderr or r.stdout)[-200:]}


def ping_out(dst, src_ns=CC):
    """outbound direction: the CC pings dst (3 packets, 1 s timeout each)"""
    r = ns(src_ns, f"ping -c 3 -W 1 -i 0.2 {dst}", check=False)
    return {"replies": r.stdout.count("bytes from"), "rc": r.returncode}


def decoy_hit():
    """send one MAVLink heartbeat from the attacker to CC:5760; True if the decoy logged it"""
    d0 = decoy_lines()
    code = ("from pymavlink import mavutil as m\nimport time\n"
            f"c=m.mavlink_connection('tcp:{CC_IP}:{MAV_PORT}',source_system=200,retries=0)\n"
            "[c.mav.heartbeat_send(6,8,0,0,0) or time.sleep(0.2) for _ in range(5)]\n")
    try:
        subprocess.run(["docker", "exec", ATTACKER, "timeout", "15", "python3", "-c", code],
                       capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        pass
    time.sleep(0.5)
    return decoy_lines() > d0


def gcs_wifi_dev():
    out = ns(GCS, "ip -o -4 addr show", check=False).stdout
    for line in out.splitlines():
        if " 192.168.13." in line:
            return line.split()[1]
    return None


def until_effect(check, limit=10.0, every=0.1):
    """seconds until check() is True (None if not within limit)"""
    t0 = time.time()
    while time.time() - t0 < limit:
        if check():
            return round(time.time() - t0, 3)
        time.sleep(every)
    return None


def one(mech, wifi_dev, skip_link):
    ground = mech in WIFI_MECHS
    mm = MultiMTD(in_flight=not ground, async_decoy=True)
    mm.revert_all()
    base_ports = f"{MAV_PORT},{WEB_PORT},22"
    rec = {"mech": mech, "baseline": {w: probe_in(w, CC_IP, base_ports) for w in ("wired", "wifi", "member")}}
    rec["baseline"]["ping_out_attacker"] = ping_out(ATTACKER_IP)
    if ground and skip_link:
        rec["skipped"] = "link-breaking mechanism skipped (--skip-wifi-link)"
        return rec
    a = [0.0] * len(MECHS)
    a[MECHS.index(mech)] = 1.0
    t0 = time.time()
    active = mm.step(a)
    rec["step_s"] = round(time.time() - t0, 3)
    rec["active"] = active
    if mech == "src_quarantine":
        rec["t_effect_s"] = until_effect(
            lambda: probe_in("wired", CC_IP, str(MAV_PORT))[str(MAV_PORT)]["first"] != "open")
    if mech == "mav_decoy":
        rec["t_effect_s"] = until_effect(decoy_hit, limit=10.0, every=0.3)
    if mm._decoy_thread is not None:
        mm._decoy_thread.join(timeout=30)
    rec["log"] = [e for e in mm.log if e["t"] >= t0 - 0.01]
    ports = base_ports
    if mech in ("mav_port_hop", "web_port_hop"):
        ports += f",{mm.param[mech]}"
    rec["after"] = {w: probe_in(w, CC_IP, ports) for w in ("wired", "wifi", "member")}
    if mech == "ip_shuffle":
        rec["after_new_ip"] = {w: probe_in(w, mm.param[mech], base_ports) for w in ("wired", "wifi", "member")}
    if mech == "rate_limit":
        rec["burst_wired"] = probe_in("wired", CC_IP, str(MAV_PORT), n=40)
    if mech == "mav_decoy":
        rec["decoy_hit_after"] = decoy_hit()
    rec["ping_out_attacker"] = ping_out(ATTACKER_IP)
    if ground:
        rec["gcs_heartbeat_10s"] = wait_heartbeat(10)
    rec["iptables"] = {t: ns(CC, f"iptables -t {t} -S", check=False).stdout for t in ("filter", "nat")}
    t1 = time.time()
    mm.revert_all()
    rec["revert_s"] = round(time.time() - t1, 3)
    rec["after_revert"] = probe_in("wired", CC_IP, base_ports)
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mechs", default=",".join(MECHS))
    ap.add_argument("--skip-wifi-link", action="store_true")
    ap.add_argument("--out", default=str(RESULTS / "mtd_verify"))
    x = ap.parse_args()
    out = Path(x.out)
    out.mkdir(parents=True, exist_ok=True)
    res = {"harness_version": HARNESS_VERSION, "t": time.time(), "prepare": prepare("flight"), "rows": []}
    dev = gcs_wifi_dev()
    res["gcs_wifi_dev"] = dev
    if dev:
        ns(GCS, f"ip addr add {WIFI_PROBE_IP}/24 dev {dev}", check=False)
    try:
        order = [m for m in x.mechs.split(",") if m not in WIFI_MECHS] + [m for m in x.mechs.split(",") if m in WIFI_MECHS]
        for m in order:
            if m in WIFI_MECHS:
                res.setdefault("prepare_ground", prepare("ground"))
            t = time.time()
            try:
                r = one(m, dev, x.skip_wifi_link)
            except Exception as e:                       # recorded; the next mechanism still runs
                r = {"mech": m, "error": repr(e)}
                MultiMTD().revert_all()
            r["wall_s"] = round(time.time() - t, 1)
            res["rows"].append(r)
            print(json.dumps({k: r.get(k) for k in ("mech", "step_s", "t_effect_s", "wall_s", "error")}), flush=True)
            (out / f"verify_{HARNESS_VERSION}.json").write_text(json.dumps(res, indent=1, default=str))
    finally:
        if dev:
            ns(GCS, f"ip addr del {WIFI_PROBE_IP}/24 dev {dev}", check=False)
        MultiMTD().revert_all()
        res["prepare_end"] = prepare("flight")
        (out / f"verify_{HARNESS_VERSION}.json").write_text(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
