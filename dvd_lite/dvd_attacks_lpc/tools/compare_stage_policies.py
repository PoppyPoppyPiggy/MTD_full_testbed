#!/usr/bin/env python3
"""EVAL_CRITERIA §45: train every learner on blocks 0-17, judge every policy once on blocks 18-29.

    python3 tools/compare_stage_policies.py train OUT ARM SEED
    python3 tools/compare_stage_policies.py test  OUT           every arm and seed found in OUT; writes OUT/test_rows.json
    python3 tools/compare_stage_policies.py verdict OUT         reads test_rows.json; writes OUT/verdict.json
OUT/rules.json comes from tools/tune_stage_rules.py.
"""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import fit_stage_sim as F  # noqa: E402
from tifs import stage_agents as G  # noqa: E402

DATA, TRAIN, TEST = ROOT / "docs/evidence/campaign_b_sim", list(range(18)), list(range(18, 30))
ITERS, SEEDS, FLIGHTS = 100, int(os.environ.get("TIFS_SEEDS", 10)), 960     # §47: 5 seeds
OURS = dict(lr=1e-3, epochs=6, ent=.001)
LEARNERS = json.loads((ROOT / "docs/stage_learners.json").read_text())      # tuned with equal effort, §45
LEARNERS |= {"ppo_cti": ["ppo_cti", OURS], "ppo_nocti": ["ppo_cti", OURS | {"cti": False}],
             "no_memory": ["ppo_cti", OURS | {"memory": False}], "no_phase": ["ppo_cti", OURS | {"aux": False, "asym": False}]}
if G.WORLD.get("wide"):
    LEARNERS |= {"ppo_link": ["ppo_cti", OURS | {"link": True}], "ppo_link_nocti": ["ppo_cti", OURS | {"link": True, "cti": False}]}
LEARNERS |= {f"noip_{a}": [LEARNERS[a][0], LEARNERS[a][1] | {"ip_max": 0}] for a in ("ppo_cti", "ppo_nocti")}
CURVES = ((1,), (0, 1)) + (((1, 3), (1, 3, 6), (1, 3, 5, 6)) if G.WORLD.get("wide") else ())
RULES = ("constant", "periodic", "cti_threshold", "cti_stage")
MAIN = [*RULES, "dqn", "a2c", "ppo_discrete", "ppo_rate"]


def train(out, arm, seed):
    torch.set_num_threads(1)
    kind, arg = LEARNERS[arm]
    fit = F.load(DATA, TRAIN)
    net, hist = G.train_dqn(fit, seed, ITERS, **arg) if kind == "dqn" else G.train(kind, fit, seed, ITERS, **arg)
    torch.save({"kind": kind, "args": getattr(net, "args", None), "state": net.state_dict(), "hist": hist}, out / f"{arm}_{seed}.pt")


def load_policy(path):
    x = torch.load(path, weights_only=True)
    net = G.Net(**x["args"]) if x["args"] else G.mlp(x["state"]["0.weight"].shape[1], 64, len(G.DISCRETE))
    net.load_state_dict(x["state"])
    return G.Policy(net)


def test_seed(job):
    """all arms on the same flights: test blocks drawn anew per seed, two of each goal"""
    out, seed, flight, ip_max = job
    pre = "" if ip_max else "noip_"
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    rng = np.random.default_rng(4500 + seed)
    blocks = [int(b) for g in range(6) for b in rng.choice([x for x in TEST if x % 6 == g], 2)]
    fit, rows = F.load(DATA, blocks), []

    def add(arm, res, price):
        for p in G.PRICES:
            k = np.isclose(price, p)
            rows.append(dict(arm=arm.removeprefix("noip_"), seed=seed, flight=flight, ip_max=ip_max, price=p, **{m: float(res[m][k].mean()) for m in res}))

    def go(act, cti=True, price=None):
        return G.run(G.TimingEnv(fit, FLIGHTS, 900 + seed, flight_s=flight, cti=cti, ip_max=ip_max), act, price)
    add("none", go(G.constant(0, (1,), 0)), G.prices(FLIGHTS))
    rules = json.loads((out / f"{pre}rules.json").read_text())
    for kind in RULES:                                # tuned per price: every setting flies all flights, its price counts
        acts = [getattr(G, kind)(*rules[kind][str(p)]["arg"]) for p in G.PRICES]
        for a, p in zip(acts, G.PRICES):
            res = go(a)
            k = np.isclose(G.prices(FLIGHTS), p)
            rows.append(dict(arm=kind, seed=seed, flight=flight, ip_max=ip_max, price=p, **{m: float(res[m][k].mean()) for m in res}))
    for arm in LEARNERS:
        if arm.startswith("noip_") == (pre != "") and (out / f"{arm}_{seed}.pt").exists():
            add(arm, go(load_policy(out / f"{arm}_{seed}.pt"), LEARNERS[arm][1].get("cti", True)), G.prices(FLIGHTS))
    # constant policies over the whole range of rates, for the comparison at equal move counts (eight decoys)
    for mech in CURVES:
        for rate in (1 / 3600, 1 / 1200, 1 / 600, 1 / 300, 1 / 180, 1 / 120, 1 / 80, 1 / 50, 1 / 30, 1 / 15):
            res = go(G.constant(rate, mech, 8))
            rows.append(dict(arm="constant_curve", seed=seed, flight=flight, ip_max=ip_max, price=None, mech=list(mech), rate=rate,
                             **{m: float(res[m].mean()) for m in ("P", "R", "J", "moves")}))
    return rows


