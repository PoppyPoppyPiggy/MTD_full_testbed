"""
Marking rules shared by every figure (docs/FIGURE_RULES.md).

  ★ star          inflection / transition point: sign change of the second difference of a smoothed curve
                  (inflections), or an event (attack start, MTD applied, recovery complete)
  ▼ / ▲          minimum (largest degradation) / maximum
  dotted line + light band   phase boundary and phase (benign / attack / MTD / recovery), name on top
  * ** ***        p < 0.05 / 0.01 / 0.001 above a pair of bars or boxes (paired test across seeds; name in caption)
  shaded band     95 % confidence interval (t distribution over seeds / folds), n in the legend or caption
"""
from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

STAR = dict(marker="*", s=70, color="black", edgecolor="white", linewidth=0.4, zorder=6)
TRI_DN = dict(marker="v", s=36, color="black", edgecolor="white", linewidth=0.4, zorder=6)
TRI_UP = dict(marker="^", s=36, color="black", edgecolor="white", linewidth=0.4, zorder=6)
# neutral greys for phases, so the bands never compete with data colours or the loss-area shading
PHASE_COLORS = {"benign": "#FFFFFF", "pre": "#FFFFFF", "attack": "#EBEBEB", "mtd": "#DCE8F2", "recovery": "#F5F5F5",
                "post": "#F5F5F5"}


