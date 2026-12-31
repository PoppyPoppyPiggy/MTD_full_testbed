import json
def walk(o, p=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from walk(v, p + "/" + str(k))
    elif isinstance(o, list):
        for i, v in enumerate(o[:50]):
            yield from walk(v, p + "[%d]" % i)
    elif isinstance(o, (int, float)) and not isinstance(o, bool):
        yield p, o
for f in ["/home/user/tifs/results/flow40_eval_v2/report.json", "/home/user/tifs/e2e/e2e_20261217/results/flow40_eval_v2/report.json",
          "/home/user/tifs/results/flow40_eval_real_cal/flow40_report.json"]:
    try:
        j = json.load(open(f))
    except Exception as e:
        print(f, e); continue
    print("==", f, list(j)[:10] if isinstance(j, dict) else type(j))
    for p, v in walk(j):
        if 0.9185 <= v < 0.9195 or (0.9815 <= v < 0.9827 and "tech" in p.lower()):
            print("  ", p, v)
j = json.load(open("/home/user/tifs/e2e/e2e_20261217/results/flow40_eval_v2/report.json"))
th = j.get("tcn_hier") or j.get("models", {}).get("tcn_hier")
print(json.dumps(th, default=str)[:2500] if th else list(j)[:20])
