"""§22 C2 post-hoc diagnostic (exploratory, labelled post hoc; does not change any registered result):
1. a finer constant-rate grid for ip_shuffle (is the registered 6-point grid too coarse near the budget cap?),
   tuned on the training runs exactly as best_constant_rate does, then evaluated on the held-out runs;
2. the selected PPO's held-out behaviour vs the CTI belief: does it change ip_shuffle's rate / src_quarantine with
   the predicted stage (a CTI policy), or hold one setting (a static / constant one)?"""
import sys, json
import numpy as np
import torch
sys.path[:0] = ["mtd", "."]
import rate_policy as rp
import multi_mtd_ppo as mm

R = "/home/user/tifs/e2e/e2e_20261217/results"
S22 = "/home/user/tifs/runs/rate/s22/C2_budget0.01"
argv = f"""--pred {R}/flow40_eval_v2/ppo_pred_hier_pooled.csv --effect {R}/mtd_wifi_path/effect_for_ppo_v2.json
 --resources {R}/mtd_resource_costs_hop_member.json --timing-model {R}/mtd_timing/timing_model.json
 --stop-rule first_contact --eval-context flight --train-profile A2 --action-space rate --reward R --seeds 10
 --val-frac 0.2 --iters 300 --eval-reps 20 --attacker-levels --exclude fc_stream_div --attack-surface outsider_active
 --budgets 0.01 --out /tmp/c2diag_unused""".split()
CAP = {}
orig = rp.RateEnv.wrap.__func__


class Stop(Exception):
    pass


def cap(cls, env, **kw):
    CAP["env"] = orig(cls, env, **kw)
    raise Stop


rp.RateEnv.wrap = classmethod(cap)
sys.argv = ["multi_mtd_ppo.py"] + argv
try:
    mm.main()
except Stop:
    pass
env = CAP["env"]
rep = json.load(open(S22 + "/multi_mtd_ppo_report.json"))
B = np.full(len(mm.RESOURCES), 0.01)
env.budgets = B
lv_s, _ = mm.best_static(env, B)
f = rp.objective(env)
ip = [rp.MECHS[i] for i in env.mov].index("ip_shuffle")
out = {"note": "post hoc diagnostic, EVAL_CRITERIA 22 C2; not a registered result", "fine_grid": []}
best = None
for r in np.round(np.linspace(0.010, 0.030, 21), 4):
    rho = [0.0] * len(env.mov); rho[ip] = float(r)
    tr = mm.evaluate(env, rp.constant_rate_policy(rho, lv_s), runs=env.train_runs, reps=4, budgets=B)
    row = {"rho_ip": float(r), "train_obj_1mR": f(tr), "train_feasible": tr["feasible_all"], "train_cc_cpu": tr["resource_use"]["cc_cpu_s"]}
    if tr["feasible_all"] and (best is None or f(tr) < best[0] - 1e-9):
        best = (f(tr), rho)
    out["fine_grid"].append(row)
    print(row, flush=True)
te = mm.evaluate(env, rp.constant_rate_policy(best[1], lv_s), budgets=B)
out["fine_grid_best"] = {"rho": best[1], "heldout_R": te["R"], "heldout_breach": te["breach"],
                         "heldout_use": te["resource_use"], "feasible_all": te["feasible_all"], "R_ep": te["R_ep"]}
sm = rep["ppo"]["0.01"]["selected_median"]
ppo_R_ep = None
# PPO held-out per-episode R from the merged report's paired comparison is not stored; recompute the greedy eval
s = sm["seed"]
ck = torch.load(f"{S22}/seeds/f0.01_s{s}/seed_f0.01_s{s}.pt", weights_only=False)
net = ck["net"]
pe = mm.evaluate(env, rp.rate_policy(net, True), budgets=B)
assert abs(pe["R"] - sm["heldout_eval"]["R"]) < 1e-9, (pe["R"], sm["heldout_eval"]["R"])
pr = mm.paired_R(pe["R_ep"], te["R_ep"], pe["run_ep"])
out["ppo_vs_fine_grid_best"] = {k: pr[k] for k in ("mean_diff", "ci95_cluster", "p_cluster")}
print("fine best", best[1], "heldout R", te["R"], "PPO R", pe["R"], "diff", pr["mean_diff"], pr["ci95_cluster"], pr["p_cluster"], flush=True)

# 2. PPO behaviour vs CTI belief on held-out runs (1 rep each)
pol = rp.rate_policy(net, True)
rows = []
for run in env.test_runs:
    env.crn = (123, mm.run_key(run), 0)
    o, done = env.reset(run), False
    while not done:
        a = pol(o, env, None)
        bel = env.next_belief(o)
        o2, _, _, done, _ = env.step(a)
        rows.append({"rho_ip": float(env.rho[env.mov[ip]]), "src_q": int(env.lv[rp.MECHS.index("src_quarantine")]),
                     "lab": str(env._lab[env.t]) if env.t < len(env._lab) else "",
                     "b_ip": sum(p for t, p in bel.items() if env.endpoint(t) is not None and
                                 env.endpoint(t) in env.ENDPOINT_MOVING["ip_shuffle"])})
        o = o2
env.crn = None
import pandas as pd
df = pd.DataFrame(rows)
df["attack"] = df.lab != "benign"
out["ppo_behaviour"] = {
    "rho_ip_by_phase": df.groupby("attack").rho_ip.describe().round(4).to_dict(),
    "src_quarantine_on_by_phase": df.groupby("attack").src_q.apply(lambda v: float((v > 0).mean())).to_dict(),
    "corr_rho_ip_b_ip": float(df[["rho_ip", "b_ip"]].corr().iloc[0, 1]) if df.rho_ip.std() > 0 else None,
    "share_rho_ip_distinct_values": int(df.rho_ip.round(4).nunique())}
print(json.dumps(out["ppo_behaviour"], indent=1, default=str))
json.dump(out, open("/home/user/tifs/runs/rate/s22/C2_posthoc_diag.json", "w"), indent=1, default=str)
