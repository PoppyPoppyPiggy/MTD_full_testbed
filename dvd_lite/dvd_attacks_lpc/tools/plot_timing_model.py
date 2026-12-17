#!/usr/bin/env python3
"""Figures for the timing-race model (tools/fit_timing.py output):
(a) agreement with the 27-trial timing race vs the sight fraction a, per endpoint class;
(b) closed-loop calibration: phase-averaged predicted P(step fails) vs observed failure share, per bin, with n;
(c) deterministic prediction (actual move times known) vs observed, per mechanism."""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fit_timing import fit  # noqa: E402

src, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
T = json.loads(src.read_text())
rows = [r for r in json.loads(Path("/home/user/tifs/results/mtd_timing/timing_recon2.json").read_text())["rows"]
        if r["spec"] != "none"]
BLUE, ORANGE, GREEN = "#257de0", "#f47230", "#00b894"
INK, GRID = "#1f2328", "#d0d7de"
plt.rcParams.update({"font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": INK, "xtick.color": INK,
                     "ytick.color": INK, "axes.spines.top": False, "axes.spines.right": False})
fig, ax = plt.subplots(1, 3, figsize=(14, 4.2))
# (a)
grid = np.round(np.arange(0, 1.0001, 0.01), 2)
for cls, pre, col in (("address (ip_shuffle)", "ip_shuffle", BLUE), ("port (mav_port_hop)", "mav_port_hop", ORANGE)):
    R = [r for r in rows if r["spec"].startswith(pre)]
    agree = []
    for a in grid:
        ok = 0
        for r in R:
            ts = r["t_recon_start"] + a * (r["t_recon_end"] - r["t_recon_start"])
            ok += int((not any(ts < m <= r["t_attack_start"] for m in r["moves"])) == bool(r["achieved"]))
        agree.append(ok / len(R))
    ax[0].plot(grid, agree, color=col, lw=2, label=f"{cls}, n={len(R)}")
    k = "address" if pre == "ip_shuffle" else "port"
    ax[0].axvline(T["a"][k], color=col, lw=1, ls=":")
ax[0].set_xlabel("sight time a (fraction of the recon)")
ax[0].set_ylabel("trials where the model matches")
ax[0].set_title("(a) Fit on the timing race", loc="left")
ax[0].set_ylim(0, 1.05)
ax[0].grid(axis="y", color=GRID, lw=0.6)
ax[0].legend(frameon=False, loc="lower left")
# (b)
C = pd.DataFrame(T["validation_closed_loop"]["calibration"])
V = pd.DataFrame(T["validation_closed_loop"]["rows"])
ax[1].plot([0, 1], [0, 1], color=GRID, lw=1)
for _, c in C.iterrows():
    ax[1].scatter(c.p_pred, c.failed, s=40 + 2 * c.n, color=BLUE, edgecolor="white", lw=2, zorder=3)
    ax[1].annotate(f"n={int(c.n)}", (c.p_pred, c.failed), textcoords="offset points", xytext=(8, -4), color=INK)
ax[1].set_xlim(0, 1.05)
ax[1].set_ylim(0, 1.05)
ax[1].set_xlabel("predicted P(step fails), phase-averaged")
ax[1].set_ylabel("observed share of steps failed")
ax[1].set_title("(b) Closed-loop calibration (v3 runs)", loc="left")
ax[1].grid(color=GRID, lw=0.6)
# (c)
mechs = ["ip_shuffle", "mav_port_hop", "web_port_hop"]
S = T["validation_closed_loop"]["summary"]
x = np.arange(len(mechs))
agree = [S[m]["pred_stale_and_failed"] + S[m]["pred_fresh_and_ok"] for m in mechs]
dis = [S[m]["pred_stale_but_ok"] + S[m]["pred_fresh_but_failed"] for m in mechs]
ax[2].bar(x, agree, 0.55, color=GREEN, label="prediction matches")
ax[2].bar(x, dis, 0.55, bottom=agree, color=ORANGE, label="does not match", edgecolor="white", lw=2)
for i in range(len(mechs)):
    ax[2].text(i, agree[i] + dis[i] + 1.5, f"{agree[i]}/{agree[i] + dis[i]}", ha="center", color=INK)
ax[2].set_xticks(x, mechs)
ax[2].set_ylabel("attack steps")
ax[2].set_title("(c) Actual moves known: per step", loc="left")
ax[2].legend(frameon=False)
ax[2].grid(axis="y", color=GRID, lw=0.6)
fig.tight_layout()
fig.savefig(out / "fig_timing_model.png", dpi=200)
print(out / "fig_timing_model.png")
