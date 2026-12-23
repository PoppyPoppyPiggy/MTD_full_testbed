"""Resilience of the drone mission under a scenario attack, from a measured performance curve Q(t) in [0, 1].

Performance curve (per 1 s window, all components measured, no weights):
  Q_c2(t)   C2 continuity x delivery.  Continuity = 1 while the last FC heartbeat on the C2 link is at most
            1.5 nominal periods old, falling linearly to 0 at FS_GCS_TIMEOUT (5 s, ArduPilot GCS failsafe);
            delivery = received / (received + lost) FC packets in that second (MAVLink sequence numbers).
  Q_int(t)  mission integrity: 1 until the end of the first attack step whose ground truth shows the real
            vehicle state changed (mode, armed, mission count read on the CC), 0 afterwards.
  Q(t)      = Q_c2(t) * Q_int(t)

Metrics over the attack horizon [t_a, t_b + 15 s] (first attempt's start to the end of the last attempt or re-scan):
  loss_area     sum (1 - Q) dt          resilience-triangle loss, Bruneau et al. 2003 (Q on a 0-1 scale)
  R_norm        sum Q dt / sum 1 dt     performance-ratio form, Ouyang et al. 2012 (target performance = 1)
  R_hrm         (Q(t_end) - Q_d) / (Q_0 - Q_d)   recovery / loss ratio, Henry & Ramirez-Marquez 2012;
                Q_0 = mean pre-attack Q, Q_d = min Q after t_a; undefined (NaN) when nothing was lost
  q_min, t_to_min
  t_detect      first decision after t_a at which the CTI's top technique is not benign  (closed loop only)
  t_respond     first decision after t_a with an MTD mechanism active (1 s = already active when the first
                attack window closed); t_detect likewise counts from t_a to the decision, so >= 1 s
  t_recover     first time after the minimum at which Q >= 0.95 Q_0 for 5 consecutive s (NaN: not recovered)
  objective_reached   the scenario's final step achieved its real effect (ground truth)
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from ..config import FS_GCS_TIMEOUT_S, HEARTBEAT_HZ
from ..run_record import attack_end, attack_start

RECOVER_FRAC, RECOVER_HOLD_S = 0.95, 5
POST_S = 15


def q_c2(series: pd.DataFrame) -> np.ndarray:
    ok = 1.5 / HEARTBEAT_HZ
    age = series.hb_age_s.to_numpy(dtype=float)
    cont = np.clip((FS_GCS_TIMEOUT_S - age) / (FS_GCS_TIMEOUT_S - ok), 0.0, 1.0)
    cont = np.where(np.isnan(age), 0.0, cont)
    rx, lost = series.fc_rx.to_numpy(dtype=float), series.fc_lost.to_numpy(dtype=float)
    # expected packets in the second: sequence-based count, but at least 90 % of the run's nominal rate, so an
    # outage that sequence gaps cannot see (> 32 packets or > 2 s) still lowers delivery (fc_nominal is 0 once
    # fc_stream_div changed the telemetry rates: then only the sequence count applies)
    nominal = series.fc_nominal.to_numpy(dtype=float) if "fc_nominal" in series else np.zeros(len(series))
    expected = np.maximum(rx + lost, 0.9 * nominal)
    deliv = np.where(expected > 0, np.minimum(1.0, rx / np.maximum(expected, 1)), 0.0)
    return cont * deliv


def q_integrity(meta: Dict, n: int) -> np.ndarray:
    q = np.ones(n)
    t0 = meta["t_capture_start"]
    for st in meta.get("steps", []):
        if (st.get("ground_truth") or {}).get("vehicle_changed"):
            q[max(0, int(st["t_end"] - t0)):] = 0.0
            break
    return q


def performance_curve(series: pd.DataFrame, meta: Dict) -> pd.DataFrame:
    c = pd.DataFrame({"t_rel": series.t_rel})
    c["q_c2"] = q_c2(series)
    c["q_int"] = q_integrity(meta, len(series))
    c["Q"] = c.q_c2 * c.q_int
    return c


def _first(mask: np.ndarray, start: int) -> Optional[int]:
    idx = np.flatnonzero(mask[start:])
    return int(idx[0]) if idx.size else None


def resilience(curve: pd.DataFrame, meta: Dict) -> Dict:
    t0 = meta["t_capture_start"]
    ta = attack_start(meta)
    if not ta:
        return {}
    a = max(0, int(ta - t0))
    # common horizon for every run set: attack start .. attack end + POST_S (single runs record 20 s after the
    # attack, scenario / closed-loop runs 15 s; cutting to 15 s keeps loss areas comparable)
    end = int((attack_end(meta) or meta["t_capture_end"]) - t0) + POST_S
    Q = curve.Q.to_numpy()[:max(a + 1, end)]
    if a >= len(Q):
        return {}
    pre = Q[:a]
    q0 = float(pre[5:].mean()) if a > 10 else float(pre.mean()) if a else 1.0   # skip capture warm-up
    h = Q[a:]
    d = int(h.argmin())
    qd = float(h[d])
    r = {"q0": round(q0, 4), "q_min": round(qd, 4), "t_to_min_s": d, "horizon_s": int(h.size),
         "loss_area": round(float((1.0 - h).sum()), 3), "R_norm": round(float(h.mean()), 4),
         "R_hrm": round((float(h[-1]) - qd) / (q0 - qd), 4) if q0 - qd > 1e-6 else np.nan}
    ok = h >= RECOVER_FRAC * q0
    held = np.convolve(ok.astype(int), np.ones(RECOVER_HOLD_S, dtype=int), "valid") == RECOVER_HOLD_S
    rec = _first(held, d) if q0 - qd > 1e-6 else None
    r["t_recover_s"] = (rec + d) if rec is not None else (0 if q0 - qd <= 1e-6 else np.nan)
    log = meta.get("mtd_log") or []
    if log:
        by_t = {e["t_rel"]: e for e in log}
        # log entry t_rel = w + 1 is the decision taken after window w closed: window a is the first attack window
        det = [t for t in sorted(by_t) if t > a and by_t[t]["cti"]["technique"] != "benign"]
        act = [t for t in sorted(by_t) if t > a and by_t[t]["applied"]]
        r["t_detect_s"] = (det[0] - a) if det else np.nan
        r["t_respond_s"] = (act[0] - a) if act else np.nan
    r["objective_reached"] = meta.get("objective_reached")
    return r


def summarise(rows: List[Dict], by: List[str]) -> pd.DataFrame:
    """mean / p50 / p95 per group (p95 of a 'lower is better' metric = bad-tail behaviour)."""
    df = pd.DataFrame(rows)
    num = [c for c in df.columns if c not in by and pd.api.types.is_numeric_dtype(df[c])]
    g = df.groupby(by)[num]
    out = pd.concat({"mean": g.mean(), "p50": g.median(), "p95": g.quantile(0.95)}, axis=1)
    out.columns = [f"{m}_{s}" for s, m in out.columns]
    out.insert(0, "runs", df.groupby(by).size())
    return out.reset_index()
