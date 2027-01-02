#!/usr/bin/env python3
"""§47b reference table: the §47b policies (and the §45 ones, not trained again) against the other attackers, no Wi-Fi
key change, each way in (stolen key, member device), and operators who take the vehicle back after 10, 30, 60 and 90 s.   s47_reference.py OUT OUT45 [FLIGHTS]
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
from tifs.stage_sim import ENTRIES  # noqa: E402

P = dict(attacker="persist", operator_s=30.0, wide=True)
WORLDS = {"persist 30 s": P, "no key change": P | dict(key_max=0), "no web": P | dict(off=(2, 4)), "operator 10 s": P | dict(operator_s=10.0), "operator 60 s": P | dict(operator_s=60.0),
          "operator 90 s": P | dict(operator_s=90.0), "follow": P | dict(attacker="follow"), "hold": P | dict(attacker="hold")}


def one(job):
    out, old, world, arm, seed, n = job
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    fit, name = C.F.load(C.DATA, C.TEST), arm.removesuffix(" §45")
    price = G.prices(n)
    old_moves = arm.endswith("§45")                   # three mechanisms only: the same world without the new ones
    env = lambda cti=True: G.TimingEnv(fit, n, 4700 + seed, cti=cti, **WORLDS[world] | ({"wide": False} if old_moves else {}))  # noqa: E731
    if arm == "none":
        r = G.run(env(), G.constant(0, (1,), 0), price)
    elif name in C.RULES:                             # tuned per price; each price counts on its own flights
        rules, r = json.loads((out / "rules.json").read_text())[name], {}
        for p in G.PRICES:
            k, x = np.isclose(price, p), G.run(env(), getattr(G, name)(*rules[str(p)]["arg"]), price)
            for m in x:
                r.setdefault(m, np.zeros(n))[k] = x[m][k]
    else:
        r = G.run(env(not name.endswith("nocti")), C.load_policy((old if arm != name else out) / f"{name}_{seed}.pt"), price)
    way = np.array([ENTRIES[i // 24 % 2] for i in range(n)])  # as StageSim deals them out
    return dict(world=world, arm=arm, seed=seed, **{m: float(r[m].mean()) for m in ("U", "J", "P", "R", "moves")},
                **{f"{m}_{e}": float(r[m][way == e].mean()) for m in "PR" for e in ENTRIES})


if __name__ == "__main__":
    out, old, n = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 480
    arms = ["none", "constant", "cti_stage", "ppo_nocti", "ppo_cti", "ppo_link_nocti", "ppo_link", "ppo_nocti §45", "ppo_cti §45"]
    arms = [a for a in arms if not a.endswith("§45") or (old / f"{a.split()[0]}_0.pt").exists()]
    with ProcessPoolExecutor(4) as ex:
        rows = list(ex.map(one, [(out, old, w, a, s, n) for w in WORLDS for a in arms for s in range(5)]))
    (out / "reference.json").write_text(json.dumps(rows))
    for w in WORLDS:
        print(w)
        for a in arms:
            v = [r for r in rows if (r["world"], r["arm"]) == (w, a)]
            print(f"  {a:16s}", {m: round(float(np.mean([r[m] for r in v])), 3) for m in ("U", "J", "P", "R", "moves", "R_key", "R_device")})
