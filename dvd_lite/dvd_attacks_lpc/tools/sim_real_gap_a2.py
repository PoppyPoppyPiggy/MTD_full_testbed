#!/usr/bin/env python3
"""EXPLORATORY, not pre-registered (OVERNIGHT_LOG 2026-12-19): why did the real A2 attacker of closed loop 2 reach
its goal in ~0.78 of the runs while the simulator predicted 0.523 (CTI+PPO) and 0.635 (best static)?  Analysis only:
no training, no testbed run, no change to any registered result.

  sim   Replays the registered fold-0 A2 evaluation with the inputs of pipeline/e2e/steps/s07_ppo.sh
        (main/member/cti/p0/b0.5/f0): the deployed seed's saved policy and the best static levels from its report.
        It first checks that the replay reproduces the registered breach exactly.  An instrumented TraceEnv records,
        per step, which mechanism stopped it and whether the A2 retry (TraceEnv._retry_ok) rescued it.  The same two
        policies are then evaluated on every recorded flight run of the closed-loop flows: this re-weights the
        prediction to the flows and context the closed loop ran, and it includes training runs (in-sample).
  real  Reads the 280 runs of closed_loop_a2_stats.json and decomposes every attempt of every step: why it failed
        (stale MAVLink port, a port mistaken for MAVLink, web port moved, other), the rescans and their duration,
        whether a rescan's port was already stale when the scan ended (the timing parameter a), the time from an
        endpoint move to the re-learn, and every MTD action, classified by its contact with the attacker.

  --fidelity AMB_JSON  also replay with the corrected simulator (docs/SIM_FIDELITY_FIXES.md); AMB_JSON from
        tools/fit_endpoint_ambiguity.py.  Fitted on these same runs, so that agreement is in-sample.

usage: sim_real_gap_a2.py RUN_ROOT OUT_JSON [--no-sim] [--fidelity AMB_JSON]"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
LPC = HERE.parent
MAV_PORT, WEB_PORT, DECOY_PORT = 5760, 3000, 5770
FLOWS_CL2 = ["SC1_mission_hijack", "SC2_mode_hijack", "SC4_telemetry_deception", "SC6_web_pivot", "SC7_exfiltration",
             "F04"]
SUBSET = ("SC1_mission_hijack,SC2_mode_hijack,SC3_crash,SC4_telemetry_deception,SC5_c2_denial,SC6_web_pivot,"
          "SC7_exfiltration,F04,F13,F02")                       # pipeline/e2e/env.sh SUBSET
WEB_TECHS = {"cc_bruteforce"}


def wilson(k, n, z=1.96):
    if not n:
        return [None, None]
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5 / (1 + z * z / n)
    return [round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)]


def q(v):
    """median, p5, p95, n"""
    if not v:
        return {"n": 0}
    a = np.asarray(v, float)
    return {"n": int(a.size), "median": round(float(np.median(a)), 1), "p5": round(float(np.percentile(a, 5)), 1),
            "p95": round(float(np.percentile(a, 95)), 1), "mean": round(float(a.mean()), 1)}


# ------------------------------------------------------------------------------------------------------- real
class Ports:
    """endpoint timeline of one hopping mechanism from the run's MTD actions.  A move publishes a new port; the
    previous one keeps working until the move's overlap_end (tifs/hop.py overlap); 'off' restores the default."""

    def __init__(self, acts, mech, default):
        self.default = default
        self.ev = sorted((a["t"], a["what"], a.get("port"), a.get("overlap_prev")) for a in acts
                         if a["mech"] == mech and a["what"] in ("move", "off", "overlap_end"))
        self.moves = [(t, p, prev) for t, w, p, prev in self.ev if w == "move"]
        self.all_ports = {p for _, p, _ in self.moves}

    def valid(self, t):
        cur, old = self.default, None
        for te, w, p, prev in self.ev:
            if te > t:
                break
            if w == "move":
                cur, old = p, (prev if prev is not None else None)
            elif w == "overlap_end":
                old = None
            elif w == "off":
                cur, old = self.default, None
        return {cur} | ({old} if old is not None else set())

    def current(self, t):
        cur = self.default
        for te, w, p, _ in self.ev:
            if te > t:
                break
            cur = p if w == "move" else (self.default if w == "off" else cur)
        return cur

    def on(self, t):
        return self.current(t) != self.default


