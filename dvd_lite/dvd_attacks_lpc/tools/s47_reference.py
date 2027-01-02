#!/usr/bin/env python3
"""§47 reference table: the §47 policies (and the §45 ones, not trained again) against the other attackers, moves that do not
end connections, and operators who take the vehicle back after 10, 30, 60 and 90 s.   s47_reference.py OUT OUT45 [FLIGHTS]
Writes OUT/reference.json.  Held-out blocks, every price equally often; descriptive, no verdict."""
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import numpy as np  # noqa: E402
import torch  # noqa: E402
import compare_stage_policies as C  # noqa: E402
from tifs import stage_agents as G  # noqa: E402

P = dict(attacker="persist", operator_s=30.0, cut=True)
WORLDS = {"follow": dict(attacker="follow", cut=False), "hold": dict(attacker="hold", cut=False), "hold, cut": dict(attacker="hold", cut=True),
          "persist 30 s, no cut": P | dict(cut=False), "persist 30 s, cut": P, "persist 10 s, cut": P | dict(operator_s=10.0),
          "persist 60 s, cut": P | dict(operator_s=60.0),
          "persist 90 s, cut": P | dict(operator_s=90.0)}


def one(job):
    out, old, world, arm, seed, n = job
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    fit, name = C.F.load(C.DATA, C.TEST), arm.removesuffix(" §45")
    price = G.prices(n)
    env = lambda cti=True: G.TimingEnv(fit, n, 4700 + seed, cti=cti, **WORLDS[world])  # noqa: E731
    if arm == "none":
        r = G.run(env(), G.constant(0, (1,), 0), price)
    elif name in C.RULES:                             # tuned per price; each price counts on its own flights
        rules, r = json.loads((out / "rules.json").read_text())[name], {}
        for p in G.PRICES:
            k, x = np.isclose(price, p), G.run(env(), getattr(G, name)(*rules[str(p)]["arg"]), price)
            for m in x:
                r.setdefault(m, np.zeros(n))[k] = x[m][k]
    else:
        r = G.run(env(name != "ppo_nocti"), C.load_policy((old if arm != name else out) / f"{name}_{seed}.pt"), price)
    return dict(world=world, arm=arm, seed=seed, **{m: float(r[m].mean()) for m in ("U", "J", "P", "R", "moves")})


if __name__ == "__main__":
    out, old, n = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 480
    arms = ["none", "constant", "cti_stage", "ppo_nocti", "ppo_cti", "ppo_nocti §45", "ppo_cti §45"]
    arms = [a for a in arms if not a.endswith("§45") or (old / f"{a.split()[0]}_0.pt").exists()]
    with ProcessPoolExecutor(4) as ex:
        rows = list(ex.map(one, [(out, old, w, a, s, n) for w in WORLDS for a in arms for s in range(5)]))
    (out / "reference.json").write_text(json.dumps(rows))
    for w in WORLDS:
        print(w)
        for a in arms:
            v = [r for r in rows if (r["world"], r["arm"]) == (w, a)]
            print(f"  {a:16s}", {m: round(float(np.mean([r[m] for r in v])), 3) for m in ("U", "J", "P", "R", "moves")})
