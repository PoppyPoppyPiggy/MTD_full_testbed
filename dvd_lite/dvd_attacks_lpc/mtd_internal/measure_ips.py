#!/usr/bin/env python3
"""
EVAL_CRITERIA §23: keyed ip_shuffle measurements on the DVD-lite testbed (WSL host, root, testbed lock held).

  m1  cost of the keyed move with a key-holding GCS that follows it (TIFS_IPS_MODE=move semantics):
      per level, chunks of CHUNK s in flight; C2 both directions with addresses (tifs.probes.c2_addr_monitor), a
      member TCP client on the current alias (tifs.probes.ips_member_monitor), CC CPU and C2 bytes as in
      measure_mtd_resources.  Rows: mech "ip_shuffle_move", level, context, the RESOURCES, c2_gap_s, per-move delays.
  m3  outsider relearn of the moved address: at a random phase, the attacker sweeps the /24 on the service ports
      (nmap -sS -T4); duration, the aliases found, and whether a found alias still accepts NEW connections when the
      sweep ends (current alias, or the previous one inside its overlap).
  m2  effect separation against the outsider with an A2 re-scan: specs none, ip_shuffle_block@1.0,
      ip_shuffle_move@{levels}, ip_shuffle@1.0 (registered design); each attempt = recon (recorded h) -> technique
      on the learned endpoints; one retry after a fresh recon.  The mechanism keeps moving during the cell.

Outputs under --out (default ~/tifs/results/ips23): m1_rows.json, m3_rows.json, m2_rows.json (append/resume).
"""
import argparse
import json
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import multi_mtd  # noqa: E402
from multi_mtd import MultiMTD  # noqa: E402
from measure_mtd_resources import cg_usage, link_bytes, self_cpu  # noqa: E402
from tifs.config import (ATTACKER, CC, CC_IP, CC_WIFI_IP, FC, FC_IP, GCS_IP, HARNESS_VERSION, MAV_PORT,  # noqa: E402
                         MECHS, NET3, RESULTS, SIM_IP, WEB_PORT, move_period_s)
from tifs.hop import IPS_RANGES, load_key  # noqa: E402
from tifs.probes import c2_addr_monitor, ips_member_monitor  # noqa: E402
from tifs.scenario_runner import attack_status, step_achieved  # noqa: E402
from tifs.taxonomy import CHANGES_VEHICLE  # noqa: E402
from tifs.testbed import fc_state, kill_attacks, learned_endpoints, parse_events, prepare, run_attack, sh, state_changed  # noqa: E402

C2_IMPAIRED_GAP_S = 2.0          # tifs/attacks/success.py: two consecutive 1 Hz heartbeats missing
MEMBER_STEP_S = 0.5
SWEEP_PORTS = "22,554,3000,5760,8554"


def vec(level):
    a = [0.0] * len(MECHS)
    a[MECHS.index("ip_shuffle")] = level
    return a


class Stepper:
    """keeps calling mm.step(a) every 0.2 s in a thread (the mechanism must keep moving during measurements)"""

    def __init__(self, mm, a):
        self.mm, self.a, self.stop = mm, a, threading.Event()
        self.th = threading.Thread(target=self.run, daemon=True)

    def run(self):
        while not self.stop.is_set():
            self.mm.step(self.a)
            time.sleep(0.2)

    def __enter__(self):
        self.mm.step(self.a)
        self.th.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.th.join(timeout=10)


def load(p):
    return json.loads(p.read_text()) if p.exists() else {"rows": []}


def save(p, d):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, default=str))
    tmp.replace(p)


# ------------------------------------------------------------------------------------------------ M1
def alive_intervals(moves, t_end):
    """wifi alias -> [t_on, t_off): alias j is assigned at move j and deleted at move j+2 (multi_mtd._ips_move)"""
    out = []
    for j, m in enumerate(moves):
        off = moves[j + 2]["t"] if j + 2 < len(moves) else t_end
        out.append((m["wifi_service_ip"], m["t"], off))
    return out


