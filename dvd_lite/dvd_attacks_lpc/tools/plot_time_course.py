#!/usr/bin/env python3
"""Time-course, mission and trade-off figures in the project's one style (docs/FIGURE_RULES.md).

    python3 tools/plot_time_course.py FIGDIR [name ...]     every figure twice: slide_ko/ (PNG) and paper_en/ (PNG and PDF)
Data: docs/evidence/time_course/*.json (tools/time_course_data.py), docs/evidence/s45_move_timing, the recorded DVD flight.
"""
import gzip
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tifs.plotting import style as S  # noqa: E402

EV = ROOT / "docs/evidence"
load = lambda n: json.loads((EV / "time_course" / f"{n}.json").read_text())  # noqa: E731
_ = S.pick
GOALS = [("SC6_web_pivot", "웹 계정 탈취\n→ 비행 모드 변경", "web account,\nthen flight mode"), ("SC2_mode_hijack", "비행 모드\n강제 변경", "flight mode\nhijack"),
         ("SC1_mission_hijack", "비행 경로\n바꿔치기", "route\nreplacement"), ("SC3_crash", "비행 종료\n명령", "flight\ntermination")]


def earlier(arm):
    """label of the PPO arms in Campaign B, which ran the version before §45"""
    return dict(label=_("이전 ", "earlier ") + S.policy(arm)["label"]) if arm.startswith("ppo") else {}


