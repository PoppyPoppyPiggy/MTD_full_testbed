#!/usr/bin/env python3
"""EVAL_CRITERIA §48: how much mission time does a policy keep, net of the link time its own moves cost?

    net_seconds.py tune    OUT                 best setting of each rule on the training blocks -> OUT/rules.json
    net_seconds.py train   OUT ARM SEED TAU    ARM: ppo_cti or ppo_nocti -> OUT/ARM_tTAU_SEED.pt
    net_seconds.py tau     OUT                 training blocks, new flights: net seconds of every ppo_cti_*_0.pt -> OUT/tau.json
    net_seconds.py test    OUT [FLIGHTS]       held-out blocks, once -> OUT/test_rows.json
    net_seconds.py verdict OUT                 paired t tests over the seeds, Holm -> OUT/verdict.json
OUT/costs.json: seconds of link outage per move and the time a mission restore takes, each with its source:
    {"ip_shuffle": [0.7, "..."], ..., "restore_s": [5.0, "..."]}.  TIFS_SIM_DATA: the simulator's data folder.
"""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ["TIFS_STAGE_DT"] = "1"                     # the classifier gives one output per second
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import numpy as np  # noqa: E402
import torch  # noqa: E402
from scipy import stats  # noqa: E402
import fit_stage_sim as F  # noqa: E402
from tifs import stage_agents as G, stage_sim as S  # noqa: E402

DATA = Path(os.environ.get("TIFS_SIM_DATA", ROOT / "docs/evidence/campaign_b_sim_clean"))
TRAIN, TEST, SEEDS = list(range(18)), list(range(18, 30)), 5
ITERS, N_TRAIN = int(os.environ.get("TIFS_ITERS", 100)), 128
USED, NO_LIMIT = (0, 1, 3, 5, 6), 10 ** 6             # address, MAVLink port, session cut, mission restore, Wi-Fi key
MAIN = dict(attacker="persist", operator_s=30.0, wide=True, off=(2, 4), ip_max=NO_LIMIT, key_max=NO_LIMIT)
WORLDS = {"main": {}, **{f"operator {s} s": dict(operator_s=float(s)) for s in (10, 60, 90)},
          **{f"key changes {k}": dict(key_max=k) for k in (0, 2)}}
RULES = ("constant", "periodic", "cti_threshold", "cti_stage")
EVERY = (3600, 1800, 900, 600, 300, 180, 120, 60, 30, 15, 5)       # seconds between moves


def env(out, fit, n, seed, cti=True, **world):
    c = json.loads((out / "costs.json").read_text())
    S.REFRESH_S = c["restore_s"][0]
    cost = [c[m][0] if k in USED else 0.0 for k, m in enumerate(S.WIDE)]
    return G.TimingEnv(fit, n, seed, cti=cti, cost_s=cost, **MAIN | world)


def space(kind, columns):
    """every setting of a rule: one list of choices per number"""
    b, r = columns.index("pt_benign"), columns.index("pt_recon_scan")
    mechs = [(1,), (3,), (5,), (1, 3), (1, 5), (1, 3, 5), (1, 3, 6), (0, 1, 3, 5), (1, 3, 5, 6)]
    trigger = [(b, False, x) for x in (.03, .05, .1, .2, .3, .5)] + [(r, True, x) for x in (.2, .3, .4, .5, .7)]
    avg, gap = (None, 0, 1, 2), (4, 10, 20, 30, 60, 120, 300)
    return {"constant": [EVERY] * len(USED) + [(0, 4, 8)], "periodic": [EVERY] * len(USED) + [(0, 4, 8)],
            "cti_threshold": [trigger, avg, (.03, .1, .3, 1.0), gap, mechs, (0, 4, 8)],
            "cti_stage": [trigger, avg, gap, trigger, avg, gap, mechs, mechs, (0, 4, 8)]}[kind]