def analyse_m1(c2, mem, moves, t0, t1):
    grid = np.arange(t0, t1, MEMBER_STEP_S)
    down = np.zeros(len(grid), dtype=bool)
    hb = sorted(c2.get("hb") or [])
    gaps = [b - a for a, b in zip(hb, hb[1:]) if a >= t0]
    if hb:
        gaps.append(t1 - hb[-1])
    for a, b in zip(hb, hb[1:]):
        if b - a > C2_IMPAIRED_GAP_S:
            down |= (grid >= a + 1.0) & (grid < b)
    # uplink to an address the CC no longer has (MAVProxy stuck on a deleted alias)
    alive = alive_intervals(moves, t1)
    ups = c2.get("up_dst") or []
    dead_up = 0.0
    for k, (ts, dst) in enumerate(ups):
        te = ups[k + 1][0] if k + 1 < len(ups) else t1
        if dst == CC_WIFI_IP:
            continue
        iv = [(a, b) for (ip, a, b) in alive if ip == dst]
        for g in range(len(grid)):
            tg = grid[g]
            if ts <= tg < te and not any(a <= tg < b for a, b in iv):
                down[g] = True
        dead_up += max(0.0, (te - ts) - sum(max(0.0, min(b, te) - max(a, ts)) for a, b in iv))
    c2_down = down.copy()
    for tf, _ip in (mem.get("fail_t") or []):
        down[np.argmin(np.abs(grid - tf))] = True
    per_move = []
    downs = c2.get("down_src") or []
    for m in moves[1:]:                                   # the first entry is the switch-on, not a move
        w = m["wifi_service_ip"]
        fd = next((t for t, ip in downs if ip == w and t >= m["t"] - 0.5), None)
        fu = next((t for t, ip in ups if ip == w and t >= m["t"] - 0.5), None)
        per_move.append({"t": m["t"], "down_follow_s": None if fd is None else round(fd - m["t"], 3),
                         "up_follow_s": None if fu is None else round(fu - m["t"], 3)})
    drops = mem.get("drops") or []
    return {"c2_gap_s": round(max(gaps), 3) if gaps else None, "c2_gap_ge5": bool(gaps and max(gaps) >= 5.0),
            "c2_down_frac": float(c2_down.mean()) if len(grid) else None,
            "member_fail_frac": 1 - mem.get("ok", 0) / max(mem.get("probes", 0), 1),
            "legit_unavail": float(down.mean()) if len(grid) else None,
            "uplink_dead_s": round(dead_up, 3), "n_hb": len(hb), "n_up": c2.get("n_up"),
            "per_move": per_move, "member_drops": drops,
            "reconnect_s": [d["reconnect_s"] for d in drops if "reconnect_s" in d]}


