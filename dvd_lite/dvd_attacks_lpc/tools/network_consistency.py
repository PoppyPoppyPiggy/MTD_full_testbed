#!/usr/bin/env python3
"""
Network consistency check: live DVD testbed vs. the network maps hard-coded in the code.

    sudo python3 tools/network_consistency.py            # report to stdout
    sudo python3 tools/network_consistency.py --json out.json

It probes the running testbed (docker network 'simulator', listening sockets in each
container netns, Wi-Fi interfaces, hostapd settings, mavlink-router endpoints) and
checks every service/decoy/VIP definition in:
  mtd/rl_environment_v10.py      SERVICES_CONFIG, DECOYS_CONFIG, VIP ranges in _init_services/shuffle
  mtd/iptables_mtd_controller.py DEFAULT_SERVICES, VIP/decoy pools
  modules/attacks/targets/targets.yml, mtd/config/mtd_config.yaml
Each finding says what the code assumes and what the testbed has.
"""
from __future__ import annotations

import argparse
import ast
import io
import contextlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]          # dvd_attacks_lpc/
NET = "simulator"


def sh(cmd, timeout=30):
    return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout).stdout


def probe():
    net = json.loads(sh(f"docker network inspect {NET}") or "[]")
    if not net:
        sys.exit("docker network 'simulator' not found: start DVD first")
    net = net[0]
    hosts = {}
    for c in net["Containers"].values():
        name, ip = c["Name"], c["IPv4Address"].split("/")[0]
        p = sh(f"docker inspect -f '{{{{.State.Pid}}}}' {name}").strip()
        socks = set()
        for line in sh(f"nsenter -t {p} -n ss -lntuH").splitlines():
            f = line.split()
            if len(f) < 5:
                continue
            proto, local = f[0], f[4]
            addr, port = local.rsplit(":", 1)
            if addr.startswith("127.") or addr in ("[::1]",):
                continue
            socks.add((proto, int(port)))
        wlan = {}
        for l in sh(f"nsenter -t {p} -n ip -br -4 addr").splitlines():
            f = l.split()
            if f and f[0].startswith("wlan"):
                wlan[f[0]] = f[2].split("/")[0] if len(f) > 2 else None
        hosts[name] = {"ip": ip, "listen": sorted(socks), "wlan": wlan}
    subnet = net["IPAM"]["Config"][0]["Subnet"]
    bridge = net["Options"].get("com.docker.network.bridge.name", "")
    hostapd = sh("docker exec companion-computer-lite sh -c \"grep -Ev '^#|^$' /etc/hostapd.conf\" 2>/dev/null")
    router = sh("docker exec companion-computer-lite sh -c \"ps -eo args | grep [m]avlink-routerd\" 2>/dev/null").strip()
    return {"subnet": subnet, "bridge": bridge, "hosts": hosts,
            "hostapd": dict(l.split("=", 1) for l in hostapd.splitlines() if "=" in l),
            "mavlink_router": router}


