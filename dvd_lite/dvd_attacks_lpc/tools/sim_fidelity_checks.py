#!/usr/bin/env python3
"""
Checks 1-3 of docs/SIM_FIDELITY_FIXES.md §4 for the corrected simulator (replay of the saved fold-0 policies only:
no training, no testbed run).  EXPLORATORY: the registered closed-loop result (closed_loop_a2_stats.json) is unchanged.

  1 in-sample      ambiguity parameters fitted on all closed-loop-2 runs, prediction on the same runs
  2 leave-one-flow-out   for each of the 6 flows: refit without it (fit_endpoint_ambiguity.py --leave-out), predict it
  3 sensitivity    q_misid at 0 (an attacker that resolves the ambiguity), Wilson lower, point, Wilson upper

Prediction = breach under the testbed's last-step rule on all recorded flight runs of the closed-loop-2 flows
(the campaign's condition); compared with the testbed rate (Wilson 95 %) per arm and per flow.

usage: sim_fidelity_checks.py RUN_ROOT OUT_DIR [--cell MEASURED.json]   (reads OUT_DIR/gap.json, tools/sim_real_gap_a2.py)

--cell: EVAL_CRITERIA §13 out-of-sample check.  The effect-matrix cells measured by mtd_internal/measure_flight_cell.py
replace the same (mechanism, level, technique) cells of effect_for_ppo.json (stop = 1 - p(level) / p(none), both from
that measurement's valid cells); every other cell is unchanged.  The closed-loop runs are not used for these cells.
"""
import copy
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "mtd"))
sys.path.insert(0, str(HERE.parent))
import sim_real_gap_a2 as gap  # noqa: E402

CELL_OVERRIDE = {}


def measured_cells(path):
    """{(mech, level, tech): stop probability} and the per-condition counts, from the final valid rows"""
    d = json.loads(Path(path).read_text())
    rows = [r for r in d["rows"] if r.get("valid") and r.get("achieved") is not None]
    cnt = {}
    for r in rows:
        k, n = cnt.get(r["cond"], (0, 0))
        cnt[r["cond"]] = (k + int(bool(r["achieved"])), n + 1)
    tech = rows[0]["tech"]
    k0, n0 = cnt["none"]
    p0 = k0 / n0
    cells = {}
    for c, (k, n) in cnt.items():
        if c == "none":
            continue
        name, _, lvl = c.partition("@")
        cells[(name, float(lvl), tech)] = max(0.0, min(1.0, 1 - (k / n) / p0)) if p0 > 0 else 0.0
    return cells, {c: {"k": k, "n": n, "rate": round(k / n, 3), "wilson": wilson(k, n)} for c, (k, n) in cnt.items()}


def _patch_effect():
    import multi_mtd_ppo as mm
    orig = mm.load_effect

    def load_effect(path, **kw):
        S, base = orig(path, **kw)
        if CELL_OVERRIDE:
            S = dict(S)
            S.update(CELL_OVERRIDE)
        return S, base
    if not getattr(mm.load_effect, "_cell_patched", False):
        load_effect._cell_patched = True
        load_effect._orig = orig
        mm.load_effect = load_effect
    return orig

ARMS = ("ppo", "static_all")
KEY = "all_recorded_flight_runs_cl2_flows"


def wilson(k, n, z=1.96):
    p, d = k / n, 1 + z * z / n
    c, h = (p + z * z / (2 * n)) / d, z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [round(c - h, 3), round(c + h, 3)]


def predict(root, amb_path):
    out = gap.sim_analysis(root, amb_path)
    res = {}
    for a in ARMS:
        s = out[a][KEY]
        res[a] = {"breach": round(s["breach"], 4),
                  "per_flow": {k.split("|")[0]: v["last_step_rule"] for k, v in s["by_scenario_context"].items()
                               if k.endswith("|flight")}}
    return res


