import json
RUN = "/home/user/tifs/e2e/e2e_20261217"
e = json.load(open(RUN + "/results/mtd_wifi_path/effect_for_ppo.json"))
for r in e["rows"]:
    if r["tech"] == "link_flood":
        print(r["mech"], r.get("rep"), r.get("achieved"), r.get("gcs_link"), r.get("status"))
import glob
fl = json.load(open("/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc/docs/flow_subset.json"))
print(json.dumps(fl)[:1500])