def load_code_maps():
    sys.path.insert(0, str(ROOT / "mtd"))
    with contextlib.redirect_stdout(io.StringIO()):
        import rl_environment_v10 as env
    maps = {"rl_environment_v10.SERVICES_CONFIG": env.SERVICES_CONFIG,
            "rl_environment_v10.DECOYS_CONFIG": env.DECOYS_CONFIG}
    src = (ROOT / "mtd" / "iptables_mtd_controller.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    consts = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            try:
                consts[node.targets[0].id] = ast.literal_eval(node.value)
            except Exception:
                pass
    maps["iptables_mtd_controller.DEFAULT_SERVICES"] = consts.get("DEFAULT_SERVICES", {})
    pools = {
        "rl_environment_v10 service VIP pool": (200, 249),
        "rl_environment_v10 decoy VIP pool": (180, 198),
        "iptables_mtd_controller VIP pool": (consts.get("VIP_POOL_START"), consts.get("VIP_POOL_END")),
        "iptables_mtd_controller decoy pool": (consts.get("DECOY_IP_START"), consts.get("DECOY_IP_END")),
    }
    hard = re.findall(r'"(10\.13\.0\.\d+:\d+)"', src)
    yml = {}
    for f in ("modules/attacks/targets/targets.yml", "mtd/config/mtd_config.yaml"):
        try:
            import yaml
            yml[f] = yaml.safe_load((ROOT / f).read_text(encoding="utf-8"))
        except Exception as e:
            yml[f] = {"_error": str(e)}
    return maps, pools, hard, yml


def check(live, maps, pools, hard, yml):
    by_ip = {h["ip"]: (n, h) for n, h in live["hosts"].items()}
    findings = []

    def add(sev, where, msg):
        findings.append({"severity": sev, "where": where, "finding": msg})

    for mname, services in maps.items():
        for svc, cfg in services.items():
            ip, port, proto = cfg.get("real_ip"), cfg.get("real_port"), cfg.get("protocol", "tcp")
            is_decoy = cfg.get("is_decoy") or "DECOYS" in mname
            if ip not in by_ip:
                add("decoy-missing" if is_decoy else "ERROR", f"{mname}[{svc}]",
                    f"{ip}:{port}/{proto} -> no container has {ip} on {live['subnet']}")
                continue
            name, h = by_ip[ip]
            if (proto, port) not in {(p, q) for p, q in h["listen"]}:
                have = ", ".join(f"{p}/{q}" for p, q in h["listen"]) or "nothing"
                add("ERROR", f"{mname}[{svc}]", f"{ip}={name} does not listen on {proto}/{port} (listens: {have})")
            else:
                add("ok", f"{mname}[{svc}]", f"{ip}:{port}/{proto} = {name}")

    real_last = {int(h["ip"].rsplit(".", 1)[1]): n for n, h in live["hosts"].items()}
    for pname, (a, b) in pools.items():
        if a is None:
            continue
        clash = {k: v for k, v in real_last.items() if a <= k <= b}
        if clash:
            add("ERROR", pname, f"10.13.0.{a}-{b} overlaps live hosts {clash}: a shuffled VIP can shadow a real host")
    ranges = [(n, r) for n, r in pools.items() if r[0] is not None]
    for i in range(len(ranges)):
        for j in range(i + 1, len(ranges)):
            (n1, (a1, b1)), (n2, (a2, b2)) = ranges[i], ranges[j]
            if a1 <= b2 and a2 <= b1:
                add("WARN", f"{n1} / {n2}", f"pools overlap ({a1}-{b1} vs {a2}-{b2})")
    for hp in sorted(set(hard)):
        ip, port = hp.split(":")
        if ip in by_ip and not any(q == int(port) for _, q in by_ip[ip][1]["listen"]):
            add("WARN", "iptables_mtd_controller literal", f"{hp} hard-coded but not listening (needs stage1?)")

    if live["bridge"] != "br-simulator":
        add("ERROR", "docker network", f"bridge is '{live['bridge']}', controller uses DOCKER_BRIDGE=br-simulator")
    wifi = {n: h["wlan"] for n, h in live["hosts"].items() if h["wlan"]}
    if wifi:
        add("WARN", "plane mismatch",
            f"C2 runs on Wi-Fi {wifi} (hostapd ch {live['hostapd'].get('channel')}, "
            f"802.11w={'on' if live['hostapd'].get('ieee80211w') in ('1', '2') else 'off'}), "
            "but every MTD action rewrites DNAT on the wired bridge; MTD never touches the C2 path")
    if live["mavlink_router"]:
        eps = re.findall(r"-e (\S+)", live["mavlink_router"])
        for ep in eps:
            ip = ep.split(":")[0]
            if ip.startswith("10.13.0.") and ip not in by_ip:
                add("WARN", "mavlink-router endpoint", f"{ep} has no host on {live['subnet']}")
    for f, y in yml.items():
        text = json.dumps(y)
        for ip in set(re.findall(r"10\.13\.0\.\d+", text)):
            if ip not in by_ip:
                add("WARN", f, f"references {ip}, which no container has")
    return findings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    a = ap.parse_args()
    live = probe()
    maps, pools, hard, yml = load_code_maps()
    f = check(live, maps, pools, hard, yml)
    print(f"live: subnet {live['subnet']} bridge {live['bridge']}")
    for n, h in sorted(live["hosts"].items(), key=lambda x: x[1]["ip"]):
        print(f"  {h['ip']:12s} {n:30s} listen={','.join(f'{p}/{q}' for p, q in h['listen']) or '-'} wlan={h['wlan'] or '-'}")
    order = {"ERROR": 0, "WARN": 1, "decoy-missing": 2, "ok": 3}
    for x in sorted(f, key=lambda x: order[x["severity"]]):
        print(f"[{x['severity']:13s}] {x['where']}: {x['finding']}")
    n = {k: sum(1 for x in f if x["severity"] == k) for k in order}
    print("summary:", n)
    if a.json:
        Path(a.json).write_text(json.dumps({"live": live, "findings": f}, indent=2, default=list))


if __name__ == "__main__":
    main()
