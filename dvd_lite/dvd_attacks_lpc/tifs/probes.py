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


# keyed ip_shuffle (EVAL_CRITERIA §23, M1): both C2 directions on the GCS, with addresses.  Downlink = FC heartbeats
# to the GCS (src = the CC address the router sent from); uplink = everything MAVProxy sends back (dst = the CC address
# it believes current).  Only address transitions and gaps are kept, not every packet.
C2_ADDR_MON = r'''
import json,sys,time
from scapy.all import sniff, Raw, IP, UDP, get_if_list
from pymavlink.dialects.v20 import ardupilotmega as mavd
p=mavd.MAVLink(None); p.robust_parsing=True
st={"hb":[], "down_src":[], "up_dst":[], "up_last":{}, "n_up":0}
cur={"d":None,"u":None}
def cb(pkt):
    if IP not in pkt or UDP not in pkt: return
    t=float(pkt.time)
    if pkt[UDP].dport==%d:
        if Raw not in pkt: return
        for m in p.parse_buffer(bytes(pkt[Raw].load)) or []:
            if m.get_type()=="HEARTBEAT" and m.get_srcSystem()==1 and m.get_srcComponent()==1:
                st["hb"].append(round(t,3))
                if pkt[IP].src!=cur["d"]:
                    cur["d"]=pkt[IP].src; st["down_src"].append([round(t,3),cur["d"]])
    elif pkt[UDP].sport==%d:
        st["n_up"]+=1; d=pkt[IP].dst; st["up_last"][d]=round(t,3)
        if d!=cur["u"]:
            cur["u"]=d; st["up_dst"].append([round(t,3),d])
t_start=time.time()
sniff(iface=[i for i in get_if_list() if i != "lo"], filter="udp port %d", prn=cb, store=False, timeout=float(sys.argv[1]))
st.update(t_start=t_start, t_end=time.time())
print(json.dumps(st))
''' % (GCS_UDP_PORT, GCS_UDP_PORT, GCS_UDP_PORT)

# keyed ip_shuffle member (M1): a key-holding operator client on the GCS.  Every `step` s it opens a NEW connection
# to the current alias (computed from its own clock, tifs.hop.ip_alias) on MAVLink TCP, and it keeps one persistent
# MAVLink session; when the session drops it reconnects to the current alias every `step` s and logs the outage.
IPS_MEMBER = r'''
import json,socket,sys,time
''' + __import__("tifs.hop", fromlist=["HOP_PORT_SRC"]).HOP_PORT_SRC + r'''
key,P,window,prefix,lo,n,port,step=sys.argv[1],float(sys.argv[2]),float(sys.argv[3]),sys.argv[4],int(sys.argv[5]),int(sys.argv[6]),int(sys.argv[7]),float(sys.argv[8])
def cur():
    if sys.argv[9].startswith("fixed:"): return sys.argv[9][6:]          # reference rows: the published address
    t=time.time(); return ip_alias(key,sys.argv[9],P,t//P,prefix,lo,n)
def dial(ip):
    try:
        s=socket.create_connection((ip,port),timeout=1.0); s.settimeout(2.5); d=s.recv(64)
        if not d: s.close(); return None
        s.setblocking(False); return s
    except Exception: return None
out={"probes":0,"ok":0,"fail_t":[],"drops":[],"P":P}
sess,sess_ip,down_since=None,None,None
t0=time.time(); nxt=t0
while time.time()-t0<window:
    now=time.time()
    if sess is not None:
        try:
            d=sess.recv(4096)
            if d==b"": raise OSError("closed")
        except BlockingIOError: pass
        except Exception:
            sess.close(); sess=None; down_since=now; out["drops"].append({"t":round(now,3),"ip":sess_ip})
    if now>=nxt:
        ip=cur(); s=dial(ip); out["probes"]+=1
        if s is not None:
            out["ok"]+=1
            if sess is None:
                sess,sess_ip=s,ip
                if down_since is not None:
                    out["drops"][-1].update(reconnected=round(time.time(),3),reconnect_s=round(time.time()-down_since,3),new_ip=ip)
                    down_since=None
                elif not out.get("first_ip"): out["first_ip"]=ip
            else: s.close()
        else: out["fail_t"].append([round(now,3),ip])
        nxt+=step
    time.sleep(0.05)
out.update(t_start=t0,t_end=time.time(),open_drop=down_since)
print(json.dumps(out))
'''


def c2_addr_monitor(window: float, store: Dict, key: str = "c2") -> threading.Thread:
    """M1: both C2 directions with addresses, sniffed in the GCS netns (after join: store[key])"""
    def run():
        cmd = ["nsenter", "-t", pid(GCS), "-n", VENV_PY, "-c", C2_ADDR_MON, str(window)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=window + 60)
        try:
            store[key] = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            store[key] = {"error": r.stderr[-300:]}
    th = threading.Thread(target=run)
    th.start()
    return th


def ips_member_monitor(key_hex: str, period_s: float, window: float, store: Dict, prefix: str, seg: str,
                       lo: int, n: int, port: int = MAV_PORT, step: float = 0.5, name: str = "member") -> threading.Thread:
    """M1: a key-holding member client in the GCS container that follows the keyed alias (after join: store[name])"""
    def run():
        cmd = ["docker", "exec", GCS, "python3", "-c", IPS_MEMBER, key_hex, str(period_s), str(window), prefix,
               str(lo), str(n), str(port), str(step), seg]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=window + 60)
        try:
            store[name] = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            store[name] = {"error": r.stderr[-300:]}
    th = threading.Thread(target=run)
    th.start()
    return th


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
    g = [d for (s, d) in gaps if s >= t0]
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
