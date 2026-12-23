import json, collections
RUN = "/home/user/tifs/e2e/e2e_20261217"
e = json.load(open(RUN + "/results/mtd_wifi_path/effect_for_ppo.json"))
KEY = {"recon_scan": "open_ports", "mavlink_fingerprint": "msg_types", "cc_bruteforce": "success", "param_extract": "params",
       "mission_extract": "items", "battery_spoof": "msgs", "link_flood": "msgs", "waypoint_inject": "connected",
       "mode_inject": "connected", "flight_termination": "connected"}
n = 0
for r in e["rows"]:
    log = r.get("attacker_log") or {}
    failed = "error" in log or log.get("connected") is False or log.get("timeout")
    gt = r.get("ground_truth") or {}
    statevis = r["tech"] in ("waypoint_inject", "mode_inject", "flight_termination") and gt.get("vehicle_changed") is not None
    special = (r["tech"] == "battery_spoof" and gt.get("forged_at_gcs") is not None) or (r["tech"] == "link_flood" and gt.get("c2_gap_attack_s") is not None)
    if not failed and not statevis and not special and not r.get("deceived") and KEY[r["tech"]] not in log:
        n += 1
        print("KeyError path:", r["mech"], r["tech"], r.get("achieved"), log)
print("rows through KeyError->False:", n)
# link_flood / battery_spoof rows details
for r in e["rows"]:
    if r["tech"] in ("link_flood", "battery_spoof") and r["mech"] in ("none", "rate_limit", "ip_shuffle"):
        print(r["mech"], r["tech"], r.get("achieved"), (r.get("ground_truth") or {}), (r.get("attacker_log")))
