#!/usr/bin/env python3
"""
Validity of the weights and constants (offline: reads result files and recorded pcaps, sends nothing).

A  reward weights      the reward sweep (results/reward_sweep.json): main effect of every reward weight of the
                       manuscript reward (S1), the PBRS reward (S2) and the CMDP budget (S3) on breach, cost and
                       P(defence); a weight is "decisive" when changing it alone moves the outcome by more than the
                       seed noise (2 x mean seed SD)
B  resilience constants one-at-a-time variation of every constant in tifs/metrics/resilience.py on the cached
                       per-second series; the conclusion is the ranking of attacks by loss area, so the test is the
                       Spearman correlation of that ranking with the default (and the largest change of R_norm)
C  network constants   one-at-a-time variation of the SITL clock-step detector and the sequence-loss tracker of
                       tifs/metrics/network.py on recorded runs (pcaps parsed once): PDV p95, loss %, clock steps

usage: weight_validity.py [--max-runs 16] [--out results/weight_validity.json]
"""
import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.config import CLOSED_LOOP_DIR, FS_GCS_TIMEOUT_S, HEARTBEAT_HZ, RESULTS, SCENARIO_DIR, SINGLE_DIR  # noqa: E402
from tifs.metrics import network as nw  # noqa: E402
from tifs.pcapio import exists as nw_exists  # noqa: E402  (X.pcap or X.pcap.zst)

SERIES = RESULTS / "analysis" / "series"
DIRS = {"single": SINGLE_DIR, "scenario": SCENARIO_DIR, "closed_loop": CLOSED_LOOP_DIR}


def spearman(a, b):
    a, b = pd.Series(a, dtype=float), pd.Series(b, dtype=float)
    ok = a.notna() & b.notna()
    return float(a[ok].rank().corr(b[ok].rank())) if ok.sum() >= 3 else None


# ------------------------------------------------------------------------------------------------ A reward weights
def reward_weights(path=RESULTS / "reward_sweep.json"):
    if not path.exists():
        return {"available": False}
    d = json.loads(path.read_text())
    rows = []
    for name, v in d["runs"].items():
        fam, cal, *rest = name.split("_")
        r = {"config": name, "family": fam, "calibration": cal}
        for tok in rest:
            m = re.match(r"([a-z]+)([\d.]+)(xstatic)?$", tok)
            if m:
                r[{"lc": "lambda_C", "ts": "terminal_scale", "b": "B_mtd_on", "s": "r_surv_on", "bp": "breach_penalty",
                   "budget": "budget_x_static"}.get(m.group(1), m.group(1))] = float(m.group(2))
        for k in ("breach", "cost", "pdef", "mttc"):
            if k in v:
                r[k], r[f"{k}_sd"] = v[k][0], v[k][1]
        rows.append(r)
    df = pd.DataFrame(rows)
    out = {"available": True, "n_configs": int(len(df)), "baselines": d.get("baselines", {}), "families": {}}
    for (fam, cal), g in df.groupby(["family", "calibration"]):
        factors = [c for c in ("lambda_C", "terminal_scale", "B_mtd_on", "r_surv_on", "breach_penalty",
                               "budget_x_static") if c in g and g[c].nunique() > 1]
        fx = {}
        for f in factors:
            per = {}
            for k in ("breach", "cost", "pdef"):
                if k not in g:
                    continue
                means = g.groupby(f)[k].mean()
                noise = 2 * float(g[f"{k}_sd"].mean()) if f"{k}_sd" in g else 0.0
                rng = float(means.max() - means.min())
                per[k] = {"by_level": {str(i): round(float(x), 4) for i, x in means.items()}, "range": round(rng, 4),
                          "seed_noise_2sd": round(noise, 4), "decisive": bool(rng > noise)}
            fx[f] = per
        base = out["baselines"]
        nm = base.get(f"{cal}/no_mtd", {})
        st = base.get(f"{cal}/static", {})
        out["families"][f"{fam}/{cal}"] = {
            "configs": int(len(g)), "factors": fx,
            "breach_range_over_configs": [round(float(g.breach.min()), 4), round(float(g.breach.max()), 4)],
            "cost_range_over_configs": [round(float(g.cost.min()), 4), round(float(g.cost.max()), 4)],
            # configurations that are no better than not defending, or that pay more than the static policy
            "no_better_than_no_mtd": g.loc[g.breach >= nm.get("breach", np.inf) - 1e-9, "config"].tolist(),
            "costlier_than_static": g.loc[g.cost > st.get("cost", np.inf), "config"].tolist(),
            "table": g.drop(columns=[c for c in g.columns if c.endswith("_sd")]).round(4).to_dict("records")}
    return out


