#!/usr/bin/env python3
"""
Statistics of a cross-fitted PPO grid (EVAL_CRITERIA §1-§3, §11): per cell (standing x budget x attacker level),
pooled over the 5 folds (each measured run is held out in exactly one fold, so pooling uses every run once).

Arms: no MTD, best budget-feasible static, best budget-feasible threshold rule (CTI reports only), PPO without CTI
(--obs-mask cti), CTI + PPO.  The PPO arms are the deployed selected-median seed of each fold; a fold with no
budget-feasible seed on validation has no selected policy and no attacker-level evaluation: such folds are listed
and left out of that arm (comparisons use the folds where both arms exist).

Per arm: breach, trajectory-cluster bootstrap 95 % CI (clusters = measured runs, B = 10 000), episode Wilson CI.
Paired comparisons (A1, A2: same runs, same common-random-number table, episodes aligned and checked):
  CTI+PPO vs best static, CTI+PPO vs threshold, CTI+PPO vs PPO without CTI ->
  difference, cluster bootstrap 95 % CI, exact McNemar p, trajectory-level Wilcoxon signed-rank p (§1.2).
  Decision p (§1.2): replays of one trajectory are not independent, so when the episode test and the trajectory test
  disagree at 0.05 the trajectory result counts.
A3 (each policy against its own best-response scenario): unpaired -> Fisher exact p, unpaired cluster bootstrap CI, and
the trajectory-level Mann-Whitney p with the same decision rule (§1.2 registered it for the paired tests only; for A3
it was added on 2026-12-23, because Fisher treats the ~20 replays of each trajectory as independent).
Seeds: held-out greedy breach (A1) of every seed: median and IQR, feasible-seed share (greedy, held-out) and the
share of seeds feasible on validation (the selection pool), per standing x arm x budget.
Multiplicity: Holm over the main family = member standing, budget 0.5, p = 0 (main condition, §0 and the 15:10
registration), 3 comparisons x {A1, A2, A3} = 9 tests.  Holm was NOT in the registration: it is added here and is
the more conservative reading; it is computed on the decision p.  Every other cell is reported unadjusted as secondary.

usage: ppo_grid_stats.py PPO_DIR OUT_PREFIX      (writes OUT_PREFIX.json and OUT_PREFIX.md)
"""
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy import stats

P, OUT = Path(sys.argv[1]), Path(sys.argv[2])
B_BOOT = 10000
rng = np.random.default_rng(0)


def wilson(k, n, z=1.96):
    if n == 0:
        return [None, None]
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [max(0.0, c - h), min(1.0, c + h)]


def cluster_ci(y, cl):
    y, cl = np.asarray(y, float), np.asarray(cl)
    keys = np.unique(cl)
    idx = [np.flatnonzero(cl == k) for k in keys]
    s = np.array([y[i].sum() for i in idx]); n = np.array([len(i) for i in idx])
    pick = rng.integers(0, len(keys), size=(B_BOOT, len(keys)))
    bs = s[pick].sum(1) / n[pick].sum(1)
    return [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))], len(keys)


def unpaired_cluster_ci(ya, ca, yb, cb):
    def boot(y, cl):
        y, cl = np.asarray(y, float), np.asarray(cl)
        keys = np.unique(cl); idx = [np.flatnonzero(cl == k) for k in keys]
        s = np.array([y[i].sum() for i in idx]); n = np.array([len(i) for i in idx])
        pick = rng.integers(0, len(keys), size=(B_BOOT, len(keys)))
        return s[pick].sum(1) / n[pick].sum(1)
    d = boot(ya, ca) - boot(yb, cb)
    return [float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))]


def mcnemar(a, b):
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    n01, n10 = int((a & ~b).sum()), int((~a & b).sum())
    n = n01 + n10
    p = 1.0 if n == 0 else float(min(1.0, 2 * stats.binom.cdf(min(n01, n10), n, 0.5)))
    return n01, n10, p


def decision_p(p_episode, p_traj, alpha=0.05):
    """EVAL_CRITERIA §1.2: the trajectory-level test wins when the two disagree"""
    return p_episode if (p_episode < alpha) == (p_traj < alpha) else p_traj


def holm(ps):
    order = np.argsort(ps); m = len(ps); adj = [0.0] * m; run = 0.0
    for r, i in enumerate(order):
        run = max(run, min(1.0, (m - r) * ps[i])); adj[i] = run
    return adj


