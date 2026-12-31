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
_FONT_DIRS = ["/mnt/c/Windows/Fonts", "C:/Windows/Fonts"]
_fixed: dict = {}
SCREEN = False


def use(screen: bool = False):
    """IEEE style.  screen=True: same look, 9 pt text and thicker lines so figures stay readable in a browser."""
    global SCREEN
    SCREEN = screen
    for d in _FONT_DIRS:
        for name in ("times.ttf", "timesbd.ttf", "timesi.ttf", "arial.ttf"):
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
        "font.family": "serif", "font.serif": ["Times New Roman", "Times", "Nimbus Roman", "DejaVu Serif"],
        "mathtext.fontset": "stix", "font.size": 9 if screen else 8, "axes.labelsize": 9 if screen else 8,
        "axes.titlesize": 9 if screen else 8, "legend.fontsize": 8 if screen else 7,
        "xtick.labelsize": 8 if screen else 7, "ytick.labelsize": 8 if screen else 7,
        "lines.linewidth": 1.2 if screen else 1.0, "lines.markersize": 4 if screen else 3.5,
        "axes.linewidth": 0.6, "axes.grid": True, "grid.color": LIGHT, "grid.linewidth": 0.4, "grid.linestyle": "-",
        "legend.frameon": False, "figure.facecolor": "white", "savefig.facecolor": "white",
        "savefig.dpi": 600, "figure.dpi": 150 if screen else 600, "savefig.bbox": "tight", "savefig.pad_inches": 0.02,
        "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none",
        "axes.prop_cycle": matplotlib.cycler(color=OKABE_ITO[:7], marker=MARKERS[:7], linestyle=DASHES[:7]),
        "errorbar.capsize": 2, "xtick.direction": "in", "ytick.direction": "in",
        "xtick.top": True, "ytick.right": True, "xtick.minor.visible": False, "ytick.minor.visible": False,
    })
    if screen:   # live time series have hundreds of points: colour + line style only, markers set per call
        plt.rcParams["axes.prop_cycle"] = matplotlib.cycler(color=OKABE_ITO[:7], linestyle=DASHES[:7])


def series(i: int, key: Optional[str] = None, order: Optional[Iterable[str]] = None) -> dict:
    """plot kwargs of series i (or of a named entity, fixed across figures): colour + marker + line style"""
    if key is not None:
        i = _index(key, order)
    return {"color": OKABE_ITO[i % 7], "marker": MARKERS[i % 7], "linestyle": DASHES[i % 7],
            "markerfacecolor": "white" if i % 2 else OKABE_ITO[i % 7], "markeredgewidth": 0.8}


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
    kw.setdefault("constrained_layout", True)
    return plt.subplots(nrows, ncols, figsize=(w, w * aspect), **kw)


def label(ax, x: str, y: str):
    """axis titles; units in parentheses, e.g. 'Time since attack start (s)'"""
    ax.set_xlabel(x)
    ax.set_ylabel(y)


def panel(ax, letter: str):
    """IEEE sub-figure label (a), (b), ... at the top left"""
    ax.text(0.0, 1.02, f"({letter})", transform=ax.transAxes, fontsize=plt.rcParams["font.size"],
            fontweight="bold", va="bottom", ha="left")


def save(fig, stem, formats=("png", "pdf"), dpi: int = 600):
    stem = Path(stem)
    stem.parent.mkdir(parents=True, exist_ok=True)
    for f in formats:
        fig.savefig(stem.with_suffix("." + f), dpi=dpi)
    plt.close(fig)
    return [stem.with_suffix("." + f) for f in formats]
