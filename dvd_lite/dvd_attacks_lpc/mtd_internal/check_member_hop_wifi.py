#!/usr/bin/env python3
"""Legitimate GCS reachability under synchronised port hopping, wired vs Wi-Fi path.

Conditions (n probes each, from the GCS container): (A) no mechanism, published ports; (B) mav+web port hop held at
the given level, member computing the current ports from the shared key; (C) same hold, uninformed client using the
published ports. Each probe records the MAVLink TCP result (connect + first bytes within 3 s) with the error text, and
the web login page. Output: results/mtd_observe/member_hop_wifi_check.json

usage: TIFS_HOP_SCHEDULE=1 check_member_hop_wifi.py [--n 50] [--level 1.0]"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.config import CC, CC_IP, CC_WIFI_IP, GCS, MECHS, MAV_PORT, RESULTS, WEB_PORT  # noqa: E402
from tifs.hop import HOP_KEY, HOP_PORT_SRC, HOP_SCHEDULE  # noqa: E402

PROBE = r'''
import json,socket,sys,time,urllib.request
''' + HOP_PORT_SRC + r'''
ip,key,mp_s,wp_s,member=sys.argv[1],sys.argv[2],float(sys.argv[3]),float(sys.argv[4]),sys.argv[5]=="1"
t=time.time()
mp=hop_port(key,"mav_port_hop",mp_s,t//mp_s) if (member and mp_s>0) else %d
wp=hop_port(key,"web_port_hop",wp_s,t//wp_s) if (member and wp_s>0) else %d
out={"mav_port":mp,"web_port":wp}
t0=time.time()
try:
    s=socket.create_connection((ip,mp),timeout=3); out["connect_s"]=round(time.time()-t0,3); s.settimeout(3)
    d=s.recv(64); out["mav_tcp"]=len(d)>0; out["bytes"]=len(d); s.close()
except Exception as e: out["mav_tcp"]=False; out["err"]=type(e).__name__+": "+str(e)[:80]
try:
    urllib.request.urlopen(f"http://{ip}:{wp}/login",timeout=4); out["web"]=True
except Exception as e: out["web"]=getattr(e,"code",None) is not None; out["web_err"]=None if out["web"] else str(e)[:80]
print(json.dumps(out))
''' % (MAV_PORT, WEB_PORT)


def probe(ip, mp_s, wp_s, member):
    r = subprocess.run(["docker", "exec", GCS, "python3", "-c", PROBE, ip, HOP_KEY, str(mp_s), str(wp_s),
                        "1" if member else "0"], capture_output=True, text=True, timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:  # noqa: BLE001
        return {"error": r.stderr[-200:]}


def summary(rows):
    n = len(rows)
    return {"n": n, "mav_fail": sum(not r.get("mav_tcp") for r in rows), "web_fail": sum(not r.get("web") for r in rows),
            "errors": sorted({r.get("err", "") for r in rows if r.get("err")})[:5]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--level", type=float, default=1.0)
    a = ap.parse_args()
    if not HOP_SCHEDULE:
        raise SystemExit("needs TIFS_HOP_SCHEDULE=1")
    out = {"t": time.time(), "level": a.level, "conditions": {}}
    mm = MultiMTD(in_flight=True)
    mm.revert_all()
    for path, ip in (("wired", CC_IP), ("wifi", CC_WIFI_IP)):
        rows = [probe(ip, 0, 0, False) for _ in range(a.n)]
        out["conditions"][f"A_nohop_{path}"] = {"summary": summary(rows), "rows": rows}
        print(path, "A", out["conditions"][f"A_nohop_{path}"]["summary"], flush=True)
    act = [0.0] * len(MECHS)
    for m in ("mav_port_hop", "web_port_hop"):
        act[MECHS.index(m)] = a.level
    mm.step(act)
    time.sleep(1)
    for cond, member in (("B_member", True), ("C_uninformed", False)):
        for path, ip in (("wired", CC_IP), ("wifi", CC_WIFI_IP)):
            rows = []
            while len(rows) < a.n:
                mm.step(act)
                rows.append({"t": time.time(), **probe(ip, mm.param.get("mav_port_hop_period", 0.0),
                                                       mm.param.get("web_port_hop_period", 0.0), member)})
            out["conditions"][f"{cond}_{path}"] = {"summary": summary(rows), "rows": rows}
            print(path, cond, out["conditions"][f"{cond}_{path}"]["summary"], flush=True)
    out["hop_log"] = mm.log[-60:]
    pid = subprocess.run(["docker", "inspect", "-f", "{{.State.Pid}}", CC], capture_output=True, text=True).stdout.strip()
    out["iptables_cc_during_hold"] = subprocess.run(["nsenter", "-t", pid, "-n", "iptables-save"], capture_output=True,
                                                    text=True).stdout[-6000:]
    mm.revert_all()
    p = RESULTS / "mtd_observe" / "member_hop_wifi_check.json"
    p.write_text(json.dumps(out, indent=1, default=str))
    print(p)


if __name__ == "__main__":
    main()
