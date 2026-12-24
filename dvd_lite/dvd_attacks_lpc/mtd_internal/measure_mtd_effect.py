#!/usr/bin/env python3
"""
Pipeline step 06 - measured effect of every MTD mechanism (at an intensity) on every attack technique.

For each mechanism spec m ("none" = reference, "name" = intensity 1.0, "name@0.5" = intensity 0.5) and technique t:
  1. prepare the vehicle (flight; ground for the Wi-Fi mechanisms, which are refused in flight)
  2. switch m on, probe the legitimate operator client (published and informed endpoints)
  3. run t with the attacker's pre-MTD knowledge (tcp:10.13.0.3:5760, web :3000)
  4. record attacker tool result, real vehicle change (FC on the CC loopback), decoy log growth, C2 heartbeat gap
  5. switch m off
"achieved" = tifs.scenario_runner.step_achieved (one definition for steps 02, 06 and 08).

Output ~/tifs/results/mtd_effect_matrix.json {"rows": [...]}; used by mtd/multi_mtd_ppo.py.
usage: measure_mtd_effect.py [--reps 1] [--mechs none,ip_shuffle,rate_limit@0.5,...] [--techs ...]
"""
import argparse
import json
import random
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from multi_mtd import MultiMTD  # noqa: E402
from tifs.attacks.success import HarnessError  # noqa: E402
from tifs.config import CC_IP, EFFECT_MATRIX, HARNESS_V3, HARNESS_VERSION, MAV_PORT, MECHS, WEB_PORT, WIFI_MECHS  # noqa: E402
from tifs.probes import decoy_lines, gcs_heartbeat_monitor, legit_probe, max_gap_since  # noqa: E402
from tifs.taxonomy import CHANGES_VEHICLE, TECHNIQUES  # noqa: E402
from tifs.scenario_runner import attack_status, step_achieved as achieved  # noqa: E402
from tifs.provenance import provenance  # noqa: E402
from tifs.testbed import fc_state, kill_attacks, parse_events, prepare, run_attack, sh, state_changed  # noqa: E402

DUR = {"recon_scan": 20, "cc_bruteforce": 20, "link_flood": 15}
V3_IMPACT = {"battery_spoof": "forged_at_gcs", "link_flood": "c2_gap_attack_s"}     # impact seen at the GCS
RATE = {"cc_bruteforce": 4.0, "link_flood": 200.0, "battery_spoof": 5.0, "mode_inject": 0.5}


def parse_spec(spec):
    """'name[@level][:ground]'; ':ground' forces the ground context (reference cells for the Wi-Fi mechanisms,
    which are measured on the ground)"""
    name, _, lvl = spec.split(":")[0].partition("@")
    return name, (float(lvl) if lvl else 1.0)


def score(tech, log, gt, deceived, status):
    """(achieved, status): a cell whose outcome cannot be scored is achieved = None, status env_error (measured again
    with --remeasure-env-errors), not a crash of the whole matrix and not a block"""
    try:
        if HARNESS_V3 and gt is not None and tech in V3_IMPACT and gt.get(V3_IMPACT[tech]) is None:
            raise HarnessError(f"GCS monitor returned no {V3_IMPACT[tech]}")
        return achieved(tech, log, gt, deceived), status
    except (KeyError, HarnessError) as e:
        print(f"unscorable: {tech}: {e!r}", flush=True)
        return None, "env_error"


