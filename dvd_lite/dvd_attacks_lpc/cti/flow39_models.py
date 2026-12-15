"""
Models for causal scenario (flow) identification: at every 1 s window, P(flow | windows so far).

Sequence models (PyTorch, GPU), all strictly causal, trained on whole runs with a loss at every attack window
(flow, 40 classes) plus an auxiliary per-window technique loss:
  gru          2-layer GRU
  tcn          dilated causal 1-D CNN with residual blocks (InceptionTime / TCN family)
  transformer  small causal Transformer encoder (learned positions, causal mask)
Feature models (one row per window):
  rf           the current two-stage model (tifs stage-1 RF probabilities + EWMA / running-max flow features)
  xgb          gradient-boosted trees (XGBoost, CUDA) on the same flow features
  minirocket   MiniRocket (aeon) on the last 64 windows, multinomial logistic regression on the kernels
Temperature scaling: one temperature per model, fitted on validation runs taken from the training runs only.
"""
from __future__ import annotations

import json
import math
import time
from typing import Dict, List

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

DEV = "cuda" if torch.cuda.is_available() else "cpu"
HISTORY = None          # path of a jsonl file for per-epoch validation loss / accuracy (set by flow39_eval)
FOLD = None


# ------------------------------------------------------------------------------------------- sequence models
class CausalConv(nn.Module):
    def __init__(self, cin, cout, k, d):
        super().__init__()
        self.pad = (k - 1) * d
        self.conv = nn.Conv1d(cin, cout, k, dilation=d)

    def forward(self, x):                      # x (B, C, T)
        return self.conv(F.pad(x, (self.pad, 0)))


class ChanNorm(nn.Module):
    """LayerNorm over channels at each time step.  (GroupNorm / BatchNorm over the time axis would mix future
    windows - and the zero padding - into every step: a first version did, and reached 100 % at step 1.)"""
    def __init__(self, h):
        super().__init__()
        self.ln = nn.LayerNorm(h)

    def forward(self, x):                      # (B, C, T)
        return self.ln(x.transpose(1, 2)).transpose(1, 2)


class TCN(nn.Module):
    def __init__(self, d_in, h=96, levels=6, k=3, drop=0.1):
        super().__init__()
        self.inp = nn.Conv1d(d_in, h, 1)
        self.blocks = nn.ModuleList()
        for i in range(levels):
            self.blocks.append(nn.ModuleDict({"c1": CausalConv(h, h, k, 2 ** i), "c2": CausalConv(h, h, k, 2 ** i),
                                              "n1": ChanNorm(h), "n2": ChanNorm(h)}))
        self.drop = nn.Dropout(drop)
        self.h = h

    def forward(self, x, lengths=None):        # x (B, T, F) -> (B, T, h)
        z = self.inp(x.transpose(1, 2))
        for b in self.blocks:
            y = self.drop(F.gelu(b["n1"](b["c1"](z))))
            y = self.drop(F.gelu(b["n2"](b["c2"](y))))
            z = z + y
        return z.transpose(1, 2)


class GRUEnc(nn.Module):
    def __init__(self, d_in, h=128, layers=2, drop=0.1):
        super().__init__()
        self.inp = nn.Linear(d_in, h)
        self.rnn = nn.GRU(h, h, layers, batch_first=True, dropout=drop)
        self.h = h

    def forward(self, x, lengths=None):
        return self.rnn(F.gelu(self.inp(x)))[0]


class CausalTransformer(nn.Module):
    def __init__(self, d_in, h=96, layers=3, heads=4, drop=0.1, max_len=2048):
        super().__init__()
        self.inp = nn.Linear(d_in, h)
        self.pos = nn.Embedding(max_len, h)
        layer = nn.TransformerEncoderLayer(h, heads, 4 * h, drop, batch_first=True, norm_first=True,
                                           activation="gelu")
        self.enc = nn.TransformerEncoder(layer, layers)
        self.h = h

    def forward(self, x, lengths=None):
        T = x.shape[1]
        z = self.inp(x) + self.pos(torch.arange(T, device=x.device))[None]
        mask = torch.triu(torch.full((T, T), float("-inf"), device=x.device), 1)
        return self.enc(z, mask=mask, is_causal=True)


ENCODERS = {"gru": GRUEnc, "tcn": TCN, "transformer": CausalTransformer}


class SeqModel(nn.Module):
    def __init__(self, kind, d_in, n_flow, n_tech):
        super().__init__()
        self.enc = ENCODERS[kind](d_in)
        self.flow = nn.Linear(self.enc.h, n_flow)
        self.tech = nn.Linear(self.enc.h, n_tech)

    def forward(self, x):
        z = self.enc(x)
        return self.flow(z), self.tech(z)


