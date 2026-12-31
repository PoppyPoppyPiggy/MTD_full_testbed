#!/usr/bin/env python3
"""
Not only "did we guess the next branch" but "for the right reason", scored against what really happened,
with the attacker, defender and omniscient views kept apart.

Inputs: real campaign runs (meta.json written by collect_campaigns.py) and per-window CTI predictions
(train_eval_flow.py, *_flow_aware_pred.csv; P1 = trained without any real campaign).

At every step boundary i of every real campaign:
  history   oracle   = the techniques the attacker really executed before step i (incl. refused attempts)
            detected = techniques the CTI classifier detected (causal episodes) before step i starts
  defender MTD events that happened before step i are applied (the defender knows its own actions)
Forecasters
  markov_graph : 2nd-order Markov fit on paths drawn from fixed transition probabilities (old approach)
  markov_agent : 2nd-order Markov fit on goal-driven agent rollouts (same data the belief model implies)
  belief       : Bayesian inversion of the precondition/goal attacker model (attacker_model.DefenderBelief)
  belief_flat  : the same with stealth preferences flattened (mis-specified defender) - robustness
Scores
  next_top1          predicted technique == real next technique
  goal_top1          argmax goal posterior == the attacker's real (hidden) goal
  reason_match       when the technique is right: the stated missing fact == the attacker's own logged reason
  divergence_recall  the defender flagged "attacker believes X but truth is Y" when the next step really went
                     to a refused endpoint or a decoy
Perspective summary (omniscient vs attacker): how often the attacker acted on a false belief, and whether
its manipulation / impact steps really changed the vehicle, per MTD mode.

usage: eval_reasoning.py CAMPAIGN_DIR PRED_CSV OUT.json
"""
import copy
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import attacker_model as am  # noqa: E402
from campaign_graph import sample_path  # noqa: E402
from train_eval_flow import Forecaster, episodes  # noqa: E402


def load_campaigns(cdir: Path):
    out = []
    for m in sorted(cdir.glob("*/meta.json")):
        meta = json.loads(m.read_text())
        if meta.get("steps"):
            out.append(meta)
    return out


def flat_model():
    """defender that does not know the stealth preferences (all achiever weights equal)."""
    saved = copy.deepcopy(am.ACHIEVERS)
    for f, lst in am.ACHIEVERS.items():
        am.ACHIEVERS[f] = [(t, pre, 1.0, 1.0) for t, pre, _, _ in lst]
    return saved


def belief_forecast(meta, hist, mtd_before):
    b = am.DefenderBelief(mission_loaded=meta["context"] == "flight")
    for kind, x in hist_with_mtd(hist, mtd_before):
        if kind == "tech":
            b.observe(x)
        else:
            b.mtd_event(decoy=x["decoy"], new_port=x["port"])
    return b.forecast()


def hist_with_mtd(hist, mtd_before):
    """hist: [(tech, w)], mtd_before: [(w, event)] -> merged in time order"""
    ev = [(w, 0, "tech", t) for t, w in hist] + [(w, 1, "mtd", e) for w, e in mtd_before]
    return [(k, x) for _, _, k, x in sorted(ev, key=lambda z: (z[0], z[1]))]


