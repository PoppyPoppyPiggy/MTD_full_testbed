#!/usr/bin/env python3
"""
Observation-based flow augmentation: build multi-step attack flows ONLY from really observed windows.

Collecting a real campaign takes ~4 min of testbed time, so the training set is enlarged the way the
original pipeline did (real observation first, then augmentation), but along the attack graph:
  - segment bank : the attack interval of every single-attack run (all its 1 s windows, attributed
                   labels kept as measured), per technique and context
  - benign bank  : benign runs + pre-attack lead-ins, per context
  - a flow       : benign lead-in -> seg(tech_1) -> benign dwell -> seg(tech_2) -> ... -> benign tail,
                   path sampled from campaign_graph.GRAPH
  - variation    : random crop (60-100 % of the observed segment), time warp (index resampling x0.8-1.25),
                   multiplicative count jitter (log-normal, sigma 0.1); nothing is generated from scratch
Augmented rows carry kind="aug" and are used for TRAINING only; every test set is real.
Known limit: stitching cannot reproduce physical after-effects of an earlier step (e.g. the vehicle
disarmed after flight termination) - real campaigns in the test set expose this gap.
"""
from __future__ import annotations

import random
from typing import List

import numpy as np
import pandas as pd

from attacker_model import simulate_path
from campaign_graph import STAGE, sample_path

META = {"run_id", "attack", "context", "w", "kind", "path", "step_i", "t_rel_attack", "label_time", "label",
        "stage", "attacker_pkts"}


def feature_cols(df: pd.DataFrame) -> List[str]:
    return [c for c in df.columns if c not in META and pd.api.types.is_numeric_dtype(df[c])]


class Banks:
    def __init__(self, singles: pd.DataFrame):
        self.cols = feature_cols(singles)
        self.seg, self.ben = {}, {}
        for rid, g in singles.groupby("run_id"):
            g = g.sort_values("w")
            ctx, atk = g["context"].iat[0], g["attack"].iat[0]
            if atk == "benign":
                self.ben.setdefault(ctx, []).append(g)
                continue
            inside = g[g["label_time"] == atk]
            if len(inside) < 3:
                continue
            self.seg.setdefault((atk, ctx), []).append(inside)
            pre = g[(g["t_rel_attack"] < -2)]
            if len(pre) >= 5:
                self.ben.setdefault(ctx, []).append(pre)

    def benign_block(self, ctx, n, rng):
        src = rng.choice(self.ben.get(ctx) or sum(self.ben.values(), []))
        s = rng.randrange(0, max(1, len(src) - n))
        blk = src.iloc[s:s + n].copy()
        blk["label"] = blk["label_time"] = "benign"
        blk["step_i"] = -1
        return blk

    def attack_block(self, tech, ctx, rng):
        pool = self.seg.get((tech, ctx)) or [x for (t, _), v in self.seg.items() if t == tech for x in v]
        src = rng.choice(pool)
        L = len(src)
        keep = max(3, int(L * rng.uniform(0.6, 1.0)))
        s = rng.randrange(0, L - keep + 1)
        seg = src.iloc[s:s + keep]
        warp = rng.uniform(0.8, 1.25)
        idx = np.clip(np.round(np.arange(0, keep, 1 / warp)).astype(int), 0, keep - 1)
        return seg.iloc[idx].copy()


def jitter(blk: pd.DataFrame, cols, rng: np.random.Generator):
    x = blk[cols].to_numpy(dtype=float)
    x = np.round(x * rng.lognormal(0.0, 0.1, size=x.shape))
    blk[cols] = x
    return blk


def make_flows(singles: pd.DataFrame, n_flows: int, seed: int = 0, path_source: str = "agent") -> pd.DataFrame:
    """path_source: 'agent' = goal/precondition attacker rollouts (attacker_model.simulate_path),
    'graph' = fixed transition probabilities (campaign_graph, kept as the probabilistic baseline)."""
    rng, nrng = random.Random(seed), np.random.default_rng(seed)
    b = Banks(singles)
    out = []
    for k in range(n_flows):
        ctx = rng.choice(["ground", "flight"])
        have = {t for t, _ in b.seg}
        draw = (lambda: sample_path(rng)) if path_source == "graph" else \
            (lambda: simulate_path(rng, ctx == "flight", rng.choice(["none", "none", "rotate", "rotate_decoy"])))
        path = draw()
        for _ in range(200):                     # only paths whose techniques were really observed
            if set(path) <= have and path:
                break
            path = draw()
        else:
            raise RuntimeError(f"no observed segments for a full path; have {sorted(have)}")
        parts = [b.benign_block(ctx, rng.randint(10, 25), rng)]
        for i, tech in enumerate(path):
            seg = b.attack_block(tech, ctx, rng)
            seg["step_i"] = i
            seg["label_time"] = tech
            parts.append(seg)
            parts.append(b.benign_block(ctx, rng.randint(5, 20) if i < len(path) - 1 else rng.randint(10, 15), rng))
        f = pd.concat(parts, ignore_index=True)
        f = jitter(f, b.cols, nrng)
        f["run_id"], f["kind"], f["context"], f["attack"] = f"aug_{seed}_{k}", "aug", ctx, "campaign"
        f["path"] = ">".join(path)
        f["w"] = np.arange(len(f))
        f["stage"] = f["label"].map(STAGE)
        out.append(f)
    return pd.concat(out, ignore_index=True)