def inflections(x: Sequence[float], y: Sequence[float], smooth: int = 3, min_rel: float = 0.02) -> List[int]:
    """indices where the second difference of the (moving-average smoothed) curve changes sign.
    Second differences smaller than min_rel x (largest |second difference|) are ignored, so noise does not
    produce stars."""
    y = np.asarray(y, float)
    if y.size < 4:
        return []
    k = max(1, min(smooth, y.size // 3))
    ys = y.copy()
    if k > 1:   # centred moving average on the interior only: zero padding at the ends would bend the curve there
        h = k // 2
        ys[h:y.size - (k - 1 - h)] = np.convolve(y, np.ones(k) / k, mode="valid")
    d2 = np.diff(ys, 2)
    # relative to the largest curvature, with a floor so a straight line (rounding noise only) has none
    thr = max(min_rel * np.nanmax(np.abs(d2)), 1e-6 * (np.nanmax(y) - np.nanmin(y)) + 1e-12)
    d2 = np.where(np.abs(d2) < thr, 0, d2)
    out, last = [], 0
    for i, v in enumerate(d2):
        s = np.sign(v)
        if s == 0:
            continue
        if last and s != last:
            out.append(i + 1)
        last = s
    return out


def knee(x: Sequence[float], y: Sequence[float]) -> Optional[int]:
    """point of maximum distance to the chord (Kneedle-style) - the turning point of a saturating curve"""
    x, y = np.asarray(x, float), np.asarray(y, float)
    if x.size < 3:
        return None
    xn = (x - x.min()) / (np.ptp(x) + 1e-12)
    yn = (y - y.min()) / (np.ptp(y) + 1e-12)
    d = np.abs(yn - (yn[0] + (yn[-1] - yn[0]) * xn))
    i = int(np.argmax(d))
    return i if 0 < i < x.size - 1 else None


def star(ax, x, y, text: Optional[str] = None, dy: float = 6):
    ax.scatter([x], [y], **STAR)
    if text:
        ax.annotate(text, (x, y), xytext=(0, dy), textcoords="offset points", ha="center", va="bottom",
                    fontsize="x-small")


def mark_inflections(ax, x, y, method: str = "second-difference", **kw) -> List[int]:
    x, y = np.asarray(x, float), np.asarray(y, float)
    idx = inflections(x, y, **kw) if method == "second-difference" else [i for i in [knee(x, y)] if i is not None]
    for i in idx:
        ax.scatter([x[i]], [y[i]], **STAR)
    return idx


def mark_extrema(ax, x, y, which=("min",), fmt: str = "{:.2f}"):
    x, y = np.asarray(x, float), np.asarray(y, float)
    if not np.isfinite(y).any():
        return
    if "min" in which:
        i = int(np.nanargmin(y))
        ax.scatter([x[i]], [y[i]], **TRI_DN)
        right = x[i] < np.nanmin(x) + 0.7 * (np.nanmax(x) - np.nanmin(x))
        ax.annotate(f"min {fmt.format(y[i])}", (x[i], y[i]), xytext=(6 if right else -6, 4),
                    textcoords="offset points", ha="left" if right else "right", va="bottom", fontsize="x-small")
    if "max" in which:
        i = int(np.nanargmax(y))
        ax.scatter([x[i]], [y[i]], **TRI_UP)
        ax.annotate(fmt.format(y[i]), (x[i], y[i]), xytext=(0, 5), textcoords="offset points", ha="center",
                    va="bottom", fontsize="x-small")


def phases(ax, spans: Iterable[Tuple[str, float, float]], label_y: float = 1.0):
    """spans: (name, start, end) in x units; light band + dotted boundaries + name above the axes"""
    for name, a, b in spans:
        if b <= a:
            continue
        ax.axvspan(a, b, color=PHASE_COLORS.get(name, "#F2F2F2"), alpha=0.6, lw=0, zorder=0)
        for v in (a, b):
            ax.axvline(v, color="#555555", lw=0.5, ls=":", zorder=1)
        ax.text((a + b) / 2, label_y, name, transform=ax.get_xaxis_transform(), ha="center", va="bottom",
                fontsize="x-small", color="#333333")


def p_stars(p: float) -> str:
    return "***" if p < 0.001 else "**" if p < 0.01 else "*" if p < 0.05 else "n.s."


def sig_bracket(ax, x1: float, x2: float, y: float, p: float, h: float = 0.02):
    """bracket between two bars / boxes with the significance stars of p"""
    ax.plot([x1, x1, x2, x2], [y, y + h, y + h, y], color="black", lw=0.6, marker="", ls="-")
    ax.text((x1 + x2) / 2, y + h, p_stars(p), ha="center", va="bottom", fontsize="small")


def ci95(values: Sequence[float]) -> Tuple[float, float]:
    """mean and half-width of the 95 % t-interval"""
    from scipy import stats
    v = np.asarray([x for x in values if x is not None and np.isfinite(x)], float)
    if v.size < 2:
        return (float(v.mean()) if v.size else np.nan, 0.0)
    return float(v.mean()), float(stats.t.ppf(0.975, v.size - 1) * v.std(ddof=1) / np.sqrt(v.size))


def paired_test(a: Sequence[float], b: Sequence[float]) -> Tuple[str, float]:
    """Wilcoxon signed-rank for >= 6 pairs, else paired t-test"""
    from scipy import stats
    a, b = np.asarray(a, float), np.asarray(b, float)
    if a.size >= 6 and np.any(a != b):
        return "Wilcoxon signed-rank", float(stats.wilcoxon(a, b).pvalue)
    if a.size >= 2 and np.any(a != b):
        return "paired t-test", float(stats.ttest_rel(a, b).pvalue)
    return "n/a", 1.0


def resilience(ax, t, q, t_attack: Optional[float] = None, t_detect: Optional[float] = None,
               t_respond: Optional[float] = None, t_recover: Optional[float] = None, q0: float = 1.0, **plot_kw):
    """Bruneau (2003) resilience triangle: Q(t), shaded loss area against the nominal level q0, ▼ at the
    minimum and ★ at attack / detection / response / recovery events"""
    t, q = np.asarray(t, float), np.asarray(q, float)
    ax.plot(t, q, **plot_kw)
    ax.fill_between(t, q, q0, where=q < q0, color="#D55E00", alpha=0.18, lw=0, label="Resilience loss area")
    ax.axhline(q0, color="#555555", lw=0.5, ls="--")
    mark_extrema(ax, t, q, ("min",))
    for name, tv in (("attack", t_attack), ("detect", t_detect), ("respond", t_respond), ("recover", t_recover)):
        if tv is not None and np.isfinite(tv):
            yv = float(np.interp(tv, t, q))
            star(ax, tv, yv, f"$t_{{\\mathrm{{{name}}}}}$")


def ecdf(ax, x, label: str = None, p95: bool = True, **kw):
    """empirical CDF; vertical dashed line at the 95th percentile"""
    x = np.sort(np.asarray([v for v in x if v is not None and np.isfinite(v)], float))
    if not x.size:
        return
    kw = dict(kw)
    kw["marker"] = ""                      # the style's cycler adds markers; an ECDF is a line
    line, = ax.step(x, np.arange(1, x.size + 1) / x.size, where="post", label=label, **kw)
    if p95:
        q = float(np.percentile(x, 95))
        ax.axvline(q, color=line.get_color(), lw=0.6, ls="--")
        ax.text(q, 0.03, f" p95={q:.1f}", rotation=90, va="bottom", ha="right", fontsize="x-small",
                color=line.get_color())
