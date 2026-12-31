#!/usr/bin/env python3
"""
Measure what each internal-asset MTD action costs the defender and the attacker on the live testbed
(run as root on the WSL host, DVD at stage1 = drone on the pad, C2 link up).

Per action and repetition:
  defender cost : longest gap between FC HEARTBEATs seen by the GCS on UDP 14550 (C2 outage, s),
                  Wi-Fi re-association time, actuation time
  attacker effect: does an attacker MAVLink session opened BEFORE the action keep receiving data,
                  can the attacker reconnect to the old endpoint (and does it land on the decoy),
                  how long a port scan needs to find the new endpoint
Output: ~/tifs/results/internal_mtd_costs.json  (these replace the assumed c_i of Table 5)
"""
import json
import os
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dvd_internal_mtd import GCS, InternalMTD, pid, sh  # noqa: E402

# passive: sniff UDP 14550 inside the GCS netns (MAVProxy owns the socket, so we must not bind it)
GCS_MON = r'''
import json,sys,time
from scapy.all import sniff, UDP, Raw
from pymavlink.dialects.v20 import ardupilotmega as mavd
p=mavd.MAVLink(None); p.robust_parsing=True
st={"last":None,"gaps":[],"n":0}
def cb(pkt):
    if Raw not in pkt: return
    for m in p.parse_buffer(bytes(pkt[Raw].load)) or []:
        if m.get_type()=="HEARTBEAT" and m.get_srcSystem()==1 and m.get_srcComponent()==1:
            now=float(pkt.time); st["n"]+=1
            if st["last"] is not None: st["gaps"].append((st["last"],now-st["last"]))
            st["last"]=now
from scapy.all import get_if_list
sniff(iface=[i for i in get_if_list() if i != "lo"], filter="udp dst port 14550", prn=cb, store=False,
      timeout=float(sys.argv[1]))
print(json.dumps({"n":st["n"],"gaps":st["gaps"]}))
'''
VENV_PY = "/home/user/tifs/.venv/bin/python"

ATT_SESSION = r'''
import json,sys,time
from pymavlink import mavutil
c=mavutil.mavlink_connection("tcp:10.13.0.3:5760",source_system=255,source_component=190)
c.wait_heartbeat(timeout=10); end=time.time()+float(sys.argv[1]); last=time.time(); n=0
while time.time()<end:
    try:
        m=c.recv_match(blocking=True,timeout=0.5)
    except Exception:
        break
    if m is not None: last=time.time(); n+=1
print(json.dumps({"last_rx":last,"n":n}))
'''

ATT_RECONNECT = r'''
import json,time
from pymavlink import mavutil
t=time.time(); ok=False; sysid=None; params=None
try:
    c=mavutil.mavlink_connection("tcp:10.13.0.3:5760",source_system=255,source_component=190,retries=1)
    hb=c.wait_heartbeat(timeout=6); ok=hb is not None; sysid=c.target_system if ok else None
    if ok:
        c.mav.param_request_list_send(c.target_system,c.target_component); params=0; e=time.time()+4
        while time.time()<e:
            if c.recv_match(type="PARAM_VALUE",blocking=True,timeout=0.5): params+=1
except Exception as ex:
    ok=False
print(json.dumps({"connected":ok,"sysid":sysid,"params_seen":params,"t":round(time.time()-t,2)}))
'''


def bg(container, code, arg, store, key):
    if container == GCS:     # host-side sniffer in the GCS network namespace
        cmd = ["nsenter", "-t", pid(GCS), "-n", VENV_PY, "-c", code, str(arg)]
    else:
        cmd = ["docker", "exec", container, "python3", "-c", code, str(arg)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=float(arg) + 60)
    try:
        store[key] = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        store[key] = {"error": r.stderr[-300:]}


def scan_time(port_range="20000-60000"):
    t = time.time()
    r = sh(f"docker exec attacker nmap -n -T4 -p {port_range} --open 10.13.0.3", timeout=900)
    found = [l.split("/")[0] for l in r.stdout.splitlines() if "/tcp" in l and "open" in l]
    return round(time.time() - t, 1), found


def one(m: InternalMTD, action: str, window=25.0, pre=5.0):
    store = {}
    th = [threading.Thread(target=bg, args=(GCS, GCS_MON, window, store, "gcs")),
          threading.Thread(target=bg, args=("attacker", ATT_SESSION, window, store, "att"))]
    for t in th:
        t.start()
    time.sleep(pre)
    t_act = time.time()
    if action == "mav_endpoint_rotate":
        res = m.mav_endpoint_rotate()
    elif action == "mav_endpoint_rotate_decoy":
        res = m.mav_endpoint_rotate(decoy=True)
    elif action == "wifi_psk_rotate":
        res = m.wifi_psk_rotate()
    elif action == "wifi_channel_hop":
        res = m.wifi_channel_hop()
    elif action == "fc_stream_randomize":
        res = m.fc_stream_randomize()
    else:
        res = {}
    reconnect = None
    if action.startswith("mav_endpoint"):
        store2 = {}
        bg("attacker", ATT_RECONNECT, 0, store2, "r")
        reconnect = store2["r"]
    for t in th:
        t.join()
    gaps = [g for (s, g) in store.get("gcs", {}).get("gaps", []) if s >= t_act - 2]
    att = store.get("att", {})
    out = {"action": action, "result": res,
           "c2_max_gap_s": round(max(gaps), 2) if gaps else None,
           "c2_heartbeats": store.get("gcs", {}).get("n"),
           "attacker_session_cut": (att.get("last_rx", 1e18) < time.time() - 3) if "last_rx" in att else None,
           "attacker_session_last_rx_after_action_s": round(att["last_rx"] - t_act, 2) if "last_rx" in att else None,
           "attacker_reconnect_old_endpoint": reconnect}
    return out


def main():
    reps = int(os.environ.get("REPS", 3))
    actions = ["baseline", "mav_endpoint_rotate", "mav_endpoint_rotate_decoy", "fc_stream_randomize",
               "wifi_psk_rotate", "wifi_channel_hop"]
    m = InternalMTD()
    rows = []
    for a in actions:
        for r in range(reps):
            row = one(m, a)
            row["rep"] = r
            rows.append(row)
            print(json.dumps(row, default=str), flush=True)
            if a.startswith("mav_endpoint") and r == 0:
                row["rediscovery_scan_s"], row["rediscovery_found"] = scan_time()
            m.revert_all()
            time.sleep(5)
    summary = {}
    for a in actions:
        rs = [x for x in rows if x["action"] == a]
        g = [x["c2_max_gap_s"] for x in rs if x["c2_max_gap_s"] is not None]
        summary[a] = {"reps": len(rs), "c2_max_gap_s_median": statistics.median(g) if g else None,
                      "attacker_session_cut": [x["attacker_session_cut"] for x in rs],
                      "reconnect": [x["attacker_reconnect_old_endpoint"] for x in rs if x["attacker_reconnect_old_endpoint"]],
                      "rediscovery_scan_s": [x.get("rediscovery_scan_s") for x in rs if x.get("rediscovery_scan_s")]}
    dst = Path(os.path.expanduser("~user/tifs/results/internal_mtd_costs.json"))
    dst.write_text(json.dumps({"rows": rows, "summary": summary}, indent=2, default=str))
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
