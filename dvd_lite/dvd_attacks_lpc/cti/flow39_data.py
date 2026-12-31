"""
Data for the 40-flow scenario identification study (tifs/flow_graph.py).

  real runs       the measured scenario runs (~/tifs/data/cti_windows_all.csv, kind == campaign); flow label from
                  their technique path
  augmented flows stitched from the windows of measured single-attack runs along any of the 40 flows
                  (cti/augment_flows.py: crop, time warp, count jitter); every window records its source run, so
                  train and test flows can be built from disjoint single runs

Labels per window: flow (-1 before the first attack step: nothing is identifiable yet), technique, steps seen.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import Dict, List

import numpy as np
import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from augment_flows import Banks, feature_cols, jitter  # noqa: E402
from tifs.flow_graph import FLOW_IDS, FLOWS, PATH_TO_FLOW  # noqa: E402
from tifs.taxonomy import TECHNIQUES  # noqa: E402

TECHS = ["benign"] + list(TECHNIQUES)


def load(windows_csv) -> Dict[str, pd.DataFrame]:
    df = pd.read_csv(windows_csv)
    singles = df[df["kind"] == "single"].copy()
    real = df[df["kind"] == "campaign"].copy()
    real["flow"] = real["path"].map(PATH_TO_FLOW)
    if real["flow"].isna().any():
        raise ValueError(f"real runs with a path outside the 40 flows: {real.loc[real.flow.isna(), 'path'].unique()}")
    real["source_run"] = real["run_id"]
    return {"singles": singles, "real": real, "base": feature_cols(df)}


def make_aug(singles: pd.DataFrame, n_per_flow: int, seed: int, flow_ids: List[str] = None, tag: str = "aug") -> pd.DataFrame:
    """n_per_flow stitched flows for every flow id, from these singles only"""
    rng, nrng = random.Random(seed), np.random.default_rng(seed)
    b = Banks(singles)
    have = {t for t, _ in b.seg}
    out, k = [], 0
    for fid in (flow_ids or FLOW_IDS):
        path = FLOWS[fid]
        if not set(path) <= have:
            continue
        for _ in range(n_per_flow):
            ctx = rng.choice(["ground", "flight"])
            lead = b.benign_block(ctx, rng.randint(10, 25), rng)
            lead["latest_step"], lead["next_tech"] = -1, "none"
            parts = [lead]
            for i, tech in enumerate(path):
                nxt = path[i + 1] if i + 1 < len(path) else "END"
                seg = b.attack_block(tech, ctx, rng)
                seg["step_i"], seg["label_time"] = i, tech
                gap = b.benign_block(ctx, rng.randint(5, 20) if i < len(path) - 1 else rng.randint(10, 15), rng)
                for blk in (seg, gap):
                    blk["latest_step"], blk["next_tech"] = i, nxt
                parts += [seg, gap]
            f = pd.concat(parts, ignore_index=True)
            f = jitter(f, b.cols, nrng)
            f["source_run"] = f["run_id"]
            f["run_id"], f["kind"], f["context"] = f"{tag}_{seed}_{k}", "aug", ctx
            f["flow"], f["path"] = fid, ">".join(path)
            f["w"] = np.arange(len(f))
            out.append(f)
            k += 1
    return pd.concat(out, ignore_index=True)


def source_folds(singles: pd.DataFrame, k: int = 3, seed: int = 0) -> List[set]:
    """split the single runs into k groups so that every technique (and benign) appears in every group"""
    rng = random.Random(seed)
    runs = singles.groupby("run_id")["attack"].first()
    folds = [set() for _ in range(k)]
    for tech, g in runs.groupby(runs):
        ids = sorted(g.index)
        rng.shuffle(ids)
        for i, r in enumerate(ids):
            folds[i % k].add(r)
    return folds


class Scaler:
    def fit(self, X):
        Z = np.log1p(np.clip(X, 0, None))
        self.mu, self.sd = Z.mean(0), Z.std(0) + 1e-6
        return self

    def __call__(self, X):
        return ((np.log1p(np.clip(X, 0, None)) - self.mu) / self.sd).astype(np.float32)


def sequences(df: pd.DataFrame, base: List[str], scaler: Scaler) -> List[Dict]:
    """one dict per run: x (T, F), flow index (-1 before the attack), technique index, steps seen, prefix list"""
    fidx = {f: i for i, f in enumerate(FLOW_IDS)}
    tidx = {t: i for i, t in enumerate(TECHS)}
    out = []
    for rid, g in df.groupby("run_id", sort=False):
        g = g.sort_values("w")
        ls = g["latest_step"].astype(int).to_numpy()
        fl = np.where(ls >= 0, fidx[g["flow"].iloc[0]], -1)
        out.append({"run_id": rid, "kind": g["kind"].iloc[0], "flow": g["flow"].iloc[0],
                    "path": g["path"].iloc[0].split(">"), "x": scaler(g[base].to_numpy(float)),
                    "y": fl.astype(np.int64), "tech": g["label"].map(tidx).fillna(0).astype(np.int64).to_numpy(),
                    "steps": ls, "w": g["w"].to_numpy()})
    return out
