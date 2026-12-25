#!/usr/bin/env python3
"""§34 read-out (EVAL_CRITERIA §34): per seed of D1 (constant start) and D2 (registered start), held-out by type,
training curves by type, multipliers, and the reward / cost parts of the mover gradient on member samples.
usage: s34_summary.py BASE (runs/s35/s34) [--json OUT]"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

B = Path(sys.argv[1])
CODE = "/home/user/tifs/wt_d35/dvd_lite/dvd_attacks_lpc"           # the trainer that wrote the seed files
sys.path[:0] = [CODE + "/mtd", CODE]
import torch  # noqa: E402
import rate_policy  # noqa: E402,F401  (unpickling the saved RateNet)
MOV = ["ip_shuffle", "mav_port_hop", "web_port_hop"]
RES = ["cc_cpu_s", "c2_bytes_s", "legit_unavail", "fc_param_writes_per_min"]
out = {}
for arm in ("d2", "d1"):
    for sd in sorted((B / arm).glob("seed*")):
        s = int(sd.name[4:])
        d = pd.read_csv(sd / f"diag_f0.5_s{s}.csv")
        rep = torch.load(sd / f"seed_f0.5_s{s}.pt", weights_only=False)["ev"]
        g = rep["greedy"]
        r = {"heldout_greedy": {"R": g.get("R"), "breach": g.get("breach"),
                                "by_type": {k: {"breach": round(v["breach"], 4), "R": round(v["R"], 4)}
                                            for k, v in (g.get("by_type") or {}).items()}}}
        if "init_greedy" in rep:
            r["init_greedy"] = {k: rep["init_greedy"].get(k) for k in ("R", "breach")}
        n = len(d)
        first, last = d.iloc[:50], d.iloc[-50:]
        mem = "member_active"
        r["member_share"] = float((d[f"{mem}_eps"] / d["eps"]).mean())
        for t in ("member_active", "outsider_active"):
            w = d[f"{t}_eps"]
            r[f"{t}_breach_first50"] = float((d[f"{t}_breach"] * w).iloc[:50].sum() / w.iloc[:50].sum())
            r[f"{t}_breach_last50"] = float((d[f"{t}_breach"] * w).iloc[-50:].sum() / w.iloc[-50:].sum())
        r["lambda_last50"] = {k: round(float(last[f"lambda_{k}"].mean()), 4) for k in RES}
        x = np.arange(100)
        r["lambda_slope_last100"] = {k: float(np.polyfit(x, d[f"lambda_{k}"].iloc[-100:].to_numpy(), 1)[0])
                                     for k in RES}
        r["member_z_first50"] = {m: round(float(first[f"{mem}_z_{m}"].mean()), 4) for m in MOV}
        r["member_z_last50"] = {m: round(float(last[f"{mem}_z_{m}"].mean()), 4) for m in MOV}
        r["member_A"] = {"reward_mean": float(d[f"{mem}_A_r"].mean()), "cost_mean": float(d[f"{mem}_A_c"].mean())}
        r["member_grad_mover"] = {m: {"reward_mean": float(d[f"{mem}_gr_{m}"].mean()),
                                      "cost_mean": float(d[f"{mem}_gc_{m}"].mean()),
                                      "reward_absmean": float(d[f"{mem}_gr_{m}"].abs().mean()),
                                      "cost_absmean": float(d[f"{mem}_gc_{m}"].abs().mean()),
                                      "reward_pos_share": float((d[f"{mem}_gr_{m}"] > 0).mean())} for m in MOV}
        out[f"{arm}_s{s}"] = r
txt = json.dumps(out, indent=1)
print(txt)
if "--json" in sys.argv:
    Path(sys.argv[sys.argv.index("--json") + 1]).write_text(txt)