# ---------------------------------------------------------------------------------------- B resilience constants
DEFAULT_R = {"ok_periods": 1.5, "expected_frac": 0.9, "recover_frac": 0.95, "recover_hold_s": 5, "post_s": 15}
VARIANTS_R = {"ok_periods": [1.0, 2.0], "expected_frac": [0.8, 1.0], "recover_frac": [0.9, 0.99],
              "recover_hold_s": [3, 10], "post_s": [10, 30]}


def load_cached():
    out = []
    for s, d in DIRS.items():
        for csv in sorted((SERIES / s).glob("*.csv")) if (SERIES / s).exists() else []:
            mp = d / csv.stem / "meta.json"
            js = csv.with_suffix(".json")
            if not mp.exists() or not js.exists():
                continue
            meta = json.loads(mp.read_text())
            if not meta.get("t_attack_start"):
                continue
            net = json.loads(js.read_text()).get("network", [])
            nominal = next((r.get("fc_rate_nominal") for r in net if r.get("phase") == "all"), None)
            out.append((s, meta, pd.read_csv(csv), nominal or 0.0))
    return out


def resilience_with(series, meta, nominal, p):
    ok = p["ok_periods"] / HEARTBEAT_HZ
    age = series.hb_age_s.to_numpy(dtype=float)
    cont = np.where(np.isnan(age), 0.0, np.clip((FS_GCS_TIMEOUT_S - age) / (FS_GCS_TIMEOUT_S - ok), 0.0, 1.0))
    rx, lost = series.fc_rx.to_numpy(dtype=float), series.fc_lost.to_numpy(dtype=float)
    expected = np.maximum(rx + lost, p["expected_frac"] * nominal)
    deliv = np.where(expected > 0, np.minimum(1.0, rx / np.maximum(expected, 1)), 0.0)
    Q = cont * deliv * series.q_int.to_numpy(dtype=float)
    t0 = meta["t_capture_start"]
    a = max(0, int(meta["t_attack_start"] - t0))
    end = int((meta.get("t_attack_end") or meta["t_capture_end"]) - t0) + p["post_s"]
    Q = Q[:max(a + 1, end)]
    if a >= len(Q):
        return None
    pre = Q[:a]
    q0 = float(pre[5:].mean()) if a > 10 else float(pre.mean()) if a else 1.0
    h = Q[a:]
    d = int(h.argmin())
    qd = float(h[d])
    okr = h >= p["recover_frac"] * q0
    k = int(p["recover_hold_s"])
    held = np.convolve(okr.astype(int), np.ones(k, dtype=int), "valid") == k if len(okr) >= k else np.zeros(0, bool)
    idx = np.flatnonzero(held[d:])
    rec = (int(idx[0]) + d) if idx.size else (0 if q0 - qd <= 1e-6 else np.nan)
    return {"loss_area": float((1 - h).sum()), "R_norm": float(h.mean()), "t_recover_s": rec}


def resilience_constants():
    cached = load_cached()
    if not cached:
        return {"available": False}

    def table(p):
        rows = []
        for s, meta, ser, nominal in cached:
            r = resilience_with(ser, meta, nominal, p)
            if r:
                rows.append({"set": s, "group": meta.get("attack") if s == "single" else meta.get("scenario"),
                             "run": meta["run_id"], **r})
        return pd.DataFrame(rows)

    base = table(DEFAULT_R)
    gb = base.groupby("group").loss_area.mean()
    out = {"available": True, "runs": int(len(base)), "default": DEFAULT_R,
           "default_loss_area_by_group": gb.round(3).to_dict(), "variants": {}}
    for k, vals in VARIANTS_R.items():
        for v in vals:
            t = table({**DEFAULT_R, k: v})
            g = t.groupby("group").loss_area.mean()
            m = base.merge(t, on="run", suffixes=("", "_v"))
            out["variants"][f"{k}={v}"] = {
                "spearman_group_ranking": spearman(gb, g.reindex(gb.index)),
                "spearman_run_ranking": spearman(m.loss_area, m.loss_area_v),
                "max_abs_change_R_norm": round(float((m.R_norm - m.R_norm_v).abs().max()), 4),
                "median_rel_change_loss_area": round(float(((m.loss_area_v - m.loss_area).abs() /
                                                            m.loss_area.clip(lower=1e-6)).median()), 4),
                "not_recovered_share": round(float(t.t_recover_s.isna().mean()), 3),
                "not_recovered_share_default": round(float(base.t_recover_s.isna().mean()), 3)}
    return out


