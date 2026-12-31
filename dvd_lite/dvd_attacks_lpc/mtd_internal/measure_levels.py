#!/usr/bin/env python3
"""
EVAL_CRITERIA §25 (E-B): per-level effect of every mechanism against the outsider A2 attacker, with the CTI link
logged per window.  WSL host, root, the stack's testbed lock held; TIFS_STACK selects the stack.

A cell = (spec "mech@level" or "none", technique, rep).  Per cell: prepare(context); captures (br.pcap, wifi.pcap)
for the CTI; MultiMTD with TIFS_STATIC_INTENSITY=prob semantics held at the level for the whole cell (moving
mechanisms keep moving: Stepper); A2 attacker = recon_scan -> learned endpoints -> technique, one retry after a fresh
recon if it failed.  meta.json carries every attacker step as a ground-truth step, so cti/build_windows.window_rows
and the deployed TCN (cti/live_cti_hier.LiveCTIHier.infer_batch, causal, identical to the live call) give the
per-window CTI outputs offline on the same clock (post: `measure_levels.py windows`).

  measure_levels.py run  --plan eb --part 0/2 --reps 3 --out DIR
  measure_levels.py windows --out DIR            (.venv_gpu python: adds the pt_/ps_/pn_ columns per window)
"""
import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

# --------------------------------------------------------------------------------------------------- plan (§25)
MAV7 = ["mavlink_fingerprint", "param_extract", "mission_extract", "mode_inject", "battery_spoof",
        "waypoint_inject", "flight_termination"]
ALL9 = ["recon_scan", "cc_bruteforce"] + MAV7
PLANS = {
    "eb": ([("none", t) for t in ALL9]
           + [(f"src_quarantine@{l}", t) for l in (0.5, 1.0) for t in ALL9]
           + [(f"mav_decoy@{l}", t) for l in (0.5, 1.0) for t in MAV7]
           + [(f"rate_limit@{l}", t) for l in (0.5, 0.75, 1.0) for t in ("recon_scan", "cc_bruteforce",
                                                                          "mavlink_fingerprint")]
           + [(f"mav_port_hop@{l}", t) for l in (0.5, 0.75, 1.0) for t in ("param_extract", "mode_inject",
                                                                             "waypoint_inject")]
           + [(f"web_port_hop@{l}", "cc_bruteforce") for l in (0.5, 0.75, 1.0)]),
    # §25c: every (mechanism, technique) pair the plan above and §23 M2 leave out and that is not structurally
    # no-contact (STRUCTURAL_NO_CONTACT in tools/build_inputs_e.py)
    "eb2": ([(f"mav_decoy@{l}", "recon_scan") for l in (0.5, 1.0)]
            + [(f"rate_limit@{l}", t) for l in (0.5, 0.75, 1.0) for t in ("param_extract", "mission_extract",
                                                                           "mode_inject", "battery_spoof",
                                                                           "waypoint_inject", "flight_termination")]
            + [(f"mav_port_hop@{l}", t) for l in (0.5, 0.75, 1.0) for t in ("recon_scan", "mavlink_fingerprint",
                                                                             "mission_extract", "battery_spoof",
                                                                             "flight_termination")]
            + [(f"web_port_hop@{l}", "recon_scan") for l in (0.5, 0.75, 1.0)]
            + [(f"ip_shuffle_move@{l}", t) for l in (0.5, 0.75, 1.0) for t in ("mavlink_fingerprint", "battery_spoof",
                                                                                "waypoint_inject",
                                                                                "flight_termination")]
            # EVAL_CRITERIA 25 deviation 3: the top level against the techniques M2 covers too (M2 runs one spec x
            # technique at a time in a shuffled order on stack 0 only; the simulator needs these cells before M2 ends)
            + [("ip_shuffle_move@1.0", t) for t in ("recon_scan", "param_extract", "mission_extract", "mode_inject",
                                                     "cc_bruteforce")]),
    "smoke": [("mav_decoy@0.5", "param_extract"), ("src_quarantine@0.5", "recon_scan")],
}
DUR = {"recon_scan": 20, "cc_bruteforce": 20}
RATE = {"cc_bruteforce": 4.0, "battery_spoof": 5.0, "mode_inject": 0.5}


