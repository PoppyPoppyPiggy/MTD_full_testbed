#!/usr/bin/env python3
"""Numbers behind the time-course and mission figures (tools/plot_time_course.py); every second counts from the attack start.

    python3 tools/time_course_data.py measured                     finished Campaign B runs -> docs/evidence/time_course/measured.json
    python3 tools/time_course_data.py simulated NETS [SEEDS]       the §45 test flights, same policies and seeds -> simulated.json

depth    mean share of the scenario's steps really done; its mean over the 300 s is the attack progress P
kept     share of the flights whose vehicle has not been changed yet; its mean over the 300 s is the mission kept R
moves    moves per minute and flight, by mechanism
attack   per 10 s, mean probability the classifier gives to "under attack" (1 - benign)
"""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import fit_stage_sim as F  # noqa: E402
from tifs.stage_sim import MOVERS  # noqa: E402
from tifs.taxonomy import CHANGES_VEHICLE  # noqa: E402

OUT, DATA, T = ROOT / "docs/evidence/time_course", ROOT / "docs/evidence/campaign_b_sim", 300
LEAD = 60                                             # seconds of quiet flight shown before the attack (simulator)


def boot(x, seed=0, n=4000):
    """mean and 95 % interval of rows x [unit, ...] (bootstrap over the units)"""
    i = np.random.default_rng(seed).integers(0, len(x), (n, len(x)))
    lo, hi = np.nanpercentile(np.nanmean(x[i], 1), [2.5, 97.5], axis=0)
    few = np.isfinite(x).sum(0) < len(x) / 2             # no value where less than half of the units were still observed
    lo, hi = np.where(few, np.nan, lo), np.where(few, np.nan, hi)
    return dict(mean=np.round(np.where(few, np.nan, np.nanmean(x, 0)), 4).tolist(), lo=np.round(lo, 4).tolist(), hi=np.round(hi, 4).tolist())


def changed_at(r):
    """first second the real vehicle was changed (battery_spoof only changes what the operator sees), None = never"""
    return next((a["end"] for a in r["attempts"] if a["achieved"] and a["tech"] in CHANGES_VEHICLE
                 and a["tech"] != "battery_spoof" and a["end"] <= T), None)


def measured():
    cols, runs = F.read(DATA)
    sec, res = np.arange(T), {"unit": "block", "t": list(range(T)), "move_bin_s": 30, "arms": {}, "goals": {}}
    for arm in ("none", "constant", "ppo", "ppo_nocti"):
        sel = sorted((q for q in runs if q[0]["arm"] == arm), key=lambda q: q[0]["block"])
        d, k, mv, at = [], [], [], []
        for r, x in sel:
            d.append(np.max([(a["i"] + 1) * (sec + .5 >= a["end"]) for a in r["attempts"] if a["achieved"]] + [0 * sec], 0) / len(r["path"]))
            c = changed_at(r)
            k.append(1.0 * (sec < (T if c is None else c)))
            t = np.array(r["t_log"])
            bins = np.arange(0, T + 1, 30)            # a run ends with its attack: only 30 s bins seen at least half count
            seen = np.clip((t[-1] - bins[:-1]) / 30, 0, 1)
            seen[seen < .5] = np.nan
            mv.append([np.histogram([m[0] for m in r["moves"] if m[1] == mech and m[2] == "move"], bins)[0] * 2 / seen for mech in MOVERS])
            if x is not None and x.any():
                v = 1 - x[:, cols.index("pt_benign")]
                at.append([v[(t >= b) & (t < b + 10)].mean() if (t[-1] >= b + 10) else np.nan for b in range(0, T, 10)])
            res["goals"].setdefault(r["scenario"], {}).setdefault(arm, []).append([r["progress"], T if c is None else round(c, 1)])
        res["arms"][arm] = dict(n=len(sel), depth=boot(np.array(d)), kept=boot(np.array(k)), moves=boot(np.array(mv, float)),
                                attack=boot(np.array(at)) if at else None)
        print(arm, len(sel), "P", np.mean(d).round(3), "stored P", np.mean([r["progress"] for r, _ in sel]).round(3), "R", np.mean(k).round(3))
    return res


