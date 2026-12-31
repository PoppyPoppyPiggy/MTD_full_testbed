#!/usr/bin/env python3
"""
Per-window CPU inference time of the deployed CTI TCN versus the GRU and n-gram baselines (docs/CTI_EVAL_V2.md),
on the same per-window inputs.

What is timed (time.perf_counter around exactly one per-window call, as tools/closed_loop_s41.py times tcn_ms):
  tcn_hier       the deployed model: LiveCTIHier(cti_live_pooled).infer(rows), trained weights.  The closed loop
                 (mtd/closed_loop_rate.py) calls cti.infer(rows) once per decision window with the Featurizer rows
                 of windows 0..w_last, and infer re-pools, re-scales and re-encodes the whole prefix every call.
  gru_hier       the evaluated GRU baseline (flow40_eval_v2 gru_hier = flow40_diag_alt.Model(d_in, "hier", "gru"):
                 flow39_models.GRUEnc h=128, 2 layers + the same hierarchical heads) inside the identical LiveCTIHier
                 pipeline (same features, scaler, temperatures, isotonic recalibration, no-attack prior), i.e. the
                 drop-in replacement of the deployed TCN, re-encoding the prefix every call like the TCN.
                 flow40_eval_v2 keeps only the model outputs (raw/*.pkl), not the weights, so the GRU has random
                 weights (seeded); inference time does not depend on weight values.
  ngram_prefix   the evaluated n-gram baseline (flow40_eval_v2.ngram_rows): the technique prefix decoded causally
                 from the TCN technique head (flow40_diag_alt.decode_prefix), P(flow) uniform over the flows
                 consistent with the prefix.  Per window: the deployed TCN's features + forward (technique head),
                 decode_prefix over the whole prefix, the consistency mask; its own parameters: none.
                 Also reported: ngram_decode_only = the decode + mask part alone (the cost of the n-gram over an
                 already available technique head).
  gru_step       extra, not an evaluated pipeline: one incremental GRU step (encoder + heads) on the newest window
                 with the hidden state carried over, i.e. the lower bound of a stateful GRU deployment (no
                 preprocessing, no calibration); shown so that the re-encoding cost of gru_hier is not mistaken for
                 the cost of a GRU per se.
Models are timed interleaved (each window: every model once, order rotated per window), so a load change on the
machine hits all of them alike.  Every model gets the same row list at every window.

Inputs: real Featurizer-format window rows from the e2e window table (cti_windows_flows40.csv, unpooled br_/wifi_
columns, exactly what Featurizer.row gives the closed loop), runs concatenated into one stream; window i of the
measurement uses the prefix rows[:L_i], the L_i spread evenly over 1..max_len in increasing sweeps
(prefix_lengths), max_len default 619 = the median number of cti.infer calls per §41 closed-loop run, so the
prefix-length mix is that of a closed-loop run (the warm-up windows get their own sweep).  The gru_step state is
advanced off the clock between timed windows.  --synthetic uses random rows of the same columns instead.
Per model: median / p95 / p99 / max / mean / min ms and the median per prefix-length bin; the §41 closed-loop
tcn_ms (runs/s41/runs/*/tcn_ms.json, read only) is summarised the same way for the scale check.

usage: time_cti_baselines.py --out JSON [--n 2000] [--threads 1] [--warmup 50] [--max-len 619]
Run with /home/user/tifs/.venv_gpu/bin/python (torch).
"""
from __future__ import annotations

import argparse
import copy
import glob
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cti")]
import flow39_models as fm  # noqa: E402
import flow40_diag_alt as AL  # noqa: E402
import live_cti_hier as LH  # noqa: E402

