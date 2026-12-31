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
import sys
from pathlib import Path

R = Path("/home/user/tifs/results")
OLD_TIMING = Path("/home/user/tifs/e2e/e2e_20261217/results/mtd_timing/timing_model.json")
OLD_V2 = Path("/home/user/tifs/e2e/e2e_20261217/results/mtd_wifi_path/effect_for_ppo_v2.json")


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
    relabelled with the mechanism and source="structural_no_contact" (success rate = base -> stop 0).
    A copied control keeps its standing (EVAL_CRITERIA 30): member rows come from member controls only."""
    out = []
    for m, l, t, why in STRUCTURAL_NO_CONTACT:
        base = [r for r in eff if r.get("mech") == "none" and r.get("tech") == t and r.get("context") == context
                and r.get("achieved") is not None]
        out += [{"mech": f"{m}@{l}", "tech": t, "achieved": r["achieved"], "context": context, "status": "ok",
                 "source": "structural_no_contact", "reason": why, "copied_from": r.get("cell_id"),
                 # a copied control keeps its recon capability (a mover's structural row per capability; the static
                 # mav_decoy's rows stay untagged = shared)
                 **({"capability": r["capability"]} if r.get("capability") and m != "mav_decoy" else {}),
                 **({"standing": r["standing"]} if r.get("standing") else {})}
                for r in base if not (m == "mav_decoy" and r.get("capability") == "fullscan")]
    return out


# EVAL_CRITERIA 30: the allow-listed member is exempt from the three static source-based mechanisms by rule: each
# chain starts with `-s <allow-list entry> -j RETURN` for every ALLOW_LIST entry (TIFS_EXTRA_ALLOW included)
# (mtd_internal/multi_mtd.py: src_quarantine, rate_limit, mav_decoy).  Measured on the ground against the
# allow-listed Wi-Fi member (effect_for_ppo_v2, attacker 192.168.13.15): 21/21 breached under each, as with no MTD.
MEMBER_EXEMPT = {m: "multi_mtd.py: `-s <ALLOW_LIST entry> -j RETURN` first in the chain (members exempt); measured "
                    "ground allow-dev rows 21/21 breached" for m in ("src_quarantine", "rate_limit", "mav_decoy")}


def member_exempt_rows(eff, levels=(0.5, 0.75, 1.0)):
    out = []
    for r in eff:
        if r.get("standing") != "member" or r.get("mech") != "none" or r.get("achieved") is None:
            continue
        for m, why in MEMBER_EXEMPT.items():
            for l in levels:
                out.append({"mech": f"{m}@{l}", "tech": r["tech"], "achieved": r["achieved"], "context": r["context"],
                            "status": "ok", "standing": "member", "source": "member_exempt", "reason": why,
                            "copied_from": r.get("cell_id") or r.get("source"),
                            **({"capability": r["capability"]} if r.get("capability") else {})})
    return out


def member_rows():
    """§30 member effect rows: plan mb (n=3) and the G1 smoke (n=2) of measure_levels (Wi-Fi member, fullscan,
    flight), valid rows only; the old allow-listed Wi-Fi rows of effect_for_ppo_v2 (ground, already re-scored with
    the §17 rules) for the mechanisms whose design has not changed since (none, static, Wi-Fi).  Their movers
    (old random hop / legacy ip_shuffle, non-atomic rule swap) are not used."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mtd_internal"))
    from measure_levels import row_valid
    rows, src = [], {}
    for name in ("s30_mb", "s30_g1"):
        last = {}
        for f in sorted((R / name).glob("rows_*.jsonl")):
            for r in jl(f):
                if r.get("standing") == "member" and (r["cell_id"] not in last or row_valid(r)):
                    last[r["cell_id"]] = r
        ok = [dict(r, source=name) for r in last.values() if row_valid(r)]
        rows += ok
        src[name] = len(ok)
    v2 = json.loads(OLD_V2.read_text())["rows"]
    keep = {"none", "src_quarantine", "mav_decoy", "rate_limit", "wifi_psk_rot", "wifi_chan_hop"}
    old = []
    for r in v2:
        if r.get("attacker_ip") != "192.168.13.15" or r.get("achieved") is None:
            continue
        m = str(r["mech"]).split("@")[0]
        if m not in keep:
            continue
        mech = "none" if m == "none" else (r["mech"] if "@" in str(r["mech"]) else f"{m}@1.0")
        old.append({k: v for k, v in r.items() if k not in ("attacker_log",)} |
                   {"mech": mech, "context": r.get("context") or "ground", "standing": "member",
                    "source": "old_allowdev_v2"})
    rows += old
    src["old_allowdev_v2"] = len(old)
    return rows, src


