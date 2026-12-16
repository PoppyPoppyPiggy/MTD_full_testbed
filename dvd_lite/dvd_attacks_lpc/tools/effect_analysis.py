#!/usr/bin/env python3
"""
Effect analysis of the repeated MTD effect matrix (mtd_internal/measure_mtd_effect.py --reps 5).

Reads result files only; sends nothing to the testbed:
  results/mtd_effect_matrix_r5.json   5-repetition matrix (written row by row while it is measured)
  results/mtd_effect_matrix.json      earlier single-repetition matrix (reference for the consistency check)
  results/mtd_resource_costs.json     resource use per mechanism and level
  data/mtd_closed_loop/*/meta.json    closed-loop runs: which mechanisms were active during each attack step
  data/cti_flows40/*/meta.json        measured re-discovery time h (recon steps), for the intensity model

INTERIM vs FINAL.  While the matrix is still being measured, only complete repetitions enter, and rows the
measurement will re-measure at its end (environment failure, vehicle not ready, failed no-MTD reference; the
predicate of measure_mtd_effect.py) are left out.  FINAL = every planned repetition complete and no row pending.

1 cells        per (mechanism spec, technique): P(achieve), blocking probability B = 1 - P(achieve), Wilson 95 %;
               stop probability S = clip(1 - P(achieve | spec) / P(achieve | none), 0, 1), as in the PPO environment
               (mtd/multi_mtd_ppo.py load_effect); interval of S from the Wilson bounds at the reference estimate
2 consistency  outcome of every cell per repetition: unanimous / mixed cells, per-cell variance p(1-p), Fleiss' kappa
               across repetitions, Cochran's Q for drift between repetitions (cells = blocks); flips against the
               single-repetition matrix: old 0/1 differs from the 5-repetition majority ('outside CI': old value
               outside the Wilson interval, reported only for n >= 3)
3 noisy_or     every attack step of the valid closed-loop runs: mechanisms in force during the step (decision before
               the step start and all decisions up to its end, highest level), predicted
               P(achieve) = P(achieve | none) * prod_i (1 - S_i(level_i))  (independent blocking = noisy-OR, the model
               the PPO environment uses; a level that was not measured uses level 1.0, moving mechanisms with the
               scripted attacker's h = inf); observed against predicted per (technique, active set) with the exact
               binomial test, Holm-adjusted over the combinations (>= 2 mechanisms); overall O/E and z per number of
               active mechanisms.  O < E: synergy (more blocking than independent); O > E: interference.
4 strength     S against intensity l for mechanisms measured at several levels (rate_limit), knee (★); moving
               mechanisms: model S(l) = S(1) * (1 - exp(-h / T(l))), T(l) = 220 - 200 l s, h measured
5 pareto       extra resource use against no MTD (same context, medians) vs mean S over techniques (bootstrap 95 %
               over repetitions), per resource; non-dominated specs form the front

usage: effect_analysis.py [--effect results/mtd_effect_matrix_r5.json] [--out results/effect_analysis]
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.ci import wilson  # noqa: E402
from tifs.config import (CLOSED_LOOP_DIR, DATA, EFFECT_MATRIX, MOVING_MECHS, RESOURCE_COSTS,  # noqa: E402
                         RESOURCES, RESULTS, WIFI_MECHS, move_period_s)

R5 = RESULTS / "mtd_effect_matrix_r5.json"
OUT = RESULTS / "effect_analysis"
GRACE_S = 0.4                  # mtd/closed_loop.py: a decision is taken GRACE_S after its window closed
FIRST_CONTACT_S = 1.0          # closed-loop steps reach their first success signal 0.1-2.4 s after t_start; a
#                                mechanism counts for a step if its application finished before t_start + this
RES_LABEL = {"cc_cpu_s": "CC CPU (core-s/s)", "c2_bytes_s": "Extra C2 traffic (B/s)",
             "legit_unavail": "Legitimate requests unavailable (share)",
             "fc_param_writes_per_min": "FC parameter writes (1/min)"}


# ------------------------------------------------------------------------------------------------ loading
def jload(p, tries=5):
    """the matrix is rewritten after every row: retry a read that caught it half-written"""
    for i in range(tries):
        try:
            return json.loads(Path(p).read_text())
        except FileNotFoundError:
            return None
        except json.JSONDecodeError:
            time.sleep(2)
    raise RuntimeError(f"could not parse {p}")


def pending_remeasure(r):
    """measure_mtd_effect.py --remeasure-env-errors re-measures exactly these rows at the end (rows of older
    matrices without a status field are taken as recorded)"""
    if r.get("superseded") or r.get("remeasure_of") is not None:
        return False
    return (r.get("status") == "env_error" or (r.get("prepare") or {}).get("hb") is False
            or (r["mech"] == "none" and r.get("status", "ok") != "ok"))


def select(res):
    """rows that enter the analysis and the measurement state"""
    rows = res.get("rows") or []
    plan = [p.split("|") for p in res.get("plan_order") or []]
    cells = sorted({(m, t) for m, t, _ in plan}) or sorted({(r["mech"], r["tech"]) for r in rows})
    reps_planned = 1 + max((int(k) for _, _, k in plan), default=max((r.get("rep", 0) for r in rows), default=0))
    seen = defaultdict(set)
    for r in rows:
        seen[r.get("rep", 0)].add((r["mech"], r["tech"]))
    complete = sorted(k for k in range(reps_planned) if seen[k] >= set(cells))
    pend = [r for r in rows if pending_remeasure(r)]
    final = len(complete) == reps_planned and not pend
    use = [r for r in rows if r.get("rep", 0) in complete and not r.get("superseded") and not pending_remeasure(r)]
    return use, {"status": "final" if final else "interim", "reps_complete": len(complete),
                 "reps_planned": reps_planned, "rows_total": len(rows), "rows_used": len(use),
                 "rows_pending_remeasure": len(pend), "rows_superseded": sum(bool(r.get("superseded")) for r in rows),
                 "cells_planned": len(cells), "rows_measured_in_open_rep": sum(len(seen[k]) for k in seen
                                                                               if k not in complete)}


def spec_name(spec):
    n, _, l = spec.partition("@")
    return n, (float(l) if l else 1.0)


# ------------------------------------------------------------------------------------------------ 1 cells
def cells(rows):
    by = defaultdict(list)
    for r in rows:
        by[(r["mech"], r["tech"])].append(r)
    ref = {t: wilson(sum(bool(r["achieved"]) for r in v), len(v)) for (m, t), v in by.items() if m == "none"}
    out = []
    for (m, t), v in sorted(by.items()):
        w = wilson(sum(bool(r["achieved"]) for r in v), len(v))
        b = ref.get(t, {}).get("p")
        c = {"spec": m, "mech": spec_name(m)[0], "level": spec_name(m)[1], "tech": t, "n": w["n"], "k": w["k"],
             "p_achieve": w["p"], "p_lo": w["lo"], "p_hi": w["hi"],
             "B": 1 - w["p"], "B_lo": 1 - w["hi"], "B_hi": 1 - w["lo"],
             "ref_p": b, "ref_k": ref.get(t, {}).get("k"), "ref_n": ref.get(t, {}).get("n"),
             "outcomes": {str(r.get("rep", 0)): int(bool(r["achieved"])) for r in v},
             "status": dict(Counter(r.get("status", "?") for r in v)), "S": None, "S_lo": None, "S_hi": None}
        if m != "none" and b:
            c["S"] = min(1.0, max(0.0, 1 - w["p"] / b))
            c["S_lo"] = min(1.0, max(0.0, 1 - w["hi"] / b))
            c["S_hi"] = min(1.0, max(0.0, 1 - w["lo"] / b))
        out.append(c)
    return out


def S_table(cs):
    """(mech, level, tech) -> S and tech -> P(achieve | none): the inputs of the PPO environment"""
    S = {(c["mech"], c["level"], c["tech"]): c["S"] for c in cs if c["spec"] != "none" and c["S"] is not None}
    base = {c["tech"]: c["p_achieve"] for c in cs if c["spec"] == "none"}
    return S, base


def stop_p(S, m, l, t):
    return S.get((m, l, t), S.get((m, 1.0, t), 0.0))


# ------------------------------------------------------------------------------------------------ 2 consistency
def fleiss_kappa(X):
    """X: items x raters, 0/1 (every item rated by every rater)"""
    X = np.asarray(X, float)
    N, n = X.shape
    if N == 0 or n < 2:
        return None
    n1 = X.sum(1)
    cnt = np.stack([n - n1, n1], 1)
    P_i = ((cnt ** 2).sum(1) - n) / (n * (n - 1))
    p_j = cnt.sum(0) / (N * n)
    Pe = float((p_j ** 2).sum())
    return None if Pe >= 1 else float((P_i.mean() - Pe) / (1 - Pe))


def cochran_q(X):
    X = np.asarray(X, float)
    k = X.shape[1]
    C, R, N = X.sum(0), X.sum(1), X.sum()
    den = k * N - (R ** 2).sum()
    if k < 2 or den == 0:
        return None, None
    q = (k - 1) * (k * (C ** 2).sum() - N ** 2) / den
    return float(q), float(stats.chi2.sf(q, k - 1))


def consistency(cs, old_rows, reps):
    full = [c for c in cs if len(c["outcomes"]) == len(reps)]
    X = np.array([[c["outcomes"][str(k)] for k in reps] for c in full]) if full else np.zeros((0, len(reps)))
    q, qp = cochran_q(X) if len(reps) >= 2 and len(full) else (None, None)
    mixed = [c for c in cs if 0 < c["k"] < c["n"]]
    old = defaultdict(list)
    for r in old_rows or []:
        if not r.get("superseded"):
            old[(r["mech"], r["tech"])].append(int(bool(r["achieved"])))
    flips, compared = [], 0
    for c in cs:
        o = old.get((c["spec"], c["tech"]))
        if not o:
            continue
        compared += 1
        ov = int(round(np.mean(o)))
        maj = None if c["p_achieve"] == 0.5 else int(c["p_achieve"] > 0.5)
        if maj is None or ov != maj:
            outside = (ov < c["p_lo"] or ov > c["p_hi"]) if c["n"] >= 3 else None
            flips.append({"spec": c["spec"], "tech": c["tech"], "old": ov, "new_k": c["k"], "new_n": c["n"],
                          "new_p": c["p_achieve"], "tie": maj is None, "outside_ci": outside})
    per_rep = {}
    for j, k in enumerate(reps):      # leave-one-out agreement of each repetition with the others' majority
        if len(reps) < 3 or not len(X):
            break
        others = np.delete(X, j, 1).mean(1)
        decided = others != 0.5
        per_rep[str(k)] = float(np.mean((X[decided, j] == (others[decided] > 0.5)))) if decided.any() else None
    return {"cells": len(cs), "cells_all_reps": len(full), "unanimous": len(cs) - len(mixed), "mixed": len(mixed),
            "mixed_list": [{"spec": c["spec"], "tech": c["tech"], "k": c["k"], "n": c["n"]} for c in mixed],
            "mean_cell_variance": float(np.mean([c["p_achieve"] * (1 - c["p_achieve"]) for c in cs])) if cs else None,
            "k_hist": dict(Counter(f"{c['k']}/{c['n']}" for c in cs)),
            "fleiss_kappa": fleiss_kappa(X) if len(reps) >= 2 else None,
            "cochran_q_reps": {"Q": q, "p": qp, "df": len(reps) - 1} if q is not None else None,
            "rep_rate": {str(k): float(X[:, j].mean()) for j, k in enumerate(reps)} if len(X) else {},
            "loo_agreement": per_rep,
            "vs_single": {"compared": compared, "flips": len(flips),
                          "flips_outside_ci": sum(1 for f in flips if f["outside_ci"]), "list": flips}}


# ------------------------------------------------------------------------------------------------ 3 noisy-OR
def closed_loop_obs(S, base, runs_dir=CLOSED_LOOP_DIR):
    obs, skipped = [], Counter()
    for mf in sorted(glob.glob(str(Path(runs_dir) / "*" / "meta.json"))):
        try:
            m = json.loads(Path(mf).read_text())
        except Exception:  # noqa: BLE001
            skipped["unreadable"] += 1
            continue
        if m.get("kind") != "closed_loop":
            continue
        if not m.get("valid_run"):
            skipped["invalid_run"] += 1
            continue
        t0, log = m["t_capture_start"], m.get("mtd_log") or []
        # a decision is in force once its application has finished: decision time + the step's apply time
        # (mtd_step_ms, 2.9-3.6 s when several mechanisms are switched on at once)
        times = [t0 + e["t_rel"] + GRACE_S + float(e.get("mtd_step_ms") or 0.0) / 1000 for e in log]
        rep = int(m["run_id"].rsplit("_r", 1)[1]) if "_r" in m["run_id"] else 0
        for st in m.get("steps") or []:
            t, ts, te = st["technique"], st.get("t_start"), st.get("t_end")
            if t not in base or ts is None or te is None:
                skipped["no_reference"] += 1
                continue
            # in force when the attacker makes first contact (closed-loop steps are decided 0.1-2.4 s after t_start)
            before = [i for i, x in enumerate(times) if x <= ts + FIRST_CONTACT_S]
            sets = {"at_start": before[-1:],                                   # main model
                    "any_during": before[-1:] + [i for i, x in enumerate(times) if ts + FIRST_CONTACT_S < x <= te]}
            row = {"run": m["run_id"], "scenario": m.get("scenario"), "policy": m.get("policy"), "rep": rep,
                   "step": st.get("i"), "tech": t, "achieved": int(bool(st.get("achieved")))}
            for name, sel in sets.items():
                lv = {}
                for i in sel:
                    for mech, l in (log[i].get("applied") or {}).items():
                        if l and l > 0:
                            lv[mech] = max(lv.get(mech, 0.0), float(l))
                prod = 1.0
                for mech, l in lv.items():
                    prod *= 1 - stop_p(S, mech, l, t)
                sfx = "" if name == "at_start" else "_" + name
                row |= {"active" + sfx: dict(sorted(lv.items())), "n_active" + sfx: len(lv),
                        "pred" + sfx: float(base[t] * prod)}
            obs.append(row)
    return obs, dict(skipped)


def holm(ps):
    keys = sorted(ps, key=ps.get)
    out, run = {}, 0.0
    for i, k in enumerate(keys):
        run = max(run, min(1.0, (len(keys) - i) * ps[k]))
        out[k] = run
    return out


def oe(o):
    if not o:
        return None
    O = sum(x["achieved"] for x in o)
    p = np.array([x["pred"] for x in o])
    E, V = float(p.sum()), float((p * (1 - p)).sum())
    return {"n": len(o), "O": int(O), "E": E, "O_over_E": (O / E) if E > 0 else None,
            "z": (O - E) / math.sqrt(V) if V > 0 else None,
            "brier": float(np.mean([(x["achieved"] - x["pred"]) ** 2 for x in o]))}


def noisy_or(obs):
    groups = defaultdict(list)
    for x in obs:
        groups[(x["tech"], tuple(sorted(x["active"].items())))].append(x)
    G = []
    for (t, act), v in groups.items():
        p = v[0]["pred"]
        k, n = sum(x["achieved"] for x in v), len(v)
        pv = float(stats.binomtest(k, n, min(1.0, max(0.0, p))).pvalue) if 0 < p < 1 else float(
            1.0 if (p == 0 and k == 0) or (p == 1 and k == n) else 0.0)
        w = wilson(k, n)
        G.append({"tech": t, "active": dict(act), "n_active": len(act), "n": n, "k": k, "obs": w["p"],
                  "obs_lo": w["lo"], "obs_hi": w["hi"], "pred": p, "p": pv,
                  "policies": dict(Counter(x["policy"] for x in v))})
    combo = {i: g["p"] for i, g in enumerate(G) if g["n_active"] >= 2}
    adj = holm(combo)
    for i, g in enumerate(G):
        g["p_holm"] = adj.get(i)
        g["verdict"] = None
        if g["p_holm"] is not None and g["p_holm"] < 0.05:
            g["verdict"] = "synergy" if g["obs"] < g["pred"] else "interference"
    by_n = {"0": oe([x for x in obs if x["n_active"] == 0]), "1": oe([x for x in obs if x["n_active"] == 1]),
            ">=2": oe([x for x in obs if x["n_active"] >= 2])}
    return {"steps": len(obs), "groups": sorted(G, key=lambda g: (g["n_active"], g["tech"])), "by_n_active": by_n,
            "combo_groups": len(combo), "flagged": [g for g in G if g["verdict"]],
            "policies": dict(Counter(x["policy"] for x in obs)),
            "runs": len({x["run"] for x in obs}), "reps": sorted({x["rep"] for x in obs})}


def noisy_or_sensitivity(obs):
    """the earlier active-set rule: a mechanism counts if it was applied at any decision up to the step's end, even
    after the attacker's first contact (overstates the mechanisms in force; kept to show the effect of the rule)"""
    alt = [x | {"active": x["active_any_during"], "n_active": x["n_active_any_during"], "pred": x["pred_any_during"]}
           for x in obs if "active_any_during" in x]
    r = noisy_or(alt)
    return {"by_n_active": r["by_n_active"], "flagged": len(r["flagged"]), "combo_groups": r["combo_groups"]}