MODEL_DIR = "/home/user/tifs/e2e/e2e_20261217/results/cti_live_pooled"
WINDOWS = "/home/user/tifs/e2e/e2e_20261217/data/cti_windows_flows40.csv"
S41_RUNS = "/home/user/tifs/runs/s41/runs"
S41_REF = {"median": 12.1, "p95": 21.6}          # closed-loop tcn_ms, runs/s41 (all arms)
FEAT_PREFIXES = ("br_", "wifi_", "tele_", "http_")
MODELS = ("tcn_hier", "gru_hier", "ngram_prefix", "gru_step")


# ------------------------------------------------------------------------------------------------ inputs
def load_stream(path=WINDOWS, base=None, synthetic=False, n_rows=1000, seed=0):
    """list of Featurizer-format row dicts (feature columns only), runs concatenated in file order"""
    if synthetic or not Path(path).exists():
        cols = [c for c in (base or [])]
        cols = [("br_" + c[5:]) if c.startswith("pool_") else c for c in cols] + \
               [("wifi_" + c[5:]) for c in cols if c.startswith("pool_")]
        rng = np.random.default_rng(seed)
        X = rng.poisson(5.0, size=(n_rows, len(cols))).astype(float)
        return [dict(zip(cols, map(float, r))) for r in X], {"source": "synthetic", "columns": len(cols)}
    df = pd.read_csv(path)
    df = df.sort_values(["run_id", "w"], kind="stable")
    cols = [c for c in df.columns if c.startswith(FEAT_PREFIXES)]
    X = df[cols].apply(pd.to_numeric, errors="coerce").fillna(0.0)
    rows = [dict(zip(cols, map(float, r))) for r in X.to_numpy()]
    return rows, {"source": path, "columns": len(cols), "runs": int(df.run_id.nunique()), "rows": len(rows)}


# ------------------------------------------------------------------------------------------------ models
class Timed:
    """the per-window calls; each returns its output, the caller times it"""

    def __init__(self, model_dir=MODEL_DIR, threads=1, seed=0):
        self.tcn = LH.LiveCTIHier(model_dir, device="cpu", threads=threads)
        k = self.tcn.meta["model_kwargs"]
        torch.manual_seed(seed)
        self.gru = copy.copy(self.tcn)                    # same meta / scaler / temperatures / isotonic fit
        self.gru.m = AL.Model(k["d_in"], k["kind"], "gru").eval()
        self.d_in = k["d_in"]
        self.h, self.h_len, self.h_next = None, 0, None   # gru_step hidden state after h_len windows
        self.decode_ms = None

    def tcn_hier(self, rows):
        return self.tcn.infer(rows)

    def gru_hier(self, rows):
        return self.gru.infer(rows)

    @torch.no_grad()
    def ngram_prefix(self, rows):
        x = self.tcn.features(rows)
        lt = self.tcn.m(torch.as_tensor(x[None]))["tech"][0].numpy()
        t = time.perf_counter()
        p = AL.decode_prefix(lt)[-1]
        lp = np.where(AL.COMPAT[p] if p else np.ones(AL.NF, bool), 0.0, -1e4)[None]
        out = fm.softmax(lp)[0]
        self.decode_ms = 1000 * (time.perf_counter() - t)
        return out

    @torch.no_grad()
    def gru_prepare(self, rows):
        """untimed: bring the carried state to the end of rows[:-1] (prefix lengths can skip or restart)"""
        L = len(rows)
        if self.h is None or self.h_len > L - 1:
            self.h, self.h_len = None, 0
        if self.h_len < L - 1:
            x = torch.as_tensor(self.tcn.features(rows[self.h_len:L - 1])[None])
            enc = self.gru.m.enc
            _, self.h = enc.rnn(torch.nn.functional.gelu(enc.inp(x)), self.h)
            self.h_len = L - 1

    @torch.no_grad()
    def gru_step(self, rows):
        """timed: one GRU step on the newest window with the carried state (call gru_prepare(rows) first)"""
        x = torch.as_tensor(self.tcn.features(rows[-1:])[None])
        enc = self.gru.m.enc
        z, h = enc.rnn(torch.nn.functional.gelu(enc.inp(x)), self.h)
        self.h_next = h
        m = self.gru.m
        return {"pos": m.pos(z), "nxt": m.nxt(z), "tech": m.tech(z)}

    def params(self):
        n = lambda m: int(sum(p.numel() for p in m.parameters()))  # noqa: E731
        return {"tcn_hier": n(self.tcn.m), "gru_hier": n(self.gru.m), "ngram_prefix": 0, "gru_step": n(self.gru.m)}


