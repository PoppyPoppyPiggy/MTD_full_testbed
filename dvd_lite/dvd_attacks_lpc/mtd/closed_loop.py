#!/usr/bin/env python3
"""
Real-time closed loop on the DVD-lite testbed (WSL host, root, venv python):

   live packets (bridge + C2 Wi-Fi, tcpdump pipes)
     -> cti/build_windows.Featurizer           (same code as the offline dataset)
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
sys.path[:0] = [str(ROOT / "cti"), str(ROOT / "mtd_internal")]
from build_windows import Featurizer  # noqa: E402
from campaign_graph import STAGE  # noqa: E402
from collect_campaigns import DEFAULT_RATE, env_flags, fc_state, learned_endpoints, parse_events  # noqa: E402
from collect_dvd_dataset import bridge_iface, cc_pid, post, prepare, sh, start_captures, stop  # noqa: E402
from multi_mtd import MECHS, MultiMTD  # noqa: E402
from scenarios import SCENARIOS  # noqa: E402
from train_eval_scenario import flow_features  # noqa: E402

RES = Path("/home/user/tifs/results")
OUT = Path("/home/user/tifs/data/mtd_closed_loop")
NETWORK = {"ip_shuffle", "mav_port_hop", "mav_decoy", "web_port_hop", "rate_limit", "src_quarantine"}
LEVELS = [0.0, 0.5, 0.75, 1.0]          # intensity levels (multi_mtd_ppo.LEVELS); 0 = off


class LiveCTI:
    def __init__(self, model_path):
        with open(model_path, "rb") as f:
            self.m = pickle.load(f)
        self.base = self.m["base"]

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
    def __init__(self, path, layout):
        sd = {k: np.array(v) for k, v in json.loads(Path(path).read_text()).items()}
        self.W = [(sd["body.0.weight"], sd["body.0.bias"]), (sd["body.2.weight"], sd["body.2.bias"])]
        self.out = (sd["pi.weight"], sd["pi.bias"])
        self.layout = layout

    def obs(self, pt, ps, pn, flight, active):
        L = self.layout
        return np.array([pt.get(k, 0.0) for k in L["pt"]] + [ps.get(k, 0.0) for k in L["ps"]] +
                        [pn.get(k, 0.0) for k in L["pn"]] + [flight] + list(active), dtype=float)

    def level_probs(self, o, mask):
        """per mechanism: probability of each intensity level (masked: levels the drone may not afford)"""
        z = o
        for w, b in self.W:
            z = np.tanh(w @ z + b)
        lg = (self.out[0] @ z + self.out[1]).reshape(len(MECHS), -1)
        lg = np.where(mask, lg, -1e9)
        e = np.exp(lg - lg.max(1, keepdims=True))
        return e / e.sum(1, keepdims=True)


def live_capture(fz, lock, cmd, cap, stop_evt):
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        for pkt in PcapReader(p.stdout):
            with lock:
                fz.add(cap, pkt)
            if stop_evt.is_set():
                break
    except Exception:
        pass
    finally:
        p.terminate()


def attacker_thread(scen, rng, meta, done_evt):
    steps = SCENARIOS[scen]["steps"]
    known = {}
    for i, tech in enumerate(steps):
        dur = rng.uniform(15, 30)
        rate = DEFAULT_RATE[tech] * (1.0 if tech == "recon_scan" else rng.uniform(0.5, 1.5))
        before = fc_state() if STAGE[tech] in ("MANIP", "IMPACT") else None
        t_s = time.time()
        r = sh(f"docker exec -e ATT_WORDLIST=dvd {env_flags(known)} attacker python3 /tmp/attack_lib.py {tech} "
               f"--duration {dur:.1f} --rate {rate:.3f}", timeout=dur + 240)
        st = {"i": i, "technique": tech, "stage": STAGE[tech], "next_technique": steps[i + 1] if i + 1 < len(steps) else "END",
              "t_start": t_s, "t_end": time.time(), "rc": r.returncode, "attacker_endpoints": known,
              "attacker_log": parse_events(r.stdout)}
        if tech == "recon_scan":
            known = learned_endpoints(st["attacker_log"], known)
        if before is not None:
            after = fc_state()
            st["ground_truth"] = {"fc_before": before, "fc_after": after,
                                  "vehicle_changed": (before != after) if "error" not in after else None}
        meta["steps"].append(st)
        if i < len(steps) - 1:
            time.sleep(rng.uniform(5, 20))
    done_evt.set()


def run(a):
    rng = random.Random(a.seed)
    tag = f"{a.scenario}_{a.context}_{a.policy}_r{a.rep}"
    rid = f"{time.strftime('%Y%m%dT%H%M%S')}_{tag}"
    rdir = OUT / rid
    rdir.mkdir(parents=True, exist_ok=True)
    meta = {"run_id": rid, "kind": "closed_loop", "scenario": a.scenario, "objective": SCENARIOS[a.scenario]["objective"],
            "context": a.context, "policy": a.policy, "ppo_file": a.ppo, "path": SCENARIOS[a.scenario]["steps"],
            "path_str": ">".join(SCENARIOS[a.scenario]["steps"]), "attack": "campaign", "steps": [], "mtd_log": []}
    meta["prepare"] = prepare(a.context, {})
    mm = MultiMTD(in_flight=(a.context == "flight"), log_path=rdir / "mtd_actions.jsonl")
    mm.revert_all()
    cti = LiveCTI(a.model)
    pol = None
    if a.policy == "ppo":
        layout = json.loads((Path(a.ppo).parent / "multi_mtd_ppo_report.json").read_text())["obs_layout"]
        pol = NumpyPolicy(a.ppo, layout)
    procs, br = start_captures(rdir)                       # files, for the record and offline re-analysis
    t0 = time.time()
    meta["t_capture_start"] = t0
    fz, lock, stop_evt = Featurizer(t0), threading.Lock(), threading.Event()
    caps = [threading.Thread(target=live_capture, daemon=True, args=(
                fz, lock, ["tcpdump", "-i", br, "-s", "512", "-U", "-w", "-"], "br", stop_evt)),
            threading.Thread(target=live_capture, daemon=True, args=(
                fz, lock, ["nsenter", "-t", cc_pid(), "-n", "tcpdump", "-i", "wlan1", "-s", "512", "-U", "-w", "-"],
                "wifi", stop_evt))]
    for c in caps:
        c.start()
    time.sleep(20)                                         # pre-attack benign period
    done = threading.Event()
    att = threading.Thread(target=attacker_thread, args=(a.scenario, random.Random(a.seed + 7), meta, done))
    att.start()
    flight = float(a.context == "flight")
    active = np.zeros(len(MECHS))
    # levels the drone may use: in flight none whose measured C2 gap reaches FS_GCS_TIMEOUT, no Wi-Fi moves
    mask = np.ones((len(MECHS), len(LEVELS)), dtype=bool)
    rc = RES / "multi_mtd" / "multi_mtd_ppo_report.json"
    gaps = json.loads(rc.read_text())["measured"]["c2_gap_s"] if rc.exists() else {}
    if flight:
        for i, m in enumerate(MECHS):
            for j, l in enumerate(LEVELS[1:], start=1):
                if m.startswith("wifi_") or (gaps.get(m, {}).get(str(l)) or 0) >= 5.0:
                    mask[i, j] = False
    meta["level_mask"] = {m: [l for j, l in enumerate(LEVELS) if mask[i, j]] for i, m in enumerate(MECHS)}
    w_done, post_until = 0, None
    try:
        while True:
            now = time.time()
            w_last = int(now - t0) - 1                     # last fully elapsed 1 s window
            if w_last >= w_done:
                with lock:
                    rows = [fz.row(w) for w in range(w_last + 1)]
                t_inf = time.time()
                pt, ps, pn = cti.infer(rows)
                lv_probs = None
                if a.policy == "ppo":
                    lv_probs = pol.level_probs(pol.obs(pt, ps, pn, flight, active), mask)
                    level = np.array(LEVELS)[lv_probs.argmax(1)]
                elif a.policy == "static_all":
                    level = np.where(mask[:, -1], 1.0, 0.0)
                elif a.policy == "static_network":
                    level = np.array([1.0 if m in NETWORK else 0.0 for m in MECHS])
                elif a.policy == "threshold":
                    level = np.where(mask[:, -1], float(pt.get("pt_benign", 1.0) < 0.5), 0.0)
                else:
                    level = np.zeros(len(MECHS))
                applied = mm.step(level)
                active = np.array([applied.get(m, 0.0) for m in MECHS])
                pr = level
                top_t = max(pt, key=pt.get)[3:]
                top_s = max(ps, key=ps.get)[3:]
                top_n = max(pn, key=pn.get)[3:]
                meta["mtd_log"].append({
                    "t_rel": w_last + 1, "infer_ms": round(1000 * (time.time() - t_inf), 1),
                    "cti_top": f"{top_t} | {top_s} {ps['ps_' + top_s]:.2f} | next {top_n}",
                    "cti": {"technique": top_t, "scenario": top_s, "p_scenario": ps["ps_" + top_s], "next": top_n},
                    "level_chosen": dict(zip(MECHS, np.round(pr, 3).tolist())),
                    "level_probs": None if lv_probs is None else
                    {m: dict(zip(map(str, LEVELS), np.round(p, 3).tolist())) for m, p in zip(MECHS, lv_probs)},
                    "applied": applied})
                w_done = w_last + 1
            if done.is_set() and post_until is None:
                post_until = time.time() + 15
            if post_until and time.time() > post_until:
                break
            time.sleep(0.2)
    finally:
        att.join(timeout=600)
        mm.revert_all()
        stop_evt.set()
        stop(procs)
        meta["t_capture_end"] = time.time()
        meta["t_attack_start"] = meta["steps"][0]["t_start"] if meta["steps"] else None
        meta["t_attack_end"] = meta["steps"][-1]["t_end"] if meta["steps"] else None
        last = meta["steps"][-1] if meta["steps"] else {}
        gt = last.get("ground_truth")
        meta["objective_reached"] = (gt or {}).get("vehicle_changed") if gt else \
            bool(last.get("attacker_log", {}).get("connected")) and "error" not in last.get("attacker_log", {})
        meta["mtd_actions"] = mm.log
        (rdir / "meta.json").write_text(json.dumps(meta, indent=1, default=str))
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", required=True, choices=list(SCENARIOS))
    ap.add_argument("--context", default="flight", choices=["flight", "ground"])
    ap.add_argument("--policy", default="ppo", choices=["ppo", "none", "static_all", "static_network", "threshold"])
    ap.add_argument("--model", default=str(RES / "cti_scenario_eval" / "cti_model.pkl"))
    ap.add_argument("--ppo", default="")
    ap.add_argument("--rep", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    sh(f"docker cp {ROOT / 'cti' / 'attack_lib.py'} attacker:/tmp/attack_lib.py")
    m = run(a)
    on = sum(len(e["applied"]) for e in m["mtd_log"]) / max(1, len(m["mtd_log"]))
    print(json.dumps({"run": m["run_id"], "objective_reached": m["objective_reached"],
                      "mean_active_mechanisms": round(on, 2),
                      "infer_ms_median": float(np.median([e["infer_ms"] for e in m["mtd_log"]] or [0]))}))
    post("reset", 60)


if __name__ == "__main__":
    main()
