#!/usr/bin/env python3
"""Independent audit of the §40 / §42 simulator verdicts (§20 rule), from the per-episode files.

    audit_s42.py TOOL_JSON EPISODES_DIR --out AUDIT_JSON [--n-boot 5000] [--seed 0]

Written without reading tools/s40_verdict.py, s42_verdict.py or rate_decision.py.  TOOL_JSON is the verdict JSON
(res["arms"][arm] per arm, as s40_verdict writes it); a §42 wrapper may add a top-level condition map: every dict
in TOOL_JSON (depth <= 4) that has an "arms" map of arm blocks with "comparisons" is audited as one condition.

Per arm the audit reads
  * the episodes file (arm block "episodes", else EPISODES_DIR/<condition>/<arm>.json, else EPISODES_DIR/<arm>.json):
    ppo and constant_ms (the multi-start constant winner) with R_ep, breach_ep, run_ep, type_ep, feasible_all;
    scenario_of_run.  A block named myopic / myopic_rate / no_mtd with R_ep is used when present;
  * otherwise the merged PR 4 report (arm block "report") for myopic (baselines["myopic_rate_f<budget>"]
    ["myopic_rate"]) and no_mtd (baselines["no_mtd"]) per-episode vectors.

Rule (§20, EVAL_CRITERIA EC:696-710; §40 EC:2108-2110; §42 EC:2164), recomputed:
  dR = mean(R_ppo - R_base) over the held-out episodes (paired, common random numbers, same episode order);
  trajectory-cluster bootstrap (clusters = run_ep; resample runs, ratio of summed differences to summed episode
  counts; PR 4 mtd/multi_mtd_ppo.py:1311-1320, 1323-1339): 95 % CI (2.5/97.5), 97.5 % CI (1.25/98.75), two-sided
  p = min(1, 2 min(P*(<=0), P*(>=0))); Holm step-down over the two primary comparisons (constant_rate, myopic_rate;
  :1342-1349).  Claim per comparison iff p_holm < 0.05 and 97.5 % lower bound > 0, dR >= 0.01, breach-difference
  95 % cluster upper bound <= +0.02, and both policies feasible; the arm claims iff both comparisons do.
  Label per comparison: win (claim), lose (95 % cluster upper bound of dR < 0), else not_confirmed.
  Secondary: member breach difference, flow-cluster bootstrap (flows = scenario_of_run, 5000, seed 2026).
  Informative runs (docs/lab_notebook/2026-12-27_s40_verdict.md:18, EC:2199): held-out runs in which any policy
  (PPO, constant winner, myopic, no_mtd) has an episode with R < 1; also the runs in which the per-episode R
  vectors of the policies are not all identical (where the comparison can move).  Max gain = 1 - mean R(no_mtd).
  CTI - noCTI: paired PPO(arm) - PPO(arm_noCTI) of the same condition, cluster bootstrap.

Tolerances: dR, breach difference, means: 1e-9.  Bootstrap CIs 0.01 and p 0.02 (an independent RNG stream; with the
same default_rng(seed) / integers((B, K)) convention the values coincide exactly).  Exit 0 on PASS, 1 on FAIL.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time

import numpy as np

TOL_POINT = 1e-9
TOL_CI = 0.01
TOL_P = 0.02
MIN_DIFF = 0.01
NI_MARGIN = 0.02
PRIMARY = ("constant_rate", "myopic_rate")


# ------------------------------------------------------------------------------------------------- statistics
def cluster_boot(d, clusters, n_boot, seed):
    d = np.asarray(d, dtype=float)
    cl = np.asarray(clusters)
    keys = sorted(set(cl.tolist()))
    s = np.array([d[cl == k].sum() for k in keys])
    c = np.array([(cl == k).sum() for k in keys], dtype=float)
    rng = np.random.default_rng(seed)
    pick = rng.integers(0, len(keys), (n_boot, len(keys)))
    bs = s[pick].sum(1) / c[pick].sum(1)
    return {"n": int(d.size), "n_clusters": len(keys), "mean": float(d.mean()),
            "ci95": [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))],
            "ci975": [float(np.percentile(bs, 1.25)), float(np.percentile(bs, 98.75))],
            "p": float(min(1.0, 2 * min((bs <= 0).mean(), (bs >= 0).mean())))}


def holm(ps):
    order = sorted(ps, key=ps.get)
    adj, run = {}, 0.0
    for i, k in enumerate(order):
        run = max(run, min(1.0, (len(order) - i) * ps[k]))
        adj[k] = run
    return adj


# ------------------------------------------------------------------------------------------------- inputs
def ep_block(o):
    return isinstance(o, dict) and isinstance(o.get("R_ep"), list) and isinstance(o.get("run_ep"), list)


def find_named(d, names):
    for n in names:
        if ep_block(d.get(n)):
            return d[n]
        if isinstance(d.get(n), dict):
            for v in d[n].values():
                if ep_block(v):
                    return v
    return None


def report_baseline(report, prefix):
    b = report.get("baselines") or {}
    for k in sorted(b):
        if k == prefix or k.startswith(prefix):
            v = b[k]
            if ep_block(v):
                return k, v
            if isinstance(v, dict):
                for kk, vv in v.items():
                    if ep_block(vv):
                        return "%s/%s" % (k, kk), vv
    return None, None


def find_conditions(tool, depth=0, path=()):
    out = []
    if not isinstance(tool, dict) or depth > 4:
        return out
    arms = tool.get("arms")
    if isinstance(arms, dict) and any(isinstance(v, dict) and "comparisons" in v for v in arms.values()):
        out.append(("/".join(path), tool))
    for k, v in tool.items():
        if k == "arms":
            continue
        if isinstance(v, dict):
            out += find_conditions(v, depth + 1, path + (str(k),))
    return out


def load_json(p):
    with open(p) as f:
        return json.load(f)


# ------------------------------------------------------------------------------------------------- compare
def add(items, name, tool, audit, tol, required=True):
    if isinstance(audit, bool) or isinstance(tool, bool):
        ok = None if tool is None else (bool(tool) == bool(audit))
        items.append({"quantity": name, "tool_value": tool, "audit_value": audit, "abs_diff": None, "tol": None,
                      "pass": ok, "required": required})
        return
    if tool is None or audit is None:
        items.append({"quantity": name, "tool_value": tool, "audit_value": audit, "abs_diff": None, "tol": tol,
                      "pass": None, "required": required})
        return
    d = abs(float(tool) - float(audit))
    items.append({"quantity": name, "tool_value": tool, "audit_value": audit, "abs_diff": d, "tol": tol,
                  "pass": bool(d <= tol), "required": required})


def add_pair(items, name, tool, audit, tol, required=True):
    t = tool if isinstance(tool, list) and len(tool) == 2 else [None, None]
    add(items, name + "_lo", t[0], audit[0], tol, required)
    add(items, name + "_hi", t[1], audit[1], tol, required)


def audit_arm(cond, arm, blk, episodes_dir, n_boot, seed, items, integ, ppo_cache):
    tag = ("%s:" % cond if cond else "") + arm
    p = blk.get("episodes")
    cands = [p] if p else []
    cands += [os.path.join(episodes_dir, cond, arm + ".json"), os.path.join(episodes_dir, arm + ".json")]
    ep_path = next((c for c in cands if c and os.path.exists(c)), None)
    if ep_path is None:
        integ.append({"kind": "episodes_file_missing", "arm": tag, "tried": cands, "severity": "error"})
        return None
    ep = load_json(ep_path)
    ppo = ep.get("ppo") if ep_block(ep.get("ppo")) else None
    const = find_named(ep, ["constant_ms", "constant_multistart", "constant"])
    if ppo is None or const is None:
        integ.append({"kind": "episodes_without_ppo_or_constant", "arm": tag, "severity": "error"})
        return None
    myo = find_named(ep, ["myopic", "myopic_rate"])
    nom = find_named(ep, ["no_mtd"])
    myo_src, nom_src = ("episodes", "episodes")
    rep = None
    rp = blk.get("report") or ep.get("report")
    if (myo is None or nom is None) and rp and os.path.exists(rp):
        rep = load_json(rp)
        if myo is None:
            k, myo = report_baseline(rep, "myopic_rate")
            myo_src = "report:%s" % k
        if nom is None:
            k, nom = report_baseline(rep, "no_mtd")
            nom_src = "report:%s" % k
    if myo is None:
        integ.append({"kind": "myopic_per_episode_missing", "arm": tag, "severity": "error"})
    runs = list(ppo["run_ep"])
    n = len(runs)
    for nm, b in (("constant", const), ("myopic", myo), ("no_mtd", nom)):
        if b is None:
            continue
        if list(b["run_ep"]) != runs:
            integ.append({"kind": "episode_order_differs_from_ppo", "arm": tag, "policy": nm, "severity": "error"})
        if b.get("type_ep") and ppo.get("type_ep") and list(b["type_ep"]) != list(ppo["type_ep"]):
            integ.append({"kind": "episode_types_differ_from_ppo", "arm": tag, "policy": nm, "severity": "error"})
        if len(b["R_ep"]) != n or len(b.get("breach_ep") or []) != n:
            integ.append({"kind": "episode_vector_length", "arm": tag, "policy": nm, "severity": "error"})
    if len(ppo.get("breach_ep") or []) != n:
        integ.append({"kind": "episode_vector_length", "arm": tag, "policy": "ppo", "severity": "error"})
    for nm, b in (("ppo", ppo), ("constant", const), ("myopic", myo), ("no_mtd", nom)):
        if b is None:
            continue
        for key in ("R", "breach"):
            if key in b and b.get(key + "_ep") is not None:
                if abs(float(np.mean(b[key + "_ep"])) - float(b[key])) > 1e-12:
                    integ.append({"kind": "stored_mean_differs_from_episodes", "arm": tag, "policy": nm,
                                  "what": key, "severity": "error"})
    Rp, Bp = np.asarray(ppo["R_ep"], float), np.asarray(ppo["breach_ep"], float)
    ppo_cache[(cond, arm)] = (runs, Rp, Bp)
    pol = blk.get("policies") or {}
    add(items, tag + ".policies.ppo.R", (pol.get("ppo") or {}).get("R"), float(Rp.mean()), TOL_POINT)
    add(items, tag + ".policies.ppo.breach", (pol.get("ppo") or {}).get("breach"), float(Bp.mean()), TOL_POINT)
    for nm, b in (("constant_multistart", const), ("myopic", myo), ("no_mtd", nom)):
        if b is not None:
            add(items, tag + ".policies.%s.R" % nm, (pol.get(nm) or {}).get("R"), float(np.mean(b["R_ep"])),
                TOL_POINT)
            add(items, tag + ".policies.%s.breach" % nm, (pol.get(nm) or {}).get("breach"),
                float(np.mean(b["breach_ep"])), TOL_POINT)
    feas_ppo = bool(ppo.get("feasible_all"))
    feas = {"constant_rate": bool(const.get("feasible_all")),
            "myopic_rate": bool((myo or {}).get("feasible_all")) if myo is not None else None}
    if myo is not None and "feasible_all" not in myo and rep is not None:
        k, _ = report_baseline(rep, "myopic_rate")
        top = (rep.get("baselines") or {}).get((k or "").split("/")[0]) or {}
        feas["myopic_rate"] = bool(top.get("feasible_all")) if "feasible_all" in top else None

    base = {"constant_rate": const, "myopic_rate": myo}
    comps, ps = {}, {}
    for c in PRIMARY:
        b = base[c]
        if b is None:
            continue
        dR = Rp - np.asarray(b["R_ep"], float)
        dB = Bp - np.asarray(b["breach_ep"], float)
        r = cluster_boot(dR, runs, n_boot, seed)
        rb = cluster_boot(dB, runs, n_boot, seed)
        comps[c] = {"ppo_R": float(Rp.mean()), "baseline_R": float(np.mean(b["R_ep"])), "R_diff": r["mean"],
                    "R_ci95_cluster": r["ci95"], "R_ci975_cluster": r["ci975"], "p_cluster": r["p"],
                    "breach_diff": rb["mean"], "breach_ci95_cluster": rb["ci95"], "n_clusters": r["n_clusters"]}
        ps[c] = r["p"]
    adj = holm(ps) if ps else {}
    for c, v in comps.items():
        v["p_holm"] = adj[c]
        v["checks"] = {"holm_and_lower_bound": bool(adj[c] < 0.05 and v["R_ci975_cluster"][0] > 0),
                       "min_diff": bool(v["R_diff"] >= MIN_DIFF),
                       "breach_non_inferior": bool(v["breach_ci95_cluster"][1] <= NI_MARGIN),
                       "ppo_feasible": feas_ppo, "baseline_feasible": feas[c]}
        v["checks"]["feasible"] = bool(feas_ppo and feas[c])
        v["ppo_better"] = bool(all(v["checks"][k] for k in ("holm_and_lower_bound", "min_diff",
                                                             "breach_non_inferior", "feasible")))
        v["label"] = "win" if v["ppo_better"] else ("lose" if v["R_ci95_cluster"][1] < 0 else "not_confirmed")
    claim = bool(len(comps) == 2 and all(v["ppo_better"] for v in comps.values()))

    # secondary: member breach difference, flow-cluster bootstrap
    sor = ep.get("scenario_of_run") or {}
    types = list(ppo.get("type_ep") or [])
    for c, v in comps.items():
        b = base[c]
        mem = [i for i, t in enumerate(types) if str(t).startswith("member")]
        if not mem:
            continue
        d = Bp[mem] - np.asarray(b["breach_ep"], float)[mem]
        flows = [sor.get(runs[i], runs[i]) for i in mem]
        missing = sum(1 for i in mem if runs[i] not in sor)
        if missing:
            integ.append({"kind": "member_runs_without_scenario", "arm": tag, "n": missing, "severity": "warning"})
        fb = cluster_boot(d, flows, 5000, 2026)
        v["member_breach_diff"] = {"n_episodes": len(mem), "n_flows": fb["n_clusters"], "mean_diff": fb["mean"],
                                   "ci95_flow": fb["ci95"], "ppo_member_breach": float(Bp[mem].mean()),
                                   "baseline_member_breach": float(np.asarray(b["breach_ep"], float)[mem].mean())}

    # informative runs and the maximum gain
    pols = {"ppo": ppo, "constant": const, "myopic": myo, "no_mtd": nom}
    uniq = sorted(set(runs))
    idx = {r: [i for i, x in enumerate(runs) if x == r] for r in uniq}
    informative, movable = [], []
    for r in uniq:
        ii = idx[r]
        if any(b is not None and any(float(b["R_ep"][i]) != 1.0 for i in ii) for b in pols.values()):
            informative.append(r)
        vecs = [tuple(float(b["R_ep"][i]) for i in ii) for b in pols.values() if b is not None]
        if len(set(vecs)) > 1:
            movable.append(r)
    max_gain = (1.0 - float(np.mean(nom["R_ep"]))) if nom is not None else None
    tinfo = {"heldout_runs": len(uniq), "heldout_episodes": n, "informative_runs": informative,
             "n_informative": len(informative), "runs_where_policies_differ": movable,
             "n_runs_where_policies_differ": len(movable), "max_gain_vs_no_mtd": max_gain,
             "sources": {"myopic": myo_src, "no_mtd": nom_src, "episodes": ep_path}}

    # compare
    add(items, tag + ".heldout_episodes", blk.get("heldout_episodes"), n, 0)
    hb = blk.get("heldout_runs_by_type")
    if isinstance(hb, dict):
        add(items, tag + ".heldout_runs", sum(hb.values()), len(uniq), 0)
    tc = blk.get("comparisons") or {}
    for c, v in comps.items():
        t = tc.get(c) or {}
        q = tag + "." + c
        for k in ("ppo_R", "baseline_R", "R_diff", "breach_diff"):
            add(items, q + "." + k, t.get(k), v[k], TOL_POINT)
        add_pair(items, q + ".R_ci95_cluster", t.get("R_ci95_cluster"), v["R_ci95_cluster"], TOL_CI)
        add_pair(items, q + ".R_ci975_cluster", t.get("R_ci975_cluster"), v["R_ci975_cluster"], TOL_CI)
        add_pair(items, q + ".breach_ci95_cluster", t.get("breach_ci95_cluster"), v["breach_ci95_cluster"], TOL_CI)
        add(items, q + ".p_cluster", t.get("p_cluster"), v["p_cluster"], TOL_P)
        add(items, q + ".p_holm", t.get("p_holm"), v["p_holm"], TOL_P)
        for k, x in v["checks"].items():
            add(items, q + ".checks." + k, (t.get("checks") or {}).get(k), x, 0)
        add(items, q + ".ppo_better", t.get("ppo_better"), v["ppo_better"], 0)
        for lk in ("outcome", "result", "label_outcome", "verdict_label"):
            if lk in t:
                tl = str(t[lk]).lower()
                norm = "win" if tl in ("win", "wins", "이김", "ppo wins") else (
                    "lose" if tl in ("lose", "loses", "짐", "ppo loses") else "not_confirmed")
                add(items, q + "." + lk, norm, v["label"], 0, required=False)
        mb = t.get("member_breach_diff") or {}
        if "member_breach_diff" in v:
            add(items, q + ".member_breach_diff.mean_diff", mb.get("mean_diff"), v["member_breach_diff"]["mean_diff"],
                TOL_POINT, required=False)
            add(items, q + ".member_breach_diff.n_episodes", mb.get("n_episodes"),
                v["member_breach_diff"]["n_episodes"], 0, required=False)
            add_pair(items, q + ".member_breach_diff.ci95_flow", mb.get("ci95_flow"),
                     v["member_breach_diff"]["ci95_flow"], TOL_CI, required=False)
    add(items, tag + ".claim", blk.get("claim"), claim, 0)
    if isinstance(blk.get("verdict"), str):
        add(items, tag + ".verdict_confirmed", blk["verdict"].strip().lower() == "confirmed", claim, 0)
    for k in ("n_informative", "informative_runs", "n_informative_runs"):
        if isinstance(blk.get(k), (int, list)):
            tv = blk[k] if isinstance(blk[k], int) else len(blk[k])
            add(items, tag + ".n_informative", tv, len(informative), 0, required=False)
    if "max_gain" in blk or "max_gain_vs_no_mtd" in blk:
        add(items, tag + ".max_gain", blk.get("max_gain", blk.get("max_gain_vs_no_mtd")), max_gain, TOL_POINT,
            required=False)
    return {"comparisons": comps, "claim": claim, "label": "win" if claim else (
        "lose" if comps and all(v["label"] == "lose" for v in comps.values()) else "not_confirmed"),
        "power": tinfo, "feasible": {"ppo": feas_ppo, **feas}}


def find_cti_diff(blk):
    for k in ("cti_minus_nocti", "cti_vs_nocti", "cti_nocti", "cti_diff"):
        if isinstance(blk.get(k), dict):
            return blk[k]
    return None


def audit(tool_json, episodes_dir, n_boot=5000, seed=0):
    t0 = time.time()
    tool = load_json(tool_json)
    conds = find_conditions(tool)
    items, integ, out = [], [], {}
    if not conds:
        integ.append({"kind": "no_arms_block_in_tool_json", "severity": "error"})
    cache = {}
    for cond, res in conds:
        out[cond or "_"] = {}
        for arm, blk in res["arms"].items():
            if not isinstance(blk, dict) or "comparisons" not in blk:
                continue
            r = audit_arm(cond, arm, blk, episodes_dir, n_boot, seed, items, integ, cache)
            if r is not None:
                out[cond or "_"][arm] = r
        # CTI - noCTI (same condition)
        for (c, arm), (runs, Rp, Bp) in list(cache.items()):
            if c != cond or arm.endswith("_noCTI") or (c, arm + "_noCTI") not in cache:
                continue
            runs2, Rq, Bq = cache[(c, arm + "_noCTI")]
            tag = ("%s:" % cond if cond else "") + arm
            if runs2 != runs:
                integ.append({"kind": "cti_nocti_episode_order_differs", "arm": tag, "severity": "error"})
                continue
            r = cluster_boot(Rp - Rq, runs, n_boot, seed)
            b = cluster_boot(Bp - Bq, runs, n_boot, seed)
            d = {"R_diff": r["mean"], "R_ci95_cluster": r["ci95"], "p_cluster": r["p"], "breach_diff": b["mean"],
                 "breach_ci95_cluster": b["ci95"], "R_cti": float(Rp.mean()), "R_nocti": float(Rq.mean())}
            out[cond or "_"][arm]["cti_minus_nocti"] = d
            t = find_cti_diff(res["arms"][arm]) or find_cti_diff(res) or {}
            if t:
                add(items, tag + ".cti_minus_nocti.R_diff", t.get("R_diff", t.get("mean_diff")), d["R_diff"],
                    TOL_POINT, required=False)
                add_pair(items, tag + ".cti_minus_nocti.R_ci95_cluster", t.get("R_ci95_cluster", t.get("ci95")),
                         d["R_ci95_cluster"], TOL_CI, required=False)
            else:
                # the §40 verdict has no explicit CTI - noCTI block: check the two PPO means it reports
                add(items, tag + ".cti_minus_nocti.from_policies",
                    ((res["arms"][arm].get("policies") or {}).get("ppo") or {}).get("R", np.nan) -
                    ((res["arms"].get(arm + "_noCTI", {}).get("policies") or {}).get("ppo") or {}).get("R", np.nan),
                    d["R_diff"], TOL_POINT, required=False)
    compared = [x for x in items if x["pass"] is not None]
    req_missing = [x["quantity"] for x in items if x["required"] and x["pass"] is None]
    errors = [x for x in integ if x.get("severity") == "error"]
    ok = bool(conds) and all(x["pass"] for x in compared) and not req_missing and not errors
    return {"audit": "independent re-implementation of the §20 rule verdict (tools/audit_s42.py)",
            "tool_json": os.path.abspath(tool_json), "episodes_dir": os.path.abspath(episodes_dir),
            "conditions": [c or "_" for c, _ in conds],
            "settings": {"n_boot": n_boot, "seed": seed, "min_diff": MIN_DIFF, "ni_margin": NI_MARGIN,
                         "tolerances": {"point": TOL_POINT, "ci": TOL_CI, "p": TOL_P}},
            "comparisons": items, "n_compared": len(compared),
            "n_failed": sum(1 for x in compared if not x["pass"]),
            "not_compared": [x["quantity"] for x in items if x["pass"] is None],
            "required_not_found": req_missing,
            "integrity": {"errors": errors, "warnings": [x for x in integ if x.get("severity") != "error"]},
            "audit_values": out, "runtime_s": round(time.time() - t0, 2),
            "overall": "PASS" if ok else "FAIL"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tool_json")
    ap.add_argument("episodes_dir")
    ap.add_argument("--out", required=True)
    ap.add_argument("--n-boot", type=int, default=5000)
    ap.add_argument("--seed", type=int, default=0)
    x = ap.parse_args(argv)
    rep = audit(x.tool_json, x.episodes_dir, x.n_boot, x.seed)
    os.makedirs(os.path.dirname(os.path.abspath(x.out)), exist_ok=True)
    with open(x.out, "w") as f:
        json.dump(rep, f, indent=1, default=float)
    print("%s  conditions %d, compared %d, failed %d, required missing %d, integrity errors %d (%.2f s) -> %s" % (
        rep["overall"], len(rep["conditions"]), rep["n_compared"], rep["n_failed"], len(rep["required_not_found"]),
        len(rep["integrity"]["errors"]), rep["runtime_s"], x.out))
    for c in rep["comparisons"]:
        if c["pass"] is False:
            print("  FAIL %-70s tool %r audit %r" % (c["quantity"], c["tool_value"], c["audit_value"]))
    for e in rep["integrity"]["errors"][:20]:
        print("  ERROR", json.dumps(e, default=str)[:200])
    return 0 if rep["overall"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
