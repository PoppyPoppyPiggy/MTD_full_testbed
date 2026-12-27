#!/usr/bin/env python3
"""
E-F closed loop (EVAL_CRITERIA 28): the all-mechanism continuous-intensity rate policy on the DVD-lite testbed.

  live packets -> tifs/features.Featurizer -> deployed TCN (cti/live_cti_hier.LiveCTIHier)
    -> PR 4 mtd/rate_runtime.RateController (the simulator's observation, decision epochs and action handling,
       imported from ~/tifs/wt_rate, never copied)            rho per keyed mover, level per static mechanism
    -> mtd_internal/multi_mtd.MultiMTD(event_moves=movers): statics every window; moves as Poisson events at rho
       (exponential gaps, redrawn whenever rho changes), applied with move_now and reported with record_move
once per 1 s window.  Arms: ppo (rate_policy_f{b}_s{s}.pt/.json), constant (report baselines constant_rate_f{b}),
myopic (report baselines myopic_rate_f{b}).  Harness of §21.5: capture and attacker clock fixed to attack start + 600 s,
a member probe every 3 s told the current endpoints on the control channel (mm.param), FC state offline from wifi.pcap.

usage (root, .venv_gpu python, TIFS_STACK=k, TIFS_IPS_MODE=move, TIFS_HOP_SCHEDULE=1, TIFS_STATIC_INTENSITY=prob):
  closed_loop_rate.py --scenario SC2_mode_hijack --arm ppo --policy-dir RUN_DIR --budget 0.5 --seed-pol 0 --rep 0
  closed_loop_rate.py --parity RUN_DIR ...   (replays a prediction trace through the controller and the simulator)
"""
import argparse
import json
import math
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti"), str(ROOT / "mtd_internal"), str(ROOT / "mtd")]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.config import ATTACKER, CC_IP, GCS, HARNESS_VERSION, LEVELS, MAV_PORT, MECHS, STACK, WEB_PORT  # noqa: E402
from tifs.config import CLOSED_LOOP_DIR  # noqa: E402
from tifs.features import Featurizer  # noqa: E402
from tifs.scenario_runner import objective_reached  # noqa: E402
from tifs.testbed import cc_pid, post, prepare, sh, start_captures, stop  # noqa: E402
import closed_loop as cl  # noqa: E402  (live_capture, attacker_thread, flow_path)

PR4 = Path(os.environ.get("TIFS_PR4", "/home/user/tifs/wt_rate/dvd_lite/dvd_attacks_lpc/mtd"))
# PR 4's trainer modules first (this tree has an older multi_mtd_ppo.py of its own); the testbed's tifs package is
# already imported above and stays the one in use (the controller checks the mechanism / level catalogue)
sys.path.insert(0, str(PR4))
for _m in ("multi_mtd_ppo", "rate_policy", "rate_runtime"):
    sys.modules.pop(_m, None)
import rate_policy as rp  # noqa: E402
import rate_runtime as rr  # noqa: E402
if Path(rr.mm.__file__).resolve().parent != PR4.resolve():
    raise SystemExit(f"multi_mtd_ppo came from {rr.mm.__file__}, not PR 4 ({PR4})")
# tifs modules PR 4 has and this tree does not (attack_surface.py): resolved from PR 4's tifs package, after this
# tree's (every module both trees have is the same file except testbed.py, which the trainer does not import;
# checked 2026-12-25 against PR 4 5ccd4897)
import tifs as _tifs  # noqa: E402
_tifs.__path__.append(str(PR4.parent / "tifs"))

OUT = CLOSED_LOOP_DIR.parent / "mtd_closed_loop_rate"
GRACE_S, BENIGN_S, WINDOW_S, MEMBER_EVERY_S = 0.4, 20.0, 600.0, 3.0

MEMBER_PROBE = r'''
import json,socket,sys,time,urllib.request
ip,mp,wp=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]); r={}
try:
    s=socket.create_connection((ip,mp),timeout=2.0); s.settimeout(2.0); r["mav_tcp"]=len(s.recv(64))>0; s.close()
except Exception as e: r["mav_tcp"]=False; r["mav_err"]=type(e).__name__
try:
    urllib.request.urlopen(f"http://{ip}:{wp}/login",timeout=2.0); r["web"]=True
except Exception as e: r["web"]=False; r["web_err"]=type(e).__name__
print(json.dumps(r))
'''


