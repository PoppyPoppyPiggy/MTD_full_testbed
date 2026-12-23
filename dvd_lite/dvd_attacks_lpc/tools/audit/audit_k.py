import json, collections
P = "/home/user/tifs/e2e/e2e_20261217/results/ppo/main/member/cti/p0/b0.5/f0/multi_mtd_ppo_report.json"
j = json.load(open(P))
m = j["measured"]
print(list(m.keys()))
for k, v in m.items():
    if k != "resource_use_per_level":
        print(k, json.dumps(v, default=str)[:1500])
print(list(m["resource_use_per_level"].keys()))
fl, gr = m["resource_use_per_level"]["flight"], m["resource_use_per_level"].get("ground", {})
same = sum(fl[a][l] == gr.get(a, {}).get(l) for a in fl for l in fl[a] if l != "0.0")
print("flight==ground cells:", same, "of", sum(1 for a in fl for l in fl[a] if l != "0.0"))
rc = json.load(open("/home/user/tifs/e2e/e2e_20261217/results/mtd_resource_costs.json"))
print(collections.Counter((r.get("context"), r.get("mech")) for r in rc["rows"]))