# ------------------------------------------------------------------------------------------------ 4 strength
def measured_h():
    try:
        from tifs.attacker.profiles import rediscover_from_runs
        h = rediscover_from_runs([str(DATA / "cti_flows40")])
        if h:
            return {k: v for k, v in h.items() if k != "samples"}
    except Exception:  # noqa: BLE001
        pass
    return None


def strength(cs, h):
    out = {"measured": {}, "model": {}, "h": h}
    by = defaultdict(dict)
    for c in cs:
        if c["spec"] != "none" and c["S"] is not None:
            by[c["mech"]].setdefault(c["level"], {})[c["tech"]] = (c["S"], c["S_lo"], c["S_hi"])
    for m, lv in by.items():
        if len(lv) < 2:
            continue
        levels = [0.0] + sorted(lv)
        techs = sorted(set.intersection(*[set(v) for v in lv.values()]))
        per = {t: [0.0] + [lv[l][t][0] for l in sorted(lv)] for t in techs}
        mean = [float(np.mean([per[t][i] for t in techs])) for i in range(len(levels))]
        out["measured"][m] = {"levels": levels, "per_tech": per, "mean": mean,
                              "per_tech_ci": {t: [[0.0, 0.0]] + [[lv[l][t][1], lv[l][t][2]] for l in sorted(lv)]
                                              for t in techs}}
    if h:
        grid = [0.0] + list(np.round(np.linspace(0.5, 1.0, 11), 3))
        for m, lv in by.items():
            if m not in MOVING_MECHS or 1.0 not in lv:
                continue
            s1 = float(np.mean([v[0] for v in lv[1.0].values()]))
            if s1 <= 0:
                continue
            f = lambda l, hh: 0.0 if l == 0 else s1 * (1 - math.exp(-hh / move_period_s(l)))  # noqa: E731
            out["model"][m] = {"levels": grid, "S1_mean": s1, "median_h": [f(l, h["median_s"]) for l in grid],
                               "p95_h": [f(l, h["p95_s"]) for l in grid]}
    return out