def sim_seed(job):
    import torch
    import compare_stage_policies as C
    from tifs import stage_agents as G
    nets, seed = job
    torch.set_num_threads(1)
    rng = np.random.default_rng(4500 + seed)          # the flights of compare_stage_policies.test_seed
    blocks = [int(b) for g in range(6) for b in rng.choice([x for x in C.TEST if x % 6 == g], 2)]
    fit, rules = F.load(DATA, blocks), json.loads((ROOT / "docs/evidence/s45_move_timing/rules.json").read_text())
    price = G.prices(C.FLIGHTS)

    def by_price(kind):
        acts = [getattr(G, kind)(*rules[kind][str(p)]["arg"]) for p in G.PRICES]

        def act(env, o):
            outs = [a(env, o) for a in acts]
            which = np.searchsorted(G.PRICES, price - 1e-9)
            return (np.stack([q[0] for q in outs])[which, np.arange(env.n)], np.stack([q[1] for q in outs])[which, np.arange(env.n)])
        return act

    res = {}
    for arm in ("none", "constant", "cti_stage", "ppo_nocti", "ppo_cti"):
        torch.manual_seed(seed)
        env = G.TimingEnv(fit, C.FLIGHTS, 900 + seed, flight_s=900, cti=arm != "ppo_nocti")
        act = (G.constant(0, (1,), 0) if arm == "none" else C.load_policy(nets / f"{arm}_{seed}.pt") if arm.startswith("ppo") else by_price(arm))
        s, log = env.sim, []
        step = s.step

        def logged(p, u):
            x, go = step(p, u)
            log.append((s.depth.copy(), ~s.changed, go.copy(), 1 - x[:, 1]))
            return x, go
        s.step = logged
        r = G.run(env, act)
        at = (s.start[:, None] + np.arange(-LEAD, T)).astype(int)   # second j of the flight is log[j]
        ok, n = s.start >= LEAD, np.arange(env.n)[:, None]
        D, K, M, A = (np.stack(v)[np.maximum(at, 0), n][ok] for v in zip(*log))
        res[arm] = dict(depth=D.mean(0), kept=K.mean(0), attack=A.reshape(len(A), -1, 10).mean((0, 2)), P=r["P"].mean(), R=r["R"].mean(), moves_n=r["moves"].mean(),
                        moves=M.reshape(len(M), -1, 15, 3).mean((0, 2)).T * 60,
                        raster=[[int(t) - LEAD, MOVERS[m], int(i)] for i, t, m in zip(*np.nonzero(M[:12]))] if seed == 0 else None,
                        changed=[int(k.argmin()) - LEAD if not k.all() else None for k in K[:12]] if seed == 0 else None)
    return res


def simulated(nets, seeds):
    with ProcessPoolExecutor(4) as ex:
        rows = list(ex.map(sim_seed, [(Path(nets), s) for s in range(seeds)]))
    res = {"unit": "seed", "t": list(range(-LEAD, T)), "move_bin_s": 15, "flights_per_seed": 960, "arms": {}}
    for arm in rows[0]:
        g = lambda k: np.array([r[arm][k] for r in rows], float)  # noqa: E731
        res["arms"][arm] = dict(n=len(rows), **{k: boot(g(k)) for k in ("depth", "kept", "attack", "moves")},
                                P=round(g("P").mean(), 3), R=round(g("R").mean(), 3), moves_per_flight=round(g("moves_n").mean(), 2),
                                raster=rows[0][arm]["raster"], changed=rows[0][arm]["changed"])
        print(arm, {k: res["arms"][arm][k] for k in ("P", "R", "moves_per_flight")})
    return res


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    what = sys.argv[1]
    d = measured() if what == "measured" else simulated(sys.argv[2], int((sys.argv[3:] or [10])[0]))
    (OUT / f"{what}.json").write_text(json.dumps(d))
