#!/usr/bin/env python3
"""Independent audit of Campaign B (EVAL_CRITERIA 43): recomputes from meta.json and wifi.pcap what tools/stage_report.py
reports, without its code, and checks every run against the registered settings.

  settings  policy files, the fixed policy's values (the multi-start winner), allow-list, attacker level, seed, window,
            endpoint mode; the arms of a block on one stack with one goal
  P         sum over k of the time left when depth k was first reached, divided by n T
  R, C2     own pcap and MAVLink reader (tools/audit_s41.py)
  G2        moves of every mover against the integral of the logged rate over the attack clock, 4 standard deviations;
            stage_report has no such count for these arms (they have no fixed setting)
  H2, H3    paired bootstrap of its own, the verdict rule of tifs/hypotheses.py written out again

  audit_campaign_b.py DIR [--jobs 8] [--settings-only] [--blocks 30]     DIR/_audit/audit.json; exit code 1 on a mismatch
--settings-only prints no measure of any arm: for the check of the first block.
"""
import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_s41 as pc  # noqa: E402

ARMS = ("none", "constant", "ppo", "ppo_nocti")
GOALS = ("SC1", "SC2", "SC3", "SC4", "SC6", "SC7")
S40 = "/home/user/tifs/runs/s40"
POLICY = {a: f"{S40}/train/fix_mix0.5{'_noCTI' if a == 'ppo_nocti' else ''}/merged/rate_policy_f1.0_s6" for a in ARMS}
ENV = {"TIFS_IPS_MODE": "move", "TIFS_HOP_SCHEDULE": "1", "TIFS_STATIC_INTENSITY": "prob", "TIFS_DECOY_MODE": "pool",
       "TIFS_HOP_TARGET": "decoy"}
LIMIT = {"cc_cpu_s": 0.333, "c2_bytes_s": 22800.0}            # docs/s40_phys_budget.json
T, SEED, LEVEL, N_BOOT = 300, 5000, 0.99, 10000
CONTRASTS = {"H2": ("constant", "ppo"), "H3": ("ppo_nocti", "ppo")}


def settings(m, winner):
    """what differs from the registered command"""
    b, arm, bad = m.get("block"), m["arm"], []
    argv = m["provenance"]["argv"]
    opt = lambda k: argv[argv.index(k) + 1] if k in argv else None  # noqa: E731
    want = {"policy_stem": POLICY.get(arm), "forced_on": "src_quarantine@1.0", "window_s": 300.0, "attacker_type": "member",
            "attacker_profile": "seeker", "context": "flight"}
    bad += [f"{k}={m.get(k)}" for k, v in want.items() if m.get(k) != v]
    bad += [f"env {k}={m['env'].get(k)}" for k, v in ENV.items() if m["env"].get(k) != v]
    if b is None or b < 0 or opt("--seed") != str(SEED + b):
        bad.append(f"seed {opt('--seed')} in block {b}")
    if b is not None and not m["scenario"].startswith(GOALS[b % 6] + "_"):
        bad.append(f"goal {m['scenario']} in block {b}")
    if (m.get("attacker") or {}).get("level", 4) != 4 or opt("--attacker-level") != "4":
        bad.append("attacker level")
    av = m.get("arm_values")
    if arm == "constant":
        if not av or av["rho"] != winner["rho"] or av["static_levels"] != winner["static"]:
            bad.append(f"constant is not the multi-start winner: {av}")
    elif av is not None:
        bad.append("arm_values in an arm without fixed values")
    if arm == "ppo_nocti" and m.get("valid_run"):
        if m.get("obs_mask") != "cti" or any(v for w in m["mtd_log"] for v in w["cti"].values()):
            bad.append("the policy without CTI saw a CTI value")
    if arm == "ppo" and m.get("valid_run") and not any(v for w in m["mtd_log"] for v in w["cti"].values()):
        bad.append("the policy with CTI saw only zeros")
    if arm == "none" and m.get("moves"):
        bad.append("moves in the arm without MTD")
    return bad


def attempts(m):
    for s in m["steps"]:
        for a in (s.get("seeker") or {}).get("attempts_before_last", []):
            yield s["i"], a
        yield s["i"], s


def progress(m):
    n, t0 = len(m["path"]), m["attacker"]["t_start"]
    reached = [(a["t_attack_end"] if "t_attack_end" in a else a["t_end"] - t0, i + 1) for i, a in attempts(m) if a["achieved"]]
    first = [min([t for t, d in reached if d >= k and t <= T], default=T) for k in range(1, n + 1)]
    return sum(T - t for t in first) / (n * T), sum(t < T for t in first) / n


def expected_moves(m):
    """mover -> [moves by its clock, integral of its rate] over the logged windows, measurement pauses left out"""
    pauses, t0 = m["attacker"].get("pauses", []), m["t_capture_start"]
    clock = lambda t: t - max([p[1] for p in pauses if p[0] <= t], default=0.0)  # noqa: E731
    out = {k: [0, 0.0] for k in m["movers"]}
    for x in m["moves"]:
        if x["kind"] == "poisson":
            out[x["mech"]][0] += 1
    log = m["mtd_log"]
    for w, nxt in zip(log, log[1:]):
        dt = clock(t0 + nxt["t_rel"]) - clock(t0 + w["t_rel"])
        for k in out:
            if k in w["applied"]:
                out[k][1] += w["rho"][k] * dt
    return out


