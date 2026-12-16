#!/usr/bin/env python3
"""
Observation-based flow augmentation: build multi-step attack flows ONLY from really observed windows.

Collecting a real campaign takes ~4 min of testbed time, so the training set is enlarged the way the
original pipeline did (real observation first, then augmentation), along the fixed scenarios:
  - segment bank : the attack interval of every single-attack run (all its 1 s windows, attributed
                   labels kept as measured), per technique and context
  - benign bank  : benign runs + pre-attack lead-ins, per context
  - a flow       : benign lead-in -> seg(tech_1) -> benign dwell -> seg(tech_2) -> ... -> benign tail,
                   path = the step list of one fixed scenario (tifs/scenarios.py)
  - variation    : random crop (60-100 % of the observed segment), time warp (index resampling x0.8-1.25),
                   multiplicative count jitter (log-normal, sigma 0.1); nothing is generated from scratch
Augmented rows carry kind="aug" and are used for TRAINING only; every test set is real.
Known limit: stitching cannot reproduce physical after-effects of an earlier step (e.g. the vehicle
disarmed after flight termination) - real campaigns in the test set expose this gap.
"""
from __future__ import annotations

import random
import sys
from pathlib import Path
from typing import List

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tifs.scenarios import SCENARIOS  # noqa: E402
from tifs.taxonomy import STAGE  # noqa: E402

META = {"run_id", "attack", "context", "w", "kind", "path", "step_i", "t_rel_attack", "label_time", "label",
        "stage", "attacker_pkts", "scenario", "latest_step", "next_tech", "source_run"}


def feature_cols(df: pd.DataFrame) -> List[str]:
    return [c for c in df.columns if c not in META and pd.api.types.is_numeric_dtype(df[c])]


MIN_SEG = 3   # shortest single-attack segment used for stitching; waypoint_inject lasts 1-2 windows, so with 3 the
#               9 flows that contain it get no augmented flows (cti/flow40_diag_alt.py sets 1)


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
            if len(inside) < MIN_SEG:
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
        keep = max(min(3, L), int(L * rng.uniform(0.6, 1.0)))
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


def make_flows(singles: pd.DataFrame, n_flows: int, seed: int = 0) -> pd.DataFrame:
    """Flows follow the fixed scenarios of tifs/scenarios.py (the same scenarios as the real runs)."""
    rng, nrng = random.Random(seed), np.random.default_rng(seed)
    b = Banks(singles)
    have = {t for t, _ in b.seg}
    usable = [s for s, v in SCENARIOS.items() if set(v["steps"]) <= have]
    if not usable:
        raise RuntimeError(f"no scenario fully covered by observed segments; have {sorted(have)}")
    out = []
    for k in range(n_flows):
        ctx = rng.choice(["ground", "flight"])
        scen = usable[k % len(usable)]
        path = SCENARIOS[scen]["steps"]
        lead = b.benign_block(ctx, rng.randint(10, 25), rng)
        lead["latest_step"], lead["next_tech"], lead["scenario"] = -1, "none", "none"
        parts = [lead]
        for i, tech in enumerate(path):
            nxt = path[i + 1] if i + 1 < len(path) else "END"
            seg = b.attack_block(tech, ctx, rng)
            seg["step_i"] = i
            seg["label_time"] = tech
            gap = b.benign_block(ctx, rng.randint(5, 20) if i < len(path) - 1 else rng.randint(10, 15), rng)
            for blk in (seg, gap):
                blk["latest_step"], blk["next_tech"] = i, nxt
            parts += [seg, gap]
        f = pd.concat(parts, ignore_index=True)
        f = jitter(f, b.cols, nrng)
        f["source_run"] = f["run_id"]                    # the single run each window was copied from
        f["run_id"], f["kind"], f["context"], f["attack"] = f"aug_{seed}_{k}", "aug", ctx, "campaign"
        f["scenario"] = np.where(f["latest_step"] < 0, "none", scen)   # nothing to identify before the attack
        f["path"] = ">".join(path)
        f["w"] = np.arange(len(f))
        f["stage"] = f["label"].map(STAGE)
        out.append(f)
    return pd.concat(out, ignore_index=True)
