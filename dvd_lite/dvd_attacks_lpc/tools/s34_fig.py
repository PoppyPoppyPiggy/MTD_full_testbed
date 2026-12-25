#!/usr/bin/env python3
"""§34 figure: training curves of the rate PPO on the mixed population (mix 0.5), registered start (D2) and
constant start (D1), seeds 0-2.  Panels: member-episode breach, member ip_shuffle intensity z, sum of the
multipliers, ip_shuffle gradient on member samples (reward part vs cost part).  Rolling mean over 10 iterations.
usage: s34_fig.py BASE OUT.png"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

B, OUT = Path(sys.argv[1]), sys.argv[2]
COL = {"d2": "#2a6fdb", "d1": "#e07b00"}
LAB = {"d2": "registered start (D2)", "d1": "start at constant (D1)"}
m = "member_active"
fig, ax = plt.subplots(2, 2, figsize=(11, 7), sharex=True)
for arm in ("d2", "d1"):
    for s in range(3):
        d = pd.read_csv(B / arm / f"seed{s}" / f"diag_f0.5_s{s}.csv")
        r = lambda c: d[c].rolling(10, min_periods=1).mean()  # noqa: E731
        lam = d[[c for c in d.columns if c.startswith("lambda_")]].sum(1).rolling(10, min_periods=1).mean()
        kw = dict(color=COL[arm], lw=1.6, alpha=0.9, label=LAB[arm] if s == 0 else None)
        ax[0, 0].plot(d.it, r(f"{m}_breach"), **kw)
        ax[0, 1].plot(d.it, r(f"{m}_z_ip_shuffle"), **kw)
        ax[1, 0].plot(d.it, lam, **kw)
        if arm == "d2":
            ax[1, 1].plot(d.it, r(f"{m}_gr_ip_shuffle"), color="#2a6fdb", lw=1.6,
                          label="reward part" if s == 0 else None)
            ax[1, 1].plot(d.it, r(f"{m}_gc_ip_shuffle"), color="#c0392b", lw=1.6,
                          label="cost part (multiplier x cost)" if s == 0 else None)
ax[0, 0].axhline(0.027, color="#555", ls="--", lw=1); ax[0, 0].text(300, 0.035, "constant (held-out)", ha="right", fontsize=8, color="#333")
ax[0, 0].axhline(0.5, color="#555", ls=":", lw=1); ax[0, 0].text(300, 0.47, "no MTD (held-out)", ha="right", fontsize=8, color="#333")
ax[0, 0].set_title("Member-episode breach (training, stochastic policy)")
ax[0, 1].set_title("Member episodes: ip_shuffle intensity z (realised)")
ax[1, 0].set_title("Sum of Lagrange multipliers")
ax[1, 1].set_title("D2: gradient on ip_shuffle mean (member samples)")
ax[1, 1].axhline(0, color="#555", lw=0.8)
for a in ax.flat:
    a.grid(alpha=0.25); a.spines[["top", "right"]].set_visible(False)
for a in ax[1]:
    a.set_xlabel("PPO iteration")
ax[0, 0].legend(frameon=False, fontsize=8); ax[1, 1].legend(frameon=False, fontsize=8)
fig.suptitle("Mixed population (50 % Wi-Fi member), budget 0.5, seeds 0-2 (rolling mean of 10 iterations)", fontsize=11)
fig.tight_layout()
fig.savefig(OUT, dpi=200)
print(OUT)