# §25 deviation 1 (priority order, 2026-12-25): decisive cells first; nothing dropped, only reordered.
#   tier 1: levels whose stop is plausibly strictly between 0 and 1 (static mechanisms below 1.0, movers at the middle
#           rate) and the no-MTD baselines every stop is divided by
#   tier 2: level 1.0 of every mechanism (near-certain 0 or 1 from earlier matrices) and the movers' slowest rate
#   tier 3: nothing else is left; kept for completeness
def tier(spec):
    if spec.startswith(MB_PREFIX):
        return 0
    if spec.startswith(FS_PREFIX):
        return 0                       # §25d fullscan outsider: first in every rep
    if spec == "none":
        return 1
    m, _, l = spec.partition("@")
    l = float(l)
    if m in ("rate_limit", "mav_decoy", "src_quarantine"):
        return 1 if l < 1.0 else 2
    if m in ("mav_port_hop", "web_port_hop", "ip_shuffle_move"):
        # EVAL_CRITERIA 25 deviation 2: in rate mode the simulator reads mover effect rows at the top level only;
        # the mid levels are paper-table extras, measured after every rep of tiers 1-2 (EXTRA_TIER)
        return 1 if l == 1.0 else EXTRA_TIER
    return 3


EXTRA_TIER = 9
PLANS["prio"] = PLANS["eb"] + PLANS["eb2"]

# §25d (2026-12-25): the movers at their top level against the fullscan outsider (outsider_active: top-port sweep, a
# full TCP sweep of every CC-like host, MAVLink / HTTP fingerprinting), with no-MTD controls under the same recon.
# Techniques a mover can touch (web_port_hop x MAVLink and mav_port_hop x cc_bruteforce are structural no-contact,
# §25c).  Spec prefix "fs/"; rows carry capability "fullscan"; E-B rows stay "topports".
FS_PREFIX = "fs/"
FS_ENV = "-e ATT_SCAN=full -e ATT_SCAN_HOST=auto -e ATT_FINGERPRINT=1"
_ALL_T = ("recon_scan", "mavlink_fingerprint", "param_extract", "mission_extract", "mode_inject", "battery_spoof",
          "cc_bruteforce", "waypoint_inject", "flight_termination")
PLANS["fs"] = ([(FS_PREFIX + "none", t) for t in _ALL_T]
               + [(FS_PREFIX + "ip_shuffle_move@1.0", t) for t in _ALL_T]
               + [(FS_PREFIX + "mav_port_hop@1.0", t) for t in _ALL_T if t != "cc_bruteforce"]
               + [(FS_PREFIX + "web_port_hop@1.0", t) for t in ("recon_scan", "cc_bruteforce")])
PLANS["prio2"] = PLANS["prio"] + PLANS["fs"]

# §30 G1 (2026-12-25, smoke gate before any member measurement): a Wi-Fi member attacker (PSK known, own address
# 192.168.13.200 allow-listed via TIFS_EXTRA_ALLOW, as a member) with active fullscan recon of the Wi-Fi segment and
# fingerprinting, no sniffing; the movers at 1.0 and none.  Spec prefix "mb/"; rows carry standing "member".
MB_PREFIX = "mb/"
_G1_T = {"none": ("param_extract", "mode_inject", "cc_bruteforce"), "mav_port_hop@1.0": ("param_extract", "mode_inject"),
         "web_port_hop@1.0": ("cc_bruteforce",), "ip_shuffle_move@1.0": ("param_extract", "mode_inject", "cc_bruteforce")}
PLANS["g1"] = [(MB_PREFIX + m, t) for m, ts in _G1_T.items() for t in ts]
# §30 member rows (after G1/G2): the §25d cells (movers at top level x the techniques they can touch, none controls)
# against the Wi-Fi member, n = 3
PLANS["mb"] = [(MB_PREFIX + s[len(FS_PREFIX):], t) for s, t in PLANS["fs"]]
# §36 (2026-12-25 23:4x): the member's p_learn as a function of the move rate.  Keyed ip_shuffle moved as in the
# closed loop (event moves, Poisson at rho = 1/P from switch-on; "static" = one alias applied, no move) + none controls
S36_LEVELS = ("20", "60", "180", "600", "static")
PLANS["s36"] = ([(MB_PREFIX + f"ip_shuffle_rate@{p}", t) for p in S36_LEVELS for t in _G1_T["none"]]
                + [(MB_PREFIX + "none", t) for t in _G1_T["none"]])
