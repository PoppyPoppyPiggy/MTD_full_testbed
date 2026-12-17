#!/usr/bin/env python3
"""
All paper figures from the result files, in the IEEE style (tifs/plotting) with the marking rules of
docs/FIGURE_RULES.md, plus a gallery page.

    python tools/make_figures.py [--out ~/tifs/results/figures_ieee] [--copy-to /mnt/c/Users/user/Desktop/tifs_view]

Writes figNN_<name>.png (600 dpi) + .pdf per figure, captions.json, and figures_gallery.html (large view, figure
number + caption, click to open the full-resolution PNG).  A figure whose input does not exist yet is skipped
and listed in the gallery as pending.
"""
from __future__ import annotations

import argparse
import base64
import glob
import html
import json
import re
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.plotting import annotate as A  # noqa: E402
from tifs.plotting import style as S  # noqa: E402

S.use()
import matplotlib.pyplot as plt  # noqa: E402

from tifs.config import CLOSED_LOOP_DIR, DATA, RESULTS  # noqa: E402
from tifs.flow_graph import FLOWS, branch_points  # noqa: E402

MODELS = ["rf", "xgb", "minirocket", "gru", "tcn", "transformer"]
MODEL_NAME = {"rf": "RF two-stage", "xgb": "XGBoost", "minirocket": "MiniRocket", "gru": "GRU", "tcn": "Causal TCN",
              "transformer": "Causal Transformer"}
SHORT = {"recon_scan": "recon", "mavlink_fingerprint": "fingerprint", "cc_bruteforce": "cc_brute",
         "param_extract": "param", "mission_extract": "mission", "battery_spoof": "batt_spoof",
         "flight_termination": "terminate", "waypoint_inject": "waypoint", "mode_inject": "mode", "link_flood": "flood"}
MECHS = ["ip_shuffle", "mav_port_hop", "mav_decoy", "web_port_hop", "rate_limit", "src_quarantine",
         "fc_stream_div", "wifi_psk_rot", "wifi_chan_hop"]
FIGS = []          # (stem, title, caption) or (None, title, why pending)


def jload(p):
    try:
        return json.loads(Path(p).read_text())
    except Exception:  # noqa: BLE001
        return None


def figure(name, title, caption):
    def deco(fn):
        def run(out):
            try:
                fig = fn()
            except FileNotFoundError as e:
                FIGS.append((None, title, f"pending: {e}"))
                return
            if fig is None:
                FIGS.append((None, title, "pending: input not available yet"))
                return
            stem = out / f"fig_{name}"          # stable file names; the gallery numbers figures in order
            S.save(fig, stem)
            FIGS.append((stem, title, caption))
        run.__name__ = fn.__name__
        return run
    return deco


# ------------------------------------------------------------------------------------------------ figures
@figure("flow_tree", "Attack flows and branch points",
        "The 40 attack flows (39 paths of the technique graph and SC7) as a prefix tree over technique steps. "
        "★ marks a branch point (the next technique differs between flows sharing the prefix); bold labels are the "
        "seven fixed scenarios SC1-SC7.")