# ------------------------------------------------------------------------------------------------ 5 Pareto
def costs(path=RESOURCE_COSTS):
    d = jload(path)
    if not d:
        return {}
    rows = d["rows"]
    out = {}
    for ctx in ("flight", "ground"):
        ref = [r for r in rows if r["mech"] == "none" and r.get("context") == ctx]
        if not ref:
            continue
        r0 = {k: float(np.median([r[k] for r in ref])) for k in RESOURCES}
        for m, l in {(r["mech"], float(r["level"])) for r in rows if r["mech"] != "none"}:
            g = [r for r in rows if r["mech"] == m and float(r["level"]) == l and r.get("context") == ctx]
            if g:
                out[(m, l, ctx)] = {k: max(0.0, float(np.median([r[k] for r in g])) - r0[k]) for k in RESOURCES}
    return out


def pareto(cs, rows, C, boots=2000, seed=0):
    rng = np.random.default_rng(seed)
    specs = sorted({c["spec"] for c in cs if c["spec"] != "none"})
    pts = []
    for sp in specs:
        m, l = spec_name(sp)
        sc = [c for c in cs if c["spec"] == sp and c["S"] is not None]
        if not sc:
            continue
        ctx = "ground" if m in WIFI_MECHS else "flight"
        cost = C.get((m, l, ctx)) or C.get((m, l, "ground" if ctx == "flight" else "flight"))
        # bootstrap over repetitions within each cell (reference fixed at its estimate)
        outs = [np.array(list(c["outcomes"].values()), float) for c in sc]
        refs = [c["ref_p"] for c in sc]
        bs = np.empty(boots)
        for b in range(boots):
            bs[b] = np.mean([min(1.0, max(0.0, 1 - rng.choice(o, o.size).mean() / rp)) for o, rp in zip(outs, refs)])
        pts.append({"spec": sp, "mech": m, "level": l, "context": ctx, "S_mean": float(np.mean([c["S"] for c in sc])),
                    "S_lo": float(np.percentile(bs, 2.5)), "S_hi": float(np.percentile(bs, 97.5)),
                    "techs_S_ge_0.5": sum(1 for c in sc if c["S"] >= 0.5), "techs": len(sc),
                    "cost": cost, "cost_measured_in": ctx if C.get((m, l, ctx)) else ("other" if cost else None)})
    front = {}
    for k in RESOURCES:
        P = [p for p in pts if p["cost"]]
        nd = []
        for p in P:
            dom = any((q["cost"][k] <= p["cost"][k] and q["S_mean"] >= p["S_mean"]) and
                      (q["cost"][k] < p["cost"][k] or q["S_mean"] > p["S_mean"]) for q in P if q is not p)
            if not dom:
                nd.append(p["spec"])
        front[k] = sorted(nd, key=lambda s: next(p["cost"][k] for p in P if p["spec"] == s))
    return {"points": pts, "front": front}


