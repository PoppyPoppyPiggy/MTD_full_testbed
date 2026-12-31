import json, glob, numpy as np
P = "/home/user/tifs/e2e/e2e_20261217/results/ppo/main/member"
for lv in ("A1", "A2", "A3"):
    acc = {}
    for arm in ("cti", "nocti"):
        for f in sorted(glob.glob(f"{P}/{arm}/p0/b0.5/f*/multi_mtd_ppo_report.json")):
            j = json.load(open(f)); d = j["ppo"]["0.5"]
            if not d.get("selected_median"):
                continue
            pols = d["attacker_levels"][lv]
            names = [("ppo_" + arm, "ppo")] + ([("no_mtd", "no_mtd"), ("best_static", "best_static"), ("best_threshold", "best_threshold")] if arm == "cti" else [])
            for nm, k in names:
                if k in pols:
                    acc.setdefault(nm, []).extend(pols[k]["breach_ep"])
    print(lv, {k: (round(float(np.mean(v)), 3), len(v)) for k, v in acc.items()})
# what does the report say about the effect file and context
j = json.load(open(f"{P}/cti/p0/b0.5/f0/multi_mtd_ppo_report.json"))
print([k for k in j.keys()][:40])
for k in ("args", "inputs", "effect", "effect_file", "measured_in", "effect_rows"):
    if k in j:
        print(k, json.dumps(j[k], default=str)[:1200])