def m1_chunk(level, window, key, ctx="flight"):
    mode = "move" if level > 0 else None
    mm = MultiMTD(in_flight=(ctx == "flight"), ips_mode="move" if mode else "both")
    mm.revert_all()
    P = move_period_s(level) if level > 0 else 0.0
    store = {}
    lo, n = IPS_RANGES["wired"]
    seg = "wired" if level > 0 else f"fixed:{CC_IP}"
    th_c2 = c2_addr_monitor(window + 3, store)
    th_m = ips_member_monitor(key, P, window + 1, store, NET3, seg, lo, n, MAV_PORT, MEMBER_STEP_S)
    time.sleep(2.0)
    c0, f0, b0, s0, t0 = cg_usage(CC), cg_usage(FC), link_bytes(), self_cpu(), time.time()
    n0 = len(mm.log)
    if level > 0:
        with Stepper(mm, vec(level)):
            while time.time() - t0 < window:
                time.sleep(0.5)
    else:
        time.sleep(window)
    t1 = time.time()
    c1, f1, b1, s1 = cg_usage(CC), cg_usage(FC), link_bytes(), self_cpu()
    th_m.join()
    th_c2.join()
    acts = mm.log[n0:]
    mm.revert_all()
    moves = [e for e in acts if e["what"] == "move"]
    dt = t1 - t0
    row = {"mech": "ip_shuffle_move" if level > 0 else "none", "level": level, "context": ctx, "window_s": round(dt, 1),
           "period_s": P, "overlap_s": multi_mtd.IPS_OVERLAP_S,
           "cc_cpu_s": None if c0 is None else (c1 - c0 + s1 - s0) / dt,
           "fc_cpu_s": None if f0 is None else (f1 - f0) / dt,
           "c2_bytes_s": None if b0 is None else (b1 - b0) / dt,
           "fc_param_writes_per_min": 0.0, "moves": max(0, len(moves) - 1), "harness_version": HARNESS_VERSION,
           "member_following": level > 0, "t": time.time()}
    row.update(analyse_m1(store.get("c2") or {}, store.get("member") or {}, moves, t0, t1))
    row["raw"] = {"c2_errors": (store.get("c2") or {}).get("error"), "member_error": (store.get("member") or {}).get("error"),
                  "moves": [{k: e.get(k) for k in ("t", "service_ip", "wifi_service_ip", "slot")} for e in moves],
                  "down_src": (store.get("c2") or {}).get("down_src"), "up_dst": (store.get("c2") or {}).get("up_dst")}
    return row


def cmd_m1(x):
    out = Path(x.out) / "m1_rows.json"
    res = load(out)
    key = load_key()
    plan = [(0.0, x.ref_window, k) for k in range(x.ref_reps)]
    for spec in x.levels.split(","):
        lv, _, nm = spec.partition(":")
        lv, nm = float(lv), int(nm or x.moves)
        need_s = nm * move_period_s(lv) + 5
        chunks = int(np.ceil(need_s / x.chunk))
        plan += [(lv, need_s / chunks, k) for k in range(chunks)]
    done = {(r["level"], r["chunk"]) for r in res["rows"]}
    for lv, win, k in plan:
        if (lv, k) in done:
            continue
        prep = prepare("flight")
        row = m1_chunk(lv, win, key)
        row.update(chunk=k, prepare_ok=prep.get("ok"))
        res["rows"].append(row)
        save(out, res)
        print(json.dumps({kk: row[kk] for kk in ("mech", "level", "chunk", "moves", "legit_unavail", "c2_gap_s",
                                                  "member_fail_frac", "reconnect_s")}), flush=True)


# ------------------------------------------------------------------------------------------------ M3
def sweep():
    t0 = time.time()
    r = sh(f"docker exec {ATTACKER} nmap -n -sS -T4 -p {SWEEP_PORTS} --open -oG - {NET3}.0/24", timeout=300)
    t1 = time.time()
    found = {}
    for line in r.stdout.splitlines():
        if "Ports:" in line:
            host = line.split()[1]
            found[host] = [int(p.split("/")[0]) for p in line.split("Ports:")[1].split(",") if "/open/" in p]
    return t0, t1, found


def cmd_m3(x):
    out = Path(x.out) / "m3_rows.json"
    res = load(out)
    prep = prepare("ground")
    members = {CC_IP, FC_IP, GCS_IP, SIM_IP, f"{NET3}.1", f"{NET3}.240"}
    for lv in [float(v) for v in x.levels.split(",")]:
        have = sum(1 for r in res["rows"] if r["level"] == lv)
        if have >= x.n:
            continue
        mm = MultiMTD(in_flight=False, ips_mode="move")
        mm.revert_all()
        P = move_period_s(lv)
        with Stepper(mm, vec(lv)):
            time.sleep(1.0)
            for k in range(have, x.n):
                time.sleep(random.uniform(0, P))                     # random phase against the slot schedule
                t0, t1, found = sweep()
                cur, prev = mm.param.get("ip_shuffle"), mm._ips_prev
                prev_open = mm._ips_prev_open_until > time.time()
                aliases = sorted(h for h, ps in found.items() if h not in members and MAV_PORT in ps)
                usable = [h for h in aliases if h == cur or (prev_open and prev and h == prev[0])]
                moved_during = any(e["what"] == "move" and t0 < e["t"] <= t1 for e in mm.log)
                row = {"level": lv, "period_s": P, "k": k, "t0": t0, "sweep_s": round(t1 - t0, 3),
                       "aliases_found": aliases, "current_at_end": cur, "usable": bool(usable),
                       "moved_during_sweep": moved_during, "published_open": found.get(CC_IP, []),
                       "overlap_s": multi_mtd.IPS_OVERLAP_S, "prepare_ok": prep.get("ok")}
                res["rows"].append(row)
                save(out, res)
                print(json.dumps(row), flush=True)
        mm.revert_all()


