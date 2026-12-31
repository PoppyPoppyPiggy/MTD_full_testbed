"""
EVAL_CRITERIA §37c: Wi-Fi member variants that differ from §37b only in the ORDER in which they try the MAVLink ports
their recon fingerprinted (endpoint_rule_fix keeps the first = lowest port).  TIFS_EP_ORDER selects the variant:
  rand   every fingerprinted MAVLink port of the CC host, in a deterministic random order (seed: SHA-256 of the sorted
         port list and the recon count, so the order can be rebuilt from the log)
  high   the highest port first, then downwards
After an attempt of a MAVLink technique that did not achieve its effect, the next attempt uses the next port of the
list (cyclic); a port that achieved is kept; a new recon rebuilds the list.  Everything else (recon, A2 retries,
time budget) is scenario_runner's.  install() wraps the module attributes run_steps looks up; scenario_runner.py is
not edited.  Each attempt's record gets "ep_order": {variant, list, index}.
"""
import hashlib
import os
import random

MAV_TECH = {"mavlink_fingerprint", "param_extract", "mission_extract", "waypoint_inject", "mode_inject",
            "battery_spoof", "flight_termination", "link_flood"}         # tifs/taxonomy.STAGE minus recon / web / benign
STATE = {"list": [], "idx": 0, "host": None, "recons": 0}


def order(ports, variant, n_recon):
    ps = sorted(set(int(p) for p in ports))
    if variant == "high":
        return ps[::-1]
    seed = int.from_bytes(hashlib.sha256(f"{ps}|{n_recon}".encode()).digest()[:8], "big")
    random.Random(seed).shuffle(ps)
    return ps


def install(variant=None):
    from tifs import scenario_runner as sr
    from tifs.config import CC_WIFI_IP
    from endpoint_rule_fix import _cc_host
    variant = variant or os.environ.get("TIFS_EP_ORDER")
    if variant not in ("rand", "high") or "_orig_one_step" in sr.__dict__:
        return sr
    sr._orig_one_step = sr._one_step

    def one_step(i, tech, steps, dur, rate, known, wifi, logs_out):
        if wifi and tech in MAV_TECH and STATE["list"]:
            known = dict(known, ATT_ROUTER=f"tcp:{STATE['host']}:{STATE['list'][STATE['idx']]}")
        st, known = sr._orig_one_step(i, tech, steps, dur, rate, known, wifi, logs_out)
        if not wifi:
            return st, known
        if tech == "recon_scan":
            STATE["recons"] += 1
            mp = st["attacker_log"].get("mavlink_ports") or {}
            hosts = [(h, ps) for h, ps in mp.items() if ps and _cc_host(h, CC_WIFI_IP)]
            hosts.sort(key=lambda hp: hp[0] == CC_WIFI_IP)        # as endpoint_rule_fix: published address last
            if hosts:
                h, ps = hosts[-1]
                STATE.update(list=order(ps, variant, STATE["recons"]), idx=0, host=h)
                known = dict(known, ATT_ROUTER=f"tcp:{h}:{STATE['list'][0]}")
            st["ep_order"] = {"variant": variant, "list": list(STATE["list"]), "index": 0}
        elif tech in MAV_TECH and STATE["list"]:
            st["ep_order"] = {"variant": variant, "list": list(STATE["list"]), "index": STATE["idx"]}
            if not st["achieved"]:
                STATE["idx"] = (STATE["idx"] + 1) % len(STATE["list"])
        return st, known

    sr._one_step = one_step
    return sr


def reset():
    STATE.update(list=[], idx=0, host=None, recons=0)
