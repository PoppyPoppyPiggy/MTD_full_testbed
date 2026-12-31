#!/usr/bin/env python3
"""Integration test of the MTD and the seeker with real packets, without DVD: root, nmap, iptables, pymavlink.

Two network namespaces stand in for the companion computer (10.13.0.3: MAVLink on 5760, web login on 3000) and the
attacker (10.13.0.240).  The production code runs unchanged: a small `docker` stand-in on the PATH sends its docker
exec / inspect / cp calls to the namespaces.  The "vehicle" is one decoy process used as a single real vehicle.

What it can show: moves, scans, decoys and the attacker's reactions work together.  What it cannot show: rates for the
paper.  There is no autopilot, no Wi-Fi, no C2 traffic and no CTI, and the MTD is driven by fixed rates.

  netns_testbed.py                    every arm of ARMS at the same time, one table
  netns_testbed.py --arm NAME --out DIR   one arm (inside its own mount and network namespace)
"""
import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATH3 = ["recon_scan", "mavlink_fingerprint", "mode_inject"]          # SC2
# name: (moves per second of MAVLink port, address; decoy intensity; environment; attacker level, None = A2)
ARMS = {
    "none_L0": (0, 0, 0, {}, 0),
    "none_L3": (0, 0, 0, {}, 3),
    "hop_L0": (1 / 30, 0, 0, {}, 0),
    "hop_A2": (1 / 30, 0, 0, {}, None),
    "hop_L3": (1 / 30, 0, 0, {}, 3),
    "hop_ip_L3": (1 / 30, 1 / 30, 0, {}, 3),
    "hop_onedecoy_L2": (1 / 30, 0, 1.0, {}, 2),
    "hop_onedecoy_L3": (1 / 30, 0, 1.0, {}, 3),
    "hop_pool_L3": (1 / 30, 0, 0.5, {"TIFS_DECOY_MODE": "pool"}, 3),
    "hop_pool_L4": (1 / 30, 0, 0.5, {"TIFS_DECOY_MODE": "pool"}, 4),
    "swap_pool_L3": (1 / 30, 0, 0.5, {"TIFS_DECOY_MODE": "pool", "TIFS_HOP_TARGET": "decoy"}, 3),
}
DOCKER = r'''#!/usr/bin/env python3
import os, subprocess, sys
a = sys.argv[1:]
pid = lambda c: open(f"/tmp/pids/{c}").read().strip()
if a[0] == "inspect":
    print(pid(a[-1])); sys.exit(0)
if a[0] == "cp":
    src, dst = (x.split(":", 1)[-1] for x in a[1:3])
    sys.exit(subprocess.call(["cp", src, dst]))
a, env, detach = a[1:], {}, False
while a[0].startswith("-"):
    if a[0] == "-e":
        k, _, v = a[1].partition("="); env[k] = v; a = a[2:]
    else:
        detach |= a[0] == "-d"; a = a[1:]
cmd = ["nsenter", "-t", pid(a[0]), "-n"] + a[1:]
if detach:
    subprocess.Popen(cmd, env={**os.environ, **env}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True); sys.exit(0)
sys.exit(subprocess.call(cmd, env={**os.environ, **env}))
'''
VEHICLE = r'''
import sys
sys.path.insert(0, sys.argv.pop(1))
import mavlink_decoy_twin as d
d.dialled_port = lambda conn: 5760          # one vehicle, whatever port the client dialled
d.main()
'''
WEB = r'''
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"<form action=/login>")
    def log_message(self, *a): pass
http.server.ThreadingHTTPServer(("0.0.0.0", 3000), H).serve_forever()
'''


def sh(cmd):
    subprocess.run(cmd, shell=True, check=True)


def build():
    """namespaces, addresses, the docker stand-in and the services"""
    # the real ~/tifs (key, results) is hidden behind an empty one for this process tree only
    sh("mkdir -p /home/user/tifs && mount -t tmpfs tmpfs /home/user/tifs && "
       "touch /home/user/tifs/harness_v3.enabled")
    sh("mount -t tmpfs tmpfs /tmp && mkdir -p /tmp/pids /tmp/bin")
    Path("/tmp/bin/docker").write_text(DOCKER)
    os.chmod("/tmp/bin/docker", 0o755)
    os.environ["PATH"] = "/tmp/bin:" + os.environ["PATH"]
    sh("ip link set lo up; ip link add br-simulator type bridge; ip link set br-simulator up")
    for name, short, ip in (("companion-computer-lite", "cc", 3), ("attacker", "att", 240)):
        p = subprocess.Popen(["unshare", "-n", "sleep", "3600"])
        time.sleep(0.3)
        Path(f"/tmp/pids/{name}").write_text(str(p.pid))
        sh(f"ip link add v{short} type veth peer name eth0 netns {p.pid}; ip link set v{short} master br-simulator up")
        sh(f"nsenter -t {p.pid} -n sh -c 'ip link set lo up; ip link set eth0 up; ip addr add 10.13.0.{ip}/24 dev eth0'")
    # harness v3 also moves the Wi-Fi address: an unused interface takes those commands
    sh("docker exec companion-computer-lite sh -c 'ip link add wlan1 type bridge; ip link set wlan1 up; "
       "ip addr add 192.168.13.1/24 dev wlan1'")
    cc = "docker exec -d companion-computer-lite python3"
    Path("/tmp/vehicle.py").write_text(VEHICLE)
    Path("/tmp/web.py").write_text(WEB)
    sh(f"{cc} /tmp/vehicle.py {ROOT / 'mtd_internal'} --port 5760 --log /tmp/vehicle.jsonl")
    sh(f"{cc} /tmp/web.py")
    sh(f"cp {ROOT / 'cti' / 'attack_lib.py'} /tmp/attack_lib.py")
    time.sleep(1.5)


