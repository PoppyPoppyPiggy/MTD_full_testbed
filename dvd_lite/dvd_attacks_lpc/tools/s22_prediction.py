"""§22 prediction (before any §22 run): shadow prices, use at the constant-rate optimum, and the myopic first-order
ratio per mechanism on the CTI belief of every window.  Reads the §20 main reports and hist; builds the env exactly
as multi_mtd_ppo.main does (argv of the §20 main run) and stops right after the rate wrap."""
import sys, json, math, csv
import numpy as np
sys.path[:0] = ["mtd", "."]
import rate_policy as rp
import multi_mtd_ppo as mm

R = "/home/user/tifs/e2e/e2e_20261217/results"
O = "/home/user/tifs/runs/rate/main"
argv = f"""--pred {R}/flow40_eval_v2/ppo_pred_hier_pooled.csv --effect {R}/mtd_wifi_path/effect_for_ppo_v2.json
 --resources {R}/mtd_resource_costs_hop_member.json --timing-model {R}/mtd_timing/timing_model.json
 --stop-rule first_contact --eval-context flight --train-profile A2 --action-space rate --reward R --seeds 10
 --val-frac 0.2 --iters 300 --eval-reps 20 --attacker-levels --exclude fc_stream_div --attack-surface outsider_active
 --budgets 0.5 --out /tmp/pred22_unused""".split()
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
RES = mm.RESOURCES
rep = json.load(open(O + "/multi_mtd_ppo_report.json"))
out = {"resources": RES, "scale": [float(v) for v in env.scale], "rho_max": env.rho_max,
       "g": rp.STAGE_WAIT_S, "S": rp.RESCAN_S, "delta": rp.RETRY_S}

# 1. use at the §20 optima (normalised: the budget's units) and the PPO-Lagrangian multipliers (shadow prices)
for b, seed in (("0.5", rep["ppo"]["0.5"]["selected_median"]["seed"]), ("0.25", rep["ppo"]["0.25"]["selected_median"]["seed"])):
    B = rep["baselines"]
    h = list(csv.DictReader(open(f"{O}/seeds/f{b}_s{seed}/hist_f{b}_s{seed}.csv")))
    lam = {k: float(np.mean([float(r[f"lambda_{k}"]) for r in h[-20:]])) for k in RES}
    out[f"budget_{b}"] = {
        "constant_rate_use": B[f"constant_rate_f{b}"]["constant_rate"]["resource_use"],
        "best_static_use": B[f"best_feasible_static_f{b}"]["static"]["resource_use"],
        "ppo_use": rep["ppo"][b]["selected_median"]["heldout_eval"]["resource_use"],
        "ppo_lambda_last20": lam, "myopic_mu": B[f"myopic_rate_f{b}"]["mu"]}

# 2. measured marginal use per unit move rate (normalised), per mechanism and resource
mov = [rp.MECHS[i] for i in env.mov]
env.reset(env.train_runs[0])
out["ctx_used_for_slope"] = env.ctx
out["slope_by_context"] = {}
for cx in mm.CONTEXTS:
    env.ctx = cx
    out["slope_by_context"][cx] = {rp.MECHS[i]: dict(zip(RES, [float(v) for v in env.slope(i)])) for i in env.mov}
env.ctx = out["ctx_used_for_slope"]
c ={rp.MECHS[i]: dict(zip(RES, [float(v) for v in env.slope(i)])) for i in env.mov}
out["slope_per_unit_rate"] = c
out["use_at_rho_max"] = {m: {k: v * env.rho_max for k, v in c[m].items()} for m in mov}

# 3. belief mass per mechanism per window: B_h(t) = sum over techniques t whose endpoint h moves of p_t (S+d) g_t
pred = env.pred if hasattr(env, "pred") else None
import pandas as pd
P = pd.read_csv(argv[argv.index("--pred") + 1])
pn = [col for col in P.columns if col.startswith("pn_")]
S, d, g = rp.RESCAN_S, rp.RETRY_S, rp.STAGE_WAIT_S
Bh = {m: [] for m in mov}
for _, row in P[pn].iterrows():
    for h, i in enumerate(env.mov):
        tot, tot_sat = 0.0, 0.0
        for col in pn:
            t = col[3:]
            if t in ("none", "benign") or env.endpoint(t) is None:
                continue
            if env.endpoint(t) not in env.ENDPOINT_MOVING[rp.MECHS[i]]:
                continue
            gt = g * (2.0 if t in env.exposure_techs else 1.0)
            tot += row[col] * (S + d) * gt
            tot_sat += row[col] * (S + d) * gt * math.exp(-gt * env.rho_max)
        Bh[rp.MECHS[i]].append((tot, tot_sat))
qs = [0.05, 0.25, 0.5, 0.75, 0.95]
out["benefit_slope_quantiles"] = {m: {"at_0": np.quantile([a for a, _ in v], qs).round(3).tolist(),
                                      "at_rho_max": np.quantile([s for _, s in v], qs).round(3).tolist()} for m, v in Bh.items()}


def classify(price):
    """per mechanism: fraction of windows where the myopic optimum (one mechanism alone) is off / interior / at rho_max
    for the marginal cost price_h = sum_k mu_k c_hk"""
    r = {}
    for m, v in Bh.items():
        p = price[m]
        a = np.array([x for x, _ in v]); s = np.array([y for _, y in v])
        r[m] = {"price": p, "off": float(np.mean(a <= p)), "interior": float(np.mean((a > p) & (s < p))),
                "at_rho_max": float(np.mean(s >= p)), "ratio_median": float(np.median(a) / p) if p > 0 else None}
    return r


mu_my = out["budget_0.5"]["myopic_mu"]
out["myopic_price_mu"] = classify({m: mu_my * sum(c[m].values()) for m in mov})
for b in ("0.5", "0.25"):
    lam = out[f"budget_{b}"]["ppo_lambda_last20"]
    out[f"ppo_lambda_price_{b}"] = classify({m: sum(lam[k] * c[m][k] for k in RES) for m in mov})
# cost scale k on ip_shuffle at which its median ratio (myopic mu) sits mid-band (e^{g rho_max / 2})
for m in mov:
    a = np.median([x for x, _ in Bh[m]]); p = mu_my * sum(c[m].values())
    out.setdefault("cost_scale_mid_band_myopic_mu", {})[m] = float(a / (p * math.exp(g * env.rho_max / 2))) if p > 0 else None
json.dump(out, open("/home/user/tifs/runs/rate/pred22.json", "w"), indent=1)
print(json.dumps(out, indent=1))
