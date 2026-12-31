#!/usr/bin/env python3
"""Writes notebooks/tifs_analysis.ipynb (the analysis notebook, in pipeline order).  Edit the cells here, not in
the .ipynb, so the notebook stays reviewable as code.  Execute + export with tools/build_notebook.py."""
from pathlib import Path

import nbformat as nbf

OUT = Path(__file__).resolve().parents[1] / "notebooks" / "tifs_analysis.ipynb"
C = []


def md(s):
    C.append(nbf.v4.new_markdown_cell(s.strip()))


def code(s):
    C.append(nbf.v4.new_code_cell(s.strip()))


md("""
# DVD-lite testbed: scenarios, CTI, concurrent MTD, network performance and resilience

Sections follow the pipeline order (`pipeline/README.md`). Every number is read from the run files or the result
files of that step. Sections whose step has not produced output yet say so and are skipped.

**This notebook does not train anything.** Training happens in pipeline steps 04 (CTI) and 07 (PPO); running the
cells again picks up whatever those steps have written so far. `docs/ALGORITHM_REVIEW.md` lists what the algorithm
review changed and what is still open.

| step | section |
|---|---|
| 01-02 | 1. Data inventory, 2. Fixed scenarios, 3. A scenario run on a timeline |
| 09 | 4. C2 network performance (jitter, PDV p50/p95/p99, loss, heartbeat gap, throughput) |
| 04 | 5. CTI classifier |
| reward | 6. Reward formulation and the constant-action sweep |
| 05-07 | 7. Measured MTD cost and effect, 8. Resource-constrained policy (shadow prices) |
| 08-09 | 9. Closed loop, 10. Resilience |
| 10 | 11. Validity of weights and constants |
""")

code(r'''
import json, sys, warnings
from pathlib import Path
import numpy as np, pandas as pd
import matplotlib.pyplot as plt
warnings.filterwarnings("ignore")
ROOT = Path.cwd().parent if Path.cwd().name == "notebooks" else Path.cwd()
sys.path.insert(0, str(ROOT))
from tifs.config import (RESULTS, SINGLE_DIR, SCENARIO_DIR, CLOSED_LOOP_DIR, CTI_EVAL_DIR, RESOURCE_COSTS,
                         EFFECT_MATRIX, POLICY_DIR, MECHS, FS_GCS_TIMEOUT_S)
from tifs.scenarios import SCENARIOS
from tifs.taxonomy import STAGE
pd.set_option("display.precision", 3); pd.set_option("display.max_columns", 30); pd.set_option("display.width", 200)

# one figure style for the whole project (tifs/plotting: IEEE figure rules, docs/FIGURE_RULES.md; 600 dpi + PDF).
# Paper figures with the full marking rules: tools/make_figures.py
from tifs.plotting import style as S
from tifs.plotting import annotate as A
S.use(screen=True)
PAL = S.OKABE_ITO
INK, INK2, GRID = "#000000", "#555555", "#E5E5E5"
plt.rcParams.update({"figure.dpi": 130, "axes.grid": True})
FIG_DIR = RESULTS / "figures"
_subplots, _fig_n = plt.subplots, [0]

def _ieee_subplots(*a, figsize=None, **kw):
    """keep each figure's aspect but draw it at the IEEE double-column width (7.16 in)"""
    if figsize is not None:
        w, h = figsize
        figsize = (7.16, 7.16 * h / w)
    kw.setdefault("constrained_layout", True)
    return _subplots(*a, figsize=figsize, **kw)
plt.subplots = _ieee_subplots
plt.tight_layout = lambda *a, **k: None          # constrained layout instead

_show = plt.show
def _show_and_save(*a, **k):
    """every figure is also written as fig_NN.png (600 dpi) and fig_NN.pdf (vector) under results/figures"""
    _fig_n[0] += 1
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    fig = plt.gcf()
    for ext in ("png", "pdf"):
        fig.savefig(FIG_DIR / f"fig_{_fig_n[0]:02d}.{ext}", dpi=600)
    _show(*a, **k)
plt.show = _show_and_save
ANALYSIS = RESULTS / "analysis"

def jload(p):
    p = Path(p)
    if not p.exists():
        print(f"[not available yet] {p}")
        return None
    return json.loads(p.read_text())

def runs(d):
    d = Path(d)
    return [json.loads(p.read_text()) for p in sorted(d.glob("*/meta.json"))] if d.exists() else []
''')