def overrun(m):
    """the runner stops its loop, and with it the MTD, 5 min after the window even if the attacker still runs; it then
    stores no resources.  Returns the attack clock at that moment and the depths first reached after it but within T"""
    if not m.get("attacker_overrun"):
        return None
    end, t0 = m["t_capture_start"] + m["mtd_log"][-1]["t_rel"], m["attacker"]["t_start"]
    held = max([p[1] for p in m["attacker"].get("pauses", []) if p[0] <= end], default=0.0)
    hits = [(a["t_attack_end"] if "t_attack_end" in a else a["t_end"] - t0, i + 1, a["t_end"]) for i, a in attempts(m) if a["achieved"]]
    before = max([d for t, d, e in hits if e <= end and t <= T], default=0)
    return {"mtd_off_at_s": round(end - held - t0, 1), "deeper_after": sorted({d for t, d, e in hits if e > end and t <= T and d > before})}


def link(m, d):
    w = pc.read_wifi(str(d / "wifi.pcap"), "192.168.13.200")
    t0 = m["t_capture_start"]
    a, b = int(m["t_attack_start"] - t0), int(m["t_attack_end"] - t0)
    s = pc.build_series(w["fc"], t0, int(m["t_capture_end"] - t0))
    q = pc.q_c2(s)
    hit = next((s_["t_end"] for s_ in m["steps"] if (s_.get("ground_truth") or {}).get("vehicle_changed")), None)
    if hit is not None:
        q[max(0, int(hit - t0)):] = 0.0
    end = min(b, a + T)
    rest = T - (end - a)
    broken = hit is not None and int(hit - t0) < end
    ok = s["hb_age_s"][a:end] <= 1.5
    return (q[a:end].sum() + rest * (not broken)) / T, (ok.sum() + rest) / T


def one(arg):
    f, winner, only = arg
    f = Path(f)
    m = json.loads(f.read_text())
    r = {"file": str(f), "arm": m["arm"], "block": m.get("block"), "stack": m["stack"], "goal": m["scenario"],
         "valid": bool(m.get("valid_run")), "bad": settings(m, winner)}
    if not r["valid"]:
        return r
    log = m["mtd_log"]
    r["windows"], r["skipped"] = len(log), sum(w["skipped_windows"] for w in log)
    r["step_ms_max"], r["infer_ms_p95"] = max(w["mtd_step_ms"] for w in log), float(np.percentile([w["infer_ms"] for w in log], 95))
    r["moves"] = expected_moves(m)
    r["decoy_on"] = round(float(np.mean(["mav_decoy" in w["applied"] for w in log])), 3)
    r["mechs_on"] = {k: round(sum(k in w["applied"] for w in log) / len(log), 3) for k in {k for w in log for k in w["applied"]}}
    if not only:
        r["progress"], r["depth"] = progress(m)
        r["R"], r["c2_on_time"] = link(m, f.parent)
        r.update({k: (m.get("resources") or {}).get(k) for k in LIMIT})
        r["overrun"] = overrun(m)
    return r