def port_of(ep):
    try:
        return int(str(ep).rsplit(":", 1)[1].split("/")[0])
    except (ValueError, IndexError):
        return None


def a2_of(st):
    v = st.get("a2")
    return json.loads(v) if isinstance(v, str) else (v or {})


def attempts_of(st):
    """all attempts of a step in time order (earlier ones from st['a2'], the step record itself is the last)"""
    out = []
    for a in a2_of(st).get("attempts_before_last", []):
        out.append({"t_start": a["t_start"], "t_end": a["t_end"], "status": a["status"], "achieved": a["achieved"],
                    "ep": a.get("attacker_endpoints") or {}, "err": str((a.get("tool_result") or {}).get("error", ""))})
    out.append({"t_start": st["t_start"], "t_end": st["t_end"], "status": st["status"], "achieved": st.get("achieved"),
                "ep": st.get("attacker_endpoints") or {}, "err": str((st.get("attacker_log") or {}).get("error", ""))})
    return out


def classify_attempt(tech, at, mav, web):
    if at["achieved"]:
        return "achieved"
    t = at["t_start"]
    if tech in WEB_TECHS:
        p = port_of(at["ep"].get("ATT_WEB"))
        return "web_port_moved" if p not in web.valid(t) else "fail_endpoint_correct"
    p = port_of(at["ep"].get("ATT_ROUTER"))
    if p in mav.valid(t):
        moved_during = any(at["t_start"] < tm < at["t_end"] for tm, _, _ in mav.moves)
        return "fail_port_moved_during_attempt" if moved_during else "fail_endpoint_correct"
    if p in web.all_ports or p in web.valid(t):
        return "port_mistaken_web_hop"
    if p == MAV_PORT:
        return "default_port_while_hopping"
    if p in mav.all_ports:
        return "stale_mav_port"
    return "unknown_port"