# ------------------------------------------------------------------------------------------------ driver
def analyze(effect=R5, old=EFFECT_MATRIX, runs_dir=CLOSED_LOOP_DIR, cost_path=RESOURCE_COSTS):
    res = jload(effect)
    if not res or not res.get("rows"):
        return None
    use, state = select(res)
    if not use:
        return {"state": state}
    reps = sorted({r.get("rep", 0) for r in use})
    cs = cells(use)
    S, base = S_table(cs)
    obs, skipped = closed_loop_obs(S, base, runs_dir)
    old_res = jload(old) if old and Path(old).exists() and Path(old).resolve() != Path(effect).resolve() else None
    an = {"state": state, "reps_used": reps, "cells": cs,
          "summary": {"cells": len(cs), "specs": len({c["spec"] for c in cs}) - 1,
                      "cells_S_defined": sum(1 for c in cs if c["S"] is not None),
                      "cells_S_1": sum(1 for c in cs if c["S"] == 1.0),
                      "cells_S_0": sum(1 for c in cs if c["S"] == 0.0),
                      "cells_0_lt_S_lt_1": sum(1 for c in cs if c["S"] is not None and 0 < c["S"] < 1),
                      "ref_zero_techs": sorted(c["tech"] for c in cs if c["spec"] == "none" and not c["p_achieve"])},
          "consistency": consistency(cs, (old_res or {}).get("rows"), reps),
          "noisy_or": {**noisy_or(obs), "skipped": skipped, "active_rule": "in force at t_start + FIRST_CONTACT_S",
                       "sensitivity_any_during": noisy_or_sensitivity(obs)},
          "strength": strength(cs, measured_h()),
          "pareto": pareto(cs, use, costs(cost_path))}
    try:
        from tifs.provenance import provenance
        an["provenance"] = provenance(args={"effect": str(effect), "old": str(old), "runs": str(runs_dir)})
    except Exception:  # noqa: BLE001
        pass
    return an


