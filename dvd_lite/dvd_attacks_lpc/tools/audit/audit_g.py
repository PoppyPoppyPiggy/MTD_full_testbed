import json, glob, re, os, collections
from scipy import stats
RUN = "/home/user/tifs/e2e/e2e_20261217"
D = RUN + "/data"
rows = []
allmeta = sorted(glob.glob(D + "/mtd_closed_loop/*/meta.json"))
print("all meta in mtd_closed_loop:", len(allmeta))
a2 = [m for m in allmeta if "_wifi_A2_r" in m]
print("A2 meta:", len(a2))
reps = collections.Counter()
for m in a2:
    j = json.load(open(m))
    rep = int(re.search(r"_r(\d+)$", j["run_id"]).group(1))
    reps["<=300" if rep <= 300 else ">300"] += 1
    if rep <= 300:
        continue
    rows.append(dict(flow=j["scenario"], seed=rep, arm=j["policy"], valid=bool(j.get("valid_run")),
                     reached=bool(j.get("objective_reached")), steps=j["steps"], ctx=j.get("context"),
                     seed_arg=j.get("seed"), stack=j.get("stack"), err=j.get("error"), aerr=j.get("attacker_error"),
                     on_levels=j.get("on_levels"), ppo=j.get("ppo_file"), cti=j.get("cti"), id=j["run_id"]))
print(reps)
dup = collections.Counter((r["flow"], r["seed"], r["arm"]) for r in rows)
print("duplicates:", [k for k, v in dup.items() if v > 1])
print("valid flags:", collections.Counter(r["valid"] for r in rows))
# objective reached recompute: last step achieved and all steps present
from collections import defaultdict
B = defaultdict(dict)
for r in rows:
    last = r["steps"][-1]
    rr = bool(last.get("achieved"))
    if rr != r["reached"]:
        print("MISMATCH reached", r["id"])
    B[(r["flow"], r["seed"])][r["arm"]] = r["reached"]
for a in ("ppo", "static_all", "threshold"):
    x = [r["reached"] for r in rows if r["arm"] == a and r["valid"]]
    print(a, sum(x), len(x))
bl = [b for b in B.values() if "ppo" in b and "static_all" in b]
n01 = sum(b["ppo"] and not b["static_all"] for b in bl); n10 = sum(b["static_all"] and not b["ppo"] for b in bl)
print("blocks", len(bl), "ppo_only", n01, "static_only", n10, "p", min(1, 2 * stats.binom.cdf(min(n01, n10), n01 + n10, 0.5)))
bt = [b for b in B.values() if "ppo" in b and "threshold" in b]
print("thr blocks", len(bt), sum(b["ppo"] and not b["threshold"] for b in bt), sum(b["threshold"] and not b["ppo"] for b in bt))
# seeds consistent with plan
plan = [l.rstrip("\n").split("\t") for l in open(RUN + "/results/closed_loop_a2/plan.tsv")][1:]
pl = {(f, int(s)) for _, f, s, _ in plan}
got = set(B)
print("plan blocks", len(pl), "missing from data", sorted(pl - got)[:10], "extra", sorted(got - pl)[:10])
# arms' config consistency
print("on_levels by arm", {a: collections.Counter(json.dumps(r["on_levels"]) for r in rows if r["arm"] == a) for a in ("static_all", "threshold")})
print("ppo files", collections.Counter(r["ppo"] for r in rows if r["arm"] == "ppo"))
print("seed arg == rep", all(r["seed_arg"] in (None, r["seed"]) for r in rows), collections.Counter(type(r["seed_arg"]).__name__ for r in rows))
print("stack", collections.Counter(r["stack"] for r in rows))
# CRN check: first attempt dur_req of step 0..n equal across arms of a block?
neq = 0; tot = 0
byb = defaultdict(list)
for r in rows: byb[(r["flow"], r["seed"])].append(r)
for k, rs in byb.items():
    sig = set()
    for r in rs:
        sig.add(tuple((s["dur_req"], s["rate"], s.get("dwell_after")) for s in r["steps"]))
    tot += 1; neq += len(sig) > 1
print("blocks where step draws differ across arms:", neq, "of", tot)
# different seeds really differ?
sigs = collections.Counter(tuple((s["dur_req"]) for s in rs[0]["steps"]) for rs in byb.values())
print("distinct draw signatures over blocks:", len(sigs), "of", len(byb))
# SC1 mission count before final step
mc = collections.Counter()
for r in rows:
    if r["flow"] == "SC1_mission_hijack":
        gt = r["steps"][-1].get("ground_truth") or {}
        mc[((gt.get("fc_before") or {}).get("mission_count"), (gt.get("fc_after") or {}).get("mission_count"), r["reached"])] += 1
print("SC1 final step mission_count before/after/reached:", mc)
# superseded
for sub in ("_superseded_testbed_fault", "_superseded_hwsim_outage"):
    print("==", sub)
    for m in sorted(glob.glob(D + "/" + sub + "/**/meta.json", recursive=True)):
        j = json.load(open(m))
        print(" ", os.path.relpath(m, D)[:110], j.get("policy"), "valid", j.get("valid_run"), "reached", j.get("objective_reached"), "nsteps", len(j.get("steps", [])), "err", str(j.get("error"))[:60])
    dirs = [p for p in glob.glob(D + "/" + sub + "/**/", recursive=True) if "_A2_r" in p and not os.path.exists(p + "meta.json")]
    print("  dirs without meta:", len(dirs))