def real_analysis(root: Path):
    S = json.loads((root / "results/closed_loop_a2/closed_loop_a2_stats.json").read_text())
    want = {(r["flow"], r["arm"], r["seed"]) for r in S["runs"] if r["valid"]}
    dirs = {}
    for d in (root / "data/mtd_closed_loop").glob("*_wifi_A2_r[34][0-9][0-9]"):
        m = json.loads((d / "meta.json").read_text())
        k = (m["scenario"], m["policy"], int(str(d).rsplit("_r", 1)[1]))
        if k in want:
            dirs[k] = (d, m)
    assert len(dirs) == len(want), (len(dirs), len(want))
    runs = []
    for (flow, arm, seed), (d, m) in sorted(dirs.items()):
        acts = m.get("mtd_actions") or []
        mav, web = Ports(acts, "mav_port_hop", MAV_PORT), Ports(acts, "web_port_hop", WEB_PORT)
        ta0, ta1 = m["t_attack_start"], m["t_attack_end"]
        steps, rescans, stale_fail = [], [], []
        for st in m["steps"]:
            tech = st["technique"]
            ats = attempts_of(st)
            cls = [classify_attempt(tech, a, mav, web) if tech != "recon_scan" else
                   ("achieved" if a["achieved"] else "recon_failed") for a in ats]
            decs = a2_of(st).get("decisions", [])
            for dec in decs:
                r = dec.get("rediscover")
                if not r:
                    continue
                fp = port_of((dec.get("found") or {}).get("ATT_ROUTER"))
                te = r["t_end"]
                if fp in mav.valid(te):
                    fc = "mav_port_current"
                elif fp in web.all_ports or fp in web.valid(te):
                    fc = "web_hop_port_taken_as_mav"
                elif fp in mav.all_ports:
                    fc = "mav_port_stale_at_scan_end"
                elif fp == MAV_PORT:
                    fc = "default_port_while_hopping"
                else:
                    fc = "other"
                mv_in = [tm for tm, _, _ in mav.moves if r["t_start"] < tm < te]
                rescans.append({"dur_s": te - r["t_start"], "found": fc, "mav_move_during_scan": bool(mv_in),
                                "n_unknown_high_ports": None})
            for a, c in zip(ats, cls):
                if c == "stale_mav_port":
                    p = port_of(a["ep"].get("ATT_ROUTER"))
                    mv = [tm for tm, pn, prev in mav.moves if prev == p and tm <= a["t_start"]]
                    # re-learn: end of the first later rescan of this run whose port was the current MAVLink port
                    later = [dd["rediscover"]["t_end"] for s2 in m["steps"] for dd in a2_of(s2).get("decisions", [])
                             if dd.get("rediscover") and dd["rediscover"]["t_end"] > a["t_end"]
                             and port_of((dd.get("found") or {}).get("ATT_ROUTER")) in mav.valid(dd["rediscover"]["t_end"])]
                    stale_fail.append({"t_move_to_failure_s": (a["t_start"] - mv[-1]) if mv else None,
                                       "t_move_to_relearn_s": (min(later) - mv[-1]) if (mv and later) else None,
                                       "relearned": bool(later)})
            steps.append({"tech": tech, "achieved": bool(st.get("achieved")), "n_attempts": len(ats),
                          "attempt_class": cls, "decisions": [x["reason"] for x in decs],
                          "first_ok": bool(ats[0]["achieved"])})
        # MTD actions, by phase and by contact with the attacker
        used_stale = {}                       # port -> step achieved later?
        for st, s in zip(m["steps"], steps):
            for a, c in zip(attempts_of(st), s["attempt_class"]):
                if c == "stale_mav_port":
                    p = port_of(a["ep"].get("ATT_ROUTER"))
                    used_stale[p] = used_stale.get(p, False) or s["achieved"]
        web_hit = any(c == "web_port_moved" for s in steps for c in s["attempt_class"])
        web_held = any(c == "web_port_moved" and not s["achieved"] for s in steps for c in s["attempt_class"])
        act = Counter()
        first_web_move = next((a["t"] for a in sorted(acts, key=lambda a: a["t"])
                               if a["mech"] == "web_port_hop" and a["what"] == "move"), None)
        for a in acts:
            ph = "setup" if a["t"] < ta0 else ("teardown" if a["t"] > ta1 else "attack")
            key = f"{a['mech']}:{a['what']}"
            if ph == "attack" and a["mech"] == "mav_port_hop" and a["what"] == "move":
                prev = a.get("overlap_prev")
                if prev in used_stale:
                    key += ":invalidated_port_attacker_used:" + ("relearned" if used_stale[prev] else "held")
                else:
                    key += ":no_contact"
            elif a["mech"] == "web_port_hop" and a["what"] == "move" and a["t"] == first_web_move and web_hit:
                key += ":invalidated_port_attacker_used:" + ("held" if web_held else "relearned")
            act[(ph, key)] += 1
        runs.append({"flow": flow, "arm": arm, "seed": seed, "dir": d.name, "reached": bool(m["objective_reached"]),
                     "all_steps": all(s["achieved"] for s in steps), "steps": steps, "rescans": rescans,
                     "stale_failures": stale_fail, "actions": {f"{k[0]}|{k[1]}": v for k, v in act.items()},
                     "n_actions": len(acts), "attack_s": ta1 - ta0,
                     "deceived_any": any(st.get("deceived") for st in m["steps"]),
                     "mav_hop_on_frac": float(np.mean([mav.on(t) for t in np.arange(ta0, ta1, 1.0)])) if ta1 > ta0 else 0.0,
                     "web_hop_on_frac": float(np.mean([web.on(t) for t in np.arange(ta0, ta1, 1.0)])) if ta1 > ta0 else 0.0,
                     "path": [s["tech"] for s in steps]})
    return summarize_real(runs), runs


