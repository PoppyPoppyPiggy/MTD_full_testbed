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
    for f in sorted((R / "eb25").glob("rows_part*.jsonl")):
        rows = jl(f)
        eff += [dict(r, source="s25_eb") for r in rows]
        n += len(rows)
    src["s25_eb"] = n
    w = sorted((R / "mtd_wifi_path").glob("wifi_path_*_lv25b*.json"))
    if w:
        rows = [r for f in w for r in json.loads(f.read_text())["rows"] if r.get("achieved") is not None]
        eff += [dict(r, context="ground", source="s25b_wifi") for r in rows]
        src["s25b_wifi"] = len(rows)
    elif x.interim_wifi:
        rows = [r for r in json.loads(Path(x.interim_wifi).read_text())["rows"]
                if r.get("mech") in ("none", "wifi_psk_rot", "wifi_chan_hop") and r.get("achieved") is not None]
        eff += [dict(r, context=r.get("context") or "ground", source="interim_old_wifi_path_1.0") for r in rows]
        src["interim_old_wifi_path_1.0"] = len(rows)
    (out / "effect_e.json").write_text(json.dumps({"rows": eff, "sources": src}, default=str))

    res, rs = [], {}
    for f in sorted((R / "ec26").glob("res_part*.json")):
        rows = json.loads(f.read_text())["rows"]
        for r in rows:
            r = dict(r, legit_unavail_probe=r.get("legit_unavail"), source="s26_ec")
            r["legit_unavail"] = r.get("legit_unavail_any", r.get("legit_unavail"))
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
    (out / "timing_e.json").write_text(json.dumps(tm, indent=1, default=str))
    print(json.dumps({"effect": src, "resources": rs, "timing_relearn": bool(tm.get("relearn_s"))}))


if __name__ == "__main__":
    main()
