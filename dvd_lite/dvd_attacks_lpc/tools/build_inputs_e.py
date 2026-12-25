#!/usr/bin/env python3
"""
E-E inputs (EVAL_CRITERIA 27): effect / cost / timing files built ONLY from the new measurements
(§23 ips23, §25 eb25, §25b wifi_path_*_lv25b, §26 ec26), in the formats PR 4's loaders read.

  effect_e.json     rows: §23 M2 (ip_shuffle_move@l, ip_shuffle_block@1.0, ip_shuffle@1.0 = registered design,
                    dropped by --mech-rows ip_shuffle=ip_shuffle_move), §25 E-B, §25b Wi-Fi (or, with
                    --interim-wifi, the old Wi-Fi-path 1.0 rows of wifi_psk_rot / wifi_chan_hop, labelled interim)
  resources_e.json  rows: §26 E-C (legit_unavail := legit_unavail_any) + §23 M1 (ip_shuffle_move, none)
  timing_e.json     the old timing model + relearn_s.ip_shuffle.samples (M3 sweep durations) and the M3 usable
                    rate as p_learn[topports|fullscan].ip_shuffle (by_level kept for the report)
usage: build_inputs_e.py OUTDIR [--interim-wifi OLD_WIFI_JSON]
"""
import argparse
import json
from pathlib import Path

R = Path("/home/user/tifs/results")
OLD_TIMING = Path("/home/user/tifs/e2e/e2e_20261217/results/mtd_timing/timing_model.json")


# EVAL_CRITERIA 25c: pairs whose mechanism rules never match the technique's traffic (port, protocol, interface).
# stop = 0 by construction; listed with the rule (mtd_internal/multi_mtd.py) and the traffic (cti/attack_lib.py).
MAV7 = ["mavlink_fingerprint", "param_extract", "mission_extract", "mode_inject", "battery_spoof",
        "waypoint_inject", "flight_termination"]
_WEB_HOP = ("web_port_hop rules match only tcp dport WEB 3000 and its hop port (multi_mtd.py:146-150, 284-291); "
            "MAVLink techniques use only tcp ROUTER 5760 (attack_lib.py:22, 31-36, 279)")
STRUCTURAL_NO_CONTACT = (
    [("mav_decoy", l, "cc_bruteforce", "mav_decoy: nat REDIRECT only tcp dport MAV 5760 (multi_mtd.py:305); "
      "cc_bruteforce: curl POST to CC_WEB :3000 only (attack_lib.py:23, 167-168)") for l in (0.5, 1.0)]
    + [("mav_port_hop", l, "cc_bruteforce", "mav_port_hop rules match only tcp dport MAV 5760 and its hop port "
        "(multi_mtd.py:146-150, 284-291); cc_bruteforce: :3000 only (attack_lib.py:23, 167-168)")
       for l in (0.5, 0.75, 1.0)]
    + [("web_port_hop", l, t, _WEB_HOP) for l in (0.5, 0.75, 1.0) for t in MAV7])


def structural_rows(eff, context="flight"):
    """stop = 0 written so the loader computes it exactly: the no-MTD outcomes of the same (technique, context),
    relabelled with the mechanism and source="structural_no_contact" (success rate = base -> stop 0)"""
    out = []
    for m, l, t, why in STRUCTURAL_NO_CONTACT:
        base = [r for r in eff if r.get("mech") == "none" and r.get("tech") == t and r.get("context") == context
                and r.get("achieved") is not None]
        out += [{"mech": f"{m}@{l}", "tech": t, "achieved": r["achieved"], "context": context, "status": "ok",
                 "source": "structural_no_contact", "reason": why, "copied_from": r.get("cell_id"),
                 # a copied control keeps its recon capability (a mover's structural row per capability; the static
                 # mav_decoy's rows stay untagged = shared)
                 **({"capability": r["capability"]} if r.get("capability") and m != "mav_decoy" else {})}
                for r in base if not (m == "mav_decoy" and r.get("capability") == "fullscan")]
    return out


