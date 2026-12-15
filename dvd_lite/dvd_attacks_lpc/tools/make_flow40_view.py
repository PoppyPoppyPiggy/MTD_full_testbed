#!/usr/bin/env python3
"""
Figures and a self-contained HTML page for the 40-flow identification study (cti/flow39_eval.py output).

  fig_flow_tree.png        the 40 flows as a prefix tree; branch points marked (where the next technique differs)
  fig_flow_graph.png       the technique graph (edges of tifs/flow_graph.GRAPH), branching techniques marked
  fig_acc_vs_bound_<p>.png accuracy by steps seen per model, against the prefix bound
  fig_confusion_<p>.png    final-decision confusion matrix of the best model (seed 0, all folds)
  fig_reliability_<p>.png  reliability diagram of the best model before / after temperature scaling
  flow40_report.html       all of the above + the model comparison table (no server needed: images inline)

usage: make_flow40_view.py --report DIR [--report DIR2 ...] [--copy-to /mnt/c/Users/user/Desktop/tifs_view]
"""
import argparse
import base64
import html
import json
import shutil
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.flow_graph import FLOW_IDS, FLOWS, GRAPH, branch_points  # noqa: E402

INK, INK2, GRID, SURF = "#191919", "#666666", "#e6e6e6", "#ffffff"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
MODEL_ORDER = ["rf", "xgb", "minirocket", "gru", "tcn", "transformer"]
MODEL_NAME = {"rf": "RF two-stage (current)", "xgb": "XGBoost (GPU)", "minirocket": "MiniRocket",
              "gru": "GRU (GPU)", "tcn": "Causal TCN (GPU)", "transformer": "Causal Transformer (GPU)"}
COLOR = {m: SERIES[i] for i, m in enumerate(MODEL_ORDER)}       # colour follows the model, fixed order
SHORT = {"recon_scan": "recon", "mavlink_fingerprint": "fingerprint", "cc_bruteforce": "cc_brute",
         "param_extract": "param", "mission_extract": "mission", "battery_spoof": "batt_spoof",
         "flight_termination": "terminate", "waypoint_inject": "waypoint", "mode_inject": "mode",
         "link_flood": "flood"}

plt.rcParams.update({"font.size": 9, "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2,
                     "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "figure.facecolor": SURF,
                     "savefig.dpi": 200, "savefig.bbox": "tight"})


def fig_flow_tree(path):
    """prefix tree: x = step, leaves = flows ordered so that shared prefixes are adjacent"""
    flows = sorted(FLOWS.items(), key=lambda kv: kv[1])
    ypos = {fid: i for i, (fid, _) in enumerate(flows)}
    node_y = {}
    for k in range(1, max(len(p) for _, p in flows) + 1):
        for fid, p in flows:
            if len(p) >= k:
                node_y.setdefault(p[:k], []).append(ypos[fid])
    bp = branch_points()
    fig, ax = plt.subplots(figsize=(10, 11))
    ax.grid(False)
    for pre, ys in node_y.items():
        x, y = len(pre), float(np.mean(ys))
        if len(pre) > 1:
            px, py = len(pre) - 1, float(np.mean(node_y[pre[:-1]]))
        else:
            px, py = 0, (len(flows) - 1) / 2
        ax.plot([px, px + 0.5, x], [py, y, y], color=INK2, lw=0.8, zorder=1)
        is_bp = pre in bp
        ax.scatter([x], [y], s=46 if is_bp else 14, color=SERIES[1] if is_bp else INK2, zorder=3,
                   edgecolor=SURF, linewidth=1.5)
        if len(ys) > 1 or is_bp:
            ax.text(x - 0.06, y - 0.3, SHORT[pre[-1]], fontsize=6.5, color=INK2, ha="right", va="bottom")
    ax.scatter([0], [(len(flows) - 1) / 2], s=60, color=SERIES[1], zorder=3, edgecolor=SURF, linewidth=1.5)
    ax.text(-0.1, (len(flows) - 1) / 2, "START", ha="right", va="center", fontsize=8, color=INK)
    for fid, p in flows:
        is_sc = fid.startswith("SC")
        ax.text(len(p) + 0.12, ypos[fid], f"{fid}  " + " > ".join(SHORT[t] for t in p), va="center",
                fontsize=6.5, color=SERIES[0] if is_sc else INK, fontweight="bold" if is_sc else "normal")
    ax.set_xlim(-0.8, 9.5)
    ax.set_ylim(-1, len(flows))
    ax.invert_yaxis()
    ax.set_yticks([])
    ax.set_xticks(range(0, 6))
    ax.set_xlabel("technique step")
    ax.spines["left"].set_visible(False)
    ax.set_title(f"40 attack flows as a prefix tree ({len(bp)} branch points, orange; fixed scenarios SC1-SC7 in blue)",
                 loc="left", fontsize=10, color=INK)
    fig.savefig(path)
    plt.close(fig)


