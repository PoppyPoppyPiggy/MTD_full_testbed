#!/usr/bin/env python3
"""EVAL_CRITERIA §46.   stage_verdict.py check|main OUT_DIR [N_BLOCKS]   (OUT_DIR of tools/campaign_stage.py)

main   J = (1 - P) / 2 + R / 2 per run, paired within blocks: PPO+CTI against each other arm.  95 % interval and p-value from
       10,000 resamples of the blocks, drawn within each goal; Holm over the three comparisons; P, R, moves and the flown route
       beside it.  Only blocks whose four runs are valid count.
check  what an IP move does: attack attempts against the old address after a move, and lost probes of the legitimate user.
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from mission_track import outcome  # noqa: E402

ARMS, MIN_D = ("constant", "cti_stage", "ppo_cti", "ppo_nocti"), .01


def load(out):
    """{block: {arm: row}} of the valid runs (the last one where a run was repeated)"""
    d = {}
    for f in sorted(Path(out).glob("runs/*/meta.json")):
        m = json.loads(f.read_text())
        if not m.get("valid_run"):
            continue
        o = outcome(m)
        row = {**o, "J": .5 * (1 - o["P"]) + .5 * o["R"], "goal": m["scenario"], "moves": len(m["moves"]),
               "ip_moves": sum(x["mech"] == "ip_shuffle" for x in m["moves"]), "run": f.parent.name}
        t = f.parent / "mission_track.json"
        if t.exists():
            row["R_route"] = json.loads(t.read_text())["R_route"]
        d.setdefault(m["block"], {})[m["arm"]] = row
    return d


def paired(d, goal, n=10000, seed=46):
    """mean, 95 % interval and two-sided p of paired differences, blocks resampled within goals"""
    d, goal, rng = np.asarray(d, float), np.asarray(goal), np.random.default_rng(seed)
    s = sum(d[np.flatnonzero(goal == g)][rng.integers(0, (goal == g).sum(), (n, (goal == g).sum()))].sum(1)
            for g in np.unique(goal)) / len(d)
    p = min(1.0, 2 * min((s <= 0).sum() + 1, (s >= 0).sum() + 1) / (n + 1))
    return float(d.mean()), [float(x) for x in np.percentile(s, (2.5, 97.5))], float(p)


def holm(ps):
    o, out, m = np.argsort(ps), [0.0] * len(ps), 0.0
    for k, i in enumerate(o):
        m = max(m, min(1.0, ps[i] * (len(ps) - k)))
        out[i] = m
    return out


def main(out, n_blocks):
    d = load(out)
    full = [b for b in sorted(d) if b < n_blocks and all(a in d[b] for a in ARMS)]
    goal = [d[b]["ppo_cti"]["goal"] for b in full]
    res = {"blocks": len(full), "planned": n_blocks, "left_out": sorted(set(range(n_blocks)) - set(full)), "means": {}, "J": {}, "beside": {}}
    keys = [k for k in ("J", "P", "R", "R_route", "moves", "ip_moves") if all(k in d[b][a] for b in full for a in ARMS)]
    for a in ARMS:
        res["means"][a] = {k: float(np.mean([d[b][a][k] for b in full])) for k in keys}
    others = [a for a in ARMS if a != "ppo_cti"]
    diff = lambda k, a: [d[b]["ppo_cti"][k] - d[b][a][k] for b in full]  # noqa: E731
    r = [paired(diff("J", a), goal) for a in others]
    for a, (m, ci, _), p in zip(others, r, holm([x[2] for x in r])):
        res["J"][a] = {"diff": m, "ci95": ci, "p_holm": p, "confirmed": bool(p < .05 and m >= MIN_D),
                       "worse": bool(p < .05 and m <= -MIN_D)}
        res["beside"][a] = {k: dict(zip(("diff", "ci95", "p"), paired(diff(k, a), goal))) for k in keys if k != "J"}
    return res


def check(out):
    from tifs.metrics.progress import attempts
    rows = []
    for f in sorted(Path(out).glob("runs/*/meta.json")):
        m = json.loads(f.read_text())
        t0, mv = m.get("t_attack_start") or 0, [x["t"] for x in m["moves"] if x["mech"] == "ip_shuffle"]
        pr = [p for p in m["member_probes"] if p["t"] >= t0]
        bad = [p for p in pr if "error" in p or any(v is False for v in p.values())]
        near = [p for p in bad if any(-3 <= p["t"] - t <= 15 for t in mv)]
        rows.append({"run": f.parent.name, "arm": m["arm"], "block": m["block"], "valid": m.get("valid_run"),
                     **(outcome(m) if m.get("steps") else {}), "ip_moves_s": [round(t - t0, 1) for t in mv],
                     "probes": len(pr), "probes_lost": len(bad), "probes_lost_near_move": len(near),
                     "rescans": [round(x["t_start"] - t0, 1) for x in (m.get("attacker") or {}).get("rescans", [])],
                     "attempts": [[a["technique"], round(a["t_start"] - t0, 1), round(a["t_end"] - t0, 1), bool(a["achieved"])]
                                  for a in attempts(m)], "repeat_mission": m["prepare"].get("repeat_mission")})
    return rows


if __name__ == "__main__":
    kind, out = sys.argv[1], Path(sys.argv[2])
    r = check(out) if kind == "check" else main(out, int(sys.argv[3]))
    (out / f"stage_{kind}.json").write_text(json.dumps(r, indent=1))
    print(json.dumps(r, indent=None if kind == "check" else 1))
