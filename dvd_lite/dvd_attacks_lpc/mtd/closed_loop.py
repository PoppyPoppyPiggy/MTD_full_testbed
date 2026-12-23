#!/usr/bin/env python3
"""
Real-time closed loop on the DVD-lite testbed (WSL host, root, venv python):

   live packets (bridge + C2 Wi-Fi, tcpdump pipes)
     -> tifs/features.Featurizer               (same code as the offline dataset)
     -> CTI classifier (cti_model.pkl)         P(technique), P(scenario | so far), P(next technique)
     -> MTD policy (PPO, numpy forward)        one on/off probability per mechanism
     -> mtd_internal/multi_mtd.MultiMTD        all selected mechanisms applied concurrently
   once per second, while a fixed attack scenario runs.

Policies: ppo (policy json from multi_mtd_ppo.py), none, static_all, static_network, threshold.
Per run: ~/tifs/data/mtd_closed_loop/<run>/{br.pcap, wifi.pcap, meta.json}; meta has the scenario steps
(attacker log + real FC change), and mtd_log = per second {t_rel, CTI outputs, per-mechanism probability,
active set}.  Objective reached = final step changed the vehicle (or achieved its intel result).

usage: closed_loop.py --scenario SC1_mission_hijack --context flight --policy ppo
                      [--model results/cti_scenario_eval/cti_model.pkl --ppo results/multi_mtd/policy_b0.03_s0.json]
"""
import argparse
import json
import pickle
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scapy.all import PcapReader

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti"), str(ROOT / "mtd_internal")]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.config import CLOSED_LOOP_DIR as OUT, CTI_EVAL_DIR, FS_GCS_TIMEOUT_S, HARNESS_VERSION, LEVELS, MECHS  # noqa: E402
from tifs.config import NETWORK_MECHS as NETWORK, POLICY_DIR, WIFI_MECHS  # noqa: E402
from tifs.config import ATTACKER, STACK  # noqa: E402
from tifs.features import Featurizer  # noqa: E402
from tifs.run_record import attack_start  # noqa: E402
from tifs.scenario_runner import objective_reached, run_steps  # noqa: E402
from tifs.scenarios import SCENARIOS  # noqa: E402
from tifs.testbed import cc_pid, post, prepare, sh, start_captures, stop  # noqa: E402
from train_eval_scenario import flow_features  # noqa: E402


GRACE_S = 0.4                       # wait this long after a window closes before deciding on it
BENIGN_S = 20.0                     # pre-attack benign period; the policy already decides during it (harness >= v2)
# threshold policy: 2 alarm windows in a row switch on; latched for the rest of the run (THR_HOLD_S = inf).  A 30 s
# release was tried (r90 SC4): the blocked attacker produced no traffic, the CTI saw "benign", the policy released
# quarantine after 30 s and the attacker's pending connection went through - a blocked intrusion is not a finished one.
THR_ON, THR_HOLD_S = 2, float("inf")
HOLD = Path("/home/user/tifs/closed_loop.hold")   # while this file exists a new closed-loop run waits to start


class LiveCTI:
    def __init__(self, model_path):
        with open(model_path, "rb") as f:
            self.m = pickle.load(f)
        self.base = self.m["base"]
        for k in ("m1", "m_s", "m_n"):          # one core: the capture threads and the testbed share this host
            self.m[k].n_jobs = 1

    def infer(self, rows):
        df = pd.DataFrame(rows).reindex(columns=self.base).fillna(0.0)
        df.insert(0, "run_id", "live")
        p1 = self.m["m1"].predict_proba(df[self.base])
        full = np.zeros((len(df), len(self.m["classes"])))
        for j, c in enumerate(self.m["m1"].classes_):
            full[:, self.m["classes"].index(c)] = p1[:, j]
        X = flow_features(df, self.base, full, self.m["classes"])[self.m["cols"]]
        ps, pn = self.m["m_s"].predict_proba(X.iloc[[-1]])[0], self.m["m_n"].predict_proba(X.iloc[[-1]])[0]
        return ({f"pt_{c}": float(full[-1, j]) for j, c in enumerate(self.m["classes"])},
                {f"ps_{c}": float(v) for c, v in zip(self.m["m_s"].classes_, ps)},
                {f"pn_{c}": float(v) for c, v in zip(self.m["m_n"].classes_, pn)})