def rule(kind, x):
    if kind == "constant":
        return G.constant([1 / s for s in x[:-1]], USED, x[-1])
    if kind == "periodic":
        each = [G.periodic(s, (m,), x[-1]) for s, m in zip(x, USED)]

        class All:
            def start(self, e):
                for k, a in enumerate(each):
                    a.at = np.random.default_rng(5 + k).integers(0, x[k], e.n)

            def __call__(self, e, o):
                return sum(a(e, o)[0] for a in each), np.full(e.n, x[-1])
        return All()
    if kind == "cti_threshold":
        (col, above, th), avg, prob, gap, mech, d = x
        return G.cti_threshold(col, avg, th, above, prob, gap, mech, d)
    (c1, u1, t1), a1, g1, (c2, u2, t2), a2, g2, scan, attack, d = x
    return G.cti_stage((c1, a1, t1, u1, g1), (c2, a2, t2, u2, g2), d, scan, attack)


def score(job):
    out, kind, x, n, seed = job
    return float(G.run(env(out, F.load(DATA, TRAIN), n, seed), rule(kind, x), .01)["net_s"].mean())


def tune(out, first=240, rounds=3, more=80):
    """the same effort for every rule: random settings, then the best eight with one number changed"""
    columns, rng, res = F.load(DATA, TRAIN).columns, np.random.default_rng(48), {}
    with ProcessPoolExecutor(4) as ex:
        def go(kind, xs, n, seed):
            return dict(zip(xs, ex.map(score, [(out, kind, x, n, seed) for x in xs], chunksize=4)))
        for kind in RULES:
            sp, seen = space(kind, columns), {}
            new = {tuple(c[int(rng.integers(len(c)))] for c in sp) for _ in range(first)}
            for _ in range(rounds + 1):
                seen |= go(kind, sorted(new - seen.keys(), key=str), 192, 11)
                top, new = sorted(seen, key=seen.get, reverse=True)[:8], set()
                for _ in range(more):
                    x, k = list(top[int(rng.integers(8))]), int(rng.integers(len(sp)))
                    x[k] = sp[k][int(rng.integers(len(sp[k])))]
                    new.add(tuple(x))
            last = go(kind, top, 1536, 12)            # the choice itself is made on new flights
            x = max(last, key=last.get)
            res[kind] = dict(arg=x, net_s=last[x], tried=len(seen))
            print(kind, res[kind], flush=True)
            (out / "rules.json").write_text(json.dumps(res, indent=1))


def train(out, arm, seed, tau):
    torch.set_num_threads(1)
    fit, x = F.load(DATA, TRAIN), json.loads((out / "rules.json").read_text())["constant"]["arg"]
    ref = [0.0] * len(S.WIDE)
    for m, s in zip(USED, x):
        ref[m] = 1 / s
    e = env(out, fit, 8, 0)
    net, hist = G.train("ppo_cti", fit, seed, ITERS, n=N_TRAIN, cti=arm == "ppo_cti", ip_max=NO_LIMIT, lr=1e-3, epochs=6, ent=0.0, tau_s=tau,
                        env_args=dict(cost_s=e.cost_s, **{k: v for k, v in MAIN.items() if k != "ip_max"}), ref=ref)
    torch.save({"kind": "ppo_cti", "args": net.args, "state": net.state_dict(), "hist": hist, "tau": tau}, out / f"{arm}_t{tau:g}_{seed}.pt")


def load_policy(path):
    x = torch.load(path, weights_only=True)
    net = G.Net(**x["args"])
    net.load_state_dict(x["state"])
    return G.Policy(net)


def measure(e, act):
    """means over the flights; `first_s`: seconds until the vehicle was first changed (the attack's length if never)"""
    r, T = G.run(e, act, .01), e.sim.attack_s
    first = np.array([min(T, (T if x["changed"] is None else x["changed"] - s)) for x, s in zip(e.sim.rec, e.sim.start)])
    way = np.array(e.sim.entry)
    return {**{m: float(r[m].mean()) for m in ("net_s", "R", "P", "outage_s", "moves", "decoys")}, "first_s": float(first.mean()),
            **{f"net_s_{w}": float(r["net_s"][way == w].mean()) for w in S.ENTRIES},
            **{f"n_{S.WIDE[k]}": float(e.sim.n_moves[:, k].mean()) for k in USED}}