def fig_flow_tree():
    flows = sorted(FLOWS.items(), key=lambda kv: kv[1])
    ypos = {fid: i for i, (fid, _) in enumerate(flows)}
    node_y = {}
    for k in range(1, 6):
        for fid, p in flows:
            if len(p) >= k:
                node_y.setdefault(p[:k], []).append(ypos[fid])
    bp = branch_points()
    fig, ax = S.figure("double", 1.05)
    ax.grid(False)
    mid = (len(flows) - 1) / 2
    for pre, ys in node_y.items():
        x, y = len(pre), float(np.mean(ys))
        px, py = (len(pre) - 1, float(np.mean(node_y[pre[:-1]]))) if len(pre) > 1 else (0, mid)
        ax.plot([px, px + 0.5, x], [py, y, y], color="#555555", lw=0.6, marker="", ls="-", zorder=1)
        if pre in bp:
            ax.scatter([x], [y], **A.STAR)
            ax.text(x - 0.05, y - 0.45, SHORT[pre[-1]], ha="right", va="bottom", fontsize=6, color="#333333")
        else:
            ax.scatter([x], [y], s=6, color="#555555", zorder=3)
    ax.scatter([0], [mid], **A.STAR)
    ax.text(-0.1, mid, "START", ha="right", va="center", fontsize=7)
    for fid, p in flows:
        sc = fid.startswith("SC")
        ax.text(len(p) + 0.1, ypos[fid], f"{fid.split('_')[0]}: " + " > ".join(SHORT[t] for t in p), va="center",
                fontsize=5.6, fontweight="bold" if sc else "normal")
    ax.set_xlim(-0.7, 9.3)
    ax.set_ylim(len(flows), -1)
    ax.set_yticks([])
    ax.set_xticks(range(6))
    ax.tick_params(top=False, right=False)
    ax.spines["left"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["top"].set_visible(False)
    S.label(ax, "Attack step index", "")
    return fig


@figure("ident_by_steps", "Scenario identification vs. steps seen (7 fixed scenarios)",
        "Scenario identification accuracy of the two-stage RF when k attack steps have been observed, protocol P1 "
        "(train on augmented flows, test on measured runs) and P3 (cross-validation over measured runs), against "
        "the prefix bound (best accuracy from the technique sequence alone). ★: turning point of each curve "
        "(maximum distance to the chord, Kneedle); ▲: best accuracy.")
def fig_ident_steps():
    rep = jload(RESULTS / "cti_scenario_eval" / "scenario_eval_report.json")
    if not rep:
        return None
    fig, ax = S.figure("single", 0.78)
    p3 = rep["P3_aug_plus_real_cv"]
    ks = sorted(p3["scenario_prefix_oracle_by_steps_seen"], key=int)
    x = np.array([int(k) + 1 for k in ks])
    ax.plot(x, [p3["scenario_prefix_oracle_by_steps_seen"][k] for k in ks], color="black", ls="--", marker="",
            label="Prefix bound")
    for i, (key, name) in enumerate((("P1_aug_to_real", "RF, P1 (aug. → measured)"), ("P3_aug_plus_real_cv", "RF, P3 (CV)"))):
        acc = rep[key]["scenario_acc_by_steps_seen"]
        y = np.array([acc[k] for k in ks])
        ax.plot(x, y, **S.series(i), label=name)
        A.mark_inflections(ax, x, y, method="knee")
        A.mark_extrema(ax, x, y, ("max",))
    ax.set_xticks(x)
    ax.set_ylim(0, 1.08)
    S.label(ax, "Attack steps seen", "Scenario identification accuracy")
    ax.legend(loc="upper left")
    return fig


def flow40_reports():
    return [(d.name, jload(d / "flow40_report.json")) for d in sorted(RESULTS.glob("flow40_eval_*"))
            if (d / "flow40_report.json").exists()]


def eval_rows():
    rows = []
    for d in sorted(RESULTS.glob("flow40_eval_*")):
        proto, fold = None, None
        for ln in (d / "flow40_eval.log").read_text(errors="replace").splitlines() if (d / "flow40_eval.log").exists() else []:
            if ln.startswith("== real"):
                proto = "real"
            elif ln.startswith("== aug"):
                proto = "aug"
            m = re.match(r"\s*fold (\d+)", ln)
            if m:
                fold = int(m.group(1))
            m = re.search(r"(\w+)\s+seed (\d+): acc ([\d.]+) final ([\d.]+) ece ([\d.]+)->([\d.]+)", ln)
            if m and proto:
                rows.append({"run": d.name, "proto": proto, "fold": fold, "model": m.group(1), "seed": int(m.group(2)),
                             "acc": float(m.group(3)), "final": float(m.group(4)), "ece_raw": float(m.group(5)),
                             "ece_cal": float(m.group(6))})
    return pd.DataFrame(rows)


@figure("ident_models", "40-flow identification by model and steps seen",
        "Flow identification accuracy (40 classes) by attack steps seen for each model, mean and 95 % CI over "
        "folds × seeds (n in legend); dashed: prefix bound. Series differ in colour, marker and line style. "
        "★: turning point (Kneedle) of the best model.")
def fig_ident_models():
    reps = flow40_reports()
    if not reps:
        return None
    name, rep = reps[-1]
    proto = "real" if "real" in rep["protocols"] else next(iter(rep["protocols"]))
    pm = rep["protocols"][proto]["per_model"]
    steps = sorted({int(k) for o in pm.values() for k in o["by_step"]})
    fig, ax = S.figure("single", 0.85)
    any_m = next(iter(pm.values()))
    ax.plot(steps, [any_m["by_step"][str(k)]["prefix_bound"]["mean"] for k in steps], color="black", ls="--",
            marker="", label="Prefix bound")
    best = max(pm, key=lambda m: pm[m]["acc"]["mean"])
    for m in [x for x in MODELS if x in pm]:
        mu = np.array([pm[m]["by_step"].get(str(k), {}).get("acc", {}).get("mean", np.nan) for k in steps])
        sd = np.array([pm[m]["by_step"].get(str(k), {}).get("acc", {}).get("sd", 0) for k in steps])
        n = pm[m]["n_evals"]
        hw = 1.96 * sd / np.sqrt(max(1, n))
        kw = S.series(0, m, MODELS)
        ax.plot(steps, mu, **kw, label=f"{MODEL_NAME[m]} (n={n})")
        ax.fill_between(steps, mu - hw, mu + hw, color=kw["color"], alpha=0.15, lw=0)
        if m == best:
            A.mark_inflections(ax, steps, mu, method="knee")
    ax.set_xticks(steps)
    ax.set_ylim(0, 1.05)
    S.label(ax, "Attack steps seen", "Flow identification accuracy")
    ax.legend(loc="upper left", fontsize=5.5, ncol=1)
    return fig


@figure("model_comparison", "Model comparison (40 flows)",
        "Accuracy over all attack windows and final-decision accuracy per model; bars: mean, error bars: 95 % "
        "t-interval over folds × seeds. Stars: paired t-test of each model against the RF baseline over fold means "
        "(* p<0.05, ** p<0.01, *** p<0.001). Hatching repeats the series order for greyscale print.")
def fig_model_bars():
    df = eval_rows()
    if df.empty:
        return None
    proto = "real" if "real" in set(df.proto) else df.proto.iloc[0]
    d = df[df.proto == proto]
    models = [m for m in MODELS if m in set(d.model)]
    metrics = [("acc", "All attack windows"), ("final", "Final decision")]
    fig, ax = S.figure("double", 0.34)
    w = 0.8 / len(models)
    top = 0
    for j, (met, _) in enumerate(metrics):
        for i, m in enumerate(models):
            mu, hw = A.ci95(d[d.model == m][met])
            xpos = j + (i - (len(models) - 1) / 2) * w
            ax.bar(xpos, mu, w * 0.92, yerr=hw, color=S.color_for(m, MODELS), hatch=S.hatch_for(i),
                   edgecolor="black", linewidth=0.4, error_kw=dict(lw=0.6), label=MODEL_NAME[m] if j == 0 else None)
            top = max(top, mu + hw)
            if m != "rf" and "rf" in models:
                a = d[d.model == m].groupby("fold")[met].mean()
                b = d[d.model == "rf"].groupby("fold")[met].mean()
                common = a.index.intersection(b.index)
                if len(common) >= 2:
                    _, p = A.paired_test(a[common], b[common])
                    if p < 0.05:
                        ax.text(xpos, mu + hw + 0.01, A.p_stars(p), ha="center", va="bottom", fontsize=6)
    ax.set_xticks(range(len(metrics)), [n for _, n in metrics])
    ax.set_ylim(0, min(1.1, top + 0.15))
    ax.tick_params(axis="x", top=False)
    S.label(ax, "", f"Flow identification accuracy (protocol {proto})")
    ax.legend(ncol=6, loc="upper center", bbox_to_anchor=(0.5, 1.22), fontsize=6)
    return fig


@figure("confusion", "Confusion matrix (7 fixed scenarios, P3)",
        "Row-normalised confusion matrix of the scenario decided at the last attack window of every measured run "
        "(protocol P3). Diagonal: correctly identified share.")
def fig_confusion():
    f = RESULTS / "cti_scenario_eval" / "P3_predictions.csv"
    if not f.exists():
        return None
    import seaborn as sns
    p = pd.read_csv(f, usecols=["run_id", "w", "latest_step", "scenario", "pred_scenario"])
    p = p[p.latest_step >= 0].sort_values("w").groupby("run_id").tail(1)
    labs = sorted(set(p.scenario) | set(p.pred_scenario))
    cm = pd.crosstab(p.scenario, p.pred_scenario).reindex(index=labs, columns=labs, fill_value=0)
    cmn = cm.div(cm.sum(1).replace(0, 1), axis=0)
    short = [x.split("_")[0] for x in labs]
    fig, ax = S.figure("single", 0.9)
    sns.heatmap(cmn, ax=ax, cmap="Greys", vmin=0, vmax=1, annot=cm.values, fmt="d", annot_kws={"size": 6},
                cbar_kws={"label": "Share of the true scenario's runs"}, linewidths=0.3, linecolor="white",
                xticklabels=short, yticklabels=short, square=True)
    ax.grid(False)
    ax.tick_params(top=False, right=False)
    S.label(ax, "Predicted scenario", "True scenario")
    return fig


@figure("reliability", "Reliability of P(scenario)",
        "Reliability diagram of the top-scenario probability (protocols P1 and P3, 7 fixed scenarios); "
        "marker area ∝ number of windows in the bin; dotted: perfect calibration. ECE in the legend.")
def fig_reliability():
    rep = jload(RESULTS / "cti_scenario_eval" / "scenario_eval_report.json")
    if not rep:
        return None
    fig, ax = S.figure("single", 0.9)
    ax.plot([0, 1], [0, 1], color="black", ls=":", marker="", lw=0.8, label="Perfect calibration")
    for i, (key, name) in enumerate((("P1_aug_to_real", "P1"), ("P3_aug_plus_real_cv", "P3"))):
        c = rep[key]["calibration_scenario"]
        b = np.array(c["reliability"], float)
        kw = S.series(i)
        ax.plot(b[:, 0], b[:, 1], color=kw["color"], ls=kw["linestyle"], marker="", label=f"{name} (ECE {c['ece']:.2f})")
        ax.scatter(b[:, 0], b[:, 1], s=8 + 60 * b[:, 2] / b[:, 2].max(), color=kw["color"], marker=kw["marker"],
                   edgecolor="white", linewidth=0.4, zorder=4)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_aspect("equal")
    S.label(ax, "Predicted probability of the top scenario", "Observed accuracy")
    ax.legend(loc="upper left")
    return fig


def series_runs(kind="scenario"):
    out = []
    for f in sorted(glob.glob(str(RESULTS / "analysis" / "series" / kind / "*.csv"))):
        js = jload(f[:-4] + ".json") or {}
        ph = {r["phase"]: r.get("duration_s") for r in js.get("network", [])}
        out.append((Path(f).stem, pd.read_csv(f), ph, js))
    return out


@figure("link_ecdf", "C2 link delay variation and jitter",
        "Empirical CDFs over 1 s windows of all measured scenario runs, before vs. during the attack: (a) median "
        "packet delay variation (RFC 5481) of the FC → C2 stream, (b) RFC 3550 interarrival jitter. Dashed "
        "vertical lines: 95th percentiles.")
def fig_link_ecdf():
    runs = series_runs()
    if not runs:
        return None
    vals = {("pdv_ms_p50", "pre"): [], ("pdv_ms_p50", "attack"): [], ("jitter_ms", "pre"): [], ("jitter_ms", "attack"): []}
    for _, s, ph, _ in runs:
        pre = ph.get("pre") or 0
        att = ph.get("attack") or 0
        t = s["t_rel"]
        for col in ("pdv_ms_p50", "jitter_ms"):
            vals[(col, "pre")] += s.loc[t < pre, col].dropna().tolist()
            vals[(col, "attack")] += s.loc[(t >= pre) & (t < pre + att), col].dropna().tolist()
    fig, axs = S.figure("double", 0.36, 1, 2)
    for ax, col, xl, L in ((axs[0], "pdv_ms_p50", "Packet delay variation, per-second median (ms)", "a"),
                           (axs[1], "jitter_ms", "Interarrival jitter, RFC 3550 (ms)", "b")):
        for i, ph in enumerate(("pre", "attack")):
            kw = S.series(i)
            A.ecdf(ax, vals[(col, ph)], label=f"{'Before attack' if ph == 'pre' else 'During attack'} "
                   f"(n={len(vals[(col, ph)])} s)", color=kw["color"], linestyle=kw["linestyle"])
        ax.set_ylim(0, 1.01)
        S.label(ax, xl, "Cumulative fraction of 1 s windows")
        ax.legend(loc="lower right")
        S.panel(ax, L)
    return fig


@figure("phase_p95", "Link metrics per phase",
        "Per-run 95th percentiles of heartbeat gap, jitter and PDV, before / during / after the attack (measured "
        "scenario runs; box: IQR, whiskers 1.5 IQR, points: runs). Stars: Wilcoxon signed-rank test, before vs. "
        "during, paired by run.")
def fig_phase_p95():
    f = RESULTS / "analysis" / "network_metrics.csv"
    if not f.exists():
        return None
    import seaborn as sns
    n = pd.read_csv(f)
    n = n[(n.set == "scenario") & n.phase.isin(["pre", "attack", "post"])]
    mets = [("hb_gap_s_p95", "Heartbeat gap p95 (s)"), ("jitter_ms_p95", "Jitter p95 (ms)"), ("pdv_ms_p95", "PDV p95 (ms)")]
    fig, axs = S.figure("double", 0.32, 1, 3)
    order = ["pre", "attack", "post"]
    for k, (ax, (col, yl)) in enumerate(zip(axs, mets)):
        sns.boxplot(data=n, x="phase", y=col, order=order, ax=ax, color="white", linewidth=0.6, fliersize=0, width=0.55)
        sns.stripplot(data=n, x="phase", y=col, order=order, ax=ax, size=2, color="#0072B2", alpha=0.6, jitter=0.15)
        w = n.pivot_table(index="run_id", columns="phase", values=col).dropna(subset=["pre", "attack"])
        if len(w) >= 6:
            _, p = A.paired_test(w["pre"], w["attack"])
            A.sig_bracket(ax, 0, 1, float(np.nanmax(n[col])) * 1.03, p, h=float(np.nanmax(n[col])) * 0.03)
        ax.set_xticks(range(3), ["Before", "During", "After"])
        ax.tick_params(axis="x", top=False)
        S.label(ax, "Attack phase", yl)
        S.panel(ax, "abc"[k])
    return fig


@figure("resilience_curve", "Resilience curve of a measured run",
        "Mission quality Q(t) (C2 continuity × integrity, tifs/metrics/resilience.py) of the measured run with the "
        "largest degradation. Shaded: resilience loss area against nominal Q = 1 (Bruneau et al., 2003); bands: "
        "phases; ▼: minimum; ★: attack start and recovery.")
def fig_resilience():
    runs = series_runs()
    if not runs:
        return None
    rm = pd.read_csv(RESULTS / "analysis" / "resilience_metrics.csv") if (RESULTS / "analysis" / "resilience_metrics.csv").exists() else None
    pick = None
    if rm is not None and "q_min" in rm:
        r = rm[rm.set == "scenario"].sort_values("q_min").head(1)
        if len(r):
            pick = r.iloc[0]
    name, s, ph, js = next(((n, s, p, j) for n, s, p, j in runs if pick is not None and n == pick.run_id), runs[0])
    pre, att = ph.get("pre") or 0, ph.get("attack") or 0
    fig, ax = S.figure("single", 0.7)
    A.phases(ax, [("pre", 0, pre), ("attack", pre, pre + att), ("post", pre + att, float(s.t_rel.max()))])
    t_rec = None
    if pick is not None and pd.notna(pick.get("t_recover_s")):
        t_rec = pre + float(pick["t_recover_s"])
    A.resilience(ax, s.t_rel, s.Q, t_attack=pre, t_recover=t_rec, color="#0072B2", marker="", lw=1.0, label="Q(t)")
    ax.set_ylim(-0.05, 1.15)
    S.label(ax, "Time since capture start (s)", "Mission quality Q(t) (0-1)")
    ax.legend(loc="lower left", fontsize=6)
    ax.set_title(name.split("_", 1)[1].replace("_", " "), fontsize=7)
    return fig


@figure("mtd_raster", "MTD actions over time (closed loop)",
        "Level applied by each MTD mechanism in every 1 s decision of a closed-loop run (event raster; darker = "
        "stronger). Bands: attack steps; ★: first MTD action after detection.")
def fig_mtd_raster():
    metas = sorted(Path(CLOSED_LOOP_DIR).glob("*/meta.json"), key=lambda p: p.stat().st_mtime) if Path(CLOSED_LOOP_DIR).exists() else []
    metas = [m for m in metas if (jload(m) or {}).get("policy") == "ppo"] or metas
    if not metas:
        return None
    m = jload(metas[-1])
    log = m.get("mtd_log") or []
    if not log:
        return None
    T = max(e["t_rel"] for e in log) + 1
    M = np.zeros((len(MECHS), T))
    for e in log:
        for j, mech in enumerate(MECHS):
            v = (e.get("applied") or {}).get(mech)
            M[j, e["t_rel"]] = float(v) if isinstance(v, (int, float)) else (1.0 if v else 0.0)
    fig, ax = S.figure("double", 0.3)
    im = ax.imshow(M, aspect="auto", cmap="Greys", vmin=0, vmax=1, interpolation="nearest", extent=(0, T, len(MECHS) - 0.5, -0.5))
    t0 = m["t_capture_start"]
    for i, st in enumerate(m.get("steps") or []):          # attack steps: dotted start line, name on top
        a = st["t_start"] - t0
        ax.axvline(a, color=S.OKABE_ITO[1], lw=0.7, ls=":", zorder=3)
        ax.text(a, 1.01, SHORT.get(st["technique"], st["technique"]), transform=ax.get_xaxis_transform(),
                ha="left", va="bottom", fontsize=5.5, color=S.OKABE_ITO[1], rotation=30)
    first = next((e for e in log if e.get("applied")), None)
    if first:
        j = next((k for k, mech in enumerate(MECHS) if (first["applied"] or {}).get(mech)), 0)
        ax.scatter([first["t_rel"]], [j], **A.STAR)
    ax.set_yticks(range(len(MECHS)), MECHS)
    ax.grid(False)
    ax.tick_params(top=False, right=False)
    cb = fig.colorbar(im, ax=ax, fraction=0.025, pad=0.01)
    cb.set_label("Level applied (0-1)")
    S.label(ax, "Time since capture start (s)", "MTD mechanism")
    ax.set_title(f"{m.get('scenario')}, policy {m.get('policy')}", fontsize=7, pad=14)
    return fig


@figure("ppo_breach", "Breach rate and resource use of MTD policies",
        "Policies evaluated on held-out runs against an attacker that re-discovers the target every 60 s. "
        "(a) Breach rate (share of 140 episodes in which every kill-chain step succeeded); (b) share of legitimate "
        "requests made unavailable, against the resource budget. PPO-Lagrangian: greedy policy, mean and 95 % CI "
        "over 3 seeds; static: best feasible fixed configuration per budget; dotted: no MTD.")
def fig_ppo():
    p = RESULTS / "multi_mtd_rediscover60" / "multi_mtd_ppo_report.json"
    rep = jload(p) or jload(RESULTS / "multi_mtd" / "multi_mtd_ppo_report.json")
    if not rep:
        return None
    bud = sorted(rep["ppo"], key=float)
    x = np.array([float(b) for b in bud])

    def static(b):
        e = rep["baselines"].get(f"best_feasible_static_f{b}", {})
        return e.get("static", e)
    fig, axs = S.figure("double", 0.34, 1, 2)
    for ax, L, get_p, get_s, yl in (
            (axs[0], "a", lambda s: s["greedy"]["breach"], lambda e: e.get("breach"), "Breach rate"),
            (axs[1], "b", lambda s: s["greedy"]["resource_use"]["legit_unavail"],
             lambda e: e.get("resource_use", {}).get("legit_unavail"), "Legitimate requests unavailable (fraction)")):
        g = [[get_p(s) for s in rep["ppo"][b]["seeds"]] for b in bud]
        mu = np.array([A.ci95(v)[0] for v in g])
        hw = np.array([A.ci95(v)[1] for v in g])
        ax.errorbar(x, mu, yerr=hw, **S.series(0), label="PPO-Lagrangian (greedy)")
        ax.plot(x, [get_s(static(b)) for b in bud], **S.series(1), label="Best feasible static")
        if L == "a":
            ax.axhline(rep["baselines"]["no_mtd"]["breach"], color="black", ls=":", lw=0.8, label="No MTD")
            ax.set_ylim(-0.05, 1.1)
        else:
            ax.set_ylim(bottom=0)
        ax.set_xticks(x)
        S.label(ax, "Resource budget (fraction of maximum use)", yl)
        S.panel(ax, L)
        ax.legend(loc="center right" if L == "a" else "upper right", fontsize=6)
    return fig


@figure("attacker_profiles", "MTD policies against reactive attackers",
        "Breach rate (a; Wilson 95 % CI) and resilience index R (b; mean, 95 % t-interval) of each defender "
        "policy against attacker A1 (scripted), A2 (retries after re-discovery, then switches branch at the "
        "40-flow graph's branch points) and A3 (A2 plus best response in scenario × start delay). Budget 0.25; "
        "held-out runs × 20 repetitions; static vectors searched greedily against A1 or A2 on the training runs; "
        "PPO trained against A1. Stars: PPO vs. the best static searched against A2 (A1: against A1) on common "
        "random numbers "
        "(A1/A2: exact McNemar for breach, Wilcoxon signed-rank for R; A3: Fisher exact / Mann-Whitney U); "
        "every significant difference here is in favour of the static policy.")
def fig_attacker():
    rep = jload(RESULTS / "attacker_compare" / "attacker_compare.json")
    if not rep:
        return None
    profs = [p for p in ("A1", "A2", "A3") if p in rep["profiles"]]
    pols = [("no_mtd", "No MTD"), ("best_static_f0.25", "Best static (searched vs. A1)"),
            ("best_static_A2_f0.25", "Best static (searched vs. A2)"), ("ppo_f0.25_s0", "PPO s0"),
            ("ppo_f0.25_s1", "PPO s1"), ("ppo_f0.25_s2", "PPO s2")]
    pols = [(k, n) for k, n in pols if k in rep["profiles"][profs[0]]]
    fig, axs = S.figure("double", 0.34, 1, 2)
    w = 0.8 / len(pols)
    for ax, met, yl, L in ((axs[0], "breach", "Breach rate", "a"), (axs[1], "R", "Resilience index R (0-1)", "b")):
        for i, (k, n) in enumerate(pols):
            for j, p in enumerate(profs):
                s = rep["profiles"][p][k]
                xpos = j + (i - (len(pols) - 1) / 2) * w
                if met == "breach":
                    lo, hi = s["breach_ci95"]
                    err = [[s["breach"] - lo], [hi - s["breach"]]]
                else:
                    err = [[s["R_ci95"]], [s["R_ci95"]]]
                ax.bar(xpos, s[met], w * 0.9, yerr=err, color=S.OKABE_ITO[i], hatch=S.hatch_for(i), edgecolor="black",
                       linewidth=0.4, error_kw=dict(lw=0.6), label=n if j == 0 else None)
                c = rep.get("comparison", {}).get(p, {}).get(k)
                if c:
                    pv = c["p_breach" if met == "breach" else "p_R"]
                    if pv < 0.05:
                        top = (hi if met == "breach" else s[met] + s["R_ci95"])
                        ax.text(xpos, top + 0.02, A.p_stars(pv), ha="center", va="bottom", fontsize=6)
        ax.set_xticks(range(len(profs)), [{"A1": "A1 scripted", "A2": "A2 branch switching",
                                           "A3": "A3 best response"}[p] for p in profs])
        ax.tick_params(axis="x", top=False)
        ax.set_ylim(0, 1.15)
        S.label(ax, "Attacker profile", yl)
        S.panel(ax, L)
    fig.legend(*axs[0].get_legend_handles_labels(), ncol=len(pols), fontsize=6, loc="outside upper center")
    return fig


@figure("resource_cost", "Resource cost of each MTD mechanism",
        "Measured cost per mechanism and level while flying: (a) longest C2 heartbeat gap (dashed: 1 s heartbeat "
        "period), (b) share of legitimate service requests that failed. Mean over repetitions.")
def fig_resource():
    d = jload(RESULTS / "mtd_resource_costs.json")
    if not d:
        return None
    df = pd.DataFrame(d["rows"])
    df = df[df.context == "flight"].groupby(["mech", "level"], as_index=False)[["c2_gap_s", "legit_unavail"]].mean()
    df["lab"] = df.apply(lambda r: r.mech if r.mech == "none" else f"{r.mech} @{r.level:g}", axis=1)
    df = df.sort_values(["mech", "level"])
    fig, axs = S.figure("double", 0.5, 1, 2, sharey=True)
    y = np.arange(len(df))
    for ax, col, xl, L in ((axs[0], "c2_gap_s", "Longest C2 heartbeat gap (s)", "a"),
                           (axs[1], "legit_unavail", "Legitimate requests unavailable (fraction)", "b")):
        ax.hlines(y, 0, df[col], color="#BBBBBB", lw=0.8)
        ax.plot(df[col], y, ls="", marker="o", color="#0072B2", ms=3)
        if col == "c2_gap_s":
            ax.axvline(1.0, color="black", ls="--", lw=0.6)
        A.mark_extrema(ax, df[col].to_numpy(), y, ())
        i = int(np.argmax(df[col].to_numpy()))
        ax.scatter([df[col].iloc[i]], [y[i]], **A.TRI_UP)
        ax.set_yticks(y, df.lab)
        ax.invert_yaxis()
        ax.tick_params(right=False, top=False)
        S.label(ax, xl, "MTD mechanism @ level" if L == "a" else "")
        S.panel(ax, L)
    return fig


@figure("training", "GPU model training: test accuracy per evaluation",
        "Distribution of test accuracy over attack windows per model (box: IQR; points: fold × seed evaluations) "
        "for both protocols of the 40-flow study; models trained on an RTX 5090.")
def fig_training():
    df = eval_rows()
    if df.empty:
        return None
    import seaborn as sns
    df["Model"] = df.model.map(MODEL_NAME)
    order = [MODEL_NAME[m] for m in MODELS if m in set(df.model)]
    fig, ax = S.figure("double", 0.32)
    sns.boxplot(data=df, x="Model", y="acc", hue="proto", order=order, ax=ax, linewidth=0.6, fliersize=0,
                palette=[S.OKABE_ITO[0], S.OKABE_ITO[1]])
    sns.stripplot(data=df, x="Model", y="acc", hue="proto", order=order, ax=ax, dodge=True, size=1.8, color="black",
                  alpha=0.5, legend=False)
    ax.tick_params(axis="x", top=False)
    S.label(ax, "", "Test accuracy (attack windows)")
    ax.legend(title="Protocol", fontsize=6, title_fontsize=6, loc="upper right")
    return fig


@figure("rtt_ecdf", "C2 round-trip time (active probe)",
        "Empirical CDF of MAVLink TIMESYNC round-trip times GCS → FC → GCS on the (a) wired and (b) Wi-Fi path, "
        "before / during / after the attack, pooled over runs with the probe; dashed: 95th percentiles.")
def fig_rtt():
    from tifs import netprobe
    recs = []
    for base in (DATA / "cti_flows40", DATA / "cti_probecheck_on"):
        for mf in sorted(base.glob("*/meta.json")) if base.exists() else []:
            m = jload(mf)
            for r in netprobe.read(mf.parent / "probe.jsonl"):
                if r.get("kind") == "timesync" and r.get("rtt_ms") is not None:
                    ta, tb = m.get("t_attack_start"), m.get("t_attack_end")
                    ph = "pre" if not ta or r["t_send"] < ta else ("attack" if r["t_send"] < tb else "post")
                    recs.append((r["path"], ph, r["rtt_ms"]))
    if not recs:
        return None
    df = pd.DataFrame(recs, columns=["path", "phase", "rtt"])
    fig, axs = S.figure("double", 0.36, 1, 2)
    for ax, path, L in ((axs[0], "wired", "a"), (axs[1], "wifi", "b")):
        for i, ph in enumerate(("pre", "attack", "post")):
            x = df[(df.path == path) & (df.phase == ph)].rtt
            kw = S.series(i)
            A.ecdf(ax, x, label=f"{ {'pre': 'Before', 'attack': 'During', 'post': 'After'}[ph]} attack (n={len(x)})",
                   color=kw["color"], linestyle=kw["linestyle"])
        ax.set_ylim(0, 1.01)
        S.label(ax, f"Round-trip time, {'wired' if path == 'wired' else 'Wi-Fi C2'} path (ms)", "Cumulative fraction of probes")
        ax.legend(loc="lower right")
        S.panel(ax, L)
    return fig


@figure("effect_matrix_r5", "Measured blocking probability of every MTD mechanism (5 repetitions)",
        "Stop probability S = 1 − P(technique achieves its effect | mechanism) / P(achieves | no MTD) per mechanism "
        "(level 1.0 unless marked) and attack technique, from 5 repetitions per cell measured in shuffled order. "
        "Cell text: achieved / valid repetitions; hatched: 0 < S < 1 (Wilson 95 % interval in "
        "mtd_effect_matrix_r5_ci.csv).")
def fig_effect_r5():
    d = jload(RESULTS / "mtd_effect_matrix_r5_ci.json")
    if not d:
        return None
    c = pd.DataFrame(d["cells"])
    c = c[c.mech != "none"]
    mechs = [m for m in sorted(c.mech.unique(), key=lambda s: (s.split("@")[0], s))]
    techs = [t for t in SHORT if t in set(c.tech)]
    Z = np.full((len(mechs), len(techs)), np.nan)
    fig, ax = S.figure("double", 0.5)
    for i, m in enumerate(mechs):
        for j, t in enumerate(techs):
            r = c[(c.mech == m) & (c.tech == t)]
            if r.empty or pd.isna(r.S.iloc[0]):
                continue
            Z[i, j] = r.S.iloc[0]
    im = ax.imshow(Z, cmap="Greys", vmin=0, vmax=1, aspect="auto")
    ax.grid(False)
    for i, m in enumerate(mechs):
        for j, t in enumerate(techs):
            r = c[(c.mech == m) & (c.tech == t)]
            if r.empty:
                continue
            r = r.iloc[0]
            if not np.isnan(Z[i, j]) and 0 < Z[i, j] < 1:
                ax.add_patch(plt.Rectangle((j - .5, i - .5), 1, 1, fill=False, hatch="////", lw=0, ec="#D55E00"))
            ax.text(j, i, f"{int(r.k_achieved)}/{int(r.n)}", ha="center", va="center", fontsize=5,
                    color="white" if (not np.isnan(Z[i, j]) and Z[i, j] > 0.55) else "black")
    ax.set_xticks(range(len(techs)), [SHORT[t] for t in techs], rotation=35, ha="right")
    ax.set_yticks(range(len(mechs)), mechs)
    ax.tick_params(top=False, right=False)
    S.label(ax, "Attack technique", "MTD mechanism @ level")
    cb = fig.colorbar(im, ax=ax, fraction=0.03, pad=0.01)
    cb.set_label("Stop probability S")
    return fig


@figure("countermoves", "Measured counter-moves of the reactive attacker",
        "(a) Success rates with Wilson 95 % intervals: decoy identified when the decoy is on (detection) and when it is "
        "off (false positive), real endpoint found after identification (bypass), quarantine evaded with a new, "
        "non-allow-listed source address, and the same probe without quarantine (control). (b) Time to decide and "
        "time of the port sweep / address change; box: IQR, whiskers: 5-95 %.")
def fig_countermoves():
    d = jload(RESULTS / "mtd_countermoves.json")
    if not d or not d.get("rows"):
        return None
    s = d["summary"]
    items = [("Decoy detected", s["mav_decoy"]["p_detect"]), ("Decoy false positive", s["mav_decoy"]["false_positive"]),
             ("Decoy bypassed", s["mav_decoy"]["p_bypass_given_detect"]),
             ("Quarantine evaded", s["src_quarantine"]["p_evade"]),
             ("Reach without quarantine", s["src_quarantine"]["control_reach_without_quarantine"])]
    fig, axs = S.figure("double", 0.36, 1, 2)
    for a_ in axs:
        a_.set_axisbelow(True)
    ax = axs[0]
    for i, (n, w) in enumerate(items):
        if not w.get("n"):
            continue
        ax.bar(i, w["p"], 0.6, color=S.OKABE_ITO[i], hatch=S.hatch_for(i), edgecolor="black", lw=0.4,
               yerr=[[w["p"] - w["lo"]], [w["hi"] - w["p"]]], error_kw=dict(lw=0.6))
        ax.text(i, w["hi"] + 0.03, f"{w['k']}/{w['n']}", ha="center", fontsize=6)
    ax.set_xticks(range(len(items)), [n for n, _ in items], rotation=25, ha="right")
    ax.set_ylim(0, 1.15)
    ax.tick_params(top=False)
    S.label(ax, "", "Rate")
    S.panel(ax, "a")
    rows = pd.DataFrame(d["rows"])
    data, labs = [], []
    dec = rows[(rows.kind == "decoy")]
    for lab, v in (("Decide (decoy on)", dec[dec.mech_on].t_decide_s), ("Decide (decoy off)", dec[~dec.mech_on].t_decide_s),
                   ("Port sweep", dec.get("t_bypass_s")),
                   ("New source + probe", rows[(rows.kind == "quarantine") & rows.mech_on].get("t_evade_s"))):
        v = pd.to_numeric(v, errors="coerce").dropna() if v is not None else pd.Series(dtype=float)
        if len(v):
            data.append(v.to_numpy()); labs.append(f"{lab}\n(n={len(v)})")
    ax = axs[1]
    if data:
        ax.boxplot(data, whis=(5, 95), widths=0.5, medianprops=dict(color="black"), showfliers=True)
        ax.set_xticks(range(1, len(labs) + 1), labs, fontsize=6)
    ax.tick_params(top=False)
    S.label(ax, "", "Time (s)")
    S.panel(ax, "b")
    return fig


@figure("closed_loop_stats", "Closed-loop runs: objective reached and resilience per policy",
        "Seven scenarios in flight, repetitions per policy as labelled; the same scenario and attack seed under every "
        "policy (blocks). (a) Share of runs in which the attacker reached its objective, Wilson 95 % CI; (b) "
        "normalised resilience R (1 = no loss), mean and 95 % t-interval. Stars: pairwise test against PPO, Holm-adjusted "
        "(exact McNemar for (a), Wilcoxon signed-rank for (b)); omnibus Cochran Q / Friedman p in the panel title.")
def fig_closed_loop_stats():
    d = jload(RESULTS / "closed_loop_stats.json")
    if not d:
        return None
    order = [p for p in ("none", "threshold", "static_all", "ppo") if p in d["policies"]]
    name = {"none": "No MTD", "threshold": "Threshold", "static_all": "Static all", "ppo": "PPO"}
    fig, axs = S.figure("double", 0.34, 1, 2)
    for a_ in axs:
        a_.set_axisbelow(True)
    for ax, met, yl, L in ((axs[0], "reached", "Objective reached (share of runs)", "a"),
                           (axs[1], "R_norm", "Resilience R (normalised)", "b")):
        for i, p in enumerate(order):
            e = d["per_policy"][p][met]
            if met == "reached":
                y, err, top = e["p"], [[e["p"] - e["lo"]], [e["hi"] - e["p"]]], e["hi"]
            else:
                y, hw = e["mean"], e["ci95"] or 0.0
                err, top = [[hw], [hw]], y + hw
            ax.bar(i, y, 0.6, color=S.OKABE_ITO[i], hatch=S.hatch_for(i), edgecolor="black", lw=0.4, yerr=err,
                   error_kw=dict(lw=0.6))
            if p != "ppo":
                pr = d.get("pairwise", {}).get(met, {})
                c = pr.get(f"{p}|ppo") or pr.get(f"ppo|{p}")
                if c and c.get("p_holm", 1) < 0.05:
                    ax.text(i, top + 0.03, A.p_stars(c["p_holm"]), ha="center", fontsize=7)
        n = d["reps_per_policy"]
        ax.set_xticks(range(len(order)), [f"{name[p]}\n(n={n.get(p, 0)})" for p in order])
        ax.tick_params(top=False)
        ax.set_ylim(0, 1.15)
        om = d.get("omnibus", {}).get(met)
        if om:
            ax.set_title(f"{om['test']} p = {om['p']:.2g}", fontsize=7)
        S.label(ax, "Defender policy", yl)
        S.panel(ax, L)
    return fig


@figure("attacker_v2", "PPO retrained against the reactive attacker",
        "Breach rate (a) and resilience R (b) at each resource budget against attacker A2 (measured re-discovery "
        "time and counter-moves) on held-out runs: PPO trained against A2 (mean and 95 % CI over seeds), PPO trained "
        "against A1, and the best static configuration searched against A2.")
def fig_attacker_v2():
    rep = jload(RESULTS / "attacker_compare_v2" / "attacker_compare.json")
    if not rep or "A2" not in rep["profiles"]:
        return None
    P = rep["profiles"]["A2"]
    buds = sorted({k.split("_f")[1].split("_")[0] for k in P if k.startswith("ppoA2_f")}, key=float)
    if not buds:
        return None
    x = np.array([float(b) for b in buds])
    fig, axs = S.figure("double", 0.34, 1, 2)
    for ax, met, yl, L in ((axs[0], "breach", "Breach rate", "a"), (axs[1], "R", "Resilience index R (0-1)", "b")):
        for i, (fam, lab) in enumerate((("ppoA2", "PPO trained vs. A2"), ("ppo", "PPO trained vs. A1"))):
            mu, hw = [], []
            for b in buds:
                v = [s[met] for k, s in P.items() if k.startswith(f"{fam}_f{b}_s")]
                m_, h_ = A.ci95(v) if v else (np.nan, 0)
                mu.append(m_); hw.append(h_)
            ax.errorbar(x, mu, yerr=hw, **S.series(i), label=lab)
        ax.plot(x, [P.get(f"best_static_A2_f{b}", {}).get(met, np.nan) for b in buds], **S.series(2),
                label="Best static (searched vs. A2)")
        if "no_mtd" in P:
            ax.axhline(P["no_mtd"][met], color="black", ls=":", lw=0.8, label="No MTD")
        ax.set_xticks(x)
        ax.set_ylim(-0.05, 1.1)
        S.label(ax, "Resource budget (fraction of maximum use)", yl)
        S.panel(ax, L)
    axs[0].legend(fontsize=6, loc="center right")
    return fig


# ------------------------------------------------------------------ effect analysis of the 5-repetition matrix
_EFF = {}


def _effect_analysis():
    """tools/effect_analysis.py on the current files (interim while the matrix is being measured)"""
    if "an" not in _EFF:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import effect_analysis as EA
        _EFF["EA"], _EFF["an"] = EA, EA.analyze()
    an = _EFF["an"]
    return (_EFF["EA"], an) if an and an.get("cells") else (None, None)


@figure("eff_cells", "Blocking of every attack technique by every MTD mechanism, 5 repetitions",
        "Stop probability S = 1 − P(achieve | mechanism) / P(achieve | no MTD) per mechanism (intensity 1.0 unless "
        "marked) and technique, with its Wilson 95 % interval; P0 under each technique: achieved / runs without "
        "MTD. Cells measured in shuffled order per repetition; environment failures re-measured. 'ref 0': the "
        "technique never achieved its effect without MTD, S undefined. An interim figure says how many "
        "repetitions it contains.")
def fig_eff_cells():
    EA, an = _effect_analysis()
    return EA.fig_cells(an, S, plt) if an else None


@figure("eff_consistency", "Repeatability of the effect matrix",
        "(a) Cells by the number of repetitions in which the technique achieved its effect; hatched: mixed "
        "outcomes. Fleiss' κ across repetitions and Cochran's Q for drift between repetitions in the title. "
        "(b) Cells whose majority outcome differs from the earlier single-repetition matrix, per mechanism; filled: "
        "the old outcome lies outside the Wilson 95 % interval of the repeated measurement.")
def fig_eff_consistency():
    EA, an = _effect_analysis()
    return EA.fig_consistency(an, S, plt) if an else None


@figure("eff_noisy_or", "Do mechanisms block independently? Closed-loop check of the noisy-OR model",
        "Every attack step of the valid closed-loop runs; predicted P(achieve) = P(achieve | no MTD) × Π(1 − S_i) "
        "over the mechanisms in force during the step (the PPO environment's model). (a) Observed rate (Wilson 95 % "
        "CI) against predicted, steps binned by prediction, by number of active mechanisms; dotted: perfect "
        "agreement. (b) Combinations of ≥ 2 mechanisms that deviate most; stars: exact binomial test, "
        "Holm-adjusted. Observed above predicted = interference (less blocking than independent), below = synergy.")
def fig_eff_noisy_or():
    EA, an = _effect_analysis()
    return EA.fig_noisy_or(an, S, plt, A) if an else None


@figure("eff_strength", "Effect against intensity",
        "(a) Measured stop probability of rate limiting at intensity 0.5, 0.75 and 1.0 (grey: techniques it "
        "affects; blue: mean over all techniques); ★: knee (Kneedle). (b) Moving mechanisms: S(l) = S(1)·(1 − "
        "exp(−h/T(l))) with the measured re-discovery time h (median of the recon steps of the 40-flow "
        "collection) and the re-randomisation period T(l); ★: knee. Model, not measured per level.")
def fig_eff_strength():
    EA, an = _effect_analysis()
    return EA.fig_strength(an, S, plt, A) if an else None


@figure("eff_pareto", "Effect against resource cost",
        "Mean stop probability over techniques (bootstrap 95 % CI over repetitions) against the extra use of each "
        "resource over the no-MTD reference in the same context (medians of the resource measurement). Filled "
        "markers and dashed staircase: non-dominated mechanisms (no other is both cheaper and more effective).")
def fig_eff_pareto():
    EA, an = _effect_analysis()
    return EA.fig_pareto(an, S, plt) if an else None


# ------------------------------------------------------------------ structural diagnosis of the identification ECE
def _diag():
    d = jload(RESULTS / "flow40_diag" / "diagnosis.json")
    if not d:
        return None, None
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cti"))
    import flow40_diag_analyze as DG
    return DG, d


@figure("diag_reliability", "Calibration of the 40-flow identification: which calibration fixes it",
        "Causal TCN, 5 folds × 3 seeds on the measured runs. (a) Reliability (confidence vs accuracy, 10 bins with "
        "≥ 30 windows): temperature fitted on the early-stopping validation split (94 % augmented flows; current), on "
        "held-out measured runs, and the graph-constrained filter. (b) ECE by attack steps seen, mean ± s.d.; dashed: "
        "target 0.10. (c) Mean confidence minus accuracy by steps seen (> 0: over-confident).")
def fig_diag_reliability():
    DG, d = _diag()
    return DG.fig_reliability(d, S, plt, A) if d else None


@figure("diag_factors", "Contribution of each structural factor to ECE and accuracy",
        "Same test runs, folds and seeds. (a) ECE; dashed blue: expected ECE of a perfectly calibrated predictor with "
        "the same confidences when windows of one (run, step) segment share their outcome (estimator floor); dotted: "
        "target 0.10. (b) Accuracy on attack windows. Oracle rows use the true technique label as input (upper bound "
        "for technique recognition); the last row is uniform over the flows consistent with the true prefix.")
def fig_diag_factors():
    DG, d = _diag()
    return DG.fig_factors(d, S, plt, A) if d else None


@figure("diag_shift", "Distribution shift between augmented and measured runs",
        "(a) Accuracy and mean confidence of the same model on its measured training runs, the augmented and measured "
        "parts of the validation split, held-out measured runs and the test runs (temperature from the validation "
        "split); title: AUC of a window classifier separating augmented from measured windows and measured training "
        "from test runs (grouped by run). (b) Learning curve in measured training runs per flow (0, ≤ 1, ≤ 2, all), "
        "mean ± s.d.")
def fig_diag_shift():
    DG, d = _diag()
    return DG.fig_shift(d, S, plt, A) if d else None


@figure("diag_alt", "Fixed protocol and classifier alternatives for the 40-flow identification",
        "Causal TCN, 5 folds × 3 seeds; early stopping and calibration on held-out measured runs except the first "
        "row. (a) ECE and (b) accuracy on attack windows, window-weighted and step-segment-weighted (each (run, step) "
        "segment equal). Masked: flow softmax restricted to flows consistent with the technique prefix (decoded from "
        "the technique head, or true as a bound). Hierarchical: position in the attack graph + next technique. "
        "(c) ECE by attack steps seen, mean ± s.d.; dotted: target 0.10.")
def fig_diag_alt():
    DG, d = _diag()
    return DG.fig_alt(d, S, plt, A) if d else None


ALL = [fig_flow_tree, fig_ident_steps, fig_ident_models, fig_model_bars, fig_confusion, fig_reliability,
       fig_link_ecdf, fig_phase_p95, fig_resilience, fig_rtt, fig_mtd_raster, fig_ppo, fig_attacker, fig_resource,
       fig_training, fig_diag_reliability, fig_diag_factors, fig_diag_shift, fig_diag_alt, fig_eff_cells, fig_eff_consistency, fig_eff_noisy_or, fig_eff_strength, fig_eff_pareto,
       fig_countermoves, fig_closed_loop_stats, fig_attacker_v2]


# ------------------------------------------------------------------------------------------------ gallery
CSS = """body{margin:0;background:#fff;color:#111;font:16px/1.55 'Times New Roman',Times,serif}
main{max-width:1000px;margin:0 auto;padding:20px 24px 80px}h1{font-size:28px;margin:18px 0 4px}
.sub{color:#444;font-size:15px;margin:0 0 18px;font-family:Arial,Helvetica,sans-serif}
figure{margin:28px 0;border-top:1px solid #ddd;padding-top:16px}figure img{width:100%;height:auto;cursor:zoom-in;display:block}
figure.single img{max-width:620px;margin:0 auto}
figcaption{font-size:15px;margin-top:8px;text-align:justify}figcaption b{font-variant:small-caps}
.pending{color:#777;font-style:italic;font-family:Arial,sans-serif;font-size:14px}
.links{font:13px Arial,sans-serif;color:#555}.links a{color:#0b5cad}
#zoom{display:none;position:fixed;inset:0;background:rgba(255,255,255,.97);z-index:9;overflow:auto;cursor:zoom-out}
#zoom img{display:block;margin:20px auto;max-width:none;width:min(2400px,98vw)}
.rules{font:14px/1.5 Arial,sans-serif;background:#f6f6f6;padding:10px 14px;border-radius:4px}"""


def gallery(out: Path, copy_dir: Path = None):
    parts, n = [], 0
    for stem, title, cap in FIGS:
        if stem is None:
            parts.append(f"<figure><p class='pending'>{html.escape(title)} - {html.escape(cap)}</p></figure>")
            continue
        n += 1
        png = Path(str(stem) + ".png")
        import matplotlib.image as mpimg
        w = mpimg.imread(png).shape[1] / 600
        cls = "single" if w < 4.5 else "double"
        b64 = base64.b64encode(png.read_bytes()).decode()
        parts.append(f"<figure class='{cls}'><img src='data:image/png;base64,{b64}' alt='Fig. {n}' onclick='zoom(this)'>"
                     f"<figcaption><b>Fig. {n}.</b> {html.escape(title)}. {html.escape(cap)}</figcaption>"
                     f"<div class='links'>files: <a href='figures/{png.name}'>{png.name}</a> · "
                     f"<a href='figures/{png.stem}.pdf'>{png.stem}.pdf</a></div></figure>")
    rules = ("<div class='rules'><b>Marking rules</b> (docs/FIGURE_RULES.md): ★ inflection / turning point or event "
             "(attack start, MTD applied, recovery); ▼ minimum, ▲ maximum; dotted lines and light bands: phases; "
             "* p&lt;0.05, ** p&lt;0.01, *** p&lt;0.001 (paired test named in the caption); shaded band or error bar: "
             "95 % CI with n. Series differ in colour, marker and line style so they stay distinct in greyscale.</div>")
    try:  # latest overnight results (status line on top, screen figures + tables at the end)
        import importlib.util
        spec = importlib.util.spec_from_file_location("overnight_view", Path(__file__).resolve().parent / "overnight_view.py")
        ov = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ov)
        frag = ov.fragment(embed=True)
        status = (f"<style>{ov.CSS}</style><div class='ov'>{ov.status_line()}<p><b><a href='dashboard.html'>"
                  f"Interactive dashboard</a></b> (validity board, attack graph, run timelines, reviewer responses, "
                  f"before / after) · <a href='live.html'>live</a></p></div>")
        latest = f"<h1 id='latest'>Latest results (overnight 16 -> 17 Dec, screen figures)</h1>{frag}"
    except Exception as e:  # noqa: BLE001
        status, latest = "", f"<p class='pending'>overnight view failed: {html.escape(repr(e))}</p>"
    page = (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>TIFS figures</title><style>{CSS}</style>"
            f"</head><body><main>{status}<h1>Figures</h1><p class='sub'>IEEE Transactions style (Times, 3.5 in / 7.16 in, "
            f"600 dpi PNG + vector PDF). Click a figure to enlarge. <a href='#latest'>Latest overnight results</a> at the "
            f"end.</p>{rules}{''.join(parts)}{latest}</main>"
            "<div id='zoom' onclick=\"this.style.display='none'\"><img></div><script>function zoom(i){const z="
            "document.getElementById('zoom');z.querySelector('img').src=i.src;z.style.display='block';}</script>"
            "</body></html>")
    (out / "figures_gallery.html").write_text(page)
    (out / "captions.json").write_text(json.dumps([{"file": str(s) if s else None, "title": t, "caption": c}
                                                   for s, t, c in FIGS], indent=1))
    if copy_dir:
        fd = copy_dir / "figures"
        fd.mkdir(parents=True, exist_ok=True)
        for s, _, _ in FIGS:
            if s:
                for ext in (".png", ".pdf"):
                    shutil.copy2(str(s) + ext, fd / (Path(str(s)).name + ext))
        shutil.copy2(out / "figures_gallery.html", copy_dir / "figures_gallery.html")
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(RESULTS / "figures_ieee"))
    ap.add_argument("--copy-to", default="/mnt/c/Users/user/Desktop/tifs_view")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for f in ALL:
        try:
            f(out)
        except Exception as e:  # noqa: BLE001  one broken figure must not stop the others
            FIGS.append((None, f.__name__, f"failed: {e!r}"))
            print("FAILED", f.__name__, repr(e), flush=True)
    n = gallery(out, Path(a.copy_to) if a.copy_to else None)
    print(f"{n} figures, {sum(1 for s, _, _ in FIGS if s is None)} pending/failed -> {out}")


if __name__ == "__main__":
    main()