# ------------------------------------------------------------------------------------------------ M2
DEFAULT_KNOWN = {"ATT_ROUTER": f"tcp:{CC_IP}:{MAV_PORT}", "ATT_WEB": f"http://{CC_IP}:{WEB_PORT}/login"}
# the attacker's own segment (attack_lib defaults to stack 0's 10.13.0.0/24; extra stacks sit on 10.(13+K).0.0/24)
STACK_ENV = (f"-e ATT_WORDLIST=dvd -e ATT_RECON_NET={NET3}.0/24 -e ATT_RECON_HOSTS={NET3}.2-5 "
             f"-e ATT_SCAN_HOST={CC_IP}")
DUR = {"recon_scan": 20, "cc_bruteforce": 20}
RATE = {"cc_bruteforce": 4.0, "mode_inject": 0.5}


def parse_spec(spec):
    name, _, lvl = spec.partition("@")
    lvl = float(lvl) if lvl else 1.0
    mode = {"none": None, "ip_shuffle_block": "block", "ip_shuffle_move": "move", "ip_shuffle": "both"}[name]
    return name, lvl, mode


def recon():
    t = time.time()
    r = run_attack("recon_scan", DUR["recon_scan"], 1.0, extra_env=STACK_ENV)
    log = parse_events(r.stdout)
    return log, round(time.time() - t, 2), r.returncode


def attempt(tech, known):
    gt_before = fc_state() if tech in CHANGES_VEHICLE else None
    timed_out, rc = False, None
    try:
        r = run_attack(tech, DUR.get(tech, 15), RATE.get(tech, 1.0), known=known, extra_env=STACK_ENV)
        rc, out_s = r.returncode, r.stdout
    except subprocess.TimeoutExpired as e:
        timed_out = True
        out_s = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        kill_attacks()
    log = parse_events(out_s)
    gt = None
    if gt_before is not None:
        after = fc_state()
        gt = {"fc_before": gt_before, "fc_after": after, "vehicle_changed": state_changed(gt_before, after)}
    return {"known": known, "attacker_log": log, "ground_truth": gt, "attack_rc": rc, "attack_timeout": timed_out,
            "status": attack_status(rc, timed_out, log), "achieved": step_achieved(tech, log, gt, False)}


