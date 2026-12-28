#!/usr/bin/env python3
"""One run of the stage experiment: a seeker attacks a flying DVD-lite drone for a fixed time under one fixed defence
setting.  No CTI and no learned policy: this checks the mechanisms and measures the payoff table of tifs/game.py.
(The learned policy meets the same attacker in closed_loop_rate.py --attacker-profile seeker.)

  prepare (fresh SITL, take-off, AUTO mission) -> defence on -> BENIGN_S -> attack for --window s -> defence off
  meta.json     steps, attacker (knowledge history, rescans), moves, mtd_actions, endpoint_timeline, member_probes
  mtd_actions.jsonl, br.pcap, wifi.pcap (C2 link: heartbeats, for the resilience R)

Every run of a block uses the same seed, so step lengths, rates and pauses are paired between defences.

usage (root): TIFS_STACK=k stage_run.py --scenario SC1_mission_hijack --defence all --level 3 --block 0 --out DIR
"""
import argparse
import json
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

# per process, read by mtd_internal/multi_mtd.py and tifs/config.py at import
os.environ.update(TIFS_IPS_MODE="move", TIFS_HOP_SCHEDULE="1", TIFS_STATIC_INTENSITY="prob", TIFS_DECOY_MODE="pool")
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd_internal"), str(ROOT / "mtd")]
import multi_mtd  # noqa: E402
from live_parts import PoissonMoves, cc_usage, member_loop, resources  # noqa: E402
from multi_mtd import MultiMTD  # noqa: E402
from tifs.attacker.seeker import run_steps_seeker  # noqa: E402
from tifs.config import ATTACKER, ATTACKER_IP, EXTRA_ALLOW, HARNESS_VERSION, MECHS, STACK  # noqa: E402
from tifs.hop import run_key  # noqa: E402
from tifs.metrics.progress import attack_clock, attack_progress, endpoint_timeline, knowledge_validity  # noqa: E402
from tifs.scenarios import SCENARIOS  # noqa: E402
from tifs.stack_lock import lock_stacks  # noqa: E402
from tifs.testbed import fc_state, prepare, sh, start_captures, stop  # noqa: E402
from web_credential import WebCredential  # noqa: E402

BENIGN_S, TICK_S = 10.0, 0.5
# A setting: moves per second of what moves, intensity 0..1 of what does not.  Fixed test settings, not tuned baselines.
# mav_port_hop at 1/30 with the decoys is the pair the earlier runs showed to interact (EVAL_CRITERIA §39d).
PORTS = {"mav_port_hop": 1 / 30, "web_port_hop": 1 / 60}
DEFENCES = {
    "none": {},
    "address": {"ip_shuffle": 1 / 60},
    "ports": PORTS,
    "decoys": {"mav_decoy": 0.5},
    "ports_decoys": {**PORTS, "mav_decoy": 0.5},
    "swap_decoys": {**PORTS, "mav_decoy": 0.5, "hop_target": "decoy"},
    "all_half": {"hop_target": "decoy", "ip_shuffle": 1 / 120, "mav_port_hop": 1 / 60, "web_port_hop": 1 / 120, "fc_stream_div": 1 / 120,
                 "web_cred_rot": 1 / 120, "mav_decoy": 0.25, "rate_limit": 0.5, "src_quarantine": 1.0},
    # every mechanism that may act in flight, the exchange of places with decoys included
    "all": {"hop_target": "decoy", "ip_shuffle": 1 / 60, "mav_port_hop": 1 / 30, "web_port_hop": 1 / 60, "fc_stream_div": 1 / 60,
            "web_cred_rot": 1 / 60, "mav_decoy": 0.5, "rate_limit": 0.5, "src_quarantine": 1.0},
}
MOVERS = {"ip_shuffle", "mav_port_hop", "web_port_hop", "fc_stream_div"}


def move_clocks(setting, seed):
    """One Poisson clock per mover, each with its own random stream: a mechanism moves at the same times in every arm of
    a block that uses it at the same rate, whatever else is on."""
    clocks = {}
    for m, rate in setting.items():
        if m in MOVERS or m == "web_cred_rot":
            clocks[m] = PoissonMoves(random.Random(f"{seed}|{m}"))
            clocks[m].update(m, rate, 0.0)
    return clocks


class Defence:
    """keeps one setting in force: static mechanisms at their intensity, every mover on its own Poisson clock.
    pauses: the attacker's list of measurement pauses.  Both sides' clocks stand still for them; otherwise the defence
    would move on while the attacker waits (up to 13 % more moves per second of attack, runs of 2026-12-28)."""

    def __init__(self, setting, seed, log_path, lock, pauses=lambda: ()):
        self.setting = {k: v for k, v in setting.items() if k != "hop_target"}
        self.lock, self.error, self.stop_evt, self.pauses = lock, None, threading.Event(), pauses
        self.mm = MultiMTD(in_flight=True, log_path=log_path, event_moves=MOVERS,
                           hop_target=setting.get("hop_target", "new"))
        self.mm.revert_all()
        self.cred = WebCredential(self.mm.log, log_path)
        self.vec = [1.0 if m in MOVERS and m in self.setting else self.setting.get(m, 0.0) for m in MECHS]
        self.clocks, self.moves = move_clocks(self.setting, seed), []
        self.th = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        with self.lock:
            self.mm.step(self.vec)
        self.th.start()

    def _loop(self):
        t0 = time.time()
        try:
            while not self.stop_evt.wait(TICK_S):
                now = attack_clock(time.time(), self.pauses()) - t0
                with self.lock:
                    self.mm.step(self.vec)
                    for m in [m for m, clock in self.clocks.items() if clock.due(now)]:
                        e = self.cred.rotate() if m == "web_cred_rot" else self.mm.move_now(m)
                        self.moves.append({"t": time.time(), "mech": m, "what": e["what"] if e else None})
        except Exception as e:  # noqa: BLE001  (a dead defender must not look like a weak one)
            self.error = repr(e)

    def stop(self):
        self.stop_evt.set()
        if self.th.is_alive():
            self.th.join(timeout=60)
        self.mm.revert_all()
        if self.cred.password != "cyberdrone":
            self.cred.restore()


