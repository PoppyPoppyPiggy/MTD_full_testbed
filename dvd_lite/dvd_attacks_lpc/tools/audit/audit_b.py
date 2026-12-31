import json, collections, sys, re
sys.path.insert(0, "/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc")
RUN = "/home/user/tifs/e2e/e2e_20261217"
e = json.load(open(RUN + "/results/mtd_wifi_path/effect_for_ppo.json"))
rows = e["rows"]
print("fallback", e["fallback"])
NET_BLOCK = re.compile(r"Connection refused|No route to host|Network is unreachable|Errno 11[013]\b|\(11[013],|"
                       r"\(101,|Connection timed out", re.I)
def use(r):
    if r.get("superseded") or r.get("achieved") is None:
        return "drop"
    st = r.get("status", "ok")
    if st in ("ok", "attack_timeout"):
        return "use"
    if st == "tool_error" and r.get("mech") != "none":
        lg = r.get("attacker_log") if isinstance(r.get("attacker_log"), dict) else {}
        if NET_BLOCK.search(str(lg.get("error", ""))) or NET_BLOCK.search(str(r.get("err") or "")):
            return "blocked"
    return "drop"
src = collections.Counter(r.get("source", "wifi") for r in rows)
print("sources", src)
print("context keys", collections.Counter(str(r.get("context")) for r in rows))
print("status", collections.Counter((r.get("source","wifi"), r.get("status")) for r in rows))
print("use", collections.Counter((r.get("source","wifi"), use(r)) for r in rows))
cells = collections.defaultdict(list)
for r in rows:
    cells[(r["mech"], r["tech"])].append(r)
reps = collections.Counter(len(v) for v in cells.values())
print("n cells", len(cells), "rows per cell distribution", reps)
used = collections.Counter(sum(use(r) != "drop" for r in v) for v in cells.values())
print("usable rows per cell", used)
# cells whose result depends on the blocked rule
print("\ncells with blocked rows (mech, tech): n_use/n_blocked/n_drop, achieved among use, blocked errors")
for k, v in sorted(cells.items()):
    u = [use(r) for r in v]
    if "blocked" in u or "drop" in u:
        errs = [str((r.get("attacker_log") or {}).get("error", r.get("err")))[:70] for r in v if use(r) != "use"]
        print(k, u.count("use"), u.count("blocked"), u.count("drop"), [bool(r["achieved"]) for r in v if use(r) == "use"], errs)
# none baseline per tech
print("\nnone baseline")
for k, v in sorted(cells.items()):
    if k[0] == "none":
        print(k, [(use(r), r.get("achieved")) for r in v])
# effect S as in load_effect
import numpy as np
base = collections.defaultdict(list)
for r in rows:
    if use(r) != "drop" and r["mech"] == "none":
        base[r["tech"]].append(float(r["achieved"]))
print("\nS (stop prob) per cell, n")
for k, v in sorted(cells.items()):
    if k[0] == "none":
        continue
    a = [0.0 if use(r) == "blocked" else float(r["achieved"]) for r in v if use(r) != "drop"]
    b = np.mean(base[k[1]]) if base[k[1]] else np.nan
    S = float(np.clip(1 - np.mean(a) / b, 0, 1)) if a and b > 0 else None
    print(k, "n=%d" % len(a), "S=%s" % (None if S is None else round(S, 2)), "src=%s" % v[0].get("source", "wifi"),
          "gcs_ctx=%s" % v[0].get("context"))
