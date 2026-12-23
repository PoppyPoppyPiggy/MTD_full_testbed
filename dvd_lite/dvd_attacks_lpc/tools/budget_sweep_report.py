#!/usr/bin/env python3
"""
Resource-resilience trade-off for the allow-listed Wi-Fi attacker (budget sweep, 2026-12-17).

Simulator (first_contact, pooled-CTI input): per budget, the pre-registered PPO seed and the best budget-feasible
static and threshold vectors; breach, resilience R and resource use (fraction of all-max use, the budget's unit),
overall and in flight.  Closed loop (flight, Wi-Fi member, pooled CTI, 4 scenarios): per budget and policy,
objective reached, R_norm (tifs.metrics.resilience on the run's C2 capture), resource use estimated from the levels
in force (the simulator's measured cost model, same unit), and when mechanisms came on (pre-emptive = in force in
the recon step, reactive = first switched on in a later step).

Resource unit: each resource as a fraction of its use with every mechanism at 1.0 (the budget's unit).  Legitimate
unavailability is measured per mechanism as 0/1 (port hopping makes the legitimate MAVLink or web endpoint
unreachable while on), so its fraction is the share of the two legitimate services cut off.  Closed-loop R:
mean over [attack start, attack end + 15 s] of q_c2(t) x (1 - legit unavailable(t)) x [objective not yet reached],
q_c2 = measured C2 continuity x delivery (tifs.metrics.resilience); the simulator's R is the same without q_c2.

Comparator definitions (stated in every output): "budget-feasible static / threshold" = the best vector the
simulator's search finds under the budget (both contexts).  In flight the Wi-Fi mechanisms are masked (failsafe),
so a vector made of Wi-Fi mechanisms switches nothing on in flight.  "All-max from recon" = threshold rule with
every mechanism at 1.0 (out of budget), rep 96.

usage: budget_sweep_report.py [--sweep ~/tifs/results/budget_sweep_fc] [--out ~/tifs/results/budget_sweep_fc/report]
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "mtd"), str(ROOT / "tools")]
from tifs.config import CLOSED_LOOP_DIR, LEVELS, MECHS, RESOURCES  # noqa: E402

BUDGETS = [0.25, 0.5, 0.75, 1.0]
REP = {0.25: 97, 0.5: 98, 0.75: 99, 1.0: 100}
OUT_SERIES = Path("/home/user/tifs/results/analysis/series/closed_loop")
COSTS = Path("/home/user/tifs/results/mtd_resource_costs.json")
POL_NAME = {"ppo": "PPO (pre-registered seed)", "static_all": "Budget-feasible static",
            "threshold": "Budget-feasible threshold", "allmax": "All-max from recon (out of budget)", "none": "No MTD"}
COLORS = {"ppo": "#257de0", "static_all": "#f47230", "threshold": "#00b894", "allmax": "#f2a600", "none": "#666666"}
RES_SHORT = {"cc_cpu_s": "CC CPU", "c2_bytes_s": "C2 bytes", "legit_unavail": "Legit unavail.",
             "fc_param_writes_per_min": "FC param writes"}


def sim_rows(sweep):
    rows = []
    for b in BUDGETS:
        f = sweep / f"b{b}" / "multi_mtd_ppo_report.json"
        if not f.exists():
            continue
        r = json.loads(f.read_text())
        frac = list(r["ppo"])[0]
        cands = {"ppo": (r["ppo"][frac].get("selected_median") or {}).get("heldout_eval"),
                 "static_all": r["baselines"][f"best_feasible_static_f{frac}"]["static"],
                 "threshold": r["baselines"][f"best_feasible_threshold_f{frac}"]["threshold"]}
        vec = {"static_all": r["baselines"][f"best_feasible_static_f{frac}"]["levels"],
               "threshold": r["baselines"][f"best_feasible_threshold_f{frac}"]["levels"]}
        seed = (r["ppo"][frac].get("selected_median") or {}).get("seed")
        for p, e in cands.items():
            if not e:
                continue
            fl = e.get("by_context", {}).get("flight", {})
            rows.append({"budget": b, "policy": p, "seed": seed if p == "ppo" else None,
                         "vector": None if p == "ppo" else ",".join(f"{k}={v}" for k, v in vec[p].items() if v),
                         "breach_all": e["breach"], "R_all": e.get("R"), "breach_flight": fl.get("breach"),
                         "R_flight": fl.get("R"), "feasible": e.get("feasible_all"),
                         **{f"use_flight_{k}": (fl.get("resource_use") or {}).get(k) for k in RESOURCES}})
    return pd.DataFrame(rows)


def cost_model():
    import multi_mtd_ppo as P
    U, _, _ = P.load_resources(COSTS, registered=True)       # the costs these policies were trained with
    scale = np.maximum(np.maximum(U["flight"][:, -1].sum(0), U["ground"][:, -1].sum(0)), 1e-9)
    return U["flight"], scale


def closed_rows(runs):
    from analyze_runs import one
    Uf, scale = cost_model()
    rows = []
    for b, pol, d in runs:
        m = json.loads((d / "meta.json").read_text())
        t0 = m["t_capture_start"]
        steps = m["steps"]
        ta = steps[0]["t_start"] - t0
        res = one(("closed_loop", str(d), False))
        rz = res.get("resilience", {}) if "error" not in res else {}
        ser = OUT_SERIES / f"{d.name}.csv"
        qc2 = pd.read_csv(ser).set_index("t_rel")["q_c2"] if ser.exists() else None
        t_end = int((m.get("t_attack_end") or m["t_capture_end"]) - t0) + 15
        t_last = steps[-1]["t_start"] - t0
        use, on_steps, first_on, q = [], [], None, []
        on_before = any(e["applied"] for e in m["mtd_log"] if e["t_rel"] < ta)
        for e in m["mtd_log"]:
            if e["t_rel"] < ta or e["t_rel"] > t_end:
                continue
            lv = np.array([e["applied"].get(k, 0.0) if isinstance(e["applied"], dict) else 0.0 for k in MECHS])
            j = [int(np.argmin(np.abs(np.array(LEVELS) - x))) for x in lv]
            uu = Uf[np.arange(len(MECHS)), j].sum(0) / scale
            use.append(uu)
            if first_on is None and lv.any():
                first_on = e["t_rel"] - ta
            # R as in the simulator, plus the measured C2 continuity x delivery:
            # Q(t) = q_c2(t) x (1 - legit unavailable(t)) x [objective not yet reached]
            w = int(e["t_rel"])
            c2 = float(qc2.get(w, 1.0)) if qc2 is not None else 1.0
            reached_by = bool(m["objective_reached"]) and e["t_rel"] >= t_last
            q.append(c2 * (1 - min(1.0, float(uu[RESOURCES.index("legit_unavail")]))) * (0.0 if reached_by else 1.0))
        for s in steps:
            a, z = s["t_start"] - t0, s["t_end"] - t0
            es = [e for e in m["mtd_log"] if a <= e["t_rel"] <= z]
            on = sorted({k for e in es for k, v in (e["applied"] or {}).items() if v and v > 0}) if es else []
            on_steps.append(f"{s['technique']}:{'+'.join(x[:8] for x in on) or '-'}")
        recon_on = bool(on_steps) and not on_steps[0].endswith(":-")
        u = np.mean(use, 0) if use else np.zeros(len(RESOURCES))
        rows.append({"budget": b, "policy": pol, "scenario": m["scenario"], "run_id": m["run_id"],
                     "reached": bool(m["objective_reached"]), "R": float(np.mean(q)) if q else None,
                     "R_norm_c2only": rz.get("R_norm"),
                     "first_on_s": None if first_on is None else round(first_on, 1),
                     "timing": "none" if first_on is None else ("always on (before attack)" if on_before else
                                                                ("pre-emptive (recon)" if recon_on else "reactive")),
                     "on_by_step": " | ".join(on_steps), **{f"use_{k}": float(x) for k, x in zip(RESOURCES, u)}})
    return pd.DataFrame(rows)


def find_runs():
    D = CLOSED_LOOP_DIR
    out = []
    for b, rep in REP.items():
        for pol in ("ppo", "static_all", "threshold"):
            for d in sorted(D.glob(f"*_flight_{pol}_wifi_r{rep}")):
                if (d / "meta.json").exists():
                    out.append((b, pol, d))
    for pol, tag in (("threshold", "allmax"), ("none", "none")):
        for d in sorted(D.glob(f"*_flight_{pol}_wifi_r96")):
            if (d / "meta.json").exists():
                out.append(("out", tag, d))
    return out


def figures(S, C, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.edgecolor": "#666666", "axes.labelcolor": "#191919", "xtick.color": "#666666",
                         "ytick.color": "#666666", "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.6})
    figs = []
    fig, axs = plt.subplots(1, 3, figsize=(11, 3.4))
    for ax, (col, yl, src) in zip(axs, (("breach_flight", "Breach rate, flight (simulator)", S),
                                         ("reached", "Objective reached, flight (closed loop)", C),
                                         ("R", "Resilience R, flight", None))):
        for p in ("ppo", "static_all", "threshold"):
            if col == "reached":
                g = C[C.policy == p].groupby("budget").reached.mean() if len(C) else pd.Series(dtype=float)
            elif col == "R":
                g = S[S.policy == p].set_index("budget").R_flight if len(S) else pd.Series(dtype=float)
            else:
                g = S[S.policy == p].set_index("budget")[col] if len(S) else pd.Series(dtype=float)
            g = g[[x for x in g.index if x != "out"]] if len(g) else g
            if len(g):
                ax.plot(g.index.astype(float), g.values, marker="o", ms=5, lw=2, color=COLORS[p], label=POL_NAME[p])
        if col == "reached" and len(C):
            am = C[C.policy == "allmax"].reached.mean()
            if not np.isnan(am):
                ax.axhline(am, color=COLORS["allmax"], lw=2, ls="--", label=POL_NAME["allmax"])
        ax.set_xlabel("Resource budget (fraction of all-max use)")
        ax.set_ylabel(yl)
        ax.set_ylim(-0.03, 1.03)
        ax.set_xticks(BUDGETS)
    axs[0].legend(frameon=False, fontsize=8, loc="lower left")
    axs[1].legend(frameon=False, fontsize=8, loc="lower left")
    fig.suptitle("Allow-listed Wi-Fi attacker: breach and resilience vs. resource budget", fontsize=10)
    fig.tight_layout()
    f = out / "fig_budget_breach_R.png"
    fig.savefig(f, dpi=200)
    figs.append(f)
    plt.close(fig)
    if len(C):
        fig, axs = plt.subplots(1, 4, figsize=(12, 3.2), sharey=True)
        for ax, k in zip(axs, RESOURCES):
            for p in ("ppo", "static_all", "threshold", "allmax"):
                g = C[C.policy == p]
                if len(g):
                    ax.scatter(g[f"use_{k}"], 1 - g.reached.astype(float) + np.random.default_rng(0).uniform(-.04, .04, len(g)),
                               s=40, color=COLORS[p], edgecolor="white", linewidth=1, label=POL_NAME[p])
            ax.set_xlabel(f"{RES_SHORT[k]} (fraction of all-max)")
        axs[0].set_ylabel("Attack stopped (1) / reached (0)")
        axs[0].legend(frameon=False, fontsize=7, loc="center right")
        fig.suptitle("Closed loop, flight: resource use against outcome, per run (estimated from levels in force)", fontsize=10)
        fig.tight_layout()
        f = out / "fig_budget_resource_outcome.png"
        fig.savefig(f, dpi=200)
        figs.append(f)
        plt.close(fig)
    return figs


def html(S, C, figs, out):
    note = __doc__.split("Comparator definitions (stated in every output):")[1].split("usage:")[0].strip()
    parts = ["<!DOCTYPE html><html><head><meta charset='utf-8'><title>Budget sweep</title><style>",
             "body{font-family:system-ui,sans-serif;margin:24px;color:#191919;background:#f9f9f9}",
             "table{border-collapse:collapse;font-size:12px;background:#fff;margin:8px 0 24px}",
             "td,th{border:1px solid #ddd;padding:4px 6px;text-align:right}th{background:#f0f0f0}",
             "td.l{text-align:left}img{max-width:100%;background:#fff;margin:8px 0}p.n{color:#666;font-size:13px}",
             "</style></head><body><h1>Resource-resilience trade-off: allow-listed Wi-Fi attacker</h1>",
             f"<p class='n'>{note}</p>"]
    for f in figs:
        parts.append(f"<img src='{f.name}' alt='{f.stem}'>")
    parts.append("<h2>Simulator (first_contact, held-out runs)</h2>")
    parts.append(S.round(3).to_html(index=False, na_rep="-") if len(S) else "<p>pending</p>")
    if len(C):
        agg = C.groupby(["budget", "policy"]).agg(runs=("reached", "size"), reached=("reached", "sum"),
                                                  R=("R", "mean"),
                                                  **{f"use_{k}": (f"use_{k}", "mean") for k in RESOURCES}).reset_index()
        parts.append("<h2>Closed loop, flight (per budget and policy)</h2>" + agg.round(3).to_html(index=False))
        parts.append("<h2>Closed loop runs</h2>" + C.round(3).to_html(index=False, na_rep="-"))
    parts.append("</body></html>")
    (out / "index.html").write_text("\n".join(parts))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sweep", default="/home/user/tifs/results/budget_sweep_fc")
    ap.add_argument("--out", default="/home/user/tifs/results/budget_sweep_fc/report")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    S = sim_rows(Path(a.sweep))
    C = closed_rows(find_runs())
    S.to_csv(out / "sim_table.csv", index=False)
    C.to_csv(out / "closed_loop_runs.csv", index=False)
    figs = figures(S, C, out)
    html(S, C, figs, out)
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(S.round(3).to_string(index=False))
        if len(C):
            print(C.drop(columns=["run_id", "on_by_step"]).round(3).to_string(index=False))
    print("->", out)


if __name__ == "__main__":
    main()
