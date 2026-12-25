#!/usr/bin/env python3
"""
Effect of the MTD mechanisms on an attacker on the C2 Wi-Fi segment (tifs/wifi_attacker.py), vehicle on the ground
(the Wi-Fi mechanisms are refused in flight).  Same protocol as measure_mtd_effect.one(): the attacker is already
associated and knows the published endpoints (pre-MTD knowledge), the mechanism is switched on, 1 s settle, the
technique runs through the Wi-Fi segment.  Recorded in addition: association state after the mechanism and after the
attack, time to completion of the tool (a slowed-down technique is visible as elapsed_s, not only as achieved).

Output results/mtd_wifi_path/wifi_path_<harness>.json.  usage: measure_wifi_path.py [--mechs ...] [--techs ...]
"""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from multi_mtd import MultiMTD  # noqa: E402
from tifs import wifi_attacker as wa  # noqa: E402
from tifs.config import CC_IP, CC_WIFI_IP, EXTRA_ALLOW, GCS_WIFI_IP, HARNESS_V3, HARNESS_VERSION, MECHS, RESULTS  # noqa: E402
from tifs.probes import decoy_lines, gcs_heartbeat_monitor, max_gap_since  # noqa: E402
from tifs.provenance import provenance  # noqa: E402
from tifs.scenario_runner import attack_status, step_achieved  # noqa: E402
from tifs.taxonomy import CHANGES_VEHICLE  # noqa: E402
from tifs.testbed import (fc_state, kill_attacks, mission_clear, parse_events, prepare, run_attack, sh,  # noqa: E402
                          state_changed)

DUR = {"cc_bruteforce": 20}
RATE = {"cc_bruteforce": 4.0, "battery_spoof": 5.0, "mode_inject": 0.5}
MECH_DEFAULT = "none,wifi_psk_rot,wifi_chan_hop,src_quarantine,mav_decoy,ip_shuffle,mav_port_hop,rate_limit"
TECH_DEFAULT = "mavlink_fingerprint,param_extract,mission_extract,mode_inject,battery_spoof,cc_bruteforce"