# ------------------------------------------------------------------------------------------------ figures
SHORT = {"recon_scan": "recon", "mavlink_fingerprint": "fingerprint", "cc_bruteforce": "cc_brute",
         "param_extract": "param", "mission_extract": "mission", "battery_spoof": "batt_spoof",
         "flight_termination": "terminate", "waypoint_inject": "waypoint", "mode_inject": "mode", "link_flood": "flood"}


def _tag(an):
    s = an["state"]
    return ("" if s["status"] == "final" else
            f"INTERIM: {s['reps_complete']} of {s['reps_planned']} repetitions")


def fig_cells(an, S, plt):
    cs = [c for c in an["cells"] if c["spec"] != "none"]
    ref = {c["tech"]: c for c in an["cells"] if c["spec"] == "none"}
    specs = sorted({c["spec"] for c in cs}, key=lambda s: (spec_name(s)[0], s))
    techs = [t for t in SHORT if t in {c["tech"] for c in cs}]
    Z = np.full((len(specs), len(techs)), np.nan)
    cell = {(c["spec"], c["tech"]): c for c in cs}
    for i, sp in enumerate(specs):
        for j, t in enumerate(techs):
            c = cell.get((sp, t))
            if c and c["S"] is not None:
                Z[i, j] = c["S"]
    fig, ax = S.figure("double", 0.72)
    im = ax.imshow(Z, cmap="Greys", vmin=0, vmax=1, aspect="auto")
    ax.grid(False)
    nrep = len(an["reps_used"])
    for i, sp in enumerate(specs):
        for j, t in enumerate(techs):
            c = cell.get((sp, t))
            if not c:
                continue
            if c["S"] is None:
                ax.add_patch(plt.Rectangle((j - .5, i - .5), 1, 1, fill=False, hatch="....", lw=0, ec="#999999"))
                ax.text(j, i, "ref 0", ha="center", va="center", fontsize=4.5, color="#555555")
                continue
            dark = c["S"] > 0.55
            txt = f"{c['S']:.2f}" + (f"\n[{c['S_lo']:.2f}, {c['S_hi']:.2f}]" if nrep > 1 else "")
            if c["n"] != nrep:
                txt += f"\nn={c['n']}"
            ax.text(j, i, txt, ha="center", va="center", fontsize=5, linespacing=0.95,
                    color="white" if dark else "black")
    ax.set_xticks(range(len(techs)), [f"{SHORT[t]}\nP0={ref[t]['k']}/{ref[t]['n']}" if t in ref else SHORT[t]
                                      for t in techs], rotation=0, fontsize=5.5)
    ax.set_yticks(range(len(specs)), specs, fontsize=6)
    ax.tick_params(top=False, right=False)
    S.label(ax, "Attack technique (P0: achieved / runs without MTD)", "MTD mechanism @ intensity")
    cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.01)
    cb.set_label("Stop probability S (0-1)")
    t = _tag(an)
    ax.set_title(f"n = {nrep} per cell; cell: S and Wilson 95 % CI" + (f"  -  {t}" if t else ""), fontsize=7)
    return fig