md("## 1. Data inventory (steps 01, 02, 08)")
code(r'''
inv = []
for name, d in [("single attacks (01)", SINGLE_DIR), ("fixed scenarios (02)", SCENARIO_DIR), ("closed loop (08)", CLOSED_LOOP_DIR)]:
    for m in runs(d):
        inv.append({"set": name, "run": m["run_id"], "attack": m.get("attack"), "scenario": m.get("scenario", "-"),
                    "context": m.get("context"), "policy": m.get("policy", "-"),
                    "prepared": (m.get("prepare") or {}).get("hb"), "attack_rc": m.get("attack_rc"),
                    "duration_s": round(m["t_capture_end"] - m["t_capture_start"])})
inv = pd.DataFrame(inv)
display(inv.groupby(["set", "context"]).size().unstack(fill_value=0)) if len(inv) else print("no runs yet")
if len(inv):
    s = inv[inv.set.str.startswith("single")]
    display(s.pivot_table(index="attack", columns="context", values="run", aggfunc="count", fill_value=0))
''')

md("""
## 2. Fixed attack scenarios

The attacker runs one fixed scenario step by step; nothing adapts. Scenarios share prefixes, so the defender
cannot know the scenario at the start; the branch points are where the CTI's scenario estimate has to commit.
""")
code(r'''
rows = [{"scenario": s, "objective": v["objective"], "steps": " > ".join(v["steps"]),
         "stages": " > ".join(STAGE[t] for t in v["steps"])} for s, v in SCENARIOS.items()]
display(pd.DataFrame(rows).set_index("scenario"))
''')

md("""
## 3. One scenario run on a timeline

Measured per second from the captures: throughput on the simulator bridge (attacker side) and on the C2 Wi-Fi
link, and the age of the last flight-controller heartbeat on the C2 link. Shaded spans are the scenario steps
(ground truth from the attacker log). A red marker is a step whose ground truth shows the real vehicle changed.
""")
code(r'''
def series_of(set_name, run_id):
    p = ANALYSIS / "series" / set_name / f"{run_id}.csv"
    return pd.read_csv(p) if p.exists() else None

def timeline(meta, s, title):
    t0 = meta["t_capture_start"]
    fig, ax = plt.subplots(2, 1, figsize=(10, 4.2), sharex=True, gridspec_kw={"height_ratios": [2, 1]})
    ax[0].plot(s.t_rel, s.br_kbps, color=PAL[0], label="bridge (attacker side)")
    ax[0].plot(s.t_rel, s.wifi_kbps, color=PAL[1], label="C2 Wi-Fi link")
    ax[0].set_ylabel("Throughput (kbit/s)"); ax[0].legend(loc="upper left", ncol=2); ax[0].set_title(title)
    ax[1].plot(s.t_rel, s.hb_age_s, color=PAL[2])
    ax[1].axhline(FS_GCS_TIMEOUT_S, color=INK2, ls="--", lw=1)
    ax[1].text(s.t_rel.max(), FS_GCS_TIMEOUT_S, " GCS failsafe", va="center", color=INK2, fontsize=8)
    ax[1].set_ylabel("Heartbeat age (s)"); ax[1].set_xlabel("Time since capture start (s)")
    steps = meta.get("steps") or ([{"technique": meta["attack"], "t_start": meta["t_attack_start"],
                                    "t_end": meta["t_attack_end"]}] if meta.get("t_attack_start") else [])
    for i, st in enumerate(steps):
        a, b = st["t_start"] - t0, st["t_end"] - t0
        for x in ax:
            x.axvspan(a, b, color="#efefef", zorder=0)
        ax[0].text((a + b) / 2, ax[0].get_ylim()[1] * 0.97, st["technique"], ha="center", va="top", fontsize=7, color=INK2, rotation=0)
        if (st.get("ground_truth") or {}).get("vehicle_changed"):
            ax[1].plot([b], [0], marker="v", ms=9, color="#ec4647")
    plt.tight_layout(); plt.show()

shown = False
for set_name, d in [("scenario", SCENARIO_DIR), ("single", SINGLE_DIR)]:
    for m in runs(d)[::-1]:
        s = series_of(set_name, m["run_id"])
        if s is not None and m.get("t_attack_start"):
            timeline(m, s, f'{m["run_id"]}  ({m.get("scenario", m["attack"])}, {m["context"]})'); shown = True; break
    if shown: break
if not shown: print("[not available yet] run step 09 (tools/analyze_runs.py)")
''')