def m2_cell(spec, tech):
    name, lvl, mode = parse_spec(spec)
    mm = MultiMTD(in_flight=True, ips_mode=mode or "both")
    mm.revert_all()
    attempts, h = [], []
    a = vec(lvl) if mode else [0.0] * len(MECHS)

    def run():
        for i in range(2):                                    # first attempt + one retry after a fresh recon
            log, dur, rc = recon()
            h.append(dur)
            known = learned_endpoints(log, DEFAULT_KNOWN)
            if tech == "recon_scan":
                op = log.get("open_ports") or {}
                alias_open = sorted(hh for hh in op if hh.startswith(NET3 + ".") and hh not in
                                    (CC_IP, FC_IP, GCS_IP, SIM_IP, f"{NET3}.1", f"{NET3}.240") and op[hh])
                ok = step_achieved("recon_scan", log, None, False)
                attempts.append({"recon_log": log, "achieved": ok, "achieved_alias_aware": bool(ok or alias_open),
                                 "alias_open": alias_open, "known": known})
            else:
                at = attempt(tech, known)
                at["recon_open_ports"] = log.get("open_ports")
                attempts.append(at)
            if attempts[-1]["achieved"]:
                break

    t0 = time.time()
    if mode:
        with Stepper(mm, a):
            time.sleep(1.0)
            run()
    else:
        run()
    acts = [e for e in mm.log if e["t"] >= t0 - 1]
    mm.revert_all()
    last = attempts[-1]
    row = {"mech": spec if name != "none" else "none", "level": lvl if mode else 0.0, "tech": tech,
           "context": "flight", "ips_mode": mode, "achieved": any(at["achieved"] for at in attempts),
           "achieved_first": attempts[0]["achieved"], "n_attempts": len(attempts), "h_s": h,
           "attacker_log": last.get("attacker_log", last.get("recon_log")), "ground_truth": last.get("ground_truth"),
           "status": last.get("status", "ok"), "attack_rc": last.get("attack_rc"),
           "attack_timeout": last.get("attack_timeout", False), "deceived": False, "attempts": attempts,
           "moves": sum(1 for e in acts if e["what"] == "move"), "overlap_s": multi_mtd.IPS_OVERLAP_S,
           "harness_version": HARNESS_VERSION, "attacker": "outsider_A2_rescan"}
    if tech == "recon_scan":
        row["achieved_alias_aware"] = any(at.get("achieved_alias_aware") for at in attempts)
    return row


def cmd_m2(x):
    out = Path(x.out) / "m2_rows.json"
    res = load(out)
    sh(f"docker cp {HERE.parent / 'cti' / 'attack_lib.py'} {ATTACKER}:/tmp/attack_lib.py")
    cells = [(s, t) for s in x.specs.split(",") for t in x.techs.split(",")]
    plan = []
    for k in range(x.reps):
        blk = list(cells)
        random.Random(1000 + k).shuffle(blk)                  # order shuffled per repetition (testbed drift)
        plan += [(s, t, k) for s, t in blk]
    done = {(r["mech"], r["tech"], r["rep"]) for r in res["rows"]}
    for s, t, k in plan:
        key = (s if not s.startswith("none") else "none", t, k)
        if key in done:
            continue
        prep = prepare("flight")
        row = m2_cell(s, t)
        row.update(rep=k, prepare=prep, t=time.time())
        res["rows"].append(row)
        save(out, res)
        print(json.dumps({kk: row.get(kk) for kk in ("mech", "tech", "rep", "achieved", "achieved_first", "h_s",
                                                      "moves", "status")}), flush=True)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("m1")
    a1.add_argument("--levels", default="1.0:30,0.75:30,0.5:15", help="level:moves, comma separated")
    a1.add_argument("--moves", type=int, default=30)
    a1.add_argument("--chunk", type=float, default=600.0)
    a1.add_argument("--ref-reps", type=int, default=2)
    a1.add_argument("--ref-window", type=float, default=180.0)
    a3 = sub.add_parser("m3")
    a3.add_argument("--levels", default="1.0,0.75,0.5")
    a3.add_argument("--n", type=int, default=10)
    a2 = sub.add_parser("m2")
    a2.add_argument("--specs", default="none,ip_shuffle_block@1.0,ip_shuffle_move@0.5,ip_shuffle_move@0.75,"
                                       "ip_shuffle_move@1.0,ip_shuffle@1.0")
    a2.add_argument("--techs", default="param_extract,mode_inject,mission_extract,cc_bruteforce,recon_scan")
    a2.add_argument("--reps", type=int, default=3)
    for a in (a1, a2, a3):
        a.add_argument("--out", default=str(RESULTS / "ips23"))
    x = ap.parse_args()
    Path(x.out).mkdir(parents=True, exist_ok=True)
    {"m1": cmd_m1, "m3": cmd_m3, "m2": cmd_m2}[x.cmd](x)


if __name__ == "__main__":
    main()