def interval(d, seed=11):
    i = np.random.default_rng(seed).integers(0, len(d), (N_BOOT, len(d)))
    return [float(x) for x in np.percentile(d[i].mean(1), (100 * (1 - LEVEL) / 2, 100 * (1 + LEVEL) / 2))]


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dir", type=Path)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--blocks", type=int, default=30)
    ap.add_argument("--settings-only", action="store_true")
    a = ap.parse_args()
    ms = json.loads(Path(f"{S40}/const/multistart_fix_mix0.5.json").read_text())
    st = ms["starts"][ms["winner"]["start"]]
    winner = {"rho": st["rho"], "static": st["static"]}
    files = sorted((a.dir / "runs").rglob("meta.json"))
    with ProcessPoolExecutor(a.jobs) as ex:
        rows = list(ex.map(one, [(str(f), winner, a.settings_only) for f in files]))
    fails = [f"{r['arm']} b{r['block']}: {x}" for r in rows for x in r["bad"]]
    blocks = defaultdict(dict)
    for r in rows:
        if r["valid"]:
            if r["arm"] in blocks[r["block"]]:
                fails.append(f"two valid runs of {r['arm']} in block {r['block']}")
            blocks[r["block"]][r["arm"]] = r
    for b, c in blocks.items():
        if len({(r["stack"], r["goal"]) for r in c.values()}) != 1:
            fails.append(f"block {b}: more than one stack or goal")
    g2, tot = {}, defaultdict(lambda: [0, 0.0])
    for r in rows:
        for k, (n, e) in (r.get("moves") or {}).items():
            tot[r["arm"], k][0] += n
            tot[r["arm"], k][1] += e
    for (arm, k), (n, e) in sorted(tot.items()):
        g2[f"{arm} {k}"] = [n, round(e, 1)]
        if abs(n - e) > 4 * math.sqrt(e) + 1:
            fails.append(f"G2 {arm} {k}: {n} moves, {e:.1f} expected")
    res = {"runs": len(rows), "valid": sum(r["valid"] for r in rows), "complete_blocks": sum(set(c) == set(ARMS) for c in blocks.values()),
           "G2_moves_seen_expected": g2, "windows_skipped": sum(r.get("skipped", 0) for r in rows),
           "mechanism_on_share": {arm: {k: round(float(np.mean([r["mechs_on"].get(k, 0.0) for r in rows if r["arm"] == arm and r["valid"]])), 3)
                                        for k in sorted({k for r in rows if r["arm"] == arm and r["valid"] for k in r["mechs_on"]})}
                                  for arm in ARMS if any(r["arm"] == arm and r["valid"] for r in rows)}}
    if not a.settings_only:
        rep = json.loads((a.dir / "report.json").read_text())
        theirs = {r["file"]: r for r in rep["rows"]}
        n_cmp = 0
        if set(theirs) != {r["file"] for r in rows}:
            fails.append("report.json covers other runs")
        for r in rows:
            t = theirs.get(r["file"]) or {}
            if t.get("valid") != r["valid"]:
                fails.append(f"{r['file']}: validity")
            for k, tol in (("progress", 1e-4), ("depth", 1e-9), ("R", 2e-3), ("c2_on_time", 4e-3), *((k, 1e-9) for k in LIMIT)):
                if r["valid"]:
                    if k in LIMIT and r[k] is None and t.get(k) is None and r["overrun"]:
                        continue                                   # listed under "overrun"
                    if r[k] is None:
                        fails.append(f"{r['arm']} b{r['block']} {k}: not in meta.json")
                        continue
                    n_cmp += 1
                    if t.get(k) is None or abs(t[k] - r[k]) > tol:
                        fails.append(f"{r['arm']} b{r['block']} {k}: report {t.get(k)}, audit {r[k]:.5f}")
            if r.get("overrun") and r["overrun"]["deeper_after"]:
                fails.append(f"{r['arm']} b{r['block']}: P counts a depth reached after the MTD was off")
        res["compared"], res["hypotheses"] = n_cmp, {}
        res["overrun"] = [{"arm": r["arm"], "block": r["block"], **r["overrun"]} for r in rows if r.get("overrun")]
        cut = {o["block"] for o in res["overrun"]}
        pair = lambda x, y, k, skip=(): np.array([c[x][k] - c[y][k] for b, c in sorted(blocks.items()) if x in c and y in c  # noqa: E731
                                                  and b not in skip and None not in (c[x][k], c[y][k])])
        for h, (x, y) in CONTRASTS.items():
            d = pair(x, y, "progress")
            ci = interval(d)
            cost = {k: float(pair("ppo", "none", k).mean()) for k in LIMIT} if h == "H2" else {}
            over = [k for k, v in cost.items() if v > LIMIT[k]]
            verdict = ("not enough blocks" if len(d) < math.ceil(.9 * a.blocks) else "void" if over else
                       "confirmed" if ci[0] > 0 else "reversed" if ci[1] < 0 else "not confirmed")
            own = res["hypotheses"][h] = {"contrast": f"{x} - {y}", "n": len(d), "mean": round(float(d.mean()), 4),
                                          "ci99": [round(v, 4) for v in ci], "verdict": verdict, "extra_cost": cost}
            own["sd"], own["detectable_80"] = round(float(d.std(ddof=1)), 4), round(float(3.42 * d.std(ddof=1) / math.sqrt(len(d))), 4)
            own["cost_pairs"] = {k: len(pair("ppo", "none", k)) for k in cost}
            if cut:                                                # after the results were seen: a sensitivity check only
                e = pair(x, y, "progress", cut)
                own["without_overrun_blocks"] = {"n": len(e), "mean": round(float(e.mean()), 4), "ci99": [round(v, 4) for v in interval(e)]}
            t = next(z for z in rep["hypotheses"] if z["id"] == h)
            c = t["contrasts"][0]
            if t["verdict"] != verdict or c["n"] != len(d) or abs(c["mean"] - own["mean"]) > 2e-4 or \
                    max(abs(p - q) for p, q in zip(c["ci"], ci)) > 0.01:
                fails.append(f"{h}: report {t['verdict']} {c}, audit {own}")
    res["verdict"], res["fails"], res["rows"] = "FAIL" if fails else "PASS", fails, rows
    (a.dir / "_audit").mkdir(exist_ok=True)
    (a.dir / "_audit" / ("settings.json" if a.settings_only else "audit.json")).write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "rows"}, indent=1))
    print(json.dumps(Counter(r["arm"] for r in rows if not r["valid"])))
    sys.exit(bool(fails))


if __name__ == "__main__":
    main()
