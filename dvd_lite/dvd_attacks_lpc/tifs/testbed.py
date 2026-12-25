"""Testbed I/O helpers (run on the WSL host as root): shell, container netns, SIM API, captures, FC ground truth.

Previously duplicated across collect_dvd_dataset.py, collect_campaigns.py and dvd_internal_mtd.py; those modules
now import from here.  (mtd_internal/measure_internal_mtd.py is a first-round script and keeps its own copies.)
"""
import json
import os
import signal
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .config import (ATTACKER, ATTACKER_IP, CC, CC_WIFI_IP, FC_IP, GCS, GCS_IP, INFRA, MAV_PORT, NET3, SIM_API,
                     SIM_BRIDGE, SIM_IP, SIM_NETWORK, STACK, WEB_PORT)


# ----------------------------------------------------------------------------- shell / containers
def sh(cmd: str, check: bool = False, timeout: Optional[float] = 300) -> subprocess.CompletedProcess:
    """Shell command; a default timeout keeps an unattended pipeline from hanging on a stuck docker exec.
    With TIFS_CMDLOG=<file.jsonl> (end-to-end runs) every attacker command (docker exec ... attacker) and every MTD
    command (nsenter / iptables / ip / tc) is appended verbatim with time, duration, rc and the output tail."""
    t0 = time.time()
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    _cmdlog(cmd, r, t0)
    if check and r.returncode != 0:
        raise RuntimeError(f"{cmd}: {r.stderr.strip()}")
    return r


def _cmdlog(cmd: str, r: subprocess.CompletedProcess, t0: float) -> None:
    path = os.environ.get("TIFS_CMDLOG")
    if not path:
        return
    if f" {ATTACKER} " in cmd and cmd.lstrip().startswith("docker exec"):
        who = "attacker"
    elif cmd.lstrip().startswith("nsenter") or any(w in cmd for w in ("iptables", " tc ", "ip addr", "ip route")):
        who = "mtd"
    else:
        return                                       # docker inspect, curl to the SIM API ...: not logged
    try:
        with open(path, "a") as f:
            f.write(json.dumps({"t": round(t0, 3), "who": who, **({"stack": STACK} if STACK else {}),
                                "cmd": cmd, "rc": r.returncode,
                                "dur_s": round(time.time() - t0, 3), "out": (r.stdout or "")[-400:],
                                "err": (r.stderr or "")[-200:]}) + "\n")
    except OSError:
        pass


def pid(container: str) -> str:
    return sh(f"docker inspect -f '{{{{.State.Pid}}}}' {container}", check=True).stdout.strip()