class NumpyPolicy:
    def __init__(self, path, layout, cti_masked=False):
        self.cti_masked = cti_masked
        sd = {k: np.array(v) for k, v in json.loads(Path(path).read_text()).items()}
        self.W = [(sd["body.0.weight"], sd["body.0.bias"]), (sd["body.2.weight"], sd["body.2.bias"])]
        self.out = (sd["pi.weight"], sd["pi.bias"])
        self.layout = layout

    def obs(self, pt, ps, pn, flight, active):
        L = self.layout
        miss = [k for k in L["pt"] if k not in pt] + [k for k in L["ps"] if k not in ps] + \
               [k for k in L["pn"] if k not in pn]
        if miss:                                    # a policy trained on another CTI output must not run on zeros
            raise ValueError(f"PPO obs layout does not match the CTI output, missing {miss[:5]} ({len(miss)})")
        cti = [pt[k] for k in L["pt"]] + [ps[k] for k in L["ps"]] + [pn[k] for k in L["pn"]]
        if self.cti_masked:
            cti = [0.0] * len(cti)
        return np.array(cti + [flight] + list(active), dtype=float)

    def level_probs(self, o, mask):
        """per mechanism: probability of each intensity level (masked: levels the drone may not afford)"""
        z = o
        for w, b in self.W:
            z = np.tanh(w @ z + b)
        lg = (self.out[0] @ z + self.out[1]).reshape(len(MECHS), -1)
        lg = np.where(mask, lg, -1e9)
        e = np.exp(lg - lg.max(1, keepdims=True))
        return e / e.sum(1, keepdims=True)


def live_capture(fz, lock, cmd, cap, stop_evt, events=None):
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        for pkt in PcapReader(p.stdout):
            with lock:
                fz.add(cap, pkt)
            if stop_evt.is_set():
                break
    except Exception as e:                       # recorded: a dead capture zeroes that capture's features
        if events is not None:
            events.append({"t": time.time(), "capture": cap, "error": repr(e)})
    finally:
        if events is not None and not stop_evt.is_set():
            events.append({"t": time.time(), "capture": cap, "ended_early": True, "rc": p.poll()})
        p.terminate()


def attacker_thread(scen, rng, meta, done_evt, wifi=None, profile="A1", retries=2):
    try:
        run_steps(scen, rng, meta["steps"], wifi=wifi, profile=profile, retries=retries)
    except Exception as e:                       # a failed attacker must not look like a defended run
        meta["attacker_error"] = repr(e)
    finally:
        done_evt.set()


def level_mask(flight: bool, report: Path, excluded=()) -> np.ndarray:
    """Levels the drone may use: in flight none whose measured C2 heartbeat gap reaches FS_GCS_TIMEOUT and no
    Wi-Fi mechanism (both would trip the GCS failsafe).  Fails closed: a level whose gap was not measured (missing,
    null, NaN) is not allowed in flight.  excluded: mechanisms removed when the policy was trained."""
    mask = np.ones((len(MECHS), len(LEVELS)), dtype=bool)
    for m in excluded:
        mask[MECHS.index(m), 1:] = False
    if flight:
        gaps = json.loads(report.read_text())["measured"]["c2_gap_s"] if report.exists() else {}
        for i, m in enumerate(MECHS):
            for j, lv in enumerate(LEVELS[1:], start=1):
                gap = gaps.get(m, {}).get(str(lv))
                if m in WIFI_MECHS or gap is None or not gap < FS_GCS_TIMEOUT_S:
                    mask[i, j] = False
    return mask


def flow_path(name):
    """Technique sequence of a fixed scenario (SC*) or of a 40-flow graph path (F01..)."""
    if name in SCENARIOS:
        return list(SCENARIOS[name]["steps"]), SCENARIOS[name]["objective"]
    from tifs.flow_graph import FLOWS
    return list(FLOWS[name]), "flow " + name + ": " + ">".join(FLOWS[name])


