"""§22 C2 post-hoc diagnostic, part 2 (coordinator checks a, b; post hoc, not a registered result):
(a) joint constant (ip_shuffle rate x src_quarantine level) tuned on the training runs only; PPO's mean rates held
    constant; (b) every seed's held-out R and budget use."""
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
d1 = json.load(open("/home/user/tifs/runs/rate/s22/C2_posthoc_diag.json"))
print("part1 behaviour", json.dumps(d1["ppo_behaviour"], default=str))
rep = json.load(open(S22 + "/multi_mtd_ppo_report.json"))
B = np.full(len(mm.RESOURCES), 0.01)
env.budgets = B
lv_s, _ = mm.best_static(env, B)
lv_s = np.array(lv_s)
f = rp.objective(env)
ip = [rp.MECHS[i] for i in env.mov].index("ip_shuffle")
sq = rp.MECHS.index("src_quarantine")
out = {"note": "post hoc diagnostic part 2, EVAL_CRITERIA 22 C2; not a registered result", "best_static_levels": lv_s.tolist(),
       "joint_grid": []}
best = None
for j in range(mm.L):
    for r in np.round(np.arange(0.018, 0.0285, 0.001), 4):
        lv = lv_s.copy(); lv[sq] = j
        rho = [0.0] * len(env.mov); rho[ip] = float(r)
        tr = mm.evaluate(env, rp.constant_rate_policy(rho, lv), runs=env.train_runs, reps=4, budgets=B)
        row = {"src_q_level": float(mm.LEVELS[j]), "rho_ip": float(r), "train_obj_1mR": f(tr), "train_feasible": tr["feasible_all"]}
        out["joint_grid"].append(row)
        if tr["feasible_all"] and (best is None or f(tr) < best[0] - 1e-9):
            best = (f(tr), rho, lv.copy())
print("joint best", best[1], "src_q level", mm.LEVELS[best[2][sq]], flush=True)
te = mm.evaluate(env, rp.constant_rate_policy(best[1], best[2]), budgets=B)
s = rep["ppo"]["0.01"]["selected_median"]["seed"]
net = torch.load(f"{S22}/seeds/f0.01_s{s}/seed_f0.01_s{s}.pt", weights_only=False)["net"]
pe = mm.evaluate(env, rp.rate_policy(net, True), budgets=B)
pr = mm.paired_R(pe["R_ep"], te["R_ep"], pe["run_ep"])
out["joint_best"] = {"rho": best[1], "src_q_level": float(mm.LEVELS[best[2][sq]]), "heldout_R": te["R"],
                     "heldout_breach": te["breach"], "heldout_use": te["resource_use"], "feasible_all": te["feasible_all"],
                     "ppo_minus_joint": {k: pr[k] for k in ("mean_diff", "ci95_cluster", "p_cluster")}}
print("joint heldout R", te["R"], "PPO", pe["R"], "diff", pr["mean_diff"], pr["ci95_cluster"], flush=True)

# PPO's mean rates held constant: mean ip_shuffle rate on the held-out runs (part 1 rollout), src_quarantine at each level
m_ip = float(d1["ppo_behaviour"]["rho_ip_mean_all"]) if "rho_ip_mean_all" in d1["ppo_behaviour"] else None
if m_ip is None:
    rows = []
    pol = rp.rate_policy(net, True)
    for run in env.test_runs:
        env.crn = (123, mm.run_key(run), 0)
        o, done = env.reset(run), False
        while not done:
            o, _, _, done, _ = env.step(pol(o, env, None))
            rows.append((float(env.rho[env.mov[ip]]), int(env.lv[sq])))
    env.crn = None
    a = np.array(rows)
    m_ip = float(a[:, 0].mean())
    out["ppo_mean_rho_ip"] = m_ip
    out["ppo_src_q_level_share"] = {float(mm.LEVELS[j]): float((a[:, 1] == j).mean()) for j in range(mm.L)}
out["ppo_mean_held_constant"] = []
for j in range(mm.L):
    lv = lv_s.copy(); lv[sq] = j
    rho = [0.0] * len(env.mov); rho[ip] = m_ip
    ev = mm.evaluate(env, rp.constant_rate_policy(rho, lv), budgets=B)
    p2 = mm.paired_R(pe["R_ep"], ev["R_ep"], pe["run_ep"])
    out["ppo_mean_held_constant"].append({"rho_ip": m_ip, "src_q_level": float(mm.LEVELS[j]), "heldout_R": ev["R"],
                                          "feasible_all": ev["feasible_all"], "cc_cpu": ev["resource_use"]["cc_cpu_s"],
                                          "ppo_minus": {k: p2[k] for k in ("mean_diff", "ci95_cluster", "p_cluster")}})
    print(out["ppo_mean_held_constant"][-1], flush=True)

# (b) seeds
P = rep["ppo"]["0.01"]
out["seeds"] = []
for k, sd in enumerate(P["seeds"]):
    out["seeds"].append({"seed": k, "val_feasible": sd["val_greedy"]["feasible_all"], "val_R": sd["val_greedy"]["R"],
                         "val_cc_cpu": sd["val_greedy"]["resource_use"]["cc_cpu_s"],
                         "test_R_greedy": sd["greedy"]["R"], "test_feasible": sd["greedy"]["feasible_all"],
                         "test_cc_cpu": sd["greedy"]["resource_use"]["cc_cpu_s"],
                         "test_legit": sd["greedy"]["resource_use"]["legit_unavail"]})
    print(out["seeds"][-1], flush=True)
json.dump(out, open("/home/user/tifs/runs/rate/s22/C2_posthoc_diag2.json", "w"), indent=1, default=str)