md("""
## 4. C2 network performance (step 09)

Measured on the C2 link at the companion computer's radio interface (`tifs/metrics/network.py`):

* **Jitter**: RFC 3550 §6.4.1 estimator, J = J + (|D| − J)/16, where D is the change in relative transit time
  between consecutive ATTITUDE messages (receive time − the FC's own time_boot_ms; the unknown clock offset
  cancels). Steps in the simulated FC clock are detected and excluded (`fc_clock_steps`).
* **PDV**: packet delay variation, i.e. transit − minimum transit (RFC 5481), shown as p50/p95/p99. The tail
  (p95/p99) is what a control loop feels (Dean & Barroso 2013).
* **Loss**: gaps in the MAVLink sequence numbers of the FC stream, tracked per channel counter.
* **Heartbeat gap**: FC HEARTBEAT inter-arrival. A gap ≥ FS_GCS_TIMEOUT (5 s) trips the ArduPilot GCS failsafe.
* **Throughput**: kbit/s per second on the bridge (attacker side) and the C2 Wi-Fi link.

Validity check: if the pipeline is measuring correctly, benign runs and pre-attack phases should agree, and
only the techniques that load the network (link_flood, recon_scan) should move the throughput.
""")
code(r'''
net = pd.read_csv(ANALYSIS / "network_metrics.csv") if (ANALYSIS / "network_metrics.csv").exists() else None
if net is None:
    print("[not available yet] run step 09")
else:
    net["group"] = np.where(net.kind == "single", net.attack, net.scenario.fillna("-"))
    cols = ["jitter_ms_p50", "jitter_ms_p95", "pdv_ms_p50", "pdv_ms_p95", "pdv_ms_p99", "ipdv_ms_p95",
            "hb_gap_s_p95", "hb_gap_s_max", "hb_gaps_ge_failsafe", "loss_pct", "fc_delivery_deficit_pct",
            "fc_clock_steps", "wifi_kbps_mean", "br_kbps_p95"]
    tab = net[net.phase.isin(["pre", "attack", "post", "all"])].groupby(["group", "phase"])[cols].median()
    print("median over runs, per technique / scenario and phase")
    display(tab)
''')
code(r'''
if net is not None:
    ph = net[net.phase == "attack"].copy()
    ref = net[(net.attack == "benign") & (net.phase == "all")].assign(group="benign")
    d = pd.concat([ref, ph])
    order = ["benign"] + sorted(set(ph.group) - {"benign"})
    fig, ax = plt.subplots(1, 3, figsize=(12, 3.8), sharey=True)
    for k, (col, lab) in enumerate([("jitter_ms_p95", "Jitter, 95th percentile (ms)"), ("pdv_ms_p95", "Packet delay variation, 95th percentile (ms)"),
                                     ("br_kbps_p95", "Bridge throughput, 95th percentile (kbit/s)")]):
        data = [d[d.group == g][col].dropna().to_numpy() for g in order]
        ax[k].boxplot(data, vert=False, widths=0.5, patch_artist=True,
                      boxprops=dict(facecolor="#cce3fd", edgecolor=PAL[0]), medianprops=dict(color=PAL[0], lw=2),
                      whiskerprops=dict(color=INK2), capprops=dict(color=INK2), flierprops=dict(markeredgecolor=INK2, ms=4))
        ax[k].set_yticks(range(1, len(order) + 1)); ax[k].set_yticklabels(order); ax[k].set_xlabel(lab); ax[0].set_ylabel("Attack technique / benign")
    fig.suptitle("Attack phase of each run vs. benign runs (one box = runs of that technique)", color=INK, fontsize=10)
    plt.tight_layout(); plt.show()
''')
code(r'''
if net is not None:
    # CDF of per-second PDV: benign vs attack windows of every single-attack run
    frames = []
    for m in runs(SINGLE_DIR):
        s = series_of("single", m["run_id"])
        if s is None: continue
        t0 = m["t_capture_start"]
        a = (m.get("t_attack_start") or 1e18) - t0; b = (m.get("t_attack_end") or -1) - t0
        s["window"] = np.where((s.t_rel >= a) & (s.t_rel < b), "attack", "benign")
        s["tech"] = m["attack"]; frames.append(s)
    if frames:
        S = pd.concat(frames)
        fig, ax = plt.subplots(figsize=(6.5, 3.4))
        for i, (lab, g) in enumerate([("benign windows", S[S.window == "benign"]), ("attack windows", S[S.window == "attack"])]):
            x = np.sort(g.pdv_ms_p50.dropna().to_numpy()); y = np.arange(1, len(x) + 1) / len(x)
            ax.plot(x, y, color=PAL[i], label=f"{lab} (n={len(x)})")
            p95 = np.quantile(x, 0.95); ax.axvline(p95, color=PAL[i], lw=1, ls=":")
            ax.text(p95, 0.05 + 0.1 * i, f" p95={p95:.1f} ms", color=INK2, fontsize=8)
        ax.set_xlabel("Per-second median packet delay variation on the C2 link (ms)"); ax.set_ylabel("Cumulative fraction of 1 s windows"); ax.legend(loc="lower right")
        plt.tight_layout(); plt.show()
''')