def run(a):
    """One closed-loop run.  Whatever fails, also during the set-up, the captures are stopped and a meta.json with
    valid_run = false is left behind: a folder without one is skipped by the runners as "already done"."""
    setup = {"procs": [], "rdir": None, "meta": None}
    try:
        return _run(a, setup)
    except BaseException as e:
        stop(setup["procs"])
        if setup["rdir"] is not None and not (setup["rdir"] / "meta.json").exists():
            setup["meta"].update(error=repr(e), valid_run=False, objective_reached=False)
            (setup["rdir"] / "meta.json").write_text(json.dumps(setup["meta"], indent=1, default=str))
        raise


def invalid_reasons(meta) -> list:
    """Why a run says nothing about the defence (empty = valid).  A step that could not be run or scored leaves the
    vehicle unchanged, which would otherwise read as a successful defence."""
    why = []
    if not meta.get("objective_complete_run"):
        why.append("not every step was run")
    why += [k for k in ("error", "attacker_error") if k in meta]
    if meta.get("attacker_alive_at_end"):
        why.append("attacker still running at the end")
    if (meta.get("prepare") or {}).get("ok", True) is False:      # 2026-12-23: stages ok, heartbeat; flight = AUTO
        why.append("vehicle preparation failed")
    why += [f"step {s['i']} {s['technique']}: env_error" for s in meta.get("steps") or []
            if s.get("status") == "env_error"]
    if any(e.get("ended_early") for e in meta.get("capture_events") or []):
        why.append("live capture ended early")
    return why


