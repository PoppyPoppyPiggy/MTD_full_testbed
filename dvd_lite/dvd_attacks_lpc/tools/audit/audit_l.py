import pandas as pd, numpy as np
p = "/home/user/tifs/e2e/e2e_20261217/results/flow40_eval_v2/ppo_pred_hier_pooled.csv"
d = pd.read_csv(p)
print("runs", d.run_id.nunique(), "scenarios", d.scenario.nunique())
a = d[d.label != "benign"]
print("tech acc (attack windows):", round((a.pred_tech == a.label).mean(), 4), "n", len(a))
print("tech acc (all windows):", round((d.pred_tech == d.label).mean(), 4))
fin = a.sort_values("w").groupby("run_id").tail(1)
print("final-window scenario acc:", round((fin.pred_scenario == fin.scenario).mean(), 4), "n", len(fin))
print("window scenario acc (attack):", round((a.pred_scenario == a.scenario).mean(), 4))
pt = [c for c in d.columns if c.startswith("pt_")]
P = a[pt].to_numpy(float); conf = P.max(1); pred = np.array([c[3:] for c in pt])[P.argmax(1)]
corr = (pred == a.label.to_numpy())
bins = np.linspace(0, 1, 16); idx = np.clip(np.digitize(conf, bins) - 1, 0, 14)
ece = sum(abs(corr[idx == b].mean() - conf[idx == b].mean()) * (idx == b).mean() for b in range(15) if (idx == b).any())
print("tech ECE (attack windows, 15 bins):", round(ece, 4))
ps = [c for c in d.columns if c.startswith("ps_")]
print("n scenario classes in ps_:", len(ps))