md("## 5. CTI classifier (step 04)")
code(r'''
rep = jload(CTI_EVAL_DIR / "scenario_eval_report.json")
if rep:
    P = [p for p in rep if p.startswith(("P1", "P3"))]
    keys = ["n_windows", "tech_macroF1", "scenario_acc_after_attack_start", "next_top1", "next_top2",
            "next_top1_at_branch_points"]
    t = pd.DataFrame({p: {k: rep[p].get(k) for k in keys} for p in P})
    for p in P:
        tti = rep[p].get("time_to_identify_s") or {}
        t.loc["time_to_identify_s_median", p] = tti.get("median")
        t.loc["never_identified_runs (censored)", p] = tti.get("censored_runs")
        for which in ("technique", "scenario"):
            c = rep[p].get(f"calibration_{which}") or {}
            for m in ("brier", "ece", "nll"):
                t.loc[f"{which} {m}", p] = c.get(m)
    display(t)
    fig, ax = plt.subplots(1, 2, figsize=(11, 3.4))
    for i, p in enumerate(P):
        by = pd.Series(rep[p]["scenario_acc_by_steps_seen"]); by.index = by.index.astype(int)
        ax[0].plot(by.index, by.values, marker="o", ms=8, color=PAL[i], label=f"{p} accuracy")
        if "scenario_consistent_mass_by_steps_seen" in rep[p]:
            cm = pd.Series(rep[p]["scenario_consistent_mass_by_steps_seen"]); cm.index = cm.index.astype(int)
            ax[0].plot(cm.index, cm.values, ls=":", color=PAL[i], label=f"{p} mass on consistent set")
        rel = np.array((rep[p].get("calibration_scenario") or {}).get("reliability") or [])
        if len(rel):
            ax[1].plot(rel[:, 0], rel[:, 1], marker="o", ms=8, color=PAL[i], label=p)
    first = rep[P[0]].get("scenario_prefix_oracle_by_steps_seen")
    if first:
        o = pd.Series(first); o.index = o.index.astype(int)
        ax[0].plot(o.index, o.values, color=INK2, lw=1.5, ls="--", label="prefix-oracle bound")
    ax[0].set_xlabel("Attack steps seen"); ax[0].set_ylabel("Scenario identification accuracy"); ax[0].set_ylim(0, 1.05); ax[0].legend(fontsize=7)
    ax[1].plot([0, 1], [0, 1], color=INK2, lw=1, ls="--"); ax[1].set_xlabel("Predicted probability of the top scenario")
    ax[1].set_ylabel("Observed accuracy"); ax[1].set_title("Reliability of P(scenario)"); ax[1].legend()
    plt.tight_layout(); plt.show()
''')

md("""
## 6. Reward formulation and the constant-action sweep

The first-round reward was a weighted sum: r = −w_b·breach − λ_c·cost + w_d·p_def (+ terms). Sweeping a
*constant* action across the reward settings exposed the problem: the reward ranked always-maximum MTD best
(breach 0 at 9–14× the cost of Static). The revision therefore replaces the weighted sum with a constrained MDP
(Altman 1999): maximise defence success subject to per-resource budgets, solved with a PPO-Lagrangian (Ray et al.
2019; Stooke et al. 2020). The Lagrange multipliers are the resources' shadow prices (Boyd & Vandenberghe 2004,
§5.6), see Section 8.
""")
code(r'''
sw = jload(RESULTS / "reward_sweep.json")
if sw:
    rows = []
    for k, v in sw["runs"].items():
        fam, cal = k.split("_")[0], k.split("_")[1]
        fam = {"S1": "S1 weighted sum (manuscript)", "S2": "S2 potential-based shaping",
               "S3": "S3 constrained MDP (Lagrangian)"}.get(fam, fam)
        rows.append({"run": k, "family": fam, "calibration": cal, "breach": v["breach"][0], "cost": v["cost"][0],
                     "mttc": v["mttc"][0]})
    R = pd.DataFrame(rows)
    B = pd.DataFrame([{"run": k, "calibration": k.split("/")[0], "policy": k.split("/")[1],
                       "breach": np.mean([x for kk, x in v.items() if kk.endswith("_breach")]),
                       "cost": np.mean([x for kk, x in v.items() if kk.endswith("_cost")])} for k, v in sw["baselines"].items()])
    display(R.groupby(["family", "calibration"])[["breach", "cost", "mttc"]].agg(["mean", "min", "max"]))
    fig, ax = plt.subplots(1, 2, figsize=(11, 3.6), sharey=True)
    for j, cal in enumerate(sorted(R.calibration.unique())):
        for i, fam in enumerate(sorted(R.family.unique())):
            g = R[(R.calibration == cal) & (R.family == fam)]
            ax[j].scatter(g.cost, g.breach, s=36, color=PAL[i], edgecolor="white", linewidth=1.5, label=fam)
        for _, b in B[B.calibration == cal].iterrows():
            ax[j].scatter([b.cost], [b.breach], marker="s", s=48, color=INK2, edgecolor="white")
            ax[j].annotate(b.policy, (b.cost, b.breach), xytext=(4, 4), textcoords="offset points", fontsize=8, color=INK2)
        ax[j].set_title(f"calibration: {cal}"); ax[j].set_xlabel("MTD cost per episode (normalised)"); ax[0].set_ylabel("Breach rate (fraction of episodes)")
    ax[0].legend(title="reward family", loc="upper right")
    plt.tight_layout(); plt.show()
''')