def tau(out):
    torch.set_num_threads(4)
    fit, res = F.load(DATA, TRAIN), {}
    for p in sorted(out.glob("ppo_cti_t*_0.pt")):
        torch.manual_seed(0)
        res[p.stem.split("_t")[1][:-2]] = measure(env(out, fit, 1536, 13), load_policy(p))
    best = max(res, key=lambda t: res[t]["net_s"])
    (out / "tau.json").write_text(json.dumps({"best": best, **res}, indent=1))
    print(best, {t: r["net_s"] for t, r in res.items()})


def test_one(job):
    out, world, arm, seed, n = job
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    rng = np.random.default_rng(4800 + seed)          # two held-out blocks of every goal, the same flights for every arm
    blocks = [int(b) for g in range(6) for b in rng.choice([x for x in TEST if x % 6 == g], 2)]
    e = env(out, F.load(DATA, blocks), n, 480 + seed, cti="nocti" not in arm, **WORLDS[world])
    if arm == "none":
        act = G.constant(0, (1,), 0)
    elif arm in RULES:
        act = rule(arm, [tuple(v) if isinstance(v, list) else v for v in json.loads((out / "rules.json").read_text())[arm]["arg"]])
    else:
        act = load_policy(out / f"{arm}_{seed}.pt")
    return dict(world=world, arm=arm, seed=seed, **measure(e, act))


def test(out, n=480):
    learned = sorted({p.stem.rsplit("_", 1)[0] for p in out.glob("ppo_*_t*_*.pt")})
    jobs = [(out, w, a, s, n) for w in WORLDS for s in range(SEEDS) for a in ("none", *RULES, *learned)
            if a in ("none", *RULES) or (out / f"{a}_{s}.pt").exists()]
    with ProcessPoolExecutor(4) as ex:
        (out / "test_rows.json").write_text(json.dumps(list(ex.map(test_one, jobs))))


def verdict(out):
    rows, best, res = json.loads((out / "test_rows.json").read_text()), json.loads((out / "tau.json").read_text())["best"], {}
    for w in dict.fromkeys(r["world"] for r in rows):
        by = {}
        for r in rows:
            if r["world"] == w:
                by.setdefault(r["arm"], []).append(r)
        ours = np.array([r["net_s"] for r in by[f"ppo_cti_t{best}"]])

        def against(a):
            d = ours - np.array([r["net_s"] for r in by[a]])
            return dict(diff_s=float(d.mean()), ci95=[float(v) for v in stats.t.interval(.95, len(d) - 1, d.mean(), stats.sem(d))],
                        p=float(stats.ttest_1samp(d, 0).pvalue))
        h1, worst = {a: against(a) for a in RULES}, 0.0
        for i, a in enumerate(sorted(h1, key=lambda a: h1[a]["p"])):
            worst = max(worst, min(1.0, h1[a]["p"] * (len(h1) - i)))
            h1[a] |= dict(p_holm=worst, better=bool(worst < .05 and h1[a]["diff_s"] >= 3))
        h2 = against(f"ppo_nocti_t{best}")
        res[w] = dict(mean={a: {m: round(float(np.mean([r[m] for r in v])), 3) for m in v[0] if m not in ("world", "arm", "seed")} for a, v in by.items()},
                      H1=h1, H2=h2 | dict(better=bool(h2["p"] < .05 and h2["diff_s"] >= 3)))
    (out / "verdict.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    what, out, rest = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
    if what == "train":
        train(out, rest[0], int(rest[1]), float(rest[2]))
    elif what == "test":
        test(out, *map(int, rest))
    else:
        {"tune": tune, "tau": tau, "verdict": verdict}[what](out)
