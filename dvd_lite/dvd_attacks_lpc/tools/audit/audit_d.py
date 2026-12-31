import json
RUN = "/home/user/tifs/e2e/e2e_20261217"
e = json.load(open(RUN + "/results/mtd_wifi_path/effect_for_ppo.json"))
for r in e["rows"]:
    if r["tech"] in ("mode_inject",):
        gt = r.get("ground_truth") or {}
        print(r["mech"], r.get("rep"), r.get("status"), r.get("achieved"), json.dumps(r.get("attacker_log"))[:110], json.dumps(gt)[:220])
# order of cells within a pass (rows order) for rep 1
print([ (r["mech"], r["tech"]) for r in e["rows"] if r.get("rep") == 1][:40])
w = [r for r in e["rows"] if r.get("source") == "wired_flight_fallback"]
print(json.dumps({k: v for k, v in w[0].items() if k not in ("attacker_log",)}, default=str)[:1500])