def main():
    root, od = Path(sys.argv[1]), Path(sys.argv[2])
    cell_info = None
    if "--cell" in sys.argv:
        orig = _patch_effect()
        cells, counts = measured_cells(sys.argv[sys.argv.index("--cell") + 1])
        S0, _ = orig(root / "results/mtd_wifi_path/effect_for_ppo.json", registered=True)
        cell_info = {"source": sys.argv[sys.argv.index("--cell") + 1], "measured": counts,
                     "replaced": {"|".join(map(str, k)): {"old": S0.get(k), "old_fallback_level_1": S0.get((k[0], 1.0, k[2])),
                                                           "new": round(v, 4)} for k, v in cells.items()}}
        CELL_OVERRIDE.update(cells)
        print("cells replaced", json.dumps(cell_info["replaced"]), flush=True)
    g = json.loads((od / "gap.json").read_text())
    real = g["summary"]["real"]
    flows = sorted(real["ppo"]["per_flow"])
    obs = {a: {"rate": real[a]["reached_last_step_rule"]["rate"], "wilson": real[a]["reached_last_step_rule"]["wilson"],
               "per_flow": {f: {"k": v["last_step"], "n": v["n"], "rate": round(v["last_step"] / v["n"], 3),
                                "wilson": wilson(v["last_step"], v["n"])} for f, v in real[a]["per_flow"].items()}}
           for a in ARMS}
    reg = gap.sim_analysis(root, None)
    registered = {a: {"breach_all_steps_rule": round(reg[a][KEY]["breach"], 4),
                      "last_step_rule": reg[a][KEY]["last_step_rule"]} for a in ARMS}
    fit = od / "amb.json"
    subprocess.run([sys.executable, str(HERE / "fit_endpoint_ambiguity.py"), str(od / "gap.json"), str(fit)],
                   check=True, capture_output=True)
    amb = json.loads(fit.read_text())
    insample = predict(root, fit)
    lofo = {}
    for f in flows:
        p = od / f"amb_leaveout_{f}.json"
        subprocess.run([sys.executable, str(HERE / "fit_endpoint_ambiguity.py"), str(od / "gap.json"), str(p),
                        "--leave-out", f], check=True, capture_output=True)
        a_lo = json.loads(p.read_text())
        pr = predict(root, p)
        lofo[f] = {"q_misid": a_lo["q_misid"], "p_web_relearn": a_lo["p_web_relearn"],
                   **{a: {"predicted": pr[a]["per_flow"].get(f), "observed": obs[a]["per_flow"][f]} for a in ARMS}}
        print("leave out", f, {a: (lofo[f][a]["predicted"], lofo[f][a]["observed"]["rate"]) for a in ARMS}, flush=True)
    sens = {}
    lo, hi = amb["q_misid"]["wilson95"]
    for tag, q in (("q0_resolving_attacker", 0.0), ("q_wilson_low", lo), ("q_point", amb["q_misid"]["p"]),
                   ("q_wilson_high", hi)):
        a2 = copy.deepcopy(amb)
        a2["q_misid"]["p"] = q
        p = od / f"amb_{tag}.json"
        p.write_text(json.dumps(a2, indent=1))
        pr = predict(root, p)
        sens[tag] = {"q_misid": q, **{a: pr[a]["breach"] for a in ARMS},
                     "ppo_minus_static": round(pr["ppo"]["breach"] - pr["static_all"]["breach"], 4)}
        print("sensitivity", tag, sens[tag], flush=True)
    covered = {a: {f: (obs[a]["per_flow"][f]["wilson"][0] <= (lofo[f][a]["predicted"] or -1) <= obs[a]["per_flow"][f]["wilson"][1])
                   for f in flows} for a in ARMS}
    res = {"exploratory": True,
           "note": "replay of the saved fold-0 policies (seed of the registered selection) on the corrected simulator; "
                   "no training, no testbed run; registered results unchanged",
           "prediction_unit": "breach, last-step rule, all recorded flight runs of the 6 closed-loop-2 flows",
           "observed_testbed": obs, "registered_simulator": registered, "fitted_parameters": amb,
           "in_sample": insample, "leave_one_flow_out": lofo,
           "leave_one_flow_out_inside_observed_wilson": {a: f"{sum(covered[a].values())}/{len(flows)}" for a in ARMS},
           "sensitivity_q_misid": sens,
           "in_sample_inside_observed_wilson": {a: obs[a]["wilson"][0] <= insample[a]["breach"] <= obs[a]["wilson"][1]
                                                for a in ARMS},
           "in_sample_ppo_minus_static": round(insample["ppo"]["breach"] - insample["static_all"]["breach"], 4)}
    if cell_info:
        res["measured_cell_override"] = cell_info
    (od / "sim_fidelity_checks.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: res[k] for k in ("in_sample", "leave_one_flow_out_inside_observed_wilson",
                                          "sensitivity_q_misid")}, indent=1))


if __name__ == "__main__":
    main()
