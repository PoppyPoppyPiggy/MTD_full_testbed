"""§22 (post hoc, descriptive): does the selected PPO's ip_shuffle rate follow the CTI belief?  Per condition, one
greedy rollout per held-out run (CRN rep 0): correlation of the rate with the belief mass on techniques whose
endpoint ip_shuffle moves, and the mean rate before / during the attack."""
import sys, json
import numpy as np
import pandas as pd
import torch
sys.path[:0] = ["mtd", "."]
import rate_policy as rp
import multi_mtd_ppo as mm

R = "/home/user/tifs/e2e/e2e_20261217/results"
I = "/home/user/tifs/runs/rate/s22_inputs"
RM = f"{R}/mtd_resource_costs_hop_member.json"
conds = {"S20_main": ("/home/user/tifs/runs/rate/main", 0.5, RM, []),
         "S20_event": ("/home/user/tifs/runs/rate/event", 0.5, RM, ["--decision", "event", "--confirm", "2", "--p-conf", "0.5"]),
         "C1_budget0.03": ("/home/user/tifs/runs/rate/s22/C1_budget0.03", 0.03, RM, []),
         "C2_budget0.01": ("/home/user/tifs/runs/rate/s22/C2_budget0.01", 0.01, RM, []),
         "C3_ipcpu_x2.6": ("/home/user/tifs/runs/rate/s22/C3_ipcpu_x2.6", 0.5, f"{I}/resources_ipshuffle_cpu_x2.6.json", []),
         "C4_ipcpu_x30": ("/home/user/tifs/runs/rate/s22/C4_ipcpu_x30", 0.5, f"{I}/resources_ipshuffle_cpu_x30.json", [])}
orig = rp.RateEnv.wrap.__func__


class Stop(Exception):
    pass


out = {"note": "post hoc descriptive, EVAL_CRITERIA 22"}
for name, (d, b, res, extra) in conds.items():
    argv = f"""--pred {R}/flow40_eval_v2/ppo_pred_hier_pooled.csv --effect {R}/mtd_wifi_path/effect_for_ppo_v2.json
     --resources {res} --timing-model {R}/mtd_timing/timing_model.json --stop-rule first_contact --eval-context flight
     --train-profile A2 --action-space rate --reward R --seeds 10 --val-frac 0.2 --iters 300 --eval-reps 20
     --attacker-levels --exclude fc_stream_div --attack-surface outsider_active --budgets {b} --out /tmp/corr22_unused""".split() + extra
    CAP = {}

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
    env.budgets = np.full(len(mm.RESOURCES), b)
    rep = json.load(open(d + "/multi_mtd_ppo_report.json"))
    s = rep["ppo"][str(b)]["selected_median"]["seed"]
    net = torch.load(f"{d}/seeds/f{b}_s{s}/seed_f{b}_s{s}.pt", weights_only=False)["net"]
    pol = rp.rate_policy(net, True)
    ip = env.mov[[rp.MECHS[i] for i in env.mov].index("ip_shuffle")]
    rows = []
    for run in env.test_runs:
        env.crn = (123, mm.run_key(run), 0)
        o, done = env.reset(run), False
        while not done:
            bel = env.next_belief(o)
            a = pol(o, env, None)
            o2, _, _, done, _ = env.step(a)
            rows.append({"rho": float(env.rho[ip]), "attack": str(env._lab[min(env.t, len(env._lab) - 1)]) != "benign",
                         "b": sum(p for t, p in bel.items() if env.endpoint(t) is not None and
                                  env.endpoint(t) in env.ENDPOINT_MOVING["ip_shuffle"])})
            o = o2
    env.crn = None
    df = pd.DataFrame(rows)
    r = {"seed": s, "n_windows": len(df), "rho_mean_pre_attack": float(df[~df.attack].rho.mean()),
         "rho_mean_attack": float(df[df.attack].rho.mean()), "rho_sd": float(df.rho.std()),
         "corr_rho_belief": float(df[["rho", "b"]].corr().iloc[0, 1]) if df.rho.std() > 1e-12 else None}
    out[name] = r
    print(name, r, flush=True)
json.dump(out, open("/home/user/tifs/runs/rate/s22/ppo_cti_correlation.json", "w"), indent=1)
