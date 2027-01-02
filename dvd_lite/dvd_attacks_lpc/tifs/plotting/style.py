"""
One figure style for every plot of the project: IEEE Transactions (TIFS) figure rules, via SciencePlots
('science', 'ieee', 'no-latex') with Times 8 pt, single column 3.5 in, double column 7.16 in.

    from tifs.plotting import style as S
    S.use()                                    # paper (print sizes); S.use(screen=True) for HTML pages
    fig, ax = S.figure("single", 0.75)         # 3.5 in wide, 0.75 x width high
    for i, (name, y) in enumerate(series):
        ax.plot(x, y, **S.series(i), label=name)   # colour + marker + line style differ (readable in greyscale)
    S.label(ax, "Attack steps seen", "Scenario identification accuracy")    # axis titles with units
    S.panel(ax, "a")
    S.save(fig, out_dir / "fig_name")          # fig_name.png (600 dpi) + fig_name.pdf (vector)

One entity, one look: S.policy("ppo_cti") gives the fixed name, colour, marker and line of a policy, S.mech("ip_shuffle")
those of a mechanism; no figure chooses its own.  S.use(medium="slide", lang="ko") draws the same figure for a slide
(12 in wide, smallest text 18 pt); S.pick("한국어", "English") chooses the wording.

Annotation rules (inflection stars, extrema triangles, phase bands, significance stars): tifs/plotting/annotate.py,
docs/FIGURE_RULES.md.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

IN = 1.0
MM = 1 / 25.4
WIDTH = {"single": 3.5, "onehalf": 5.0, "double": 7.16}
# colour-blind safe, distinct in greyscale together with markers and dashes (Okabe-Ito order)
OKABE_ITO = ["#0072B2", "#D55E00", "#009E73", "#E69F00", "#CC79A7", "#56B4E9", "#000000", "#F0E442"]
MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*"]
DASHES = ["-", "--", "-.", ":", (0, (5, 1)), (0, (3, 1, 1, 1, 1, 1)), (0, (1, 1)), (0, (8, 2))]
GREY, LIGHT = "#7F7F7F", "#E5E5E5"
KO_FONTS = ["NanumGothic", "Malgun Gothic", "Noto Sans CJK KR", "Noto Sans KR"]
_FONT_DIRS = ["/mnt/c/Windows/Fonts", "C:/Windows/Fonts"]
_fixed: dict = {}
SCREEN = False
LANG, MEDIUM = "en", "paper"
INK, MUTED = "#222222", "#6B6B6B"
# policy -> (Korean, English, colour, marker, line, width).  Blue = PPO with CTI, orange = PPO without CTI, purple = the
# hand-written CTI rule, black = constant rate, grey = no MTD and context; checked for colour-blind separation (all pairs)
POLICY = {
    "none": ("방어 없음", "no MTD", "#8A8A8A", "x", (0, (1, 1.5)), 1.0),
    "constant": ("고정 이동률", "constant rate", "#111111", "D", (0, (5, 2)), 1.0),
    "cti_stage": ("CTI 단계 규칙", "CTI stage rule", "#8E4585", "^", (0, (6, 1.5, 1, 1.5)), 1.0),
    "ppo_nocti": ("PPO, CTI 없음", "PPO without CTI", "#C84E00", "s", (0, (3, 1.2)), 1.0),
    "ppo_cti": ("PPO+CTI", "PPO+CTI", "#0072B2", "o", "-", 1.8),
}
POLICY["ppo"] = POLICY["ppo_cti"]                     # name of the PPO+CTI arm in the older campaigns
MECH = {                                              # moving mechanism -> (Korean, English, colour, marker)
    "ip_shuffle": ("IP 주소 이동", "IP address move", "#0072B2", "o"),
    "mav_port_hop": ("MAVLink 포트 이동", "MAVLink port move", "#C84E00", "^"),
    "web_port_hop": ("웹 포트 이동", "web port move", "#8E4585", "s"),
}


def use(screen: bool = False, medium: str = "paper", lang: str = "en"):
    """IEEE style.  screen=True: same look, 9 pt text and thicker lines so figures stay readable in a browser.
    medium="slide": the same figure 12 in wide with 18 to 22 pt text.  lang="ko": Korean wording and a Hangul font."""
    global SCREEN, LANG, MEDIUM
    SCREEN, LANG, MEDIUM = screen, lang, medium
    for d in _FONT_DIRS:
        for name in ("times.ttf", "timesbd.ttf", "timesi.ttf", "arial.ttf", "malgun.ttf"):
            p = Path(d) / name
            if p.exists():
                try:
                    font_manager.fontManager.addfont(str(p))
                except Exception:  # noqa: BLE001
                    pass
    try:
        import scienceplots  # noqa: F401
        plt.style.use(["science", "ieee", "no-latex"])
    except Exception:  # noqa: BLE001  (SciencePlots missing: the rcParams below give the same rules)
        plt.style.use("default")
    plt.rcParams.update({
        "font.family": "serif", "font.serif": ["Times New Roman", "Times", "Liberation Serif", "Nimbus Roman", "DejaVu Serif"],
        "mathtext.fontset": "stix", "font.size": 9 if screen else 8, "axes.labelsize": 9 if screen else 8,
        "axes.titlesize": 9 if screen else 8, "legend.fontsize": 8 if screen else 7,
        "xtick.labelsize": 8 if screen else 7, "ytick.labelsize": 8 if screen else 7,
        "lines.linewidth": 1.2 if screen else 1.0, "lines.markersize": 4 if screen else 3.5,
        "axes.linewidth": 0.6, "axes.grid": True, "grid.color": LIGHT, "grid.linewidth": 0.4, "grid.linestyle": "-",
        "legend.frameon": False, "figure.facecolor": "white", "savefig.facecolor": "white",
        "savefig.dpi": 600, "figure.dpi": 150 if screen else 600, "savefig.bbox": "tight", "savefig.pad_inches": 0.02,
        "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none",
        "axes.prop_cycle": matplotlib.cycler(color=OKABE_ITO[:7], marker=MARKERS[:7], linestyle=DASHES[:7]),
        "errorbar.capsize": 2, "xtick.direction": "out", "ytick.direction": "out",
        "xtick.top": False, "ytick.right": False, "axes.spines.top": False, "axes.spines.right": False,
        "axes.axisbelow": True, "axes.titlelocation": "left", "text.color": INK, "axes.labelcolor": INK, "xtick.minor.visible": False, "ytick.minor.visible": False,
    })
    if lang == "ko":
        have = {f.name for f in font_manager.fontManager.ttflist}
        plt.rcParams.update({"font.family": [next((f for f in KO_FONTS if f in have), "DejaVu Sans")],
                             "axes.unicode_minus": False, "axes.formatter.use_mathtext": False})
    if medium == "slide":
        plt.rcParams.update({"font.size": 20, "axes.labelsize": 20, "axes.titlesize": 20, "legend.fontsize": 19,
                             "xtick.labelsize": 18, "ytick.labelsize": 18, "lines.linewidth": 2.2, "lines.markersize": 9,
                             "axes.linewidth": 1.2, "figure.constrained_layout.h_pad": .09, "figure.constrained_layout.w_pad": .09, "grid.linewidth": 0.8, "xtick.major.width": 1.2, "ytick.major.width": 1.2,
                             "xtick.major.size": 6, "ytick.major.size": 6, "savefig.dpi": 160, "figure.dpi": 100})
    if screen:   # live time series have hundreds of points: colour + line style only, markers set per call
        plt.rcParams["axes.prop_cycle"] = matplotlib.cycler(color=OKABE_ITO[:7], linestyle=DASHES[:7])


def series(i: int, key: Optional[str] = None, order: Optional[Iterable[str]] = None) -> dict:
    """plot kwargs of series i (or of a named entity, fixed across figures): colour + marker + line style"""
    if key is not None:
        i = _index(key, order)
    return {"color": OKABE_ITO[i % 7], "marker": MARKERS[i % 7], "linestyle": DASHES[i % 7],
            "markerfacecolor": "white" if i % 2 else OKABE_ITO[i % 7], "markeredgewidth": 0.8}


def pick(ko: str, en: str) -> str:
    return ko if LANG == "ko" else en


def scale() -> float:
    """line widths and marker sizes of this medium relative to the paper figure"""
    return 2.2 if MEDIUM == "slide" else 1.0


def policy(key: str, marker: bool = False) -> dict:
    """plot kwargs of a policy: label, colour, line (and marker), the same in every figure"""
    ko, en, c, m, ls, lw = POLICY[key]
    kw = dict(label=pick(ko, en), color=c, linestyle=ls, linewidth=lw * scale(), marker="None", zorder=4 if key in ("ppo", "ppo_cti") else 3)
    if marker:
        kw |= dict(marker=m, markersize=4.2 * scale(), markeredgecolor=c if m == "x" else "white", markeredgewidth=.6 * scale())
    return kw


def mech(key: str) -> dict:
    ko, en, c, m = MECH[key]
    return dict(label=pick(ko, en), color=c, marker=m)


def curve(ax, t, y, lo, hi, key: str, **kw):
    """a policy's mean over time with its 95 % interval as a band"""
    ax.fill_between(t, lo, hi, color=POLICY[key][2], alpha=.11, linewidth=0, zorder=2)
    return ax.plot(t, y, **(policy(key) | kw))


