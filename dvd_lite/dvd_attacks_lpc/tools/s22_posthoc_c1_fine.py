"""§22 post hoc: fine constant ip_shuffle grid for C1 (budget 0.03), tuned on training runs, vs the selected PPO."""
import sys, json
import numpy as np
import torch
sys.path[:0] = ["mtd", "."]
import rate_policy as rp
import multi_mtd_ppo as mm

R = "/home/user/tifs/e2e/e2e_20261217/results"
S22 = "/home/user/tifs/runs/rate/s22/C1_budget0.03"
b = 0.03
argv = f"""--pred {R}/flow40_eval_v2/ppo_pred_hier_pooled.csv --effect {R}/mtd_wifi_path/effect_for_ppo_v2.json
 --resources {R}/mtd_resource_costs_hop_member.json --timing-model {R}/mtd_timing/timing_model.json
 --stop-rule first_contact --eval-context flight --train-profile A2 --action-space rate --reward R --seeds 10
 --val-frac 0.2 --iters 300 --eval-reps 20 --attacker-levels --exclude fc_stream_div --attack-surface outsider_active
 --budgets {b} --out /tmp/c1fine_unused""".split()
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
B = np.full(len(mm.RESOURCES), b)
env.budgets = B
lv_s, _ = mm.best_static(env, B)
f = rp.objective(env)
ip = [rp.MECHS[i] for i in env.mov].index("ip_shuffle")
grid, best = [], None
for r in np.round(np.arange(0.020, 0.0501, 0.002), 4):
    rho = [0.0] * len(env.mov); rho[ip] = float(r)
    tr = mm.evaluate(env, rp.constant_rate_policy(rho, lv_s), runs=env.train_runs, reps=4, budgets=B)
    grid.append({"rho_ip": float(r), "train_obj_1mR": f(tr), "train_feasible": tr["feasible_all"], "cc_cpu": tr["resource_use"]["cc_cpu_s"]})
    if tr["feasible_all"] and (best is None or f(tr) < best[0] - 1e-9):
        best = (f(tr), rho)
te = mm.evaluate(env, rp.constant_rate_policy(best[1], lv_s), budgets=B)
s = rep["ppo"][str(b)]["selected_median"]["seed"]
net = torch.load(f"{S22}/seeds/f{b}_s{s}/seed_f{b}_s{s}.pt", weights_only=False)["net"]
pe = mm.evaluate(env, rp.rate_policy(net, True), budgets=B)
pr = mm.paired_R(pe["R_ep"], te["R_ep"], pe["run_ep"])
out = {"note": "post hoc, EVAL_CRITERIA 22 C1; not a registered result", "grid": grid, "best_rho": best[1],
       "heldout_R": te["R"], "heldout_breach": te["breach"], "ppo_R": pe["R"],
       "ppo_minus_fine": {k: pr[k] for k in ("mean_diff", "ci95_cluster", "p_cluster")}}
print(json.dumps({k: v for k, v in out.items() if k != "grid"}, indent=1))
json.dump(out, open(S22 + "/../C1_posthoc_fine_grid.json", "w"), indent=1)
