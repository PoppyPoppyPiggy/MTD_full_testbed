#!/usr/bin/env python3
"""
Timing-race model of the endpoint-moving mechanisms (2026-12-17).

The scripted attacker learns the CC endpoints once, in recon, and uses them in every later step.  A step's connection
fails iff a moving mechanism (ip_shuffle: address; mav_port_hop / web_port_hop: port) moved the endpoint between the
attacker's sight of it and the connection.  Sight time = recon start + a * recon duration.

1. fit a (address, port) on the measured timing race (results/mtd_timing/timing_recon2.json, 27 trials, actual move
   times known): the a that makes "no move in (sight, connection]" agree with the observed outcome in the most
   trials (midpoint of the longest unbroken best interval on a 0.01 grid);
2. recon start / end (s from capture start = window index) of every run in the CTI prediction file, from its meta;
3. validation on the closed-loop runs (actual moves from mtd_actions): per attack step that uses a moved endpoint,
   predicted "stale" vs the observed step failure, and the phase-averaged probability (what the simulator uses) for
   a calibration table.

usage: fit_timing.py --pred PRED.csv --out results/mtd_timing/timing_model.json
"""
import argparse
import glob
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.config import move_period_s  # noqa: E402

EP = {"ip_shuffle": ("router", "web"), "mav_port_hop": ("router",), "web_port_hop": ("web",)}
WEB = {"cc_bruteforce"}


def endpoint(tech):
    return None if tech == "recon_scan" else ("web" if tech in WEB else "router")


def fit(rows):
    out, best = {}, {}
    for cls, pre in (("address", "ip_shuffle"), ("port", "mav_port_hop")):
        R = [r for r in rows if r["spec"].startswith(pre)]
        if not R:
            raise SystemExit(f"no scored timing-race trial of {pre}: the {cls} sight time cannot be fitted")
        grid = np.round(np.arange(0, 1.0001, 0.01), 2)
        score = []
        for a in grid:
            ok = 0
            for r in R:
                ts = r["t_recon_start"] + a * (r["t_recon_end"] - r["t_recon_start"])
                pred = not any(ts < m <= r["t_attack_start"] for m in r["moves"])
                ok += int(pred == bool(r["achieved"]))
            score.append(ok)
        score = np.array(score)
        # the best values need not be one interval; the mean over several can be a value that is not among the best
        idx = np.flatnonzero(score == score.max())
        top = grid[max(np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1), key=len)]
        best[cls] = float(np.round(top.mean(), 2))
        out[cls] = {"n": len(R), "agree_max": int(score.max()), "a_interval": [float(top.min()), float(top.max())],
                    "a": best[cls], "agree_at_a_0": int(score[0]), "agree_at_a_1": int(score[-1])}
    return best, out


def recon_table(run_ids, roots):
    metas = {}
    for root in roots:
        for m in glob.glob(f"{root}/**/meta.json", recursive=True):
            metas[os.path.basename(os.path.dirname(m))] = m
    tab = {}
    for rid in run_ids:
        if rid not in metas:
            continue
        m = json.loads(Path(metas[rid]).read_text())
        st = m.get("steps") or []
        if not st or st[0].get("technique") != "recon_scan" or "t_end" not in st[0]:
            continue
        t0 = m["t_capture_start"]
        tab[rid] = [round(st[0]["t_start"] - t0, 2), round(st[0]["t_end"] - t0, 2)]
    return tab, metas


DEFAULT_HOSTS = {"192.168.13.1", "10.13.0.3"}
DEFAULT_MAV, DEFAULT_WEB = 5760, 3000


def learned(step, mech):
    """did the recon give the attacker the moved endpoint (alias address / hopped port)?"""
    ep = step.get("attacker_endpoints") or {}
    r = str(ep.get("ATT_ROUTER", "")).split(":")
    w = str(ep.get("ATT_WEB", "")).replace("http://", "").split("/")[0].split(":")
    if mech == "ip_shuffle":
        return (len(r) == 3 and r[1] not in DEFAULT_HOSTS) or (len(w) == 2 and w[0] not in DEFAULT_HOSTS)
    if mech == "mav_port_hop":
        return len(r) == 3 and r[2] != str(DEFAULT_MAV)
    return len(w) == 2 and w[1] != str(DEFAULT_WEB)