def headline(fig, finding: str, source: str):
    """slides only: the finding as the title and, below it, where the numbers come from (a paper says both in the caption)"""
    if MEDIUM == "slide":
        fig.suptitle(finding + "\n", x=.01, ha="left", fontsize=23, fontweight="bold", linespacing=1.5)
        fig.text(.01, .985 - 34 * 1.35 / 72 / fig.get_figheight(), source, ha="left", va="top", fontsize=18, color=MUTED)


def _index(key, order=None):
    if order is not None and key in list(order):
        return list(order).index(key)
    if key not in _fixed:
        _fixed[key] = len(_fixed)
    return _fixed[key]


def color_for(key: str, order: Optional[Iterable[str]] = None) -> str:
    return OKABE_ITO[_index(key, order) % 7]


def hatch_for(i: int) -> str:
    return ["", "////", "\\\\\\\\", "xxx", "...", "---", "+++", "ooo"][i % 8]


def figure(width="single", aspect: float = 0.72, nrows: int = 1, ncols: int = 1, **kw):
    w = WIDTH.get(width, width) if isinstance(width, str) else float(width)
    if MEDIUM == "slide":
        w = {"single": 7.0, "onehalf": 9.5, "double": 12.0}.get(width, w)
    kw.setdefault("constrained_layout", True)
    return plt.subplots(nrows, ncols, figsize=(w, w * aspect), **kw)


def label(ax, x: str, y: str):
    """axis titles; units in parentheses, e.g. 'Time since attack start (s)'"""
    ax.set_xlabel(x)
    ax.set_ylabel(y)


def panel(ax, letter: str, title: str = ""):
    """IEEE sub-figure label (a), (b), ... at the top left, with what the panel shows"""
    ax.set_title(f"({letter}) {title}".rstrip(), loc="left")


def save(fig, stem, formats=("png", "pdf"), dpi: int = 600):
    stem = Path(stem)
    stem.parent.mkdir(parents=True, exist_ok=True)
    for f in formats:
        fig.savefig(stem.with_suffix("." + f), dpi=dpi)
    plt.close(fig)
    return [stem.with_suffix("." + f) for f in formats]