def member_timing(tm, eff):
    """§30 member timing (PR 4 attack_surface member_active keys): recon_s_wifi_member (measured duration of the
    member's Wi-Fi full scan + fingerprint, no-MTD controls), relearn_s_member.ip_shuffle (the member's Wi-Fi /24
    sweep under the keyed alias, i.e. its recon durations in ip_shuffle_move cells), p_learn.fullscan_wifi (saw_current
    at recon end, as for the outsider).  recon_extra_fullscan_wifi_s: the same durations minus the outsider's top-ports
    median, NOT floored (negative = the member's scan is shorter than the recorded wired recon)."""
    mb = [r for r in eff if r.get("standing") == "member" and r.get("source") in ("s30_mb", "s30_g1")]
    att = lambda pred: [a for r in mb if pred(r) for a in r.get("attempts", []) if a.get("recon_s") is not None]  # noqa: E731
    none = [a["recon_s"] for a in att(lambda r: r["mech"] == "none")]
    ips = [a["recon_s"] for a in att(lambda r: r["mech"].split("@")[0] == "ip_shuffle_move")]
    if not none:
        return
    tm["recon_s_wifi_member"] = {"samples": sorted(none), "n": len(none),
                                 "source": "EVAL_CRITERIA 30 member no-MTD controls (s30_mb + s30_g1), recon_s"}
    med = (tm.get("recon_extra_fullscan_s") or {}).get("topports_median_s")
    if med is not None:
        tm["recon_extra_fullscan_wifi_s"] = {"samples": sorted(round(s - med, 2) for s in none),
                                             "topports_median_s": med, "floored": False,
                                             "source": "recon_s_wifi_member minus the outsider top-ports median"}
    if ips:
        tm["relearn_s_member"] = {"ip_shuffle": {"samples": sorted(ips), "n": len(ips),
                                                 "source": "EVAL_CRITERIA 30 member Wi-Fi /24 sweep under keyed "
                                                           "ip_shuffle_move (recon_s of those attempts)"}}
    for mech, key in FS_KEY.items():
        a = [x for x in att(lambda r, m=mech: r["mech"].split("@")[0] == m) if isinstance(x.get("saw_current"), dict)]
        if a:
            k = sum(bool(x["saw_current"].get(key)) for x in a)
            tm["p_learn"].setdefault("fullscan_wifi", {})["ip_shuffle" if mech == "ip_shuffle_move" else mech] = {
                "n_runs": len(a), "learned": k, "p": round(k / len(a), 4),
                "source": "EVAL_CRITERIA 30 member attempts, saw_current at recon end"}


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
    ap.add_argument("--s30", action="store_true",
                    help="EVAL_CRITERIA 30/31 inputs: every row tagged standing outsider|member, member rows, member "
                         "timing keys (E-E main's frozen inputs are not touched: write to another OUTDIR)")
    ap.add_argument("--pred-recon", default="", help="PRED.recon.json of build_pred_s30: tm.recon of member runs")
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
    # link_flood has no no-MTD row in §23/§25 (not part of those plans); its measured no-MTD rate is the §17 one,
    # 0/3 in flight and 0/3 on the ground against the wired outsider (effect_for_ppo_v2, kept by effect_corrected).
    # Without it the trainer refuses every link_flood cell ("no usable no-MTD rate"); with rate 0 the cells cannot
    # change an outcome and are skipped (missing_effect_cells).  E-E main 2026-12-25 11:46 failed on exactly this.
    # Same for flight_termination on the ground (0/3: the vehicle is disarmed, §17c G1), which §25b did not plan.
    # Rule: a (technique, context) with no no-MTD row in the new measurements takes the §17 no-MTD rows of it.
    have = {(r.get("tech"), r.get("context")) for r in eff if r.get("mech") == "none"}
    lf = [{k: v for k, v in r.items() if k != "attacker_log"} | {"source": "s17_v2_no_mtd"}
          for r in json.loads(OLD_V2.read_text())["rows"]
          if r.get("mech") == "none" and r.get("attacker_ip") is None and r.get("achieved") is not None
          and r.get("context") and (r.get("tech"), r.get("context")) not in have]
    eff += lf
    src["s17_v2_no_mtd"] = sorted({f"{r['tech']}|{r['context']}" for r in lf})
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
    if x.s30:
        # every row measured so far is an outsider row: wired outsider (§23, §25, §25d) or the Wi-Fi attacker of
        # §25b, which joined the C2 Wi-Fi but is NOT on the allow-list (extra_allow [])
        for r in eff:
            r.setdefault("standing", "outsider")
        # §25b's Wi-Fi mechanisms (PSK rotation, channel hop) act on the link, not on the source: with the ACL off in
        # those cells the allow-list entry changes nothing, so the same rows stand for the member (copies, labelled)
        cp = [dict(r, standing="member", source="s25b_wifi_member_copy",
                   reason="link mechanism, ACL off in the cell: allow-list entry irrelevant")
              for r in eff if r.get("source") == "s25b_wifi"]
        mrows, msrc = member_rows()
        eff += cp + mrows
        src.update(msrc, s25b_wifi_member_copy=len(cp))
        # §30b: a (technique, context) the member rows never measured without MTD takes the no-MTD step outcomes
        # of the §30b chain runs (Wi-Fi member, flight, policy none; same rule as the §17 fill above).  This is
        # link_flood: 0/6 in flight (SC5, F02; the flood ran, 4k-12k messages, the C2-denial check never held),
        # as for the wired outsider (0/3 in flight, §17).
        have_m = {(r.get("tech"), r.get("context")) for r in eff if r.get("standing") == "member" and r.get("mech") == "none"}
        ch = []
        for mf in sorted(Path("/home/user/tifs/data/mtd_closed_loop").glob("*_flight_none_wifi_A2_r*/meta.json")):
            j = json.loads(mf.read_text())
            if not (j.get("attacker_fingerprint") and j.get("standing") == "member" and j.get("valid_run")):
                continue
            for s in j.get("steps") or []:
                if (s["technique"], j["context"]) not in have_m and s.get("achieved") is not None:
                    ch.append({"mech": "none", "tech": s["technique"], "achieved": bool(s["achieved"]),
                               "context": j["context"], "status": "ok", "standing": "member",
                               "capability": "fullscan", "source": "s30b_chain_step", "cell_id": j["run_id"]})
        # flight_termination on the ground: 0/3 because the vehicle is disarmed (§17c G1), a property of the target
        # state, not of the attacker's path; the member takes the same §17 rows (labelled).  §25b (Wi-Fi mechanisms,
        # ground only in flight masks) never planned flight_termination, so without them its cells are unmeasured.
        ft = [dict(r, standing="member", source="s17_no_mtd_member_copy",
                   reason="flight_termination on the ground fails because the vehicle is disarmed (target state)")
              for r in eff if r.get("source") == "s17_v2_no_mtd" and r.get("tech") == "flight_termination"
              and r.get("context") == "ground" and ("flight_termination", "ground") not in have_m]
        ch += ft
        eff += ch
        src["s30b_chain_step"] = {f"{t}|{c}": sum(1 for r in ch if (r["tech"], r["context"]) == (t, c))
                                  for t, c in sorted({(r["tech"], r["context"]) for r in ch})}
        ex = member_exempt_rows(eff)
        eff += ex
        src["member_exempt"] = len(ex)
    src["capability"] = {c: sum(1 for r in eff if r.get("capability") == c) for c in ("topports", "fullscan")}
    st = structural_rows(eff)
    eff += st
    src["structural_no_contact"] = len(st)
    if x.s30:
        src["standing"] = {s: sum(1 for r in eff if r.get("standing") == s) for s in ("outsider", "member")}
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
    if x.s30:
        member_timing(tm, eff)
    if x.pred_recon:
        # §31: tm.recon (recon window per run) for the member traces of the §30/§30b PRED (build_pred_s30 writes
        # PRED.recon.json from each run's meta, the same rule as fit_timing.recon_table)
        pr = json.loads(Path(x.pred_recon).read_text())
        new = {k: v for k, v in pr.items() if k not in tm["recon"]}
        tm["recon"] = {**tm["recon"], **new}
        tm["recon_member_runs"] = len(new)
    (out / "timing_e.json").write_text(json.dumps(tm, indent=1, default=str))
    print(json.dumps({"effect": src, "resources": rs, "timing_relearn": bool(tm.get("relearn_s"))}))


if __name__ == "__main__":
    main()