# ---- load
cells = defaultdict(lambda: defaultdict(dict))   # (standing, b, level) -> arm -> fold -> eval
seeds = defaultdict(lambda: {"heldout": [], "feas_heldout": [], "feas_val": [], "folds": 0, "no_selected": []})
for f in sorted(P.glob("main/*/*/p0/b*/f*/multi_mtd_ppo_report.json")):
    standing, arm, _, b, fold = f.parts[-6:-1]
    b = b[1:]
    j = json.loads(f.read_text()); d = j["ppo"][b]
    s = seeds[(standing, arm, b)]
    s["folds"] += 1
    for r in d["seeds"]:
        s["heldout"].append(r["greedy"]["breach"]); s["feas_heldout"].append(bool(r["greedy"]["feasible_all"]))
        s["feas_val"].append(bool((r.get("val_greedy") or r["train_runs_greedy"])["feasible_all"]))
    if not d.get("selected_median"):
        s["no_selected"].append(fold)
        continue
    for lv, pols in d.get("attacker_levels", {}).items():
        c = cells[(standing, b, lv)]
        c["ppo_" + arm][fold] = pols["ppo"]
        if arm == "cti":
            for nm in ("no_mtd", "best_static", "best_threshold"):
                if nm in pols:
                    c[nm][fold] = pols[nm]


def pooled(ev_by_fold, folds):
    y, cl = [], []
    for k in folds:
        e = ev_by_fold[k]
        y += list(e["breach_ep"]); cl += [f"{k}:{r}" for r in e["run_ep"]]
    return np.asarray(y, float), np.asarray(cl)


res = {"cells": {}, "seeds": {}, "main_family": []}
for key in sorted(cells):
    standing, b, lv = key
    c = cells[key]
    out = {"arms": {}, "comparisons": {}}
    for arm, evs in c.items():
        folds = sorted(evs)
        y, cl = pooled(evs, folds)
        ci, ncl = cluster_ci(y, cl)
        out["arms"][arm] = {"breach": float(y.mean()), "n_episodes": int(len(y)), "n_trajectories": ncl,
                            "ci95_cluster": ci, "ci95_wilson": wilson(int(y.sum()), len(y)), "folds": folds,
                            "best_response_scenario": {k: evs[k].get("best_response_scenario") for k in folds}
                            if lv == "A3" else None}
    for ref in ("best_static", "best_threshold", "ppo_nocti"):
        if "ppo_cti" not in c or ref not in c:
            continue
        folds = sorted(set(c["ppo_cti"]) & set(c[ref]))
        if not folds:
            continue
        ya, ca = pooled(c["ppo_cti"], folds); yb, cb = pooled(c[ref], folds)
        cmp = {"folds": folds, "n_episodes": int(len(ya)), "diff": float(ya.mean() - yb.mean())}
        if lv != "A3":
            if list(ca) != list(cb):
                raise SystemExit(f"episodes not aligned: {key} cti vs {ref}")
            n01, n10, p = mcnemar(ya > 0, yb > 0)
            d = ya - yb
            ci, _ = cluster_ci(d, ca)          # mean of the paired differences, resampled by trajectory
            traj = [d[ca == k].mean() for k in np.unique(ca)]
            nz = [t for t in traj if abs(t) > 1e-12]
            wp = float(stats.wilcoxon(nz).pvalue) if len(nz) >= 1 else 1.0
            cmp.update(test="exact McNemar (paired, CRN)", ci95_cluster=ci, cti_only_breached=n01,
                       ref_only_breached=n10, p=p, wilcoxon_traj_p=wp, p_traj=wp, n_traj=len(traj))
        else:
            k_a, k_b = int(ya.sum()), int(yb.sum())
            p = float(stats.fisher_exact([[k_a, len(ya) - k_a], [k_b, len(yb) - k_b]])[1])
            ta, tb = ([y[cl == k].mean() for k in np.unique(cl)] for y, cl in ((ya, ca), (yb, cb)))
            cmp.update(test="Fisher exact (unpaired: own best-response scenario)", n_traj=[len(ta), len(tb)],
                       p_traj=float(stats.mannwhitneyu(ta, tb, alternative="two-sided").pvalue),
                       ci95_cluster=unpaired_cluster_ci(ya, ca, yb, cb), p=p)
        cmp["p_decision"] = decision_p(cmp["p"], cmp["p_traj"])
        out["comparisons"]["cti_ppo_vs_" + ref] = cmp
        if standing == "member" and b == "0.5":
            res["main_family"].append({"cell": f"{standing} b{b} {lv}", "comparison": "cti_ppo_vs_" + ref, "p": cmp["p_decision"]})
    res["cells"][f"{standing}|{b}|{lv}"] = out
adj = holm([t["p"] for t in res["main_family"]])
for t, a in zip(res["main_family"], adj):
    t["p_holm"] = a
    res["cells"][t["cell"].replace(" b", "|").replace(" ", "|")]["comparisons"][t["comparison"]]["p_holm"] = a