# ------------------------------------------------------------------------------------------------ machine
def loadavg():
    try:
        return [float(x) for x in Path("/proc/loadavg").read_text().split()[:3]]
    except OSError:
        return list(os.getloadavg()) if hasattr(os, "getloadavg") else None


def cpu_model():
    try:
        out = subprocess.run(["lscpu"], capture_output=True, text=True, timeout=10).stdout
        d = {k.strip(): v.strip() for k, v in (ln.split(":", 1) for ln in out.splitlines() if ":" in ln)}
        return {k: d.get(k) for k in ("Model name", "CPU(s)", "Thread(s) per core", "Core(s) per socket",
                                      "Socket(s)", "CPU max MHz")}
    except (OSError, subprocess.SubprocessError):
        return {"Model name": platform.processor()}


def stats(v):
    v = np.asarray(v, float)
    if not len(v):
        return None
    return {"n": int(len(v)), "median": float(np.median(v)), "p95": float(np.percentile(v, 95)),
            "p99": float(np.percentile(v, 99)), "max": float(v.max()), "mean": float(v.mean()),
            "min": float(v.min())}


def s41_tcn(runs=S41_RUNS):
    """closed-loop tcn_ms of every §41 run (read only): overall stats and medians by prefix length"""
    v, lens = [], []
    for f in sorted(glob.glob(os.path.join(runs, "*", "tcn_ms.json"))):
        try:
            t = [float(x) for x in json.loads(Path(f).read_text()).get("tcn_ms") or []]
        except (OSError, ValueError):
            continue
        v += t
        lens += list(range(1, len(t) + 1))
    s = stats(v)
    if s:
        s["by_prefix_median"] = by_prefix(v, lens)
    return s