# ------------------------------------------------------------------------------------------ C network constants
DEFAULT_N = {"CLOCK_STEP_S": nw.CLOCK_STEP_S, "STEP_CONFIRM": nw.STEP_CONFIRM, "MAX_GAP": nw.MAX_GAP,
             "STREAM_IDLE_S": nw.STREAM_IDLE_S}
VARIANTS_N = {"CLOCK_STEP_S": [0.15, 0.5, 1.0], "STEP_CONFIRM": [5, 20], "MAX_GAP": [16, 64],
              "STREAM_IDLE_S": [1.0, 5.0]}


def network_constants(max_runs):
    runs = []
    for s, d in DIRS.items():
        for rd in sorted(d.glob("*")) if d.exists() else []:
            if (rd / "meta.json").exists() and nw_exists(rd / "wifi.pcap") and "benign" not in rd.name:
                runs.append((s, rd))
    # spread over attacks / scenarios: round-robin by name stem
    by = {}
    for s, rd in runs:
        by.setdefault(re.sub(r"^\d+T\d+_|_r\d+$", "", rd.name), []).append((s, rd))
    pick, i = [], 0
    while len(pick) < max_runs and any(len(v) > i for v in by.values()):
        pick += [v[i] for v in by.values() if len(v) > i][:max_runs - len(pick)]
        i += 1
    parsed = []
    for s, rd in pick:
        meta = json.loads((rd / "meta.json").read_text())
        try:
            pks, mvs = zip(*(nw.read_capture(rd / f"{c}.pcap", c) for c in ("br", "wifi")))
        except Exception as e:  # noqa: BLE001
            print("skip", rd.name, e, flush=True)
            continue
        pk, mav = pd.concat(pks, ignore_index=True), pd.concat(mvs, ignore_index=True)
        c2 = nw.fc_c2_stream(mav)
        if c2.empty or not meta.get("t_attack_start"):
            continue
        parsed.append((meta, pk, c2))
        print("parsed", rd.name, flush=True)

    def table(p):
        for k, v in p.items():
            setattr(nw, k, v)
        rows = []
        for meta, pk, c2 in parsed:
            ls = nw.seq_loss(c2)
            main = ls.stream[ls.stream >= 0].value_counts().idxmax() if len(ls) else 0
            tr = nw.transit_series(c2[ls.stream.to_numpy() == main])
            a, b = meta["t_attack_start"], meta["t_attack_end"]
            r = nw.phase_summary(pk, c2, tr, ls, a, b)
            rows.append({"run": meta["run_id"], "pdv_ms_p95": r.get("pdv_ms_p95"), "jitter_ms_p95": r.get("jitter_ms_p95"),
                         "loss_pct": r.get("loss_pct"), "clock_steps": r.get("fc_clock_steps")})
        for k, v in DEFAULT_N.items():
            setattr(nw, k, v)
        return pd.DataFrame(rows)

    base = table(DEFAULT_N)
    out = {"available": bool(len(base)), "runs": base.run.tolist(), "default": DEFAULT_N,
           "default_attack_phase": base.round(3).to_dict("records"), "variants": {}}
    for k, vals in VARIANTS_N.items():
        for v in vals:
            t = table({**DEFAULT_N, k: v})
            m = base.merge(t, on="run", suffixes=("", "_v"))
            res = {}
            for c in ("pdv_ms_p95", "jitter_ms_p95", "loss_pct", "clock_steps"):
                x, y = m[c].astype(float), m[f"{c}_v"].astype(float)
                res[c] = {"median_default": round(float(x.median()), 3), "median_variant": round(float(y.median()), 3),
                          "max_abs_change": round(float((x - y).abs().max()), 3), "spearman_runs": spearman(x, y)}
            out["variants"][f"{k}={v}"] = res
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-runs", type=int, default=16)
    ap.add_argument("--out", default=str(RESULTS / "weight_validity.json"))
    x = ap.parse_args()
    rep = {"reward_weights": reward_weights(), "resilience_constants": resilience_constants(),
           "network_constants": network_constants(x.max_runs)}
    Path(x.out).write_text(json.dumps(rep, indent=1, default=lambda o: None if o != o else float(o)))
    for fam, v in (rep["reward_weights"].get("families") or {}).items():
        print(fam, {f: {k: (e["range"], e["decisive"]) for k, e in per.items()} for f, per in v["factors"].items()})
    for k, v in (rep["resilience_constants"].get("variants") or {}).items():
        print("resilience", k, v["spearman_group_ranking"], v["max_abs_change_R_norm"], v["not_recovered_share"])
    for k, v in (rep["network_constants"].get("variants") or {}).items():
        print("network", k, {c: (e["median_default"], e["median_variant"], e["max_abs_change"]) for c, e in v.items()})


if __name__ == "__main__":
    main()
