import json, glob, collections
c = collections.Counter()
for m in glob.glob("/home/user/tifs/e2e/e2e_20261217/data/mtd_closed_loop/*_r20[0-9]/meta.json"):
    j = json.load(open(m))
    c[(j["policy"], json.dumps(j.get("on_levels")))] += 1
for k, v in c.items():
    print(v, k)