def one(mm: MultiMTD, spec, tech, ctx):
    name, level = parse_spec(spec)
    a = [0.0] * len(MECHS)
    if name != "none":
        a[MECHS.index(name)] = level
    gt_before = fc_state() if tech in CHANGES_VEHICLE else None
    dur = DUR.get(tech, 15)
    store = {}
    mon = gcs_heartbeat_monitor(dur + 12, store)
    time.sleep(1.5)
    t0 = time.time()
    active = mm.step(a)
    applied = [e for e in mm.log if e["t"] >= t0]
    time.sleep(1.0)
    legit = legit_probe()
    legit_informed = legit_probe(CC_IP, mm.param.get("mav_port_hop", MAV_PORT), mm.param.get("web_port_hop", WEB_PORT))
    d0 = decoy_lines()
    timed_out = False
    t_att = time.time()
    try:
        r = run_attack(tech, dur, RATE.get(tech, 1.0), extra_env="-e ATT_WORDLIST=dvd")
        rc, out_s = r.returncode, r.stdout
    except subprocess.TimeoutExpired as e:
        # the tool hung (e.g. its packets are silently dropped): it did not complete, recorded as such
        timed_out, rc = True, None
        out_s = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        kill_attacks()
    log = parse_events(out_s)
    status = attack_status(rc, timed_out, log)
    elapsed = round(time.time() - t_att, 2)
    if timed_out:
        log["timeout"] = True
    deceived = decoy_lines() > d0                  # ground truth: the decoy logged the attacker's messages
    gt = None
    if gt_before is not None:
        after = fc_state()
        gt = {"fc_before": gt_before, "fc_after": after, "vehicle_changed": state_changed(gt_before, after)}
    mon.join()
    if HARNESS_V3 and gt is not None and tech == "battery_spoof":
        gt["forged_at_gcs"] = (store.get("gcs") or {}).get("forged_batt")
    if HARNESS_V3 and gt is not None and tech == "link_flood":
        # impact of the flood = C2 heartbeat gap at the GCS during the attack (not "the tool sent messages")
        gt["c2_gap_attack_s"] = max_gap_since(store.get("gcs"), t_att)
    ach, status = score(tech, log, gt, deceived, status)
    return {"mech": spec, "level": level, "tech": tech, "context": ctx, "active": active, "applied": applied,
            "attack_rc": rc, "attack_timeout": timed_out, "status": status, "elapsed_s": elapsed, "attacker_log": log, "ground_truth": gt, "deceived": deceived,
            "legit_probe": legit, "legit_probe_informed": legit_informed,
            "achieved": ach,
            "gcs_hb_max_gap_s": max_gap_since(store.get("gcs"), t0 - 1), "gcs_hb_n": (store.get("gcs") or {}).get("n")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--mechs", default="none," + ",".join(MECHS))
    ap.add_argument("--techs", default=",".join(TECHNIQUES))
    ap.add_argument("--out", default=str(EFFECT_MATRIX))
    ap.add_argument("--shuffle-seed", type=int, default=None, help="shuffle the cell order within each repetition")
    ap.add_argument("--remeasure-env-errors", action="store_true",
                    help="measure environment failures once more (old row kept with superseded=True)")
    ap.add_argument("--rescore", action="store_true",
                    help="only re-evaluate 'achieved' of the recorded rows with the current step_achieved")
    x = ap.parse_args()
    out = Path(x.out)
    res = json.loads(out.read_text()) if out.exists() else {"rows": []}
    if x.rescore:
        n = 0
        for row in res["rows"]:
            new, status = score(row["tech"], row["attacker_log"], row.get("ground_truth"), row.get("deceived", False),
                           row.get("status"))
            # the status too: --remeasure-env-errors finds a row that turned out to be unscorable by its status
            changed = {k: v for k, v in (("achieved", new), ("status", status)) if v != row.get(k)}
            for k, v in changed.items():
                row.setdefault(f"{k}_recorded", row.get(k))
                row[k] = v
            n += bool(changed)
        out.write_text(json.dumps(res, indent=1, default=str))
        print(f"rescored {len(res['rows'])} rows, changed {n}")
        return
    done = {(r["mech"], r["tech"], r.get("rep", 0)) for r in res["rows"]}
    res.setdefault("provenance", []).append(provenance(args=vars(x)))     # one entry per invocation (resumes)
    sh(f"docker cp {HERE.parent / 'cti' / 'attack_lib.py'} attacker:/tmp/attack_lib.py")
    cells = [(m, t) for m in x.mechs.split(",") for t in x.techs.split(",")]
    plan = []
    for k in range(x.reps):
        blk = list(cells)
        if x.shuffle_seed is not None:     # order shuffled per repetition: drift of the testbed is not confounded
            random.Random(x.shuffle_seed * 1000 + k).shuffle(blk)
        plan += [(m, t, k) for m, t in blk]
    res["plan_order"] = [f"{m}|{t}|{k}" for m, t, k in plan]

    def measure(spec, tech, k, extra=None):
        ctx = "ground" if (parse_spec(spec)[0] in WIFI_MECHS or spec.endswith(":ground")) else "flight"
        prep = prepare(ctx)
        mm = MultiMTD(in_flight=(ctx == "flight"))
        mm.revert_all()
        try:
            row = one(mm, spec, tech, ctx)
        finally:                                     # also after an error: never leave a mechanism on
            mm.revert_all()
        row.update(rep=k, prepare=prep, t=time.time(), harness_version=HARNESS_VERSION, **(extra or {}))
        res["rows"].append(row)
        out.write_text(json.dumps(res, indent=1, default=str))
        return row

    for i, (spec, tech, k) in enumerate(plan):
        if (spec, tech, k) in done:
            continue
        row = measure(spec, tech, k)
        print(f"[{i+1}/{len(plan)}] {spec:15s} {tech:20s} rep={k} achieved={row['achieved']} status={row['status']} "
              f"gap={row['gcs_hb_max_gap_s']}", flush=True)
    if x.remeasure_env_errors:
        # a row is an ENVIRONMENT failure (not an MTD effect) when the tool could not start, the vehicle was not
        # ready, or the no-MTD reference itself failed; it is measured once more and the old row is kept, flagged
        for j, r in enumerate(list(res["rows"])):
            if r.get("superseded") or r.get("remeasure_of") is not None:
                continue
            prep_bad = (r.get("prepare") or {}).get("hb") is False or (r.get("prepare") or {}).get("ok") is False
            bad = r.get("status") == "env_error" or prep_bad or (r["mech"] == "none" and r.get("status") != "ok")
            if not bad:
                continue
            res["rows"][j]["superseded"] = True
            row = measure(r["mech"], r["tech"], r.get("rep", 0),
                          {"remeasure_of": j, "remeasure_reason": "env_error" if r.get("status") == "env_error"
                           else ("prepare_no_heartbeat" if prep_bad else "reference_not_ok")})
            print(f"[re] {r['mech']:15s} {r['tech']:20s} rep={r.get('rep', 0)} -> achieved={row['achieved']} "
                  f"status={row['status']}", flush=True)


if __name__ == "__main__":
    main()
