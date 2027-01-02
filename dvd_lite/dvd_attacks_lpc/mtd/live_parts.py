"""Parts of a live run that do not depend on the policy: the legitimate member and the move clock."""
import json
import subprocess
import time

from tifs.config import CC, CC_IP, GCS, MAV_PORT, WEB_PORT
from tifs.features import MEMBER_PORTS

MEMBER_EVERY_S = 3.0
MEMBER_PROBE = r'''
import http.client,json,socket,sys,time
ip,mp,wp,lp=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]),int(sys.argv[4]); r={}
try:
    s=socket.create_connection((ip,mp),timeout=2.0,source_address=("",lp)); s.settimeout(2.0); r["mav_tcp"]=len(s.recv(64))>0; s.close()
except Exception as e: r["mav_tcp"]=False; r["mav_err"]=type(e).__name__
try:
    h=http.client.HTTPConnection(ip,wp,timeout=2.0,source_address=("",lp+1)); h.request("GET","/login"); r["web"]=h.getresponse().status<400; h.close()
except Exception as e: r["web"]=False; r["web_err"]=type(e).__name__
print(json.dumps(r))
'''


def cc_usage():
    """what the companion computer has used so far: CPU seconds of its container (cgroup v2 or v1) and bytes on the C2
    link (both directions).  The controller's own iptables calls run on the host and are not in the CPU figure."""
    out = subprocess.run(["docker", "exec", CC, "sh", "-c",
                          "grep usage_usec /sys/fs/cgroup/cpu.stat 2>/dev/null || cat /sys/fs/cgroup/cpuacct/cpuacct.usage;"
                          " grep wlan1: /proc/net/dev"], capture_output=True, text=True, timeout=20).stdout.splitlines()
    cpu = int(out[0].split()[1]) / 1e6 if out[0].startswith("usage_usec") else int(out[0]) / 1e9
    f = out[1].split(":")[1].split()
    return {"t": time.time(), "cc_cpu_s": cpu, "c2_bytes": int(f[0]) + int(f[8])}


def resources(before, after):
    """per second, over the attack: the units of docs/s40_phys_budget.json"""
    dt = after["t"] - before["t"]
    return {"cc_cpu_s": round((after["cc_cpu_s"] - before["cc_cpu_s"]) / dt, 5),
            "c2_bytes_s": round((after["c2_bytes"] - before["c2_bytes"]) / dt, 1)}


def member_targets(mm):
    """the endpoints a member is told on the control channel right now"""
    ip = mm.param.get("ip_shuffle") if "ip_shuffle" in mm.active and mm.ips_mode == "move" else CC_IP
    mp = mm.param.get("mav_port_hop") if "mav_port_hop" in mm.active else MAV_PORT
    wp = mm.param.get("web_port_hop") if "web_port_hop" in mm.active else WEB_PORT
    return ip or CC_IP, int(mp or MAV_PORT), int(wp or WEB_PORT)


def member_loop(mm, lock, store, stop_evt):
    k = 0                                             # own local ports, so that the classifier's input leaves the probe out
    while not stop_evt.is_set():
        with lock:
            ip, mp, wp = member_targets(mm)
        t = time.time()
        r = subprocess.run(["docker", "exec", GCS, "python3", "-c", MEMBER_PROBE, ip, str(mp), str(wp), str(MEMBER_PORTS[2 * k])],
                           capture_output=True, text=True, timeout=20)
        try:
            p = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            p = {"error": r.stderr[-200:]}
        k = (k + 1) % (len(MEMBER_PORTS) // 2)           # a port comes back after 120 s, past TIME_WAIT (60 s)
        store.append({"t": t, "ip": ip, "mav_port": mp, "web_port": wp, **p})
        stop_evt.wait(max(0.0, MEMBER_EVERY_S - (time.time() - t)))


class PoissonMoves:
    """per keyed mover: moves at rate rho (a Poisson process whose rate follows rho).

    A changed rho rescales the remaining wait: next = now + (next - now) * old_rho / new_rho.  This is the time change of
    a unit-rate Poisson process, so the move count over [t0, t1] is Poisson(integral of rho dt), the simulator's model.
    The earlier rule redrew next = now + Exp(rho) at every change; update() runs before due() in the same window, so a
    rho that changes every window (the PPO arms) pushed every move into the future and none fired (diagnosed
    2026-12-28, docs/lab_notebook/2026-12-28_s41_result.md, F1).  A mover switched off (rho <= 0) forgets its schedule;
    switched on again it draws a fresh Exp(rho) wait."""

    def __init__(self, rng):
        self.rng, self.rho, self.next = rng, {}, {}

    def update(self, m, rho, now):
        if rho <= 0:
            self.rho.pop(m, None)
            self.next.pop(m, None)
        elif m not in self.rho:
            self.rho[m] = rho
            self.next[m] = now + self.rng.expovariate(rho)
        elif self.rho[m] != rho:
            self.next[m] = now + max(0.0, self.next[m] - now) * self.rho[m] / rho
            self.rho[m] = rho

    def due(self, now):
        out = []
        for m, t in list(self.next.items()):
            if now >= t:
                out.append(m)
                self.next[m] = now + self.rng.expovariate(self.rho[m])
        return out