def one(spec, tech, spoof=False, ip=None):
    mm = MultiMTD(in_flight=False)
    mm.revert_all()
    ip = ip or (GCS_WIFI_IP if spoof else wa.IP)
    j = wa.join(ip=ip)
    row = {"mech": spec, "tech": tech, "join": j, "harness_version": HARNESS_VERSION, "spoof_member": spoof,
           "attacker_ip": ip, "extra_allow": EXTRA_ALLOW}
    if not j["associated"] or not j["ping_replies"]:
        row["status"] = "env_error"
        row["achieved"] = None
        return row
    a = [0.0] * len(MECHS)
    if spec != "none":                           # "mech" (= level 1.0) or "mech@level" (EVAL_CRITERIA 25b)
        m, _, lv = spec.partition("@")
        a[MECHS.index(m)] = float(lv or 1.0)
    gt_before = fc_state() if tech in CHANGES_VEHICLE else None
    store = {}
    dur = DUR.get(tech, 15)
    mon = gcs_heartbeat_monitor(dur + 40, store)
    t0 = time.time()
    row["active"] = mm.step(a)
    row["applied"] = [e for e in mm.log if e["t"] >= t0]
    time.sleep(1.0)
    row["assoc_after_mech"] = wa.status()
    d0 = decoy_lines()
    t_att = time.time()
    timed_out = False
    try:
        env = "-e ATT_WORDLIST=dvd"
        if tech == "recon_scan":                 # scan the Wi-Fi segment, not the wired one
            env += f" -e ATT_RECON_NET=192.168.13.0/24 -e ATT_RECON_HOSTS={CC_WIFI_IP}"
        r = run_attack(tech, dur, RATE.get(tech, 1.0), wa.endpoints(), extra_env=env)
        rc, out = r.returncode, r.stdout
    except subprocess.TimeoutExpired as e:
        timed_out, rc = True, None
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        kill_attacks()
    log = parse_events(out)
    row["elapsed_s"] = round(time.time() - t_att, 2)
    row["status"] = attack_status(rc, timed_out, log)
    if timed_out:
        log["timeout"] = True
    row["attacker_log"] = log
    row["deceived"] = decoy_lines() > d0
    row["assoc_after_attack"] = wa.status()
    gt = None
    if gt_before is not None:
        after = fc_state()
        gt = {"fc_before": gt_before, "fc_after": after, "vehicle_changed": state_changed(gt_before, after)}
    mon.join()
    if HARNESS_V3 and gt is not None and tech == "battery_spoof":
        gt["forged_at_gcs"] = (store.get("gcs") or {}).get("forged_batt")
    if tech == "link_flood":
        # 2026-12-23 (AUTHENTICITY_AUDIT): impact = C2 heartbeat gap at the GCS during the attack, as in
        # measure_mtd_effect.py; without it success.py fell back to "the tool sent messages"
        gt = {"c2_gap_attack_s": max_gap_since(store.get("gcs") or {}, t_att) if "gaps" in (store.get("gcs") or {})
              else None}
    row["ground_truth"] = gt
    # legitimate GCS link during the cell: heartbeat count and largest gap after the mechanism step (needed to see
    # whether the spoofing attacker, or the mechanism, disturbs the real GCS)
    g = store.get("gcs") or {}
    row["gcs_link"] = {"n": g.get("n"), "max_gap_s": max_gap_since(g, t0) if "gaps" in g else None,
                       "error": g.get("error")}
    if tech == "recon_scan" and isinstance(log.get("open_ports"), dict):
        # over Wi-Fi the CC is 192.168.13.1 (or, under v3 ip_shuffle, an alias in 192.168.13.150-199): finding open
        # ports on it is the recon success, scored with the same rule as the wired CC address
        op = log["open_ports"]
        found = op.get(CC_WIFI_IP) or next((v for k, v in op.items() if k.startswith("192.168.13.")
                                            and 150 <= int(k.rsplit(".", 1)[1]) <= 199 and v), None)
        log = dict(log, open_ports={CC_IP: found or []})
        row["recon_found_on_wifi"] = found
    # a log without its result key raises (success.py): recorded as an error row (achieved None, dropped), never
    # as "not achieved" (AUTHENTICITY_AUDIT 2026-12-23)
    row["achieved"] = step_achieved(tech, log, gt, row["deceived"])
    mm.revert_all()
    wa.leave()
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mechs", default=MECH_DEFAULT)
    ap.add_argument("--techs", default=TECH_DEFAULT)
    ap.add_argument("--out", default=str(RESULTS / "mtd_wifi_path"))
    ap.add_argument("--spoof-member", action="store_true",
                    help="the Wi-Fi attacker takes the GCS Wi-Fi address (allow-listed member)")
    ap.add_argument("--attacker-ip", default=None,
                    help="Wi-Fi address the attacker takes; with TIFS_EXTRA_ALLOW set to it this is the allow-listed "
                         "device that is not online (no address conflict with the real GCS)")
    ap.add_argument("--tag", default="")
    ap.add_argument("--reps", type=int, default=1, help="repetitions of the cell list (order shuffled per rep)")
    x = ap.parse_args()
    if x.attacker_ip and x.attacker_ip not in EXTRA_ALLOW:
        ap.error("--attacker-ip needs the same address in TIFS_EXTRA_ALLOW")
    suffix = "_spoof" if x.spoof_member else ("_allowdev" if x.attacker_ip else "")
    out = Path(x.out) / f"wifi_path_{HARNESS_VERSION}{suffix}{x.tag}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    res = (json.loads(out.read_text()) if out.exists() else
           {"harness_version": HARNESS_VERSION, "provenance": [provenance(args=vars(x))], "rows": []})
    from tifs.config import ATTACKER
    sh(f"docker cp {HERE.parent / 'cti' / 'attack_lib.py'} {ATTACKER}:/tmp/attack_lib.py")
    import random
    base = [(m, t) for m in x.mechs.split(",") for t in x.techs.split(",")]
    cells = []
    for k in range(x.reps):
        blk = list(base)
        if x.reps > 1:
            random.Random(3000 + k).shuffle(blk)
        cells += [(m, t, k) for m, t in blk]
    done = {(r["mech"], r["tech"], r.get("rep", 0)) for r in res["rows"] if r.get("achieved") is not None}
    for i, (m, t, k) in enumerate(cells):
        if (m, t, k) in done:
            continue
        # a technique that changes the vehicle gets a fresh SITL (and so the original mission) before every cell:
        # without it every cell after the first saw the previous cell's injected mission (AUTHENTICITY_AUDIT)
        if i % 6 == 0 or t in CHANGES_VEHICLE:
            res.setdefault("prepare", []).append(prepare("ground"))
        if t == "waypoint_inject":
            from tifs.attacks.success import holds_payload
            if holds_payload(fc_state()):
                # the SITL reset keeps the stored mission: clear what an earlier cell injected (harness reset)
                res.setdefault("mission_clear", []).append({"cell": [m, t, k], "ack": mission_clear()})
        try:
            row = one(m, t, x.spoof_member, x.attacker_ip)
        except Exception as e:
            row = {"mech": m, "tech": t, "error": repr(e), "achieved": None}
            MultiMTD(in_flight=False).revert_all()
            wa.leave()
        row["rep"] = k
        res["rows"].append(row)
        out.write_text(json.dumps(res, indent=1, default=str))
        print(f"[{i+1}/{len(cells)}] {m:15s} {t:20s} achieved={row.get('achieved')} status={row.get('status')} "
              f"elapsed={row.get('elapsed_s')} assoc_after={row.get('assoc_after_mech', {}).get('associated')} "
              f"err={row.get('error')}", flush=True)
    wa.leave()
    prepare("flight")


if __name__ == "__main__":
    main()
