import pandas as pd, numpy as np
d = pd.read_csv("/home/user/tifs/e2e/e2e_20261217/results/flow40_eval_v2/ppo_pred_hier_pooled.csv")
a = d[d.label != "benign"]
ps = [c for c in d.columns if c.startswith("ps_")]
def ece(df):
    P = df[ps].to_numpy(float); P = P / P.sum(1, keepdims=True)
    conf = P.max(1); pred = np.array([c[3:] for c in ps])[P.argmax(1)]
    corr = pred == df.scenario.to_numpy()
    bins = np.linspace(0, 1, 16); idx = np.clip(np.digitize(conf, bins) - 1, 0, 14)
    return sum(abs(corr[idx == b].mean() - conf[idx == b].mean()) * (idx == b).mean() for b in range(15) if (idx == b).any()), corr.mean()
fin = a.sort_values("w").groupby("run_id").tail(1)
print("flow ECE all attack windows / acc:", [round(x, 4) for x in ece(a)])
print("flow ECE final windows / acc:", [round(x, 4) for x in ece(fin)])
print("p_scenario equals max ps?", np.allclose(a.p_scenario, a[ps].max(1), atol=1e-6))
