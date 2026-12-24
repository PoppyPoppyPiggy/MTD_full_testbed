"""Read-only replay: what if the waypoint_inject cells that only failed because the mission was already the
injected one (mission_count 3 -> 3) were 0 instead of 1?  Writes nothing outside stdout."""
import json, sys, time
from pathlib import Path
LPC = Path("/home/user/tifs/wt_flow39/dvd_lite/dvd_attacks_lpc")
sys.path[:0] = [str(LPC / "tools"), str(LPC / "mtd"), str(LPC)]
import sim_real_gap_a2 as gap
import multi_mtd_ppo as mm
ROOT = Path("/home/user/tifs/e2e/e2e_20261217")
orig = mm.load_effect
ART = ("rate_limit", "src_quarantine", "mav_decoy", "ip_shuffle", "wifi_chan_hop")
def patched(path, **kw):
    S, base = orig(path, **kw)
    S = dict(S)
    for m in ART:
        S[(m, 1.0, "waypoint_inject")] = 0.0
    return S, base
mode = sys.argv[1]
if mode == "patched":
    mm.load_effect = patched
fid = ROOT / "results/sim_fidelity/amb.json" if sys.argv[2] == "corrected" else None
t = time.time()
out = gap.sim_analysis(ROOT, fid)
for a in ("ppo", "static_all"):
    s = out[a]["all_recorded_flight_runs_cl2_flows"]
    r = out[a]["registered_fold0_test"]
    sc1 = {k: v for k, v in s["by_scenario_context"].items() if k.startswith("SC1")}
    print(mode, sys.argv[2], a, "fold0_test_breach", round(r["breach"], 4), "cl2_flight_breach", round(s["breach"], 4),
          "last_step", s.get("last_step_rule"), "SC1", json.dumps(sc1)[:300])
print("sec", round(time.time() - t, 1))