def legend(fig, ax, n, rows=1):
    h, lab = ax.get_legend_handles_labels()
    fig.legend(h, lab, loc="outside lower center", ncols=-(-n // rows), handlelength=2.6, columnspacing=1.6)


def time_course(name):
    d, sim = load(name), name == "simulated"
    arms = ["none", "constant", "cti_stage", "ppo_nocti", "ppo_cti"] if sim else ["none", "constant", "ppo_nocti", "ppo"]
    fig, ax = S.figure("double", .74 if S.MEDIUM == "slide" else .62, 2, 2, sharex=True)
    t = np.array(d["t"])
    for a in arms:
        x = d["arms"][a]
        for i, k in ((0, "depth"), (1, "kept")):
            S.curve(ax[0, i], t, *[100 * np.array(x[k][q]) for q in ("mean", "lo", "hi")], a, **({} if sim else earlier(a)))
        if a != "none":
            w = d.get("move_bin_s", 30)
            m = {q: np.array(x["moves"][q]) for q in ("mean", "lo", "hi")}
            y = m["mean"].sum(0)
            ax[1, 0].plot(t[0] + w * (np.arange(len(y)) + .5), y, **S.policy(a))
        if x["attack"] and a == ("ppo_cti" if sim else "ppo"):
            S.curve(ax[1, 1], t[0] + 10 * (np.arange(len(x["attack"]["mean"])) + .5), *[100 * np.array(x["attack"][q]) for q in ("mean", "lo", "hi")], a)
    S.panel(ax[0, 0], "a", _("공격이 나아간 정도 (낮을수록 좋음)", "attack progress (lower is better)"))
    S.panel(ax[0, 1], "b", _("기체가 지켜진 비행 (높을수록 좋음)", "vehicle not changed (higher is better)"))
    S.panel(ax[1, 0], "c", _("주소·포트를 옮긴 빈도", "address and port moves"))
    S.panel(ax[1, 1], "d", _("CTI가 공격으로 본 확률", "attack probability given by CTI"))
    ax[0, 0].set(ylabel=_("끝낸 공격 단계 (%)", "steps done (%)"), ylim=(0, 103))
    ax[0, 1].set(ylabel=_("비행 비율 (%)", "flights (%)"), ylim=(0, 103))
    ax[1, 0].set(ylabel=_("분당 횟수", "moves per min"), ylim=(0, None))
    ax[1, 1].set(ylabel=_("확률 (%)", "probability (%)"), ylim=(0, 103))
    for a in (*ax[0], ax[1, 1]):
        a.set_yticks(range(0, 101, 25))
    for a in ax.flat:
        a.set_xlim(t[0], 300)
        a.set_xticks(range(-60 if sim else 0, 301, 60))
        if sim:
            a.axvspan(-60, 0, color=S.LIGHT, alpha=.55, lw=0, zorder=0)
    for a in ax[1]:
        a.set_xlabel(_("공격 시작 뒤 시간 (초)", "time since attack start (s)"))
    if sim:
        ax[1, 0].text(-30, ax[1, 0].get_ylim()[1] * .97, _("평시", "quiet"), ha="center", va="top", color=S.MUTED, fontsize=S.plt.rcParams["legend.fontsize"])
    legend(fig, ax[0, 0], len(arms), 2 if sim and S.MEDIUM == "slide" else 1)
    if sim:
        S.headline(fig, "새 PPO+CTI는 정찰 직후에 몰아서 옮겨 기체를 더 오래 지킨다", "시뮬레이터, 정책마다 비행 9,600회 (학습 10번 × 960회), 띠는 95% 구간(매우 좁음)")
    else:
        S.headline(fig, "MTD는 공격을 늦추지만, 이전 정책끼리의 차이는 확인되지 않았다", "테스트베드 실측(12/31), 정책마다 30회, (a)(b)(d)의 띠는 95% 구간")
    return fig


def mission(_name):
    rows = [json.loads(x) for x in (EV / "dvd_flight_timeline_20261215.jsonl").read_text().splitlines()]
    f = [(r["t"], r["alt"], r["wp"]) for r in rows if "alt" in r and r["t"] <= 200]
    d = load("measured")["goals"]
    fig = S.plt.figure(figsize=(12, 10.2) if S.MEDIUM == "slide" else (7.16, 5.3), layout="constrained")
    g = fig.add_gridspec(2, 2, height_ratios=(1, 1.35))
    a, b, c = fig.add_subplot(g[0, 0]), fig.add_subplot(g[0, 1]), fig.add_subplot(g[1, :])
    k, small = S.scale(), S.plt.rcParams["legend.fontsize"]
    t, alt, wp = map(np.array, zip(*f))
    for x in (a, b):
        x.axvspan(31.7, 132.6, color="#0072B2", alpha=.10, lw=0, zorder=0)
        x.set(xlim=(0, 200), xlabel=_("비행 시간 (초)", "flight time (s)"))
        x.set_xticks(range(0, 201, 40))
    a.plot(t, alt, color=S.INK, lw=1.3 * k, ls="-", marker="None")
    a.set(ylabel=_("고도 (m)", "altitude (m)"), ylim=(-.1, 4))
    a.text(82, 3.55, _("경로점 비행 101초", "waypoint leg, 101 s"), ha="center", va="center", fontsize=small, color="#005A8C")
    fly = (t >= 31) & (t <= 154)
    b.plot(t[fly], wp[fly], color=S.INK, lw=1.3 * k, ls="-", marker="None")
    b.set(ylabel=_("지난 경로점 (개)", "waypoints reached"), ylim=(0, 66))
    b.set_yticks([0, 20, 40, 59])
    S.panel(a, "a", _("임무 한 번의 고도", "altitude of one mission"))
    S.panel(b, "b", _("임무 한 번의 진행", "progress of one mission"))
    arms = ["none", "constant", "ppo_nocti", "ppo"]
    c.axhspan(0, 69.5, color="#0072B2", alpha=.10, lw=0, zorder=0)
    for i, (sc, ko, en) in enumerate(GOALS):
        for j, arm in enumerate(arms):
            v = np.array(sorted(x[1] for x in d[sc][arm]))
            x0, kw = i + (j - 1.5) * .2, S.policy(arm, True)
            x = x0 + np.linspace(-.05, .05, len(v))
            for hit in (True, False):
                q = (v < 300) == hit
                c.plot(x[q], v[q], ls="none", marker=kw["marker"], ms=kw["markersize"], color=kw["color"], mec=kw["color"],
                       mfc=kw["color"] if hit else "white", mew=.9 * k, zorder=4, label=(kw | earlier(arm))["label"] if i == 0 and hit else None)
            c.plot([x0 - .08, x0 + .08], [np.median(v)] * 2, color=kw["color"], lw=1.6 * k, ls="-", marker="None", zorder=3)
    c.set(ylabel=_("기체 변경이 확인된 시각 (초)", "vehicle change confirmed (s)"), ylim=(0, 318), xlim=(-.5, 3.5))
    c.set_yticks([0, 60, 120, 180, 240, 300], ["0", "60", "120", "180", "240", _("끝까지\n지켜짐", "never")])
    c.set_xticks(range(4), [_(q[1].replace("→", "뒤").replace("\n뒤 ", " 뒤\n"), q[2]) for q in GOALS])
    c.tick_params(axis="x", length=0)
    c.text(3.47, 36, _("경로점 비행이 끝나기 전 (실측)", "waypoint leg still flying (measured)"), ha="right", va="center", fontsize=small, color="#005A8C")
    S.panel(c, "c", _("공격 시작부터 기체가 바뀔 때까지 (목표별 5회, 가로선은 중앙값)", "from attack start to vehicle change (5 runs each, bar = median)"))
    fig.legend(*c.get_legend_handles_labels(), loc="outside lower center", ncols=4)
    S.headline(fig, "기체를 바꾼 공격 74회 중 73회는 경로점 비행이 끝난 뒤였다", "테스트베드 실측, (a)(b) 비행 1회(12/15), (c) 정책마다 30회 중 기체를 바꾸는 목표 20회(12/31)")
    return fig


def raster(_name):
    d = load("simulated")["arms"]
    arms = ["constant", "ppo_cti"]
    fig, ax = S.figure("double", .64 if S.MEDIUM == "slide" else .5, 1, 2, sharey=True)
    for a, arm in zip(ax, arms):
        for m in S.MECH:
            p = [(t, i) for t, q, i in d[arm]["raster"] if q == m]
            kw = S.mech(m)
            a.scatter(*(zip(*p) if p else ([], [])), s=16 * S.scale() ** 2, color=kw["color"], marker=kw["marker"], lw=0, label=kw["label"], zorder=3)
        ch = [(t, i) for i, t in enumerate(d[arm]["changed"]) if t is not None]
        for t, i in ch:
            a.plot([t, 300], [i, i], color="#C9C9C9", lw=5 * S.scale(), zorder=1, ls="-", marker="None", solid_capstyle="butt")
        a.scatter(*(zip(*ch) if ch else ([], [])), s=26 * S.scale() ** 2, color=S.INK, marker="X", lw=0, label=_("기체가 바뀜", "vehicle changed"), zorder=4)
        a.axvspan(-60, 0, color=S.LIGHT, alpha=.55, lw=0, zorder=0)
        a.set(xlim=(-60, 300), ylim=(11.7, -.7), xlabel=_("공격 시작 뒤 시간 (초)", "time since attack start (s)"))
        a.set_xticks(range(-60, 301, 60))
        a.set_yticks(range(12), range(1, 13))
        a.grid(axis="x", visible=False)
    ax[0].set_ylabel(_("비행 번호", "flight"))
    S.panel(ax[0], "a", S.policy("constant")["label"])
    S.panel(ax[1], "b", S.policy("ppo_cti")["label"])
    h, lab = ax[1].get_legend_handles_labels()
    fig.legend(h, lab, loc="outside lower center", ncols=4, handletextpad=.3)
    S.headline(fig, "PPO+CTI는 정찰 때 포트를, 침투 때 IP를 옮긴다", "시뮬레이터, 같은 공격을 받은 비행 12회, 회색 바탕은 공격 전, 회색 띠는 기체가 바뀐 뒤")
    return fig


def tradeoff(_name):
    z = json.loads(gzip.open(EV / "s45_move_timing/test_rows.json.gz", "rt").read())
    z = [r for r in z if r["flight"] == 900 and r["ip_max"] == 2]
    fig, ax = S.figure("double", .6 if S.MEDIUM == "slide" else .46, 1, 2)
    others = {"ppo_discrete": (_("이산 행동 PPO", "discrete PPO"), "v"), "dqn": ("DQN", "P"), "ppo_rate": (_("이전 PPO", "earlier PPO"), "*")}
    for a, m in zip(ax, ("R", "P")):
        for arm in ("constant", "cti_stage", "ppo_nocti", "ppo_cti", *others):
            sel = [r for r in z if (r["arm"] == "constant_curve" and r["mech"] == [0, 1] if arm == "constant" else r["arm"] == arm)]
            key = "rate" if arm == "constant" else "price"
            pts = []
            for v in sorted({r[key] for r in sel}):
                q = [r for r in sel if r[key] == v]
                y = np.array([r[m] for r in q]) * 100
                pts.append((np.mean([r["moves"] for r in q]), y.mean(), 2.262 * y.std(ddof=1) / len(y) ** .5))
            x, y, e = map(np.array, zip(*sorted(pts)))
            kw = S.policy(arm, True) if arm in S.POLICY else dict(label=others[arm][0], color="#8A8A8A", marker=others[arm][1], lw=.7 * S.scale(), ls="-", ms=4.6 * S.scale(), mec="white", mew=.5 * S.scale(), zorder=2)
            if arm != "constant":
                a.errorbar(x, y, e, fmt="none", ecolor=kw["color"], elinewidth=.8 * S.scale(), capsize=0, zorder=kw["zorder"])
            a.plot(x, y, **kw)
        none = 100 * np.mean([r[m] for r in z if r["arm"] == "none"])
        a.axhline(none, color="#8A8A8A", ls=(0, (1, 1.5)), lw=1 * S.scale(), label=S.policy("none")["label"])
        a.set(xscale="log", xlim=(.15, 80), xlabel=_("비행 15분 동안 옮긴 횟수", "moves per 15 min flight"))
        a.set_xticks([.2, .5, 1, 2, 5, 10, 20, 50], ["0.2", "0.5", "1", "2", "5", "10", "20", "50"])
        a.minorticks_off()
    ax[0].set_ylabel(_("임무 유지율 R (%)", "mission kept R (%)"))
    ax[1].set_ylabel(_("공격 진척 P (%)", "attack progress P (%)"))
    S.panel(ax[0], "a", _("높을수록 좋음", "higher is better"))
    S.panel(ax[1], "b", _("낮을수록 좋음", "lower is better"))
    legend(fig, ax[0], 8, 2)
    S.headline(fig, "같은 횟수를 옮겨도 PPO+CTI가 임무를 더 오래 지킨다", "시뮬레이터, 점은 이동 비용 설정마다 학습 10번의 평균, 세로선은 95% 구간")
    return fig


FIGS = {"time_measured": lambda n: time_course("measured"), "time_simulated": lambda n: time_course("simulated"),
        "mission": mission, "moves_per_flight": raster, "tradeoff": tradeoff}


def main(out, names=None, check=None):
    for medium, lang, sub, fmt in (("slide", "ko", "slide_ko", ("png",)), ("paper", "en", "paper_en", ("png", "pdf"))):
        S.use(medium=medium, lang=lang)
        for n in names or FIGS:
            fig = FIGS[n](n)
            if check:
                fig.savefig("/tmp/check.png")
                print("==", medium, n)
                check(fig, "/tmp/check.png", 13.33 if medium == "slide" else 7.2, 18 if medium == "slide" else 7, pictures=False)
            S.save(fig, Path(out) / sub / n, fmt, dpi=160 if medium == "slide" else 600)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