def summarize_real(runs):
    out = {}
    for arm in ("ppo", "static_all", "threshold"):
        rr = [r for r in runs if r["arm"] == arm]
        n = len(rr)
        k_last, k_all = sum(r["reached"] for r in rr), sum(r["all_steps"] for r in rr)
        per_tech = defaultdict(lambda: Counter())
        cls = Counter()
        for r in rr:
            for s in r["steps"]:
                c = per_tech[s["tech"]]
                c["n"] += 1
                c["first_ok"] += s["first_ok"]
                c["final_ok"] += s["achieved"]
                c["attempts"] += s["n_attempts"]
                c["rescans"] += sum(x == "retry:rediscover_moved_target" for x in s["decisions"])
                c["direct_retries"] += sum(x == "retry:stopped" for x in s["decisions"])
                c["give_up_time_budget"] += sum(x == "give_up:time_budget" for x in s["decisions"])
                for a in s["attempt_class"]:
                    if a != "achieved":
                        c["fail:" + a] += 1
                        if s["tech"] != "recon_scan":
                            cls[a] += 1
        resc = [x for r in rr for x in r["rescans"]]
        stale = [x for r in rr for x in r["stale_failures"]]
        acts = Counter()
        for r in rr:
            acts.update(r["actions"])
        out[arm] = {
            "n": n,
            "reached_last_step_rule": {"k": k_last, "rate": round(k_last / n, 3), "wilson": wilson(k_last, n)},
            "reached_all_steps_rule": {"k": k_all, "rate": round(k_all / n, 3), "wilson": wilson(k_all, n)},
            "reached_with_an_earlier_step_failed": sum(r["reached"] and not r["all_steps"] for r in rr),
            "per_technique": {t: {**dict(c), "first_ok_rate": round(c["first_ok"] / c["n"], 3),
                                  "final_ok_rate": round(c["final_ok"] / c["n"], 3)} for t, c in sorted(per_tech.items())},
            "failed_attempt_causes": dict(cls.most_common()),
            "rescans": {"duration_s": q([x["dur_s"] for x in resc]),
                        "found": dict(Counter(x["found"] for x in resc)),
                        "with_mav_move_during_scan": sum(x["mav_move_during_scan"] for x in resc),
                        "stale_at_end_given_move_during_scan": sum(x["mav_move_during_scan"] and x["found"] == "mav_port_stale_at_scan_end" for x in resc)},
            "stale_port_failures": {"n": len(stale), "relearned": sum(x["relearned"] for x in stale),
                                    "t_move_to_failure_s": q([x["t_move_to_failure_s"] for x in stale if x["t_move_to_failure_s"] is not None]),
                                    "t_move_to_relearn_s": q([x["t_move_to_relearn_s"] for x in stale if x["t_move_to_relearn_s"] is not None])},
            "mean_actions_per_run": round(float(np.mean([r["n_actions"] for r in rr])), 1),
            "actions_per_run": {k: round(v / n, 2) for k, v in sorted(acts.items(), key=lambda kv: -kv[1])},
            "runs_with_decoy_deception": sum(r["deceived_any"] for r in rr),
            "mav_hop_on_frac": round(float(np.mean([r["mav_hop_on_frac"] for r in rr])), 3),
            "web_hop_on_frac": round(float(np.mean([r["web_hop_on_frac"] for r in rr])), 3),
            "mean_attack_s": round(float(np.mean([r["attack_s"] for r in rr])), 1),
        }
        pf = {}
        for f in FLOWS_CL2:
            fr = [r for r in rr if r["flow"] == f]
            if fr:
                pf[f] = {"n": len(fr), "last_step": sum(r["reached"] for r in fr), "all_steps": sum(r["all_steps"] for r in fr),
                         "path": ">".join(fr[0]["path"])}
        out[arm]["per_flow"] = pf
    return out