md("## 7. Measured MTD cost (step 05) and effect (step 06)")
code(r'''
rc = jload(RESOURCE_COSTS)
if rc:
    rows = rc.get("rows", rc if isinstance(rc, list) else [])
    df = pd.DataFrame(rows)
    show = [c for c in ["mech", "level", "context", "cc_cpu_s", "c2_bytes_s", "legit_unavail", "fc_param_writes_per_min", "c2_gap_s"] if c in df]
    display(df[show].groupby(["mech", "level"]).median(numeric_only=True))
em = jload(EFFECT_MATRIX)
if em:
    E = pd.DataFrame(em["rows"])
    piv = E.pivot_table(index="mech", columns="tech", values="achieved", aggfunc="mean")
    fig, ax = plt.subplots(figsize=(10, 0.35 * len(piv) + 1.5))
    im = ax.imshow(piv.to_numpy(dtype=float), cmap="Blues", vmin=0, vmax=1, aspect="auto")
    ax.set_xticks(range(piv.shape[1])); ax.set_xticklabels(piv.columns, rotation=35, ha="right")
    ax.set_yticks(range(piv.shape[0])); ax.set_yticklabels(piv.index); ax.grid(False)
    ax.set_xlabel("Attack technique"); ax.set_ylabel("MTD mechanism @ level")
    for (i, j), v in np.ndenumerate(piv.to_numpy(dtype=float)):
        if not np.isnan(v): ax.text(j, i, f"{v:.0%}", ha="center", va="center", fontsize=5, color="white" if v > 0.6 else INK)
    fig.colorbar(im, ax=ax, label="Share of runs in which the technique achieved its effect"); ax.set_title("Measured effect matrix (lower = MTD stopped it)")
    plt.tight_layout(); plt.show()
''')

md("""
## 8. Resource-constrained policy (step 07): shadow prices

Each resource k has a budget (a fraction of the all-mechanisms-at-maximum use). λ_k is the learned Lagrange
multiplier: the marginal value of one more unit of resource k. If λ_k is 0, that budget is slack.

All numbers are on **held-out runs** (never used in training), with the same random draws for every policy.
A policy counts only if it is **feasible** (mean use ≤ budget for every resource). The bar to beat at each budget is
the **best feasible static** intensity vector (no CTI), found by greedy search.
""")
code(r'''
pr = jload(POLICY_DIR / "multi_mtd_ppo_report.json")
if pr:
    rows = {}
    for b, v in pr["ppo"].items():
        g = v.get("breach_greedy") or {"mean": v["breach_mean"], "ci95": None}
        rows[b] = {"breach (deployed, greedy)": g["mean"], "±95% CI": g.get("ci95"),
                   "breach (stochastic)": (v.get("breach_stochastic") or {}).get("mean"),
                   "feasible share of seeds": v.get("feasible_share_greedy"),
                   "best feasible static": (pr["baselines"].get(f"best_feasible_static_f{b}") or {}).get("static", {}).get("breach"),
                   "Δ vs best static": v.get("vs_best_feasible_static"),
                   **{f"λ {k}": x for k, x in v["shadow_price_mean"].items()}}
    display(pd.DataFrame(rows).T)
    flat = {k: v for k, v in pr["baselines"].items() if "breach" in v}
    display(pd.DataFrame({k: {"breach": v["breach"], **v["resource_use"]} for k, v in flat.items()}).T)
    best = {k: v["levels"] for k, v in pr["baselines"].items() if k.startswith("best_feasible")}
    if best:
        display(pd.DataFrame(best))
    if pr.get("notes"):
        print("\n".join("- " + n for n in pr["notes"]))
    if pr.get("runs"):
        print({k: len(v) for k, v in pr["runs"].items()})
''')