def fig_consistency(an, S, plt):
    c = an["consistency"]
    fig, axs = S.figure("double", 0.34, 1, 2)
    for a_ in axs:
        a_.set_axisbelow(True)
    ax = axs[0]
    n = len(an["reps_used"])
    ks = list(range(n + 1))
    cnt = [sum(1 for x in an["cells"] if x["n"] == n and x["k"] == k) for k in ks]
    for k, v in zip(ks, cnt):
        mixed = 0 < k < n
        ax.bar(k, v, 0.7, color=S.OKABE_ITO[1] if mixed else "#BBBBBB", hatch="////" if mixed else "",
               edgecolor="black", lw=0.4)
        ax.text(k, v + 0.5, str(v), ha="center", va="bottom", fontsize=6)
    ax.set_xticks(ks)
    ax.set_ylim(0, max(cnt + [1]) * 1.18)
    ax.tick_params(top=False)
    kap = c.get("fleiss_kappa")
    q = c.get("cochran_q_reps")
    ttl = (f"Fleiss κ = {kap:.2f}" if kap is not None else "κ: needs ≥ 2 repetitions") + \
          (f"; Cochran Q p = {q['p']:.2g}" if q else "")
    ax.set_title(ttl, fontsize=7)
    S.label(ax, f"Repetitions in which the technique achieved its effect (of {n})", "Cells")
    S.panel(ax, "a")
    ax = axs[1]
    fl = c["vs_single"]["list"]
    specs = sorted({x["spec"] for x in an["cells"] if x["spec"] != "none"} | {"none"},
                   key=lambda s: (s != "none", spec_name(s)[0], s))
    sig = [sum(1 for f in fl if f["spec"] == s and f["outside_ci"]) for s in specs]
    oth = [sum(1 for f in fl if f["spec"] == s and not f["outside_ci"]) for s in specs]
    y = np.arange(len(specs))
    ax.barh(y, sig, 0.6, color=S.OKABE_ITO[0], edgecolor="black", lw=0.4, label="Old value outside Wilson CI")
    ax.barh(y, oth, 0.6, left=sig, color="white", hatch="////", edgecolor="black", lw=0.4,
            label="Majority changed (inside CI, tie or n < 3)")
    ax.set_yticks(y, specs, fontsize=6)
    ax.invert_yaxis()
    ax.set_xlim(0, max([a + b for a, b in zip(sig, oth)] + [1]) + 1)
    ax.xaxis.get_major_locator().set_params(integer=True)
    ax.tick_params(right=False)
    ax.legend(fontsize=6, loc="lower right")
    ax.set_title(f"{c['vs_single']['flips']} of {c['vs_single']['compared']} cells differ from the single run",
                 fontsize=7)
    S.label(ax, "Cells whose outcome differs from the single-repetition matrix", "")
    S.panel(ax, "b")
    return fig


BINS = [0.0, 0.05, 0.2, 0.4, 0.6, 0.8, 0.95, 1.0001]


