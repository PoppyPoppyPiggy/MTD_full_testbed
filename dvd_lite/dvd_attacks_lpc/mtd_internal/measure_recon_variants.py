#!/usr/bin/env python3
"""
EVAL_CRITERIA §16 a-b (registered 2026-12-23 before the run): recon by protocol fingerprinting, and how the deployed
CTI sees each kind of recon.  Wi-Fi member attacker (TIFS_EXTRA_ALLOW), vehicle in flight, stack 0.  (root, .venv_gpu)

  a  ident   both port hops at 1.0 (synchronised schedule); per rep one full recon with ATT_FINGERPRINT=1.  From the same
             scan: the port-number rule (testbed.unknown_mav_port) and the fingerprint rule (ports whose unsolicited
             bytes decode as MAVLink).  Truth = the mav hop port in force at the scan end (or the previous one within
             the overlap).  Then scan time per range: 1-16000, 20000-59999, 1-65535.
  b  cti     no MTD; per rep 20 s benign, the recon variant, 15 s after; captures as in the closed loop (Featurizer on the
             bridge and the CC wlan1), deployed pooled hier CTI, infer_batch over the 1 s windows.  Variants: full (the
             closed-loop recon), fingerprint, slow (-T3 --max-rate 300, 1-65535), passive (the attacker's radio in
             monitor mode on the BSS for 60 s, nothing sent).  Detection window: top class not benign and
             P(benign) < 0.5 (closed-loop threshold rule).

usage: measure_recon_variants.py --part a|b --reps N --out FILE [--attacker-ip 192.168.13.15]
"""
import argparse
import json
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT), str(ROOT / "cti"), str(ROOT / "mtd")]
from multi_mtd import MultiMTD  # noqa: E402
from tifs import wifi_attacker as wa  # noqa: E402
from tifs.config import CC_WIFI_IP, EXTRA_ALLOW, MECHS  # noqa: E402
from tifs.hop import HOP_OVERLAP_S, HOP_SCHEDULE  # noqa: E402
from tifs.provenance import provenance  # noqa: E402
from tifs.testbed import cc_pid, parse_events, prepare, run_attack, sh, start_captures, stop, unknown_mav_port  # noqa

BASE_ENV = (f"-e ATT_WORDLIST=dvd -e ATT_RECON_NET=192.168.13.0/24 -e ATT_RECON_HOSTS={CC_WIFI_IP} "
            f"-e ATT_SCAN=full -e ATT_SCAN_HOST={CC_WIFI_IP}")
VARIANTS = {"full": ("", 30), "fingerprint": ("-e ATT_FINGERPRINT=1", 30),
            "slow": ("-e ATT_FINGERPRINT=1 -e 'ATT_SCAN_TIMING=-T3 --max-rate 300'", 160)}
KILL_TCPDUMP = "for p in /proc/[0-9]*; do grep -q tcpdump $p/cmdline 2>/dev/null && kill ${p#/proc/}; done; sleep 1; true"
CTI_DIR = "/home/user/tifs/e2e/e2e_20261217/results/cti_live_pooled"


STATIC_CC_PORTS = {22, 554}       # always open on the CC (every full scan in closed loop 2 found them)


def join_ok(j):
    return bool(j and j.get("associated") and (j.get("ping_replies") or j.get("reach")))


def scan_ok(log, cc, rng="1-65535"):
    """the scan ran and reached the CC: an end event without error and, when the range covers them, the static
    CC ports in the result"""
    if not log or log.get("error"):
        return False
    lo, hi = (int(v) for v in rng.split("-"))
    need = {p for p in STATIC_CC_PORTS if lo <= p <= hi}
    return need <= set(cc or [])


def recon(env, dur):
    t0 = time.time()
    r = run_attack("recon_scan", dur, 1.0, wa.endpoints(), extra_env=f"{BASE_ENV} {env}")
    log = parse_events(r.stdout)
    return log, t0, time.time()


def mav_truth(mm, t_end):
    mv = [e for e in mm.log if e.get("mech") == "mav_port_hop" and e.get("what") == "move" and e["t"] <= t_end]
    ok = {mv[-1]["port"]} if mv else set()
    if len(mv) >= 2 and t_end - mv[-1]["t"] <= HOP_OVERLAP_S:
        ok.add(mv[-2]["port"])
    return sorted(ok)