md("## 9. Closed loop (step 08)")
code(r'''
cl = runs(CLOSED_LOOP_DIR)
if not cl:
    print("[not available yet] closed-loop runs")
else:
    n_all = len(cl)
    cl = [m for m in cl if m.get("valid_run", True)]          # errors / unfinished attacker are not "defended"
    print(f"{len(cl)} valid closed-loop runs of {n_all}")
    C = pd.DataFrame([{"run": m["run_id"], "scenario": m["scenario"], "policy": m["policy"], "context": m["context"],
                       "objective_reached": m.get("objective_reached"),
                       "skipped_windows": sum(e.get("skipped_windows", 0) for e in m["mtd_log"]),
                       "mtd_step_ms_p95": np.quantile([e.get("mtd_step_ms", 0) for e in m["mtd_log"]], 0.95) if m["mtd_log"] else None,
                       "mean_active": np.mean([len(e["applied"]) for e in m["mtd_log"]]) if m["mtd_log"] else 0,
                       "infer_ms_p95": np.quantile([e["infer_ms"] for e in m["mtd_log"]], 0.95) if m["mtd_log"] else None}
                      for m in cl])
    display(C.groupby("policy")[["objective_reached", "mean_active", "infer_ms_p95", "mtd_step_ms_p95",
                                 "skipped_windows"]].mean())
    display(C.pivot_table(index="scenario", columns="policy", values="objective_reached", aggfunc="mean"))
    m = next((m for m in cl[::-1] if m["policy"] == "ppo" and m["mtd_log"]), None)
    if m:
        L = pd.DataFrame([e["level_chosen"] for e in m["mtd_log"]])
        fig, ax = plt.subplots(figsize=(10, 3))
        im = ax.imshow(L.T.to_numpy(), aspect="auto", cmap="Blues", vmin=0, vmax=1, interpolation="nearest")
        ax.set_yticks(range(len(L.columns))); ax.set_yticklabels(L.columns); ax.grid(False)
        ax.set_xlabel("Time since capture start (s)"); ax.set_ylabel("MTD mechanism"); ax.set_title(f'Chosen intensity per mechanism, {m["run_id"]}')
        fig.colorbar(im, ax=ax, label="Level applied (0-1)"); plt.tight_layout(); plt.show()
''')

md("""
## 10. Resilience (step 09)

Performance curve Q(t) = Q_c2(t) · Q_int(t), with no weights (`tifs/metrics/resilience.py`):
Q_c2 is C2 continuity × delivery (heartbeat age against the 5 s failsafe; FC packets delivered), and Q_int is
1 until the real vehicle state is changed by the attack, 0 after.

| metric | definition | source |
|---|---|---|
| loss area | Σ(1 − Q)·dt over the attack horizon | resilience triangle, Bruneau et al. 2003 |
| R_norm | ΣQ·dt / Σ1·dt | performance ratio, Ouyang et al. 2012 |
| R_hrm | (Q(t_end) − Q_d)/(Q_0 − Q_d) | recovery/loss ratio, Henry & Ramirez-Marquez 2012 |
| t_detect, t_respond, t_recover | first detection, first active MTD, sustained return to 95 % of Q_0 | closed-loop log |

Reported as mean, p50 and p95 per policy (the p95 shows the bad tail).
""")
code(r'''
res = pd.read_csv(ANALYSIS / "resilience_metrics.csv") if (ANALYSIS / "resilience_metrics.csv").exists() else None
if res is None or res.empty:
    print("[not available yet] run step 09")
else:
    from tifs.metrics.resilience import summarise
    res["group"] = np.where(res.set == "closed_loop", res.policy.fillna("-"), res.set)
    cols = [c for c in ["loss_area", "R_norm", "R_hrm", "q_min", "t_detect_s", "t_respond_s", "t_recover_s", "objective_reached"] if c in res]
    res["objective_reached"] = res.get("objective_reached").astype(float) if "objective_reached" in res else np.nan
    display(summarise(res[["group"] + cols].to_dict("records"), ["group"]))
''')
code(r'''
if res is not None and not res.empty:
    groups = [g for g in ["none", "static_network", "static_all", "threshold", "ppo", "scenario", "single"] if g in set(res.group)]
    DIRS = {"single": SINGLE_DIR, "scenario": SCENARIO_DIR, "closed_loop": CLOSED_LOOP_DIR}
    per_group = {}
    for g in groups:
        curves = []
        for _, r in res[res.group == g].iterrows():
            s, mp = series_of(r.set, r.run_id), DIRS[r.set] / r.run_id / "meta.json"
            if s is None or not mp.exists(): continue        # run moved aside (failed / contaminated) since step 09
            m = json.loads(mp.read_text())
            if not m.get("t_attack_start"): continue
            a = int(m["t_attack_start"] - m["t_capture_start"])
            if a >= 10: curves.append(s.Q.to_numpy()[a - 10:a + 150])
        curves = [c for c in curves if len(c) > 20]
        if curves: per_group[g] = curves
    fig, ax = plt.subplots(figsize=(9, 3.6))
    for i, (g, curves) in enumerate(per_group.items()):
        n = int(np.median(list(map(len, curves))))           # runs differ in length: pad with NaN
        M = np.vstack([np.pad(c[:n].astype(float), (0, n - len(c[:n])), constant_values=np.nan) for c in curves])
        t = np.arange(n) - 10
        name = {"single": "single attacks, no MTD", "scenario": "scenarios, no MTD"}.get(g, f"closed loop: {g}")
        ax.plot(t, np.nanmean(M, 0), color=PAL[i], label=f"{name} (n={len(curves)})")
        ax.fill_between(t, np.nanquantile(M, 0.05, 0), np.nanquantile(M, 0.95, 0), color=PAL[i], alpha=0.12, lw=0)
    ax.axvline(0, color=INK2, lw=1, ls="--"); ax.text(0, 1.02, " attack starts", color=INK2, fontsize=8)
    ax.set_ylim(-0.02, 1.08); ax.set_xlabel("Time from first attack step (s)"); ax.set_ylabel("Mission quality Q(t) (0-1)")
    ax.legend(loc="lower left", ncol=3); ax.set_title("Mean performance curve (band: 5th-95th percentile of runs)")
    plt.tight_layout(); plt.show()
''')

