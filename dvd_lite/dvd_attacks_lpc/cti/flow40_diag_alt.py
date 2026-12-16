#!/usr/bin/env python3
"""
Structural alternatives for the 40-flow identification, all CTI classifiers (the posterior is classifier inference),
compared under the same protocol as cti/flow40_diag_run.py:

  - measured runs only for early stopping (15 % of the measured training runs) and for calibration (the 25 %
    calibration runs held out of training); augmented flows are used for training only
  - dwell-gap windows (no attacker packets) keep the label of the step before them; reported separately

Variants (causal TCN encoder, same folds / seeds)
  flat     flow head as in flow39_eval (only the early-stopping / calibration sets change)
  masked   flow head whose softmax is restricted to the flows consistent with the technique prefix: TRUE prefix in
           training; at inference the prefix the model's own technique head has decoded so far (a technique enters
           the prefix after it is the top non-benign class with p > 0.5 in 2 consecutive windows and extends a
           graph prefix); also reported with the true prefix (upper bound of the masking)
  hier     hierarchical: head 1 = position in the attack graph (technique prefix seen so far: identifiable), head 2 =
           next technique (or END); P(flow) = sum over positions on the flow's path of P(position) * P(next of that
           flow) / (flows sharing that position and next)

Writes results/flow40_diag/alt/f{fold}_s{seed}_{variant}.pkl (test / calibration logits and labels).
usage: flow40_diag_alt.py [--out ~/tifs/results/flow40_diag/alt] [--seeds 3] [--variants flat,masked,hier]
"""
import argparse
import json
import math
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.nn.functional as F
from sklearn.model_selection import GroupKFold

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
import flow39_models as fm  # noqa: E402
from flow39_data import TECHS, Scaler, load, make_aug, sequences  # noqa: E402
from tifs.flow_graph import FLOW_IDS, FLOWS  # noqa: E402
from tifs.provenance import provenance  # noqa: E402

NF, NT = len(FLOW_IDS), len(TECHS)
FPATH = [tuple(FLOWS[f]) for f in FLOW_IDS]
POS = sorted({p[:j] for p in FPATH for j in range(1, len(p) + 1)}, key=lambda q: (len(q), q))
PID = {p: i for i, p in enumerate(POS)}
NEXT = TECHS[1:] + ["END"]
NID = {t: i for i, t in enumerate(NEXT)}
TIDX = {t: i for i, t in enumerate(TECHS)}
COMPAT = {p: np.array([q[:len(p)] == p for q in FPATH]) for p in POS}


def labels(s):
    """per window: position id, next-technique id, compatibility mask (true prefix); -1 / all-ones before the attack"""
    T = len(s["y"])
    pos, nxt, mask = np.full(T, -1), np.full(T, -1), np.ones((T, NF), bool)
    path = tuple(s["path"])
    for t, k in enumerate(s["steps"]):
        if k < 0:
            continue
        p = path[:k + 1]
        pos[t] = PID[p]
        nxt[t] = NID[path[k + 1]] if k + 1 < len(path) else NID["END"]
        mask[t] = COMPAT[p]
    s["pos"], s["nxt"], s["mask"] = pos.astype(np.int64), nxt.astype(np.int64), mask
    return s


class Model(nn.Module):
    def __init__(self, d_in, kind, enc="tcn"):
        super().__init__()
        self.enc = fm.ENCODERS[enc](d_in)
        h = self.enc.h
        self.kind = kind
        self.tech = nn.Linear(h, NT)
        if kind == "hier":
            self.pos, self.nxt = nn.Linear(h, len(POS)), nn.Linear(h, len(NEXT))
        else:
            self.flow = nn.Linear(h, NF)

    def forward(self, x):
        z = self.enc(x)
        if self.kind == "hier":
            return {"pos": self.pos(z), "nxt": self.nxt(z), "tech": self.tech(z)}
        return {"flow": self.flow(z), "tech": self.tech(z)}


def masked_ce(logits, y, mask):
    return F.cross_entropy(logits.masked_fill(~mask, -1e4), y.clamp(min=0), reduction="none")


