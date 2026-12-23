#!/usr/bin/env python3
"""
MTD policies against attacker profiles A1 / A2 / A3 (tifs/attacker/profiles.py), offline on the trace replay.

    python tools/attacker_compare.py --ppo-dir ~/tifs/results/multi_mtd_rediscover60 --out ~/tifs/results/attacker_compare
        [--reps 20] [--retries 2] [--delays 0,15,30,60,90] [--h auto|60]

For every policy (no MTD, all mechanisms at max, best budget-feasible static per budget, PPO-Lagrangian greedy per
budget and seed) and every profile: breach rate (Wilson 95 % CI), legitimate-requests-unavailable use (fraction of
the all-mechanisms maximum, as in multi_mtd_ppo.py), resilience index R (mean and 95 % CI), retries and switches.

Comparison with the best static policy of the same budget, on common random numbers:
  A1, A2: the same (run, repetition) episodes -> exact McNemar test on breach, Wilcoxon signed-rank on R
  A3: each policy against its own best response (scenario x start delay searched on the training runs, reported
      on the held-out runs of that scenario) -> Fisher exact test on breach, Mann-Whitney U on R

Also writes the decomposition of why ip_shuffle alone stops the A1 attacker (move period T = 220 - 200 l vs.
re-discovery time h, per-step stop probability, chain survival) and the per-step stop causes.
h: measured median recon duration of the 39 x 3 collection when available (--h auto), else 60 s marked
"assumed, not yet measured".
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "mtd"))
from attacker_env import ProfileEnv, episode, load_countermoves  # noqa: E402
from multi_mtd_ppo import (L, LEVELS, M, MECHS, RESOURCES, Net, best_static, load_effect,  # noqa: E402
                           load_resources, net_policy, run_scenario, static_policy)
from scipy import stats  # noqa: E402

from tifs.attacker.profiles import decompose, rediscover_from_runs  # noqa: E402
from tifs.config import DATA, MOVING_MECHS, RESULTS, move_period_s  # noqa: E402


def wilson(k, n):
    if n == 0:
        return (float("nan"),) * 2
    z, p = 1.96, k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, c - h), min(1.0, c + h)


def ci(v):
    v = np.asarray(v, float)
    if v.size < 2:
        return float(v.mean()) if v.size else float("nan"), 0.0
    return float(v.mean()), float(stats.t.ppf(0.975, v.size - 1) * v.std(ddof=1) / math.sqrt(v.size))


def mcnemar(a, b):
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    n01, n10 = int(np.sum(~a & b)), int(np.sum(a & ~b))
    n = n01 + n10
    return 1.0 if n == 0 else float(stats.binomtest(n01, n, 0.5).pvalue)


def wilcoxon(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    return 1.0 if np.allclose(a, b) else float(stats.wilcoxon(a, b).pvalue)


def load_net(path, d):
    net = Net(d, len(RESOURCES))
    sd = json.loads(Path(path).read_text())
    net.load_state_dict({k: torch.tensor(v) for k, v in sd.items()})
    net.eval()
    return net


def run_set(env, policy, runs, reps, delay=0, seed=123):
    out = []
    for ri, run in enumerate(runs):
        for rep in range(reps):
            e = episode(env, policy, run, seed * 100003 + ri * 1009 + rep, delay=delay)
            e.update(scenario=run_scenario(run), run=str(run["run_id"].iloc[0]), rep=rep, delay=delay)
            out.append(e)
    return out


def summarise(eps):
    b = np.array([e["breach"] for e in eps])
    lo, hi = wilson(int(b.sum()), b.size)
    r, rh = ci([e["R"] for e in eps])
    return {"n": int(b.size), "breach": float(b.mean()), "breach_ci95": [lo, hi], "R": r, "R_ci95": rh,
            "legit_unavail_use": float(np.mean([e["legit_unavail"] for e in eps])),
            **{f"use_{k}": float(np.mean([e[k] for e in eps])) for k in RESOURCES},
            "retries_per_episode": float(np.mean([e["n_retry"] for e in eps])),
            "switches_per_episode": float(np.mean([e["n_switch"] for e in eps])),
            "breach_by_scenario": pd.Series(b, index=[e["scenario"] for e in eps]).groupby(level=0).mean().round(3).to_dict()}


def best_response(env, policy, delays, reps_search, seed=7):
    """A3: (scenario, delay) with the highest breach on the training runs; ties -> smaller delay"""
    by = {}
    for g in env.train_runs:
        by.setdefault(run_scenario(g), []).append(g)
    best = None
    for sc in sorted(by):
        for d in delays:
            eps = run_set(env, policy, by[sc], reps_search, delay=d, seed=seed)
            b = float(np.mean([e["breach"] for e in eps]))
            key = (b, -d)
            if best is None or key > best[0]:
                best = (key, sc, d)
    return best[1], best[2], best[0][0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", default=str(RESULTS / "cti_scenario_eval" / "P3_predictions.csv"))
    ap.add_argument("--effect", default=str(RESULTS / "mtd_effect_matrix.json"))
    ap.add_argument("--resources", default=str(RESULTS / "mtd_resource_costs.json"))
    ap.add_argument("--ppo-dir", default=str(RESULTS / "multi_mtd_rediscover60"))
    ap.add_argument("--out", default=str(RESULTS / "attacker_compare"))
    ap.add_argument("--reps", type=int, default=20)
    ap.add_argument("--reps-search", type=int, default=4)
    ap.add_argument("--retries", type=int, default=2)
    ap.add_argument("--delays", default="0,15,30,60,90")
    ap.add_argument("--h", default="auto")
    ap.add_argument("--profiles", default="A1,A2,A3")
    ap.add_argument("--attack-budget-s", type=float, default=600.0,
                    help="A2/A3: time the attacker may spend from its start (run extended with its last attack window)")
    ap.add_argument("--ppo-a2-dir", default="", help="policies trained against A2 (multi_mtd_ppo.py --attacker A2)")
    ap.add_argument("--countermoves", default="", help="results/mtd_countermoves.json (A2/A3 counter-moves)")
    ap.add_argument("--h-dirs", default=str(DATA / "cti_flows40"), help="measured runs for --h auto")
    a = ap.parse_args()
    torch.set_num_threads(1)
    t0 = time.time()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    counter = load_countermoves(a.countermoves)

    meas = rediscover_from_runs(a.h_dirs.split(",")) if a.h == "auto" else None
    if meas:
        h, h_src = meas["median_s"], {"source": "measured", **{k: v for k, v in meas.items() if k != "samples"}}
    else:
        h = 60.0 if a.h == "auto" else float(a.h)
        h_src = {"source": "assumed, not yet measured" if a.h == "auto" else "given", "value_s": h}
    pred = pd.read_csv(a.pred)
    ppo_rep = json.loads((Path(a.ppo_dir) / "multi_mtd_ppo_report.json").read_text())
    # same reading of the measurements as in the policy's training; reports before 2026-12-23 do not record it
    old = (ppo_rep.get("attacker_model") or {}).get("registered_inputs", True)
    S, base = load_effect(a.effect, registered=old)
    U, gap, _ = load_resources(a.resources, registered=old)

    envs = {p: ProfileEnv(pred, S, base, U, gap, profile=p if p != "A3" else "A2", rediscover_s=h,
                          retries=a.retries, attack_budget_s=a.attack_budget_s, counter=counter)
            for p in a.profiles.split(",")}
    env0 = next(iter(envs.values()))
    policies = {"no_mtd": static_policy(np.zeros(M, dtype=int)), "static_all_1.0": static_policy(np.full(M, L - 1))}
    budget_of = {}
    for b in sorted(ppo_rep["ppo"], key=float):
        lv = ppo_rep["baselines"][f"best_feasible_static_f{b}"]["levels"]
        idx = np.array([LEVELS.index(lv[m]) for m in MECHS])
        policies[f"best_static_f{b}"] = static_policy(idx)
        budget_of[f"best_static_f{b}"] = b
        for s in range(len(ppo_rep["ppo"][b]["seeds"])):
            f = Path(a.ppo_dir) / f"policy_f{b}_s{s}.json"
            if f.exists():
                policies[f"ppo_f{b}_s{s}"] = net_policy(load_net(f, env0.obs_dim), True)
                budget_of[f"ppo_f{b}_s{s}"] = b
    a2_rep = None
    if a.ppo_a2_dir and (Path(a.ppo_a2_dir) / "multi_mtd_ppo_report.json").exists():
        a2_rep = json.loads((Path(a.ppo_a2_dir) / "multi_mtd_ppo_report.json").read_text())
        for b in sorted(a2_rep["ppo"], key=float):
            for s in range(len(a2_rep["ppo"][b]["seeds"])):
                f = Path(a.ppo_a2_dir) / f"policy_f{b}_s{s}.json"
                if f.exists():
                    policies[f"ppoA2_f{b}_s{s}"] = net_policy(load_net(f, env0.obs_dim), True)
                    budget_of[f"ppoA2_f{b}_s{s}"] = b

    # the best static vector of multi_mtd_ppo.py was searched against A1; search it again against A2 so the
    # reference is the best FIXED configuration against the reactive attacker (same greedy search, training runs)
    best_a2 = {}
    if "A2" in envs:
        for b in sorted(ppo_rep["ppo"], key=float):
            idx, ev = best_static(envs["A2"], np.full(len(RESOURCES), float(b)), reps=2)
            policies[f"best_static_A2_f{b}"] = static_policy(idx)
            best_a2[b] = {"levels": dict(zip(MECHS, np.array(LEVELS)[idx].tolist())), "train_breach": ev["breach"]}
            print("best static vs A2", b, best_a2[b], f"({time.time() - t0:.0f} s)", flush=True)

    res = {"h": h_src, "countermoves": counter, "countermoves_file": a.countermoves or None,
           "ppo_a2_dir": a.ppo_a2_dir or None,
           "ppo_a2_attacker_model": (a2_rep or {}).get("attacker_model"), "best_static_A2": best_a2, "retries": a.retries, "attack_budget_s": a.attack_budget_s, "delays": [int(d) for d in a.delays.split(",")], "reps": a.reps,
           "test_runs": [str(g["run_id"].iloc[0]) for g in env0.test_runs], "profiles": {}, "comparison": {},
           "notes": ["defender observes the CTI outputs of the recorded run; after an A2 switch the real CTI would "
                     "see the new technique (favours the attacker against CTI-driven policies)",
                     "A3 = A2 behaviour + best (scenario, start delay) against the fixed policy, searched on "
                     "training runs, reported on held-out runs of that scenario",
                     "R = mean over the attack horizon of (1 - legit unavailable) x [objective not yet reached]",
                     "PPO policies were trained against the A1 attacker with re-discovery " +
                     str(ppo_rep.get("rediscover_s")) + " s (mtd/multi_mtd_ppo.py); ppoA2_* were trained against A2 (--ppo-a2-dir)"]}
    eps_all = {}
    for prof, env in envs.items():
        res["profiles"][prof] = {}
        for name, pol in policies.items():
            if prof == "A3":
                sc, d, b_train = best_response(env, pol, res["delays"], a.reps_search)
                runs = [g for g in env.test_runs if run_scenario(g) == sc] or \
                       [g for g in env.train_runs if run_scenario(g) == sc]
                eps = run_set(env, pol, runs, a.reps, delay=d)
                summ = summarise(eps)
                summ.update(best_response={"scenario": sc, "delay_s": d, "breach_train": b_train})
            else:
                eps = run_set(env, pol, env.test_runs, a.reps)
                summ = summarise(eps)
            eps_all[(prof, name)] = eps
            res["profiles"][prof][name] = summ
            print(f"{prof} {name:18s} breach {summ['breach']:.3f} R {summ['R']:.3f} "
                  f"legit {summ['legit_unavail_use']:.3f} sw {summ['switches_per_episode']:.2f} "
                  f"({time.time() - t0:.0f} s)", flush=True)
        # comparison with the best static policy of the same budget
        res["comparison"][prof] = {}
        for name, b in budget_of.items():
            if not name.startswith("ppo"):
                continue
            if (prof, name) not in eps_all:
                continue
            ref = f"best_static_A2_f{b}" if prof != "A1" and (prof, f"best_static_A2_f{b}") in eps_all \
                else f"best_static_f{b}"
            x, y = eps_all[(prof, name)], eps_all[(prof, ref)]
            bx, by_ = [e["breach"] for e in x], [e["breach"] for e in y]
            rx, ry = [e["R"] for e in x], [e["R"] for e in y]
            if prof == "A3":
                tb = stats.fisher_exact([[sum(bx), len(bx) - sum(bx)], [sum(by_), len(by_) - sum(by_)]])[1]
                tr = 1.0 if np.allclose(rx, ry) else float(stats.mannwhitneyu(rx, ry).pvalue)
                tests = ("Fisher exact", "Mann-Whitney U")
            else:
                tb, tr = mcnemar(bx, by_), wilcoxon(rx, ry)
                tests = ("exact McNemar (CRN-paired)", "Wilcoxon signed-rank (CRN-paired)")
            res["comparison"][prof][name] = {"vs": ref, "breach_diff": float(np.mean(bx) - np.mean(by_)),
                                             "R_diff": float(np.mean(rx) - np.mean(ry)), "p_breach": float(tb),
                                             "p_R": float(tr), "tests": tests}
        # Holm correction over the per-seed tests of this profile; seed-level summary per (family, budget)
        cmp_ = res["comparison"][prof]
        for key in ("p_breach", "p_R"):
            names = sorted(cmp_, key=lambda n: cmp_[n][key])
            m_, run_max = len(names), 0.0
            for i, n in enumerate(names):
                run_max = max(run_max, min(1.0, (m_ - i) * cmp_[n][key]))
                cmp_[n][key + "_holm"] = run_max
        fam = {}
        for n, c in cmp_.items():
            fam.setdefault((n.split("_")[0], budget_of[n]), []).append((n, c))
        res.setdefault("seed_summary", {})[prof] = {
            f"{f}_f{b}": {"n_seeds": len(v), "vs": v[0][1]["vs"],
                          "breach_diff": ci([c["breach_diff"] for _, c in v]),
                          "R_diff": ci([c["R_diff"] for _, c in v]),
                          "seeds_better_breach_holm05": sum(c["breach_diff"] < 0 and c["p_breach_holm"] < 0.05
                                                            for _, c in v),
                          "seeds_worse_breach_holm05": sum(c["breach_diff"] > 0 and c["p_breach_holm"] < 0.05
                                                           for _, c in v),
                          "seeds_better_R_holm05": sum(c["R_diff"] > 0 and c["p_R_holm"] < 0.05 for _, c in v),
                          "seeds_worse_R_holm05": sum(c["R_diff"] < 0 and c["p_R_holm"] < 0.05 for _, c in v)}
            for (f, b), v in fam.items()}

    # why one moving mechanism is enough against A1
    techs = sorted({t for (_, _, t) in S})

    def sp(m, l, t, hh):
        p = S.get((m, l, t), S.get((m, 1.0, t), 0.0))
        return p if math.isinf(hh) or m not in MOVING_MECHS else p * (1 - math.exp(-hh / move_period_s(l)))
    res["decomposition"] = {"ip_shuffle": decompose(sp, techs, h_values=(30, 60, 120, float("inf"))),
                            "measured_stop_p_level1": {t: S.get(("ip_shuffle", 1.0, t)) for t in techs}}
    rows = []
    for (prof, name), eps in eps_all.items():
        for e in eps:
            for s in e["stops"]:
                rows.append({"profile": prof, "policy": name, **s})
    sc = pd.DataFrame(rows)
    if not sc.empty:
        res["stop_causes"] = {f"{p}|{n}": g.groupby(["tech", "cause"]).size().unstack(fill_value=0).to_dict()
                              for (p, n), g in sc[sc.policy.isin(["best_static_f0.25", "best_static_A2_f0.25",
                                                                          "ppo_f0.25_s0", "ppoA2_f0.25_s0", "no_mtd"])]
                              .groupby(["profile", "policy"])}
        sc.to_csv(out / "stop_causes.csv", index=False)
    logs = [{"profile": p, "policy": n, "run": e["run"], "rep": e["rep"], **ev}
            for (p, n), eps in eps_all.items() if n in ("best_static_f0.25", "best_static_A2_f0.25", "ppo_f0.25_s0", "ppoA2_f0.25_s0")
            for e in eps[:40]
            for ev in e["log"]]
    pd.DataFrame(logs).to_csv(out / "attacker_decision_log.csv", index=False)
    res["runtime_s"] = round(time.time() - t0, 1)
    (out / "attacker_compare.json").write_text(json.dumps(res, indent=1, default=float))
    print(f"done in {res['runtime_s']} s -> {out}")


if __name__ == "__main__":
    main()