def ci(d, rng):
    b = d[rng.integers(0, len(d), (20000, len(d)))].mean(1)
    return dict(diff=float(d.mean()), ci95=[float(v) for v in np.percentile(b, [2.5, 97.5])],
                p=float(min(1.0, 2 * max(1 / 20000, min((b <= 0).mean(), (b >= 0).mean())))), wins=int((d > 0).sum()), n=len(d))


def verdict(out):
    rows, rng, res = json.loads((out / "test_rows.json").read_text()), np.random.default_rng(45), {}
    for flight, ip_max in ((900, 2), (320, 2), (900, 0)):
        sel = [r for r in rows if (r["flight"], r["ip_max"]) == (flight, ip_max)]
        if not sel:
            continue

        def by_seed(arm, m, price=None):
            seeds = sorted({r["seed"] for r in sel if r["arm"] == arm})
            return np.array([np.mean([r[m] for r in sel if r["arm"] == arm and r["seed"] == s and price in (None, r["price"])])
                             for s in seeds])
        arms = [a for a in dict.fromkeys(r["arm"] for r in sel) if a != "constant_curve"]
        t = {a: {m: [float(by_seed(a, m).mean())] + [float(by_seed(a, m, p).mean()) for p in G.PRICES]
                 for m in ("U", "J", "P", "R", "moves", "ip", "decoys")} for a in arms}
        ours, h1 = by_seed("ppo_cti", "U"), {}
        for a in (a for a in MAIN if a in arms):
            h1[a] = ci(ours - by_seed(a, "U"), rng)
        order, worst = sorted(h1, key=lambda a: h1[a]["p"]), 0.0
        for i, a in enumerate(order):                 # Holm
            worst = max(worst, min(1.0, h1[a]["p"] * (len(order) - i)))
            h1[a] |= dict(p_holm=worst, better=worst < .05 and h1[a]["diff"] >= .01)
        eq = {}
        for m in ("J", "P", "R"):                     # H3: best constant policy at ppo_cti's own number of moves
            d = []
            for s in range(len(ours)):
                v = []
                for p in G.PRICES:
                    me = next(r for r in sel if r["arm"] == "ppo_cti" and r["seed"] == s and r["price"] == p)
                    curves = [sorted((r["moves"], r[m]) for r in sel if r["arm"] == "constant_curve" and r["seed"] == s and r["mech"] == q)
                              for q in map(list, CURVES) if ip_max or 0 not in q]
                    at = [np.interp(me["moves"], *zip(*c)) for c in curves]
                    v.append(me[m] - (min(at) if m == "P" else max(at)))
                d.append(np.mean(v))
            eq[m] = ci(np.array(d), rng)
        h2 = ci(ours - by_seed("ppo_nocti", "U"), rng)
        abl = {a: ci(ours[:len(x)] - x, rng) for a in ("no_memory", "no_phase") if len(x := by_seed(a, "U"))}
        link = {}
        if "ppo_link" in arms:                        # §47c: H4, H5 (Holm over the four rules), H6
            mine = by_seed("ppo_link", "U")
            link = {a: ci(mine - by_seed(a, "U"), rng) | {"by_seed": (mine - by_seed(a, "U")).round(4).tolist()} for a in ("ppo_cti", "ppo_link_nocti", *RULES)}
            worst = 0.0
            for i, a in enumerate(sorted(RULES, key=lambda a: link[a]["p"])):
                worst = max(worst, min(1.0, link[a]["p"] * (len(RULES) - i)))
                link[a]["p_holm"] = worst
            for v in link.values():
                v["better"] = v.get("p_holm", v["p"]) < .05 and v["diff"] >= .01
        res[f"{flight} s, IP moves {ip_max}"] = dict(mean_then_by_price=t, H1=h1, H2=h2 | dict(better=h2["p"] < .05 and h2["diff"] >= .01),
                                H3_equal_moves=eq, ablation=abl, link=link)
    (out / "verdict.json").write_text(json.dumps(res, indent=1))
    for fl, r in res.items():
        print(fl)
        for a, v in r["mean_then_by_price"].items():
            print(f"  {a:14s}", {m: [round(x, 3) for x in y] for m, y in v.items() if m in ("U", "J", "P", "R", "moves")})
        for k in ("H1", "H2", "H3_equal_moves", "ablation", "link"):
            print(k, json.dumps(r[k], default=float))


if __name__ == "__main__":
    what, out = sys.argv[1], Path(sys.argv[2])
    if what == "train":
        train(out, sys.argv[3], int(sys.argv[4]))
    elif what == "test":
        with ProcessPoolExecutor(4) as ex:
            rows = [r for x in ex.map(test_seed, [(out, s, f, ip) for f, ip in ((900, 2), (320, 2), (900, 0)) if ip or (out / "noip_rules.json").exists() for s in range(SEEDS if ip else 5)]) for r in x]
        (out / "test_rows.json").write_text(json.dumps(rows))
    else:
        verdict(out)