def run(a):
    arm = f"{a.defence}_idle" if a.level == "idle" else f"{a.defence}_L{a.level}"
    rdir = Path(a.out) / arm / f"b{a.block}"
    rdir.mkdir(parents=True, exist_ok=True)
    path = SCENARIOS[a.scenario]["steps"]
    meta = {"kind": "stage_run", "run_id": f"{arm}_b{a.block}", "scenario": a.scenario, "objective": SCENARIOS[a.scenario]["objective"], "path": path,
            "arm": arm, "defence": a.defence, "setting": DEFENCES[a.defence], "level": a.level,
            "block": a.block, "seed": a.seed, "stack": STACK, "context": "flight", "window_s": a.window,
            "attacker_type": "member" if ATTACKER_IP in EXTRA_ALLOW else "outsider",
            "harness_version": HARNESS_VERSION, "steps": [], "attacker": {}, "member_probes": [], "argv": sys.argv,
            "git": subprocess.run(["git", "-c", "safe.directory=*", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
                                  capture_output=True, text=True).stdout.strip()}
    # both the keyed hops and the decoy places: new in every block, the same for all arms of a block
    os.environ["TIFS_HOP_KEY"] = multi_mtd.HOP_KEY = run_key(a.seed)
    # every run starts from the published configuration, also after a run that was killed
    defence = Defence(DEFENCES[a.defence], a.seed + 11, rdir / "mtd_actions.jsonl", threading.Lock(),
                      pauses=lambda: meta["attacker"].get("pauses", ()))
    defence.cred.restore()
    meta["prepare"] = prepare("flight")
    meta["fc_before"] = fc_state()
    procs, stop_evt, member = [], threading.Event(), None
    try:
        if not meta["prepare"]["ok"]:
            raise RuntimeError("vehicle not ready")
        sh(f"docker cp {ROOT / 'cti' / 'attack_lib.py'} {ATTACKER}:/tmp/attack_lib.py", check=True)
        if defence.setting.get("mav_decoy"):          # before the clock starts: the first start takes about 40 s
            defence.mm.start_decoy_pool()
        procs, _ = start_captures(rdir)
        meta["t_capture_start"] = time.time()
        defence.start()
        member = threading.Thread(target=member_loop, args=(defence.mm, defence.lock, meta["member_probes"], stop_evt))
        member.start()
        time.sleep(max(0.0, meta["t_capture_start"] + BENIGN_S - time.time()))
        use = cc_usage()
        if a.level == "idle":                         # no attacker: what the defence itself costs
            t = time.time()
            time.sleep(a.window)
            meta["attacker"].update(profile="none", ended="idle", t_start=t, t_end=time.time())
        else:
            run_steps_seeker(path, random.Random(a.seed + 7), meta["steps"], budget_s=a.window, level=int(a.level),
                             record=meta["attacker"])
        meta["resources"] = resources(use, cc_usage())
    except Exception as e:  # noqa: BLE001
        meta["error"] = repr(e)
    finally:
        # the alarm of a dead defender comes before revert_all, which would hide it
        meta["mtd_error"] = defence.error
        meta["fc_after"] = fc_state()
        defence.stop()
        stop_evt.set()
        if member is not None:
            member.join(timeout=30)
        stop(procs)
        meta["t_capture_end"] = time.time()
        meta["moves"], meta["mtd_actions"] = defence.moves, defence.mm.log
        meta["endpoint_timeline"] = endpoint_timeline(defence.mm.log)
        meta["t_attack_start"] = meta["attacker"].get("t_start")
        meta["t_attack_end"] = meta["attacker"].get("t_end")
        meta["valid_run"] = ("error" not in meta and meta["mtd_error"] is None
                             and meta["attacker"].get("ended") in ("path_done", "time_up", "idle"))
        (rdir / "meta.json").write_text(json.dumps(meta, indent=1, default=str))
    p = attack_progress(meta)
    print(json.dumps({"arm": meta["arm"], "block": a.block, "scenario": a.scenario, "valid": meta["valid_run"],
                      "error": meta.get("error") or meta["mtd_error"], "ended": meta["attacker"].get("ended"),
                      **{k: p.get(k) for k in ("progress", "deepest_stage", "time_to_stage", "attempts",
                                               "decoy_attempts", "rescans")},
                      "knowledge": knowledge_validity(meta).get("mavlink"),
                      "moves": len(meta["moves"]), "run_s": round(time.time() - T0, 1)}), flush=True)


T0 = time.time()
if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scenario", choices=list(SCENARIOS), required=True)
    ap.add_argument("--defence", choices=list(DEFENCES), required=True)
    ap.add_argument("--level", choices=["0", "1", "2", "3", "4", "idle"], default="4", help="seeker level; idle: no attack")
    ap.add_argument("--window", type=float, default=300.0)
    ap.add_argument("--block", type=int, default=0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    lock_stacks([STACK])
    run(args)