def fig_noisy_or(an, S, plt, A):
    no = an["noisy_or"]
    G = no["groups"]
    if not G:
        return None
    fig, axs = S.figure("double", 0.40, 1, 2, gridspec_kw={"width_ratios": [1, 1.25]})
    for a_ in axs:
        a_.set_axisbelow(True)
    # (a) calibration of the independent-blocking prediction, steps binned by predicted probability
    ax = axs[0]
    ax.plot([0, 1], [0, 1], color="black", lw=0.6, ls=":", marker="")
    lab = {0: "No mechanism", 1: "One mechanism", 2: "≥ 2 mechanisms"}
    for cls, off in ((0, -0.012), (1, 0.0), (2, 0.012)):
        g = [x for x in G if min(x["n_active"], 2) == cls]
        xs, ys, lo, hi, ns = [], [], [], [], []
        for a, b in zip(BINS[:-1], BINS[1:]):
            gb = [x for x in g if a <= x["pred"] < b]
            n = sum(x["n"] for x in gb)
            if not n:
                continue
            w = wilson(sum(x["k"] for x in gb), n)
            xs.append(sum(x["pred"] * x["n"] for x in gb) / n + off)
            ys.append(w["p"]); lo.append(w["p"] - w["lo"]); hi.append(w["hi"] - w["p"]); ns.append(n)
        if not xs:
            continue
        st = S.series(cls)
        ax.errorbar(xs, ys, yerr=[lo, hi], color=st["color"], marker=st["marker"], ls="none",
                    markerfacecolor=st["markerfacecolor"], ms=3.5, elinewidth=0.5, capsize=1.5, label=lab[cls])
        for x, y, n in zip(xs, ys, ns):
            ax.annotate(f"{n}", (x, y), xytext=(4, 2), textcoords="offset points", fontsize=5, color=st["color"])
    ax.set_xlim(-0.05, 1.05)
    ax.set_ylim(-0.05, 1.1)
    ax.legend(fontsize=6, loc="upper left")
    S.label(ax, "Predicted P(achieve), independent blocking", "Observed P(achieve), closed loop")
    t = no["by_n_active"].get(">=2")
    ttl = f"{no['steps']} attack steps in {no['runs']} runs (numbers: steps)"
    if t and t.get("O") is not None:
        ttl += f"\n≥ 2 mechanisms in force at first contact: observed {t['O']}, expected {t['E']:.1f}"
    sa = (no.get("sensitivity_any_during") or {}).get("by_n_active", {}).get(">=2")
    if sa and sa.get("O") is not None:
        ttl += f"\n(counting mechanisms applied later in the step: observed {sa['O']}, expected {sa['E']:.1f})"
    ax.set_title(ttl, fontsize=6.5)
    S.panel(ax, "a")
    # (b) the combinations that deviate most (flagged first), observed with Wilson CI against the prediction
    ax = axs[1]
    comb = [x for x in G if x["n_active"] >= 2]
    comb.sort(key=lambda x: (x["p_holm"] if x["p_holm"] is not None else 1, -abs(x["obs"] - x["pred"])))
    comb = comb[:12][::-1]
    if comb:
        y = np.arange(len(comb))
        ax.scatter([x["pred"] for x in comb], y, marker="|", s=60, color="black", label="Predicted (noisy-OR)",
                   zorder=4)
        st = S.series(2)
        ax.errorbar([x["obs"] for x in comb], y, xerr=[[x["obs"] - x["obs_lo"] for x in comb],
                                                       [x["obs_hi"] - x["obs"] for x in comb]],
                    color=st["color"], marker=st["marker"], ls="none", ms=3.5, elinewidth=0.5, capsize=1.5,
                    label="Observed, 95 % CI")
        for yi, x in zip(y, comb):
            if x["p_holm"] is not None and x["p_holm"] < 0.05:
                ax.text(1.06, yi, A.p_stars(x["p_holm"]), va="center", ha="left", fontsize=6)
        ax.set_yticks(y, [f"{SHORT.get(x['tech'], x['tech'])} · {x['n_active']} mech. ({x['k']}/{x['n']})"
                          for x in comb], fontsize=5.5)
        ax.set_xlim(-0.05, 1.15)
        ax.tick_params(right=False)
        ax.legend(fontsize=5.5, loc="lower right", frameon=True, framealpha=0.95, edgecolor="none")
    nf = len(no["flagged"])
    ax.set_title(f"{no['combo_groups']} combinations; {nf} differ (exact binomial, Holm 0.05)"
                 + (f"\n{_tag(an)} (effect matrix)" if _tag(an) else ""), fontsize=6.5)
    S.label(ax, "P(achieve)", "")
    S.panel(ax, "b")
    return fig


def fig_strength(an, S, plt, A):
    st = an["strength"]
    if not st["measured"] and not st["model"]:
        return None
    fig, axs = S.figure("double", 0.36, 1, 2)
    for a_ in axs:
        a_.set_axisbelow(True)
    ax = axs[0]
    for m, d in st["measured"].items():
        x = np.array(d["levels"])
        ends = []
        for t, v in sorted(d["per_tech"].items()):
            if max(v) <= 0:
                continue
            ax.plot(x, v, color="#AAAAAA", lw=0.6, marker="", ls="-")
            ends.append([v[-1], SHORT.get(t, t)])
        ends.sort()
        for i in range(1, len(ends)):              # keep end labels at least 0.06 apart
            ends[i][0] = max(ends[i][0], ends[i - 1][0] + 0.06)
        for yv, name in ends:
            ax.text(x[-1] + 0.02, yv, name, fontsize=5, va="center", color="#555555")
        ax.plot(x, d["mean"], **S.series(0), label=f"{m}: mean over techniques")
        idx = A.mark_inflections(ax, x, d["mean"], method="knee")
        for i in idx:
            ax.annotate(f"knee l = {x[i]:.2f}", (x[i], d["mean"][i]), xytext=(0, 7), textcoords="offset points",
                        ha="center", fontsize=6)
    ax.set_xticks([0, 0.5, 0.75, 1.0])
    ax.set_ylim(-0.05, 1.1)
    ax.set_xlim(-0.03, 1.15)
    ax.legend(fontsize=6, loc="upper left")
    ax.set_title("Measured", fontsize=7)
    S.label(ax, "Intensity l (0 = off)", "Stop probability S")
    S.panel(ax, "a")
    ax = axs[1]
    h = st.get("h")
    for i, (m, d) in enumerate(sorted(st["model"].items())):
        x = np.array(d["levels"])
        kw = S.series(i + 1)
        ax.plot(x, d["median_h"], color=kw["color"], ls=kw["linestyle"], marker="", label=m)
        ax.plot(x[1:], d["median_h"][1:], color=kw["color"], marker=kw["marker"], ls="none",
                markerfacecolor=kw["markerfacecolor"], markevery=5)
        A.mark_inflections(ax, x[1:], d["median_h"][1:], method="knee")
    ax.set_xticks([0, 0.5, 0.75, 1.0])
    ax.set_ylim(-0.05, 1.1)
    ax.legend(fontsize=5.5, loc="upper left", ncol=2)
    ax.set_title(f"Moving mechanisms, model with measured h = {h['median_s']:.0f} s (n = {h['n']})" if h else
                 "Moving mechanisms: h not measured", fontsize=7)
    S.label(ax, "Intensity l (0 = off; period T = 220 - 200 l s)", "Stop probability S (model)")
    S.panel(ax, "b")
    return fig