def fig_flow_graph(path):
    """technique graph laid out by earliest step"""
    depth = {"START": 0}
    frontier = ["START"]
    while frontier:
        nxt = []
        for n in frontier:
            for m in GRAPH[n]:
                if m != "END" and m not in depth:
                    depth[m] = depth[n] + 1
                    nxt.append(m)
        frontier = nxt
    depth["END"] = max(depth.values()) + 1
    layers = {}
    for n, d in depth.items():
        layers.setdefault(d, []).append(n)
    pos = {}
    for d, ns in layers.items():
        for i, n in enumerate(sorted(ns)):
            pos[n] = (d, i - (len(ns) - 1) / 2)
    fig, ax = plt.subplots(figsize=(10, 4.2))
    ax.grid(False)
    ax.axis("off")
    for a, bs in GRAPH.items():
        for b in bs:
            (x0, y0), (x1, y1) = pos[a], pos[b]
            ax.annotate("", (x1 - 0.12, y1), (x0 + 0.12, y0),
                        arrowprops=dict(arrowstyle="-|>", color=INK2, lw=0.8, shrinkA=4, shrinkB=4,
                                        connectionstyle="arc3,rad=0.08"))
    for n, (x, y) in pos.items():
        branching = n in GRAPH and len([m for m in GRAPH[n]]) > 1
        ax.scatter([x], [y], s=520, color=SERIES[1] if branching else "#d9d9d9", edgecolor=SURF, linewidth=2, zorder=3)
        ax.text(x, y - 0.32, SHORT.get(n, n), ha="center", va="top", fontsize=8, color=INK)
    ax.set_title("Technique graph of the DVD kill chain (orange = branching technique)", loc="left", fontsize=10, color=INK)
    fig.savefig(path)
    plt.close(fig)


def fig_acc_bound(rep, proto, path):
    pm = rep["protocols"][proto]["per_model"]
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    steps = sorted({int(k) for o in pm.values() for k in o["by_step"]})
    any_m = next(iter(pm.values()))
    bound = [any_m["by_step"][str(k) if str(k) in any_m["by_step"] else k]["prefix_bound"]["mean"] for k in steps]
    ax.plot(steps, bound, color=INK2, lw=2, ls="--", label="prefix bound (technique sequence alone)")
    for m in [x for x in MODEL_ORDER if x in pm]:
        bs = pm[m]["by_step"]
        mu = [bs[str(k) if str(k) in bs else k]["acc"]["mean"] for k in steps]
        sd = [bs[str(k) if str(k) in bs else k]["acc"]["sd"] for k in steps]
        ax.errorbar(steps, mu, yerr=sd, color=COLOR[m], lw=2, marker="o", ms=5, capsize=2,
                    mec=SURF, mew=1.2, label=MODEL_NAME[m])
    ax.set_xticks(steps)
    ax.set_xlabel("attack steps seen")
    ax.set_ylabel("flow identification accuracy")
    ax.set_ylim(0, 1.02)
    ax.legend(fontsize=7, frameon=False, loc="upper left")
    ax.set_title(f"Accuracy vs prefix bound - protocol '{proto}' (mean ± SD over folds × seeds)", loc="left",
                 fontsize=9.5, color=INK)
    fig.savefig(path)
    plt.close(fig)


def best_model(pm):
    return max(pm, key=lambda m: pm[m]["final_acc"]["mean"])