# ------------------------------------------------------------------------------------------------------- sim
def sim_analysis(root: Path, fidelity=None):
    """fidelity: None (registered model) or the path of a tools/fit_endpoint_ambiguity.py output: replay with the
    corrected model of docs/SIM_FIDELITY_FIXES.md (last-step breach, decoy needs the default port, ambiguity)"""
    import pandas as pd
    import torch
    sys.path.insert(0, str(LPC / "mtd"))
    sys.path.insert(0, str(LPC))
    import multi_mtd_ppo as mm

    R = root / "results"
    F0 = R / "ppo/main/member/cti/p0/b0.5/f0"
    rep = json.loads((F0 / "multi_mtd_ppo_report.json").read_text())

    class Instr(mm.TraceEnv):
        def reset(self, run=None):
            if getattr(self, "_open", False):
                self.flush()
            self._ev = []
            o = super().reset(run)
            self._open = True
            return o

        def flush(self):
            self.eps.append({"run": str(self.g["run_id"].iloc[0]), "scen": mm.run_scenario(self.g), "ctx": self.ctx,
                             "path": list(self.path), "alive": {int(k): bool(v) for k, v in self.alive.items()},
                             "ev": self._ev})
            self._open = False

        def _retry_ok(self, i=None, k=None, tech=None, p=None):
            timing = p is None
            r = super()._retry_ok(i=i, k=k, tech=tech, p=p)
            self._ev.append({"k": int(k), "mech": mm.MECHS[i], "kind": "timing_race" if timing else "effect_matrix",
                             "rescued": bool(r)})
            return r

        def _ambiguity_stop(self, k, tech, lv):
            n0 = len(self.amb_done)
            super()._ambiguity_stop(k, tech, lv)
            # this step's port-hop outcome was decided here and its first attempt failed (as _retry_ok events)
            if len(self.amb_done) > n0 and not self.amb_first_ok:
                self._ev.append({"k": int(k), "mech": "mav_port_hop", "kind": "endpoint_ambiguity",
                                 "rescued": bool(self.alive[k])})

    pred = pd.read_csv(R / "flow40_eval_v2/ppo_pred_hier_pooled.csv")
    keep = set(SUBSET.split(","))
    sc = pred.groupby("run_id").apply(mm.run_scenario)
    pred = pred[pred["run_id"].map(sc).isin(keep)].reset_index(drop=True)
    S, base = mm.load_effect(R / "mtd_wifi_path/effect_for_ppo.json", registered=True)
    U, gap, _ = mm.load_resources(R / "mtd_resource_costs_hop_member.json", registered=True)
    env = Instr(pred, S, base, U, gap, rediscover_s=rep["rediscover_s"])
    env.stop_rule, env.reward_kind, env.eval_reps = "first_contact", "breach", 20
    env.train_runs, env.test_runs = mm.split_runs(env.all_runs, seed=0, n_folds=5, fold=0)
    env.obs_mask, env.retries = None, 2
    tm = json.loads((R / "mtd_timing/timing_model.json").read_text())
    pl = {m: v["p"] for m, v in tm["p_learn"]["topports"].items()}
    pl.update({m: v["p"] for m, v in tm["p_learn"]["fullscan"].items()})
    moving = dict(mm.TraceEnv.ENDPOINT_MOVING)
    moving.pop("ip_shuffle")                                   # --attacker-standing member
    env.timing = {"a": tm["a"], "recon": tm["recon"], "p_learn_used": pl,
                  "recon_extra_samples": tm["recon_extra_fullscan_s"]["samples"], "moving": moving,
                  "observe_delay_s": None, "overlap_s": 3.0, "move_model": "slot"}
    mm.DECODE = "on_mass"
    env.exclude = set()
    env._masks = {"flight": env.mask(True), "ground": env.mask(False)}
    env.train_runs, env.val_runs = mm.split_runs(env.train_runs, test_frac=0.25, seed=1)
    env.runs = env.train_runs
    B = np.full(len(mm.RESOURCES), 0.5)
    env.budgets = B
    lv_s = np.array([int(np.argmin(np.abs(np.array(mm.LEVELS) - rep["baselines"]["best_feasible_static_f0.5"]["levels"][m])))
                     for m in mm.MECHS])
    seed = rep["ppo"]["0.5"]["selected_median"]["seed"]
    sd = json.loads((F0 / f"policy_f0.5_s{seed}.json").read_text())
    net = mm.Net(env.obs_dim, len(sd["vc.weight"]))
    net.load_state_dict({k: torch.tensor(v) for k, v in sd.items()})
    env.profile = "A2"
    if fidelity:
        amb = json.loads(Path(fidelity).read_text())
        env.breach_rule, env.decoy_model = "last_step", "needs_default_port"
        env.ambiguity = {"q_misid": float(amb["q_misid"]["p"]), "p_web_relearn": float(amb["p_web_relearn"]["p"])}
    pols = {"ppo": mm.net_policy(net, True), "static_all": mm.static_policy(lv_s)}
    reg = {"ppo": rep["ppo"]["0.5"]["attacker_levels"]["A2"]["ppo"],
           "static_all": rep["ppo"]["0.5"]["attacker_levels"]["A2"]["best_static"]}
    flight_cl2 = [g for g in env.all_runs if mm.run_scenario(g) in FLOWS_CL2 and g["context"].iloc[0] == "flight"]
    out = {"inputs": {"report": str(F0 / "multi_mtd_ppo_report.json"), "policy_seed": seed,
                      "static_levels": rep["baselines"]["best_feasible_static_f0.5"]["levels"],
                      "rediscover_s": rep["rediscover_s"], "timing_a": tm["a"], "retries": 2,
                      "timing_mechanisms": sorted(moving), "n_flight_runs_cl2_flows": len(flight_cl2)}}
    for nm, pol in pols.items():
        res = {}
        for tag, runs in (("registered_fold0_test", None), ("all_recorded_flight_runs_cl2_flows", flight_cl2)):
            env.eps, env._open = [], False
            ev = mm.evaluate(env, pol, runs=runs, budgets=B)
            env.flush()
            res[tag] = {"breach": ev["breach"], "n_episodes": ev["n_episodes"], "mean_intensity": ev["mean_intensity"],
                        **summarize_sim(env.eps)}
        res["registered_breach"] = reg[nm]["breach"]
        res["replay_reproduces_registered"] = abs(res["registered_fold0_test"]["breach"] - reg[nm]["breach"]) < 1e-12
        res["model"] = "corrected (SIM_FIDELITY_FIXES)" if fidelity else "registered"
        out[nm] = res
    return out


