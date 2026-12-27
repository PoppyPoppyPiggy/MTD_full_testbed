#!/usr/bin/env python3
"""
EVAL_CRITERIA §42: two hooks for the simulator condition analysis, installed in front of tools/phys_budget.py or
tools/const_multistart.py (PR 4 code is not edited; the hooked script runs unchanged, with the same arguments).

  s42_hooks.py [--drop-types T1,T2] [--reeval-from SEED_DIR] SCRIPT.py CODE_DIR <SCRIPT's other arguments>

--drop-types (member share 0): multi_mtd_ppo refuses a mix weight of 0 and a typed pred file (column attacker_type)
    with a type that is not in --attack-surface-mix.  Share 0 is run as --attack-surface-mix outsider_active:1.0 with
    the member traces removed AFTER the registered splits: split_runs (test split in TraceEnv.__init__, validation
    split in main) is computed on the full run list exactly as in §40 and the dropped types are filtered from its
    outputs.  So the outsider train / validation / held-out runs are the §40 outsider runs (a pred file filtered
    before the split would reshuffle them: split_runs draws one rng over all scenarios).  build_mix's type check
    sees the pred without the dropped types.
--reeval-from (evaluation-only factors): a --from-seed-dirs merge reuses each seed's saved evaluation (seed .pt
    'ev', computed in the training environment), so a merge with a changed environment (e.g. --retries 5) would
    compare PPO evaluated in the old environment with baselines evaluated in the new one.  With this hook a seed
    process (--seed-list s --skip-baselines) does not train: rp.train_rate returns the saved network (and its saved
    history and shadow prices) and multi_mtd_ppo evaluates it exactly as after training, in the current
    environment, and saves a new seed .pt.  The normal --from-seed-dirs merge then reads these.
"""
import json
import runpy
import sys
from pathlib import Path

import numpy as np


def install_drop(mm, drop):
    """filter attacker types `drop` out of every split_runs output, keeping the full-list split itself"""
    drop = set(drop)
    o_split, o_mix = mm.split_runs, mm.build_mix
    full_of = {}                  # id(filtered list we returned) -> the full list it came from
    stats = {"calls": []}

    def keep(g):
        return str(g["attacker_type"].iloc[0]) not in drop

    def split_runs(runs, *a, **k):
        runs = list(runs) if not isinstance(runs, list) else runs
        if all(keep(g) for g in runs):            # a list we filtered before: split its full version
            if id(runs) not in full_of or full_of[id(runs)][0] is not runs:
                raise SystemExit("s42_hooks --drop-types: split_runs got a filtered list it did not return")
            runs = full_of[id(runs)][1]
        tr, te = o_split(runs, *a, **k)
        same = te is tr                           # split_runs returns (tr, tr) when nothing is held out
        tr_f = [g for g in tr if keep(g)]
        te_f = tr_f if same else [g for g in te if keep(g)]
        full_of[id(tr_f)] = (tr_f, tr)            # the filtered list itself is kept, so its id is never reused
        if not same:
            full_of[id(te_f)] = (te_f, te)
        stats["calls"].append({"n_in": len(runs), "train": [len(tr), len(tr_f)], "test": [len(te), len(te_f)]})
        print(f"s42_hooks drop {sorted(drop)}: split of {len(runs)} runs -> train {len(tr)}->{len(tr_f)}, "
              f"held out {len(te)}->{len(te_f)}", flush=True)
        if not tr_f or not te_f:
            raise SystemExit("s42_hooks --drop-types: a split part has no run left after the drop")
        return tr_f, te_f

    def build_mix(env, mix, tm, x, h_src, pred):
        if "attacker_type" not in pred.columns:
            raise SystemExit("s42_hooks --drop-types needs a typed pred (column attacker_type)")
        names = {n for n, _, _ in mix}
        if names & drop:
            raise SystemExit(f"s42_hooks --drop-types {sorted(drop)}: also in --attack-surface-mix")
        out = o_mix(env, mix, tm, x, h_src, pred[~pred["attacker_type"].astype(str).isin(drop)])
        h_src["s42_drop_types"] = {"types": sorted(drop), "splits": stats["calls"],
                                   "rule": "registered splits on all runs, then these types removed (tools/s42_hooks.py)"}
        return out

    mm.split_runs, mm.build_mix = split_runs, build_mix
    return stats


def install_reeval(rp, src):
    """rp.train_rate returns the saved seed network from SRC instead of training"""
    src = Path(src)

    def train_rate(env, budgets, iters=300, seed=0, **kw):
        frac = float(np.atleast_1d(budgets)[0])
        p = src / f"seed_f{frac}_s{seed}.pt"
        if not p.exists():
            raise SystemExit(f"s42_hooks --reeval-from: no {p}")
        import torch
        sv = torch.load(p, weights_only=False)
        if int(sv.get("seed", seed)) != int(seed):
            raise SystemExit(f"s42_hooks --reeval-from: {p} holds seed {sv.get('seed')}")
        import pandas as pd
        hp = src / f"hist_f{frac}_s{seed}.csv"
        hist = pd.read_csv(hp).to_dict("records") if hp.exists() else []
        sp = sv["ev"]["shadow_price"]
        import multi_mtd_ppo as mm
        lam = np.array([float(sp[k]) for k in mm.RESOURCES])
        print(f"s42_hooks reeval: seed {seed} network from {p} (no training); saved held-out greedy R "
              f"{sv['ev']['greedy'].get('R')} breach {sv['ev']['greedy']['breach']}", flush=True)
        return sv["net"], hist, lam

    rp.train_rate = train_rate


def parse(argv):
    opts, i = {}, 0
    while i < len(argv) and argv[i].startswith("--"):
        if argv[i] not in ("--drop-types", "--reeval-from"):
            raise SystemExit(f"s42_hooks: unknown option {argv[i]}")
        opts[argv[i][2:]] = argv[i + 1]
        i += 2
    if i + 1 >= len(argv) or not argv[i].endswith(".py"):
        raise SystemExit("usage: s42_hooks.py [--drop-types T] [--reeval-from DIR] SCRIPT.py CODE_DIR ...")
    return opts, argv[i], argv[i + 1:]


def main():
    opts, script, rest = parse(sys.argv[1:])
    code = Path(rest[0])
    sys.path[:0] = [str(code / "mtd"), str(code), str(Path(__file__).resolve().parent)]
    import multi_mtd_ppo as mm
    import rate_policy as rp
    if "drop-types" in opts:
        install_drop(mm, [t for t in opts["drop-types"].split(",") if t])
    if "reeval-from" in opts:
        if Path(script).name != "phys_budget.py":
            raise SystemExit("s42_hooks --reeval-from: only in front of phys_budget.py (a seed process)")
        install_reeval(rp, opts["reeval-from"])
    print(f"s42_hooks: {json.dumps(opts)} -> {script}", flush=True)
    sys.argv = [script] + rest
    runpy.run_path(script, run_name="__main__")


if __name__ == "__main__":
    main()