FS_KEY = {"mav_port_hop": "ATT_ROUTER", "web_port_hop": "ATT_WEB", "ip_shuffle_move": "ATT_ROUTER"}


def fullscan_timing(tm, eff):
    """EVAL_CRITERIA 25d: the fullscan outsider's measured learning rate and recon time.
    p_learn.fullscan[mech] = share of recon attempts under the mover after which the attacker knew the endpoint in
    force at the end of that recon (saw_current; ip_shuffle: the MAVLink endpoint on the current alias).
    recon_extra_fullscan_s = fullscan recon time of each no-MTD control attempt minus the median top-ports recon time
    of the §25 no-MTD controls (the extra cost of the full sweep + fingerprint), floored at 0.
    Nothing is replaced when §25d has no rows (pilot: topports)."""
    fs = [r for r in eff if r.get("capability") == "fullscan" and r.get("source") == "s25_eb"]
    if not fs:
        return
    for mech, key in FS_KEY.items():
        att = [a for r in fs if r["mech"].split("@")[0] == mech for a in r.get("attempts", [])
               if isinstance(a.get("saw_current"), dict)]
        if att:
            k = sum(bool(a["saw_current"].get(key)) for a in att)
            tm["p_learn"].setdefault("fullscan", {})["ip_shuffle" if mech == "ip_shuffle_move" else mech] = {
                "n_runs": len(att), "learned": k, "p": round(k / len(att), 4),
                "source": "EVAL_CRITERIA 25d, saw_current at recon end"}
    tp = sorted(h for r in eff if r.get("capability") == "topports" and r.get("mech") == "none"
                for h in r.get("h_s", []))
    fsn = [a["recon_s"] for r in fs if r["mech"] == "none" for a in r.get("attempts", []) if "recon_s" in a]
    if tp and fsn:
        med = tp[len(tp) // 2]
        tm["recon_extra_fullscan_s"] = {"samples": sorted(max(0.0, round(s - med, 2)) for s in fsn),
                                        "topports_median_s": med, "n_fullscan": len(fsn), "n_topports": len(tp),
                                        "source": "EVAL_CRITERIA 25d no-MTD controls minus 25 no-MTD controls"}
    tm["p_learn_note"] = tm.get("p_learn_note", "") + " | fullscan movers from EVAL_CRITERIA 25d (2026-12-25)"


def jl(p):
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--interim-wifi", default="")
    x = ap.parse_args()
    out = Path(x.out)
    out.mkdir(parents=True, exist_ok=True)
    src = {}

    eff = []
    p = R / "ips23" / "m2_rows.json"
    if p.exists():
        rows = json.loads(p.read_text())["rows"]
        eff += [dict(r, source="s23_m2") for r in rows]
        src["s23_m2"] = len(rows)
    n = 0
    for f in sorted(list((R / "eb25").glob("rows_part*.jsonl")) + list((R / "eb25").glob("rows_stack*.jsonl"))):
        rows = jl(f)
        eff += [dict(r, source="s25_eb") for r in rows]
        n += len(rows)
    src["s25_eb"] = n
    w = sorted((R / "mtd_wifi_path").glob("wifi_path_*_lv25b*.json"))
    new = [r for f in w for r in json.loads(f.read_text())["rows"] if r.get("achieved") is not None]
    if new:
        eff += [dict(r, context="ground", source="s25b_wifi") for r in new]
        src["s25b_wifi"] = len(new)
    if x.interim_wifi:
        # interim (labelled) old Wi-Fi-path rows, only for (mechanism@level, technique) cells §25b has not measured yet
        def key(r):
            m, _, l = str(r.get("mech")).partition("@")
            return (m, float(l) if l else (0.0 if m == "none" else 1.0), r.get("tech"))
        have = {key(r) for r in new}
        rows = [r for r in json.loads(Path(x.interim_wifi).read_text())["rows"]
                if r.get("mech") in ("none", "wifi_psk_rot", "wifi_chan_hop") and r.get("achieved") is not None
                and key(r) not in have]
        eff += [dict(r, context=r.get("context") or "ground", source="interim_old_wifi_path_1.0") for r in rows]
        src["interim_old_wifi_path_1.0"] = len(rows)
    # EVAL_CRITERIA 25d: recon capability of each mover row and its no-MTD control.  §23 M2 and §25 E-B rows were
    # measured with the top-ports outsider; §25d rows carry "fullscan" themselves; static-mechanism rows are shared
    movers = {"ip_shuffle", "ip_shuffle_move", "ip_shuffle_block", "mav_port_hop", "web_port_hop"}
    for r in eff:
        if r.get("capability") is None and r.get("source") in ("s23_m2", "s25_eb"):
            base = str(r.get("mech")).split("@")[0]
            if base in movers or base == "none":
                r["capability"] = "topports"
            else:
                r.pop("capability", None)
    src["capability"] = {c: sum(1 for r in eff if r.get("capability") == c) for c in ("topports", "fullscan")}
    st = structural_rows(eff)
    eff += st
    src["structural_no_contact"] = len(st)
    (out / "effect_e.json").write_text(json.dumps({"rows": eff, "sources": src}, default=str))

    res, rs = [], {}
    for f in sorted((R / "ec26").glob("res_part*.json")):
        rows = json.loads(f.read_text())["rows"]
        for r in rows:
            r = dict(r, legit_unavail_probe=r.get("legit_unavail"), source="s26_ec")
            # EVAL_CRITERIA 26 deviation 1: the uninformed probe is not a legitimate user (it always fails under a
            # port hop by design); legit = max(member probe failures, C2 down fraction)
            r["legit_unavail"] = max(float(r.get("legit_unavail_member") or 0.0), float(r.get("c2_down_frac") or 0.0))
            res.append(r)
        rs[f.name] = len(rows)
    p = R / "ips23" / "m1_rows.json"
    if p.exists():
        rows = [dict(r, source="s23_m1") for r in json.loads(p.read_text())["rows"]]
        for r in rows:
            r.pop("raw", None)
        res += rows
        rs["s23_m1"] = len(rows)
    (out / "resources_e.json").write_text(json.dumps({"rows": res, "sources": rs}, default=str))

    tm = json.loads(OLD_TIMING.read_text())
    p = R / "ips23" / "m3_rows.json"
    if p.exists():
        rows = json.loads(p.read_text())["rows"]
        tm["relearn_s"] = {"ip_shuffle": {"samples": sorted(r["sweep_s"] for r in rows),
                                          "source": "EVAL_CRITERIA 23 M3, outsider /24 alias sweep"}}
        by = {}
        for r in rows:
            by.setdefault(str(r["level"]), []).append(bool(r["usable"]))
        pooled = sum(sum(v) for v in by.values()) / max(1, sum(len(v) for v in by.values()))
        ent = {"n_runs": sum(len(v) for v in by.values()), "learned": sum(sum(v) for v in by.values()),
               "p": round(pooled, 4), "by_level": {k: {"n": len(v), "p": sum(v) / len(v)} for k, v in by.items()},
               "source": "EVAL_CRITERIA 23 M3"}
        tm["p_learn"]["topports"]["ip_shuffle"] = ent
        tm["p_learn"].setdefault("fullscan", {})["ip_shuffle"] = ent
        tm["p_learn_note"] = (tm.get("p_learn_note", "") + " | ip_shuffle replaced by the keyed-alias M3 sweep "
                              "(2026-12-25)")
    fullscan_timing(tm, eff)
    (out / "timing_e.json").write_text(json.dumps(tm, indent=1, default=str))
    print(json.dumps({"effect": src, "resources": rs, "timing_relearn": bool(tm.get("relearn_s"))}))


if __name__ == "__main__":
    main()