# §39 (2026-12-26): the same for the keyed port hops (TIFS_HOP_SCHEDULE=1, event moves = next hop slot, as in the
# closed loop): mav_port_hop x the MAVLink techniques a member runs, web_port_hop x cc_bruteforce, + none controls
S39_LEVELS = ("20", "60", "120", "600", "static")
PLANS["s39"] = ([(MB_PREFIX + f"mav_port_hop_rate@{p}", t) for p in S39_LEVELS for t in ("param_extract", "mode_inject")]
                + [(MB_PREFIX + f"web_port_hop_rate@{p}", "cc_bruteforce") for p in S39_LEVELS]
                + [(MB_PREFIX + "none", t) for t in _G1_T["none"]])
# §39b (addendum): both port hops on at the same rate (as the §37 PPO ran them), each its own Poisson stream, x the
# MAVLink techniques (the two unknown high ports make the MAVLink endpoint ambiguous)
PLANS["s39b"] = [(MB_PREFIX + f"both_port_hop_rate@{p}", t) for p in S39_LEVELS for t in ("param_extract", "mode_inject")]
# §39d: mav_decoy 0.5 + mav_port_hop at the same rates (the decoy x hop interaction of §37b): scored with the decoy
# contact (scenario_runner.decoy_lines) as the closed loop scores it, step_achieved(..., deceived)
PLANS["s39d"] = [(MB_PREFIX + f"decoy_hop_rate@{p}", t) for p in S39_LEVELS for t in ("param_extract", "mode_inject")]
S39D_DECOY = 0.5
SHUFFLE_SEED = {"s36": 3600, "s39": 3900, "s39b": 3950, "s39d": 3970}
RATE_SEED = {"s36": 36000, "s39": 39000, "s39b": 39500, "s39d": 39700}
RATE_MECHS = {"ip_shuffle_rate": "ip_shuffle", "mav_port_hop_rate": "mav_port_hop", "web_port_hop_rate": "web_port_hop",
              "both_port_hop_rate": "mav_port_hop", "decoy_hop_rate": "mav_port_hop"}


class RateStepper:
    """§36: one thread steps the mechanisms every 0.2 s and makes the keyed ip_shuffle moves as Poisson events at
    rate rho (exponential gaps from switch-on), as mtd/closed_loop_rate.py does; rho = 0: the switch-on alias only"""

    def __init__(self, mm, a, rho, rng, mover="ip_shuffle"):
        import threading
        self.mm, self.a, self.rho, self.rng, self.stop = mm, a, rho, rng, threading.Event()
        self.mover = mover
        self.th = threading.Thread(target=self.run, daemon=True)

    def run(self):
        movers = self.mover if isinstance(self.mover, (list, tuple)) else [self.mover]
        nxt = {m: (time.time() + self.rng.expovariate(self.rho) if self.rho > 0 else None) for m in movers}
        while not self.stop.is_set():
            self.mm.step(self.a)
            for m in movers:
                if nxt[m] is not None and time.time() >= nxt[m]:
                    self.mm.move_now(m)
                    nxt[m] = time.time() + self.rng.expovariate(self.rho)
            time.sleep(0.2)

    def __enter__(self):
        self.mm.step(self.a)
        self.th.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.th.join(timeout=10)


def closed_loop_techs():
    """techniques of the closed-loop scenarios (EVAL_CRITERIA 28: SC2/SC4/SC6/SC7)"""
    from tifs.scenarios import SCENARIOS
    return {t for n, s in SCENARIOS.items() if n.split("_")[0] in ("SC2", "SC4", "SC6", "SC7") for t in s["steps"]}


def plan_cells(name, reps, part):
    cells = PLANS[name]
    out, extra = [], []
    cl = closed_loop_techs() if name == "prio2" else set()
    for k in range(reps):
        tiers = sorted({tier(s) for s, _ in cells}) if name in ("prio", "prio2") else [None]
        for tr in tiers:
            blk = [c for c in cells if tr is None or tier(c[0]) == tr]
            random.Random(SHUFFLE_SEED.get(name, 2000) + k + (0 if tr is None else 100 * tr)).shuffle(blk)
            if tr == 0:
                blk.sort(key=lambda c: c[1] not in cl)          # closed-loop techniques first (stable: shuffled)
            (extra if tr == EXTRA_TIER else out).extend((s, t, k) for s, t in blk)
    out += extra
    i, n = (int(v) for v in part.split("/"))
    return out[i::n]


