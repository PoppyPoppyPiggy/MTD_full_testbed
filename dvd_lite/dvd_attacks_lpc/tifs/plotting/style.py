"""
One figure style for every plot of the project (Nature figure guidelines).

    from tifs.plotting import style as S
    S.use()
    fig, ax = S.figure("single", 0.75)          # 89 mm wide, 0.75 x width high
    ...
    S.label(ax, "Attack steps seen", "Scenario identification accuracy")   # axis titles with units
    S.panel(ax, "a")
    S.save(fig, out_dir / "fig_name")           # fig_name.png (600 dpi) + fig_name.pdf (vector)

Colours: Okabe-Ito (colour-blind safe); a model or mechanism keeps its colour in every figure (color_for).
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402

STYLE = Path(__file__).with_name("nature.mplstyle")
MM = 1 / 25.4
WIDTH = {"single": 89 * MM, "onehalf": 120 * MM, "double": 183 * MM}
OKABE_ITO = ["#0072B2", "#D55E00", "#009E73", "#E69F00", "#CC79A7", "#56B4E9", "#F0E442", "#000000"]
GREY, LIGHT = "#7F7F7F", "#E5E5E5"
_FONT_DIRS = ["/mnt/c/Windows/Fonts", "C:/Windows/Fonts", "/usr/share/fonts/truetype/msttcorefonts"]
_fixed: dict = {}


def use():
    """apply the style; register Arial from the Windows fonts when WSL has no Arial of its own"""
    for d in _FONT_DIRS:
        for name in ("arial.ttf", "arialbd.ttf", "ariali.ttf", "Arial.ttf"):
            p = Path(d) / name
            if p.exists():
                try:
                    font_manager.fontManager.addfont(str(p))
                except Exception:  # noqa: BLE001
                    pass
    plt.style.use(str(STYLE))


def color_for(key: str, order: Optional[Iterable[str]] = None) -> str:
    """fixed colour per entity (first come, first served unless an order is given); never by rank"""
    if order is not None:
        order = list(order)
        if key in order:
            return OKABE_ITO[order.index(key) % len(OKABE_ITO)]
    if key not in _fixed:
        _fixed[key] = OKABE_ITO[len(_fixed) % len(OKABE_ITO)]
    return _fixed[key]


def figure(width: str = "single", aspect: float = 0.75, nrows: int = 1, ncols: int = 1, **kw):
    w = WIDTH.get(width, width) if isinstance(width, str) else width * MM
    return plt.subplots(nrows, ncols, figsize=(w, w * aspect), constrained_layout=True, **kw)


def label(ax, x: str, y: str):
    """axis titles; write the unit in brackets, e.g. 'Time since attack start (s)'"""
    ax.set_xlabel(x)
    ax.set_ylabel(y)


def panel(ax, letter: str):
    ax.text(-0.02, 1.02, letter, transform=ax.transAxes, fontsize=8, fontweight="bold", va="bottom", ha="right")


def save(fig, stem, formats=("png", "pdf"), dpi: int = 600):
    stem = Path(stem)
    stem.parent.mkdir(parents=True, exist_ok=True)
    for f in formats:
        fig.savefig(stem.with_suffix("." + f), dpi=dpi)
    plt.close(fig)
    return [stem.with_suffix("." + f) for f in formats]