def run_arm(name, out, window):
    rate_port, rate_ip, u, env, level = ARMS[name]
    os.environ.update(env, TIFS_HOP_SCHEDULE="1", TIFS_IPS_MODE="move", TIFS_STATIC_INTENSITY="prob")
    build()
    sys.path[:0] = [str(ROOT), str(ROOT / "mtd_internal"), str(ROOT / "mtd")]
    from multi_mtd import MultiMTD
    from tifs import scenario_runner as sr
    from tifs.attacker.seeker import run_steps_seeker
    from tifs.config import MECHS
    from tifs.metrics.progress import attack_progress, knowledge_validity
    movers = {"mav_port_hop": rate_port, "ip_shuffle": rate_ip}
    mm = MultiMTD(in_flight=True, event_moves=[m for m, r in movers.items() if r])
    mm.start_decoy_pool()
    stop, rng = threading.Event(), random.Random(3)
    vec = [0.0] * len(MECHS)
    for m, r in movers.items():
        vec[MECHS.index(m)] = 1.0 if r else 0.0
    vec[MECHS.index("mav_decoy")] = u
    meta = {"path": PATH3, "window_s": window, "steps": [], "attacker": {}, "arm": name, "mtd_error": None}

    def defend():
        due = {m: time.time() + rng.expovariate(r) for m, r in movers.items() if r}
        try:
            while not stop.is_set():
                mm.step(vec)
                for m, t in due.items():
                    if time.time() >= t:
                        mm.move_now(m)
                        due[m] = time.time() + rng.expovariate(movers[m])
                stop.wait(1.0)
        except Exception as e:  # noqa: BLE001
            meta["mtd_error"] = repr(e)
    th = threading.Thread(target=defend)
    th.start()
    time.sleep(5)
    if level is None:
        sr.A2_TIME_BUDGET_S = window
        t0 = time.time()
        sr.run_steps(PATH3, random.Random(1), meta["steps"], profile="A2")
        meta["attacker"] = {"t_start": t0, "t_end": time.time(), "ended": "path_done"}
    else:
        run_steps_seeker(PATH3, random.Random(1), meta["steps"], budget_s=window, level=level, record=meta["attacker"])
    stop.set()
    th.join()
    meta["mtd_actions"] = list(mm.log)
    mm.revert_all()
    meta["summary"] = {**attack_progress(meta), "knowledge": knowledge_validity(meta).get("mavlink"), "ended": meta["attacker"]["ended"],
                       "moves": sum(e["what"] == "move" and e["mech"] in movers for e in mm.log),
                       "swaps": sum(e["what"] == "swap" for e in mm.log), "mtd_error": meta["mtd_error"]}
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps(meta, indent=1, default=str))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=list(ARMS))
    ap.add_argument("--only", default="", help="comma separated arms (default: all)")
    ap.add_argument("--out", default="")
    ap.add_argument("--window", type=float, default=150.0)
    a = ap.parse_args()
    if a.arm:
        return run_arm(a.arm, Path(a.out), a.window)
    out = Path(a.out or tempfile.mkdtemp(prefix="netns_", dir="/var/tmp"))
    names = [n for n in a.only.split(",") if n] or list(ARMS)
    out.mkdir(parents=True, exist_ok=True)
    procs = {n: subprocess.Popen(["unshare", "-n", "-m", "-p", "--fork", "--kill-child", "--mount-proc",
                                  sys.executable, __file__, "--arm", n, "--out", str(out), "--window", str(a.window)],
                                 stdout=open(out / f"{n}.log", "w"), stderr=subprocess.STDOUT) for n in names}
    for n, p in procs.items():
        rc = p.wait()
        f = out / f"{n}.json"
        s = json.loads(f.read_text())["summary"] if f.exists() else None
        print(f"{n:16s} rc={rc}", json.dumps({k: s.get(k) for k in (
            "deepest_stage", "progress", "time_to_stage", "ended", "attempts", "decoy_attempts", "t_on_decoys_s", "rescans",
            "t_rescans_s", "knowledge", "moves", "swaps", "mtd_error")}) if s else (out / f"{n}.log").read_text()[-900:])
    print("details:", out)


if __name__ == "__main__":
    main()