def fig_pareto(an, S, plt):
    P = an["pareto"]
    pts = [p for p in P["points"] if p["cost"]]
    if not pts:
        return None
    fig, axs = S.figure("double", 0.62, 2, 2)
    order = sorted({p["mech"] for p in pts})
    mk = ["o", "s", "^", "D", "v", "P", "X", "h", "<", ">"]
    sty = {m: (S.OKABE_ITO[i % 7], mk[i % len(mk)]) for i, m in enumerate(order)}
    for ax, k, L in zip(axs.flat, RESOURCES, "abcd"):
        ax.set_axisbelow(True)
        fr = P["front"][k]
        for p in pts:
            col, mrk = sty[p["mech"]]
            on = p["spec"] in fr
            ax.errorbar(p["cost"][k], p["S_mean"], yerr=[[p["S_mean"] - p["S_lo"]], [p["S_hi"] - p["S_mean"]]],
                        color=col, marker=mrk, ls="none", ms=4 if on else 3,
                        markerfacecolor=col if on else "white", elinewidth=0.4, capsize=1.2)
        xs = [next(p["cost"][k] for p in pts if p["spec"] == s) for s in fr]
        ys = [next(p["S_mean"] for p in pts if p["spec"] == s) for s in fr]
        ax.step([0] + xs, [0] + ys, where="post", color="black", lw=0.6, ls="--", marker="")
        for s, x, y in zip(fr, xs, ys):
            ax.annotate(s, (x, y), xytext=(3, 3), textcoords="offset points", fontsize=5)
        if max(p["cost"][k] for p in pts) <= 0:
            ax.set_xlim(-0.05, 1.0)
            ax.text(0.5, 0.5, "no mechanism adds measurable use", transform=ax.transAxes, ha="center",
                    fontsize=6, color="#555555")
        ax.set_ylim(-0.05, 1.1)
        S.label(ax, RES_LABEL[k], "Mean stop probability S")
        S.panel(ax, L)
    handles = [plt.Line2D([], [], color=sty[m][0], marker=sty[m][1], ls="none", ms=4) for m in order]
    fig.legend(handles, order, loc="outside lower center", ncol=min(5, len(order)), fontsize=6)
    t = _tag(an)
    if t:
        fig.suptitle(t, fontsize=7)
    return fig


def render_all(an, out: Path, screen=False):
    """write every figure (600 dpi PNG + PDF, or 150 dpi PNG for the live page); returns stems"""
    from tifs.plotting import annotate as A
    from tifs.plotting import style as S
    S.use(screen=screen)
    import matplotlib.pyplot as plt
    made = {}
    for name, fn in (("eff_cells", lambda: fig_cells(an, S, plt)),
                     ("eff_consistency", lambda: fig_consistency(an, S, plt)),
                     ("eff_noisy_or", lambda: fig_noisy_or(an, S, plt, A)),
                     ("eff_strength", lambda: fig_strength(an, S, plt, A)),
                     ("eff_pareto", lambda: fig_pareto(an, S, plt))):
        try:
            fig = fn()
        except Exception as e:  # noqa: BLE001
            print("figure failed", name, repr(e), flush=True)
            continue
        if fig is None:
            continue
        stem = out / (f"screen/{name}" if screen else name)
        S.save(fig, stem, formats=("png",) if screen else ("png", "pdf"), dpi=150 if screen else 600)
        made[name] = str(stem)
    return made


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--effect", default=str(R5))
    ap.add_argument("--old", default=str(EFFECT_MATRIX))
    ap.add_argument("--runs", default=str(CLOSED_LOOP_DIR))
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--no-figures", action="store_true")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    an = analyze(Path(a.effect), Path(a.old), Path(a.runs))
    if not an or "cells" not in an:
        print(json.dumps({"state": (an or {}).get("state"), "note": "no complete repetition yet"}))
        return
    st = an["state"]
    tag = "final" if st["status"] == "final" else f"interim_r{st['reps_complete']}"
    txt = json.dumps(an, indent=1, default=str)
    (out / "effect_analysis.json").write_text(txt)
    (out / f"effect_analysis_{tag}.json").write_text(txt)          # one snapshot per interim stage
    if not a.no_figures:
        render_all(an, out)
        render_all(an, out, screen=True)
    c, no = an["consistency"], an["noisy_or"]
    print(json.dumps({"state": st, "summary": an["summary"],
                      "consistency": {k: c[k] for k in ("mixed", "fleiss_kappa", "cochran_q_reps")} |
                      {"flips": c["vs_single"]["flips"], "flips_outside_ci": c["vs_single"]["flips_outside_ci"]},
                      "noisy_or": {"steps": no["steps"], "by_n_active": no["by_n_active"],
                                   "flagged": len(no["flagged"])},
                      "pareto_front": an["pareto"]["front"]}, default=str))


if __name__ == "__main__":
    main()
