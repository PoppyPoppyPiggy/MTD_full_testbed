#!/usr/bin/env python3
"""Figures of EVAL_CRITERIA §45 from OUT/test_rows.json: python3 tools/plot_stage_policies.py OUT FIGDIR [ko|en]"""
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager

out, figs, ko = Path(sys.argv[1]), Path(sys.argv[2]), (sys.argv[3:] or ["en"])[0] == "ko"
have = {f.name for f in font_manager.fontManager.ttflist}
fonts = [f for f in ("Noto Sans CJK KR", "Noto Sans KR", "NanumGothic", "Malgun Gothic", "DejaVu Sans") if f in have]
plt.rcParams |= {"font.family": fonts[:1] if ko else ["DejaVu Sans"], "font.size": 9, "axes.unicode_minus": False}
rows = [r for r in json.loads((out / "test_rows.json").read_text()) if r["flight"] == 900 and r["ip_max"] == 2]
T = lambda k, e: k if ko else e  # noqa: E731
ARMS = [("ppo_cti", T("개선한 PPO+CTI", "PPO+CTI (this work)"), "#2a78d6", "o", 2.4), ("ppo_nocti", T("같은 PPO, CTI 없음", "same PPO, no CTI"), "#1baf7a", "s", 1.6),
        ("cti_stage", T("CTI 단계 규칙", "CTI stage rule"), "#eda100", "^", 1.6), ("constant_curve", T("고정 이동률", "constant rate"), "#52514e", None, 1.6),
        ("ppo_discrete", T("이산 PPO", "discrete PPO"), "#a5a49e", "D", 1.1), ("dqn", "DQN", "#a5a49e", "v", 1.1), ("a2c", "A2C", "#a5a49e", "P", 1.1),
        ("ppo_rate", T("이전 PPO(강도만)", "earlier PPO (rate only)"), "#a5a49e", "X", 1.1)]
fig, ax = plt.subplots(1, 2, figsize=(9.4, 4.1), layout="constrained")
for a, m, lab in ((ax[0], "R", T("공격 중 임무 유지율 R (높을수록 좋음)", "mission kept during the attack, R (higher is better)")),
                  (ax[1], "P", T("공격 진척 P (낮을수록 좋음)", "attack progress P (lower is better)"))):
    for arm, name, c, mk, lw in ARMS:
        sel = [r for r in rows if r["arm"] == arm and (arm != "constant_curve" or r["mech"] == [0, 1])]
        keys = sorted({r["price"] if mk else r["rate"] for r in sel})
        pts = sorted((np.mean([r["moves"] for r in sel if (r["price"] if mk else r["rate"]) == k]),
                      np.mean([r[m] for r in sel if (r["price"] if mk else r["rate"]) == k])) for k in keys)
        if pts:
            a.plot(*zip(*pts), color=c, marker=mk, lw=lw, ms=6, label=name, mec="white", mew=.8, zorder=3 if lw > 1.2 else 2)
    none = np.mean([r[m] for r in rows if r["arm"] == "none"])
    a.axhline(none, color="#a5a49e", ls=":", lw=1)
    a.text(40, none, T("방어 없음", "no MTD"), va="bottom", ha="right", color="#52514e", fontsize=8)
    a.set(xscale="log", xlim=(.4, 45), xlabel=T("비행 15분 동안 주소·포트를 바꾼 횟수", "moves in a 15 min flight"), title=lab)
    a.set_xticks([.5, 1, 2, 5, 10, 20, 40], ["0.5", "1", "2", "5", "10", "20", "40"])
    a.minorticks_off()
    a.grid(color="#e6e5e0", lw=.6)
    a.spines[["top", "right"]].set_visible(False)
    a.title.set_fontsize(10)
fig.legend(*ax[0].get_legend_handles_labels(), loc="outside lower center", ncols=4, frameon=False, fontsize=8.5)
figs.mkdir(parents=True, exist_ok=True)
fig.savefig(figs / f"tradeoff_{'ko' if ko else 'en'}.png", dpi=220)