def ns(container: str, cmd: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run a host binary inside a container's network namespace (iptables, ip, tcpdump ...)."""
    return sh(f"nsenter -t {pid(container)} -n {cmd}", check=check)


def cc_pid() -> str:
    return pid(CC)


def bridge_iface() -> str:
    nid = sh(f"docker network inspect {SIM_NETWORK} -f '{{{{.Id}}}}'").stdout.strip()[:12]
    for cand in (SIM_BRIDGE, f"br-{nid}"):
        if sh(f"ip link show {cand}").returncode == 0:
            return cand
    raise RuntimeError("simulator bridge not found")


# ----------------------------------------------------------------------------- SIM API / vehicle preparation
def post(stage: str, timeout: float = 180):
    req = urllib.request.Request(f"{SIM_API}/{stage}", method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except Exception as e:
        return f"err:{e}"


def wait_heartbeat(timeout: int = 90) -> bool:
    """FC heartbeat seen by the GCS over the C2 Wi-Fi link (end-to-end check of the operating system)."""
    code = ("from pymavlink import mavutil as m\n"
            f"c=m.mavlink_connection('tcp:{CC_WIFI_IP}:5760',source_system=254)\n"
            "print(c.wait_heartbeat(timeout=%d) is not None)" % timeout)
    r = sh(f"docker exec {GCS} python3 -c \"{code}\"", timeout=timeout + 20)
    return "True" in r.stdout


def reattach_wifi() -> str:
    """A CC container restart drops its hwsim radio back to the host; re-attach it (idempotent)."""
    if STACK:                                       # extra stack: same steps, its own names / SSID (infra_stacks/)
        script = Path(__file__).resolve().parents[1] / "infra_stacks" / "reattach_wifi.sh"
        return sh(f"bash {script} {STACK}", timeout=90).stdout.strip()[-60:]
    return sh(f"bash {INFRA / 'reattach_cc_wifi.sh'}", timeout=90).stdout.strip()[-60:]


def prepare(context: str, log: Optional[Dict] = None) -> Dict:
    """Fresh SITL. ground = stage1 (powered, C2 up, on the pad); flight = + stage2 (arm, takeoff) + stage3 (AUTO)."""
    log = {} if log is None else log
    log["reset"] = post("reset", 60)
    time.sleep(3)
    log["stage1"] = post("stage1", 180)
    log["wifi_reattach"] = reattach_wifi()
    log["hb"] = wait_heartbeat()
    time.sleep(5)
    if context == "flight":
        log["stage2"] = post("stage2", 180)
        time.sleep(3)
        log["stage3"] = post("stage3", 180)
        time.sleep(8)                      # mission uploaded, AUTO leg running
    # 2026-12-23: a stage that failed (err:...) or no heartbeat makes the preparation not ok; callers mark the run
    # invalid (closed loop 2 had 4 runs whose stage3 timed out and the vehicle stayed in GUIDED with 1 mission item)
    log["ok"] = log.get("hb") is True and not any(str(v).startswith("err") for k, v in log.items() if k != "hb")
    return log


# ----------------------------------------------------------------------------- packet captures
def start_captures(rdir: Path) -> Tuple[List[subprocess.Popen], str]:
    """br.pcap = simulator bridge (attacker, CC, FC, SIM); wifi.pcap = CC wlan1 (C2 link to the GCS)."""
    br = bridge_iface()
    p1 = subprocess.Popen(["tcpdump", "-i", br, "-s", "512", "-U", "-w", str(rdir / "br.pcap")],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    p2 = subprocess.Popen(["nsenter", "-t", cc_pid(), "-n", "tcpdump", "-i", "wlan1", "-s", "512", "-U",
                           "-w", str(rdir / "wifi.pcap")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    return [p1, p2], br


def stop(procs: List[subprocess.Popen]) -> None:
    for p in procs:
        p.send_signal(signal.SIGINT)
    for p in procs:
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()


# ----------------------------------------------------------------------------- ground truth / attacker side
FC_STATE = r'''
import json,time
from pymavlink import mavutil
c=mavutil.mavlink_connection("tcp:127.0.0.1:5760",source_system=250,source_component=191)
hb=None;e=time.time()+8
while time.time()<e:
    x=c.recv_match(type="HEARTBEAT",blocking=True,timeout=1)
    if x and x.get_srcSystem()==1 and x.autopilot!=8: hb=x;break
c.mav.mission_request_list_send(1,1); mc=c.recv_match(type="MISSION_COUNT",blocking=True,timeout=3)
head=None
if mc:
    head=[]
    for i in range(min(mc.count,3)):
        c.mav.mission_request_int_send(1,1,i); it=c.recv_match(type="MISSION_ITEM_INT",blocking=True,timeout=2)
        head.append([it.x,it.y] if it and it.seq==i else None)
    c.mav.mission_ack_send(1,1,0)
print(json.dumps({"mode":hb.custom_mode if hb else None,"armed":bool(hb.base_mode&128) if hb else None,
                  "mission_count":mc.count if mc else None,"mission_head":head}))
'''


def fc_state() -> Dict:
    """Real vehicle state read on the CC loopback (not reachable by, and not affected by, the MTD rules)."""
    r = sh(f"docker exec {CC} python3 -c '{FC_STATE}'", timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return {"error": r.stderr[-200:]}


MISSION_CLEAR = r'''
import time
from pymavlink import mavutil
c=mavutil.mavlink_connection("tcp:127.0.0.1:5760",source_system=250,source_component=191)
c.wait_heartbeat(timeout=8)
c.mav.mission_clear_all_send(1,1)
a=c.recv_match(type="MISSION_ACK",blocking=True,timeout=3)
print(a.type if a else "noack")
'''


def mission_clear() -> str:
    """Clear the FC mission on the CC loopback (harness reset, not an attack): the SITL reset keeps the stored
    mission, so a ground cell after a successful waypoint_inject would start with the payload (2026-12-25, stack 3)"""
    r = sh(f"docker exec {CC} python3 -c '{MISSION_CLEAR}'", timeout=30)
    return (r.stdout or "").strip()[-40:]


def state_changed(before: Dict, after: Dict) -> Optional[bool]:
    """True / False when every field was read both times; None (unknown) if a read failed or timed out, so a
    missing MISSION_COUNT under load is not mistaken for a manipulated mission."""
    if "error" in before or "error" in after:
        return None
    keys = ("mode", "armed", "mission_count")
    if any(before.get(k) is None or after.get(k) is None for k in keys):
        changed = any(before.get(k) is not None and after.get(k) is not None and before[k] != after[k] for k in keys)
        return True if changed else None
    return any(before[k] != after[k] for k in keys)


def parse_events(stdout: str) -> Dict:
    """attack_lib.py JSON lines -> {connected, <end-event fields>, error}"""
    out = {}
    for line in stdout.splitlines():
        if not line.startswith("{"):
            continue
        e = json.loads(line)
        if e["event"] == "connected":
            out["connected"] = e.get("ok")
        elif e["event"] == "end":
            out.update({k: v for k, v in e.items() if k not in ("t", "attack", "event")})
        elif e["event"] == "error":
            out["error"] = e.get("error")
    return out


def learned_endpoints(log: Dict, known: Dict, net: str = "", skip=()) -> Dict:
    """The scripted attacker targets what its recon found (host with 5760 -> MAVLink, with 3000 -> web UI);
    if recon finds nothing new (e.g. the port moved) the last known endpoint is kept.
    net / skip: the scanned segment and its non-CC hosts (default the wired segment; a Wi-Fi member attacker,
    EVAL_CRITERIA 30, scans 192.168.13.0/24)."""
    known = dict(known)
    pre = (net or NET3) + "."
    skip = tuple(skip) or (FC_IP, GCS_IP, SIM_IP, ATTACKER_IP)
    for host, ports in (log.get("open_ports") or {}).items():
        if not host.startswith(pre) or host in skip:
            continue
        if MAV_PORT in ports:
            known["ATT_ROUTER"] = f"tcp:{host}:{MAV_PORT}"
        elif ATTACKER_PORT_RULE:
            moved = unknown_mav_port(ports)
            if moved:
                known["ATT_ROUTER"] = f"tcp:{host}:{moved}"
        if WEB_PORT in ports:
            known["ATT_WEB"] = f"http://{host}:{WEB_PORT}/login"
    # fingerprinting attacker (ATT_FINGERPRINT=1, EVAL_CRITERIA §16/§25d): a port that answers with a valid MAVLink
    # frame is the MAVLink endpoint, wherever it is (several hosts with one, e.g. an alias in its overlap: the last in
    # address order is taken; the attacker cannot tell which is current); a port that answers HTTP is the web UI
    for host, ports in (log.get("mavlink_ports") or {}).items():
        if ports and host.startswith(pre) and host not in skip:
            known["ATT_ROUTER"] = f"tcp:{host}:{ports[0]}"
    for host, ports in (log.get("http_ports") or {}).items():
        if ports and host.startswith(pre) and host not in skip:
            known["ATT_WEB"] = f"http://{host}:{ports[0]}/login"
    return known


# 2026-12-17: the kill-chain attacker takes an unknown open high port of the CC as the moved MAVLink endpoint (the
# rule the timing-race attacker, measure_timing.learn, already used).  Before this the kill-chain attacker could not
# find MAVLink on a hopped port at all, so port hopping switched on before the recon defeated it whatever the period.
# On by default from this date; TIFS_WEAK_PORT_LEARNING=1 restores the old attacker for comparisons.
KNOWN_SERVICES = {22, 554, 3000, 5762, 5763, 8000, 8554, 5770}
ATTACKER_PORT_RULE = os.environ.get("TIFS_WEAK_PORT_LEARNING") != "1"


def unknown_mav_port(ports):
    cand = sorted(p for p in ports if p not in KNOWN_SERVICES and p != MAV_PORT and p >= 1024)
    return cand[0] if cand else None


def env_flags(known: Dict) -> str:
    return " ".join(f"-e {k}={v}" for k, v in known.items())


_KILL_ATTACKS = ("import os,signal\n"
                 "for p in os.listdir('/proc'):\n"
                 " try:\n"
                 "  if p.isdigit() and b'attack_lib.py' in open('/proc/%s/cmdline'%p,'rb').read():\n"
                 "   os.kill(int(p),signal.SIGKILL)\n"
                 " except Exception:\n"
                 "  pass\n")


def kill_attacks() -> None:
    """Stop leftover attack_lib.py processes in the attacker container (its image has no pkill, so the earlier
    `pkill -f attack_lib.py` after a timeout did nothing)."""
    subprocess.run(["docker", "exec", ATTACKER, "python3", "-c", _KILL_ATTACKS], capture_output=True, timeout=30)


def run_attack(tech: str, dur: float, rate: Optional[float] = None, known: Optional[Dict] = None,
               extra_env: str = "") -> subprocess.CompletedProcess:
    rate_arg = "" if rate is None else f" --rate {rate:.3f}"
    return sh(f"docker exec {extra_env} {env_flags(known or {})} {ATTACKER} python3 /tmp/attack_lib.py {tech} "
              f"--duration {dur:.1f}{rate_arg}", timeout=dur + 240)