def member_targets(mm):
    """the endpoints a member is told on the control channel right now"""
    ip = mm.param.get("ip_shuffle") if "ip_shuffle" in mm.active and mm.ips_mode == "move" else CC_IP
    mp = mm.param.get("mav_port_hop") if "mav_port_hop" in mm.active else MAV_PORT
    wp = mm.param.get("web_port_hop") if "web_port_hop" in mm.active else WEB_PORT
    return ip or CC_IP, int(mp or MAV_PORT), int(wp or WEB_PORT)


def member_loop(mm, lock, store, stop_evt):
    while not stop_evt.is_set():
        with lock:
            ip, mp, wp = member_targets(mm)
        t = time.time()
        r = subprocess.run(["docker", "exec", GCS, "python3", "-c", MEMBER_PROBE, ip, str(mp), str(wp)],
                           capture_output=True, text=True, timeout=20)
        try:
            p = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            p = {"error": r.stderr[-200:]}
        store.append({"t": t, "ip": ip, "mav_port": mp, "web_port": wp, **p})
        stop_evt.wait(max(0.0, MEMBER_EVERY_S - (time.time() - t)))


def arm_policy(arm, report, budget):
    if arm in ("ppo", "none"):
        return None, None
    bl = report["baselines"]
    if arm == "constant":
        b = bl[f"constant_rate_f{budget}"]
        return b, b
    if arm == "myopic":
        return bl[f"myopic_rate_f{budget}"], bl[f"constant_rate_f{budget}"]
    raise SystemExit(f"unknown arm {arm}")


def make_policy(arm, ctl, report, budget):
    """the same policy functions the simulator evaluated, with the report's tuned values"""
    if arm == "ppo":
        return None
    if arm == "none":                  # no MTD (only what --force-on puts in every arm), the simulator's no_mtd
        return rp.constant_rate_policy([0.0] * len(ctl.mov), np.zeros(len(MECHS)))
    b, c = arm_policy(arm, report, budget)
    lv = np.zeros(len(MECHS))
    for m, v in c["static_levels"].items():
        lv[MECHS.index(m)] = float(v)
    if arm == "constant":
        return rp.constant_rate_policy([float(b["rho"][MECHS[i]]) for i in ctl.mov], lv)
    if b["mu"] is None:
        raise SystemExit("the report has no myopic mu (no feasible myopic policy)")
    return rp.myopic_rate_policy(b["mu"], lv)


def parse_force_on(spec, ctl):
    """--force-on m@l,...: the simulator's TraceEnv.forced (a minimum level every arm has, e.g. the ACL); static
    mechanisms only, as the trainer requires with the rate action space"""
    out = {}
    for s in [x for x in (spec or "").split(",") if x]:
        m, _, l = s.partition("@")
        i, l = MECHS.index(m), float(l or 1.0)
        if i in ctl.mov:
            raise SystemExit(f"--force-on {s}: {m} is a moving mechanism (not allowed with the rate action space)")
        out[i] = LEVELS.index(l)
    return out


def apply_forced(ctl, forced, s):
    """the trainer's step: lv = max(lv, forced) where the context mask allows the level; the controller's lv (which
    the next observation reads) and this window's settings both take it"""
    for i, j in forced.items():
        if ctl._mk[i, j] and ctl.lv[i] < j:
            ctl.lv[i] = j
            s["level"][MECHS[i]] = LEVELS[j]
    return s


def x_cti(ctl, pt, ps, pn):
    d = {**pt, **ps, **pn}
    miss = [k for k in ctl.cti_columns if k not in d]
    if miss:
        raise ValueError(f"CTI output lacks {len(miss)} policy columns, e.g. {miss[:4]}")
    return np.array([d[k] for k in ctl.cti_columns], dtype=float)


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


