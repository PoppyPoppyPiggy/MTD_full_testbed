"""Measurement probes used while an MTD mechanism is active (WSL host, root).

  gcs_heartbeat_monitor  passive sniffer in the GCS netns: FC heartbeat arrival times on UDP 14550
                         (MAVProxy owns the port, so we sniff instead of binding)
  legit_probe            a legitimate operator client on the GCS host using MAVLink TCP and the web UI
  decoy_lines            number of messages the MAVLink decoy has logged (ground truth of deception)
"""
import json
import subprocess
import threading
from typing import Dict, List, Tuple

from .config import CC, CC_IP, GCS, GCS_UDP_PORT, MAV_PORT, VENV_PY, WEB_PORT
from .testbed import pid, sh

GCS_MON = r'''
import json,sys,time
from scapy.all import sniff, Raw, get_if_list
from pymavlink.dialects.v20 import ardupilotmega as mavd
p=mavd.MAVLink(None); p.robust_parsing=True
st={"last":None,"gaps":[],"n":0,"forged_batt":0,"forged_t":[]}
def cb(pkt):
    if Raw not in pkt: return
    for m in p.parse_buffer(bytes(pkt[Raw].load)) or []:
        # battery_spoof signature (attack_lib.battery_spoof): SYS_STATUS load 500, 9.5 V, 3 percent remaining
        if m.get_type()=="SYS_STATUS" and m.load==500 and m.voltage_battery==9500 and m.battery_remaining==3:
            st["forged_batt"]+=1
            if len(st["forged_t"])<50: st["forged_t"].append(float(pkt.time))
        if m.get_type()=="HEARTBEAT" and m.get_srcSystem()==1 and m.get_srcComponent()==1:
            now=float(pkt.time); st["n"]+=1
            if st["last"] is not None: st["gaps"].append((st["last"],now-st["last"]))
            st["last"]=now
t_start=time.time()
sniff(iface=[i for i in get_if_list() if i != "lo"], filter="udp dst port %d", prn=cb, store=False,
      timeout=float(sys.argv[1]))
print(json.dumps({"n":st["n"],"gaps":st["gaps"],"forged_batt":st["forged_batt"],"forged_t":st["forged_t"],
                  "last":st["last"],"t_start":t_start,"t_end":time.time()}))
''' % GCS_UDP_PORT


def _run_monitor(window: float, store: Dict, key: str) -> None:
    cmd = ["nsenter", "-t", pid(GCS), "-n", VENV_PY, "-c", GCS_MON, str(window)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=window + 60)
    try:
        store[key] = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        store[key] = {"error": r.stderr[-300:]}


def gcs_heartbeat_monitor(window: float, store: Dict, key: str = "gcs") -> threading.Thread:
    """Start the monitor in a thread; after join(), store[key] = {"n": ..., "gaps": [(t, gap_s), ...]}."""
    th = threading.Thread(target=_run_monitor, args=(window, store, key))
    th.start()
    return th


def max_gap_since(result: Dict, t0: float) -> float:
    """Largest heartbeat gap after t0.  Since 2026-12-23 the monitor also reports its last heartbeat and its end
    time: an outage still open when the monitor stops counts up to the end (before, a flood that cut the link
    until the end of the window showed no gap at all), and so does a window with no heartbeat after t0."""
    gaps: List[Tuple[float, float]] = result.get("gaps", []) if result else []
    # a gap that began before t0 and was still open at t0 counts in full: the last heartbeat before a mechanism is
    # switched on always precedes t0, so its own outage used to be dropped
    g = [d for (s, d) in gaps if s + d > t0]
    if result and result.get("t_end") is not None:
        last = result.get("last")
        start = max(t0, last) if last is not None else max(t0, result.get("t_start") or t0)
        g.append(result["t_end"] - start)
    return round(max(g), 3) if g else None


LEGIT_PROBE = r'''
import json,socket,sys,urllib.request
ip,mp,wp=sys.argv[1],int(sys.argv[2]),int(sys.argv[3])
out={}
try:
    s=socket.create_connection((ip,mp),timeout=3); s.settimeout(3); d=s.recv(64); out["mav_tcp"]=len(d)>0; s.close()
except Exception: out["mav_tcp"]=False
try:
    urllib.request.urlopen(f"http://{ip}:{wp}/login",timeout=4); out["web"]=True
except Exception as e: out["web"]=getattr(e,"code",None) is not None
print(json.dumps(out))
'''


def legit_probe(ip: str = CC_IP, mp: int = MAV_PORT, wp: int = WEB_PORT) -> Dict:
    """Default = published endpoints (operator tool not told about the move); pass the current mapping for an
    informed client."""
    r = subprocess.run(["docker", "exec", GCS, "python3", "-c", LEGIT_PROBE, ip, str(mp), str(wp)],
                       capture_output=True, text=True, timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {"error": r.stderr[-200:]}


LEGIT_PROBE_MEMBER = r'''
import json,socket,sys,time,urllib.request
''' + __import__("tifs.hop", fromlist=["HOP_PORT_SRC"]).HOP_PORT_SRC + r'''
ip,key,mp_s,wp_s=sys.argv[1],sys.argv[2],float(sys.argv[3]),float(sys.argv[4])
t=time.time()
mp=hop_port(key,"mav_port_hop",mp_s,t//mp_s) if mp_s>0 else int(sys.argv[5])
wp=hop_port(key,"web_port_hop",wp_s,t//wp_s) if wp_s>0 else int(sys.argv[6])
out={"mav_port":mp,"web_port":wp}
try:
    s=socket.create_connection((ip,mp),timeout=3); s.settimeout(3); d=s.recv(64); out["mav_tcp"]=len(d)>0; s.close()
except Exception: out["mav_tcp"]=False
try:
    urllib.request.urlopen(f"http://{ip}:{wp}/login",timeout=4); out["web"]=True
except Exception as e: out["web"]=getattr(e,"code",None) is not None
print(json.dumps(out))
'''


def legit_probe_member(key: str, mav_period: float = 0.0, web_period: float = 0.0, ip: str = CC_IP) -> Dict:
    """A legitimate member that follows the hop schedule (tifs.hop): it is given the shared key and the hop period
    in force (0 = that service is not hopping) and computes the current ports from its own clock."""
    r = subprocess.run(["docker", "exec", GCS, "python3", "-c", LEGIT_PROBE_MEMBER, ip, key, str(mav_period),
                        str(web_period), str(MAV_PORT), str(WEB_PORT)], capture_output=True, text=True, timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {"error": r.stderr[-200:]}


def decoy_lines() -> int:
    r = sh(f"docker exec {CC} sh -c 'wc -l < /tmp/mavlink_decoy.jsonl 2>/dev/null || echo 0'")
    try:
        return int(r.stdout.strip() or 0)
    except ValueError:
        return 0