def batch_loss(m, b, kind):
    x = fm._pad(b, "x", 0, np.float32)
    y, t = fm._pad(b, "y", -1, np.int64), fm._pad(b, "tech", -1, np.int64)
    wt = fm._pad(b, "wt", 0, np.float32)
    with torch.autocast(fm.DEV, dtype=torch.bfloat16, enabled=fm.DEV == "cuda"):
        o = m(x)
    o = {k: v.float() for k, v in o.items()}
    mk = (y.reshape(-1) >= 0).float() * wt.reshape(-1)
    if kind == "hier":
        pos, nxt = fm._pad(b, "pos", -1, np.int64), fm._pad(b, "nxt", -1, np.int64)
        ce = F.cross_entropy(o["pos"].reshape(-1, len(POS)), pos.reshape(-1).clamp(min=0), reduction="none") + \
            F.cross_entropy(o["nxt"].reshape(-1, len(NEXT)), nxt.reshape(-1).clamp(min=0), reduction="none")
    elif kind == "masked":
        msk = fm._pad(b, "mask", True, bool)
        ce = masked_ce(o["flow"].reshape(-1, NF), y.reshape(-1), msk.reshape(-1, NF))
    else:
        ce = F.cross_entropy(o["flow"].reshape(-1, NF), y.reshape(-1).clamp(min=0), reduction="none")
    loss = (ce * mk).sum() / mk.sum().clamp(min=1)
    return loss + 0.3 * F.cross_entropy(o["tech"].reshape(-1, NT), t.reshape(-1), ignore_index=-1), mk.sum()


def flow_balance(tr):
    """per-sequence factor so that every flow carries the same total loss weight (measured runs 5, augmented 1
    before balancing): flows without augmented data (only a few measured runs) are not drowned by the 31 that have
    40 augmented flows each"""
    tot = {}
    for s in tr:
        tot[s["flow"]] = tot.get(s["flow"], 0.0) + (5.0 if s["kind"] == "campaign" else 1.0)
    mean = np.mean(list(tot.values()))
    return {f: mean / v for f, v in tot.items()}


def train(kind, tr, es, seed, epochs=40, bs=32, lr=2e-3, patience=8, balance=False, enc="tcn"):
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    m = Model(tr[0]["x"].shape[1], kind, enc).to(fm.DEV)
    opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=1e-2)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, total_steps=epochs * math.ceil(len(tr) / bs))
    bal = flow_balance(tr) if balance else {}
    for s in tr + es:
        s["wt"] = np.full(len(s["y"]), (5.0 if s["kind"] == "campaign" else 1.0) * bal.get(s["flow"], 1.0), np.float32)
    best, state, bad = np.inf, None, 0
    for ep in range(epochs):
        m.train()
        for b in fm._batches(tr, bs, rng):
            loss, _ = batch_loss(m, b, kind)
            opt.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_(m.parameters(), 1.0)
            opt.step()
            sched.step()
        m.eval()
        with torch.no_grad():                 # early stopping on MEASURED runs only
            num = den = 0.0
            for b in fm._batches(es, 64):
                l, n = batch_loss(m, b, kind)
                num += float(l) * float(n); den += float(n)
        vl = num / max(den, 1)
        if vl < best - 1e-4:
            best, state, bad = vl, {k: v.detach().clone() for k, v in m.state_dict().items()}, 0
        else:
            bad += 1
            if bad >= patience:
                break
    m.load_state_dict(state)
    return m, ep + 1


@torch.no_grad()
def outputs(m, seqs, bs=64):
    m.eval()
    res = []
    for b in fm._batches(seqs, bs):
        o = m(fm._pad(b, "x", 0, np.float32))
        o = {k: v.float().cpu().numpy() for k, v in o.items()}
        res += [{k: v[i, :len(s["y"])] for k, v in o.items()} for i, s in enumerate(b)]
    return res


def decode_prefix(lt, min_run=2, thr=0.5):
    """technique prefix decoded causally from the technique head: per window, the prefix known so far"""
    P = fm.softmax(lt)
    pref, cand, run, out = (), None, 0, []
    for t in range(len(P)):
        c = int(P[t, 1:].argmax()) + 1
        if P[t, c] > thr:
            run = run + 1 if c == cand else 1
            cand = c
            name = TECHS[c]
            if run >= min_run and (not pref or pref[-1] != name) and pref + (name,) in PID:
                pref = pref + (name,)
        else:
            cand, run = None, 0
        out.append(pref)
    return out


def flow_from_hier(lp, ln):
    """P(flow) from position and next-technique logits (per window)"""
    Pp, Pn = fm.softmax(lp), fm.softmax(ln)
    out = np.zeros((len(lp), NF))
    for fi, path in enumerate(FPATH):
        for j in range(1, len(path) + 1):
            p = path[:j]
            nx = path[j] if j < len(path) else "END"
            share = sum(1 for q in FPATH if q[:j] == p and (q[j] if j < len(q) else "END") == nx)
            out[:, fi] += Pp[:, PID[p]] * Pn[:, NID[nx]] / share
    return out / np.clip(out.sum(1, keepdims=True), 1e-12, None)