for (standing, arm, b), s in sorted(seeds.items()):
    h = np.asarray(s["heldout"])
    res["seeds"][f"{standing}|{arm}|{b}"] = {
        "n_seeds": int(len(h)), "folds": s["folds"], "median": float(np.median(h)),
        "iqr": [float(np.percentile(h, 25)), float(np.percentile(h, 75))],
        "feasible_share_heldout": float(np.mean(s["feas_heldout"])),
        "feasible_share_validation": float(np.mean(s["feas_val"])), "folds_no_selected_policy": s["no_selected"]}
Path(str(OUT) + ".json").write_text(json.dumps(res, indent=1))

# ---- markdown
f3 = lambda x: "-" if x is None else f"{x:.3f}"
ci = lambda c: "-" if not c or c[0] is None else f"[{c[0]:.3f}, {c[1]:.3f}]"
pf = lambda p: "-" if p is None else (f"{p:.2g}" if p >= 1e-4 else f"{p:.1e}")
L = ["# PPO grid statistics (p = 0, cross-fitted, 5 folds pooled)", "",
     "Breach = share of episodes in which every kill-chain step succeeded. CI: trajectory-cluster bootstrap "
     f"(B = {B_BOOT}). PPO arms = selected-median seed per fold; folds without a selected policy are left out "
     "(listed in the seed table).", "", "## Arms per cell", "",
     "Precision (§1.1): a cluster-CI half-width above 0.05 marks the arm 'below precision' (no ranking claim from "
     "the arm rates alone; comparisons rest on the paired differences below). §1.1 also asks >= 400 episodes from "
     ">= 20 trajectories per main cell; A3 cells (one scenario per policy) fall short of it.", "",
     "| standing | budget | attacker | arm | breach | 95% CI (cluster) | episodes | trajectories | folds | precision |",
     "|---|---|---|---|---|---|---|---|---|---|"]
NAMES = {"no_mtd": "no MTD", "best_static": "best static", "best_threshold": "threshold", "ppo_nocti": "PPO (no CTI)",
         "ppo_cti": "CTI+PPO"}
for k, c in res["cells"].items():
    s_, b_, lv = k.split("|")
    for arm in ("no_mtd", "best_static", "best_threshold", "ppo_nocti", "ppo_cti"):
        if arm in c["arms"]:
            a = c["arms"][arm]
            L.append(f"| {s_} | {b_} | {lv} | {NAMES[arm]} | {f3(a['breach'])} | {ci(a['ci95_cluster'])} | "
                     f"{a['n_episodes']} | {a['n_trajectories']} | {len(a['folds'])} | "
                     f"{'ok' if (a['ci95_cluster'][1] - a['ci95_cluster'][0]) / 2 <= 0.05 and a['n_episodes'] >= 400 and a['n_trajectories'] >= 20 else 'below'} |")
L += ["", "## Comparisons (CTI+PPO minus reference; negative = CTI+PPO breached less)", "",
      "| standing | budget | attacker | reference | diff | 95% CI (cluster) | test | p (episodes) | "
      "p (trajectories) | p used (§1.2) | p used, Holm (main family) | discordant (CTI+PPO only / ref only) | folds |",
      "|" + "---|" * 13]
for k, c in res["cells"].items():
    s_, b_, lv = k.split("|")
    for nm, t in c["comparisons"].items():
        disc = f"{t['cti_only_breached']} / {t['ref_only_breached']}" if "cti_only_breached" in t else "-"
        L.append(f"| {s_} | {b_} | {lv} | {NAMES[nm.replace('cti_ppo_vs_', '')]} | {t['diff']:+.3f} | "
                 f"{ci(t['ci95_cluster'])} | {t['test'].split(' (')[0]} | {pf(t['p'])} | {pf(t['p_traj'])} | "
                 f"{pf(t['p_decision'])} | {pf(t.get('p_holm'))} | {disc} | {len(t['folds'])} |")
L += ["", "## Seeds (held-out greedy breach against A1, all seeds of all folds)", "",
      "| standing | arm | budget | seeds | median | IQR | feasible (held-out) | feasible (validation) | folds without selected policy |",
      "|---|---|---|---|---|---|---|---|---|"]
for k, s in res["seeds"].items():
    s_, arm, b_ = k.split("|")
    L.append(f"| {s_} | {'CTI+PPO' if arm == 'cti' else 'PPO (no CTI)'} | {b_} | {s['n_seeds']} | {f3(s['median'])} | "
             f"{ci(s['iqr'])} | {s['feasible_share_heldout']:.2f} | {s['feasible_share_validation']:.2f} | "
             f"{', '.join(s['folds_no_selected_policy']) or '-'} |")
L += ["", "Main family for Holm: member, budget 0.5, A1/A2/A3 x {static, threshold, PPO without CTI} "
      f"({len(res['main_family'])} tests). Holm was added after the registration (more conservative); other cells are "
      "secondary and unadjusted. A3 compares each policy against its own best-response scenario, so it is unpaired."]
Path(str(OUT) + ".md").write_text("\n".join(L) + "\n")
print("\n".join(L))