md("""
## 11. Validity of weights and constants

`tools/weight_validity.py` (offline). Every weight or threshold is changed **one at a time**, everything else fixed.

* **A. Reward weights.** Main effect of each reward weight on breach, cost and P(defence), from the reward sweep.
  A weight is *decisive* when its effect is larger than the seed noise (2 × mean seed SD).
* **B. Resilience constants.** The conclusion drawn from the resilience metrics is the **ranking of attacks** by
  loss area. The test is whether that ranking survives the change (Spearman ρ against the default).
* **C. Network constants.** Medians and the largest per-run change of PDV p95, jitter p95, loss and clock steps.

The full list of constants, each with its basis (standard / measured / design choice), is in `docs/CONSTANTS_VALIDITY.md`.
""")
code(r'''
wv = jload(RESULTS / "weight_validity.json")
if not wv:
    print("[not available yet] results/weight_validity.json")
else:
    rw = wv["reward_weights"]
    if rw.get("available"):
        rows = []
        for fam, v in rw["families"].items():
            for f, per in v["factors"].items():
                for k, e in per.items():
                    rows.append({"family": fam, "weight": f, "outcome": k, "effect (range)": e["range"],
                                 "seed noise (2 SD)": e["seed_noise_2sd"], "decisive": e["decisive"],
                                 "by level": e["by_level"]})
        display(pd.DataFrame(rows))
        base = pd.DataFrame(rw["baselines"]).T[["breach", "cost", "pdef"]]
        fams = [f for f in rw["families"] if f.split("/")[0] in ("S1", "S2", "S3")]
        cals = sorted({f.split("/")[1] for f in fams})
        fig, ax = plt.subplots(1, len(cals), figsize=(5.5 * len(cals), 3.6), sharey=True)
        ax = np.atleast_1d(ax)
        for j, cal in enumerate(cals):
            for i, fam in enumerate(("S1", "S2", "S3")):
                t = pd.DataFrame(rw["families"].get(f"{fam}/{cal}", {}).get("table", []))
                if len(t):
                    ax[j].scatter(t.cost, t.breach, s=64, color=PAL[i], edgecolor="white", label=fam)
            for name in ("no_mtd", "static", "heuristic"):
                if f"{cal}/{name}" in base.index:
                    b = base.loc[f"{cal}/{name}"]
                    ax[j].scatter([b.cost], [b.breach], marker="s", s=48, color=INK2, edgecolor="white")
                    ax[j].annotate(name, (b.cost, b.breach), xytext=(4, 4), textcoords="offset points", fontsize=8, color=INK2)
            ax[j].set_title(f"calibration: {cal}"); ax[j].set_xlabel("MTD cost per episode (normalised)"); ax[j].legend()
        ax[0].set_ylabel("Breach rate (fraction of episodes)")
        fig.suptitle("Every weight setting of each reward family (one dot = one configuration, mean of seeds)")
        plt.tight_layout(); plt.show()
    rc = wv["resilience_constants"]
    if rc.get("available"):
        print(f"B. resilience constants: {rc['runs']} runs, default {rc['default']}")
        display(pd.DataFrame(rc["variants"]).T)
    nc = wv["network_constants"]
    if nc.get("available"):
        print(f"C. network constants: {len(nc['runs'])} runs, attack phase, default {nc['default']}")
        display(pd.DataFrame({k: {f"{c} {s}": e[s] for c, e in v.items() for s in ("median_variant", "max_abs_change")}
                              for k, v in nc["variants"].items()}).T)
''')