def _batches(seqs, bs, rng=None):
    idx = np.arange(len(seqs))
    if rng is not None:
        rng.shuffle(idx)
    for i in range(0, len(idx), bs):
        yield [seqs[j] for j in idx[i:i + bs]]


def _pad(batch, key, fill, dtype):
    T = max(len(s[key]) for s in batch)
    shape = (len(batch), T) + batch[0][key].shape[1:]
    out = np.full(shape, fill, dtype=dtype)
    for i, s in enumerate(batch):
        out[i, :len(s[key])] = s[key]
    return torch.as_tensor(out, device=DEV)


def train_seq(kind, train, val, n_flow, n_tech, seed=0, epochs=40, bs=32, lr=2e-3, weights=None, patience=8):
    """weights: per-run loss weight (real runs can count more than stitched ones)"""
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    d_in = train[0]["x"].shape[1]
    m = SeqModel(kind, d_in, n_flow, n_tech).to(DEV)
    opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=1e-2)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, total_steps=epochs * math.ceil(len(train) / bs))
    for s, w in zip(train, weights if weights is not None else [1.0] * len(train)):
        s["wt"] = np.full(len(s["y"]), w, np.float32)
    best, best_state, bad = np.inf, None, 0
    for ep in range(epochs):
        m.train()
        for b in _batches(train, bs, rng):
            x, y, t = _pad(b, "x", 0, np.float32), _pad(b, "y", -1, np.int64), _pad(b, "tech", -1, np.int64)
            wt = _pad(b, "wt", 0, np.float32)
            with torch.autocast(DEV, dtype=torch.bfloat16, enabled=DEV == "cuda"):
                lf, lt = m(x)
            lf, lt = lf.float(), lt.float()
            ce = F.cross_entropy(lf.reshape(-1, n_flow), y.reshape(-1).clamp(min=0), reduction="none")
            mk = (y.reshape(-1) >= 0).float() * wt.reshape(-1)
            loss = (ce * mk).sum() / mk.sum().clamp(min=1)
            loss = loss + 0.3 * F.cross_entropy(lt.reshape(-1, n_tech), t.reshape(-1), ignore_index=-1)
            opt.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(m.parameters(), 1.0)
            opt.step()
            sched.step()
        vl, va = val_loss(m, val, n_flow, with_acc=True)
        if HISTORY is not None:                # per-epoch learning curve for the live dashboard
            with open(HISTORY, "a") as f:
                f.write(json.dumps({"t": time.time(), "model": kind, "seed": seed, "fold": FOLD, "epoch": ep + 1,
                                    "val_loss": round(vl, 4), "val_acc": round(va, 4)}) + "\n")
        if vl < best - 1e-4:
            best, best_state, bad = vl, {k: v.detach().clone() for k, v in m.state_dict().items()}, 0
        else:
            bad += 1
            if bad >= patience:
                break
    if best_state is not None:
        m.load_state_dict(best_state)
    return m


@torch.no_grad()
def seq_logits(m, seqs, bs=64) -> List[np.ndarray]:
    m.eval()
    out = []
    for b in _batches(seqs, bs):
        x = _pad(b, "x", 0, np.float32)
        lf = m(x)[0].float().cpu().numpy()
        out += [lf[i, :len(s["y"])] for i, s in enumerate(b)]
    return out


def val_loss(m, val, n_flow, with_acc=False):
    L = seq_logits(m, val)
    num = den = hit = 0.0
    for lg, s in zip(L, val):
        mk = s["y"] >= 0
        if mk.any():
            z = torch.as_tensor(lg[mk])
            num += float(F.cross_entropy(z, torch.as_tensor(s["y"][mk]), reduction="sum"))
            hit += float((lg[mk].argmax(1) == s["y"][mk]).sum())
            den += mk.sum()
    return (num / max(den, 1), hit / max(den, 1)) if with_acc else num / max(den, 1)


# ------------------------------------------------------------------------------------------ calibration
def fit_temperature(logits: np.ndarray, y: np.ndarray) -> float:
    """temperature minimising the NLL of validation logits (scalar, LBFGS)"""
    if len(y) == 0:
        return 1.0
    z, t = torch.as_tensor(logits, dtype=torch.float32), torch.as_tensor(y)
    logT = torch.zeros(1, requires_grad=True)
    opt = torch.optim.LBFGS([logT], lr=0.1, max_iter=100)

    def closure():
        opt.zero_grad()
        loss = F.cross_entropy(z / logT.exp(), t)
        loss.backward()
        return loss
    opt.step(closure)
    return float(logT.exp().clamp(0.05, 20))


def softmax(z, T=1.0):
    z = z / T
    z = z - z.max(1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(1, keepdims=True)