def claim(out, cid, stack):
    """work sharing between stacks: a cell is claimed by creating claims/<cid> (atomic); a claim of this stack left
    by a run that died before writing its row is released when the stack starts again"""
    d = out / "claims"
    d.mkdir(exist_ok=True)
    try:
        (d / cid).mkdir()
    except FileExistsError:
        return False
    (d / cid / "by").write_text(str(stack))
    return True


def release_stale(out, stack, done):
    d = out / "claims"
    if not d.exists():
        return
    for c in d.iterdir():
        f = c / "by"
        if c.name not in done and f.exists() and f.read_text().strip() == str(stack):
            f.unlink()
            c.rmdir()


MAX_TRIES = 3
# the socket errors that mean "the endpoint the attacker knew is gone" (PR 4 multi_mtd_ppo.NET_BLOCK, same pattern)
NET_BLOCK = re.compile(r"Connection refused|No route to host|Network is unreachable|Errno 11[013]\b|\(11[013],|"
                       r"\(101,|Connection timed out", re.I)


def row_valid(r):
    """valid effect row: ok / attack_timeout, or a socket refusal under an active mechanism (its effect, §11.6);
    any other tool error and every env error are invalid and re-measured"""
    st = r.get("status", "ok")
    if st in ("ok", "attack_timeout"):
        return True
    if st == "tool_error" and r.get("mech") != "none":
        lg = r.get("attacker_log") if isinstance(r.get("attacker_log"), dict) else {}
        return bool(NET_BLOCK.search(str(lg.get("error", ""))))
    return False


def cell_id(s, t, k):
    return f"{s.replace('@', '_').replace('/', '_')}__{t}__r{k}"