def summarize_sim(eps):
    def rate(sel, rule):
        e = [x for x in eps if sel(x)]
        if not e:
            return None
        ok = [all(x["alive"].get(k, False) for k in range(len(x["path"]))) if rule == "all"
              else x["alive"].get(len(x["path"]) - 1, False) for x in e]
        return {"n": len(e), "rate": round(float(np.mean(ok)), 3)}
    tech, kill, events = defaultdict(lambda: [0, 0]), Counter(), Counter()
    for x in eps:
        for k, t in enumerate(x["path"]):
            tech[t][0] += 1
            tech[t][1] += bool(x["alive"].get(k, False))
        for e in x["ev"]:
            events[f"{e['kind']}|{e['mech']}|{'rescued' if e['rescued'] else 'stopped'}"] += 1
            if not e["rescued"]:
                kill[f"{x['path'][e['k']]}|{e['mech']}|{e['kind']}|{x['ctx']}"] += 1
    by = {}
    for s in sorted({x["scen"] for x in eps}):
        for c in ("flight", "ground"):
            r = rate(lambda x: x["scen"] == s and x["ctx"] == c, "all")
            if r:
                by[f"{s}|{c}"] = {**r, "last_step_rule": rate(lambda x: x["scen"] == s and x["ctx"] == c, "last")["rate"],
                                  "path": ">".join(next(x["path"] for x in eps if x["scen"] == s))}
    return {"by_context": {c: {"all_steps_rule": rate(lambda x: x["ctx"] == c, "all"),
                               "last_step_rule": rate(lambda x: x["ctx"] == c, "last")} for c in ("flight", "ground")},
            "all_steps_rule": rate(lambda x: True, "all"), "last_step_rule": rate(lambda x: True, "last"),
            "per_technique_alive": {t: {"n": n, "alive": round(a / n, 3)} for t, (n, a) in sorted(tech.items())},
            "retry_events": dict(events.most_common()), "stops": dict(kill.most_common()), "by_scenario_context": by}


def main():
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    real, runs = real_analysis(root)
    res = {"exploratory": True, "note": "analysis only; registered results unchanged (closed_loop_a2_stats.json)",
           "real": real}
    if "--no-sim" not in sys.argv:
        res["sim"] = sim_analysis(root)
    if "--fidelity" in sys.argv:
        res["sim_corrected"] = sim_analysis(root, sys.argv[sys.argv.index("--fidelity") + 1])
    out.write_text(json.dumps({"summary": res, "runs": runs}, indent=1, default=str))
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