def main():
    cdir, pred_csv, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    camps = load_campaigns(cdir)
    pred = pd.read_csv(pred_csv) if pred_csv.exists() else None
    rng = random.Random(0)
    mk_graph = Forecaster([sample_path(rng) for _ in range(3000)])
    mk_agent = Forecaster([am.simulate_path(rng, rng.random() < 0.5, rng.choice(["none", "none", "rotate",
                                                                                   "rotate_decoy"]))
                           for _ in range(3000)])
    rows = []
    for meta in camps:
        t0 = meta["t_capture_start"]
        steps = meta["steps"]
        sw = [int(s["t_start"] - t0) for s in steps]
        mtd = [(int(e["t"] - t0), {"decoy": e.get("decoy", False), "port": e.get("port")})
               for e in meta.get("mtd_events", [])]
        det = []
        if pred is not None:
            g = pred[pred["run_id"] == meta["run_id"]].sort_values("w")
            det = episodes(g["pred"].tolist(), g["w"].tolist())
        truth_goal = meta["truth_profile"]["goal"]
        for i in range(1, len(steps)):
            nxt = steps[i]
            tr_reason = nxt["attacker"]["reason"]
            really_diverged = nxt["omniscient"]["packets_reach"] in ("refused", "decoy")
            mb = [(w, e) for w, e in mtd if w <= sw[i]]
            for hname, hist in (("oracle", [(s["technique"], sw[j]) for j, s in enumerate(steps[:i])]),
                                ("detected", [(t, w) for t, w in det if w < sw[i]])):
                r = {"run_id": meta["run_id"], "i": i, "history": hname, "truth_next": nxt["technique"],
                     "truth_goal": truth_goal, "mtd_mode": meta["mtd_mode"], "context": meta["context"]}
                techs = [t for t, _ in hist]
                for name, fc in (("markov_graph", mk_graph), ("markov_agent", mk_agent)):
                    d = fc.dist(techs)
                    r[f"{name}_top1"] = max(d, key=d.get) == nxt["technique"]
                for name in ("belief", "belief_flat"):
                    saved = flat_model() if name == "belief_flat" else None
                    try:
                        d, expl = belief_forecast(meta, hist, mb)
                    finally:
                        if saved is not None:
                            am.ACHIEVERS.clear()
                            am.ACHIEVERS.update(saved)
                    top = max(d, key=d.get) if d else "END"
                    r[f"{name}_top1"] = top == nxt["technique"]
                    r[f"{name}_goal_top1"] = next(iter(expl["goal_posterior"]), None) == truth_goal
                    bec = expl.get("because") or {}
                    if top == nxt["technique"] and tr_reason.get("why") == "pursue missing fact":
                        r[f"{name}_reason_match"] = bec.get("missing_fact") == tr_reason.get("missing")
                    if name == "belief":
                        r["explanation"] = json.dumps(expl)
                        r["truth_reason"] = json.dumps(tr_reason)
                        r["divergence_flag"] = bool(expl.get("belief_divergence"))
                r["really_diverged"] = really_diverged
                rows.append(r)
    df = pd.DataFrame(rows)
    rep = {"n_campaigns": len(camps), "n_boundaries": int(len(df) / 2) if len(df) else 0}
    for hname, g in df.groupby("history"):
        s = {}
        for col in [c for c in g.columns if c.endswith(("_top1", "_reason_match"))]:
            v = g[col].dropna().astype(bool)
            s[col] = float(v.mean()) if len(v) else None
        dv = g[g["really_diverged"]]
        s["divergence_recall"] = float(dv["divergence_flag"].mean()) if len(dv) else None
        nd = g[~g["really_diverged"]]
        s["divergence_false_flag"] = float(nd["divergence_flag"].mean()) if len(nd) else None
        s["by_mtd_mode_belief_top1"] = g.groupby("mtd_mode")["belief_top1"].mean().round(3).to_dict()
        rep[hname] = s
    # perspectives straight from the omniscient log
    persp = defaultdict(lambda: defaultdict(list))
    for meta in camps:
        mode = meta["mtd_mode"]
        for s in meta["steps"]:
            reach = s["omniscient"]["packets_reach"]
            if reach != "n/a":
                persp[mode]["acted_on_false_belief"].append(reach in ("refused", "decoy"))
            if s["stage"] in ("MANIP", "IMPACT"):
                persp[mode]["terminal_real_effect"].append(s["omniscient"].get("real_effect"))
                persp[mode]["attacker_thought_success"].append(not s["attacker"]["tool_output"].get("connect_failed")
                                                               and not s["attacker"]["tool_output"].get("error"))
        persp[mode]["goal_reached_by_attacker_view"].append((meta.get("end_reason") or {}).get("why") == "goal reached")
    rep["perspectives"] = {m: {k: (float(np.mean([x for x in v if x is not None])) if any(x is not None for x in v)
                                   else None) for k, v in d.items()} for m, d in persp.items()}
    out.write_text(json.dumps(rep, indent=2))
    df.to_csv(out.with_suffix(".csv"), index=False)
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