def validate(a, cl_dirs):
    """per attack step after recon that uses an endpoint some moving mechanism covers while in force"""
    rows = []
    for d in cl_dirs:
        try:
            m = json.loads((Path(d) / "meta.json").read_text())
        except Exception:
            continue
        st = m.get("steps") or []
        if len(st) < 2 or st[0].get("technique") != "recon_scan" or "t_end" not in st[0]:
            continue
        if m.get("harness_version") != "v3":           # the condition the simulator models (members only allowed)
            continue
        if m.get("wifi_attacker"):                     # a member: exempt from ip_shuffle, another recon
            continue
        acts = m.get("mtd_actions") or []
        rs, re_ = st[0]["t_start"], st[0]["t_end"]
        for s in st[1:]:
            ep = endpoint(s["technique"])
            if ep is None or "t_start" not in s:
                continue
            for mech, eps in EP.items():
                if ep not in eps:
                    continue
                ts = rs + a["address" if mech == "ip_shuffle" else "port"] * (re_ - rs)
                mv = [x["t"] for x in acts if x.get("mech") == mech and x.get("what") == "move"]
                off = [x["t"] for x in acts if x.get("mech") == mech and x.get("what") == "off"]
                # in force at the connection: last move before it and no 'off' between that move and it
                before = [t for t in mv if t <= s["t_start"]]
                if not before or any(before[-1] < t <= s["t_start"] for t in off):
                    continue
                moved = any(ts < t <= s["t_start"] for t in mv)
                # level at the last move at or before the sight: the harness schedules the next move one period
                # (of THAT level) later, so raising the level does not shorten the wait (multi_mtd.step)
                def level_at(t):
                    lvl = None
                    for e in m.get("mtd_log") or []:
                        if e.get("t_rel") is not None and m["t_capture_start"] + e["t_rel"] <= t:
                            ap_ = e.get("applied")
                            if isinstance(ap_, dict):
                                lvl = ap_.get(mech, lvl)
                    return lvl
                last_before_sight = [t for t in mv if t <= ts]
                lvl = level_at(last_before_sight[-1] + 1.5) if last_before_sight else level_at(s["t_start"])
                T = move_period_s(lvl) if lvl else None
                last_off = max([t for t in off if t <= ts], default=-1e18)
                on_since_before_sight = any(last_off < t <= ts for t in mv)
                lrn = bool(learned(s, mech))
                stale = moved or (on_since_before_sight and not lrn)
                if not on_since_before_sight:
                    p_move = 1.0
                elif T:
                    # next move after the sight: one period after the last move before it (phase unknown to the
                    # model: uniform), so P(move by the connection) = min(1, delta / T)
                    p_move = float(min(1.0, (s["t_start"] - ts) / T))
                else:
                    p_move = None
                rows.append({"run": Path(d).name, "mech": mech, "technique": s["technique"], "level": lvl,
                             "on_before_sight": bool(on_since_before_sight), "learned": lrn, "moved": moved,
                             "delta_s": round(s["t_start"] - ts, 1), "stale_pred": stale, "p_move": p_move,
                             "step_failed": not bool(s.get("achieved")), "error": str(s.get("attacker_log"))[:80]})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--timing", default="/home/user/tifs/results/mtd_timing/timing_recon2.json")
    ap.add_argument("--pred", required=True)
    ap.add_argument("--data", default="/home/user/tifs/data")
    ap.add_argument("--closed-loop", default="/home/user/tifs/data/mtd_closed_loop")
    ap.add_argument("--out", required=True)
    x = ap.parse_args()
    trials = [r for r in json.loads(Path(x.timing).read_text())["rows"] if "error" not in r]
    rows = [r for r in trials if r["spec"] != "none" and r.get("achieved") is not None]     # None: tool error, unscored
    a, fit_info = fit(rows)
    # full-scan attacker (the timing race: ATT_SCAN=full + unknown-port rule): P(recon learns the moved endpoint)
    p_learn_full = {}
    for mech in ("ip_shuffle", "mav_port_hop"):
        R = [r for r in rows if r["spec"].startswith(mech)]
        lr = [bool(learned({"attacker_endpoints": r.get("learned") or {}}, mech)) for r in R]
        p_learn_full[mech] = {"n_runs": len(lr), "learned": int(sum(lr)), "p": round(sum(lr) / len(lr), 3)}
    P = pd.read_csv(x.pred, usecols=["run_id", "w", "latest_step"])
    ids = sorted(P.run_id.unique())
    tab, _ = recon_table(ids, [x.data])
    n_meta = len(tab)
    # runs whose meta has no recon end time: recon from the step boundaries in the prediction file, its end one
    # median dwell (U(5, 20) s -> 12.5 s) before the next step starts
    for rid, g in P.groupby("run_id"):
        if rid in tab:
            continue
        s0, s1 = g.loc[g.latest_step == 0, "w"], g.loc[g.latest_step == 1, "w"]
        if len(s0) and len(s1):
            tab[rid] = [float(s0.min()), float(max(s0.min(), s1.min() - 12.5))]
    cl = [d for d in sorted(glob.glob(f"{x.closed_loop}/*")) if os.path.isdir(d)]
    val = validate(a, cl)
    V = pd.DataFrame(val)
    summary, p_learn = {}, {}
    if len(V):
        # P(recon learns the moved endpoint | mechanism in force through the recon): first post-recon step per run
        first = V[V.on_before_sight].drop_duplicates(["run", "mech"])
        for mech, g in first.groupby("mech"):
            p_learn[mech] = {"n_runs": int(len(g)), "learned": int(g.learned.sum()),
                             "p": float(round(g.learned.mean(), 3))}
        for mech, g in V.groupby("mech"):
            summary[mech] = {"steps": int(len(g)), "pred_stale_and_failed": int((g.stale_pred & g.step_failed).sum()),
                             "pred_fresh_and_ok": int((~g.stale_pred & ~g.step_failed).sum()),
                             "pred_stale_but_ok": int((g.stale_pred & ~g.step_failed).sum()),
                             "pred_fresh_but_failed": int((~g.stale_pred & g.step_failed).sum())}
        # phase-averaged prediction the simulator makes (no knowledge of the actual moves or of the recon outcome)
        pl = {k: v["p"] for k, v in p_learn.items()}
        V["p_stale"] = [1.0 if not r.on_before_sight else
                        (None if r.p_move is None else (1 - pl.get(r.mech, 1.0)) + pl.get(r.mech, 1.0) * r.p_move)
                        for r in V.itertuples()]
        V["bin"] = pd.cut(V.p_stale.astype(float), [-0.01, 0.25, 0.5, 0.75, 0.99, 1.0])
        calib = V.groupby("bin", observed=True).agg(n=("step_failed", "size"), p_pred=("p_stale", "mean"),
                                                    failed=("step_failed", "mean")).reset_index()
        calib["bin"] = calib["bin"].astype(str)
        val = V.drop(columns=["bin"]).to_dict("records")
    else:
        calib = pd.DataFrame()
    # extra recon time of the full-scan attacker: timing-race recon durations (same recon code + the full CC port
    # sweep) minus the median recon of the v3 wired closed-loop runs (same recon code, no full sweep)
    base_rc = []
    for d in cl:
        try:
            mm_ = json.loads((Path(d) / "meta.json").read_text())
        except Exception:
            continue
        s0 = (mm_.get("steps") or [{}])[0]
        if mm_.get("harness_version") == "v3" and not mm_.get("wifi_attacker") and "t_end" in s0:
            base_rc.append(s0["t_end"] - s0["t_start"])
    full_rc = [r["t_recon_end"] - r["t_recon_start"] for r in trials]
    if not base_rc:
        raise SystemExit(f"no v3 wired closed-loop run with a recon step in {x.closed_loop}: the extra time of a full "
                         "scan has no reference")
    med = float(np.median(base_rc))
    extra = {"samples": [round(max(0.0, v - med), 2) for v in full_rc], "base_median_s": round(med, 2),
             "n_base": len(base_rc), "full_median_s": round(float(np.median(full_rc)), 2), "n_full": len(full_rc)}
    res = {"a": a, "fit": fit_info, "recon_extra_fullscan_s": extra, "p_learn": {"topports": p_learn, "fullscan": p_learn_full},
           "p_learn_note": "topports = the kill-chain attacker of every closed-loop run (top-251 sweep + service ports: "
                           "a hopped MAVLink port is never found); fullscan = the timing-race attacker (all CC ports); "
                           "web_port_hop under fullscan: no measurement, taken as the topports value",
           "recon": tab, "recon_from_meta": n_meta, "n_runs_with_recon": len(tab), "n_pred_runs": len(ids),
           "validation_closed_loop": {"summary": summary, "calibration": calib.to_dict("records"),
                                      "rows": val},
           "model": "a step's connection fails iff the endpoint moved between sight (recon start + a x recon "
                    "duration) and the connection; moves at switch-on and every period(level); phase uniform"}
    Path(x.out).write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps({"a": a, "fit": fit_info, "p_learn": p_learn, "p_learn_full": p_learn_full,
                      "n_recon": len(tab), "of": len(ids),
                      "validation": summary},
                     indent=1))
    if len(calib):
        print(calib.to_string())


if __name__ == "__main__":
    main()