def run(a):
    rng = random.Random(a.seed)
    tag = f"{a.scenario}_{a.context}_{a.arm}_{a.attacker_type}_f{a.budget}_r{a.rep}"
    rid = f"{time.strftime('%Y%m%dT%H%M%S')}_s{STACK}_{tag}"
    rdir = Path(a.out) / rid
    rdir.mkdir(parents=True, exist_ok=True)
    path, objective = cl.flow_path(a.scenario)
    stem = Path(a.policy_dir) / f"rate_policy_f{a.budget}_s{a.seed_pol}"
    report = json.loads((Path(a.policy_dir) / "multi_mtd_ppo_report.json").read_text())
    ctl = rr.RateController.load(stem, seed=a.seed)
    pol = make_policy(a.arm, ctl, report, a.budget)
    movers = [MECHS[i] for i in ctl.mov]
    meta = {"run_id": rid, "kind": "closed_loop_rate", "scenario": a.scenario, "objective": objective,
            "context": a.context, "arm": a.arm, "budget": a.budget, "policy_stem": str(stem), "path": path,
            "path_str": ">".join(path), "attack": "campaign", "steps": [], "mtd_log": [], "moves": [],
            "member_probes": [], "attacker_profile": "A2", "retries": a.retries, "harness_version": HARNESS_VERSION,
            "benign_s": BENIGN_S, "window_s": WINDOW_S, "stack": STACK, "movers": movers,
            "arm_values": arm_policy(a.arm, report, a.budget)[0],
            "env": {k: os.environ.get(k, "") for k in ("TIFS_IPS_MODE", "TIFS_HOP_SCHEDULE", "TIFS_STATIC_INTENSITY")}}
    meta["provenance"] = {"argv": sys.argv, "git": subprocess.run(
        ["git", "-c", "safe.directory=*", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
        text=True).stdout.strip(), "pr4_git": subprocess.run(
        ["git", "-c", "safe.directory=*", "-C", str(PR4), "rev-parse", "--short", "HEAD"], capture_output=True,
        text=True).stdout.strip()}
    forced = parse_force_on(a.force_on, ctl)
    meta["forced_on"] = a.force_on or None
    meta["attacker_type"] = a.attacker_type
    meta["block"] = a.block
    meta["prepare"] = prepare(a.context)
    wifi = None
    if a.attacker_type == "member":
        # §33: the §30/§30b member (allow-listed Wi-Fi device, full sweep + fingerprint), as closed_loop.py
        # --wifi-attacker-ip --attacker-fingerprint
        from tifs import wifi_attacker as wa
        from tifs.config import CC_WIFI_IP, EXTRA_ALLOW
        if a.wifi_attacker_ip not in EXTRA_ALLOW:
            raise SystemExit(f"--wifi-attacker-ip {a.wifi_attacker_ip} must be in TIFS_EXTRA_ALLOW ({EXTRA_ALLOW})")
        j = wa.join(ip=a.wifi_attacker_ip)
        meta["wifi_attacker"] = {"ip": a.wifi_attacker_ip, "join": j, "extra_allow": EXTRA_ALLOW}
        if not j["associated"] or not j["ping_replies"]:
            meta["error"] = "wifi attacker could not join"
            meta["valid_run"] = False
            (rdir / "meta.json").write_text(json.dumps(meta, indent=1, default=str))
            wa.leave()
            raise SystemExit("wifi attacker could not join")
        scan = f" -e ATT_SCAN=full -e ATT_SCAN_HOST=auto -e ATT_FINGERPRINT=1 -e ATT_SCAN_CC={CC_WIFI_IP}"
        wifi = {"endpoints": wa.endpoints(),
                "recon_env": f"-e ATT_RECON_NET=192.168.13.0/24 -e ATT_RECON_HOSTS={CC_WIFI_IP}" + scan}
        meta["attacker_fingerprint"] = True
        meta["standing"] = "member"
    else:
        meta["standing"] = "outsider"
    mm = MultiMTD(in_flight=(a.context == "flight"), log_path=rdir / "mtd_actions.jsonl", async_decoy=True,
                  event_moves=movers)
    mm.revert_all()
    from live_cti_hier import LiveCTIHier
    cti = LiveCTIHier(a.cti_dir)
    meta["cti"] = {"kind": "hier", "model": a.cti_dir}
    ctl.reset(a.context)
    pm = PoissonMoves(random.Random(a.seed + 11))
    procs, br = start_captures(rdir)
    t0 = time.time()
    meta["t_capture_start"] = t0
    fz, lock, stop_evt = Featurizer(t0), threading.Lock(), threading.Event()
    meta["capture_events"] = []
    caps = [threading.Thread(target=cl.live_capture, daemon=True, args=(
                fz, lock, ["tcpdump", "-i", br, "-s", "512", "-U", "-w", "-"], "br", stop_evt, meta["capture_events"])),
            threading.Thread(target=cl.live_capture, daemon=True, args=(
                fz, lock, ["nsenter", "-t", cc_pid(), "-n", "tcpdump", "-i", "wlan1", "-s", "512", "-U", "-w", "-"],
                "wifi", stop_evt, meta["capture_events"]))]
    for c in caps:
        c.start()
    mlock = threading.Lock()
    mem = threading.Thread(target=member_loop, args=(mm, mlock, meta["member_probes"], stop_evt), daemon=True)
    mem.start()
    done = threading.Event()
    att = threading.Thread(target=cl.attacker_thread, args=(path, random.Random(a.seed + 7), meta, done, wifi,
                                                            "A2", a.retries))
    t_attack = t0 + BENIGN_S
    t_end = t_attack + WINDOW_S
    w_done = 0
    try:
        while True:
            now = time.time()
            if not att.is_alive() and not done.is_set() and now >= t_attack:
                meta["t_attacker_thread_start"] = now
                att.start()
            w_last = int(now - t0 - GRACE_S) - 1
            if w_last >= w_done:
                with lock:
                    rows = [fz.row(w) for w in range(w_last + 1)]
                t_inf = time.time()
                pt, ps, pn = cti.infer(rows)
                x = x_cti(ctl, pt, ps, pn)
                t_rel = float(w_last + 1)
                s = apply_forced(ctl, forced, ctl.step(x, t_rel, pol))
                vec = [0.0] * len(MECHS)
                for m, r in s["rho"].items():
                    vec[MECHS.index(m)] = 1.0 if r > 0 else 0.0
                for m, lv in s["level"].items():
                    if m not in s["rho"]:
                        vec[MECHS.index(m)] = float(lv)
                t_step = time.time()
                with mlock:
                    was = set(mm.active)
                    applied = mm.step(vec)
                    for m in movers:                               # switch-on moves the endpoint (first slot)
                        if m in applied and m not in was:
                            ctl.record_move(m, t_rel)
                            meta["moves"].append({"t": time.time(), "t_rel": t_rel, "mech": m, "kind": "switch_on"})
                    for m in movers:
                        pm.update(m, s["rho"][m] if m in applied else 0.0, t_rel)
                    for m in pm.due(t_rel):
                        e = mm.move_now(m)
                        if e and e.get("what") == "move":
                            ctl.record_move(m, t_rel)
                            meta["moves"].append({"t": time.time(), "t_rel": t_rel, "mech": m, "kind": "poisson"})
                step_ms = round(1000 * (time.time() - t_step), 1)
                meta["mtd_log"].append({
                    "t_rel": t_rel, "infer_ms": round(1000 * (t_step - t_inf), 1), "mtd_step_ms": step_ms,
                    "skipped_windows": max(0, w_last - w_done), "decided": s["decided"], "rho": s["rho"],
                    "level": s["level"], "u": s["u"], "applied": applied,
                    "cti_top": max(pt, key=pt.get)[3:], "cti": {k: round(float(v), 4) for k, v in zip(ctl.cti_columns, x)},
                    "t_decision": t_step, "t_in_force": t_step + step_ms / 1000})
                w_done = w_last + 1
            if now >= t_end and (done.is_set() or not att.is_alive()):
                break
            if now >= t_end + 300:                                  # the attacker overran its clock by 5 min
                meta["attacker_overrun"] = True
                break
            time.sleep(0.2)
    except BaseException as e:
        meta["error"] = repr(e)
        raise
    finally:
        mm.revert_all()
        if att.is_alive():
            att.join(timeout=600)
        meta["attacker_alive_at_end"] = att.is_alive()
        stop_evt.set()
        mem.join(timeout=30)
        stop(procs)
        if wifi is not None:
            from tifs import wifi_attacker as wa
            try:
                wa.leave()
            except Exception as e:  # noqa: BLE001
                meta["wifi_leave_error"] = repr(e)
        meta["t_capture_end"] = time.time()
        meta["t_attack_start"] = meta["steps"][0]["t_start"] if meta["steps"] else None
        meta["t_attack_end"] = meta["steps"][-1]["t_end"] if meta["steps"] else None
        meta["objective_complete_run"] = len(meta["steps"]) == len(path)
        meta["objective_reached"] = objective_reached(meta["steps"]) and meta["objective_complete_run"]
        meta["valid_run"] = (meta["objective_complete_run"] and "error" not in meta and "attacker_error" not in meta
                             and not meta["attacker_alive_at_end"] and meta["prepare"].get("ok", True) is not False)
        meta["mtd_actions"] = mm.log
        (rdir / "meta.json").write_text(json.dumps(meta, indent=1, default=str))
    return meta


def parity(a):
    """replay prediction traces through RateController and the simulator's RateEnv with the same state: the obs and
    the actions must agree (float tolerance); the time-sharing draw is copied from the simulator, as in PR 4's test"""
    import multi_mtd_ppo as mmp
    stem = Path(a.policy_dir) / f"rate_policy_f{a.budget}_s{a.seed_pol}"
    ctl = rr.RateController.load(stem)
    env = rr_env(a)
    net = ctl.net
    n_obs = n_act = 0
    worst = 0.0
    for run in env.all_runs[: a.parity_runs]:
        o = env.reset(run)
        ctl.reset(env.ctx)
        done = False
        while not done:
            ctl.now = float(env._w[env.t])
            oc = ctl.obs(env._X[env.t])
            worst = max(worst, float(np.max(np.abs(oc - o))))
            n_obs += 1
            ae = rp.rate_policy(net, True)(o, env, None)
            ac = rp.rate_policy(net, True)(oc, ctl, None)
            if not (np.allclose(ae["rho"], ac["rho"], atol=1e-6) and np.allclose(ae.get("u", []), ac.get("u", []), atol=1e-6)):
                raise SystemExit(f"action mismatch at run {run} t {env.t}: {ae} vs {ac}")
            n_act += 1
            o, _, _, done, _ = env.step(ae)
            ctl.t += 1
            ctl.lv, ctl.rho, ctl.us = env.lv.copy(), env.rho.copy(), env.us.copy()
            ctl.moves = {i: list(v) for i, v in env.moves.items()}
    print(json.dumps({"parity": "ok", "obs_compared": n_obs, "actions_compared": n_act, "max_abs_obs_diff": worst}))


class _Built(Exception):
    pass


def rr_env(a):
    """the simulator environment of the policy's training run, built by the trainer's own main() from the training
    command line (--train-argv: a file with the argv, one argument per line); stopped right after RateEnv.wrap"""
    import multi_mtd_ppo as mmp
    argv = [l for l in Path(a.train_argv).read_text().splitlines() if l]
    wrap, box = rp.RateEnv.wrap.__func__, {}

    def grab(cls, env, **kw):
        box["env"] = wrap(cls, env, **kw)
        raise _Built()
    rp.RateEnv.wrap = classmethod(grab)
    old = sys.argv
    sys.argv = ["multi_mtd_ppo.py"] + argv
    try:
        mmp.main()
    except _Built:
        pass
    finally:
        sys.argv = old
        rp.RateEnv.wrap = classmethod(wrap)
    if "env" not in box:
        raise SystemExit("the training command did not build a rate environment")
    env = box["env"]
    env.all_runs = list(getattr(env, "test_runs", []) or []) + list(env.train_runs)
    return env


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="SC2_mode_hijack")
    ap.add_argument("--context", default="flight", choices=["flight", "ground"])
    ap.add_argument("--arm", default="ppo", choices=["ppo", "constant", "myopic", "none"])
    ap.add_argument("--force-on", default="", help="m@l,...: minimum level in every arm (the trainer's --force-on)")
    ap.add_argument("--attacker-type", default="outsider", choices=["outsider", "member"],
                    help="outsider: wired A2; member: allow-listed Wi-Fi device, full sweep + fingerprint (§30)")
    ap.add_argument("--wifi-attacker-ip", default="192.168.13.200")
    ap.add_argument("--block", type=int, default=-1, help="§33 block index (recorded in meta)")
    ap.add_argument("--policy-dir", required=True)
    ap.add_argument("--budget", default="0.5")
    ap.add_argument("--seed-pol", type=int, default=0)
    ap.add_argument("--retries", type=int, default=2)
    ap.add_argument("--cti-dir", default="/home/user/tifs/results/cti_live")
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--rep", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--parity", action="store_true")
    ap.add_argument("--parity-runs", type=int, default=20)
    ap.add_argument("--train-argv", default="", help="parity: file with the training argv, one argument per line")
    a = ap.parse_args()
    if a.parity:
        return parity(a)
    sh(f"docker cp {ROOT / 'cti' / 'attack_lib.py'} {ATTACKER}:/tmp/attack_lib.py")
    m = run(a)
    print(json.dumps({"run": m["run_id"], "objective_reached": m["objective_reached"], "valid": m["valid_run"],
                      "moves": len(m["moves"]), "windows": len(m["mtd_log"]),
                      "member_ok": sum(1 for p in m["member_probes"] if p.get("mav_tcp") and p.get("web")),
                      "member_n": len(m["member_probes"])}))
    post("reset", 60)


if __name__ == "__main__":
    main()