md("""
## 12. C2 latency, jitter and loss (active probe + captures)

From the 40-flow collection on, a probe in the GCS container (`cti/net_probe.py`) sends MAVLink TIMESYNC at 1 Hz and
a read-only COMMAND_LONG every 30 s on the wired and the Wi-Fi path; the round-trip time is measured on one clock.
Probe packets use fixed local ports and are left out of the defender's features and of the passive metrics
(`tifs/netprobe.py`).  Passive metrics per run and phase come from the captures (`tifs/metrics/network.py`):
heartbeat gaps, RFC 3550 jitter, RFC 5481 PDV, MAVLink sequence loss, throughput.  `results/net_probecheck.json`
compares 3 runs with and 3 without the probe.
""")
code(r'''
from tifs import netprobe
NET_DIRS = [Path(str(SCENARIO_DIR).replace("cti_campaigns", d)) for d in ("cti_flows40", "cti_probecheck_on")]
rtt = []
for base in NET_DIRS:
    for mf in sorted(base.glob("*/meta.json")) if base.exists() else []:
        meta = json.loads(mf.read_text())
        ta, tb = meta.get("t_attack_start"), meta.get("t_attack_end")
        for r in netprobe.read(mf.parent / "probe.jsonl"):
            if r.get("kind") in ("timesync", "command_ack"):
                ph = "pre" if not ta or r["t_send"] < ta else ("attack" if r["t_send"] < tb else "post")
                rtt.append({"run": meta["run_id"], "path": r["path"], "kind": r["kind"], "phase": ph, "rtt_ms": r["rtt_ms"]})
rtt = pd.DataFrame(rtt)
if rtt.empty:
    print("[not available yet] no probe data (the probe runs from the 40-flow collection on)")
else:
    ok = rtt[rtt.rtt_ms.notna()]
    tab = ok.groupby(["path", "kind", "phase"]).rtt_ms.describe(percentiles=[.5, .95, .99])[["count", "50%", "95%", "99%", "max"]]
    tab["loss_pct"] = rtt.groupby(["path", "kind", "phase"]).rtt_ms.apply(lambda s: 100 * s.isna().mean())
    tab.columns = ["n", "p50 (ms)", "p95 (ms)", "p99 (ms)", "max (ms)", "loss (%)"]
    display(tab.round(2))
    fig, ax = plt.subplots(1, 2, figsize=(11, 3.6), sharey=True)
    for k, path in enumerate(["wired", "wifi"]):
        for j, ph in enumerate(["pre", "attack", "post"]):
            x = np.sort(ok[(ok.path == path) & (ok.kind == "timesync") & (ok.phase == ph)].rtt_ms.to_numpy())
            if x.size:
                ax[k].step(x, np.arange(1, x.size + 1) / x.size, where="post", color=PAL[j],
                           label=f"{ {'pre': 'before attack', 'attack': 'during attack', 'post': 'after attack'}[ph]} (n={x.size})")
        ax[k].set_xlabel(f"TIMESYNC round-trip time, {'wired' if path == 'wired' else 'Wi-Fi C2'} path (ms)")
        ax[k].legend(loc="lower right")
    ax[0].set_ylabel("Cumulative fraction of probes")
    plt.show()
''')
code(r'''
rows = []
for base in NET_DIRS + [CLOSED_LOOP_DIR]:
    for f in sorted(base.glob("*/net_metrics.json")) if base.exists() else []:
        nm = json.loads(f.read_text())
        for ph, v in (nm.get("passive") or {}).items():
            rows.append({"set": base.name, "phase": ph, **{k: v.get(k) for k in
                         ("hb_gap_s_p95", "jitter_ms_p95", "pdv_ms_p95", "ipdv_ms_p95", "loss_pct", "wifi_kbps_mean")}})
        if nm.get("defence_loop"):
            rows.append({"set": base.name, "phase": "defence_loop", **nm["defence_loop"]})
nmdf = pd.DataFrame(rows)
if nmdf.empty:
    print("[not available yet] run tools/net_metrics.py runs <dirs>")
else:
    print("Per-run p95 values, median over runs (passive metrics from the captures; defence loop from closed-loop runs)")
    display(nmdf.groupby(["set", "phase"]).median(numeric_only=True).round(3))
    pc = jload(RESULTS / "net_probecheck.json")
    if pc:
        print("Probe check:", "probe does not change the experiment" if pc["probe_ok"] else pc["reasons"])
        display(pd.DataFrame({k: {m: pc[k][m] for m in ("runs", "steps", "steps_achieved", "hb_gap_s_max_per_run")}
                              for k in ("probe_on", "probe_off")}))
''')

# section 0, placed right after the title: latest overnight results (tools/overnight_view.py), with update time
C[1:1] = [nbf.v4.new_markdown_cell("## 0. Latest results (overnight 16 -> 17 Dec)\n\nStatus line (last update, work in "
                                   "progress), corrected PPO sweep v3, timing-race model, member-synchronised port-hop "
                                   "cost, budget sweep and flight closed loop (exploratory), CTI retrained on pooled "
                                   "wired + Wi-Fi data, Wi-Fi attacker path, decision log. Full sections 1-11 follow."),
          nbf.v4.new_code_cell(r'''
import importlib.util, pathlib
from IPython.display import HTML, display
_p = pathlib.Path("../tools/overnight_view.py").resolve()
_s = importlib.util.spec_from_file_location("overnight_view", _p); _ov = importlib.util.module_from_spec(_s); _s.loader.exec_module(_ov)
display(HTML(_ov.fragment(embed=True)))
'''.strip())]

nb = nbf.v4.new_notebook()
nb["cells"] = C
nb["metadata"]["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
OUT.parent.mkdir(parents=True, exist_ok=True)
nbf.write(nb, OUT)
print(OUT)
