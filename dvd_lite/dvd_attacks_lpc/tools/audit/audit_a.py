import json, glob, re, os, collections
from scipy import stats
RUN = "/home/user/tifs/e2e/e2e_20261217"
e = json.load(open(RUN + "/results/mtd_wifi_path/effect_for_ppo.json"))
print("TOP KEYS", list(e.keys()))
for k, v in e.items():
    if k in ("provenance", "merged_from"):
        continue
    if isinstance(v, list):
        print(k, "list", len(v), json.dumps(v[:2], default=str)[:800])
    elif isinstance(v, dict):
        print(k, "dict", len(v), json.dumps(dict(list(v.items())[:4]), default=str)[:1500])
    else:
        print(k, v)