def part_a(x, res, out):
    prepare("flight")
    mm = MultiMTD(in_flight=True)
    mm.revert_all()
    j = wa.join(ip=x.attacker_ip)
    res["join"] = j
    a = [0.0] * len(MECHS)
    a[MECHS.index("mav_port_hop")] = a[MECHS.index("web_port_hop")] = 1.0
    # the defender steps every second, as in the closed loop (the hop schedule moves inside MultiMTD.step)
    halt = threading.Event()

    def stepper():
        while not halt.is_set():
            mm.step(a)
            time.sleep(1.0)
    th = threading.Thread(target=stepper, daemon=True)
    th.start()
    time.sleep(2)
    plan = [("1-65535", r) for r in range(x.reps)] + [(rg, r) for rg in ("1-16000", "20000-59999") for r in range(3)]
    rng = random.Random(1600)
    for rg, r in plan:
        time.sleep(rng.uniform(0, 20))               # phase of the scan against the 20 s hop slots
        log, t0, t1 = recon(f"-e ATT_FINGERPRINT=1 -e ATT_SCAN_PORTS={rg}", 30)
        cc = sorted((log.get("open_ports") or {}).get(CC_WIFI_IP) or [])
        truth = mav_truth(mm, t1)
        pr = unknown_mav_port(cc)
        fp = (log.get("mavlink_ports") or {}).get(CC_WIFI_IP) or []
        row = {"range": rg, "rep": r, "t_start": t0, "t_end": t1, "elapsed_s": round(t1 - t0, 2),
               "t_fingerprint_s": log.get("t_fingerprint_s"), "open_cc": cc, "truth_mav_ports": truth,
               "port_rule_choice": pr, "port_rule_correct": pr in truth if truth else None,
               "fingerprint_mav_ports": fp, "fingerprint_correct": (bool(fp) and set(fp) <= set(truth)) if truth else None,
               "found_hop_port": bool(set(cc) & set(truth)), "fingerprint": log.get("fingerprint"),
               "error": log.get("error")}
        why = [] if join_ok(j) else ["attacker not associated / not reaching the CC"]
        why += [] if scan_ok(log, cc, rg) else ["scan did not run or did not reach the CC"]
        row.update(valid=not why, why=why)
        res["rows"].append(row)
        out.write_text(json.dumps(res, indent=1, default=str))
        print(f"{rg:12s} r{r} {row['elapsed_s']:6.1f}s open={cc} truth={truth} port_rule={pr} "
              f"fp={fp} ok_rule={row['port_rule_correct']} ok_fp={row['fingerprint_correct']}", flush=True)
    halt.set()
    th.join(timeout=5)
    mm.revert_all()
    wa.leave()


def passive(dur):
    """the attacker's radio (wlan3) leaves the BSS and listens in monitor mode on its frequency: nothing is sent"""
    freq = 2437
    for line in sh("docker exec companion-computer-lite hostapd_cli status").stdout.splitlines():
        if line.startswith("freq="):
            freq = int(line.split("=")[1])
    wa.leave()
    ax = lambda c: sh(f"docker exec attacker sh -c {json.dumps(c)}", timeout=60)  # noqa: E731
    ax(f"ip link set wlan3 down; iw dev wlan3 set type monitor; ip link set wlan3 up; iw dev wlan3 set freq {freq}")
    info = ax("iw dev wlan3 info").stdout
    ax("rm -f /tmp/passive.pcap; true")
    sh("docker exec -d attacker tcpdump -i wlan3 -U -w /tmp/passive.pcap")
    t0 = time.time()
    time.sleep(dur)
    t1 = time.time()
    ax(KILL_TCPDUMP)
    n = ax("tcpdump -r /tmp/passive.pcap 2>/dev/null | wc -l").stdout.strip()
    tx = ax("cat /sys/class/net/wlan3/statistics/tx_packets").stdout.strip()
    ax("ip link set wlan3 down; iw dev wlan3 set type managed; ip link set wlan3 up; true")
    return {"monitor": info, "frames_captured": n, "tx_packets_counter": tx}, t0, t1