def pack(seqs, outs, kind):
    rows = []
    for s, o in zip(seqs, outs):
        r = {k: s[k] for k in ("run_id", "kind", "flow", "path", "y", "steps", "tech", "pos", "nxt")}
        r["lt"] = o["tech"].astype(np.float32)
        r["attacker_gap"] = s["tech"] == 0
        if kind == "hier":
            r["lpos"], r["lnxt"] = o["pos"].astype(np.float32), o["nxt"].astype(np.float32)
            r["pflow"] = flow_from_hier(o["pos"], o["nxt"]).astype(np.float32)
        else:
            r["lf"] = o["flow"].astype(np.float32)
            if kind == "masked":
                dp = decode_prefix(o["tech"])
                r["mask_pred"] = np.array([COMPAT[p] if p else np.ones(NF, bool) for p in dp])
                r["prefix_pred_ok"] = np.array([p == tuple(s["path"][:k + 1]) if k >= 0 else True
                                                for p, k in zip(dp, s["steps"])])
                r["mask_true"] = s["mask"]
        rows.append(r)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", default="/home/user/tifs/data/cti_windows_flows40.csv")
    ap.add_argument("--out", default="/home/user/tifs/results/flow40_diag/alt")
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--variants", default="flat_aug31,flat,masked,hier,flat_bal,hier_bal")
    ap.add_argument("--cal-frac", type=float, default=0.25)
    ap.add_argument("--es-frac", type=float, default=0.15)
    ap.add_argument("--epochs", type=int, default=40)
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "provenance.json").write_text(json.dumps(provenance(args=vars(a)), indent=1))
    log = open(out / "alt_run.log", "a")
    D = load(a.windows)
    S, R, base = D["singles"], D["real"], D["base"]
    import augment_flows
    augment_flows.MIN_SEG = 3
    A31 = make_aug(S, 40, seed=0)                  # as before: 31 flows (waypoint_inject segments dropped)
    augment_flows.MIN_SEG = 1
    A = make_aug(S, 40, seed=0)                    # fixed: all 40 flows
    print(f"augmented flows: {A31.flow.nunique()} before, {A.flow.nunique()} after the segment-length fix", flush=True)
    for f, (itr, ite) in enumerate(GroupKFold(5).split(R, groups=R["run_id"])):
        Rtr, Rte = R.iloc[itr], R.iloc[ite]
        runs = np.array(sorted(Rtr.run_id.unique()))
        cal_ids = set(np.random.default_rng(100 + f).permutation(runs)[:max(4, int(a.cal_frac * len(runs)))])
        Rcal, Rfit = Rtr[Rtr.run_id.isin(cal_ids)], Rtr[~Rtr.run_id.isin(cal_ids)]
        for seed in range(a.seeds):
            fr = np.array(sorted(Rfit.run_id.unique()))
            es_ids = set(np.random.default_rng(200 + 10 * f + seed).permutation(fr)[:max(4, int(a.es_frac * len(fr)))])
            Res, Rtrain = Rfit[Rfit.run_id.isin(es_ids)], Rfit[~Rfit.run_id.isin(es_ids)]
            built = {}

            def build(aug):
                if aug not in built:
                    tr_df = pd.concat([A31 if aug == "31" else A, Rtrain], ignore_index=True)
                    sc = Scaler().fit(tr_df[base].to_numpy(float))
                    built[aug] = [[labels(s) for s in sequences(d, base, sc)] for d in (tr_df, Res, Rcal, Rte)]
                return built[aug]
            for var in a.variants.split(","):
                fp = out / f"f{f}_s{seed}_{var}.pkl"
                if fp.exists():
                    continue
                tr, es, cal, te = build("31" if var.endswith("_aug31") else "40")
                t0 = time.time()
                kind, bal = var.replace("_aug31", "").replace("_bal", ""), "_bal" in var
                m, ep = train(kind, tr, es, seed, epochs=a.epochs, balance=bal)
                res = {"fold": f, "seed": seed, "variant": var, "epochs": ep, "n_train_measured": Rtrain.run_id.nunique(),
                       "n_es_measured": len(es), "n_cal": len(cal),
                       "cal": pack(cal, outputs(m, cal), kind), "balanced": bal,
                       "aug_flows": sorted({s["flow"] for s in tr if s["kind"] != "campaign"})}
                res["test"] = pack(te, outputs(m, te), kind)
                del m
                torch.cuda.empty_cache()
                fp.write_bytes(pickle.dumps(res))
                msg = (f"fold {f} seed {seed} {var:7s} train measured {res['n_train_measured']} es {len(es)} cal {len(cal)} "
                       f"epochs {ep} ({time.time() - t0:.0f} s)")
                print(msg, flush=True)
                log.write(msg + "\n"); log.flush()
    print("done", flush=True)
    log.write("done\n")


if __name__ == "__main__":
    main()