def cmd_run(x):
    import os
    os.environ.setdefault("TIFS_STATIC_INTENSITY", "prob")
    import multi_mtd
    from multi_mtd import MultiMTD
    from measure_ips import DEFAULT_KNOWN, STACK_ENV, Stepper
    from tifs.config import (ATTACKER, CC_IP, CC_WIFI_IP, GCS_WIFI_IP, HARNESS_VERSION, MAV_PORT, MECHS, STACK,
                             WEB_PORT)
    from tifs import wifi_attacker as wa
    WIFI_NET = CC_WIFI_IP.rsplit(".", 1)[0]
    from tifs.scenario_runner import attack_status, step_achieved
    from tifs.taxonomy import CHANGES_VEHICLE
    from tifs.testbed import (fc_state, kill_attacks, learned_endpoints, parse_events, prepare, run_attack, sh,
                              start_captures, state_changed, stop)
    import subprocess

    out = Path(x.out)
    (out / "runs").mkdir(parents=True, exist_ok=True)
    shared = x.plan in ("prio", "prio2", "s36", "s39", "s39b", "s39d")
    from tifs.scenario_runner import decoy_lines
    rows_f = out / (f"rows_stack{STACK}.jsonl" if shared else f"rows_part{x.part.replace('/', 'of')}.jsonl")

    def done_cells():
        """cells with a valid row, or with MAX_TRIES rows (a cell whose every try is a tool / env error stays invalid
        and is reported, not retried for ever)"""
        d, n = set(), {}
        for f in list(out.glob("rows_part*.jsonl")) + list(out.glob("rows_stack*.jsonl")):
            for line in f.read_text().splitlines():
                if line.strip():
                    r = json.loads(line)
                    n[r["cell_id"]] = n.get(r["cell_id"], 0) + 1
                    if row_valid(r):
                        d.add(r["cell_id"])
        return d | {c for c, v in n.items() if v >= MAX_TRIES}

    done = done_cells()
    if shared:
        release_stale(out, STACK, done)
    sh(f"docker cp {HERE.parent / 'cti' / 'attack_lib.py'} {ATTACKER}:/tmp/attack_lib.py")
    cells = plan_cells(x.plan, x.reps, x.part)

    def next_cell():
        # every time from the top of the order: a cell released by a dead run of any stack is taken next, not lost
        # behind the runners' positions (2026-12-25: three tier-1 cells were left unclaimed that way)
        dn = done_cells() if shared else done
        for s, tech, k in cells:
            cid = cell_id(s, tech, k)
            if cid in dn or cid in done:
                continue
            if shared and not claim(out, cid, STACK):
                continue
            return s, tech, k
        return None

    while True:
        nx = next_cell()
        if nx is None:
            break
        s, tech, k = nx
        cid = cell_id(s, tech, k)
        done.add(cid)
        member = s.startswith(MB_PREFIX)
        fs = s.startswith(FS_PREFIX) or member
        spec = s[len(FS_PREFIX):] if fs else s
        if member:
            att_env = (f"-e ATT_WORDLIST=dvd -e ATT_RECON_NET={WIFI_NET}.0/24 -e ATT_RECON_HOSTS={CC_WIFI_IP} "
                       f"{FS_ENV} -e ATT_SCAN_CC={CC_WIFI_IP}")
            known0, lnet, lskip = wa.endpoints(), WIFI_NET, (GCS_WIFI_IP, wa.IP)
        else:
            att_env = (STACK_ENV.replace(f"-e ATT_SCAN_HOST={CC_IP}", "") + f" {FS_ENV} -e ATT_SCAN_CC={CC_IP}"
                       if fs else STACK_ENV)
            known0, lnet, lskip = DEFAULT_KNOWN, "", ()
        mech, _, lvl = spec.partition("@")
        ips_mode, rho, both = None, None, mech == "both_port_hop_rate"
        if mech in RATE_MECHS:                        # §36/§39: keyed mover, Poisson event moves at rho = 1 / P
            rho = 0.0 if lvl == "static" else 1.0 / float(lvl)
            mech, lvl = RATE_MECHS[mech], 1.0
            if mech == "ip_shuffle":
                ips_mode = "move"
        lvl = float(lvl or 0.0)
        if mech == "ip_shuffle_move":                 # keyed move variant (§23), mechanism slot ip_shuffle
            mech, ips_mode = "ip_shuffle", "move"
        a = [0.0] * len(MECHS)
        if mech != "none":
            a[MECHS.index(mech)] = lvl
        if both:
            a[MECHS.index("web_port_hop")] = lvl
        if spec.startswith("decoy_hop_rate"):
            a[MECHS.index("mav_decoy")] = S39D_DECOY
        movers_ev = ("mav_port_hop", "web_port_hop") if both else (mech,)
        prep = prepare(x.context)
        rdir = out / "runs" / cid
        rdir.mkdir(parents=True, exist_ok=True)
        mm = MultiMTD(in_flight=(x.context == "flight"), static_intensity="prob", ips_mode=ips_mode,
                      event_moves=movers_ev if rho is not None else ())
        mm.revert_all()
        procs, _br = start_captures(rdir)
        t_cap0 = time.time()
        steps, attempts = [], []

        def do_step(t, known):
            t0 = time.time()
            gt_before = fc_state() if t in CHANGES_VEHICLE else None
            timed_out, rc, out_s = False, None, ""
            d0 = decoy_lines() if x.plan == "s39d" else None
            try:
                r = run_attack(t, DUR.get(t, 15), RATE.get(t, 1.0), known=known, extra_env=att_env)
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
            deceived = (decoy_lines() > d0) if d0 is not None else False
            if d0 is not None:
                log = dict(log, deceived=deceived)        # §39d: kept in the attempt's attacker_log
            try:
                ok = step_achieved(t, log, gt, deceived)
            except KeyError as e:
                # no result fields: a timed-out attack (e.g. starved by quarantine) did not achieve -> attack_timeout;
                # otherwise the tool broke -> recorded as an error, so the row is a tool/env error and not an effect
                ok = False
                if not timed_out:
                    log = dict(log, error=f"attacker output has no result fields ({e})")
            steps.append({"technique": t, "t_start": t0, "t_end": time.time(), "i": len(steps), "achieved": ok})
            return log, gt, rc, timed_out, ok

        def current():
            """the endpoints in force right now (what a member is told): for 'saw the current endpoint'"""
            base, key = (CC_WIFI_IP, "ip_shuffle_wifi") if member else (CC_IP, "ip_shuffle")
            ip = mm.param.get(key) if ("ip_shuffle" in mm.active and mm.ips_mode == "move") else base
            mp = mm.param.get("mav_port_hop") if "mav_port_hop" in mm.active else MAV_PORT
            wp = mm.param.get("web_port_hop") if "web_port_hop" in mm.active else WEB_PORT
            return {"ATT_ROUTER": f"tcp:{ip or base}:{mp or MAV_PORT}",
                    "ATT_WEB": f"http://{ip or base}:{wp or WEB_PORT}/login"}

        def run():
            for i in range(2):
                rlog, _, _, _, rok = do_step("recon_scan", known0)
                known = learned_endpoints(rlog, known0, net=lnet, skip=lskip)
                cur_end = current()                        # at the end of the recon
                rec = {"recon_s": round(steps[-1]["t_end"] - steps[-1]["t_start"], 2), "current_at_recon_end": cur_end,
                       "saw_current": {k2: known.get(k2) == v for k2, v in cur_end.items()}}
                if tech == "recon_scan":
                    attempts.append({"achieved": rok, "attacker_log": rlog, "known": known, "status": "ok", **rec})
                else:
                    cur_c = current()                      # at the technique's connect
                    log, gt, rc, to, ok = do_step(tech, known)
                    attempts.append({"achieved": ok, "attacker_log": log, "ground_truth": gt, "attack_rc": rc,
                                     "attack_timeout": to, "status": attack_status(rc, to, log), "known": known,
                                     "recon_open_ports": rlog.get("open_ports"), **rec,
                                     "current_at_connect": cur_c,
                                     "known_current_at_connect": {k2: known.get(k2) == v for k2, v in cur_c.items()}})
                if attempts[-1]["achieved"]:
                    break

        join = None
        if member:
            join = wa.join(ip=wa.IP)                       # PSK holder on the C2 Wi-Fi with its own address
        # §39: measured CC CPU over the cell (CC container cgroup + this process, as measure_mtd_resources); the
        # attack's own load on the CC is included, so it is compared with the none cells of the same technique
        from measure_mtd_resources import cg_usage, self_cpu
        from tifs.config import CC as CC_CT
        cpu0 = (cg_usage(CC_CT), self_cpu(), time.time())
        t_on = time.time()
        try:
            if member and not (join.get("associated") and join.get("ping_replies")):
                attempts.append({"achieved": False, "status": "env_error", "attacker_log": {"error": "wifi join failed"},
                                 "join": join})
            elif mech != "none":
                with (RateStepper(mm, a, rho, random.Random(RATE_SEED.get(x.plan, 36000)
                                                            + PLANS[x.plan].index((s, tech)) + 1000 * k),
                                 mover=list(movers_ev))
                      if rho is not None else Stepper(mm, a)):
                    time.sleep(1.0)
                    run()
            else:
                run()
        finally:
            cpu1 = (cg_usage(CC_CT), self_cpu(), time.time())
            acts = [e for e in mm.log if e["t"] >= t_on - 1]
            mm.revert_all()
            if member:
                wa.leave()
            time.sleep(1.0)
            stop(procs)
        t_cap1 = time.time()
        for j, st in enumerate(steps):
            st["next_technique"] = steps[j + 1]["technique"] if j + 1 < len(steps) else "END"
        meta = {"run_id": f"eb_s{STACK}_{cid}", "attack": tech, "context": x.context, "kind": "eb_cell",
                "scenario": "none", "path_str": ">".join(st["technique"] for st in steps),
                "t_capture_start": t_cap0, "t_capture_end": t_cap1,
                "t_attack_start": steps[0]["t_start"] if steps else None,
                "t_attack_end": steps[-1]["t_end"] if steps else None, "steps": steps,
                "spec": s, "mech": mech, "level": lvl, "intensity": dict(zip(MECHS, a)), "t_mtd_on": t_on,
                "mtd_log": acts, "stack": STACK}
        (rdir / "meta.json").write_text(json.dumps(meta, indent=1, default=str))
        last = attempts[-1]
        movers = ("ip_shuffle_move", "mav_port_hop", "web_port_hop")
        cap = "fullscan" if fs else ("topports" if spec == "none" or spec.split("@")[0] in movers else None)
        row = {"cell_id": cid, "mech": spec if mech != "none" else "none", "level": lvl, "tech": tech,
               "capability": cap, "attacker_recon_env": att_env,
               "context": x.context, "rep": k, "achieved": any(at["achieved"] for at in attempts),
               "achieved_first": attempts[0]["achieved"], "n_attempts": len(attempts),
               "h_s": [round(st["t_end"] - st["t_start"], 2) for st in steps if st["technique"] == "recon_scan"],
               "attacker_log": last.get("attacker_log"), "ground_truth": last.get("ground_truth"),
               "status": last.get("status", "ok"), "attack_rc": last.get("attack_rc"),
               "attack_timeout": last.get("attack_timeout", False), "deceived": False, "attempts": attempts,
               "static_intensity": "prob", "moves": sum(1 for e in acts if e.get("what") == "move"),
               "move_rate": rho, "move_times": [e["t"] for e in acts if e.get("what") == "move"],
               "harness_version": HARNESS_VERSION, "standing": "member" if member else "outsider", "join": join,
               "attacker": ("member_wifi_active_fullscan" if member else
                            "outsider_A2_rescan_fullscan" if fs else "outsider_A2_rescan"), "stack": STACK,
               "prepare": prep, "run_dir": str(rdir), "t": time.time(),
               "cc_cpu_s": (None if cpu0[0] is None or cpu1[0] is None else
                            (cpu1[0] - cpu0[0] + cpu1[1] - cpu0[1]) / max(cpu1[2] - cpu0[2], 1e-6)),
               "cpu_window_s": round(cpu1[2] - cpu0[2], 1)}
        with rows_f.open("a") as f:
            f.write(json.dumps(row, default=str) + "\n")
        if not row_valid(row):
            # a tool / env error says nothing about the mechanism: the cell is measured again (up to MAX_TRIES rows)
            done.discard(cid)
            if shared:
                c = out / "claims" / cid
                (c / "by").unlink(missing_ok=True)
                c.rmdir()
        print(json.dumps({kk: row[kk] for kk in ("cell_id", "achieved", "achieved_first", "h_s", "moves",
                                                  "status")}), flush=True)