# ------------------------------------------------------------------------------------------------ main
def prefix_lengths(n, max_len):
    """n prefix lengths spread evenly over 1..max_len in increasing sweeps (each length ~n/max_len times, the
    distribution of the cti.infer calls of one closed-loop run of max_len windows)"""
    if n <= max_len:
        return [1 + (j * max_len) // n for j in range(n)]
    full = list(range(1, max_len + 1)) * (n // max_len)   # full sweeps, then one evenly thinned sweep
    return full + (prefix_lengths(n % max_len, max_len) if n % max_len else [])


def measure(T, stream, n, warmup, max_len, models=MODELS):
    max_len = min(max_len, len(stream))
    ms = {m: [] for m in models}
    ms["ngram_decode_only"] = []
    lens = prefix_lengths(warmup, max_len) + prefix_lengths(n, max_len)
    for i, L in enumerate(lens):
        rows = stream[:L]
        order = models[i % len(models):] + models[:i % len(models)]
        for m in order:
            f = getattr(T, m)
            if m == "gru_step":
                T.gru_prepare(rows)
            t = time.perf_counter()
            f(rows)
            dt = 1000 * (time.perf_counter() - t)
            if i >= warmup:
                ms[m].append(dt)
                if m == "ngram_prefix":
                    ms["ngram_decode_only"].append(T.decode_ms)
        if "gru_step" in models:
            T.h, T.h_len = T.h_next, L                    # state after this window, for the next one
    return ms, lens[warmup:]


BINS = ((1, 155), (156, 310), (311, 465), (466, 10 ** 6))


def by_prefix(v, lens):
    """median per prefix-length bin (prefix length = window index + 1 in a closed-loop run)"""
    v, lens = np.asarray(v, float), np.asarray(lens)
    return {f"{a}-{b if b < 10 ** 6 else 'end'}": (float(np.median(v[(lens >= a) & (lens <= b)]))
                                                    if ((lens >= a) & (lens <= b)).any() else None) for a, b in BINS}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--threads", type=int, default=1)
    ap.add_argument("--warmup", type=int, default=50)
    ap.add_argument("--max-len", type=int, default=619)
    ap.add_argument("--model-dir", default=MODEL_DIR)
    ap.add_argument("--windows", default=WINDOWS)
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--s41-runs", default=S41_RUNS)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv)

    t_start, load_start = time.time(), loadavg()
    default_threads = torch.get_num_threads()
    T = Timed(a.model_dir, threads=a.threads, seed=a.seed)   # LiveCTIHier sets the thread count (deployed: 1)
    torch.set_num_threads(a.threads)
    stream, src = load_stream(a.windows, T.tcn.base, a.synthetic)
    ms, lens = measure(T, stream, a.n, a.warmup, a.max_len)
    load_end = loadavg()

    res = {m: stats(v) | {"by_prefix_median": by_prefix(v, lens)} for m, v in ms.items()}
    ref_run = s41_tcn(a.s41_runs) if a.s41_runs else None
    ref = ref_run or S41_REF
    tm = res["tcn_hier"]["median"]
    ratio = tm / ref["median"]
    bin_ratio = {k: (round(v / ref["by_prefix_median"][k], 3) if v and ref.get("by_prefix_median", {}).get(k)
                     else None) for k, v in res["tcn_hier"]["by_prefix_median"].items()}
    out = {
        "tool": "tools/time_cti_baselines.py", "argv": sys.argv if argv is None else argv,
        "time_start": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(t_start)),
        "wall_s": round(time.time() - t_start, 1),
        "device": "cpu", "threads": a.threads, "torch_default_threads": default_threads,
        "torch_threads_used": torch.get_num_threads(), "torch": torch.__version__, "python": platform.python_version(),
        "cpu": cpu_model(), "nproc": os.cpu_count(), "loadavg_start": load_start, "loadavg_end": load_end,
        "n": a.n, "warmup": a.warmup, "max_len": min(a.max_len, len(stream)),
        "prefix_len": stats(lens), "inputs": src,
        "weights": {"tcn_hier": f"trained, {a.model_dir}/tcn_hier.pt (deployed)",
                    "gru_hier": "random (seed %d): flow40_eval_v2 stores only outputs, no GRU weights on disk; "
                                "architecture = flow40_diag_alt.Model(d_in=%d, 'hier', 'gru')" % (a.seed, T.d_in),
                    "ngram_prefix": "no own parameters; technique head of the deployed TCN (trained)",
                    "gru_step": "same random GRU as gru_hier"},
        "params": T.params(),
        "ms": res,
        "tcn_vs_closed_loop": {
            "closed_loop_tcn_ms": ref, "closed_loop_source": a.s41_runs if ref_run else "constants (runs/s41)",
            "tool_tcn_median_over_closed_loop_median": round(ratio, 3),
            "ratio_by_prefix_median": bin_ratio,
            "same_scale": bool(0.5 <= ratio <= 2.0),
            "note": "closed loop: same cti.infer call, device cpu, 1 thread, prefix 1..~619 per run, while the "
                    "testbed (simulators, capture, PPO) runs on the same machine"},
    }
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=1))
    for m, s in res.items():
        print(f"{m:18s} median {s['median']:8.3f}  p95 {s['p95']:8.3f}  p99 {s['p99']:8.3f}  max {s['max']:8.3f}  "
              f"mean {s['mean']:8.3f} ms")
    print(f"tcn median / closed-loop median = {ratio:.2f}; load {load_start} -> {load_end}; wall {out['wall_s']} s")
    return out


if __name__ == "__main__":
    main()
