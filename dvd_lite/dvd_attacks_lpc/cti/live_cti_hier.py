#!/usr/bin/env python3
"""
Live CTI from the hierarchical 40-flow classifier (TCN encoder) trained by cti/train_live_cti.py; drop-in
replacement for mtd/closed_loop.py LiveCTI (RF model).

LiveCTIHier(model_dir).infer(rows) takes the Featurizer row dicts (tifs/features.py Featurizer.row(w)) of windows
0..w_last and returns (pt, ps, pn) dicts for window w_last, with keys exactly as the columns of
cti/export_ppo_pred.py (the PPO observation layout):
  pt_<TECHS>                    technique head, softmax(logits / T_tech)
  ps_<FLOW_IDS>, ps_none        hierarchical P(flow), softmax(log P / T_flow), top-label isotonic recalibration on
                                the calibration runs, times 1 - ps_none; ps_none = causal P(no attack yet)
  pn_<NEXT incl. END>, pn_none  next-technique head softmax(logits / T_next) times 1 - ps_none; pn_none = ps_none
Values are rounded to 5 decimals as in the export.  The model is strictly causal (causal convolutions, per-step
LayerNorm) and ps_none is a running quantity over the windows passed, so the output for window t only depends on
rows 0..t; infer_batch(rows) gives every window at once (the offline pass) and infer(rows) == infer_batch(rows)[-1].
The whole prefix is re-encoded at every call (a 120-window run costs a few ms on CPU).

Environment: needs torch, so it runs under /home/user/tifs/.venv_gpu/bin/python, not the testbed venv
(/home/user/tifs/.venv has no torch).  mtd/closed_loop.py must therefore either be launched with the .venv_gpu
python (it has scapy, pandas, sklearn; sklearn 1.9.1 there vs 1.10.0 in .venv, which matters only for the old RF
pickle) or call this class through a subprocess bridge.  Default device is CPU (deterministic, leaves the GPU alone).
"""
from __future__ import annotations

import pickle
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
import torch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import flow39_models as fm  # noqa: E402
import flow40_diag_alt as AL  # noqa: E402

DEFAULT_DIR = "/home/user/tifs/results/cti_live"


def no_attack_prob(pb):
    """causal P(no attack yet) from the benign probability of each window (= cti/export_ppo_pred.no_attack_prob)"""
    out, acc, n, started = np.zeros(len(pb)), 0.0, 0, False
    for t, p in enumerate(pb):
        if p < 0.5:
            started = True
        if started:
            out[t] = 0.0
            continue
        acc, n = acc + p, n + 1
        out[t] = acc / n
    return out


class LiveCTIHier:
    def __init__(self, model_dir: str = DEFAULT_DIR, device: str = "cpu", threads: int = 1):
        from sklearn.isotonic import IsotonicRegression
        d = Path(model_dir)
        self.meta = pickle.loads((d / "tcn_hier_meta.pkl").read_bytes())
        M = self.meta
        if M["FLOW_IDS"] != list(AL.FLOW_IDS) or M["NEXT"] != list(AL.NEXT) or M["TECHS"] != list(AL.TECHS) or \
                [tuple(p) for p in M["POS"]] != list(AL.POS):
            raise ValueError("model metadata does not match the current flow graph / technique list")
        self.base = M["base"]
        self.mu, self.sd = np.asarray(M["scaler_mu"]), np.asarray(M["scaler_sd"])
        self.Tf, self.Tt, self.Tn = M["T_flow"], M["T_tech"], M["T_next"]
        self.dev = device
        if device == "cpu" and threads:
            torch.set_num_threads(threads)
        k = M["model_kwargs"]
        self.m = AL.Model(k["d_in"], k["kind"], k["enc"])
        self.m.load_state_dict(torch.load(d / "tcn_hier.pt", map_location="cpu"))
        self.m.to(device).eval()
        # top-label isotonic recalibration, fitted once (= flow40_diag_analyze.recal_top(Pc, yc, ., "isotonic"))
        Pc, yc = np.asarray(M["Pc"]), np.asarray(M["yc"])
        self.iso = IsotonicRegression(out_of_bounds="clip", y_min=1e-4, y_max=1 - 1e-4).fit(
            Pc.max(1), (Pc.argmax(1) == yc).astype(float))
        self.cols_pt = ["pt_" + t for t in M["TECHS"]]
        self.cols_ps = ["ps_" + f for f in M["FLOW_IDS"]] + ["ps_none"]
        self.cols_pn = ["pn_" + t for t in M["NEXT"]] + ["pn_none"]

    # ---------------------------------------------------------------------------------------------- pipeline
    def features(self, rows) -> np.ndarray:
        """Featurizer rows (list of dicts) or a DataFrame -> scaled (T, F) array, missing columns = 0"""
        df = rows if isinstance(rows, pd.DataFrame) else pd.DataFrame(list(rows))
        if self.meta.get("pool"):                       # path-pooled model (cti/pool_features.py)
            from pool_features import pool_df
            df = pool_df(df)
        X = df.reindex(columns=self.base).apply(pd.to_numeric, errors="coerce").fillna(0.0).to_numpy(float)
        return ((np.log1p(np.clip(X, 0, None)) - self.mu) / self.sd).astype(np.float32)

    @torch.no_grad()
    def logits(self, x: np.ndarray) -> Dict[str, np.ndarray]:
        o = self.m(torch.as_tensor(x[None], device=self.dev))
        return {k: v[0].float().cpu().numpy() for k, v in o.items()}

    def _recal(self, Pt):
        ct = Pt.max(1)
        g = np.maximum(self.iso.predict(ct), 1.0 / Pt.shape[1])
        out = Pt * ((1 - g) / np.clip(1 - ct, 1e-9, None))[:, None]
        out[np.arange(len(Pt)), Pt.argmax(1)] = g
        return out

    def probs(self, o: Dict[str, np.ndarray]) -> np.ndarray:
        """logits of a run (T windows) -> (T, n_pt + n_ps + n_pn) in the export column order"""
        zf = np.log(np.clip(AL.flow_from_hier(o["pos"], o["nxt"]), 1e-12, 1))
        Pf = self._recal(fm.softmax(zf, self.Tf))
        Pt, Pn = fm.softmax(o["tech"], self.Tt), fm.softmax(o["nxt"], self.Tn)
        none = no_attack_prob(Pt[:, 0])
        ps = np.column_stack([Pf * (1 - none)[:, None], none])
        pn = np.column_stack([Pn * (1 - none)[:, None], none])
        return np.round(np.column_stack([Pt, ps, pn]), 5)

    @property
    def columns(self) -> List[str]:
        return self.cols_pt + self.cols_ps + self.cols_pn

    def infer_batch(self, rows) -> pd.DataFrame:
        """offline pass: one row of outputs per window"""
        return pd.DataFrame(self.probs(self.logits(self.features(rows))), columns=self.columns)

    def infer(self, rows) -> Tuple[Dict[str, float], Dict[str, float], Dict[str, float]]:
        """live: rows of windows 0..w_last -> (pt, ps, pn) of window w_last"""
        if len(rows) == 0:
            raise ValueError("no windows")
        v = self.probs(self.logits(self.features(rows)))[-1]
        r = dict(zip(self.columns, map(float, v)))
        return ({k: r[k] for k in self.cols_pt}, {k: r[k] for k in self.cols_ps}, {k: r[k] for k in self.cols_pn})