def fig_confusion(rep, proto, path):
    pm = rep["protocols"][proto]["per_model"]
    m = best_model(pm)
    cm = np.array(pm[m]["confusion_final_seed0"], float)
    keep = np.flatnonzero(cm.sum(1) + cm.sum(0) > 0)
    cm = cm[np.ix_(keep, keep)]
    rown = cm / np.clip(cm.sum(1, keepdims=True), 1, None)
    fig, ax = plt.subplots(figsize=(7.5, 6.6))
    ax.grid(False)
    im = ax.imshow(rown, cmap="Blues", vmin=0, vmax=1)
    labels = [FLOW_IDS[i] for i in keep]
    ax.set_xticks(range(len(keep)), labels, rotation=90, fontsize=6)
    ax.set_yticks(range(len(keep)), labels, fontsize=6)
    ax.set_xlabel("predicted flow (last attack window)")
    ax.set_ylabel("true flow")
    fig.colorbar(im, ax=ax, fraction=0.04, label="share of the true flow's runs")
    ax.set_title(f"Final-decision confusion - {MODEL_NAME[m]}, protocol '{proto}' (seed 0, all folds)",
                 loc="left", fontsize=9, color=INK)
    fig.savefig(path)
    plt.close(fig)


def fig_reliability(rep, proto, path):
    pm = rep["protocols"][proto]["per_model"]
    m = best_model(pm)
    fig, ax = plt.subplots(figsize=(4.6, 4.4))
    ax.plot([0, 1], [0, 1], color=INK2, lw=1, ls=":", label="perfect calibration")
    for key, col, lab in (("reliability_raw_seed0", SERIES[1], "before temperature scaling"),
                          ("reliability_cal_seed0", SERIES[0], "after temperature scaling")):
        b = np.array(pm[m][key])
        if len(b) == 0:
            continue
        edges = np.linspace(0, 1, 11)
        xs, ys = [], []
        for lo, hi in zip(edges[:-1], edges[1:]):
            s = b[(b[:, 0] > lo) & (b[:, 0] <= hi)]
            if len(s) and s[:, 2].sum() > 0:
                w = s[:, 2] / s[:, 2].sum()
                xs.append(float((s[:, 0] * w).sum())); ys.append(float((s[:, 1] * w).sum()))
        ax.plot(xs, ys, color=col, lw=2, marker="o", ms=5, mec=SURF, mew=1.2, label=lab)
    ax.set_xlim(0, 1); ax.set_ylim(0, 1)
    ax.set_xlabel("predicted confidence"); ax.set_ylabel("observed accuracy")
    ax.legend(fontsize=7, frameon=False, loc="upper left")
    ece0, ece1 = pm[m]["ece_raw"]["mean"], pm[m]["ece_cal"]["mean"]
    ax.set_title(f"Reliability - {MODEL_NAME[m]}, '{proto}'\nECE {ece0:.3f} -> {ece1:.3f}", loc="left",
                 fontsize=9, color=INK)
    fig.savefig(path)
    plt.close(fig)


def table_html(rep, proto):
    pm = rep["protocols"][proto]["per_model"]
    cols = [("acc", "accuracy (all attack windows)"), ("final_acc", "final decision acc."), ("macro_f1", "macro-F1"),
            ("top3", "top-3"), ("nll", "NLL"), ("ece_raw", "ECE raw"), ("ece_cal", "ECE after T"),
            ("prefix_bound", "prefix bound")]
    best = {c: (min if c in ("nll", "ece_raw", "ece_cal") else max)(pm, key=lambda m: pm[m][c]["mean"]) for c, _ in cols}
    h = "<table><thead><tr><th>model</th>" + "".join(f"<th>{html.escape(n)}</th>" for _, n in cols)
    h += "<th>evals</th><th>train s / eval</th></tr></thead><tbody>"
    for m in [x for x in MODEL_ORDER if x in pm]:
        h += f"<tr><td><span class='sw' style='background:{COLOR[m]}'></span>{html.escape(MODEL_NAME[m])}</td>"
        for c, _ in cols:
            v = pm[m][c]
            cls = " class='best'" if best[c] == m and c != "prefix_bound" else ""
            h += f"<td{cls}>{v['mean']:.3f} <span class='sd'>± {v['sd']:.3f}</span></td>"
        h += f"<td>{pm[m]['n_evals']}</td><td>{pm[m]['train_s_mean']:.0f}</td></tr>"
    return h + "</tbody></table>"


def step_table_html(rep, proto):
    pm = rep["protocols"][proto]["per_model"]
    any_m = next(iter(pm.values()))
    steps = sorted(any_m["by_step"], key=int)
    h = "<table><thead><tr><th>steps seen</th><th>prefix bound</th>"
    h += "".join(f"<th>{html.escape(MODEL_NAME[m])}</th>" for m in MODEL_ORDER if m in pm) + "</tr></thead><tbody>"
    for k in steps:
        h += f"<tr><td>{k}</td><td>{any_m['by_step'][k]['prefix_bound']['mean']:.3f}</td>"
        for m in [x for x in MODEL_ORDER if x in pm]:
            v = pm[m]["by_step"].get(k)
            h += f"<td>{v['acc']['mean']:.3f}</td>" if v else "<td>-</td>"
        h += "</tr>"
    return h + "</tbody></table>"


