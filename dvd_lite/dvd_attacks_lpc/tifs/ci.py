"""Small interval helpers shared by the measurement scripts and the analysis tools."""
from __future__ import annotations

import math
from typing import Iterable, Optional

import numpy as np


def wilson(k: int, n: int, z: float = 1.96) -> dict:
    """proportion k/n with the Wilson score 95 % interval (well-behaved at 0 and n, unlike the Wald interval)"""
    if n <= 0:
        return {"k": int(k), "n": 0, "p": None, "lo": None, "hi": None}
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return {"k": int(k), "n": int(n), "p": p, "lo": max(0.0, c - h), "hi": min(1.0, c + h)}


def summarize_times(v: Iterable[Optional[float]]) -> dict:
    a = np.array([float(x) for x in v if x is not None], dtype=float)
    if a.size == 0:
        return {"n": 0, "median": None, "p95": None, "mean": None}
    return {"n": int(a.size), "median": float(np.median(a)), "p95": float(np.percentile(a, 95)),
            "mean": float(a.mean()), "min": float(a.min()), "max": float(a.max())}
