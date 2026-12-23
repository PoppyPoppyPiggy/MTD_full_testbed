import json
RUN = "/home/user/tifs/e2e/e2e_20261217"
e = json.load(open(RUN + "/results/mtd_wifi_path/effect_for_ppo.json"))
for r in e["rows"]:
    if r["tech"] == "waypoint_inject":
        gt = r.get("ground_truth") or {}
        print(r["mech"], r.get("rep"), r.get("status"), "ach=", r.get("achieved"), "el=", r.get("elapsed_s"),
              "log=", json.dumps(r.get("attacker_log"))[:160], "gt=", json.dumps(gt)[:300], "src", r.get("source"))
print()
for r in e["rows"]:
    if r["tech"] == "flight_termination":
        print(r["mech"], r.get("rep"), r.get("context"), r.get("status"), r.get("achieved"), json.dumps(r.get("attacker_log"))[:120])