def img(p):
    return f"<img src='data:image/png;base64,{base64.b64encode(Path(p).read_bytes()).decode()}' alt='{Path(p).stem}'>"


CSS = """body{font-family:system-ui,Segoe UI,sans-serif;color:#191919;background:#f9f9f9;margin:0}
main{max-width:1100px;margin:0 auto;padding:24px}section{background:#fff;border-radius:8px;padding:16px 20px;margin:16px 0}
h1{font-size:22px}h2{font-size:17px;margin-top:0}p,li{font-size:14px;line-height:1.5;color:#333}
table{border-collapse:collapse;font-size:12.5px;width:100%}th,td{padding:5px 8px;border-bottom:1px solid #e6e6e6;text-align:right}
th:first-child,td:first-child{text-align:left}th{color:#666;font-weight:600}td.best{font-weight:700}
.sd{color:#666;font-size:11px}.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
img{max-width:100%;height:auto}.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}code{font-size:12px}"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="append", required=True, help="flow39_eval output dir (repeatable)")
    ap.add_argument("--out", default=None)
    ap.add_argument("--copy-to", default="/mnt/c/Users/user/Desktop/tifs_view")
    a = ap.parse_args()
    out = Path(a.out or a.report[0])
    out.mkdir(parents=True, exist_ok=True)
    fig_flow_tree(out / "fig_flow_tree.png")
    fig_flow_graph(out / "fig_flow_graph.png")
    secs, figs = [], [out / "fig_flow_tree.png", out / "fig_flow_graph.png"]
    for rdir in map(Path, a.report):
        rep = json.loads((rdir / "flow40_report.json").read_text())
        tag = rdir.name
        for proto in rep["protocols"]:
            f1, f2, f3 = (out / f"fig_acc_vs_bound_{tag}_{proto}.png", out / f"fig_confusion_{tag}_{proto}.png",
                          out / f"fig_reliability_{tag}_{proto}.png")
            fig_acc_bound(rep, proto, f1); fig_confusion(rep, proto, f2); fig_reliability(rep, proto, f3)
            figs += [f1, f2, f3]
            desc = {"real": "test = measured runs (run-level GroupKFold(5)); train = augmented 40-flow sequences + measured runs of the other folds",
                    "aug": "test = augmented flows built from held-out single-attack runs (source-disjoint, 3 folds) - covers all 40 flows"}[proto]
            secs.append(f"<section><h2>{html.escape(tag)} - protocol '{proto}'</h2><p>{html.escape(desc)}. "
                        f"Data: {rep['data']['real_runs']} measured runs, {rep['data']['single_runs']} single-attack runs. "
                        f"Runtime {rep.get('runtime_s', 0)/60:.0f} min on {html.escape(str(rep['data'].get('gpu')))}.</p>"
                        f"{table_html(rep, proto)}<h3>Accuracy by steps seen</h3>{step_table_html(rep, proto)}"
                        f"{img(f1)}<div class='grid'>{img(f2)}{img(f3)}</div></section>")
    bp = branch_points()
    page = (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>40-flow scenario identification</title>"
            f"<style>{CSS}</style></head><body><main><h1>40-flow scenario identification - model comparison</h1>"
            f"<section><h2>Attack flows and branch points</h2><p>The 39 paths of the technique graph plus SC7 give 40 flows; "
            f"the 7 fixed scenarios are 7 of them. {len(bp)} prefixes are branch points (the next technique differs). "
            f"The prefix bound is the best accuracy reachable from the technique sequence alone; models can exceed it "
            f"only through timing or traffic differences between flows that share a prefix.</p>"
            f"{img(out / 'fig_flow_tree.png')}{img(out / 'fig_flow_graph.png')}</section>{''.join(secs)}</main></body></html>")
    (out / "flow40_report.html").write_text(page)
    if a.copy_to:
        dst = Path(a.copy_to)
        dst.mkdir(parents=True, exist_ok=True)
        for f in figs + [out / "flow40_report.html"]:
            shutil.copy2(f, dst / f.name)
    print("wrote", out / "flow40_report.html")


if __name__ == "__main__":
    main()