def cmd_windows(x):
    """per-window table on one clock: features -> deployed TCN outputs, intensity vector, step/stage, outcome"""
    import pandas as pd
    sys.path.insert(0, str(HERE.parent / "cti"))
    from build_windows import window_rows
    from live_cti_hier import LiveCTIHier
    cti = LiveCTIHier(x.model_dir)
    out = Path(x.out)
    rows = {}
    # rows_stack*: the shared priority queue (§25 deviation 1) writes one file per stack
    for f in list(out.glob("rows_part*.jsonl")) + list(out.glob("rows_stack*.jsonl")):
        for line in f.read_text().splitlines():
            r = json.loads(line)
            if r["cell_id"] not in rows or row_valid(r):      # the valid row of a re-measured cell
                rows[r["cell_id"]] = r
    frames = []
    for cid, r in sorted(rows.items()):
        d = Path(r["run_dir"])
        if not (d / "meta.json").exists():
            continue
        meta = json.loads((d / "meta.json").read_text())
        w = window_rows(d)
        df = pd.DataFrame(w).fillna(0)
        df = pd.concat([df.reset_index(drop=True), cti.infer_batch(w).reset_index(drop=True)], axis=1)
        for m, u in meta["intensity"].items():
            df[f"u_{m}"] = u
        df["spec"], df["cell_id"], df["cell_achieved"] = meta["spec"], cid, r["achieved"]
        frames.append(df)
        print("ok", cid, len(df), flush=True)
    pd.concat(frames).to_csv(out / "windows_cti.csv", index=False)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("run")
    a.add_argument("--plan", default="eb", choices=sorted(PLANS))
    a.add_argument("--part", default="0/1")
    a.add_argument("--reps", type=int, default=3)
    a.add_argument("--context", default="flight")
    a.add_argument("--out", required=True)
    w = sub.add_parser("windows")
    w.add_argument("--out", required=True)
    w.add_argument("--model-dir", default="/home/user/tifs/results/cti_live")
    x = ap.parse_args()
    {"run": cmd_run, "windows": cmd_windows}[x.cmd](x)


if __name__ == "__main__":
    main()