def part_b(x, res, out):
    import numpy as np
    from closed_loop import live_capture
    from live_cti_hier import LiveCTIHier
    from tifs.features import Featurizer
    cti = LiveCTIHier(CTI_DIR)
    res["cti_dir"] = CTI_DIR
    order = []
    for r in range(x.reps):
        v = ["full", "fingerprint", "slow", "passive"]
        random.Random(1610 + r).shuffle(v)
        order += [(r, k) for k in v]
    res["plan"] = order
    for r, var in order:
        prepare("flight")
        MultiMTD(in_flight=True).revert_all()
        j = wa.join(ip=x.attacker_ip)
        rdir = Path(x.out).parent / f"cap_{var}_r{r}"
        rdir.mkdir(parents=True, exist_ok=True)
        procs, br = start_captures(rdir)
        t0 = time.time()
        fz, lock, stop_evt, ev = Featurizer(t0), threading.Lock(), threading.Event(), []
        caps = [threading.Thread(target=live_capture, daemon=True, args=(
                    fz, lock, ["tcpdump", "-i", br, "-s", "512", "-U", "-w", "-"], "br", stop_evt, ev)),
                threading.Thread(target=live_capture, daemon=True, args=(
                    fz, lock, ["nsenter", "-t", cc_pid(), "-n", "tcpdump", "-i", "wlan1", "-s", "512", "-U", "-w", "-"],
                    "wifi", stop_evt, ev))]
        for c in caps:
            c.start()
        time.sleep(20)
        if var == "passive":
            extra, ts, te = passive(60)
        else:
            env, dur = VARIANTS[var]
            log, ts, te = recon(env, dur)
            extra = {"open_cc": (log.get("open_ports") or {}).get(CC_WIFI_IP), "error": log.get("error"),
                     "t_fingerprint_s": log.get("t_fingerprint_s")}
        time.sleep(15)
        stop_evt.set()
        stop(procs)
        with lock:
            n_w = int(time.time() - t0) - 1
            rows = [fz.row(w) for w in range(n_w)]
        df = cti.infer_batch(rows)
        pt = [c for c in df.columns if c.startswith("pt_")]
        top = df[pt].idxmax(axis=1).str[3:]
        det = (top != "benign") & (df["pt_benign"] < 0.5)
        w_s, w_e = int(ts - t0), int(te - t0)
        during = det.iloc[w_s:w_e + 1]
        first = next((w for w in range(w_s, len(det)) if det.iloc[w]), None)
        rec = df["pt_recon_scan"] if "pt_recon_scan" in df else None
        end_vis = None
        if rec is not None:
            end_vis = next((w for w in range(w_e, len(df)) if rec.iloc[w] < 0.5), None)
        row = {"variant": var, "rep": r, "join": j, "t0": t0, "t_recon_start": ts, "t_recon_end": te,
               "recon_s": round(te - ts, 1), "windows": len(df), "benign_windows_alarm": int(det.iloc[:w_s].sum()),
               "detect_frac_during": round(float(during.mean()), 3) if len(during) else None,
               "first_detect_delay_s": None if first is None else first - w_s,
               "recon_prob_below_half_after_end_s": None if end_vis is None else end_vis - w_e,
               "top_during": top.iloc[w_s:w_e + 1].value_counts().to_dict(), "capture_events": ev, **extra}
        why = [] if join_ok(j) else ["attacker not associated / not reaching the CC"]
        if var == "passive":
            if "monitor" not in str(extra.get("monitor")) or not str(extra.get("frames_captured", "0")).strip("0"):
                why.append("radio not in monitor mode or no frame captured")
        elif not scan_ok({"error": extra.get("error")}, extra.get("open_cc")):
            why.append("scan did not run or did not reach the CC")
        row.update(valid=not why, why=why)
        res["rows"].append(row)
        out.write_text(json.dumps(res, indent=1, default=str))
        print(f"{var:12s} r{r} recon {row['recon_s']}s det {row['detect_frac_during']} first {row['first_detect_delay_s']}"
              f" end {row['recon_prob_below_half_after_end_s']} benign_alarm {row['benign_windows_alarm']}", flush=True)
        wa.leave()
        _ = np


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", required=True, choices=["a", "b"])
    ap.add_argument("--reps", type=int, default=10)
    ap.add_argument("--attacker-ip", default="192.168.13.15")
    ap.add_argument("--out", required=True)
    x = ap.parse_args()
    if x.attacker_ip not in EXTRA_ALLOW:
        ap.error("--attacker-ip must be in TIFS_EXTRA_ALLOW")
    if x.part == "a" and not HOP_SCHEDULE:
        ap.error("part a needs TIFS_HOP_SCHEDULE=1")
    out = Path(x.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    res = {"registered": "EVAL_CRITERIA §16 (2026-12-23)", "part": x.part, "provenance": [provenance(args=vars(x))],
           "rows": []}
    sh(f"docker cp {ROOT / 'cti' / 'attack_lib.py'} attacker:/tmp/attack_lib.py")
    (part_a if x.part == "a" else part_b)(x, res, out)
    prepare("ground")


if __name__ == "__main__":
    main()