def _run(a, setup):
    rng = random.Random(a.seed)
    prof = "" if a.attacker_profile == "A1" else "_" + a.attacker_profile
    tag = f"{a.scenario}_{a.context}_{a.policy}{'_wifi' if a.wifi_attacker_ip else ''}{prof}_r{a.rep}"
    # extra stacks (TIFS_STACK >= 1) carry _sK after the time: two stacks starting the same arm in the same second
    # (validation blocks) must not share a run directory; stack 0 run ids are unchanged
    rid = f"{time.strftime('%Y%m%dT%H%M%S')}{f'_s{STACK}' if STACK else ''}_{tag}"
    rdir = OUT / rid
    rdir.mkdir(parents=True, exist_ok=True)
    path, objective = flow_path(a.scenario)
    meta = {"run_id": rid, "kind": "closed_loop", "scenario": a.scenario, "objective": objective,
            "context": a.context, "policy": a.policy, "ppo_file": a.ppo, "path": path,
            "path_str": ">".join(path), "attack": "campaign", "steps": [], "mtd_log": [],
            "attacker_profile": a.attacker_profile, "retries": a.retries if a.attacker_profile == "A2" else 0,
            "harness_version": HARNESS_VERSION, "benign_s": BENIGN_S, "stack": STACK}
    setup.update(rdir=rdir, meta=meta)
    meta["prepare"] = prepare(a.context)
    wifi = None
    if a.wifi_attacker_ip:
        # attacker on the drone Wi-Fi with the cracked PSK, on an address the CC allow-lists (TIFS_EXTRA_ALLOW):
        # the "allow-listed unidentified device" condition of mtd_internal/measure_wifi_path.py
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
        wifi = {"endpoints": wa.endpoints(),
                "recon_env": f"-e ATT_RECON_NET=192.168.13.0/24 -e ATT_RECON_HOSTS={CC_WIFI_IP}" +
                             (f" -e ATT_SCAN=full -e ATT_SCAN_HOST={CC_WIFI_IP}" if a.attacker_full_scan else "")}
        meta["attacker_full_scan"] = bool(a.attacker_full_scan)
    mm = MultiMTD(in_flight=(a.context == "flight"), log_path=rdir / "mtd_actions.jsonl", async_decoy=True)
    mm.revert_all()
    if a.cti == "hier":                  # 40-flow hierarchical TCN (cti/live_cti_hier.py); needs torch (.venv_gpu)
        from live_cti_hier import LiveCTIHier
        cti = LiveCTIHier(a.cti_dir)
    else:
        cti = LiveCTI(a.model)
    meta["cti"] = {"kind": a.cti, "model": a.cti_dir if a.cti == "hier" else a.model}
    pol, excluded = None, ()
    if a.policy == "ppo":
        trained = json.loads((Path(a.ppo).parent / "multi_mtd_ppo_report.json").read_text())
        cond = trained.get("attacker_model") or {}
        # deploy the policy as it was trained: mechanisms it never could use stay off, and a policy trained without
        # CTI input (--obs-mask cti) gets the same zeros
        excluded = cond.get("excluded_mechanisms") or ()
        pol = NumpyPolicy(a.ppo, trained["obs_layout"], cti_masked=cond.get("obs_mask") == "cti")
        meta["ppo_trained_with"] = {"excluded_mechanisms": list(excluded), "obs_mask": cond.get("obs_mask")}
    procs, br = start_captures(rdir)                       # files, for the record and offline re-analysis
    setup["procs"] = procs
    t0 = time.time()
    meta["t_capture_start"] = t0
    fz, lock, stop_evt = Featurizer(t0), threading.Lock(), threading.Event()
    meta["capture_events"] = []
    caps = [threading.Thread(target=live_capture, daemon=True, args=(
                fz, lock, ["tcpdump", "-i", br, "-s", "512", "-U", "-w", "-"], "br", stop_evt,
                meta["capture_events"])),
            threading.Thread(target=live_capture, daemon=True, args=(
                fz, lock, ["nsenter", "-t", cc_pid(), "-n", "tcpdump", "-i", "wlan1", "-s", "512", "-U", "-w", "-"],
                "wifi", stop_evt, meta["capture_events"]))]
    for c in caps:
        c.start()
    # the attacker starts BENIGN_S after the capture; the decision loop runs from the start (v1 slept through the
    # benign period, so even static_all came into force only after the attack had begun)
    done = threading.Event()
    att = threading.Thread(target=attacker_thread, args=(path, random.Random(a.seed + 7), meta, done, wifi,
                                                         a.attacker_profile, a.retries))
    t_attack = t0 + BENIGN_S
    flight = float(a.context == "flight")
    active = np.zeros(len(MECHS))
    report = (Path(a.policy_report) if a.policy_report else
              (Path(a.ppo).parent if a.ppo else POLICY_DIR) / "multi_mtd_ppo_report.json")
    meta["policy_report"] = str(report)
    if flight and a.policy != "none" and not report.exists():
        raise SystemExit(f"{report} not found: without the measured C2 gaps no mechanism may be used in flight")
    mask = level_mask(bool(flight), report, excluded)
    decode = (json.loads(report.read_text()).get("decode", "argmax") if report.exists() else "argmax")
    meta["ppo_decode"] = decode if a.policy == "ppo" else None
    if a.policy == "ppo" and decode not in ("argmax", "on_mass"):
        raise SystemExit(f"decode {decode} is not implemented in the closed loop yet")
    meta["level_mask"] = {m: [l for j, l in enumerate(LEVELS) if mask[i, j]] for i, m in enumerate(MECHS)}
    # the level vector static_all and threshold switch on: every mechanism at 1.0 (default), or a budget-feasible
    # vector from the simulator ("mech=level,..." via --on-levels); levels the drone may not afford are dropped
    on_vec = np.where(mask[:, -1], 1.0, 0.0)
    if a.on_levels:
        on_vec = np.zeros(len(MECHS))
        for kv in ([] if a.on_levels == "none" else a.on_levels.split(",")):
            k, v = kv.split("=")
            j = int(np.argmin(np.abs(np.array(LEVELS) - float(v))))
            if mask[MECHS.index(k), j]:
                on_vec[MECHS.index(k)] = LEVELS[j]
    meta["on_levels"] = dict(zip(MECHS, on_vec.tolist()))
    w_done, post_until = 0, None
    thr = {"run": 0, "on": False, "last_alarm": -10 ** 6}
    meta["threshold_rule"] = {"on_after_windows": THR_ON, "hold_s": "latched" if THR_HOLD_S == float("inf") else THR_HOLD_S}
    # provenance (2026-12-17, survey gap 1): exact command line, code version and the hop mode of this run
    import os as _os
    meta["provenance"] = {"argv": sys.argv, "git": subprocess.run(["git", "-c", "safe.directory=*", "-C", str(Path(__file__).parent), "rev-parse",
                                                                   "--short", "HEAD"], capture_output=True,
                                                                  text=True).stdout.strip(),
                          "hop_schedule": _os.environ.get("TIFS_HOP_SCHEDULE", "0"),
                          "extra_allow": _os.environ.get("TIFS_EXTRA_ALLOW", ""),
                          "cmdlog": _os.environ.get("TIFS_CMDLOG", "")}
    try:
        while True:
            now = time.time()
            if not att.is_alive() and not done.is_set() and now >= t_attack:
                meta["t_attacker_thread_start"] = now
                att.start()
            w_last = int(now - t0 - GRACE_S) - 1           # last 1 s window closed >= GRACE_S ago (packets in flight)
            if w_last >= w_done:
                with lock:
                    rows = [fz.row(w) for w in range(w_last + 1)]
                t_inf = time.time()
                pt, ps, pn = cti.infer(rows)
                lv_probs = None
                if a.policy == "ppo":
                    lv_probs = pol.level_probs(pol.obs(pt, ps, pn, flight, active), mask)
                    # same deterministic decoding as the simulator's evaluation of this policy (report "decode")
                    if decode == "on_mass":
                        on = lv_probs[:, 1:].sum(1) > 0.5
                        level = np.where(on, np.array(LEVELS)[1 + lv_probs[:, 1:].argmax(1)], 0.0)
                    else:
                        level = np.array(LEVELS)[lv_probs.argmax(1)]
                elif a.policy == "static_all":
                    level = on_vec.copy()
                elif a.policy == "static_network":
                    level = np.where(mask[:, -1], [1.0 if m in NETWORK else 0.0 for m in MECHS], 0.0)
                elif a.policy == "threshold":
                    # alarm after THR_ON consecutive windows with P(benign) < 0.5; released only after THR_HOLD_S
                    # without an alarm window (v1 switched every mechanism on and off each second when P(benign)
                    # hovered around 0.5 - quarantine and decoy flapped, and gaps let the attacker through)
                    # alarm window: an attack technique is the most probable class AND P(benign) < 0.5 (P(benign) < 0.5
                    # alone fired in 4 of 16 benign windows of the r90 check, with benign still the top class)
                    alarm_win = pt.get("pt_benign", 1.0) < 0.5 and max(pt, key=pt.get) != "pt_benign"
                    thr["run"] = thr["run"] + 1 if alarm_win else 0
                    if thr["run"] >= THR_ON:
                        thr["on"], thr["last_alarm"] = True, w_last
                    elif thr["on"] and w_last - thr["last_alarm"] >= THR_HOLD_S:
                        thr["on"] = False
                    if alarm_win and thr["on"]:
                        thr["last_alarm"] = w_last
                    level = on_vec * float(thr["on"])
                else:
                    level = np.zeros(len(MECHS))
                t_step = time.time()
                applied = mm.step(level)
                step_ms = round(1000 * (time.time() - t_step), 1)
                active = np.array([applied.get(m, 0.0) for m in MECHS])
                pr = level
                top_t = max(pt, key=pt.get)[3:]
                top_s = max(ps, key=ps.get)[3:]
                top_n = max(pn, key=pn.get)[3:]
                meta["mtd_log"].append({
                    "t_rel": w_last + 1, "infer_ms": round(1000 * (t_step - t_inf), 1), "mtd_step_ms": step_ms,
                    "skipped_windows": max(0, w_last - w_done),
                    "pkts": {"br": rows[-1].get("br_pkts", 0), "wifi": rows[-1].get("wifi_pkts", 0)},
                    "cti_top": f"{top_t} | {top_s} {ps['ps_' + top_s]:.2f} | next {top_n}",
                    "cti": {"technique": top_t, "scenario": top_s, "p_scenario": ps["ps_" + top_s], "next": top_n},
                    "level_chosen": dict(zip(MECHS, np.round(pr, 3).tolist())),
                    "level_probs": None if lv_probs is None else
                    {m: dict(zip(map(str, LEVELS), np.round(p, 3).tolist())) for m, p in zip(MECHS, lv_probs)},
                    "applied": applied,
                    # absolute times: decision taken / every synchronous change of this step in force (the decoy,
                    # started asynchronously, logs its own time in mtd_actions)
                    "t_decision": t_step, "t_in_force": t_step + step_ms / 1000})
                w_done = w_last + 1
            if done.is_set() and post_until is None:
                post_until = time.time() + 15
            if post_until and time.time() > post_until:
                break
            time.sleep(0.2)
    except BaseException as e:
        meta["error"] = repr(e)
        raise
    finally:
        mm.revert_all()                                    # first: never leave mechanisms on while waiting
        if att.is_alive() or done.is_set():
            att.join(timeout=600)
        meta["attacker_alive_at_end"] = att.is_alive()
        if wifi:
            from tifs import wifi_attacker as wa
            meta["wifi_attacker"]["assoc_at_end"] = wa.status()
            wa.leave()
        stop_evt.set()
        stop(procs)
        meta["t_capture_end"] = time.time()
        meta["t_attack_start"] = attack_start(meta)
        meta["t_attack_end"] = meta["steps"][-1]["t_end"] if meta["steps"] else None
        meta["objective_complete_run"] = len(meta["steps"]) == len(path)
        meta["objective_reached"] = objective_reached(meta["steps"]) and meta["objective_complete_run"]
        # a run counts in the evaluation only if loop and attacker both ran to the end without errors
        meta["invalid_reasons"] = invalid_reasons(meta)
        meta["valid_run"] = not meta["invalid_reasons"]
        meta["mtd_actions"] = mm.log
        (rdir / "meta.json").write_text(json.dumps(meta, indent=1, default=str))
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", required=True, help="fixed scenario (SC*) or 40-flow graph path id (F01..)")
    ap.add_argument("--attacker-profile", default="A1", choices=["A1", "A2"],
                    help="A1 scripted; A2 retries a failed step up to --retries times, re-scanning first when the "
                         "target looks moved (tifs/scenario_runner.py run_steps, EVAL_CRITERIA §12)")
    ap.add_argument("--retries", type=int, default=2)
    ap.add_argument("--context", default="flight", choices=["flight", "ground"])
    ap.add_argument("--policy", default="ppo", choices=["ppo", "none", "static_all", "static_network", "threshold"])
    ap.add_argument("--attacker-full-scan", action="store_true",
                    help="Wi-Fi attacker's recon also sweeps all TCP ports of the CC (finds a hopped MAVLink port)")
    ap.add_argument("--on-levels", default="",
                    help="'mech=level,...': the vector static_all / threshold switch on (default: every mechanism 1.0)")
    ap.add_argument("--model", default=str(CTI_EVAL_DIR / "cti_model.pkl"))
    ap.add_argument("--cti", default="rf", choices=["rf", "hier"],
                    help="rf = cti_model.pkl (v1 runs); hier = hierarchical TCN, run with the .venv_gpu python")
    ap.add_argument("--cti-dir", default="/home/user/tifs/results/cti_live")
    ap.add_argument("--ppo", default="")
    ap.add_argument("--policy-report", default="",
                    help="multi_mtd_ppo_report.json with the measured C2 gaps and the decoding rule (default: next to "
                         "--ppo, else POLICY_DIR); every policy but 'none' needs it in flight")
    ap.add_argument("--wifi-attacker-ip", default="",
                    help="run the attacker over the drone Wi-Fi from this address (must be in TIFS_EXTRA_ALLOW)")
    ap.add_argument("--rep", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    while HOLD.exists():                                   # e.g. harness fixes / re-measurements in progress
        print(f"{time.strftime('%H:%M:%S')} waiting: {HOLD} exists", flush=True)
        time.sleep(60)
    sh(f"docker cp {ROOT / 'cti' / 'attack_lib.py'} {ATTACKER}:/tmp/attack_lib.py")
    m = run(a)
    on = sum(len(e["applied"]) for e in m["mtd_log"]) / max(1, len(m["mtd_log"]))
    print(json.dumps({"run": m["run_id"], "objective_reached": m["objective_reached"],
                      "mean_active_mechanisms": round(on, 2),
                      "infer_ms_median": float(np.median([e["infer_ms"] for e in m["mtd_log"]] or [0]))}))
    post("reset", 60)


if __name__ == "__main__":
    main()
