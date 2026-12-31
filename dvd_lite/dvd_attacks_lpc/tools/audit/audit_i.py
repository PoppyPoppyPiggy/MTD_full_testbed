import json
j = json.load(open("/home/user/tifs/e2e/e2e_20261217/results/flow40_eval_v2/report.json"))
for m in ("tcn_hier", "gru_hier"):
    print(m, "pos_acc", json.dumps(j[m]["pos_acc"])[:300], "early", json.dumps(j[m]["early"])[:300])
